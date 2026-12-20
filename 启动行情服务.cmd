@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" server.py --open %*
) else (
    py -3.11 server.py --open %*
)
set "result=%errorlevel%"
popd
if not "%result%"=="0" (
    echo 启动失败，请按 README.md 中的步骤检查 Python 环境和依赖。
    pause
)
exit /b %result%
