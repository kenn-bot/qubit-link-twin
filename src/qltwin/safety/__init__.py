"""安全层：哈希链审计日志 + 确定性联锁状态机。"""
from .audit import AuditLog, GENESIS_HASH, compute_hash, read_audit_log, verify_audit_log, verify_records
from .interlock import (
    Readings, RuleResult, SafetyInterlock, SafetyLimits, SafetyViolation,
    evaluate_limits,
)

__all__ = [
    "AuditLog", "GENESIS_HASH", "compute_hash", "read_audit_log", "verify_audit_log", "verify_records",
    "Readings", "RuleResult", "SafetyLimits", "SafetyInterlock", "SafetyViolation", "evaluate_limits",
]
