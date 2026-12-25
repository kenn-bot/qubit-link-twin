"""R1-A 保护逻辑单元测试：只用假仪器与注入的估算函数，不接真机。

重点是用调用顺序和次数断言证明：
* 预检拒绝时一次也不碰仪器；
* 合法边界（等于上限）可通过；
* 下发后复检能拒绝超限 / 非有限安全读数；
* 通信异常与关断失败可见且不覆盖原始故障；
* 正常与异常路径都执行 output(False) → get_output() → close() 恰好一次。
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from qltwin.config import load_config
from qltwin.instruments import ReadoutRack, make_mock_transport
from qltwin.instruments.transport import TransportError
from qltwin.safety import AuditLog, Readings, SafetyLimits, verify_audit_log, verify_records
from qltwin.safety.guard import (
    SOFTWARE_LIMITATIONS,
    GuardRejected,
    GuardShutdownError,
    PowerGuard,
    PowerPrediction,
    rack_readback,
)

FIXED = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)
FREQ = 7.0e9
_UNSET = object()


class FakeRack:
    """记录每一次方法调用的假仪器；可在指定步骤注入异常或任意回读值。"""

    def __init__(self, *, vswr=1.1, s21_db=-20.0, power_dbm=-60.0, output_on=False,
                 output_readback=_UNSET, fail=None):
        self.vswr = vswr
        self.s21_db = s21_db
        self.power_dbm = float(power_dbm)
        self.output_on = bool(output_on)
        self.output_readback = output_readback
        self.fail = dict(fail or {})
        self.calls: list[str] = []
        self.closed = False

    def _step(self, name: str):
        self.calls.append(name)
        if name in self.fail:
            err = self.fail[name]
            raise err() if isinstance(err, type) else err

    def set_frequency(self, hz: float) -> None:
        self._step("set_frequency")

    def set_power(self, dbm: float) -> None:
        self._step("set_power")
        self.power_dbm = float(dbm)

    def get_power(self) -> float:
        self._step("get_power")
        return self.power_dbm

    def read_vswr(self) -> float:
        self._step("read_vswr")
        return self.vswr

    def read_s21_db(self) -> float:
        self._step("read_s21_db")
        return self.s21_db

    def output(self, on: bool) -> None:
        self._step(f"output({on})")
        self.output_on = bool(on)

    def get_output(self):
        self._step("get_output")
        return self.output_on if self.output_readback is _UNSET else self.output_readback

    def close(self) -> None:
        self._step("close")
        self.closed = True


def _predict(fwd=-50.0, ref=-58.0, vswr=None):
    """注入的确定性估算函数：忽略功率，返回指定预测值。"""
    def _fn(power_dbm, freq_hz):
        return PowerPrediction(fwd, ref, vswr)
    return _fn


def _linear_predict(power_dbm, freq_hz):
    """注入的线性估算：源功率减 60/70 dB 得样品面前向/反射功率，VSWR 1.5。"""
    return PowerPrediction(power_dbm - 60.0, power_dbm - 70.0, 1.5)


def _readings(**kw):
    base = dict(freq_hz=FREQ, p_source_dbm=10.0, vswr_source=1.1, s21_meas_db=-20.0,
                p_forward_sample_dbm=-50.0, p_reflected_sample_dbm=-58.0)
    base.update(kw)
    return Readings(**base)


def _fixed_readback(rd: Readings):
    calls: list[str] = []

    def _fn(power_dbm, freq_hz):
        calls.append("readback")
        return rd
    return _fn, calls


# --------------------------------------------------------------------------- #
# 1. 预检拒绝：绝不调用 set_power
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "power,predict,limits,expected_reason",
    [
        (float("nan"), _linear_predict, None, "non_finite_request"),
        (float("inf"), _linear_predict, None, "non_finite_request"),
        (10.0, _predict(fwd=float("nan")), None, "non_finite_prediction"),
        (10.0, _predict(ref=float("-inf")), None, "non_finite_prediction"),
        (10.0, _predict(vswr=float("nan")), None, "non_finite_prediction"),
        (10.0, _linear_predict, SafetyLimits(vswr_source_max=float("nan")), "non_finite_request"),
        (10.0, _linear_predict, SafetyLimits(p_forward_sample_max_dbm=float("inf")), "non_finite_request"),
        (15.1, _linear_predict, None, "prediction_over_limit"),   # 前向 -44.9 > -45
        (15.0, _predict(fwd=-45.0, ref=-54.9, vswr=1.5), None, "prediction_over_limit"),
        (15.0, _predict(fwd=-45.0, ref=-55.0, vswr=1.51), None, "prediction_over_limit"),
        (10.0, _predict(), SafetyLimits(p_forward_sample_max_dbm=-60.0), "prediction_over_limit"),
    ],
)
def test_preflight_rejection_never_touches_instrument(power, predict, limits, expected_reason):
    rack = FakeRack()
    readback, rb_calls = _fixed_readback(_readings())
    with pytest.raises(GuardRejected) as ei:
        with PowerGuard(rack, limits=limits) as guard:
            guard.step(power, predict=predict, readback=readback, freq_hz=FREQ)
    exc = ei.value
    assert exc.stage == "preflight" and exc.reason == expected_reason
    assert rb_calls == []
    # 预检拒绝时连退出保护前的 set_power 都没有；退出保护仍执行
    assert rack.calls == ["output(False)", "get_output", "close"]
    assert rack.calls.count("set_power") == 0
    assert guard.shutdown_report is not None and guard.shutdown_report.ok


def test_prediction_exception_rejects_before_set_power():
    def _broken(power_dbm, freq_hz):
        raise RuntimeError("model diverged")

    rack = FakeRack()
    with pytest.raises(GuardRejected) as ei:
        with PowerGuard(rack) as guard:
            guard.step(10.0, predict=_broken, readback=_fixed_readback(_readings())[0], freq_hz=FREQ)
    assert ei.value.stage == "preflight" and ei.value.reason == "prediction_error"
    assert isinstance(ei.value.__cause__, RuntimeError)
    assert rack.calls == ["output(False)", "get_output", "close"]
    assert rack.calls.count("set_power") == 0


# --------------------------------------------------------------------------- #
# 2. 合法边界：等于上限可通过
# --------------------------------------------------------------------------- #
def test_equal_to_limits_passes_with_exact_call_order():
    # p=15 dBm → 预测前向 -45.0、反射 -55.0、VSWR 1.5，三项恰好等于上限
    rack = FakeRack(vswr=1.5, output_on=True)
    readback, rb_calls = _fixed_readback(_readings(vswr_source=1.5, p_forward_sample_dbm=-45.0,
                                                   p_reflected_sample_dbm=-55.0, p_source_dbm=15.0))
    with PowerGuard(rack) as guard:
        res = guard.step(15.0, predict=_linear_predict, readback=readback, freq_hz=FREQ)
    assert res.ok
    assert [r.margin for r in res.rules] == pytest.approx([0.0, 0.0, 0.0])
    assert res.requested_power_dbm == 15.0
    assert rack.calls == ["set_power", "output(False)", "get_output", "close"]
    assert rb_calls == ["readback"]
    assert rack.power_dbm == 15.0 and rack.output_on is False and rack.closed is True


def test_equal_to_limits_with_rack_readback_call_order():
    rack = FakeRack(vswr=1.5, s21_db=-20.0, output_on=True)
    with PowerGuard(rack) as guard:
        res = guard.step(15.0, predict=_linear_predict,
                         readback=lambda p, f: rack_readback(rack, _linear_predict, freq_hz=f),
                         freq_hz=FREQ)
    assert res.ok and [r.margin for r in res.rules] == pytest.approx([0.0, 0.0, 0.0])
    assert rack.calls == [
        "set_power", "get_power", "read_vswr", "read_s21_db",
        "output(False)", "get_output", "close",
    ]
    for name in ("set_power", "get_power", "read_vswr", "read_s21_db", "output(False)", "get_output", "close"):
        assert rack.calls.count(name) == 1


# --------------------------------------------------------------------------- #
# 3. 下发后复检：超限回读 / 非有限读数
# --------------------------------------------------------------------------- #
def test_readback_over_limit_rejected_and_exit_protection_runs():
    rack = FakeRack(output_on=True)
    bad = _readings(p_reflected_sample_dbm=-54.0)  # > -55，预测却是安全的 -58
    readback, rb_calls = _fixed_readback(bad)
    with pytest.raises(GuardRejected) as ei:
        with PowerGuard(rack) as guard:
            guard.step(10.0, predict=_linear_predict, readback=readback, freq_hz=FREQ)
    exc = ei.value
    assert exc.stage == "readback" and exc.reason == "limit_violation"
    assert [r.rule for r in exc.violations] == ["P_REFLECTED_SAMPLE"]
    assert exc.readings == bad and exc.predicted.p_reflected_sample_dbm == -60.0
    assert rack.calls == ["set_power", "output(False)", "get_output", "close"]
    assert rb_calls == ["readback"]
    assert rack.calls.count("set_power") == 1
    assert rack.output_on is False and rack.closed is True
    assert guard.shutdown_report is not None and guard.shutdown_report.ok


@pytest.mark.parametrize("field,bad_value", [
    ("vswr_source", float("nan")),
    ("vswr_source", float("inf")),
    ("p_forward_sample_dbm", float("nan")),
    ("p_reflected_sample_dbm", float("inf")),
    ("freq_hz", float("nan")),
    ("p_source_dbm", float("inf")),
    ("s21_meas_db", float("nan")),
])
def test_non_finite_readback_rejected(field, bad_value):
    rack = FakeRack(output_on=True)
    readback, rb_calls = _fixed_readback(_readings(**{field: bad_value}))
    with pytest.raises(GuardRejected) as ei:
        with PowerGuard(rack) as guard:
            guard.step(10.0, predict=_linear_predict, readback=readback, freq_hz=FREQ)
    exc = ei.value
    assert exc.stage == "readback" and exc.reason == "non_finite_reading"
    assert field in str(exc) and exc.violations == []
    assert rb_calls == ["readback"]
    assert rack.calls == ["set_power", "output(False)", "get_output", "close"]
    assert rb_calls == ["readback"]
    assert rack.calls.count("set_power") == 1
    assert guard.shutdown_report is not None and guard.shutdown_report.ok


# --------------------------------------------------------------------------- #
# 4. 通信异常与原始故障保留
# --------------------------------------------------------------------------- #
def test_set_power_communication_error_preserves_cause_and_shuts_down():
    err = TransportError("link lost")
    rack = FakeRack(fail={"set_power": err}, output_on=True)
    readback, rb_calls = _fixed_readback(_readings())
    with pytest.raises(GuardRejected) as ei:
        with PowerGuard(rack) as guard:
            guard.step(10.0, predict=_linear_predict, readback=readback, freq_hz=FREQ)
    assert ei.value.stage == "send" and ei.value.reason == "set_power_failed"
    assert ei.value.__cause__ is err
    assert rb_calls == []
    assert rack.calls == ["set_power", "output(False)", "get_output", "close"]
    assert rack.calls.count("set_power") == 1
    assert rack.output_on is False and rack.closed is True
    assert guard.shutdown_report is not None and guard.shutdown_report.ok


def test_readback_communication_error_preserves_cause_and_shuts_down():
    err = TransportError("query timeout")
    rack = FakeRack(fail={"read_vswr": err}, output_on=True)
    with pytest.raises(GuardRejected) as ei:
        with PowerGuard(rack):
            from qltwin.safety.guard import guarded_step
            guarded_step(rack, 10.0, predict=_linear_predict,
                         readback=lambda p, f: rack_readback(rack, _linear_predict, freq_hz=f),
                         freq_hz=FREQ)
    assert ei.value.stage == "readback" and ei.value.reason == "readback_error"
    assert ei.value.__cause__ is err
    assert rack.calls == [
        "set_power", "get_power", "read_vswr",
        "output(False)", "get_output", "close",
    ]
    assert rack.calls.count("set_power") == 1 and rack.calls.count("read_vswr") == 1


def test_body_exception_preserves_original_and_still_shuts_down():
    rack = FakeRack(output_on=True)
    with pytest.raises(ValueError, match="operator abort") as ei:
        with PowerGuard(rack) as guard:
            raise ValueError("operator abort")
    assert ei.value.__cause__ is None
    assert guard.shutdown_report is not None and guard.shutdown_report.ok
    assert rack.calls == ["output(False)", "get_output", "close"]
    assert rack.output_on is False and rack.closed is True


# --------------------------------------------------------------------------- #
# 5. 关断失败可见
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("fail,expected_steps", [
    ({"output(False)": ConnectionError("no link")}, ["output_off", "output_readback"]),
    ({"get_output": TransportError("query timeout")}, ["output_readback"]),
    ({"close": OSError("close failed")}, ["close"]),
])
def test_shutdown_failure_visible_on_clean_exit(fail, expected_steps):
    rack = FakeRack(fail=fail, output_on=True)
    with pytest.raises(GuardShutdownError) as ei:
        with PowerGuard(rack):
            pass
    report = ei.value.report
    assert [f["step"] for f in report.failures] == expected_steps
    assert report.output_attempted is True
    assert rack.calls == ["output(False)", "get_output", "close"]
    assert rack.calls.count("output(False)") == 1
    assert rack.calls.count("get_output") == 1
    assert rack.calls.count("close") == 1
    assert report.closed is ("close" not in expected_steps)


def test_shutdown_readback_still_on_is_failure():
    rack = FakeRack(output_on=True, fail={"output(False)": ConnectionError("write failed")})
    # output(False) 写入失败，回读仍为 ON → 两类失败都可见
    with pytest.raises(GuardShutdownError) as ei:
        with PowerGuard(rack):
            pass
    assert [f["step"] for f in ei.value.report.failures] == ["output_off", "output_readback"]
    assert ei.value.report.output_confirmed_off is False
    assert rack.calls == ["output(False)", "get_output", "close"]
    assert rack.calls.count("close") == 1


def test_shutdown_failure_does_not_mask_original_fault():
    rack = FakeRack(fail={
        "output(False)": ConnectionError("no link"),
        "close": OSError("close failed"),
    }, output_on=True)
    with pytest.raises(ValueError, match="original fault") as ei:
        with PowerGuard(rack) as guard:
            raise ValueError("original fault")
    exc = ei.value
    assert exc.__cause__ is None  # 原始故障没有被替换
    assert [f["step"] for f in exc.shutdown_report.failures] == ["output_off", "output_readback", "close"]
    assert exc.shutdown_errors == exc.shutdown_report.failures
    assert guard.shutdown_report == exc.shutdown_report
    assert rack.calls == ["output(False)", "get_output", "close"]
    for name in ("output(False)", "get_output", "close"):
        assert rack.calls.count(name) == 1


# --------------------------------------------------------------------------- #
# 6. 审计、默认阈值、局限声明与既有假仪器兼容性
# --------------------------------------------------------------------------- #
def test_audit_chain_default_limits_and_no_step_after_shutdown(tmp_path):
    path = tmp_path / "guard_audit.jsonl"
    audit = AuditLog(path, run_id="r1a", clock=lambda: FIXED)
    rack = FakeRack(output_on=True)
    ok_rb, _ = _fixed_readback(_readings())
    over_rb, _ = _fixed_readback(_readings(p_forward_sample_dbm=-44.0))
    with PowerGuard(rack, audit=audit) as guard:
        assert guard.limits == SafetyLimits()
        guard.step(10.0, predict=_linear_predict, readback=ok_rb, freq_hz=FREQ)
        with pytest.raises(GuardRejected) as ei:
            guard.step(10.0, predict=_linear_predict, readback=over_rb, freq_hz=FREQ)
        assert ei.value.reason == "limit_violation"
    events = [r["event"] for r in audit.records]
    assert events == ["guard_step_ok", "guard_rejected", "guard_shutdown"]
    assert verify_records(audit.records)["ok"]
    audit.close()
    assert verify_audit_log(path)["ok"]
    assert rack.calls.count("output(False)") == 1 and rack.calls.count("close") == 1

    before = list(rack.calls)
    with pytest.raises(GuardRejected) as ei:
        guard.step(10.0, predict=_linear_predict, readback=ok_rb, freq_hz=FREQ)
    assert ei.value.reason == "already_shutdown" and rack.calls == before


def test_compatible_with_project_fake_rack():
    cfg = load_config()
    transport = make_mock_transport(cfg)
    rack = ReadoutRack(transport)
    with PowerGuard(rack) as guard:
        res = guard.step(
            10.0, predict=_linear_predict,
            readback=lambda p, f: rack_readback(rack, _linear_predict, freq_hz=f),
            freq_hz=FREQ,
        )
    assert res.ok
    assert transport.output_on is False
    assert ("W", "OUTP OFF", "") in transport.history
    assert ("Q", "OUTP?", "0") in transport.history


def test_software_limitations_declared():
    assert len(SOFTWARE_LIMITATIONS) >= 3
    text = " ".join(SOFTWARE_LIMITATIONS)
    assert "硬件联锁" in text and "真机" in text
    from qltwin.safety import guard as guard_mod
    assert "未在真机上验证" in (guard_mod.__doc__ or "")
    assert "import pyvisa" not in (guard_mod.__file__ and open(guard_mod.__file__, encoding="utf-8").read().lower())


# --------------------------------------------------------------------------- #
# 7. 复核退回补修：严格布尔回读 / shutdown 失败锁死 / {} 不掩盖原始拒绝
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("bad_readback", [None, 0, 1, "0", "False", [], 2.0])
def test_unreliable_output_readback_never_confirms_off(bad_readback):
    """get_output 返回 None / 0 / 1 / 字符串等一律不能当成 OFF。"""
    rack = FakeRack(output_on=False, output_readback=bad_readback)
    with pytest.raises(GuardShutdownError) as ei:
        with PowerGuard(rack) as guard:
            pass
    report = ei.value.report
    assert report.output_confirmed_off is False
    assert report.output_readback is None
    assert report.raw_output_readback == bad_readback
    assert [f["step"] for f in report.failures] == ["output_readback"]
    assert report.failures[0]["error"] == "UnreliableOutputReadback"
    assert rack.calls == ["output(False)", "get_output", "close"]
    assert rack.calls.count("close") == 1 and rack.closed is True
    assert guard.shutdown_report == report

    # 退出保护失败后同样禁止后续 step
    before = list(rack.calls)
    with pytest.raises(GuardRejected) as ei2:
        guard.step(10.0, predict=_linear_predict, readback=_fixed_readback(_readings())[0], freq_hz=FREQ)
    assert ei2.value.stage == "preflight" and ei2.value.reason == "already_shutdown"
    assert rack.calls == before


def test_direct_shutdown_failure_blocks_further_step():
    rack = FakeRack(fail={
        "output(False)": ConnectionError("no link"),
        "close": OSError("close failed"),
    }, output_on=True)
    guard = PowerGuard(rack)
    with pytest.raises(GuardShutdownError) as ei:
        guard.shutdown()
    assert [f["step"] for f in ei.value.report.failures] == ["output_off", "output_readback", "close"]
    assert guard.shutdown_report == ei.value.report

    before = list(rack.calls)
    with pytest.raises(GuardRejected) as ei2:
        guard.step(10.0, predict=_linear_predict, readback=_fixed_readback(_readings())[0], freq_hz=FREQ)
    assert ei2.value.stage == "preflight" and ei2.value.reason == "already_shutdown"
    assert rack.calls == before
    for name in ("output(False)", "get_output", "close"):
        assert rack.calls.count(name) == 1


@pytest.mark.parametrize("case,expected_stage,expected_reason,expected_calls", [
    ("predict", "preflight", "invalid_prediction", ["output(False)", "get_output", "close"]),
    ("readback", "readback", "invalid_readings", ["set_power", "output(False)", "get_output", "close"]),
])
def test_empty_dict_prediction_or_readback_does_not_mask_rejection(
    tmp_path, case, expected_stage, expected_reason, expected_calls,
):
    path = tmp_path / f"guard_{case}.jsonl"
    audit = AuditLog(path, run_id="r1a-rev", clock=lambda: FIXED)
    rack = FakeRack(output_on=True)
    predict = (lambda p, f: {}) if case == "predict" else _linear_predict
    readback = _fixed_readback(_readings())[0] if case == "predict" else (lambda p, f: {})

    with pytest.raises(GuardRejected) as ei:
        with PowerGuard(rack, audit=audit) as guard:
            guard.step(10.0, predict=predict, readback=readback, freq_hz=FREQ)
    exc = ei.value
    assert exc.stage == expected_stage and exc.reason == expected_reason
    assert not hasattr(exc, "audit_error")
    assert rack.calls == expected_calls
    assert rack.calls.count("set_power") == (1 if case == "readback" else 0)
    assert guard.shutdown_report is not None and guard.shutdown_report.ok
    events = [r["event"] for r in audit.records]
    assert events == ["guard_rejected", "guard_shutdown"]
    audit_field = "predicted" if case == "predict" else "readings"
    assert audit.records[0][audit_field] == {}
    assert audit.records[0]["reason"] == expected_reason
    assert verify_records(audit.records)["ok"]
    audit.close()
    assert verify_audit_log(path)["ok"]


def test_audit_failure_does_not_replace_original_rejection():
    class BrokenAudit:
        def append(self, *args, **kwargs):
            raise RuntimeError("audit disk full")

    rack = FakeRack(output_on=True)
    good_rb, _ = _fixed_readback(_readings())
    with pytest.raises(GuardRejected) as ei:
        with PowerGuard(rack, audit=BrokenAudit()) as guard:
            guard.step(10.0, predict=lambda p, f: {}, readback=good_rb, freq_hz=FREQ)
    exc = ei.value
    assert exc.stage == "preflight" and exc.reason == "invalid_prediction"
    assert "audit disk full" in exc.audit_error
    # 审计失败可见，但原始拒绝不被替换；关断本身仍然确认成功
    assert exc.shutdown_report is not None
    assert exc.shutdown_report.output_confirmed_off is True and exc.shutdown_report.closed is True
    assert [f["step"] for f in exc.shutdown_report.failures] == ["audit"]
    assert rack.calls == ["output(False)", "get_output", "close"]
