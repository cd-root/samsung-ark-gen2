@echo off
rem Launcher for the Samsung Ark Gen 2 capture-card window-layout microagent.
rem Usage:
rem   run-capture-agent.cmd --config config.ark-stacked.example.json --dry-run
rem   run-capture-agent.cmd --list-monitors
rem   run-capture-agent.cmd --simulate simulation.ark-demo.example.json --dry-run
setlocal

set "SCRIPT_DIR=%~dp0"
if "%SCRIPT_DIR:~-1%"=="\" set "SCRIPT_DIR=%SCRIPT_DIR:~0,-1%"
set "AGENT_PY=%SCRIPT_DIR%\ark_capture_agent.py"

if not exist "%AGENT_PY%" (
    echo [capture-agent] ERROR: Missing entrypoint "%AGENT_PY%" 1>&2
    endlocal & exit /b 2
)

set "PY_CMD="
set "PY_EXTRA="

if defined ARK_CAPTURE_PYTHON (
    if exist "%ARK_CAPTURE_PYTHON%" (
        set "PY_CMD=%ARK_CAPTURE_PYTHON%"
    ) else (
        echo [capture-agent] ERROR: ARK_CAPTURE_PYTHON does not exist: "%ARK_CAPTURE_PYTHON%" 1>&2
        endlocal & exit /b 2
    )
)

if not defined PY_CMD (
    where py >nul 2>&1
    if not errorlevel 1 (
        set "PY_CMD=py"
        set "PY_EXTRA=-3"
    )
)

if not defined PY_CMD (
    where python >nul 2>&1
    if not errorlevel 1 (
        set "PY_CMD=python"
    )
)

if not defined PY_CMD (
    echo [capture-agent] ERROR: Python 3 not found on PATH. Set ARK_CAPTURE_PYTHON or install Python 3. 1>&2
    endlocal & exit /b 2
)

if "%~1"=="" (
    "%PY_CMD%" %PY_EXTRA% "%AGENT_PY%" --config "%SCRIPT_DIR%\config.ark-stacked.example.json"
) else (
    "%PY_CMD%" %PY_EXTRA% "%AGENT_PY%" %*
)

set "RC=%ERRORLEVEL%"
endlocal & exit /b %RC%
