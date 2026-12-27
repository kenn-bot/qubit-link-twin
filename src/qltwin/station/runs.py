"""Acquisition records and offline verification. Replay has no path to a live transport."""
from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import csv
import hashlib
import json
from pathlib import Path
import re
import secrets
import time

from ..safety.audit import AuditLog, read_audit_log, verify_records
from .demo import CASES, DemoPair, IDN
from .diagnosis import analyze, db
from .model import Finding, MODES, Profile, STATUS, Stop, check_bias
from .protocol import Capture, identify

RUN_ID = re.compile(r"[0-9]{8}T[0-9]{12}Z-[a-f0-9]{8}")
TRIGGERS = {"none": "未发出", "unknown": "状态未知，须现场确认，勿自动重试", "confirmed": "已确认完成"}
PHASES = {"before": "扫频前", "after": "扫频后", "cache": "缓存"}


def _json(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=2)


def _evaluate(meta, exchange, step, clock):
    p = Profile.parse(meta["profile"])
    result = {**meta, "samples": [], "trigger": "none", "devices": {}, "metrics": {}, "steps": []}
    findings = []
    curves = None

    def update(stage, label):
        result["steps"].append({"stage": stage, "label": label})
        step(stage, label)

    try:
        capture = Capture(p, meta["mode"], meta["expected_ids"], meta["power_limit_dbm"],
                          exchange, update, result, clock)
        curves = capture.capture()
        update("analysis", "计算反射、损耗和谐振偏差")
        result["metrics"], findings = analyze(p, *curves)
        if meta["mode"] == "snapshot":
            findings.insert(0, Finding("cached", "缓存时效",
                "两台仪器的缓存时间及原始采集设置未知，不能证明读数同步。",
                "仅作排查线索。需要可核对的时序时请选择联合单次采集。", "uncertain"))
            try:
                check_bias(p, result["samples"])
            except Stop as exc:
                f = exc.finding
                findings.append(Finding(f.code, f.area, f.evidence, f.action))
            if not result["settings"]["correction"]:
                findings.append(Finding("uncalibrated", "校准状态", "当前仪器校正开关关闭。",
                                        "请核对缓存曲线的实际校准状态和参考面。", "uncertain"))
    except Stop as exc:
        findings.append(exc.finding)
    levels = {f.level for f in findings}
    result["status"] = next((s for s in ("blocked", "issue", "uncertain") if s in levels), "clear")
    result["findings"] = [f.data() for f in findings]
    if result["samples"]:
        volts = [s["volts"] for s in result["samples"]]
        result["metrics"]["bias_v"] = volts[-1]
        if len(volts) > 1:
            result["metrics"]["drift_mv"] = (max(volts)-min(volts))*1000
    return result, curves


def _payload(result, curves, digest, replay=False):
    view = dict(result, audit_hash=digest, replay=replay, status_label=STATUS[result["status"]],
                mode_label=MODES[result["mode"]], trigger_label=TRIGGERS[result["trigger"]])
    if curves is not None:
        frequency, s11, s21 = curves
        view["plot"] = {"mhz": (frequency/1e6).tolist(), "s11": db(s11).tolist(), "s21": db(s21).tolist()}
    return view


def _report(result):
    label = MODES[result["mode"]]
    if result["case"]:
        label += " · 合成数据 · " + CASES[result["case"]]
    lines = ["# QLTwin 双仪器测控记录", "", f"**{label}**  ·  {STATUS[result['status']]}",
             "", result["started_at"], "", f"记录编号 `{result['run_id']}`", "",
             "仪器身份、台架参数和各条指令的响应见同目录 summary.json 与 audit.jsonl。", "",
             f"单次触发 · {TRIGGERS[result['trigger']]}", ""]
    if result["mode"] != "demo":
        lines += ["程序没有修改射频开关或功率。请在仪器面板核对实际输出状态。", ""]
    if result.get("settings"):
        s = result["settings"]
        lines.append(f"当前源设定 {s['source_dbm']:g} dBm，校正开关{'开启' if s['correction'] else '关闭'}。")
        lines.append("源设定值不能代表样品面的实际功率。")
    lines += ["", "## 诊断依据与建议", ""]
    for f in result["findings"]:
        lines += [f"### {f['area']}", "", f["evidence"], "", f["action"], ""]
    if result["status"] == "clear":
        lines.append("本次采样中，所检项目均未超出设置范围。")
    lines += ["", "## 量化结果", ""]
    for key, title in (("vswr", "带边驻波比"), ("loss_db", "带边插损 / dB"), ("dip_db", "陷波深度 / dB"),
                       ("fr_mhz", "拟合中心 / MHz"), ("offset_mhz", "频率偏差 / MHz"),
                       ("linewidth_mhz", "拟合线宽 / MHz"), ("drift_mv", "偏置峰峰值 / mV")):
        if key in result["metrics"]:
            lines.append(f"- {title}　{result['metrics'][key]:.9g}")
    if result["samples"]:
        lines += ["", "| 阶段 | 收到读数时距开始 / ms | 直流电压 / V |", "|---|---:|---:|"]
        for row in result["samples"]:
            lines.append(f"| {PHASES[row['phase']]} | {row['elapsed_ms']} | {row['volts']:.10g} |")
    lines += ["", "## 判断范围", "",
              "只分析当前测量参考面的观测。万用表分时采样，无法排除两次读数间出现的瞬态。"
              "异常提示给出排查方向，需通过独立复测确认根因。"]
    return "\n".join(lines) + "\n"


def record(root, profile, mode, expected_ids, limit, exchange, progress, *, case=None):
    now = datetime.now(timezone.utc)
    run_id = now.strftime("%Y%m%dT%H%M%S%fZ-") + secrets.token_hex(4)
    folder = Path(root) / run_id
    folder.mkdir(exist_ok=False, parents=True)
    meta = dict(run_id=run_id, profile=asdict(profile), case=case, mode=mode, expected_ids=expected_ids,
                power_limit_dbm=limit, started_at=now.isoformat(timespec="seconds"))
    origin = time.monotonic()
    with AuditLog(folder / "audit.jsonl", run_id) as log:
        log.append("station_start", meta=meta, schema=1)

        def measured(role, command):
            # Persist intent before a command can reach either instrument.
            log.append("request", role=role, command=command)
            try:
                response = exchange(role, command)
            except Stop as exc:
                log.append("reply", failure=exc.finding.data(), elapsed=time.monotonic()-origin)
                raise
            log.append("reply", response=response, elapsed=time.monotonic()-origin)
            return response

        def step(stage, label):
            log.append("stage", stage=stage, label=label)
            progress(label)

        def checkpoint():
            elapsed = time.monotonic() - origin
            log.append("clock", elapsed=elapsed)
            return elapsed

        result, curves = _evaluate(meta, measured, step, checkpoint)
        if curves is not None:
            freq, s11, s21 = curves
            with (folder / "sweep.csv").open("x", newline="", encoding="utf-8") as stream:
                w = csv.writer(stream)
                w.writerow(["freq_hz", "s11_real", "s11_imag", "s21_real", "s21_imag"])
                w.writerows(zip(freq, s11.real, s11.imag, s21.real, s21.imag))
        (folder / "report.md").write_text(_report(result), encoding="utf-8")
        (folder / "summary.json").write_text(_json(result), encoding="utf-8")
        names = ["summary.json", "report.md"] + (["sweep.csv"] if curves is not None else [])
        hashes = {name: hashlib.sha256((folder/name).read_bytes()).hexdigest() for name in names}
        log.append("station_end", status=result["status"], trigger=result["trigger"], files=hashes)
    return _payload(result, curves, log.prev_hash)


def demo(root, profile, case, progress=lambda label: None):
    pair = DemoPair(profile, case)
    ids = identify(lambda role, cmd: IDN[role])
    return record(root, profile, "demo", ids, -30, pair.exchange, progress, case=case)


def _safe_file(folder, name, limit):
    path = folder / name
    if not path.is_file() or path.resolve().parent != folder.resolve() or path.stat().st_size > limit:
        raise ValueError("记录缺失、越界或过大")
    return path


def history(root, desktop):
    rows = []
    if not root.is_dir():
        return rows
    for d in sorted(root.iterdir(), reverse=True):
        if not RUN_ID.fullmatch(d.name) or d.resolve().parent != root.resolve():
            continue
        try:
            item = json.loads(_safe_file(d, "summary.json", 65536).read_text(encoding="utf-8"))
            if not desktop and item["mode"] != "demo":
                continue
            title = CASES[item["case"]] if item["mode"] == "demo" else MODES[item["mode"]]
            rows.append({"id": d.name, "time": item["started_at"], "source": MODES[item["mode"]],
                         "title": title, "status": STATUS[item["status"]]})
        except (KeyError, TypeError, OSError, ValueError):
            continue
        if len(rows) == 30:
            break
    return rows


def replay(root, run_id, desktop=False):
    """Verify links, final marker, exported files and SCPI order before presenting results."""
    if not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
        raise ValueError("无效的记录编号")
    folder = Path(root) / run_id
    if folder.resolve().parent != Path(root).resolve():
        raise ValueError("记录路径越界")
    log = read_audit_log(_safe_file(folder, "audit.jsonl", 4*1024*1024))
    if (not log or not verify_records(log)["ok"] or any(row["run_id"] != run_id for row in log)
            or log[0]["event"] != "station_start" or log[-1]["event"] != "station_end"
            or log[0].get("schema") != 1):
        raise ValueError("记录不完整或审计校验失败")
    meta = log[0]["meta"]
    if meta["run_id"] != run_id or meta["mode"] not in MODES or (not desktop and meta["mode"] != "demo"):
        raise ValueError("当前环境无法回放这条记录")
    files = log[-1]["files"]
    if not {"summary.json", "report.md"} <= set(files) <= {"summary.json", "report.md", "sweep.csv"}:
        raise ValueError("导出文件清单不匹配")
    for name, digest in files.items():
        path = _safe_file(folder, name, 1024*1024)
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"{name} 与原记录不符")
    entries = iter(log[1:-1])

    def consume(event):
        row = next(entries, None)
        if not row or row["event"] != event:
            raise ValueError("回放步骤与当前协议不匹配")
        return row

    def play(role, command):
        req = consume("request")
        if (req["role"], req["command"]) != (role, command):
            raise ValueError("仪器或指令顺序不一致")
        row = consume("reply")
        if "failure" in row:
            f = row["failure"]
            raise Stop(f["code"], f["area"], f["evidence"], f["action"])
        return row["response"]

    def step(stage, _):
        if consume("stage")["stage"] != stage:
            raise ValueError("回放阶段不匹配")

    # Repeat every decision with its recorded monotonic time, including time
    # spent parsing and checking the settings before a trigger.
    result, curves = _evaluate(meta, play, step, lambda: consume("clock")["elapsed"])
    if (next(entries, None) is not None or result["status"] != log[-1]["status"]
            or result["trigger"] != log[-1]["trigger"]):
        raise ValueError("回放结论与采集记录不一致")
    return _payload(result, curves, log[-1]["hash"], replay=True)
