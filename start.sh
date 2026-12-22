#!/usr/bin/env bash
# Запуск на macOS и Linux: ./start.sh
set -e
cd "$(dirname "$0")"
PY=$(command -v python3 || command -v python || true)
if [ -z "$PY" ] || ! "$PY" -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
  echo "Нужен Python 3.10 или новее: https://www.python.org/downloads/"; exit 1
fi
[ -d .venv ] || "$PY" -m venv .venv
if ! cmp -s requirements.txt .venv/installed.txt; then
  echo "Устанавливаю компоненты, первый раз это занимает несколько минут..."
  .venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt
  cp requirements.txt .venv/installed.txt
fi
exec .venv/bin/python run.py
