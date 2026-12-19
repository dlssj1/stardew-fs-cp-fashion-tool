@echo off
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
echo ==========================================
echo   Stardew FS Clothing Packager - Tests
echo ==========================================
echo.
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m unittest discover -s tests -v
) else (
    python -m unittest discover -s tests -v
)
echo.
if %errorlevel% equ 0 (
    echo [PASS] All regression tests passed!
) else (
    echo [FAIL] Some tests failed. Please check the output above!
)
pause
