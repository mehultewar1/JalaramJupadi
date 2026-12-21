@echo off
setlocal EnableExtensions EnableDelayedExpansion

title Jalaram Seva Trust - Receipt OCR & Excel Setup & Launcher
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
call :RefreshShortcut

echo ============================================================================
echo   Shree Jalaram Seva Trust - Receipt OCR ^& Excel Integration
echo   Automatic Bootstrap ^& Launcher (Windows)
echo ============================================================================
echo.

REM ---------------------------------------------------------------------------
REM 1. Ensure winget is available for auto-installing missing prerequisites
REM ---------------------------------------------------------------------------
where winget >nul 2>&1
if %ERRORLEVEL%==0 (
    set "HAS_WINGET=1"
) else (
    set "HAS_WINGET=0"
)

REM ---------------------------------------------------------------------------
REM 2. Check / Install Microsoft Visual C++ Redistributable (needed by Torch/Paddle)
REM ---------------------------------------------------------------------------
if not exist "%SystemRoot%\System32\vcruntime140_1.dll" (
    echo [INFO] Visual C++ Redistributable not detected.
    if "!HAS_WINGET!"=="1" (
        echo [SETUP] Installing Microsoft Visual C++ 2015-2022 Redistributable ^(x64^)...
        winget install --id Microsoft.VCRedist.2015+.x64 -e --silent --accept-source-agreements --accept-package-agreements
    ) else (
        echo [WARN] winget not found. Please install VC++ Redistributable x64 manually if PyTorch/Paddle fails to load.
    )
)

REM ---------------------------------------------------------------------------
REM 3. Check / Install Node.js LTS
REM ---------------------------------------------------------------------------
call :FindNode

where node >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    echo [INFO] Node.js not found on this machine.
    if "!HAS_WINGET!"=="1" (
        echo [SETUP] Installing Node.js LTS via winget...
        winget install --id OpenJS.NodeJS.LTS -e --accept-source-agreements --accept-package-agreements
        call :FindNode
    ) else (
        echo [ERROR] Node.js is not installed and winget is unavailable.
        echo         Please install Node.js LTS from https://nodejs.org/ and re-run this script.
        pause
        exit /b 1
    )
)

where node >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    echo [ERROR] Node.js installation finished but node.exe is not in PATH yet.
    echo         Please close and re-open this script so Windows refreshes PATH.
    pause
    exit /b 1
)

for /f "tokens=*" %%v in ('node -v') do echo [OK] Node.js detected: %%v

REM ---------------------------------------------------------------------------
REM 4. Check / Install Python 3.12 (required for PaddlePaddle + PaddleOCR + TrOCR)
REM ---------------------------------------------------------------------------
set "PY312="

py -3.12 --version >nul 2>&1
if %ERRORLEVEL%==0 (
    set "PY312=py -3.12"
)

if not defined PY312 call :FindPython312

if not defined PY312 (
    echo [INFO] Python 3.12 not found ^(required by PaddleOCR/PaddlePaddle^).
    where py >nul 2>&1
    if %ERRORLEVEL%==0 (
        echo [SETUP] Trying 'py install 3.12'...
        py install 3.12 >nul 2>&1
        py -3.12 --version >nul 2>&1
        if %ERRORLEVEL%==0 set "PY312=py -3.12"
    )
)

if not defined PY312 (
    if "!HAS_WINGET!"=="1" (
        echo [SETUP] Installing Python 3.12 via winget...
        winget install --id Python.Python.3.12 -e --accept-source-agreements --accept-package-agreements
        py -3.12 --version >nul 2>&1
        if %ERRORLEVEL%==0 (
            set "PY312=py -3.12"
        ) else (
            call :FindPython312
        )
    ) else (
        echo [ERROR] Python 3.12 is not installed and winget is unavailable.
        echo         Please install Python 3.12 from https://www.python.org/downloads/ and re-run this script.
        pause
        exit /b 1
    )
)

if not defined PY312 (
    echo [ERROR] Python 3.12 was installed but could not be located yet.
    echo         Please close and re-run this batch file so Windows refreshes PATH.
    pause
    exit /b 1
)

for /f "tokens=*" %%v in ('%PY312% --version') do echo [OK] Python detected: %%v

REM ---------------------------------------------------------------------------
REM 5. Create Python Virtual Environment & Install Backend Dependencies
REM ---------------------------------------------------------------------------
set "VENV_DIR=%ROOT%\backend\.venv"
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"
set "DEPS_MARKER=%VENV_DIR%\.deps_installed"

if exist "%VENV_PY%" (
    "%VENV_PY%" -c "import sys" >nul 2>&1
    if errorlevel 1 (
        echo [SETUP] This copy's Python environment does not run on this PC. Recreating it...
        rmdir /s /q "%VENV_DIR%"
    )
)

if not exist "%VENV_PY%" (
    echo.
    echo [SETUP] Creating Python 3.12 virtual environment in backend\.venv ...
    %PY312% -m venv "%VENV_DIR%"
    if %ERRORLEVEL% NEQ 0 (
        echo [ERROR] Failed to create Python virtual environment.
        pause
        exit /b 1
    )
)

if not exist "%DEPS_MARKER%" (
    echo.
    echo [SETUP] Installing Python OCR ^& FastAPI dependencies ^(first-time setup may take a few minutes^)...
    "%VENV_PY%" -m pip install --upgrade pip
    "%VENV_PY%" -m pip install -r "%ROOT%\backend\requirements.txt"
    if %ERRORLEVEL% NEQ 0 (
        echo [ERROR] Failed to install Python backend dependencies.
        pause
        exit /b 1
    )
    echo installed > "%DEPS_MARKER%"
    echo [OK] Backend Python dependencies installed.
) else (
    echo [OK] Backend virtual environment and dependencies already installed.
)

if not exist "%ROOT%\backend\models\trocr-base-handwritten\config.json" (
    echo.
    echo [SETUP] Bundling OCR models locally for offline use ^(one-time^)...
    "%VENV_PY%" "%ROOT%\backend\download_models.py"
) else (
    echo [OK] Offline OCR models already bundled locally.
)

REM ---------------------------------------------------------------------------
REM 6. Install Next.js Frontend Dependencies (node_modules)
REM ---------------------------------------------------------------------------
if not exist "%ROOT%\frontend\node_modules" (
    echo.
    echo [SETUP] Installing Next.js frontend dependencies ^(npm install^)...
    pushd "%ROOT%\frontend"
    call npm install
    if %ERRORLEVEL% NEQ 0 (
        popd
        echo [ERROR] Failed to install frontend npm dependencies.
        pause
        exit /b 1
    )
    popd
    echo [OK] Frontend dependencies installed.
) else (
    echo [OK] Frontend node_modules already installed.
)

REM ---------------------------------------------------------------------------
REM 7. Start FastAPI Backend & Next.js Frontend (no console windows)
REM ---------------------------------------------------------------------------
echo.
echo [START] Launching FastAPI and Next.js in the background...
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%\start-servers.ps1" -Root "%ROOT%"
if %ERRORLEVEL% NEQ 0 (
    echo [ERROR] Could not start the servers. See the logs folder for details.
    pause
    exit /b 1
)

call :RefreshShortcut

echo [DONE] App is running in the background. Browser will open to http://localhost:3000
echo        To stop it, run stop-app.bat
timeout /t 2 /nobreak >nul
exit /b 0

REM ---------------------------------------------------------------------------
REM Helpers. Locations come from this script's folder and the current PC.
REM ---------------------------------------------------------------------------
:FindNode
set "NODE_DIR="
for /f "delims=" %%P in ('where node 2^>nul') do (
    echo %%P | findstr /i "WindowsApps" >nul
    if errorlevel 1 if not defined NODE_DIR set "NODE_DIR=%%~dpP"
)
if not defined NODE_DIR if exist "%ProgramFiles%\nodejs\node.exe" set "NODE_DIR=%ProgramFiles%\nodejs"
if not defined NODE_DIR if exist "%ProgramFiles(x86)%\nodejs\node.exe" set "NODE_DIR=%ProgramFiles(x86)%\nodejs"
if not defined NODE_DIR if exist "%LocalAppData%\Programs\nodejs\node.exe" set "NODE_DIR=%LocalAppData%\Programs\nodejs"
if defined NODE_DIR (
    if "!NODE_DIR:~-1!"=="\" set "NODE_DIR=!NODE_DIR:~0,-1!"
    set "PATH=!NODE_DIR!;!PATH!"
)
exit /b 0

:FindPython312
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
    set "PY312=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
    exit /b 0
)
for /f "delims=" %%P in ('where python 2^>nul') do (
    echo %%P | findstr /i "WindowsApps" >nul
    if errorlevel 1 (
        "%%P" -c "import sys; raise SystemExit(0 if sys.version_info[:2]==(3,12) else 1)" >nul 2>&1
        if not errorlevel 1 (
            set "PY312=%%P"
            exit /b 0
        )
    )
)
exit /b 0

:RefreshShortcut
powershell -NoProfile -ExecutionPolicy Bypass -File "%ROOT%\update-shortcut.ps1" -Root "%ROOT%"
exit /b 0
