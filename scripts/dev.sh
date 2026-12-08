#!/usr/bin/env bash
set -euo pipefail
project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$project_dir"
if [ ! -x backend/.venv/bin/python ]; then
  if command -v python3.12 >/dev/null 2>&1; then
    python3.12 -m venv backend/.venv
  elif [ -x /opt/anaconda3/bin/python ]; then
    /opt/anaconda3/bin/python -m venv backend/.venv
  else
    echo 'Установите Python 3.11/3.12 и создайте backend/.venv по backend/README.md.' >&2
    exit 1
  fi
  backend/.venv/bin/python -m pip install -r backend/requirements.lock
fi
if [ ! -d frontend/node_modules ]; then
  (cd frontend && npm ci)
fi
api_pid=''
ui_pid=''
cleanup() {
  [ -z "$api_pid" ] || kill "$api_pid" 2>/dev/null || true
  [ -z "$ui_pid" ] || kill "$ui_pid" 2>/dev/null || true
}
trap cleanup EXIT INT TERM
backend/.venv/bin/python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 &
api_pid=$!
(cd frontend && exec npm run dev -- --host 127.0.0.1 --port 5173 --strictPort) &
ui_pid=$!
while kill -0 "$api_pid" 2>/dev/null && kill -0 "$ui_pid" 2>/dev/null; do
  sleep 1
done
