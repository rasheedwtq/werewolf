@echo off
REM ==========================================================
REM   狼人杀 · 启动器（开发环境使用）
REM   打包后的绿色包无需此脚本，直接双击 werewolf.exe
REM ==========================================================

setlocal
cd /d "%~dp0"

REM 若未设置环境变量且 config.yaml 也没 key，提示设置
if "%WEREWOLF_API_KEY%"=="" (
    echo [检查] WEREWOLF_API_KEY 环境变量未设置
    findstr /C:"api_key: \"\"" config.yaml >nul 2>&1
    if not errorlevel 1 (
        echo.
        echo [!] config.yaml 中 api_key 为空，且无环境变量。
        echo     请选择以下任一方式设置：
        echo.
        echo       [1] 运行 setup_key.py 把 key 写入 config.yaml（base64 编码）
        echo       [2] 设置环境变量：set WEREWOLF_API_KEY=你的key
        echo.
        echo     现在尝试启动，如失败请按上述方法配置。
        echo.
    )
)

python main.py
if errorlevel 1 pause
