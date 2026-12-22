@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist .venv (
  echo Создаю виртуальное окружение...
  python -m venv .venv || (echo Нужен Python 3.10+ : https://www.python.org/downloads/ & pause & exit /b 1)
)
call .venv\Scripts\activate.bat
echo Ставлю зависимости...
python -m pip install -q -r requirements.txt
echo.
echo Открываю http://127.0.0.1:8000  (остановить: Ctrl+C)
start "" http://127.0.0.1:8000
python -m uvicorn app.main:app --port 8000
