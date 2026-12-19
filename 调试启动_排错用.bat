@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [调试模式] 正在启动星露谷 1.6 服装/发型 FS ^& CP 打包工具...
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m src.gui
) else (
    python -m src.gui
)
echo.
echo 程序已退出（错误码：%ERRORLEVEL%）。如遇异常可同时查看根目录 crash.log。
pause
