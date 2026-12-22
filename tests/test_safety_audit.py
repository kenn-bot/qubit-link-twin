"""安全联锁与哈希链审计日志的单元测试。"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from qltwin.config import load_config
from qltwin.instruments import ReadoutRack, make_mock_transport
from qltwin.safety import (
    AuditLog, Readings, SafetyInterlock, SafetyLimits, SafetyViolation, evaluate_limits,
    read_audit_log, verify_audit_log, verify_records,
)

FIXED = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def cfg():
    return load_config()


def _readings(**kw):
    base = dict(freq_hz=7e9, p_source_dbm=0.0, vswr_source=1.1, s21_meas_db=-20.0,
                p_forward_sample_dbm=-50.0, p_reflected_sample_dbm=-58.0,
                gamma_abs_est=0.05, model_residual_db=0.01)
    base.update(kw)
    return Readings(**base)


def test_evaluate_limits_boundaries_and_nan():
    lim = SafetyLimits()
    rows = evaluate_limits(_readings(), lim)
    assert [r.rule for r in rows] == ["VSWR_SOURCE", "P_FORWARD_SAMPLE", "P_REFLECTED_SAMPLE"]
    assert all(r.ok for r in rows)

    # 恰好等于阈值算合格（≤）
    rows = evaluate_limits(_readings(vswr_source=1.5, p_forward_sample_dbm=-45.0,
                                     p_reflected_sample_dbm=-55.0), lim)
    assert all(r.ok for r in rows)

    rows = evaluate_limits(_readings(vswr_source=1.51, p_forward_sample_dbm=-44.9,
                                     p_reflected_sample_dbm=-54.9), lim)
    assert [r.ok for r in rows] == [False, False, False]
    assert rows[0].margin < 0

    # NaN 一律 fail-safe
    rows = evaluate_limits(_readings(vswr_source=float("nan"), p_forward_sample_dbm=float("nan"),
                                     p_reflected_sample_dbm=float("nan")), lim)
    assert not any(r.ok for r in rows)

    lim2 = SafetyLimits.from_config({"limits": {"vswr_source_max": 2.0, "p_forward_sample_max_dbm": -30.0,
                                                "p_reflected_sample_max_dbm": -40.0}})
    assert lim2.vswr_source_max == 2.0 and lim2.p_forward_sample_max_dbm == -30.0


def test_audit_hash_chain_and_tamper_detection(tmp_path):
    path = tmp_path / "audit.jsonl"
    with AuditLog(path, run_id="r1", clock=lambda: FIXED) as log:
        log.append("run_start", scenario="nominal")
        log.append("limit_check", stage="ramp[0]", ok=True, value=1.1)
        log.append("interlock_triggered", stage="ramp[1]", rules=["VSWR_SOURCE"])
        log.append("run_end", state="TRIPPED")
        recs = log.records
        with pytest.raises(ValueError):
            log.append("bad", seq=99)
        with pytest.raises(ValueError):
            log.append("bad", hash="x")
    assert [r["seq"] for r in recs] == [0, 1, 2, 3]
    assert recs[0]["prev_hash"] == "0" * 64
    assert recs[1]["prev_hash"] == recs[0]["hash"]
    v = verify_records(recs)
    assert v["ok"] and v["n"] == 4 and v["first_bad_seq"] is None
    assert verify_audit_log(path)["ok"]

    # 改内容 → 在对应 seq 处断
    bad = [dict(r) for r in recs]
    bad[1]["value"] = 0.9
    v = verify_records(bad)
    assert not v["ok"] and v["first_bad_seq"] == 1 and "hash" in v["reason"]
    # 删一条 → seq 不连续
    v = verify_records(recs[:2] + recs[3:])
    assert not v["ok"] and v["first_bad_seq"] == 2
    # 调换顺序 → prev_hash 断链
    v = verify_records([recs[1], recs[0], recs[2], recs[3]])
    assert not v["ok"] and v["first_bad_seq"] == 0
    # 末尾追加伪造记录（不重算链）→ 断在伪造那条
    forged = dict(recs[-1])
    forged["seq"] = 4
    forged["hash"] = "f" * 64
    v = verify_records(recs + [forged])
    assert not v["ok"] and v["first_bad_seq"] == 4

    # 磁盘文件被篡改也能查出来
    tampered = tmp_path / "tampered.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    tampered.write_text("\n".join(lines[:2] + [lines[2].replace("VSWR_SOURCE", "P_FORWARD_SAMPLE")] + lines[3:]) + "\n",
                        encoding="utf-8")
    v = verify_audit_log(tampered)
    assert not v["ok"] and v["first_bad_seq"] == 2
    assert len(read_audit_log(tampered)) == 4
    # 坏文件
    broken = tmp_path / "broken.jsonl"
    broken.write_text("not json\n", encoding="utf-8")
    assert not verify_audit_log(broken)["ok"]


class _DeadRack:
    """联锁指令不生效的坏仪器（用于验证 SafetyViolation）。"""
    def trigger_interlock(self):
        pass
    def interlock_status(self):
        return "NORMAL"
    def get_output(self):
        return True
    def get_power(self):
        return -10.0


class _BypassRack:
    """假装锁存，但锁存后仍能改功率的坏仪器。"""
    def __init__(self):
        self.status = "NORMAL"
        self.out = True
        self.p = -10.0
    def trigger_interlock(self):
        self.status, self.out, self.p = "TRIPPED", False, -60.0
    def interlock_status(self):
        return self.status
    def get_output(self):
        return self.out
    def get_power(self):
        return self.p
    def set_power(self, dbm):
        self.p = dbm        # 居然成功了！


def test_interlock_trips_latches_and_refuses(cfg, tmp_path):
    path = tmp_path / "audit.jsonl"
    audit = AuditLog(path, run_id="trip", clock=lambda: FIXED)
    transport = make_mock_transport(cfg)
    rack = ReadoutRack(transport)
    rack.set_frequency(7e9)
    rack.set_power(-10.0)
    rack.output(True)
    il = SafetyInterlock(SafetyLimits(), rack, audit, min_power_dbm=-60.0)

    rd = _readings(p_reflected_sample_dbm=-50.0, p_source_dbm=10.0)
    ok, rows = il.evaluate(rd, stage="ramp[10]", extra={"p_source_dbm": 10.0})
    assert not ok and [r.rule for r in rows if not r.ok] == ["P_REFLECTED_SAMPLE"]
    snap = il.trip(rd, rows, stage="ramp[10]", attempted_power_dbm=11.0)
    assert il.state == "TRIPPED" and il.tripped
    assert snap["instrument_status"] == "TRIPPED" and snap["output_on"] is False
    assert snap["power_dbm"] == pytest.approx(-60.0)
    assert snap["refusal"] is not None and "attempted_power_dbm" in snap["refusal"]
    # 仪器真的锁住了
    assert rack.interlock_status() == "TRIPPED"
    assert rack.get_output() is False
    assert rack.get_power() == pytest.approx(-60.0)
    with pytest.raises(Exception):
        rack.set_power(5.0)
    # 再次 trip 幂等
    assert il.trip(rd, rows, stage="again") == snap
    # 审计事件序列
    events = [r["event"] for r in audit.records]
    assert events == ["limit_check", "interlock_triggered", "interlock_latched", "power_change_refused"]
    assert audit.records[1]["stage"] == "ramp[10]"
    assert audit.records[2]["instrument_status"] == "TRIPPED"
    assert verify_records(audit.records)["ok"]
    audit.close()
    assert verify_audit_log(path)["ok"]
    rack.close()

    # 操作员显式复位
    audit2 = AuditLog(tmp_path / "a2.jsonl", run_id="rst", clock=lambda: FIXED)
    rack2 = ReadoutRack(make_mock_transport(cfg))
    il2 = SafetyInterlock(SafetyLimits(), rack2, audit2)
    ok, rows = il2.evaluate(_readings(), "x")
    assert ok
    with pytest.raises(ValueError):
        il2.trip(_readings(), rows, "x")        # 没违规不许 trip
    rack2.close()
    audit2.close()


def test_interlock_raises_when_latch_fails_or_bypass(tmp_path):
    # 1) 仪器没锁住
    audit = AuditLog(tmp_path / "a1.jsonl", run_id="dead", clock=lambda: FIXED)
    il = SafetyInterlock(SafetyLimits(), _DeadRack(), audit)
    rd = _readings(vswr_source=3.0)
    ok, rows = il.evaluate(rd, "self_check")
    assert not ok
    with pytest.raises(SafetyViolation):
        il.trip(rd, rows, "self_check", attempted_power_dbm=0.0)
    assert not il.tripped
    events = [r["event"] for r in audit.records]
    assert events == ["limit_check", "interlock_triggered", "interlock_latch_failed"]
    audit.close()

    # 2) 锁存后居然还能加功率
    audit2 = AuditLog(tmp_path / "a2.jsonl", run_id="bypass", clock=lambda: FIXED)
    il2 = SafetyInterlock(SafetyLimits(), _BypassRack(), audit2)
    rd2 = _readings(p_forward_sample_dbm=-30.0)
    ok, rows = il2.evaluate(rd2, "ramp[3]")
    assert not ok
    with pytest.raises(SafetyViolation):
        il2.trip(rd2, rows, "ramp[3]", attempted_power_dbm=5.0)
    events = [r["event"] for r in audit2.records]
    assert events == ["limit_check", "interlock_triggered", "interlock_latched", "interlock_bypass_detected"]
    assert not il2.tripped
    audit2.close()
