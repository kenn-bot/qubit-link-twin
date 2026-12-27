"""本地可视化操作台（``qltwin ui``）：一个进程同时提供单页界面与 JSON API。

设计原则
--------
* **口径统一**：界面不重算任何物理量，只调用与命令行完全相同的
  ``run_link_study`` / ``run_qubit_study`` / ``run_test``，图也由同一套绘图函数生成。
* **只监听本机**：默认 ``127.0.0.1``；所有 ``/files/`` 请求都被限制在输出目录内。
* **重计算放后台线程**：比特仿真约 10 s、闭环测试约 1 s；闭环的审计日志逐条落盘，
  轮询 ``/api/jobs/<id>`` 就能看到实时事件流（与命令行产生同一份日志、同一份报告）。

路由一览
--------
=====  ==========================================================
GET    ``/``                      单页应用（web/index.html）
GET    ``/api/overview``          默认参数 + 最近运行摘要（含当前台架状态）
GET    ``/api/bench``             当前台架状态 + 派生出的测试台条件 + 设计态读出保真度预估
GET    ``/api/jobs/<id>``         后台任务状态（比特仿真 / 闭环测试）
POST   ``/api/link``              链路仿真：读出链台架参数写回台架状态；XY 失配演示只画图
POST   ``/api/qubit``             比特仿真：启动后台任务；g / n̄ 写回台架状态
POST   ``/api/workflow``          闭环测试：条件从台架状态派生；红线 / 爬坡写回台架状态
GET    ``/api/audit/list``        审计日志清单（含校验结果）
GET    ``/api/audit?path=``       单份审计日志记录 + 哈希链校验
POST   ``/api/audit/tamper``      篡改演示：复制一份、改一条、校验断链
GET    ``/api/reports``           报告清单
GET    ``/api/report?path=``      Markdown 报告 → HTML（图链接改写到 /files/）
GET    ``/files/<path>``          输出目录内的图 / 数据文件
=====  ==========================================================
"""
from __future__ import annotations

import copy
import json
import math
import mimetypes
import os
import secrets
import threading
import time
import traceback
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__
from .config import load_config, parse_guarded, ramp_setpoints
from .report import _EVENT_CN, _event_digest
from .safety.audit import read_audit_log, verify_audit_log, verify_records

WEB_DIR = Path(__file__).resolve().with_name("web")

_LIMIT_KEYS = ("vswr_source_max", "p_forward_sample_max_dbm", "p_reflected_sample_max_dbm")
_RAMP_KEYS = ("start_dbm", "stop_dbm", "step_db")

_SCENARIO_CN = {
    "nominal": "正常链路",
    "detuned": "谐振腔失谐",
    "connector_fault": "连接器劣化",
    "mixed_fault": "组合故障",
}


# --------------------------------------------------------------------------- #
# 纯函数：把界面参数翻译成配置（便于单测）
# --------------------------------------------------------------------------- #
def _clamp(value, lo: float, hi: float, default: float) -> float:
    """夹到 [lo, hi]；None / 非数字 / NaN 一律回落默认值。"""
    try:
        x = float(value)
    except (TypeError, ValueError):
        return float(default)
    if x != x:  # NaN
        return float(default)
    return float(min(max(x, lo), hi))


def _round(value: float, nd: int) -> float:
    return float(round(float(value), nd))


_FR_MIN_GHZ, _FR_MAX_GHZ = 6.95, 7.05          # 读出腔频率：与闭环测试台的失谐范围 ±50 MHz 一一对应


def default_bench(cfg: dict) -> dict:
    """台架状态初始值（操作台的内存状态；链路/比特/闭环三页共用同一份）。"""
    q = cfg["qubit"]
    return {
        # —— 被测读出链（链路仿真 → 闭环测试台）：谐振腔频率 + 源端口连接器 VSWR
        "readout": {"fr_hz": float(cfg["resonator"]["fr_hz"]), "connector_vswr": 1.0},
        # —— XY 驱动链失配演示（只画图，不进闭环）
        "xy_demo": {"connector_vswr": 2.2, "adapter_pf": 0.5, "bond_nh": 4.0},
        # —— 比特仿真里决定"读出好不好读"的两个旋钮（比特仿真 → 闭环读出快检）
        "qubit_readout": {"g_mhz": float(q["readout"]["g_mhz"]), "nbar_demo": float(q["readout"]["nbar_demo"])},
        # —— 测试台设置（三条红线 + 功率爬坡；闭环测试台写入，链路图上的 VSWR 红线也读它）
        "workflow": {
            "limits": {k: float(cfg["limits"][k]) for k in _LIMIT_KEYS},
            "ramp": {k: float(cfg["ramp"][k]) for k in _RAMP_KEYS},
            "guarded": parse_guarded(cfg.get("interlock", {}).get("guarded_default", False)),
        },
    }


def workflow_conditions(cfg: dict, bench: dict) -> dict:
    """由台架状态派生闭环测试台条件：失谐 = 读出腔 fr − 目标 f_op，连接器 VSWR 直接沿用。"""
    f_op = float(cfg["resonance_spec"]["target_fr_hz"])
    fr_hz = float(bench["readout"]["fr_hz"])
    conn = float(bench["readout"]["connector_vswr"])
    detune_mhz = round((fr_hz - f_op) / 1e6, 3)
    detuned = abs(fr_hz - f_op) > 0.5            # 0.5 Hz 以内视为"在目标频点"
    faulty = conn > 1.0005
    if not detuned and not faulty:
        scenario = "nominal"
    elif detuned and not faulty:
        scenario = "detuned"
    elif faulty and not detuned:
        scenario = "connector_fault"
    else:
        scenario = "mixed_fault"
    return {
        "fr_hz": fr_hz, "fr_ghz": round(fr_hz / 1e9, 6), "target_fr_hz": f_op,
        "detune_mhz": detune_mhz, "connector_vswr": conn,
        "scenario": scenario, "scenario_cn": _SCENARIO_CN.get(scenario, scenario),
    }


def build_link_request(cfg: dict, params: dict | None = None,
                       limits: dict | None = None) -> tuple[dict, dict, dict]:
    """链路仿真参数 → (配置副本, XY 失配用例表, 实际生效参数)。

    参数分两组：

    * 读出链台架（写回台架状态，闭环测试台沿用）：``fr_ghz``、``ro_connector_vswr``
      —— 前者改谐振腔 ``resonator.fr_hz``，后者改读出链源端连接器 ``chains.readout.input[1].vswr``；
    * XY 驱动链失配演示（只画图）：``xy_connector_vswr``、``xy_adapter_pf``、``xy_bond_nh``。

    ``limits`` 给出时（操作台传台架状态里的测试台红线）写进配置，图中 VSWR 红线跟着走。
    """
    p = params or {}
    fr_ghz = _round(_clamp(p.get("fr_ghz", float(cfg["resonator"]["fr_hz"]) / 1e9),
                           _FR_MIN_GHZ, _FR_MAX_GHZ, 7.0), 4)
    ro_conn = _round(_clamp(p.get("ro_connector_vswr", 1.0), 1.0, 3.0, 1.0), 3)
    conn = _round(_clamp(p.get("xy_connector_vswr", 2.2), 1.0, 3.0, 2.2), 2)
    cap_pf = _round(_clamp(p.get("xy_adapter_pf", 0.5), 0.05, 2.0, 0.5), 2)
    bond_nh = _round(_clamp(p.get("xy_bond_nh", 4.0), 0.5, 5.0, 4.0), 2)

    cfg2 = copy.deepcopy(cfg)
    cfg2["resonator"]["fr_hz"] = round(fr_ghz * 1e9, 3)
    cfg2["chains"]["readout"]["input"][1]["vswr"] = ro_conn     # room_port_connector（读出链源端口）
    if limits:
        for k in _LIMIT_KEYS:
            if limits.get(k) is not None:
                cfg2["limits"][k] = float(limits[k])
    xy_cases = {
        "nominal": {},
        f"connector VSWR {conn:.2f}": {"xy": {"input.1": {"vswr": conn, "mismatch_phase": 0.0}}},
        f"adapter {cap_pf:.2f} pF shunt": {"xy": {"input.1": {"kind": "mismatch_capacitor",
                                                             "capacitance_ff": round(cap_pf * 1000.0, 2)}}},
        f"{bond_nh:.2f} nH bond wire": {"xy": {"input.10": {"inductance_nh": bond_nh}}},
    }
    effective = {
        "readout": {"fr_ghz": fr_ghz, "connector_vswr": ro_conn},
        "xy": {"connector_vswr": conn, "adapter_pf": cap_pf, "bond_nh": bond_nh},
    }
    return cfg2, xy_cases, effective


def bench_after_link(bench: dict, eff: dict) -> dict:
    """链路仿真跑完后更新台架状态（返回新对象，不原地改）。"""
    b = copy.deepcopy(bench)
    b["readout"] = {"fr_hz": round(float(eff["readout"]["fr_ghz"]) * 1e9, 3),
                    "connector_vswr": float(eff["readout"]["connector_vswr"])}
    b["xy_demo"] = {"connector_vswr": float(eff["xy"]["connector_vswr"]),
                    "adapter_pf": float(eff["xy"]["adapter_pf"]), "bond_nh": float(eff["xy"]["bond_nh"])}
    return b


def preview_readout_fidelity(cfg: dict, bench: dict) -> dict:
    """设计态预估：按当前台架的读出腔 fr + 比特 g/n̄，在**健康（设计 Q）谐振腔**上算读出保真度。

    与闭环测试台里的「读出保真度」判定是同一个函数（``readout_fidelity_check``），
    区别只在 κ 用的是设计值而不是实测拟合值 —— 给界面做"改完参数先看一眼"的实时预估。
    """
    from .resonator_fit import ResonatorFit
    from .workflow import readout_fidelity_check

    rp = cfg["resonator"]
    fr = float(bench["readout"]["fr_hz"])
    qi, qc = float(rp["qi"]), float(rp["qc"])
    g = qi / qc
    ql = qi / (1.0 + g)
    fit = ResonatorFit(
        fr_hz=fr, qi=qi, qc=qc, ql=ql, kappa_hz=fr / ql, notch_depth_db=20.0 * math.log10(1.0 + g),
        gain=1.0, gain_slope_db_per_ghz=0.0, f_ref_hz=fr, phase0_rad=0.0, delay_ns=0.0,
        fit_rms_db=0.0, fit_max_db=0.0, converged=True, success=True, nfev=0,
    )
    c2 = copy.deepcopy(cfg)
    c2["qubit"]["readout"]["g_mhz"] = float(bench["qubit_readout"]["g_mhz"])
    c2["qubit"]["readout"]["nbar_demo"] = float(bench["qubit_readout"]["nbar_demo"])
    rc = readout_fidelity_check(fit, c2)
    min_fid = float(cfg["resonance_spec"].get("min_readout_fidelity", 0.85))
    rc.update({"min_fidelity": min_fid, "ok": bool(rc["fidelity"] >= min_fid), "design": True})
    return rc


def build_qubit_request(cfg: dict, params: dict | None = None,
                        readout_fr_hz: float | None = None) -> tuple[dict, dict, list[str]]:
    """比特仿真参数 → (配置副本, 实际生效参数, 物理约束说明)。

    ``readout_fr_hz`` 给出时（操作台传台架状态里的读出腔频率）用它算色散位移 χ 的失谐 Δ；
    其中 ``g_mhz``、``nbar_demo`` 会写回台架状态，供闭环测试台的读出保真度快检使用。
    """
    p = params or {}
    q = cfg["qubit"]
    rabi = _round(_clamp(p.get("rabi_drive_mhz", q["rabi"]["drive_mhz"]), 2.0, 40.0, 16.0), 2)
    ramsey = _round(_clamp(p.get("ramsey_detuning_mhz", q["ramsey"]["detuning_mhz"]), 1.0, 10.0, 3.0), 2)
    t1 = _round(_clamp(p.get("t1_us", q["t1_us"]), 30.0, 150.0, 60.0), 1)
    t2_want = _round(_clamp(p.get("t2star_us", q["t2star_us"]), 0.2, 3.0, 1.2), 2)
    nbar = _round(_clamp(p.get("nbar_demo", q["readout"]["nbar_demo"]), 0.25, 20.0, 8.0), 2)
    g_mhz = _round(_clamp(p.get("g_mhz", q["readout"]["g_mhz"]), 10.0, 300.0, 100.0), 1)

    notes: list[str] = []
    t2 = t2_want
    t2_cap = round(1.98 * t1, 3)
    if t2 > t2_cap:
        t2 = t2_cap
        notes.append(f"T2* 不能超过 2·T1（否则纯退相位率 1/Tφ = 1/T2* − 1/(2T1) 会变成负数），已夹到 {t2:g} µs。")

    cfg2 = copy.deepcopy(cfg)
    if readout_fr_hz is not None:
        cfg2["resonator"]["fr_hz"] = round(float(readout_fr_hz), 3)
    qq = cfg2["qubit"]
    qq["rabi"]["drive_mhz"] = rabi
    # 固定 0–150 ns 的脉宽窗对低驱动幅度只覆盖不到 1 个振荡周期，会自动放宽到约 2.5 个周期
    if rabi < 12.0 or rabi > 24.0:
        t_max = _round(min(1200.0, max(60.0, 2.5e3 / rabi)), 1)
        qq["rabi"]["t_max_ns"] = t_max
        notes.append(f"Rabi 脉宽窗按驱动幅度自动调整为 0–{t_max:g} ns（保证至少约 2.5 个振荡周期，拟合才可靠）。")
    qq["ramsey"]["detuning_mhz"] = ramsey
    qq["t1_us"] = t1
    qq["t2star_us"] = t2
    qq["readout"]["nbar_demo"] = nbar
    qq["readout"]["g_mhz"] = g_mhz
    effective = {"rabi_drive_mhz": rabi, "ramsey_detuning_mhz": ramsey, "t1_us": t1,
                 "t2star_us": t2, "t2star_requested_us": t2_want, "nbar_demo": nbar, "g_mhz": g_mhz,
                 "readout_fr_hz": float(cfg2["resonator"]["fr_hz"])}
    return cfg2, effective, notes


def build_workflow_request(cfg: dict, params: dict | None = None, bench: dict | None = None,
                           now: datetime | None = None) -> tuple[dict, str, str, str, dict]:
    """闭环测试台参数 → (配置副本, 场景名, 场景描述, run_id, 实际生效参数)。

    **测试条件不再由测试台自己填**，而是从台架状态 ``bench`` 派生（见 :func:`workflow_conditions`）：

    * 失谐 ``detune = 读出腔 fr − 目标 f_op``（来自链路仿真的读出腔频率）；
    * 源端口连接器 VSWR（来自链路仿真读出链的连接器）；
    * 场景名随条件决定：``nominal`` / ``detuned`` / ``connector_fault`` / ``mixed_fault``。

    ``params`` 只放测试台自己的旋钮：``limits``（三条红线）与 ``ramp``（起/止/步长），
    未给的项回落到 ``bench["workflow"]``，再回落到配置默认值。
    """
    p = params or {}
    bench = bench if bench is not None else default_bench(cfg)
    now = now or datetime.now(timezone.utc)
    cond = workflow_conditions(cfg, bench)
    f_op, fr_hz, detune, conn = cond["target_fr_hz"], cond["fr_hz"], cond["detune_mhz"], cond["connector_vswr"]
    lim0 = cfg["limits"]
    r0 = cfg["ramp"]
    b_lim = {k: float(bench["workflow"]["limits"][k]) for k in _LIMIT_KEYS}
    b_ramp = {k: float(bench["workflow"]["ramp"][k]) for k in _RAMP_KEYS}
    guarded = parse_guarded(p.get("guarded", bench["workflow"].get("guarded", False)))

    lim = p.get("limits") or {}
    vswr_lim = _round(_clamp(lim.get("vswr_source_max", b_lim["vswr_source_max"]), 1.05, 3.0,
                             b_lim["vswr_source_max"]), 2)
    pfwd_lim = _round(_clamp(lim.get("p_forward_sample_max_dbm", b_lim["p_forward_sample_max_dbm"]), -60.0, -30.0,
                             b_lim["p_forward_sample_max_dbm"]), 2)
    pref_lim = _round(_clamp(lim.get("p_reflected_sample_max_dbm", b_lim["p_reflected_sample_max_dbm"]), -70.0, -40.0,
                             b_lim["p_reflected_sample_max_dbm"]), 2)
    r = p.get("ramp") or {}
    # 不向上修正用户指定的功率终点，即使区间短于一个步长。
    if not isinstance(r, dict):
        raise ValueError("ramp 必须是对象")
    try:
        start, stop, step = (float(r.get(k, b_ramp[k])) for k in _RAMP_KEYS)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("功率和步长必须为数字") from exc
    if not (-45 <= start <= -5 and start <= stop <= 30 and 0.5 <= step <= 5):
        raise ValueError("爬坡范围或步长无效，请检查起点、终点及步长")
    ramp_setpoints(dict(start_dbm=start, stop_dbm=stop, step_db=step))
    # 档位过多时自动加大步长，最多约 120 档（保证界面里一两秒能跑完）
    if (stop - start) / step > 120:
        step = _round((stop - start) / 120.0, 2)
        step = max(step, 0.5)

    overrides: dict = {}
    if abs(fr_hz - f_op) > 0.5:                              # 0.5 Hz 以内视为"就在目标频点"
        overrides["resonator"] = {"fr_hz": round(fr_hz, 3)}
    if conn > 1.0005:
        overrides["readout"] = {"input.1": {"vswr": conn}}

    if cond["scenario"] == "nominal":
        desc = "正常链路：谐振腔在目标频点、连接器正常"
    elif cond["scenario"] == "detuned":
        desc = f"读出腔失谐：fr = {fr_hz / 1e9:.6f} GHz（相对目标 {detune:+.1f} MHz）"
    elif cond["scenario"] == "connector_fault":
        desc = f"源端口连接器劣化：VSWR {conn:.2f}（松动/压伤）"
    else:
        desc = f"组合故障：读出腔失谐 {detune:+.1f} MHz + 源端口连接器 VSWR {conn:.2f}"
    desc += "（条件继承自台架状态）"

    tail: list[str] = []
    if (vswr_lim, pfwd_lim, pref_lim) != tuple(float(lim0[k]) for k in _LIMIT_KEYS):
        tail.append(f"红线 VSWR≤{vswr_lim:g} / 前向≤{pfwd_lim:g} dBm / 反射≤{pref_lim:g} dBm")
    if (start, stop, step) != tuple(float(r0[k]) for k in _RAMP_KEYS):
        tail.append(f"爬坡 {start:g}→{stop:g} dBm 步长 {step:g} dB")
    if guarded:
        tail.append("预防保护模式：开启（预测拒绝不锁存）")
    if tail:
        desc = desc + "；" + "；".join(tail)

    scenario = cond["scenario"]
    cfg2 = copy.deepcopy(cfg)
    cfg2["scenarios"][scenario] = {"description": desc, "overrides": overrides}
    # 比特仿真里的读出旋钮（g/2π、n̄）进测试台配置 → 读出保真度快检跟着变
    cfg2["qubit"]["readout"]["g_mhz"] = float(bench["qubit_readout"]["g_mhz"])
    cfg2["qubit"]["readout"]["nbar_demo"] = float(bench["qubit_readout"]["nbar_demo"])
    cfg2["limits"]["vswr_source_max"] = vswr_lim
    cfg2["limits"]["p_forward_sample_max_dbm"] = pfwd_lim
    cfg2["limits"]["p_reflected_sample_max_dbm"] = pref_lim
    cfg2["ramp"] = {"start_dbm": start, "stop_dbm": stop, "step_db": step}
    cfg2.setdefault("interlock", {})["guarded_default"] = guarded
    run_id = f"{scenario}-{now.strftime('%Y%m%dT%H%M%SZ')}-{secrets.token_hex(2)}"
    effective = {
        "detune_mhz": detune, "connector_vswr": conn, "scenario": scenario,
        "fr_hz": fr_hz, "f_target_hz": f_op,
        "limits": {"vswr_source_max": vswr_lim, "p_forward_sample_max_dbm": pfwd_lim,
                   "p_reflected_sample_max_dbm": pref_lim},
        "ramp": {"start_dbm": start, "stop_dbm": stop, "step_db": step},
        "guarded": guarded,
    }
    return cfg2, scenario, desc, run_id, effective


# --------------------------------------------------------------------------- #
# 结果裁剪与格式化
# --------------------------------------------------------------------------- #
def slim_run(sd: dict) -> dict:
    """把 ``TestResult.summary_dict()`` 裁成界面需要的轻量摘要（去掉 ramp 明细数组等）。"""
    fit = sd.get("fit") or None
    fit_slim = None
    if fit:
        fit_slim = {k: fit.get(k) for k in (
            "fr_hz", "qi", "qc", "ql", "kappa_hz", "notch_depth_db",
            "fit_rms_db", "fit_max_db", "nfev", "converged", "success")}
    steps = sd.get("ramp_steps") or []
    first, last = (steps[0], steps[-1]) if steps else (None, None)
    return {
        "scenario": sd.get("scenario"),
        "scenario_cn": _SCENARIO_CN.get(str(sd.get("scenario")), str(sd.get("scenario") or "")),
        "description": sd.get("description"),
        "run_id": sd.get("run_id"),
        "started_at": sd.get("started_at"),
        "finished_at": sd.get("finished_at"),
        "overall_pass": bool(sd.get("overall_pass")),
        "metrics_pass": sd.get("metrics_pass"),
        "sweep_executed": bool(sd.get("sweep_executed", True)),
        "fit": fit_slim,
        "judgements": sd.get("judgements") or [],
        "diagnosis": sd.get("diagnosis") or [],
        "trip": sd.get("trip"),
        "trip_step_index": sd.get("trip_step_index"),
        "self_check": sd.get("self_check"),
        "audit_verify": sd.get("audit_verify"),
        "scpi_commands": sd.get("scpi_commands"),
        "guarded_mode": bool(sd.get("guarded_mode")),
        "guard_rejections": sd.get("guard_rejections") or [],
        "shutdown_report": sd.get("shutdown_report"),
        "readout_compare": sd.get("readout_compare"),
        "ramp": {
            "n": len(steps),
            "first_index": first.get("index") if first else None,
            "first_p_dbm": first.get("p_source_dbm") if first else None,
            "last_index": last.get("index") if last else None,
            "last_p_dbm": last.get("p_source_dbm") if last else None,
            "last_fwd_dbm": last.get("p_forward_sample_dbm") if last else None,
            "last_ref_dbm": last.get("p_reflected_sample_dbm") if last else None,
            "last_vswr": last.get("vswr_source") if last else None,
        },
    }


def _fmt_event(rec: dict, with_readings: bool = False) -> dict:
    ev = str(rec.get("event", ""))
    ts = str(rec.get("ts", ""))
    out = {
        "seq": rec.get("seq"),
        "ts": ts[11:23] if len(ts) >= 23 else ts,
        "event": ev,
        "cn": _EVENT_CN.get(ev, ev),
        "digest": _event_digest(rec),
        "ok": rec.get("ok"),
        "stage": rec.get("stage"),
        "hash": str(rec.get("hash", ""))[:16],
        "prev_hash": str(rec.get("prev_hash", ""))[:12],
    }
    if with_readings and ev == "limit_check":
        out["readings"] = rec.get("readings")
        out["violations"] = rec.get("violations") or []
    return out


# --------------------------------------------------------------------------- #
# 应用状态（配置、任务、路径解析）
# --------------------------------------------------------------------------- #
class AppState:
    def __init__(self, out_dir: str | Path = "outputs", config_path: str | Path | None = None,
                 *, desktop: bool = False):
        from .station.service import Station

        self.out = Path(out_dir).resolve()
        self.out.mkdir(parents=True, exist_ok=True)
        self.config_path = config_path
        self.cfg = load_config(config_path)
        self.ui_dir = self.out / "ui"
        # 台架状态：链路仿真改读出腔/连接器，比特仿真改 g/n̄，闭环测试台沿用并回写红线/爬坡
        self._bench_lock = threading.Lock()
        self.bench = default_bench(self.cfg)
        self.compute_lock = threading.Lock()
        self._jobs: dict[str, dict] = {}
        self._job_order: list[str] = []
        self._jobs_lock = threading.Lock()
        self.station = Station(self.out, self._new_job, desktop=desktop)

    # ---- 路径工具 ---------------------------------------------------------
    def rel(self, path: str | Path) -> str:
        try:
            return Path(path).resolve().relative_to(self.out).as_posix()
        except (ValueError, OSError):
            return ""

    def resolve(self, rel: str) -> Path | None:
        """把相对路径解析到输出目录内；越界（``..`` 等）返回 None。"""
        try:
            if Path(rel).anchor or ":" in rel or "\\" in rel:
                return None
            p = (self.out / rel).resolve()
            p.relative_to(self.out)
            if p.is_relative_to(self.station.root):
                return None
        except (ValueError, OSError, RuntimeError):
            return None
        return p if p.is_file() else None

    def file_url(self, path: str | Path) -> str:
        p = Path(path)
        r = self.rel(p)
        if not r:
            return ""
        try:
            tok = p.stat().st_mtime_ns
        except OSError:
            tok = 0
        return f"/files/{r}?t={tok}"

    # ---- 台架状态（链路 / 比特 / 闭环三页共用同一份） ----------------------
    def _bench_snapshot(self) -> dict:
        with self._bench_lock:
            return copy.deepcopy(self.bench)

    def _update_bench(self, section: str, value: dict) -> dict:
        """替换台架状态的某一节（copy-on-write，读方永远拿到完整快照）。"""
        with self._bench_lock:
            b = copy.deepcopy(self.bench)
            b[section] = copy.deepcopy(value)
            self.bench = b
            return copy.deepcopy(b)

    def bench_payload(self, bench: dict | None = None) -> dict:
        b = self._bench_snapshot() if bench is None else bench
        return {"bench": copy.deepcopy(b), "conditions": workflow_conditions(self.cfg, b),
                "preview": preview_readout_fidelity(self.cfg, b)}

    # ---- 总览 -------------------------------------------------------------
    def overview(self) -> dict:
        d = self.cfg
        sc = d["scenarios"]
        f_op = float(d["resonance_spec"]["target_fr_hz"])
        q = d["qubit"]
        bench = self._bench_snapshot()
        return {
            "version": __version__,
            "out_dir": str(self.out),
            "seed": d["meta"].get("seed"),
            "runs": self.list_runs(),
            "bench": bench,
            "conditions": workflow_conditions(self.cfg, bench),
            "preview": preview_readout_fidelity(self.cfg, bench),
            "defaults": {
                "resonator": {"fr_ghz": float(d["resonator"]["fr_hz"]) / 1e9,
                              "qi": d["resonator"]["qi"], "qc": d["resonator"]["qc"]},
                "sweep": {"start_ghz": float(d["sweep"]["start_hz"]) / 1e9,
                          "stop_ghz": float(d["sweep"]["stop_hz"]) / 1e9,
                          "points": int(d["sweep"]["points"])},
                "qubit": {"rabi_drive_mhz": q["rabi"]["drive_mhz"],
                          "ramsey_detuning_mhz": q["ramsey"]["detuning_mhz"],
                          "t1_us": q["t1_us"], "t2star_us": q["t2star_us"],
                          "nbar_demo": q["readout"]["nbar_demo"], "g_mhz": q["readout"]["g_mhz"]},
                "workflow": {
                    "target_fr_ghz": f_op / 1e9,
                    "limits": {k: float(d["limits"][k]) for k in _LIMIT_KEYS},
                    "ramp": {k: float(d["ramp"][k]) for k in _RAMP_KEYS},
                    "guarded": parse_guarded(d.get("interlock", {}).get("guarded_default", False)),
                },
            },
            "scenarios": {k: {"description": v.get("description", ""), "overrides": v.get("overrides", {})}
                          for k, v in sc.items()},
        }

    def list_runs(self) -> list[dict]:
        items: list[dict] = []
        roots = [(self.out / "reports", "cli"), (self.ui_dir / "workflow" / "reports", "ui")]
        for folder, scope in roots:
            if not folder.is_dir():
                continue
            for jp in sorted(folder.glob("*.json")):
                if jp.name.endswith(".sha256.json"):
                    continue
                try:
                    sd = json.loads(jp.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if not isinstance(sd, dict) or not sd.get("run_id"):
                    continue
                r = slim_run(sd)
                r["scope"] = scope
                md = jp.with_suffix(".md")
                r["report_rel"] = self.rel(md) if md.exists() else ""
                if scope == "cli":
                    r["audit_rel"] = f"audit/{sd['run_id']}.jsonl" if (self.out / "audit" / f"{sd['run_id']}.jsonl").exists() else ""
                else:
                    r["audit_rel"] = self.rel(self.ui_dir / "workflow" / "audit" / f"{sd['run_id']}.jsonl")
                items.append(r)
        items.sort(key=lambda r: (str(r.get("started_at") or ""), str(r.get("run_id") or "")), reverse=True)
        return items

    # ---- 后台任务 ---------------------------------------------------------
    def _new_job(self, kind: str, **meta) -> dict:
        jid = secrets.token_hex(6)
        job = {"id": jid, "kind": kind, "state": "running", "started": time.time(),
               "finished": None, "message": "启动中…", "error": None, "result": None}
        job.update(meta)
        with self._jobs_lock:
            self._jobs[jid] = job
            self._job_order.append(jid)
            while len(self._job_order) > 24:
                old = next((i for i in self._job_order if self._jobs[i]["state"] != "running"), None)
                if old is None:
                    break
                self._job_order.remove(old)
                del self._jobs[old]
        return job

    def job_payload(self, job_id: str) -> dict | None:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
        if job is None:
            return None
        end = job.get("finished") or time.time()
        payload = {
            "id": job["id"], "kind": job["kind"], "state": job["state"],
            "elapsed": round(max(0.0, end - job["started"]), 2),
            "message": job.get("message", ""), "run_id": job.get("run_id"),
            "error": job.get("error"),
        }
        if job["kind"] == "workflow":
            evs: list[dict] = []
            ap = job.get("audit_path")
            if ap and Path(ap).exists():
                try:
                    evs = [_fmt_event(r, with_readings=True) for r in read_audit_log(ap)]
                except Exception:
                    evs = []
            payload["events"] = evs
        if job["state"] == "done":
            payload["result"] = job.get("result")
        return payload

    # ---- 链路仿真（同步，约 1.5 s） ----------------------------------------
    def link(self, params: dict | None = None) -> dict:
        """链路仿真：读出链参数与失配演示参数一起算；**读出链参数写回台架状态**，闭环测试台沿用。"""
        from .link_study import run_link_study

        t0 = time.time()
        with self.compute_lock:
            cur = self._bench_snapshot()
            merged = {
                "fr_ghz": cur["readout"]["fr_hz"] / 1e9,
                "ro_connector_vswr": cur["readout"]["connector_vswr"],
                "xy_connector_vswr": cur["xy_demo"]["connector_vswr"],
                "xy_adapter_pf": cur["xy_demo"]["adapter_pf"],
                "xy_bond_nh": cur["xy_demo"]["bond_nh"],
            }
            merged.update(params or {})
            cfg2, xy_cases, eff = build_link_request(self.cfg, merged, limits=cur["workflow"]["limits"])
            s = run_link_study(cfg2, self.ui_dir / "link", xy_cases=xy_cases)
            self._update_bench("readout", {"fr_hz": round(float(eff["readout"]["fr_ghz"]) * 1e9, 3),
                                           "connector_vswr": float(eff["readout"]["connector_vswr"])})
            bench = self._update_bench("xy_demo", dict(eff["xy"]))
        tok = int(time.time() * 1000)
        base = "/files/ui/link/figures"
        ro = s["readout"]
        out = {
            "params": eff,
            "elapsed_sec": round(time.time() - t0, 2),
            "readout": {
                "fit": ro["fit"], "truth": ro["truth"], "fit_error": ro["fit_error"],
                "s21_db_off_resonance": ro["s21_db_off_resonance"], "s21_db_min": ro["s21_db_min"],
                "vswr_source_max_over_band": ro["vswr_source_max_over_band"],
                "sample_plane": ro["sample_plane"], "p_source_dbm": ro["p_source_dbm"],
                "isolator": ro["isolator"],
            },
            "xy": {"f_op_hz": s["xy"]["f_op_hz"], "p_source_dbm": s["xy"]["p_source_dbm"],
                   "labels": list(s["xy"]["cases"].keys()), "cases": s["xy"]["cases"]},
            "limits": s["limits"],
            "figures": {
                "s21": f"{base}/s21_resonance.png?t={tok}",
                "vswr": f"{base}/vswr_mismatch.png?t={tok}",
                "s11": f"{base}/s11_xy.png?t={tok}",
                "profile": f"{base}/stage_power_profile.png?t={tok}",
            },
        }
        out.update(self.bench_payload(bench))
        return out

    # ---- 比特仿真（后台任务，约 10 s） -------------------------------------
    def start_qubit(self, params: dict | None = None) -> dict:
        """比特仿真：χ 用台架状态里的读出腔频率算；**g 与 n̄ 写回台架状态**，闭环读出快检沿用。"""
        from .qubit_study import run_qubit_study

        cur = self._bench_snapshot()
        cfg2, eff, notes = build_qubit_request(self.cfg, params, readout_fr_hz=float(cur["readout"]["fr_hz"]))
        bench = self._update_bench("qubit_readout", {"g_mhz": eff["g_mhz"], "nbar_demo": eff["nbar_demo"]})
        out_dir = self.ui_dir / "qubit"
        job = self._new_job("qubit")

        def work() -> None:
            try:
                job["message"] = "正在计算 Rabi / Ramsey / T1 / Qiskit / 色散读出…"
                with self.compute_lock:
                    s = run_qubit_study(cfg2, out_dir)
                res = self._qubit_result(s, eff, notes)
                res.update(self.bench_payload())
                job["result"] = res
                job["message"] = "完成"
                job["finished"] = time.time()
                job["state"] = "done"
            except Exception as exc:  # pragma: no cover - 防御
                traceback.print_exc()
                job["error"] = f"{type(exc).__name__}: {exc}"
                job["message"] = "出错"
                job["finished"] = time.time()
                job["state"] = "error"

        threading.Thread(target=work, daemon=True, name="qltwin-qubit-job").start()
        out = {"job_id": job["id"], "effective": eff, "notes": notes}
        out.update(self.bench_payload(bench))
        return out

    def _qubit_result(self, s: dict, eff: dict, notes: list[str]) -> dict:
        figs = {k: self.file_url(p) for k, p in s.get("figures", {}).items()}
        return {
            "effective": eff,
            "notes": notes,
            "rabi": {
                "freq_mhz": s["rabi"]["fit"]["freq_mhz"], "t_pi_ns": s["rabi"]["t_pi_ns"],
                "r2": s["rabi"]["fit"]["r2"], "truth_mhz": s["rabi"]["truth_mhz"],
                "freq_error_khz": s["rabi"]["freq_error_khz"],
                "leakage": s["rabi"]["max_leakage_to_level2"],
            },
            "ramsey": {
                "freq_mhz": s["ramsey"]["fit"]["freq_mhz"],
                "t2star_fit_us": s["ramsey"]["t2star_fit_us"],
                "t2star_input_us": s["ramsey"]["t2star_input_us"],
                "r2": s["ramsey"]["fit"]["r2"],
                "truth_detuning_mhz": s["ramsey"]["truth_detuning_mhz"],
            },
            "t1": {
                "t1_us": s["t1"]["fit"]["t1_us"], "r2": s["t1"]["fit"]["r2"],
                "truth_us": s["t1"]["truth_us"],
            },
            "qiskit_ramsey": {
                "freq_mhz": s["qiskit_ramsey"]["fit"]["freq_mhz"],
                "truth_detuning_mhz": s["qiskit_ramsey"]["truth_detuning_mhz"],
                "shots": s["qiskit_ramsey"]["shots"],
                "detuning_error_khz": s["qiskit_ramsey"]["detuning_error_khz"],
            },
            "readout": {k: s["readout"][k] for k in (
                "chi_mhz", "kappa_mhz", "chi_over_kappa", "nbar_demo", "separation", "fidelity_demo")},
            "figures": figs,
        }

    # ---- 闭环测试（后台任务，约 1 s；轮询审计日志得到实时事件流） -----------
    def start_workflow(self, params: dict | None = None) -> dict:
        """闭环测试：条件从台架状态派生（失谐、连接器 VSWR）；``params`` 只带测试台自己的红线和爬坡。"""
        from .workflow import run_test

        cur = self._bench_snapshot()
        cfg2, scenario, desc, run_id, eff = build_workflow_request(self.cfg, params, cur)
        # 测试台设置（红线 / 爬坡 / 保护模式）写回台架状态：链路页的 VSWR 红线也跟着走
        bench = self._update_bench("workflow", {"limits": dict(eff["limits"]), "ramp": dict(eff["ramp"]),
                                                "guarded": bool(eff["guarded"])})
        wf_dir = self.ui_dir / "workflow"
        audit_path = wf_dir / "audit" / f"{run_id}.jsonl"
        job = self._new_job("workflow", run_id=run_id, audit_path=str(audit_path))

        def work() -> None:
            try:
                job["message"] = "测试进行中…"
                with self.compute_lock:
                    res = run_test(cfg2, scenario, wf_dir, run_id=run_id, guarded=bool(eff["guarded"]))
                sd = json.loads(Path(res.report_json_path).read_text(encoding="utf-8"))
                slim = slim_run(sd)
                slim["scenario_cn"] = _SCENARIO_CN.get(scenario, scenario)
                slim["description"] = desc
                slim["figures"] = {k: self.file_url(p) for k, p in res.figures.items() if self.file_url(p)}
                slim["report_rel"] = self.rel(res.report_path)
                slim["audit_rel"] = self.rel(res.audit_path)
                slim["effective"] = eff
                job["result"] = slim
                job["message"] = "完成"
                job["finished"] = time.time()
                job["state"] = "done"
            except Exception as exc:
                traceback.print_exc()
                job["error"] = f"{type(exc).__name__}: {exc}"
                job["message"] = "出错"
                job["finished"] = time.time()
                job["state"] = "error"

        threading.Thread(target=work, daemon=True, name=f"qltwin-wf-{run_id}").start()
        out = {"job_id": job["id"], "run_id": run_id, "scenario": scenario,
               "scenario_cn": _SCENARIO_CN.get(scenario, scenario), "description": desc, "effective": eff}
        out.update(self.bench_payload(bench))
        return out

    # ---- 审计日志 ---------------------------------------------------------
    def audit_files(self) -> list[dict]:
        items: list[dict] = []
        folders = [
            (self.out / "audit", "命令行"),
            (self.ui_dir / "workflow" / "audit", "操作台"),
            (self.ui_dir / "tamper", "篡改副本"),
        ]
        for folder, kind in folders:
            if not folder.is_dir():
                continue
            for f in sorted(folder.glob("*.jsonl")):
                try:
                    v = verify_audit_log(f)
                    recs = read_audit_log(f)
                    scen = str(recs[0].get("scenario", "")) if recs else ""
                    scen_cn = _SCENARIO_CN.get(scen, scen)
                    n = len(recs)
                except Exception as exc:
                    v = {"ok": False, "n": 0, "reason": f"读取失败: {exc}", "first_bad_seq": None}
                    scen, scen_cn, n = "", "", 0
                items.append({
                    "rel": self.rel(f), "name": f.name, "kind": kind, "scenario": scen,
                    "scenario_cn": scen_cn, "n": v.get("n", n), "ok": bool(v.get("ok")),
                    "reason": v.get("reason"), "first_bad_seq": v.get("first_bad_seq"),
                    "mtime": f.stat().st_mtime,
                })
        items.sort(key=lambda x: (x["mtime"], x["name"]), reverse=True)
        return items

    def audit_records(self, rel: str) -> dict:
        p = self.resolve(rel)
        if p is None or p.suffix != ".jsonl":
            raise ValueError("找不到审计日志，或路径不在输出目录内")
        try:
            recs = read_audit_log(p)
        except Exception as exc:
            raise ValueError(f"审计日志读取失败: {exc}")
        v = verify_records(recs)
        return {
            "rel": rel, "name": p.name, "verify": v,
            "records": [dict(_fmt_event(r), ok=r.get("ok"), ts_full=str(r.get("ts", ""))) for r in recs],
        }

    def tamper(self, payload: dict) -> dict:
        rel = str(payload.get("path", ""))
        p = self.resolve(rel)
        if p is None or p.suffix != ".jsonl":
            raise ValueError("找不到审计日志，或路径不在输出目录内")
        if p.parent.name == "tamper":
            raise ValueError("不能对篡改副本再篡改，请选择原始日志")
        recs = read_audit_log(p)
        if not recs:
            raise ValueError("审计日志为空")
        want = int(payload.get("seq", 10))
        seq = min(max(want, 0), len(recs) - 1)
        orig_verify = verify_records(recs)
        tampered = copy.deepcopy(recs)
        rec = tampered[seq]
        changed = "加了一个字段 tampered=true"
        rd = rec.get("readings")
        if isinstance(rd, dict) and isinstance(rd.get("vswr_source"), (int, float)):
            old = rd["vswr_source"]
            rd["vswr_source"] = round(float(old) + 0.05, 4)
            changed = f"readings.vswr_source 从 {old} 改成 {rd['vswr_source']}"
        elif isinstance(rec.get("reason"), str):
            rec["reason"] = rec["reason"] + "（已改）"
            changed = "改写了 reason 文本"
        else:
            rec["tampered"] = True
        tamp_verify = verify_records(tampered)
        tdir = self.ui_dir / "tamper"
        tdir.mkdir(parents=True, exist_ok=True)
        tp = tdir / f"tampered-{p.name}"
        tp.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in tampered) + "\n", encoding="utf-8")
        return {"seq": seq, "changed": changed, "original": orig_verify, "tampered": tamp_verify,
                "tampered_rel": self.rel(tp), "tampered_name": tp.name}

    # ---- 报告 -------------------------------------------------------------
    def reports_list(self) -> list[dict]:
        items: list[dict] = []
        folders = [(self.out / "reports", "命令行"), (self.ui_dir / "workflow" / "reports", "操作台")]
        for folder, kind in folders:
            if not folder.is_dir():
                continue
            for md in sorted(folder.glob("*.md")):
                jp = md.with_suffix(".json")
                sd: dict = {}
                if jp.exists():
                    try:
                        sd = json.loads(jp.read_text(encoding="utf-8"))
                    except Exception:
                        sd = {}
                scen = str(sd.get("scenario", ""))
                run_id = str(sd.get("run_id", md.stem))
                items.append({
                    "rel": self.rel(md), "name": md.name, "kind": kind, "scenario": scen,
                    "scenario_cn": _SCENARIO_CN.get(scen, scen), "run_id": run_id,
                    "started_at": sd.get("started_at", ""), "mtime": md.stat().st_mtime,
                    "label": f"{_SCENARIO_CN.get(scen, scen or md.stem)} · {kind}",
                })
        items.sort(key=lambda x: (str(x.get("started_at") or ""), x["mtime"]), reverse=True)
        return items

    def report_html(self, rel: str) -> dict:
        from .report_view import render_report

        p = self.resolve(rel)
        if p is None or p.suffix != ".md":
            raise ValueError("找不到报告，或路径不在输出目录内")
        html = render_report(self.out, p)
        return {"rel": rel, "name": p.name, "html": html}


# --------------------------------------------------------------------------- #
# HTTP 服务
# --------------------------------------------------------------------------- #
class _Handler(BaseHTTPRequestHandler):
    server_version = "QLTwinUI/1.0"
    protocol_version = "HTTP/1.1"

    def station_approved(self, path):
        # Ordinary browser/server mode never exposes physical I/O.
        return False

    @property
    def state(self) -> AppState:  # type: ignore[attr-defined]
        return self.server.state  # type: ignore[attr-defined]

    def log_message(self, fmt, *args):  # noqa: D401 - 静默访问日志
        if os.environ.get("QLTWIN_UI_VERBOSE"):
            super().log_message(fmt, *args)

    # ---- 响应工具 ---------------------------------------------------------
    def _send(self, data: bytes, ctype: str, status: int = 200, cache: str = "no-store") -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; connect-src 'self'; "
                         "style-src 'self' 'unsafe-inline'; img-src 'self' data:; base-uri 'none'; "
                         "frame-ancestors 'none'; form-action 'none'")
        self.send_header("Referrer-Policy", "same-origin")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, status: int = 200) -> None:
        data = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
        self._send(data, "application/json; charset=utf-8", status)

    def _read_json(self) -> dict:
        n = int(self.headers.get("Content-Length", "0") or 0)
        if not 0 <= n <= 128 * 1024 or self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            raise ValueError("请求大小或传输方式无效")
        raw = self.rfile.read(n) if n > 0 else b"{}"
        try:
            obj = json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            raise ValueError("请求体不是合法 JSON")
        if not isinstance(obj, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return obj

    # ---- 路由 -------------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802
        try:
            self._route_get()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except ValueError as exc:
            self._json({"error": str(exc)}, 400)
        except Exception as exc:  # pragma: no cover - 防御
            traceback.print_exc()
            self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)

    def do_POST(self) -> None:  # noqa: N802
        try:
            self._route_post()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except ValueError as exc:
            self._json({"error": str(exc)}, 400)
        except Exception as exc:  # pragma: no cover - 防御
            traceback.print_exc()
            self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)

    def _route_get(self) -> None:
        u = urlparse(self.path)
        path = unquote(u.path)
        qs = parse_qs(u.query)
        if path in ("/", "/index.html"):
            return self._send((WEB_DIR / "index.html").read_bytes(), "text/html; charset=utf-8")
        if path in ("/app.js", "/style.css", "/station.js", "/station.css",
                    "/language.js", "/shell-en.js", "/console-en.js", "/station-en.js"):
            name = path[1:]
            ctype = "application/javascript; charset=utf-8" if name.endswith(".js") else "text/css; charset=utf-8"
            return self._send((WEB_DIR / name).read_bytes(), ctype)
        if path == "/api/station":
            return self._json(self.state.station.overview())
        if path == "/api/overview":
            return self._json(self.state.overview())
        if path == "/api/bench":
            return self._json(self.state.bench_payload())
        if path.startswith("/api/jobs/"):
            payload = self.state.job_payload(path.rsplit("/", 1)[-1])
            if payload is None:
                return self._json({"error": "任务不存在"}, 404)
            return self._json(payload)
        if path == "/api/audit/list":
            return self._json({"files": self.state.audit_files()})
        if path == "/api/audit":
            return self._json(self.state.audit_records((qs.get("path") or [""])[0]))
        if path == "/api/reports":
            return self._json({"reports": self.state.reports_list()})
        if path == "/api/report":
            return self._json(self.state.report_html((qs.get("path") or [""])[0]))
        if path.startswith("/files/"):
            p = self.state.resolve(path[len("/files/"):])
            if p is None:
                return self._json({"error": "文件不存在，或不在输出目录内"}, 404)
            ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            if ctype not in ("image/png", "image/jpeg", "text/plain", "text/csv", "application/json"):
                ctype = "application/octet-stream"
            if ctype.startswith("text/") or ctype.startswith("application/"):
                ctype += "; charset=utf-8"
            return self._send(p.read_bytes(), ctype, cache="no-cache")
        return self._json({"error": "not found"}, 404)

    def _route_post(self) -> None:
        path = unquote(urlparse(self.path).path)
        body = self._read_json()
        if path.startswith("/api/station/"):
            origin = self.headers.get("Origin")
            if (self.headers.get_content_type() != "application/json"
                    or origin and origin != f"http://{self.headers.get('Host')}"):
                return self._json({"error": "仅允许当前操作台的 JSON 请求"}, 403)
            action = path.removeprefix("/api/station/")
            return self._json(self.state.station.start(action, body, approved=self.station_approved(path)))
        if path == "/api/link":
            return self._json(self.state.link(body))
        if path == "/api/qubit":
            return self._json(self.state.start_qubit(body))
        if path == "/api/workflow":
            return self._json(self.state.start_workflow(body))
        if path == "/api/audit/tamper":
            return self._json(self.state.tamper(body))
        return self._json({"error": "not found"}, 404)


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def make_server(state: AppState, host: str = "127.0.0.1", port: int = 8765) -> _Server:
    srv = _Server((host, int(port)), _Handler)
    srv.state = state  # type: ignore[attr-defined]
    return srv


def serve(out_dir: str | Path = "outputs", config_path: str | Path | None = None,
          host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    """启动本地操作台并阻塞（Ctrl+C 退出）。端口被占用时自动往后找 20 个。"""
    state = AppState(out_dir, config_path)
    srv = None
    last_err: Exception | None = None
    for p in range(int(port), int(port) + 20):
        try:
            srv = make_server(state, host, p)
            port = p
            break
        except OSError as exc:
            last_err = exc
    if srv is None:
        raise RuntimeError(f"端口 {port}–{port + 19} 都被占用：{last_err}")
    url = f"http://{host}:{port}/"
    print(f"[qltwin ui] 操作台已启动：{url}")
    print(f"[qltwin ui] 输出目录：{state.out}（界面自己的运行产物在 ui/ 子目录下）")
    print("[qltwin ui] 仅监听本机；按 Ctrl+C 停止")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[qltwin ui] 已停止")
    finally:
        srv.server_close()
