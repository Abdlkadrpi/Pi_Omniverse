@echo off
setlocal EnableExtensions
chcp 65001 >nul
set "PYTHONUTF8=1"

set "NODE_DIR=C:\Users\الريادة للحاسبات\Desktop\Omniverse_Agent_System"
set "LOG_DIR=%NODE_DIR%\logs"
set "LOG_FILE=%LOG_DIR%\tripoli_node.log"
set "PY_EXE=C:\Users\الريادة للحاسبات\AppData\Local\Programs\Python\Python313\python.exe"

if not exist "%LOG_DIR%" mkdir "%LOG_DIR%"
cd /d "%NODE_DIR%" || exit /b 1

if exist ".env.sovereign" (
    for /f "usebackq eol=# tokens=1,* delims==" %%A in (".env.sovereign") do (
        if not "%%A"=="" set "%%A=%%B"
    )
)

if "%PORT%"=="" set "PORT=5000"

if "%SOVEREIGN_HMAC_SECRET%"=="" (
    echo [%date% %time%] ERROR: missing SOVEREIGN_HMAC_SECRET >> "%LOG_FILE%"
    exit /b 1
)

if not exist "%PY_EXE%" (
    echo [%date% %time%] ERROR: Python313 not found at %PY_EXE% >> "%LOG_FILE%"
    exit /b 1
)

echo [%date% %time%] Starting Tripoli Node on port %PORT%... >> "%LOG_FILE%"
"%PY_EXE%" app.py >> "%LOG_FILE%" 2>&1
exit /b %ERRORLEVEL%
