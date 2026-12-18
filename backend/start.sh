#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
PY=$(command -v python3 || command -v python)
"$PY" -m pip install -r requirements.txt
echo "Tagrail API: http://localhost:8000  (docs: /api/docs)"
exec "$PY" -m uvicorn app.main:app --reload --port 8000
