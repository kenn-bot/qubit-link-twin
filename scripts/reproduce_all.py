#!/usr/bin/env python
"""一键复现：单元测试 → qltwin all → 校验审计 → 回放标称场景轨迹 → 清理临时目录。

用法（在任意目录）::

    python scripts/reproduce_all.py                 # 全部步骤，输出到 outputs/
    python scripts/reproduce_all.py --out outputs_ci
    python scripts/reproduce_all.py --skip-tests    # 只跑流程（CI 里另一种用法）

不依赖是否已 `pip install -e .`：脚本会把仓库的 ``src/`` 放进子进程的 PYTHONPATH。
"""
from __future__ import annotations

import argparse
import os
from contextlib import nullcontext
import subprocess
import sys
from tempfile import TemporaryDirectory
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(cmd: list[str], env: dict | None = None) -> None:
    print(f"\n$ {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, cwd=str(ROOT), env=env, check=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="一键复现 qubit-link-twin 的全部产物")
    ap.add_argument("--out", default="outputs", help="输出目录（默认 outputs）")
    ap.add_argument("--skip-tests", action="store_true", help="跳过 pytest")
    ap.add_argument("--keep-replay", action="store_true", help="保留 <out>/tmp/replay 不删除")
    args = ap.parse_args(argv)

    out = Path(args.out)
    if not out.is_absolute():
        out = ROOT / out
    out.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    env.setdefault("MPLBACKEND", "Agg")
    py = sys.executable

    if not args.skip_tests:
        _run([py, "-m", "pytest"], env=env)

    _run([py, "-m", "qltwin", "all", "--out", str(out)], env=env)
    _run([py, "-m", "qltwin", "verify-audit", str(out / "audit")], env=env)

    # 回放最新一次 nominal 的 SCPI 轨迹，确认离线可复现
    traces = sorted((out / "traces").glob("nominal-*.scpi.jsonl"))
    if not traces:
        print("[reproduce] 没找到 nominal-*.scpi.jsonl，跳过回放")
        return 1
    trace = traces[-1]
    # Delete only a unique directory we own. 'tmp' can contain imported analyses.
    location = (nullcontext(out / "tmp" / "replay") if args.keep_replay else
                TemporaryDirectory(dir=out, prefix="replay-"))
    with location as directory:
        replay_out = Path(directory)
        _run([py, "-m", "qltwin", "replay", "--scenario", "nominal", "--trace", str(trace),
              "--out", str(replay_out)], env=env)
        _run([py, "-m", "qltwin", "verify-audit", str(replay_out / "audit")], env=env)

    print("\n[reproduce] 完成：")
    print(f"  产物目录      : {out}")
    print(f"  汇总          : {out / 'summary.json'}")
    print(f"  标称场景报告  : {sorted((out / 'reports').glob('nominal-*.md'))[-1]}")
    print(f"  回放轨迹      : {trace}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
