@echo off
chcp 65001 >nul
cd /d "%~dp0"

set "PY="
python -c "import httpx, lxml, PIL" >nul 2>nul
if not errorlevel 1 set "PY=python"
if defined PY goto run

py -3 -c "import httpx, lxml, PIL" >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if defined PY goto run

echo [书屋] 未找到可用的 Python 环境（需要 Python 3.10+ 以及 httpx、lxml、pillow）。
echo 请先执行： python -m pip install -r requirements.txt
pause
exit /b 1

:run
%PY% main.py
if errorlevel 1 pause