#!/usr/bin/env sh
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  echo "Создаю виртуальное окружение..."
  python3 -m venv .venv
fi
. .venv/bin/activate
echo "Ставлю зависимости..."
pip install -q -r requirements.txt
echo
echo "Откройте http://127.0.0.1:8000  (остановить: Ctrl+C)"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
