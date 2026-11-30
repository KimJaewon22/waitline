@echo off
setlocal EnableExtensions
pushd "%~dp0.." || exit /b 1
if not exist "contracts\seed.py" goto incomplete
if not exist "requirements.txt" goto incomplete
set "VENV_PY=.venv\Scripts\python.exe"

if exist "%VENV_PY%" goto check_env
if exist ".venv" goto incompatible
for %%P in ("py -3.11" "py -3" "python") do (
    %%~P -c "import sys; sys.exit(sys.version_info[:2] < (3, 11))" >nul 2>&1
    if not errorlevel 1 (
        %%~P -m venv .venv
        if errorlevel 1 goto failed
        goto check_env
    )
)
echo Install Python 3.11 or newer from https://www.python.org/downloads/windows/
echo Then run this file again.
goto failed

:check_env
"%VENV_PY%" -c "import sys; sys.exit(sys.version_info[:2] < (3, 11))" >nul 2>&1
if errorlevel 1 goto incompatible
"%VENV_PY%" -c "from web.app import create_app; import uvicorn, python_multipart; from mcp.server.fastmcp import FastMCP; assert hasattr(FastMCP, 'streamable_http_app')" >nul 2>&1
if not errorlevel 1 goto run
echo Installing the web dependencies. This step needs internet access.
"%VENV_PY%" -m pip install --disable-pip-version-check -c requirements.txt fastapi uvicorn pydantic tzdata "mcp>=1.12,<2" "python-multipart>=0.0.20"
if errorlevel 1 goto failed

:run
echo When Uvicorn says "running", open http://127.0.0.1:8000/ in Chrome or Edge.
echo Keep this window open while using the chat. Press Ctrl+C to stop.
"%VENV_PY%" -m uvicorn web.app:create_app --factory --host 127.0.0.1 --port 8000
if errorlevel 1 goto failed
popd
exit /b 0

:incompatible
echo The existing Python environment is unavailable. Extract this ZIP into a new folder.
goto failed
:incomplete
echo Extract the entire project ZIP and open web/start-windows.cmd again.
:failed
pause
popd
exit /b 1
