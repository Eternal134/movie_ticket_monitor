@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === 猫眼排场监控 - 启动 ===
echo 按 Ctrl+C 停止监控
echo.
".venv\Scripts\python.exe" monitor.py
pause
