@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ========================================================
echo   星露谷 1.6 服装/发型 FS ^& CP 工具 - 首次一键安装依赖
echo ========================================================
echo.
python --version >nul 2>&1
if errorlevel 1 (
    echo [错误] 未检测到可用的 Python 环境！
    echo 请先安装 Python 3.10 或更高版本（https://www.python.org/downloads/），
    echo 安装时务必勾选 "Add Python to PATH" 与自带的 tcl/tk 组件，然后重新双击本脚本。
    echo.
    pause
    exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
    echo [1/2] 正在创建独立虚拟环境 .venv ...
    python -m venv .venv
    if errorlevel 1 (
        echo [错误] 创建虚拟环境 .venv 失败，请确认 Python 3.10+ 安装完整。
        pause
        exit /b 1
    )
) else (
    echo [1/2] 检测到已存在 .venv 虚拟环境，跳过创建。
)
echo [2/2] 正在安装 requirements.txt 所需依赖，请稍候...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo [错误] 依赖安装失败，请检查网络连接后重试。
    pause
    exit /b 1
)
echo.
echo ========================================================
echo [完成] 依赖已全部安装成功！
echo 以后直接双击 启动工具.bat 即可运行。
echo ========================================================
pause
