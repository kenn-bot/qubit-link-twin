"""R2 集成测试：workflow --guarded 预防保护、analyze CLI、定频/跟踪对照、报告与网页 API。

全部运行于离线 mock 与临时目录；不连接真机、不下载数据、不改 outputs/ 下已提交产物。
"""
from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest

from qltwin.cli import main as cli_main
from qltwin.config import load_config
from qltwin.instruments import ReplayTransport, make_mock_transport, scpi
from qltwin.report import render_markdown
from qltwin.resonator_fit import resonator_model
from qltwin.safety import read_audit_log, verify_audit_log, verify_records
from qltwin.safety.guard import GuardShutdownError, SOFTWARE_LIMITATIONS
from qltwin.webui import build_workflow_request, default_bench, slim_run
from qltwin.workflow import _guard_callbacks, _raw_output_state, compare_readout_distance, run_test

FIXED = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)


def _cfg() -> dict:
    c = load_config()
    c["ramp"]["step_db"] = 3.0          # 缩短爬坡，保持场景结论不变
    return c


class SpyTransport:
    """包住离线 mock，记录关键安全动作；可注入 OUTP? 异常回读与中途传输故障。"""

    def __init__(self, inner, *, outp_override=None, outp_sequence=None, fail_on_query=None):
        self.inner = inner
        self.outp_override = outp_override
        self.outp_sequence = list(outp_sequence) if outp_sequence is not None else None
        self.fail_on_query = fail_on_query
        self.writes: list[str] = []
        self.queries: list[str] = []
        self.power_writes: list[float] = []
        self.off_writes = 0
        self.trip_writes = 0
        self.closed = False

    def write(self, msg: str) -> None:
        self.writes.append(msg)
        head, _, arg = msg.partition(" ")
        hu = head.upper()
        if hu == "SOUR:POW":
            self.power_writes.append(float(arg))
        elif hu == "OUTP" and arg.strip().upper() in ("OFF", "0"):
            self.off_writes += 1
        elif hu == "OUTP:INT:TRIP":
            self.trip_writes += 1
        self.inner.write(msg)

    def query(self, msg: str) -> str:
        self.queries.append(msg)
        if self.fail_on_query is not None and self.fail_on_query(msg, len(self.queries)):
            raise RuntimeError("注入的传输层故障")
        if msg.strip().upper() == "OUTP?" and self.outp_sequence:
            return self.outp_sequence.pop(0)
        if msg.strip().upper() == "OUTP?" and self.outp_override is not None:
            return self.outp_override
        return self.inner.query(msg)

    def close(self) -> None:
        self.closed = True
        self.inner.close()


def _trace_commands(res) -> list[str]:
    text = Path(res.scpi_trace).read_text(encoding="utf-8")
    return [json.loads(line)["msg"] for line in text.splitlines() if line.strip()]


def _shutdown_ok(res_or_dict) -> bool:
    sr = (res_or_dict.shutdown_report if hasattr(res_or_dict, "shutdown_report")
          else res_or_dict.get("shutdown_report")) or {}
    return bool(sr.get("output_confirmed_off") and sr.get("closed") and not sr.get("failures"))


# --------------------------------------------------------------------------- #
# 1. 预防保护：首档 / 爬坡拒绝不下发、退出关断回读、与硬件锁存严格区分
# --------------------------------------------------------------------------- #
def test_guarded_ramp_preflight_rejection_never_sends_rejected_power(tmp_path):
    c = _cfg()
    spy = SpyTransport(make_mock_transport(c))
    res = run_test(c, "nominal", tmp_path, guarded=True, clock=lambda: FIXED,
                   run_id="guarded-ramp", transport_factory=lambda _cfg: spy)

    assert res.guarded_mode is True
    assert res.sweep_executed is True and res.fit is not None
    assert len(res.guard_rejections) == 1
    rej = res.guard_rejections[0]
    assert rej["stage"].startswith("ramp[")
    assert rej["phase"] == "preflight" and rej["reason"] == "prediction_over_limit"
    assert rej["latched"] is False
    assert res.guard_stopped_stage == rej["stage"]
    # 预测拒绝：被拒档位没有 SOUR:POW，也没有任何硬件联锁动作
    assert rej["requested_power_dbm"] not in spy.power_writes
    assert spy.trip_writes == 0 and "OUTP:INT:TRIP" not in _trace_commands(res)
    assert res.trip is None
    assert res.overall_pass is False
    # 退出保护：关断 + 原始 OUTP? 回读 + 关闭，且在报告中可见
    assert res.shutdown_report is not None
    assert _shutdown_ok(res) is True
    assert res.shutdown_report["output_confirmed_off"] is True
    assert res.shutdown_report["raw_output_readback"] is False
    assert res.shutdown_report["closed"] is True and res.shutdown_failure is None
    assert spy.off_writes >= 1 and spy.closed is True
    assert scpi.SCPI["get_output"] in spy.queries

    recs = read_audit_log(res.audit_path)
    assert verify_records(recs)["ok"]
    events = [r["event"] for r in recs]
    assert "guard_step_ok" in events and "guard_rejected" in events
    assert events.index("preventive_stop") < events.index("guard_shutdown") < events.index("run_end")
    assert "interlock_triggered" not in events and "interlock_latched" not in events
    assert recs[-1]["latched"] is False and recs[-1]["shutdown_ok"] is True
    assert verify_audit_log(res.audit_path)["ok"]


def test_guarded_self_check_preflight_rejects_without_any_set_power(tmp_path):
    c = _cfg()
    c["limits"]["p_reflected_sample_max_dbm"] = -100.0   # 仅在测试副本里压低：首档预测必超
    spy = SpyTransport(make_mock_transport(c))
    res = run_test(c, "nominal", tmp_path, guarded=True, clock=lambda: FIXED,
                   run_id="guarded-selfcheck", transport_factory=lambda _cfg: spy)

    assert res.guarded_mode is True
    assert res.sweep_executed is False and res.fit is None and res.ramp_steps == []
    assert res.self_check["ok"] is False
    assert len(res.guard_rejections) == 1
    rej = res.guard_rejections[0]
    assert rej["stage"] == "self_check" and rej["phase"] == "preflight"
    assert rej["reason"] == "prediction_over_limit" and rej["latched"] is False
    assert res.guard_stopped_stage == "self_check"
    assert spy.power_writes == []                           # 首档预检拒绝不得下发
    assert spy.trip_writes == 0 and res.trip is None
    assert _shutdown_ok(res) is True
    assert res.shutdown_report["output_confirmed_off"] is True
    recs = read_audit_log(res.audit_path)
    assert verify_records(recs)["ok"]
    events = [r["event"] for r in recs]
    assert "sweep_complete" not in events and "ramp_start" not in events
    assert "interlock_triggered" not in events
    assert "guard_shutdown" in events and events[-1] == "run_end"


def test_guarded_self_check_readback_rejection_does_not_latch(tmp_path):
    """连接器故障：下行预测通过、下发后回读 VSWR 超限 → 预防拒绝，不触发硬件锁存。"""
    c = _cfg()
    spies: list[SpyTransport] = []

    def factory(cfg_sc):
        s = SpyTransport(make_mock_transport(cfg_sc))
        spies.append(s)
        return s

    res = run_test(c, "connector_fault", tmp_path, guarded=True, clock=lambda: FIXED,
                   run_id="guarded-fault", transport_factory=factory)
    spy = spies[0]

    assert res.sweep_executed is False and res.self_check["ok"] is False
    assert len(res.guard_rejections) == 1
    rej = res.guard_rejections[0]
    assert rej["stage"] == "self_check" and rej["phase"] == "readback"
    assert rej["reason"] == "limit_violation" and rej["latched"] is False
    assert res.trip is None and spy.trip_writes == 0
    assert _shutdown_ok(res) is True
    assert "预防保护" in res.diagnosis[0] and "未触发硬件联锁锁存" in res.diagnosis[1]
    recs = read_audit_log(res.audit_path)
    assert verify_records(recs)["ok"]
    assert "interlock_triggered" not in [r["event"] for r in recs]


def test_guarded_vs_classic_interlock_are_distinct(tmp_path):
    c = _cfg()
    classic = run_test(c, "nominal", tmp_path / "classic", clock=lambda: FIXED, run_id="classic-nominal")
    guarded_spy = SpyTransport(make_mock_transport(c))
    guarded = run_test(c, "nominal", tmp_path / "guarded", guarded=True, clock=lambda: FIXED,
                       run_id="guarded-nominal", transport_factory=lambda _cfg: guarded_spy)

    assert classic.guarded_mode is False and classic.guard_rejections == [] and classic.shutdown_report is None
    assert classic.trip is not None and classic.trip["instrument_status"] == "TRIPPED"
    c_events = [r["event"] for r in read_audit_log(classic.audit_path)]
    assert "interlock_triggered" in c_events and "interlock_latched" in c_events
    assert "power_change_refused" in c_events and "OUTP:INT:TRIP" in _trace_commands(classic)

    assert guarded.guarded_mode is True and guarded.trip is None
    assert all(r["latched"] is False for r in guarded.guard_rejections)
    g_events = [r["event"] for r in read_audit_log(guarded.audit_path)]
    assert "interlock_triggered" not in g_events and "interlock_latched" not in g_events
    assert "OUTP:INT:TRIP" not in _trace_commands(guarded) and guarded_spy.trip_writes == 0


# --------------------------------------------------------------------------- #
# 2. 退出保护：原始 OUTP? 回读不被 bool 强转掩盖；异常路径也关断回读
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("outp_override, expected_error", [
    ("", "UnreliableOutputReadback"),
    ("ERR", "UnreliableOutputReadback"),
    ("1", "OutputStillOn"),
])
def test_guarded_raw_outp_failure_is_visible(tmp_path, outp_override, expected_error):
    c = _cfg()
    spy = SpyTransport(make_mock_transport(c), outp_override=outp_override)
    with pytest.raises(GuardShutdownError) as exc:
        run_test(c, "nominal", tmp_path, guarded=True, clock=lambda: FIXED,
                 run_id="guarded-bad-outp", transport_factory=lambda _cfg: spy)

    rep = exc.value.report
    assert rep.output_attempted is True and rep.output_confirmed_off is False
    assert rep.closed is True and rep.ok is False
    assert any(f["step"] == "output_readback" and f["error"] == expected_error for f in rep.failures)
    assert spy.off_writes >= 1 and spy.closed is True
    assert scpi.SCPI["get_output"] in spy.queries
    recs = read_audit_log(tmp_path / "audit" / "guarded-bad-outp.jsonl")
    assert verify_records(recs)["ok"]
    expected_raw = {"": None, "ERR": "ERR", "1": True}[outp_override]
    assert any(r["event"] == "guard_shutdown_failed" and r["raw_output_readback"] == expected_raw
               for r in recs)


def test_guarded_exception_exit_still_shuts_down_and_keeps_original_error(tmp_path):
    c = _cfg()
    spy = SpyTransport(
        make_mock_transport(c),
        fail_on_query=lambda msg, _n: msg.startswith("CALC:SWE:DATA?"),
    )
    with pytest.raises(RuntimeError, match="注入的传输层故障") as exc:
        run_test(c, "nominal", tmp_path, guarded=True, clock=lambda: FIXED,
                 run_id="guarded-exc", transport_factory=lambda _cfg: spy)

    assert "shutdown_report" not in dir(exc.value) or getattr(exc.value, "shutdown_report", None) is None
    assert spy.off_writes >= 1 and scpi.SCPI["get_output"] in spy.queries and spy.closed is True
    assert spy.trip_writes == 0
    recs = read_audit_log(tmp_path / "audit" / "guarded-exc.jsonl")
    assert verify_records(recs)["ok"]
    assert recs[-1]["event"] == "guard_shutdown"
    assert recs[-1]["output_confirmed_off"] is True and recs[-1]["closed"] is True
    assert "sweep_complete" not in [r["event"] for r in recs]


# --------------------------------------------------------------------------- #
# 3. 默认模式与旧回放零回归
# --------------------------------------------------------------------------- #
def test_default_mode_and_old_replay_semantics_preserved(tmp_path):
    c = _cfg()
    base = run_test(c, "nominal", tmp_path / "base", clock=lambda: FIXED, run_id="r2-default")
    replay = run_test(c, "nominal", tmp_path / "replay", clock=lambda: FIXED, run_id="r2-replay",
                      transport_factory=lambda _cfg: ReplayTransport(base.scpi_trace))

    for r in (base, replay):
        assert r.guarded_mode is False and r.guard_rejections == [] and r.shutdown_report is None
        assert r.readout_compare is not None and r.readout_compare["symmetry_ok"] is True
        recs = read_audit_log(r.audit_path)
        assert verify_records(recs)["ok"]
        assert not any(ev.startswith("guard_") or ev == "preventive_stop"
                       for ev in (x["event"] for x in recs))
    assert base.scpi_commands == replay.scpi_commands
    assert base.fit.to_dict() == replay.fit.to_dict()
    assert [s.to_dict() for s in base.ramp_steps] == [s.to_dict() for s in replay.ramp_steps]
    assert base.trip["stage"] == replay.trip["stage"]


# --------------------------------------------------------------------------- #
# 4. 定频/跟踪读出距离对照
# --------------------------------------------------------------------------- #
def test_compare_readout_distance_fixed_drive_symmetry_and_caveat():
    c = _cfg()
    cmp = compare_readout_distance(c)
    assert cmp["symmetry_ok"] is True and len(cmp["rows"]) == 3
    assert len({r["offset_mhz"] for r in cmp["rows"]}) == 3
    for r in cmp["rows"]:
        assert r["fixed_drive_mhz"] == pytest.approx(cmp["drive_mhz"], rel=1e-12)
        assert r["tracked_drive_mhz"] == pytest.approx(cmp["drive_mhz"], rel=1e-12)
        assert r["fixed_probe_mhz"] == pytest.approx(cmp["probe_mhz"], rel=1e-12)
    by = {r["offset_mhz"]: r for r in cmp["rows"]}
    assert by[0.0]["fixed_detuning_mhz"] == pytest.approx(0.0, abs=1e-9)
    assert by[12.0]["fixed_detuning_mhz"] == pytest.approx(12.0, abs=1e-9)
    assert by[-12.0]["fixed_detuning_mhz"] == pytest.approx(-12.0, abs=1e-9)
    assert by[-12.0]["fixed_separation"] == pytest.approx(by[12.0]["fixed_separation"], abs=1e-9)
    assert by[0.0]["fixed_separation"] > by[12.0]["fixed_separation"]
    assert by[0.0]["tracked_separation"] == pytest.approx(by[12.0]["tracked_separation"], abs=1e-9)
    assert "不是实测读出保真度" in cmp["note"] and "固定驱动" in cmp["model"]


# --------------------------------------------------------------------------- #
# 5. 报告与网页 API 呈现保护模式开关、拒绝摘要与读出对照
# --------------------------------------------------------------------------- #
def test_report_and_webui_present_guarded_mode_and_compare(tmp_path):
    c = _cfg()
    res = run_test(c, "nominal", tmp_path, guarded=True, clock=lambda: FIXED,
                   run_id="guarded-ui", transport_factory=lambda _cfg: SpyTransport(make_mock_transport(c)))
    md = render_markdown(res, tmp_path)
    assert "## 8. 保护模式与定频/跟踪读出对照" in md
    assert "预防拒绝 ≠ 硬件联锁锁存" in md
    assert "output_confirmed_off = True" in md and "closed = True" in md
    assert "symmetry_ok = True" in md and "不是实测读出保真度" in md
    assert SOFTWARE_LIMITATIONS[0] in md
    assert "`preventive_stop`" in md and "`guard_shutdown`" in md

    bench = default_bench(c)
    assert bench["workflow"]["guarded"] is False
    cfg2, scenario, desc, _rid, eff = build_workflow_request(c, {"guarded": True}, bench, now=FIXED)
    assert scenario == "nominal"
    assert cfg2["interlock"]["guarded_default"] is True
    assert eff["guarded"] is True and "预防保护模式" in desc
    cfg3, _, desc3, _, eff3 = build_workflow_request(c, {}, bench, now=FIXED)
    assert eff3["guarded"] is False and "预防保护模式" not in desc3

    slim = slim_run(res.summary_dict())
    assert slim["guarded_mode"] is True
    assert slim["guard_rejections"] == res.guard_rejections
    assert slim["shutdown_report"] == res.shutdown_report
    assert slim["readout_compare"] == res.readout_compare
    assert len(slim["readout_compare"]["rows"]) == 3
    # 网页静态资源含保护模式开关与对照卡片
    web = Path(__file__).resolve().parents[1] / "src" / "qltwin" / "web"
    assert 'id="lb-guarded"' in (web / "index.html").read_text(encoding="utf-8")
    assert 'id="lab-compare-card"' in (web / "index.html").read_text(encoding="utf-8")
    js = (web / "app.js").read_text(encoding="utf-8")
    assert "lb-guarded" in js and "lab-compare-card" in js and "readout_compare" in js


# --------------------------------------------------------------------------- #
# 6. CLI：workflow --guarded 与 analyze 本地 .s2p 分析
# --------------------------------------------------------------------------- #
def test_cli_workflow_guarded_and_default(tmp_path):
    gdir = tmp_path / "cli_guarded"
    assert cli_main(["workflow", "--scenario", "nominal", "--guarded", "--out", str(gdir)]) == 0
    gjs = [p for p in sorted((gdir / "reports").glob("*.json")) if not p.name.endswith(".sha256.json")]
    assert len(gjs) == 1
    d = json.loads(gjs[0].read_text(encoding="utf-8"))
    assert d["guarded_mode"] is True and len(d["guard_rejections"]) >= 1
    assert all(r["latched"] is False for r in d["guard_rejections"])
    assert _shutdown_ok(d) is True and d["shutdown_report"]["output_confirmed_off"] is True
    assert d["readout_compare"]["symmetry_ok"] is True
    assert d["trip"] is None
    assert verify_audit_log(d["audit_path"])["ok"]
    assert "保护模式：受保护" in Path(d["report_path"]).read_text(encoding="utf-8")

    ddir = tmp_path / "cli_default"
    assert cli_main(["workflow", "--scenario", "nominal", "--out", str(ddir)]) == 0
    djs = [p for p in sorted((ddir / "reports").glob("*.json")) if not p.name.endswith(".sha256.json")]
    assert len(djs) == 1
    d0 = json.loads(djs[0].read_text(encoding="utf-8"))
    assert d0["guarded_mode"] is False and d0["guard_rejections"] == []
    assert d0["shutdown_report"] is None and d0["trip"]["instrument_status"] == "TRIPPED"


def _write_s2p(path: Path, freq_hz: np.ndarray, s21: np.ndarray) -> None:
    """写单行九列 Touchstone .s2p 合成夹具；S21 != S12，便于核对方向。"""
    n = len(freq_hz)
    s12 = np.full(n, 0.15 * np.exp(1j * np.deg2rad(-120.0)))
    s11 = np.full(n, 0.30 * np.exp(1j * 0.3))
    s22 = np.full(n, 0.25 * np.exp(1j * -0.5))
    lines = ["# GHz S MA R 50", "! synthetic fixture, not measured data"]
    for k in range(n):
        vals = []
        for c in (s11[k], s21[k], s12[k], s22[k]):
            vals.extend((f"{abs(c):.12e}", f"{np.degrees(np.angle(c)):.12e}"))
        lines.append(" ".join([f"{freq_hz[k] / 1e9:.12e}"] + vals))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_cli_analyze_local_s2p_and_reject_bad_input(tmp_path, capsys):
    f = np.linspace(6.6e9, 7.4e9, 201)
    s21 = resonator_model(f, gain=1.0, phase0_rad=0.0, delay_ns=0.0,
                          fr_hz=7.0e9, qi=50000.0, qc=2500.0)
    s2p = tmp_path / "notch.s2p"
    _write_s2p(s2p, f, s21)
    out = tmp_path / "analyze_out"

    assert cli_main(["analyze", str(s2p), "--out", str(out)]) == 0
    payload = json.loads((out / "tmp" / "analyze" / "analyze-notch.json").read_text(encoding="utf-8"))
    assert payload["n_points"] == 201
    assert payload["frequency_unit"] == "ghz" and payload["data_format"] == "ma"
    assert payload["z0_port1_ohm"] == pytest.approx(50.0)
    assert "单行九列" in payload["scope"] and "第一端口" in payload["z0_note"]
    assert "未与 S12 转置" in payload["s21_direction"]
    assert payload["hardware_verified"] is False
    assert payload["s21_first"][0] == pytest.approx(s21[0].real, abs=1e-8)
    assert payload["s21_first"][1] == pytest.approx(s21[0].imag, abs=1e-8)
    assert payload["s12_first"][0] == pytest.approx(0.15 * np.cos(np.deg2rad(-120.0)), abs=1e-8)
    assert payload["fit"]["fr_hz"] == pytest.approx(7.0e9, abs=1e6)
    assert payload["fit"]["fit_rms_db"] < 0.05
    printed = capsys.readouterr().out
    assert "Z0(端口1)" in printed and "非实测验证" in printed

    bad = tmp_path / "bad.s2p"
    bad.write_text("# GHz S MA R 50\n1.0 0.1 0.2\n", encoding="utf-8")
    assert cli_main(["analyze", str(bad), "--out", str(out)]) == 2
    assert cli_main(["analyze", str(tmp_path / "missing.s2p"), "--out", str(out)]) == 2


# --------------------------------------------------------------------------- #
# 7. 豆包首审前 P1 关闭与严格 JSON 回归
# --------------------------------------------------------------------------- #
def _trace_entries(res) -> list[dict]:
    return [json.loads(line) for line in Path(res.scpi_trace).read_text(encoding="utf-8").splitlines() if line.strip()]


def test_guarded_self_check_reads_only_with_verified_output_on(tmp_path):
    """自检在输出 ON 且原始 OUTP? 确认为 ON 后才读 VSWR/S21；顺序与经典模式一致。"""
    c = _cfg()
    spy = SpyTransport(make_mock_transport(c))
    res = run_test(c, "nominal", tmp_path, guarded=True, clock=lambda: FIXED,
                   run_id="guarded-outp-order", transport_factory=lambda _cfg: spy)
    entries = _trace_entries(res)
    first_vswr = next(i for i, e in enumerate(entries) if e["msg"] == scpi.SCPI["read_vswr"])
    on_before = [i for i, e in enumerate(entries[:first_vswr])
                 if e["dir"] == "W" and e["msg"] == scpi.SCPI["set_output"].format(state="ON")]
    outp_confirm = [i for i, e in enumerate(entries[:first_vswr])
                    if e["dir"] == "Q" and e["msg"] == scpi.SCPI["get_output"] and e["resp"] == "1"]
    assert on_before and outp_confirm and outp_confirm[-1] < first_vswr
    assert res.self_check["ok"] is True

    # 若输出确认失败，读数不得发生，按 readback_error 拒绝且不锁存
    bad = SpyTransport(make_mock_transport(c), outp_sequence=["ERR", "0"])
    res2 = run_test(c, "nominal", tmp_path / "outp_err", guarded=True, clock=lambda: FIXED,
                    run_id="guarded-outp-err", transport_factory=lambda _cfg: bad)
    assert res2.sweep_executed is False and res2.self_check["ok"] is False
    assert len(res2.guard_rejections) == 1
    rej = res2.guard_rejections[0]
    assert rej["stage"] == "self_check" and rej["phase"] == "readback" and rej["reason"] == "readback_error"
    assert rej["latched"] is False and res2.trip is None
    assert scpi.SCPI["read_vswr"] not in [e["msg"] for e in _trace_entries(res2)]
    assert _shutdown_ok(res2) is True


def test_config_without_qubit_section_still_runs(tmp_path):
    """旧 run_test 只在实际有 qubit 段时才碰比特读出；无 qubit 段不得新增硬依赖。"""
    c = _cfg()
    del c["qubit"]
    d = tmp_path / "no_qubit"
    res = run_test(c, "nominal", d, clock=lambda: FIXED, run_id="no-qubit-default")
    assert res.readout_compare is None and len(res.judgements) == 5
    assert res.fit is not None and res.trip is not None
    assert verify_audit_log(res.audit_path)["ok"]

    g = tmp_path / "no_qubit_guarded"
    gres = run_test(c, "nominal", g, guarded=True, clock=lambda: FIXED, run_id="no-qubit-guarded")
    assert gres.readout_compare is None and gres.guarded_mode is True
    assert verify_audit_log(gres.audit_path)["ok"]


def test_all_json_outputs_are_strict_json_without_nan_infinity(tmp_path):
    """严格 JSON 校验：任何 .json / .jsonl 中不得出现 NaN / Infinity token。"""
    def _reject(token):
        raise AssertionError(f"非法 JSON 数值 token: {token}")

    c = _cfg()
    run_test(c, "nominal", tmp_path / "default", clock=lambda: FIXED, run_id="strict-default")
    run_test(c, "nominal", tmp_path / "guarded", guarded=True, clock=lambda: FIXED,
             run_id="strict-guarded", transport_factory=lambda _cfg: SpyTransport(make_mock_transport(c)))
    c["limits"]["p_reflected_sample_max_dbm"] = -100.0
    run_test(c, "nominal", tmp_path / "preflight", guarded=True, clock=lambda: FIXED,
             run_id="strict-preflight", transport_factory=lambda _cfg: SpyTransport(make_mock_transport(c)))

    files = sorted(p for p in tmp_path.rglob("*") if p.suffix in (".json", ".jsonl"))
    assert len(files) >= 10
    for p in files:
        text = p.read_text(encoding="utf-8")
        if p.suffix == ".jsonl":
            for line in text.splitlines():
                if line.strip():
                    json.loads(line, parse_constant=_reject)
        else:
            json.loads(text, parse_constant=_reject)


def test_cli_respects_guarded_default_in_config(tmp_path):
    """CLI 不传 --guarded 时应读取配置 interlock.guarded_default，而非恒定覆盖为 False。"""
    cfg_path = tmp_path / "guarded_default.json"
    c = _cfg()
    c["interlock"]["guarded_default"] = True
    cfg_path.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "cli_cfg_guarded"
    assert cli_main(["workflow", "--scenario", "nominal", "--config", str(cfg_path), "--out", str(out)]) == 0
    js = [p for p in sorted((out / "reports").glob("*.json")) if not p.name.endswith(".sha256.json")]
    assert len(js) == 1
    d = json.loads(js[0].read_text(encoding="utf-8"))
    assert d["guarded_mode"] is True and len(d["guard_rejections"]) >= 1
    assert d["trip"] is None and _shutdown_ok(d) is True


def test_raw_output_state_strips_and_keeps_unknown_values():
    """P2-05：_raw_output_state 已 strip()（" 1 " 是 ON），未知值显式归为 unknown，不猜成 OFF。"""
    class _Rack:
        def __init__(self, value):
            self.value = value
            self.calls = []

        @property
        def transport(self):
            return self

        def query(self, msg):
            self.calls.append(msg)
            return self.value

    cases = [("1", True), (" 1 ", True), ("0", False), (" 0 ", False),
             ("", None), (None, None), ("1.0", "1.0"), ("0.0", "0.0"), ("ERR", "ERR")]
    for value, expected in cases:
        rack = _Rack(value)
        assert _raw_output_state(rack) == expected
        assert rack.calls == [scpi.SCPI["get_output"]]


def test_config_with_qubit_but_no_readout_section_still_runs(tmp_path):
    """P2-06：qubit 段存在但缺 readout 子段时，与 compare_readout_distance 一致跳过读出快检。"""
    c = _cfg()
    del c["qubit"]["readout"]
    assert compare_readout_distance(c) is None
    res = run_test(c, "nominal", tmp_path / "no_readout", clock=lambda: FIXED, run_id="no-readout-default")
    assert res.readout_compare is None and len(res.judgements) == 5
    assert res.fit is not None and res.trip is not None
    assert verify_audit_log(res.audit_path)["ok"]

    gres = run_test(c, "nominal", tmp_path / "no_readout_guarded", guarded=True,
                    clock=lambda: FIXED, run_id="no-readout-guarded",
                    transport_factory=lambda _cfg: SpyTransport(make_mock_transport(c)))
    assert gres.readout_compare is None and len(gres.judgements) == 5
    assert gres.guarded_mode is True and _shutdown_ok(gres) is True
    assert verify_audit_log(gres.audit_path)["ok"]


def test_guard_callbacks_shared_factory_enforces_output_on():
    """P2-04：自检与爬坡共用 _guard_callbacks；enable_output 仅控制是否使能输出，读数前均确认 OUTP?。"""
    class _Est:
        def estimate(self, p, f):
            class _E:
                p_forward_sample_dbm = -50.0
                p_reflected_sample_dbm = -60.0
                gamma_abs = 0.1
                s21_model_db = -20.0
            return _E()

    class _Rack:
        def __init__(self, outp="1"):
            self.outp = outp
            self.events = []

        def output(self, on):
            self.events.append(("output", on))

        @property
        def transport(self):
            return self

        def query(self, msg):
            self.events.append(("query", msg))
            return self.outp

        def read_vswr(self):
            self.events.append(("vswr",))
            return 1.2

        def read_s21_db(self):
            self.events.append(("s21",))
            return -20.0

    est = _Est()
    predict, readback = _guard_callbacks(est, _Rack(), stage="自检", enable_output=True)
    pred = predict(-30.0, 7e9)
    assert pred.p_forward_sample_dbm == -50.0 and pred.p_reflected_sample_dbm == -60.0
    rack_on = _Rack()
    _, rb_on = _guard_callbacks(est, rack_on, stage="自检", enable_output=True)
    rd = rb_on(-30.0, 7e9)
    assert rd.vswr_source == 1.2 and rd.model_residual_db == pytest.approx(0.0)
    assert ("output", True) in rack_on.events
    assert rack_on.events.index(("output", True)) < rack_on.events.index(("query", scpi.SCPI["get_output"]))
    assert rack_on.events.index(("query", scpi.SCPI["get_output"])) < rack_on.events.index(("vswr",))

    rack_ramp = _Rack()
    _, rb_ramp = _guard_callbacks(est, rack_ramp, stage="爬坡", enable_output=False)
    assert rb_ramp(-27.0, 7e9).vswr_source == 1.2
    assert ("output", True) not in rack_ramp.events

    rack_bad = _Rack("ERR")
    _, rb_bad = _guard_callbacks(est, rack_bad, stage="爬坡", enable_output=False)
    with pytest.raises(RuntimeError, match="爬坡读数前输出未确认 ON"):
        rb_bad(-27.0, 7e9)
    assert ("vswr",) not in rack_bad.events
