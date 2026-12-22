@echo off
setlocal
cd /d "%~dp0"
set "PY=..\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
echo.
echo  Running the full pipeline: link + qubit + 3 workflow scenarios ... about 10 seconds
echo.
"%PY%" -m qltwin all --out outputs
set "RC=%ERRORLEVEL%"
echo.
if not "%RC%"=="0" (
  echo  [FAILED] exit code %RC% - see messages above.
) else (
  echo  [OK] Done. Results are under outputs\  ^(see outputs\summary.json and outputs\reports\^)
)
echo.
pause
endlocal
