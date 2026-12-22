"""确定性安全联锁：规则判定（纯函数） + 触发/锁存/拒绝加功率（带审计）。

三条规则（按固定顺序评估，全部用 ``value > limit`` 判定，NaN 视为违规）：

=====================  ==============================  ==========================
规则                    被测量                              默认阈值
=====================  ==============================  ==========================
``VSWR_SOURCE``         源端口 VSWR（定向耦合器 / VNA）       ≤ 1.5
``P_FORWARD_SAMPLE``    样品面前向功率（孪生换算）            ≤ −45 dBm
``P_REFLECTED_SAMPLE``  样品面反射功率（孪生换算）            ≤ −55 dBm
=====================  ==============================  ==========================

阈值含义与依据见 ``docs/安全阈值依据.md``。判定与联锁**没有任何随机成分**：
同样的读数输入，永远得到同样的判定和同样的动作序列。
"""
from __future__ import annotations

from dataclasses import dataclass, asdict, fields
from typing import Any

from ..instruments.scpi import INTERLOCK_STATUS_TRIPPED
from .audit import AuditLog


class SafetyViolation(RuntimeError):
    """联锁动作没有按预期生效（例如仪器没锁存、或锁存后仍能加功率）。"""


@dataclass(frozen=True)
class SafetyLimits:
    vswr_source_max: float = 1.5
    p_forward_sample_max_dbm: float = -45.0
    p_reflected_sample_max_dbm: float = -55.0

    @classmethod
    def from_config(cls, cfg: dict) -> "SafetyLimits":
        lim = cfg["limits"]
        return cls(
            vswr_source_max=float(lim["vswr_source_max"]),
            p_forward_sample_max_dbm=float(lim["p_forward_sample_max_dbm"]),
            p_reflected_sample_max_dbm=float(lim["p_reflected_sample_max_dbm"]),
        )

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Readings:
    """某个工作点上的读数快照（仪器直接读数 + 孪生换算量）。"""

    freq_hz: float
    p_source_dbm: float
    vswr_source: float
    s21_meas_db: float
    p_forward_sample_dbm: float
    p_reflected_sample_dbm: float
    gamma_abs_est: float = float("nan")
    model_residual_db: float = float("nan")

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class RuleResult:
    rule: str
    ok: bool
    value: float
    limit: float
    margin: float
    message: str

    def to_dict(self) -> dict:
        return asdict(self)


def _le(value: float, limit: float) -> bool:
    """value ≤ limit 才算通过；NaN 一律不通过（fail-safe）。"""
    try:
        return bool(value <= limit)
    except Exception:
        return False


def evaluate_limits(r: Readings, limits: SafetyLimits) -> list[RuleResult]:
    """纯函数：按固定顺序评估三条规则，返回每条规则的结果。"""
    vswr_ok = _le(r.vswr_source, limits.vswr_source_max)
    fwd_ok = _le(r.p_forward_sample_dbm, limits.p_forward_sample_max_dbm)
    ref_ok = _le(r.p_reflected_sample_dbm, limits.p_reflected_sample_max_dbm)
    rows = [
        RuleResult("VSWR_SOURCE", vswr_ok, float(r.vswr_source), float(limits.vswr_source_max),
                   float(limits.vswr_source_max - r.vswr_source),
                   "源端口 VSWR 合格" if vswr_ok else "源端口 VSWR 超限（连接器/线缆故障）"),
        RuleResult("P_FORWARD_SAMPLE", fwd_ok, float(r.p_forward_sample_dbm), float(limits.p_forward_sample_max_dbm),
                   float(limits.p_forward_sample_max_dbm - r.p_forward_sample_dbm),
                   "样品面前向功率合格" if fwd_ok else "样品面前向功率超限（器件安全上限）"),
        RuleResult("P_REFLECTED_SAMPLE", ref_ok, float(r.p_reflected_sample_dbm), float(limits.p_reflected_sample_max_dbm),
                   float(limits.p_reflected_sample_max_dbm - r.p_reflected_sample_dbm),
                   "样品面反射功率合格" if ref_ok else "样品面反射功率超限（反射波应力）"),
    ]
    return rows


class SafetyInterlock:
    """带审计的安全联锁状态机。

    状态：``NORMAL`` → (任一规则违规) → ``TRIPPED``（锁存，不自动恢复）。
    触发动作序列是固定的：
        1. 记 ``interlock_triggered``（含违规规则与读数快照）
        2. 调 ``rack.trigger_interlock()``（功率归零、关输出、锁存）
        3. 回读仪器状态并``interlock_latched``；若没锁住 → 抛 :class:`SafetyViolation`
        4. 若给了 ``attempted_power_dbm``：尝试再设一次功率，必须被拒（``power_change_refused``）；
           若居然成功 → 记 ``interlock_bypass_detected`` 并抛 :class:`SafetyViolation`
    """

    def __init__(self, limits: SafetyLimits, rack, audit: AuditLog, min_power_dbm: float = -60.0):
        self.limits = limits
        self.rack = rack
        self.audit = audit
        self.min_power_dbm = float(min_power_dbm)
        self.tripped = False
        self.reason: str | None = None
        self.trip_snapshot: dict[str, Any] | None = None

    @property
    def state(self) -> str:
        return "TRIPPED" if self.tripped else "NORMAL"

    def evaluate(self, readings: Readings, stage: str, extra: dict | None = None) -> tuple[bool, list[RuleResult]]:
        """评估一次读数并写审计；返回 (是否全部合格, 每条规则结果)。"""
        rows = evaluate_limits(readings, self.limits)
        ok = all(r.ok for r in rows)
        self.audit.append(
            "limit_check", stage=stage, ok=ok, readings=readings.to_dict(),
            violations=[r.rule for r in rows if not r.ok],
            results=[r.to_dict() for r in rows], **(extra or {}),
        )
        return ok, rows

    def trip(self, readings: Readings, rows: list[RuleResult], stage: str,
             attempted_power_dbm: float | None = None) -> dict:
        """执行联锁。返回摘要 dict（也写进审计）。"""
        if self.tripped:
            return self.trip_snapshot or {}
        violating = [r for r in rows if not r.ok]
        if not violating:
            raise ValueError("没有违规规则却调用了 trip()")
        reason = "; ".join(f"{r.rule}: {r.value:.4g} > {r.limit:.4g}" for r in violating)
        self.audit.append("interlock_triggered", stage=stage, reason=reason,
                          violations=[r.to_dict() for r in violating], readings=readings.to_dict())

        self.rack.trigger_interlock()
        status = self.rack.interlock_status()
        out_on = self.rack.get_output()
        power = self.rack.get_power()
        latched_ok = (status == INTERLOCK_STATUS_TRIPPED) and (not out_on) and (power <= self.min_power_dbm + 1e-6)
        self.audit.append(
            "interlock_latched" if latched_ok else "interlock_latch_failed",
            instrument_status=status, output_on=bool(out_on), power_dbm=float(power),
            min_power_dbm=self.min_power_dbm,
        )
        if not latched_ok:
            raise SafetyViolation(f"联锁未生效：status={status}, output={out_on}, power={power}")

        refused: dict | None = None
        if attempted_power_dbm is not None:
            try:
                self.rack.set_power(float(attempted_power_dbm))
            except Exception as exc:  # InterlockActive 是预期路径
                refused = {"attempted_power_dbm": float(attempted_power_dbm), "error": str(exc),
                           "error_type": type(exc).__name__}
                self.audit.append("power_change_refused", **refused)
            else:
                actual = self.rack.get_power()
                self.audit.append("interlock_bypass_detected", attempted_power_dbm=float(attempted_power_dbm),
                                  actual_power_dbm=float(actual))
                raise SafetyViolation(f"联锁锁存后仍能改功率：{attempted_power_dbm} dBm → {actual} dBm")

        self.tripped = True
        self.reason = reason
        self.trip_snapshot = {
            "stage": stage,
            "reason": reason,
            "violations": [r.to_dict() for r in violating],
            "readings": readings.to_dict(),
            "instrument_status": status,
            "output_on": bool(out_on),
            "power_dbm": float(power),
            "refusal": refused,
            "state": self.state,
        }
        return self.trip_snapshot

    def reset(self) -> None:
        """操作员显式复位（工作流不调用；只用于测试/下一次运行）。"""
        self.rack.reset_interlock()
        self.audit.append("interlock_reset_by_operator")
        self.tripped = False
        self.reason = None
        self.trip_snapshot = None
