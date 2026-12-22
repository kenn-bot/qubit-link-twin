#!/usr/bin/env bash
# 一键复现（Git Bash / Linux / macOS）。Windows PowerShell 请直接：python scripts\reproduce_all.py
set -euo pipefail
cd "$(dirname "$0")/.."

# 依次找：仓库内 .venv → 工作区根目录 .venv（本仓库开发时 venv 在上一级）→ PYTHON → python
PY=""
for cand in ".venv/Scripts/python.exe" ".venv/bin/python" "../.venv/Scripts/python.exe" "../.venv/bin/python"; do
  if [ -x "$cand" ]; then PY="$cand"; break; fi
done
if [ -z "$PY" ]; then
  PY="${PYTHON:-python}"
fi
echo "[reproduce_all.sh] 使用 Python: $PY"
exec "$PY" scripts/reproduce_all.py "$@"
