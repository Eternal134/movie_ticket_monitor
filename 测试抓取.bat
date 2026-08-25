@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === 猫眼排场监控 - 测试模式 ===
echo 单次抓取排场数据, 验证配置是否正确
echo.
".venv\Scripts\python.exe" monitor.py --test
pause
