@echo off
setlocal EnableExtensions

set "ROOT_DIR=%~dp0"
if "%ROOT_DIR:~-1%"=="\" set "ROOT_DIR=%ROOT_DIR:~0,-1%"

echo ==================================================
echo  Agentic Analytics Platform - Launcher
echo ==================================================

if /I "%~1"=="docker" (
    where docker >nul 2>nul
    if errorlevel 1 (
        echo [ERROR] Docker is not installed or not in PATH.
        exit /b 1
    )
    if not exist "%ROOT_DIR%\.env" (
        copy "%ROOT_DIR%\.env.docker.example" "%ROOT_DIR%\.env" >nul
        echo [INFO] Created .env from .env.docker.example
    )
    pushd "%ROOT_DIR%"
    docker compose up --build
    popd
    exit /b %ERRORLEVEL%
)

if not exist "%ROOT_DIR%\.env" (
    if exist "%ROOT_DIR%\.env.example" (
        copy "%ROOT_DIR%\.env.example" "%ROOT_DIR%\.env" >nul
        echo [INFO] Created .env from .env.example - populate required secrets before running.
        pause
        exit /b 1
    )
)

rem --- Check Node and npm ---
where node >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Node.js is not installed or not in PATH. Install Node 20+ and retry.
    pause
    exit /b 1
)
where npm >nul 2>nul
if errorlevel 1 (
    echo [ERROR] npm is not installed or not in PATH.
    pause
    exit /b 1
)
if not exist "%ROOT_DIR%\frontend\node_modules" (
    echo [ERROR] frontend\node_modules is missing. Run "cd frontend && npm install" first.
    pause
    exit /b 1
)

if exist "%LOCALAPPDATA%\agentic-pydeps" (
    set "PY_EXTRA_PATH=%LOCALAPPDATA%\agentic-pydeps;"
) else (
    set "PY_EXTRA_PATH="
)

rem --- Probe supported Python runtime (3.13 -> 3.12 -> 3.11 -> python) ---
set "PYTHON_CMD="
set "PYTHONPATH=%PY_EXTRA_PATH%"
py -3.13 -c "import sys, uvicorn; assert sys.version_info >= (3, 11)" >nul 2>nul
if not errorlevel 1 set "PYTHON_CMD=py -3.13"
if not defined PYTHON_CMD (
    py -3.12 -c "import sys, uvicorn; assert sys.version_info >= (3, 11)" >nul 2>nul
    if not errorlevel 1 set "PYTHON_CMD=py -3.12"
)
if not defined PYTHON_CMD (
    py -3.11 -c "import sys, uvicorn; assert sys.version_info >= (3, 11)" >nul 2>nul
    if not errorlevel 1 set "PYTHON_CMD=py -3.11"
)
if not defined PYTHON_CMD (
    python -c "import sys, uvicorn; assert sys.version_info >= (3, 11)" >nul 2>nul
    if not errorlevel 1 set "PYTHON_CMD=python"
)
if not defined PYTHON_CMD (
    py -3.13 -c "import sys; assert sys.version_info >= (3, 11)" >nul 2>nul
    if not errorlevel 1 set "PYTHON_CMD=py -3.13"
)
if not defined PYTHON_CMD (
    echo [ERROR] Python 3.11+ with project dependencies is required but was not found.
    pause
    exit /b 1
)
echo [INFO] Using Python runtime: %PYTHON_CMD%

set "API_PORT=8000"
set "FRONTEND_PORT=5173"

rem --- Warn if MySQL is not listening on 3306 ---
netstat -ano | findstr /R /C:":3306 .*LISTENING" >nul 2>nul
if errorlevel 1 (
    echo [WARN] MySQL does not appear to be listening on port 3306. Start MySQL if DB queries are needed.
)

rem --- Stop any existing project listeners on 8090, 8092, 8093, 8000, 5173 so restart is clean ---
for %%P in (8090 8092 8093 %API_PORT% %FRONTEND_PORT%) do (
    for /f "tokens=5" %%A in ('netstat -ano ^| findstr /R /C:":%%P .*LISTENING"') do (
        if NOT "%%A"=="0" (
            echo [INFO] Stopping existing process PID %%A on port %%P ...
            taskkill /PID %%A /T /F >nul 2>nul
        )
    )
)

echo [1/5] Starting MCP connector demonstration-crm on port 8090 ...
set "PYTHONPATH=%PY_EXTRA_PATH%%ROOT_DIR%\connectors\demo_mcp"
set "MCP_SERVER_ID=demonstration-crm"
set "MCP_PORT=8090"
set "DEMO_DATABASES=demo_crm"
set "MCP_ALLOWED_HOSTS=localhost:8090,127.0.0.1:8090"
start "MCP Connector - CRM (8090)" /D "%ROOT_DIR%\connectors\demo_mcp" cmd /k "%PYTHON_CMD% server.py"

if /I NOT "%~1"=="--crm-only" (
    echo [2/5] Starting MCP connector demonstration-erp on port 8092 ...
    set "MCP_SERVER_ID=demonstration-erp"
    set "MCP_PORT=8092"
    set "DEMO_DATABASES=demo_erp"
    set "MCP_ALLOWED_HOSTS=localhost:8092,127.0.0.1:8092"
    start "MCP Connector - ERP (8092)" /D "%ROOT_DIR%\connectors\demo_mcp" cmd /k "%PYTHON_CMD% server.py"

    echo [3/5] Starting MCP connector demonstration-hrms on port 8093 ...
    set "MCP_SERVER_ID=demonstration-hrms"
    set "MCP_PORT=8093"
    set "DEMO_DATABASES=demo_hrms"
    set "MCP_ALLOWED_HOSTS=localhost:8093,127.0.0.1:8093"
    start "MCP Connector - HRMS (8093)" /D "%ROOT_DIR%\connectors\demo_mcp" cmd /k "%PYTHON_CMD% server.py"
) else (
    echo [2-3/5] Skipping ERP/HRMS connectors for crm-only mode.
)

echo [4/5] Starting FastAPI backend on http://localhost:%API_PORT% ...
set "PYTHONPATH=%PY_EXTRA_PATH%%ROOT_DIR%\backend"
set "MCP_SERVER_ID="
set "MCP_PORT="
set "DEMO_DATABASES="
set "MCP_ALLOWED_HOSTS="
start "Agentic Analytics Backend" /D "%ROOT_DIR%\backend" cmd /k "%PYTHON_CMD% -m uvicorn app.main:app --host 0.0.0.0 --port %API_PORT% --reload"

echo [5/5] Starting React/Vite frontend on http://localhost:%FRONTEND_PORT% ...
set "PYTHONPATH="
start "Agentic Analytics Frontend" /D "%ROOT_DIR%\frontend" cmd /k "npm run dev -- --host --port %FRONTEND_PORT%"

echo.
echo Services are starting in separate windows:
echo   MCP CRM:  http://127.0.0.1:8090/mcp
if /I NOT "%~1"=="--crm-only" (
    echo   MCP ERP:  http://127.0.0.1:8092/mcp
    echo   MCP HRMS: http://127.0.0.1:8093/mcp
)
echo   Backend:  http://localhost:%API_PORT%/health
echo   Frontend: http://localhost:%FRONTEND_PORT%
echo.
echo Tip: Run "run_project.bat --crm-only" for CRM-only local testing, or "run_project.bat docker" for Docker Compose.
endlocal
