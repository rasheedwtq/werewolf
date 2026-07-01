@echo off
REM ==========================================================
REM   Force UTF-8 mode for all Python invocations in this script.
REM   Prevents GBK codec errors on Chinese Windows when reading
REM   UTF-8-encoded files (e.g. requirements.txt with comments).
REM ==========================================================
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
chcp 65001 > nul
setlocal

cd /d "%~dp0"

echo.
echo [1/5] Checking Python environment...
python --version >nul 2>&1
if errorlevel 1 (
    echo [!] Python not found. Please install Python 3.9+ and add to PATH.
    pause
    exit /b 1
)

echo.
echo [2/5] Installing dependencies...
python -m pip install -r requirements.txt
if errorlevel 1 (
    echo [!] Dependency installation failed.
    pause
    exit /b 1
)

echo.
echo [3/5] Cleaning old build artifacts...
if exist build rmdir /s /q build
if exist dist  rmdir /s /q dist
if exist werewolf.spec del /q werewolf.spec

echo.
echo [4/5] Stripping UTF-8 BOM (IDE may add it, breaks Python/cmd/pip)...
python strip_bom.py
if errorlevel 1 (
    echo [!] BOM cleanup failed.
    pause
    exit /b 1
)

echo.
echo [5/5] Building (may take a minute)...
python -m PyInstaller ^
    --name werewolf ^
    --console ^
    --onedir ^
    --noconfirm ^
    --clean ^
    --add-data "config.yaml;." ^
    --collect-all rich ^
    --collect-all httpx ^
    main.py

if errorlevel 1 (
    echo.
    echo [!] Build failed.
    pause
    exit /b 1
)

echo.
echo ==========================================================
echo   Build complete!
echo   Output: dist\werewolf\
echo.
echo   Distribution:
echo     1. Compress dist\werewolf\ into a zip
echo     2. User extracts and double-clicks werewolf.exe
echo.
echo   API Key (first run):
echo     - Recommended: set env var WEREWOLF_API_KEY
echo     - Or run setup_key.exe to encode it
echo ==========================================================
echo.
pause
