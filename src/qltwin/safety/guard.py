"""受保护的单步功率操作与退出保护（R1-A）。

只依赖假仪器（实现 ``set_power / output / get_output / close`` 的对象）和注入的功率
估算函数；本模块不创建传输层、不导入 PyVISA、不连接任何真实设备。

单步 :func:`guarded_step` 的固定顺序：

1. **预检（零仪器调用）**：请求功率、限值、估算出的前向/反射功率（以及可选 VSWR）
   必须有限；预测值不得超过限值（等于上限可通过），估算函数抛错也按拒绝处理。
   预检阶段绝不调用 ``set_power``。
2. **下发**：``rack.set_power(power_dbm)``。
3. **复检**：用注入的 ``readback`` 取回 :class:`~qltwin.safety.interlock.Readings`，
   要求安全读数有限，再交给现有 :func:`~qltwin.safety.interlock.evaluate_limits` 判定。

退出保护（:func:`shutdown_rack` / :class:`PowerGuard`）：正常和异常路径都尝试
``output(False)`` → ``get_output()`` 回读 → ``close()``；``get_output()`` 只接受
严格的 Python ``bool``（``None`` / ``0`` / ``1`` / 字符串等一律视为不可靠回读，
不能确认 OFF）。关断或回读失败记录进 :class:`ShutdownReport` 并抛出
:class:`GuardShutdownError`；无论关断成败，此后都禁止继续 ``step()``。若外层已有
原始故障，报告挂在原始异常上（``shutdown_report`` / ``shutdown_errors``），
绝不覆盖原始故障；审计序列化失败也不覆盖原始的 :class:`GuardRejected`。

软件保护的局限（必须明说，见 :data:`SOFTWARE_LIMITATIONS`）：
本模块只能拦住"下发前预测已超限"和"下发后回读已超限"两类情况，无法保证两次
读数之间的瞬态过功率；预测模型失准、回读滞后或失真、通信延迟、仪器固件故障、
线缆松动、腔体状态突变都可能绕过软件保护。真机必须配独立硬件联锁，本模块
**未在真机上验证，也不声称完成硬件验证**。
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Callable

from .interlock import Readings, RuleResult, SafetyLimits, evaluate_limits

__all__ = [
    "SOFTWARE_LIMITATIONS",
    "PowerPrediction", "StepResult", "ShutdownReport",
    "GuardRejected", "GuardShutdownError",
    "guarded_step", "rack_readback", "shutdown_rack", "PowerGuard",
]

#: 软件保护的已知边界；R2 接入说明与演示材料须如实保留。
SOFTWARE_LIMITATIONS: tuple[str, ...] = (
    "只覆盖下发前预测与下发后回读两个时间点；两次读数之间的瞬态过功率无法保证拦住",
    "预测依赖注入的估算函数，模型失准或链路状态突变会导致漏判",
    "回读值可能滞后或失真，通信失败时软件无法确认仪器已真正关断",
    "真机必须配独立硬件联锁；本模块仅为软件保护，未做真机验证",
)

_READBACK_FIELDS = (
    "freq_hz", "p_source_dbm", "vswr_source", "s21_meas_db",
    "p_forward_sample_dbm", "p_reflected_sample_dbm",
)


# --------------------------------------------------------------------------- #
# 数据结构与异常
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class PowerPrediction:
    """下发前的功率预测（dBm）；``vswr_source`` 可选，给出时一并预检。"""

    p_forward_sample_dbm: float
    p_reflected_sample_dbm: float
    vswr_source: float | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class StepResult:
    """一步受保护操作通过后的结果。"""

    requested_power_dbm: float
    predicted: PowerPrediction
    readings: Readings
    rules: list[RuleResult]
    stage: str = "guarded_step"

    @property
    def ok(self) -> bool:
        return all(r.ok for r in self.rules)

    def to_dict(self) -> dict:
        return {
            "requested_power_dbm": self.requested_power_dbm,
            "predicted": self.predicted.to_dict(),
            "readings": self.readings.to_dict(),
            "rules": [r.to_dict() for r in self.rules],
            "stage": self.stage,
            "ok": self.ok,
        }


@dataclass(frozen=True)
class ShutdownReport:
    """退出保护的执行证据：关断是否尝试、回读是否确认为 OFF、连接是否关闭。

    ``output_readback`` 只在回读为严格 ``bool`` 时写入；原始返回值留在
    ``raw_output_readback`` 供核查（例如 ``None``）。
    """

    output_attempted: bool
    output_confirmed_off: bool
    closed: bool
    output_readback: bool | None = None
    raw_output_readback: Any = None
    failures: list[dict] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failures and self.output_confirmed_off and self.closed

    def to_dict(self) -> dict:
        return asdict(self)


class GuardRejected(RuntimeError):
    """预检、下发或回读复检拒绝了一步操作。"""

    def __init__(
        self,
        stage: str,
        reason: str,
        message: str,
        *,
        requested_power_dbm: float | None = None,
        predicted: PowerPrediction | None = None,
        readings: Readings | None = None,
        violations: list[RuleResult] | None = None,
    ):
        super().__init__(message)
        self.stage = stage
        self.reason = reason
        self.requested_power_dbm = requested_power_dbm
        self.predicted = predicted
        self.readings = readings
        self.violations = list(violations or [])


class GuardShutdownError(RuntimeError):
    """退出保护未能确认关断或未能关闭连接。"""

    def __init__(self, report: ShutdownReport):
        self.report = report
        summary = "; ".join(f"{f['step']}: {f['message']}" for f in report.failures)
        super().__init__(f"退出保护失败: {summary}")


# --------------------------------------------------------------------------- #
# 内部工具
# --------------------------------------------------------------------------- #
def _finite_number(value: Any, name: str) -> float:
    """把值转成有限 float；bool / NaN / ±inf / 非数值一律拒绝。"""
    if isinstance(value, bool):
        raise ValueError(f"{name} 不是数值: {value!r}")
    try:
        v = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} 不是数值: {value!r}") from exc
    if not math.isfinite(v):
        raise ValueError(f"{name} 非有限: {value!r}")
    return v


def _finite_limits(limits: SafetyLimits) -> dict[str, float]:
    return {
        "vswr_source_max": _finite_number(limits.vswr_source_max, "限值 vswr_source_max"),
        "p_forward_sample_max_dbm": _finite_number(limits.p_forward_sample_max_dbm, "限值 p_forward_sample_max_dbm"),
        "p_reflected_sample_max_dbm": _finite_number(limits.p_reflected_sample_max_dbm, "限值 p_reflected_sample_max_dbm"),
    }


def _json_safe(obj: Any) -> Any:
    """审计序列化：非有限浮点与未知对象转字符串，避免写出非法 JSON token。"""
    if isinstance(obj, float) and not math.isfinite(obj):
        return repr(obj)
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if obj is None or isinstance(obj, (str, bool, int, float)):
        return obj
    return repr(obj)


def _to_dict_safe(obj: Any) -> Any:
    """把异常携带的预测/读数/规则转成可审计结构；``{}`` 或非标准对象也不抛错。"""
    if obj is None:
        return None
    to_dict = getattr(obj, "to_dict", None)
    if callable(to_dict):
        try:
            return to_dict()
        except Exception:
            return repr(obj)
    if isinstance(obj, (dict, list, tuple, str, bool, int, float)):
        return obj
    return repr(obj)


def _attach_shutdown_report(exc: BaseException, report: ShutdownReport) -> None:
    """把退出保护失败挂到原始异常上，不改动原始异常类型与消息。"""
    try:
        exc.shutdown_report = report  # type: ignore[attr-defined]
        exc.shutdown_errors = list(report.failures)  # type: ignore[attr-defined]
    except AttributeError:
        pass


def _attach_audit_error(exc: BaseException, audit_exc: Exception) -> None:
    """审计失败只挂到原始拒绝异常上，绝不替换原始拒绝。"""
    try:
        exc.audit_error = f"{type(audit_exc).__name__}: {audit_exc}"  # type: ignore[attr-defined]
    except AttributeError:
        pass


# --------------------------------------------------------------------------- #
# 单步受保护操作
# --------------------------------------------------------------------------- #
def guarded_step(
    rack,
    power_dbm: float,
    *,
    predict: Callable[[float, float | None], PowerPrediction],
    readback: Callable[[float, float | None], Readings],
    limits: SafetyLimits | None = None,
    freq_hz: float | None = None,
    stage: str = "guarded_step",
) -> StepResult:
    """受保护地设置一次功率并复检。

    ``predict(power_dbm, freq_hz)`` 与 ``readback(power_dbm, freq_hz)`` 均由调用方
    注入：前者返回 :class:`PowerPrediction`，后者返回 :class:`Readings`。
    ``limits`` 默认取 :class:`~qltwin.safety.interlock.SafetyLimits` 的既有阈值，
    不修改任何默认阈值。
    """
    lim = limits if limits is not None else SafetyLimits()
    try:
        lim_vals = _finite_limits(lim)
        p_req = _finite_number(power_dbm, "请求功率")
        if freq_hz is not None:
            _finite_number(freq_hz, "freq_hz")
    except ValueError as exc:
        raise GuardRejected(
            "preflight", "non_finite_request", f"预检拒绝：{exc}",
            requested_power_dbm=power_dbm,
        ) from exc

    try:
        raw_pred = predict(p_req, freq_hz)
    except Exception as exc:
        raise GuardRejected(
            "preflight", "prediction_error",
            f"预检拒绝：估算函数异常 {type(exc).__name__}: {exc}",
            requested_power_dbm=p_req,
        ) from exc

    if not isinstance(raw_pred, PowerPrediction):
        raise GuardRejected(
            "preflight", "invalid_prediction",
            f"预检拒绝：预测返回类型非法 {type(raw_pred).__name__}（需 PowerPrediction）",
            requested_power_dbm=p_req, predicted=raw_pred,
        )

    try:
        p_fwd = _finite_number(raw_pred.p_forward_sample_dbm, "预测前向功率")
        p_ref = _finite_number(raw_pred.p_reflected_sample_dbm, "预测反射功率")
        raw_vswr = raw_pred.vswr_source
        vswr = None if raw_vswr is None else _finite_number(raw_vswr, "预测 VSWR")
    except ValueError as exc:
        raise GuardRejected(
            "preflight", "non_finite_prediction",
            f"预检拒绝：预测值异常 {exc}",
            requested_power_dbm=p_req, predicted=raw_pred,
        ) from exc

    pred = PowerPrediction(p_fwd, p_ref, vswr)
    over: list[str] = []
    if p_fwd > lim_vals["p_forward_sample_max_dbm"]:
        over.append(f"预测前向 {p_fwd:g} > 上限 {lim_vals['p_forward_sample_max_dbm']:g} dBm")
    if p_ref > lim_vals["p_reflected_sample_max_dbm"]:
        over.append(f"预测反射 {p_ref:g} > 上限 {lim_vals['p_reflected_sample_max_dbm']:g} dBm")
    if vswr is not None and vswr > lim_vals["vswr_source_max"]:
        over.append(f"预测 VSWR {vswr:g} > 上限 {lim_vals['vswr_source_max']:g}")
    if over:
        raise GuardRejected(
            "preflight", "prediction_over_limit",
            "预检拒绝：" + "; ".join(over),
            requested_power_dbm=p_req, predicted=pred,
        )

    # 预检通过后才允许碰仪器
    try:
        rack.set_power(p_req)
    except Exception as exc:
        raise GuardRejected(
            "send", "set_power_failed",
            f"下发失败：{type(exc).__name__}: {exc}",
            requested_power_dbm=p_req, predicted=pred,
        ) from exc

    try:
        readings = readback(p_req, freq_hz)
    except Exception as exc:
        raise GuardRejected(
            "readback", "readback_error",
            f"回读失败：{type(exc).__name__}: {exc}",
            requested_power_dbm=p_req, predicted=pred,
        ) from exc

    if not isinstance(readings, Readings):
        raise GuardRejected(
            "readback", "invalid_readings",
            f"回读复检拒绝：回读返回类型非法 {type(readings).__name__}（需 Readings）",
            requested_power_dbm=p_req, predicted=pred, readings=readings,
        )

    bad: list[str] = []
    for name in _READBACK_FIELDS:
        try:
            _finite_number(getattr(readings, name), name)
        except ValueError:
            bad.append(name)
    if bad:
        raise GuardRejected(
            "readback", "non_finite_reading",
            "回读复检拒绝：非有限安全读数 " + ", ".join(bad),
            requested_power_dbm=p_req, predicted=pred, readings=readings,
        )

    rows = evaluate_limits(readings, lim)
    failing = [r for r in rows if not r.ok]
    if failing:
        raise GuardRejected(
            "readback", "limit_violation",
            "回读复检拒绝：" + "; ".join(r.message for r in failing),
            requested_power_dbm=p_req, predicted=pred, readings=readings, violations=failing,
        )
    return StepResult(
        requested_power_dbm=p_req, predicted=pred, readings=readings,
        rules=rows, stage=stage,
    )


def rack_readback(
    rack,
    predict: Callable[[float, float | None], PowerPrediction],
    *,
    freq_hz: float,
    p_source_dbm: float | None = None,
) -> Readings:
    """用假仪器的回读值 + 注入的估算函数构造 :class:`Readings`。

    ``p_source_dbm`` 为 None 时从 ``rack.get_power()`` 读回源功率；``freq_hz`` 必填。
    ``gamma_abs_est`` / ``model_residual_db`` 不参与安全判定，沿用既有默认 NaN。
    """
    p_src = rack.get_power() if p_source_dbm is None else float(p_source_dbm)
    pred = predict(p_src, freq_hz)
    return Readings(
        freq_hz=float(freq_hz),
        p_source_dbm=float(p_src),
        vswr_source=float(rack.read_vswr()),
        s21_meas_db=float(rack.read_s21_db()),
        p_forward_sample_dbm=float(pred.p_forward_sample_dbm),
        p_reflected_sample_dbm=float(pred.p_reflected_sample_dbm),
    )


# --------------------------------------------------------------------------- #
# 退出保护
# --------------------------------------------------------------------------- #
def shutdown_rack(rack) -> ShutdownReport:
    """无论正常还是异常退出，都尝试 ``output(False)`` → ``get_output()`` → ``close()``。

    ``output(False)`` 与 ``get_output()`` 即使前者抛错也各自尝试一次；``close()`` 总在
    ``finally`` 中执行一次。任何失败都进入 :class:`ShutdownReport.failures` 并抛出
    :class:`GuardShutdownError`，不会静默吞掉。
    """
    failures: list[dict] = []
    output_attempted = False
    output_readback: bool | None = None
    raw_output: Any = None
    closed = False

    try:
        output_attempted = True
        rack.output(False)
    except Exception as exc:
        failures.append({"step": "output_off", "error": type(exc).__name__, "message": str(exc)})

    try:
        raw_output = rack.get_output()
        if isinstance(raw_output, bool):
            output_readback = raw_output
            if output_readback:
                failures.append({
                    "step": "output_readback", "error": "OutputStillOn",
                    "message": "output(False) 后回读仍为 ON",
                })
        else:
            failures.append({
                "step": "output_readback", "error": "UnreliableOutputReadback",
                "message": f"get_output() 返回 {raw_output!r}（{type(raw_output).__name__}），"
                           "不是可靠布尔值，不能确认输出已关断",
            })
    except Exception as exc:
        failures.append({"step": "output_readback", "error": type(exc).__name__, "message": str(exc)})

    try:
        rack.close()
        closed = True
    except Exception as exc:
        failures.append({"step": "close", "error": type(exc).__name__, "message": str(exc)})

    report = ShutdownReport(
        output_attempted=output_attempted,
        output_confirmed_off=(output_readback is False),
        closed=closed,
        output_readback=output_readback,
        raw_output_readback=raw_output,
        failures=failures,
    )
    if not report.ok:
        raise GuardShutdownError(report)
    return report


class PowerGuard:
    """把单步保护与退出保护绑在一起的上下文管理器（R2 可直接接入 workflow）。"""

    def __init__(self, rack, limits: SafetyLimits | None = None, *, audit=None):
        self.rack = rack
        self.limits = limits if limits is not None else SafetyLimits()
        self.audit = audit
        self.shutdown_report: ShutdownReport | None = None
        self._closed = False

    def step(
        self,
        power_dbm: float,
        *,
        predict: Callable[[float, float | None], PowerPrediction],
        readback: Callable[[float, float | None], Readings],
        freq_hz: float | None = None,
        stage: str = "guarded_step",
    ) -> StepResult:
        if self._closed:
            raise GuardRejected(
                "preflight", "already_shutdown",
                "退出保护已执行，不能继续下发功率", requested_power_dbm=power_dbm,
            )
        try:
            res = guarded_step(
                self.rack, power_dbm, predict=predict, readback=readback,
                limits=self.limits, freq_hz=freq_hz, stage=stage,
            )
        except GuardRejected as exc:
            try:
                self._audit(
                    "guard_rejected", stage=stage, phase=exc.stage, reason=exc.reason,
                    requested_power_dbm=exc.requested_power_dbm,
                    predicted=_to_dict_safe(exc.predicted),
                    readings=_to_dict_safe(exc.readings),
                    violations=[_to_dict_safe(v) for v in exc.violations],
                )
            except Exception as audit_exc:
                _attach_audit_error(exc, audit_exc)
            raise
        self._audit("guard_step_ok", **res.to_dict())
        return res

    def shutdown(self) -> ShutdownReport:
        self._closed = True  # 无论关断成败，此后禁止任何 step
        try:
            report = shutdown_rack(self.rack)
        except GuardShutdownError as err:
            self.shutdown_report = err.report
            raise
        self.shutdown_report = report
        try:
            self._audit("guard_shutdown", **_json_safe(report.to_dict()))
        except Exception as exc:
            report = replace(report, failures=report.failures + [{
                "step": "audit", "error": type(exc).__name__, "message": str(exc),
            }])
            self.shutdown_report = report
            raise GuardShutdownError(report) from exc
        return report

    def __enter__(self) -> "PowerGuard":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        try:
            report = self.shutdown()
        except GuardShutdownError as err:
            report = err.report
            self.shutdown_report = report
            self._closed = True
            if exc is None:
                raise
            _attach_shutdown_report(exc, report)
            return False
        if exc is not None and report.failures:
            _attach_shutdown_report(exc, report)
        return False

    def _audit(self, event: str, **fields) -> None:
        if self.audit is None:
            return
        self.audit.append(event, **_json_safe(fields))
