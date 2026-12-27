"""防篡改审计日志：JSONL + SHA-256 哈希链。

每条记录::

    {"seq": 0, "ts": "...", "run_id": "...", "event": "...", ...payload..., "prev_hash": "...", "hash": "..."}

``hash = SHA256( canonical_json(记录去掉 hash 字段) )``，记录里带 ``prev_hash``，
所以改任何一条、删任何一条、调换顺序，后面的链都会断。:func:`verify_audit_log`
逐条重算并定位第一条出错的记录。
"""
from __future__ import annotations

import math
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

GENESIS_HASH = "0" * 64


def _canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=_json_default)


def _json_default(o):
    if hasattr(o, "item"):            # numpy 标量
        return o.item()
    if hasattr(o, "tolist"):          # numpy 数组
        return o.tolist()
    if hasattr(o, "isoformat"):
        return o.isoformat()
    raise TypeError(f"不可序列化: {type(o)}")


def _finite_fields(value):
    """在计算哈希前规范化非有限读数，保留原始异常种类。"""
    if isinstance(value, float) and not math.isfinite(value):
        return repr(value)
    if isinstance(value, dict):
        return {k: _finite_fields(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_finite_fields(v) for v in value]
    if hasattr(value, "tolist"):
        return _finite_fields(value.tolist())
    return value


def _now(clock: Callable | None) -> str:
    if clock is None:
        return datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    v = clock()
    return v if isinstance(v, str) else v.isoformat(timespec="milliseconds")


def compute_hash(record_without_hash: dict) -> str:
    return hashlib.sha256(_canonical(record_without_hash).encode("utf-8")).hexdigest()


class AuditLog:
    """追加写审计日志（哈希链）。一个实例对应一次 run 的一个文件。"""

    def __init__(self, path: str | Path, run_id: str, clock: Callable | None = None):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.run_id = str(run_id)
        self._clock = clock
        self.seq = 0
        self.prev_hash = GENESIS_HASH
        self._records: list[dict] = []
        self._fh = open(self.path, "w", encoding="utf-8")

    # ---- 追加 ----------------------------------------------------------- #
    def append(self, event: str, **fields) -> dict:
        rec = {"seq": self.seq, "ts": _now(self._clock), "run_id": self.run_id, "event": str(event)}
        for k, v in fields.items():
            if k in rec or k in ("prev_hash", "hash"):
                raise ValueError(f"字段名与保留字段冲突: {k}")
            rec[k] = _finite_fields(v)
        rec["prev_hash"] = self.prev_hash
        rec["hash"] = compute_hash(rec)
        self._fh.write(json.dumps(rec, allow_nan=False, ensure_ascii=False, default=_json_default) + "\n")
        self._fh.flush()
        self.seq += 1
        self.prev_hash = rec["hash"]
        self._records.append(rec)
        return rec

    # ---- 读 ------------------------------------------------------------- #
    @property
    def records(self) -> list[dict]:
        return list(self._records)

    @property
    def last_hash(self) -> str:
        return self.prev_hash

    def close(self) -> None:
        if not self._fh.closed:
            self._fh.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def read_audit_log(path: str | Path) -> list[dict]:
    p = Path(path)
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def verify_records(records: list[dict]) -> dict:
    prev = GENESIS_HASH
    if not records:
        return {"ok": False, "n": 0, "first_bad_seq": 0, "reason": "审计记录为空", "last_hash": None}
    for i, rec in enumerate(records):
        if not isinstance(rec, dict):
            return {"ok": False, "n": len(records), "first_bad_seq": i, "reason": "记录不是对象", "last_hash": prev}
        seq = rec.get("seq")
        if type(seq) is not int or seq != i:
            return {"ok": False, "n": len(records), "first_bad_seq": i, "reason": "seq 不连续", "last_hash": prev}
        stored = rec.get("hash")
        body = {k: v for k, v in rec.items() if k != "hash"}
        if rec.get("prev_hash") != prev:
            return {"ok": False, "n": len(records), "first_bad_seq": seq, "reason": "prev_hash 断链", "last_hash": prev}
        if compute_hash(body) != stored:
            return {"ok": False, "n": len(records), "first_bad_seq": seq, "reason": "hash 不匹配（内容被改）", "last_hash": prev}
        prev = stored
    return {"ok": True, "n": len(records), "first_bad_seq": None, "reason": "ok", "last_hash": prev}


def verify_audit_log(path: str | Path) -> dict:
    """校验哈希链完整性。

    返回 ``{"ok", "n", "first_bad_seq", "reason", "last_hash"}``：
    ``ok`` 为 True 时 ``first_bad_seq`` 为 None。
    """
    try:
        records = read_audit_log(path)
    except Exception as exc:  # 文件坏了
        return {"ok": False, "n": 0, "first_bad_seq": None, "reason": f"读取失败: {exc}", "last_hash": None}
    return verify_records(records)
