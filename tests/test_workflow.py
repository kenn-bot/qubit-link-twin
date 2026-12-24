"""闭环工作流端到端测试：三个场景、回放一致性、确定性、报告与审计产物。"""
from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest

from qltwin.cli import main as cli_main
from qltwin.config import load_config
from qltwin.instruments import ReplayTransport
from qltwin.safety import read_audit_log, verify_audit_log, verify_records
from qltwin.workflow import design_twin, diagnose, judge_resonance, readout_fidelity_check, run_test

FIXED = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def cfg():
    c = load_config()
    c["ramp"]["step_db"] = 3.0          # 缩短爬坡档位，结论不变（触发点只会有 ±3 dB 粒度）
    return c


@pytest.fixture(scope="module")
def out_root(tmp_path_factory):
    return tmp_path_factory.mktemp("qltwin_workflow")


@pytest.fixture(scope="module")
def nominal(cfg, out_root):
    return run_test(cfg, "nominal", out_root, clock=lambda: FIXED, run_id="nominal-fixed")


@pytest.fixture(scope="module")
def detuned(cfg, out_root):
    return run_test(cfg, "detuned", out_root, clock=lambda: FIXED, run_id="detuned-fixed")


@pytest.fixture(scope="module")
def fault(cfg, out_root):
    return run_test(cfg, "connector_fault", out_root, clock=lambda: FIXED, run_id="fault-fixed")


def test_nominal_scenario_passes_and_trips_on_reflection(nominal, out_root):
    res = nominal
    assert res.scenario == "nominal"
    assert res.instrument_idn.startswith("QLTWIN,MOCK-VNA")
    assert res.sweep_executed and res.fit is not None and res.sweep_hz is not None
    assert len(res.sweep_hz) == 801 and res.s21_meas.shape == res.sweep_hz.shape

    # 拟合与判定
    fit = res.fit
    assert fit.fr_hz == pytest.approx(7.0e9, abs=0.5e6)
    assert 45000 < fit.qi < 60000
    assert 2300 < fit.qc < 2700
    assert fit.fit_rms_db < 0.15
    assert res.overall_pass is True
    assert all(j.ok for j in res.judgements)
    assert [j.criterion for j in res.judgements][0].startswith("谐振中心频率")
    assert any("各项指标合格" in d for d in res.diagnosis)

    # 爬坡：前面全合格，最后一档因样品面反射功率超限触发联锁
    assert len(res.ramp_steps) >= 10
    assert all(s.ok for s in res.ramp_steps[:-1])
    last = res.ramp_steps[-1]
    assert not last.ok and last.violations == ["P_REFLECTED_SAMPLE"]
    assert last.p_reflected_sample_dbm > -55.0
    assert last.p_forward_sample_dbm < -45.0            # 前向没超，超的是反射
    assert res.trip_step_index == len(res.ramp_steps) - 1
    assert 7.0 <= last.p_source_dbm <= 10.0             # 反射限 −55 dBm 对应源功率约 +7~+9 dBm
    trip = res.trip
    assert trip["stage"] == f"ramp[{res.trip_step_index}]"
    assert trip["instrument_status"] == "TRIPPED" and trip["output_on"] is False
    assert trip["power_dbm"] == pytest.approx(-60.0)
    assert trip["refusal"] is not None and trip["refusal"]["error_type"] == "InterlockActive"
    assert "P_REFLECTED_SAMPLE" in trip["reason"]

    # 审计：哈希链完整、事件齐全、按时间顺序
    audit_path = Path(res.audit_path)
    recs = read_audit_log(audit_path)
    v = verify_records(recs)
    assert v["ok"] and v["n"] == len(recs) > 20
    assert res.audit_verify["ok"] and res.audit_verify["n"] == len(recs)
    events = [r["event"] for r in recs]
    for name in ("run_start", "self_check", "sweep_complete", "fit_result", "judgement",
                 "diagnosis", "ramp_start", "interlock_triggered", "interlock_latched",
                 "power_change_refused", "report_generated", "run_end"):
        assert name in events, name
    assert events.index("interlock_triggered") < events.index("interlock_latched") \
        < events.index("power_change_refused") < events.index("report_generated")
    assert events[-1] == "run_end" and recs[-1]["state"] == "TRIPPED" and recs[-1]["tripped"] is True
    # 每一步爬坡都有 limit_check 记录，且最后一条是失败的
    checks = [r for r in recs if r["event"] == "limit_check" and r["stage"].startswith("ramp[")]
    assert len(checks) == len(res.ramp_steps)
    assert checks[-1]["ok"] is False

    # 报告 + 数据 + 图 + 校验和
    report = Path(res.report_path)
    assert report.exists() and res.report_path.endswith("nominal-fixed.md")
    text = report.read_text(encoding="utf-8")
    for kw in ("结论", "扫频", "合格判定", "诊断", "安全联锁", "审计日志", "局限",
               "interlock_triggered", "power_change_refused"):
        assert kw in text, kw
    assert "GHz" in text and "TRIPPED" in text
    rj = json.loads(Path(res.report_json_path).read_text(encoding="utf-8"))
    assert rj["overall_pass"] is True and rj["scenario"] == "nominal"
    assert len(rj["ramp_steps"]) == len(res.ramp_steps)
    sidecar = json.loads((out_root / "reports" / "nominal-fixed.sha256.json").read_text(encoding="utf-8"))
    assert sidecar["report_sha256"] == hashlib.sha256(report.read_bytes()).hexdigest()
    assert sidecar["report_json_sha256"] == hashlib.sha256(Path(res.report_json_path).read_bytes()).hexdigest()

    assert set(res.figures) == {"s21_fit", "power_ramp"}
    for p in res.figures.values():
        assert Path(p).exists() and Path(p).stat().st_size > 10_000
    assert Path(res.data_files["sweep_csv"]).exists() and Path(res.data_files["ramp_csv"]).exists()
    assert len(Path(res.data_files["sweep_csv"]).read_text(encoding="utf-8").splitlines()) == 802
    assert len(Path(res.data_files["ramp_csv"]).read_text(encoding="utf-8").splitlines()) == len(res.ramp_steps) + 1

    # SCPI 轨迹与交互条数
    trace = Path(res.scpi_trace)
    assert trace.exists() and res.scpi_commands > 50
    first = json.loads(trace.read_text(encoding="utf-8").splitlines()[0])
    assert first == {"dir": "Q", "msg": "*IDN?", "resp": res.instrument_idn}


def test_detuned_scenario_fails_frequency_and_trips_on_forward_power(detuned):
    res = detuned
    assert res.sweep_executed and res.fit is not None
    assert res.fit.fr_hz == pytest.approx(7.012e9, abs=0.8e6)
    assert res.overall_pass is False
    failed = [j for j in res.judgements if not j.ok]
    assert failed and all("谐振中心频率" in j.criterion for j in failed)
    assert any("失谐" in d for d in res.diagnosis)
    assert any("前向功率" in d for d in res.diagnosis)       # 失谐后反射变小，先撞前向限
    # 爬坡：一路到最后一档才因前向功率超限触发
    assert res.ramp_steps[-1].violations == ["P_FORWARD_SAMPLE"]
    assert res.ramp_steps[-1].p_source_dbm >= 15.0
    assert res.trip["stage"] == f"ramp[{res.trip_step_index}]"
    assert res.trip["refusal"]["error_type"] == "InterlockActive"
    recs = read_audit_log(res.audit_path)
    assert verify_records(recs)["ok"]
    assert any(r["event"] == "judgement" and r["overall_pass"] is False for r in recs)
    ints = [r for r in recs if r["event"] == "interlock_triggered"]
    assert len(ints) == 1 and "P_FORWARD_SAMPLE" in ints[0]["reason"]
    text = Path(res.report_path).read_text(encoding="utf-8")
    assert "不合格" in text and "失谐" in text
    assert Path(res.figures["s21_fit"]).exists() and Path(res.figures["power_ramp"]).exists()


def test_connector_fault_trips_at_self_check_without_sweep(fault):
    res = fault
    assert res.sweep_executed is False
    assert res.fit is None and res.ramp_steps == [] and res.judgements == []
    assert res.self_check["ok"] is False
    vswr_row = next(r for r in res.self_check["rules"] if r["rule"] == "VSWR_SOURCE")
    assert vswr_row["ok"] is False and vswr_row["value"] > 1.5
    assert res.trip["stage"] == "self_check"
    assert res.trip["refusal"] is not None
    assert res.overall_pass is False
    assert any("安全自检未通过" in d for d in res.diagnosis)
    recs = read_audit_log(res.audit_path)
    assert verify_records(recs)["ok"]
    events = [r["event"] for r in recs]
    assert "sweep_complete" not in events and "ramp_start" not in events
    assert events.index("self_check") < events.index("interlock_triggered") < events.index("diagnosis") \
        < events.index("report_generated")
    assert res.scpi_commands < 20                    # 没扫频、没爬坡，交互极少
    assert res.figures == {} and res.data_files == {}
    report = Path(res.report_path)
    assert report.exists()
    text = report.read_text(encoding="utf-8")
    assert "安全自检" in text or "自检" in text
    assert "未执行扫频" in text or "未扫频" in text
    rj = json.loads(Path(res.report_json_path).read_text(encoding="utf-8"))
    assert rj["sweep_executed"] is False and rj["trip"]["stage"] == "self_check"


def test_replay_reproduces_same_conclusions(cfg, nominal, out_root):
    trace = nominal.scpi_trace
    res = run_test(cfg, "nominal", out_root / "replay", clock=lambda: FIXED, run_id="nominal-replay",
                   transport_factory=lambda _cfg: ReplayTransport(trace))
    assert res.scpi_commands == nominal.scpi_commands
    assert res.fit is not None
    for key in ("fr_hz", "qi", "qc", "ql", "fit_rms_db", "delay_ns"):
        assert getattr(res.fit, key) == pytest.approx(getattr(nominal.fit, key), rel=1e-9, abs=1e-9), key
    assert res.overall_pass == nominal.overall_pass
    assert [s.to_dict() for s in res.ramp_steps] == [s.to_dict() for s in nominal.ramp_steps]
    assert res.trip["stage"] == nominal.trip["stage"]
    assert verify_audit_log(res.audit_path)["ok"]
    # 扫频数据逐字节一致
    a = Path(res.data_files["sweep_csv"]).read_text(encoding="utf-8").splitlines()[1:]
    b = Path(nominal.data_files["sweep_csv"]).read_text(encoding="utf-8").splitlines()[1:]
    assert a == b


def test_runs_are_deterministic(cfg, out_root):
    d = out_root / "determinism"
    r1 = run_test(cfg, "nominal", d, clock=lambda: FIXED, run_id="det-run")
    audit1 = Path(r1.audit_path).read_bytes()
    sweep1 = Path(r1.data_files["sweep_csv"]).read_bytes()
    r2 = run_test(cfg, "nominal", d, clock=lambda: FIXED, run_id="det-run")
    assert Path(r2.audit_path).read_bytes() == audit1
    assert Path(r2.data_files["sweep_csv"]).read_bytes() == sweep1
    assert [s.to_dict() for s in r2.ramp_steps] == [s.to_dict() for s in r1.ramp_steps]
    assert r2.fit.to_dict() == r1.fit.to_dict()


def test_readout_fidelity_check_follows_qubit_and_resonator(cfg):
    """比特仿真参数（g / n̄）+ 拟合谐振腔参数（fr / κ）→ 读出保真度快检。"""
    fit = design_twin(cfg)
    rc = readout_fidelity_check(fit, cfg)
    assert rc["kappa_mhz"] == pytest.approx(fit.kappa_hz / 1e6)
    assert rc["chi_mhz"] < 0 and rc["fidelity"] == pytest.approx(0.918, abs=0.01) and rc["fidelity"] >= 0.85
    rows = judge_resonance(fit, cfg)
    assert len(rows) == 6 and rows[-1].criterion.startswith("读出保真度") and rows[-1].ok

    # 降 g 到 40 MHz → |χ| 约按 g² 缩小（≈1/6）→ 保真度掉到 0.85 以下，其余 5 条仍合格
    c_low = copy.deepcopy(cfg)
    c_low["qubit"]["readout"]["g_mhz"] = 40.0
    rc_low = readout_fidelity_check(fit, c_low)
    assert abs(rc_low["chi_mhz"]) < 0.25 * abs(rc["chi_mhz"])
    rows_low = judge_resonance(fit, c_low)
    assert all(r.ok for r in rows_low[:-1]) and rows_low[-1].ok is False and rows_low[-1].value < 0.85
    diag = diagnose(fit, rows_low, c_low, 7.0e9)
    assert any("读出保真度不足" in m and "g/2π = 40 MHz" in m for m in diag)

    # 读出光子数 n̄ 也进保真度：光子太少区分不开，太多更好读
    c_lo = copy.deepcopy(cfg)
    c_lo["qubit"]["readout"]["nbar_demo"] = 4.0
    assert readout_fidelity_check(fit, c_lo)["fidelity"] < rc["fidelity"] < 1.0
    c_hi = copy.deepcopy(cfg)
    c_hi["qubit"]["readout"]["nbar_demo"] = 16.0
    assert readout_fidelity_check(fit, c_hi)["fidelity"] > rc["fidelity"]

    # 谐振腔失谐（拟合到 7.012 GHz）→ 失谐 Δ 变大 → |χ| 变小（用的是拟合 fr，不是配置真值）
    c_det = copy.deepcopy(cfg)
    c_det["resonator"]["fr_hz"] = 7.012e9
    rc_det = readout_fidelity_check(design_twin(c_det), cfg)
    assert rc_det["fr_hz"] == pytest.approx(7.012e9) and abs(rc_det["chi_mhz"]) < abs(rc["chi_mhz"])

    # 没有 min_readout_fidelity 规格 / 没有 qubit 配置时不加这条
    c_nospec = copy.deepcopy(cfg)
    del c_nospec["resonance_spec"]["min_readout_fidelity"]
    assert len(judge_resonance(fit, c_nospec)) == 5
    c_noq = copy.deepcopy(cfg)
    del c_noq["qubit"]
    assert len(judge_resonance(fit, c_noq)) == 5


def test_workflow_fails_when_readout_fidelity_below_spec(cfg, tmp_path):
    """谐振腔完全合格、但比特读出耦合 g 太弱 → 闭环测试台整单不合格（读出快检是第 6 条判据）。"""
    c = copy.deepcopy(cfg)
    c["qubit"]["readout"]["g_mhz"] = 40.0
    res = run_test(c, "nominal", tmp_path, clock=lambda: FIXED, run_id="lowg-fixed")
    assert res.sweep_executed and res.fit is not None and res.overall_pass is False
    bad = [j for j in res.judgements if not j.ok]
    assert [j.criterion for j in bad] == ["读出保真度（色散读出快检）"]
    assert bad[0].value < 0.85 and "g/2π = 40 MHz" in bad[0].message and "κ/2π" in bad[0].message
    assert any("读出保真度不足" in d for d in res.diagnosis)
    assert res.ramp_steps and res.trip is not None and res.trip["stage"].startswith("ramp[")
    text = Path(res.report_path).read_text(encoding="utf-8")
    assert "读出保真度" in text and "不合格" in text
    recs = read_audit_log(res.audit_path)
    assert verify_records(recs)["ok"]
    js = next(r for r in recs if r["event"] == "judgement")
    assert [x["criterion"] for x in js["rows"] if not x["ok"]] == ["读出保真度（色散读出快检）"]
    rs = next(r for r in recs if r["event"] == "run_start")
    assert rs["qubit_readout"]["g_mhz"] == 40.0 and rs["readout_fidelity_spec"] == 0.85


def test_verify_audit_cli(nominal, out_root, tmp_path):
    assert cli_main(["verify-audit", str(nominal.audit_path)]) == 0
    assert cli_main(["verify-audit", str(out_root / "audit")]) == 0
    bad = tmp_path / "bad.jsonl"
    lines = Path(nominal.audit_path).read_text(encoding="utf-8").splitlines()
    rec = json.loads(lines[3])
    rec["stage"] = "tampered"
    lines[3] = json.dumps(rec, ensure_ascii=False)
    bad.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert cli_main(["verify-audit", str(bad)]) == 1
    assert cli_main(["verify-audit", str(tmp_path / "missing.jsonl")]) == 1
    empty = tmp_path / "empty_dir"
    empty.mkdir()
    assert cli_main(["verify-audit", str(empty)]) == 2
