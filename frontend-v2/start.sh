#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
python_bin="${PYTHON:-$PWD/../.venv/bin/python}"
if [[ ! -x "$python_bin" ]]; then python_bin="${PYTHON:-python}"; fi
(cd .. && exec "$python_bin" -m uvicorn --app-dir frontend-v2/backend app:app --host 127.0.0.1 --port 8000) &
backend=$!
trap 'kill "$backend" 2>/dev/null || true' EXIT
npm run dev -- --host 127.0.0.1 --port 3000 --strictPort
