@echo off
setlocal
cd /d "%~dp0"
set "PY=..\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
echo.
echo  QLTwin UI  -  local visual workbench (offline simulation only)
echo    * A browser window will open automatically.
echo    * Keep this window open while you use the UI.
echo    * Close this window (or press Ctrl+C) to stop the server.
echo.
"%PY%" -m qltwin ui --out outputs %*
if errorlevel 1 (
  echo.
  echo  [ERROR] Failed to start. Make sure Python 3.10+ is installed and run:
  echo          pip install -e ".[dev]"
  echo.
  pause
)
endlocal
