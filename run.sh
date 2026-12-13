#!/usr/bin/env bash
# Agentics OS — Termux / Linux / macOS launcher.
set -euo pipefail

cd "$(dirname "$0")"

if [ ! -x ".venv/bin/python" ]; then
  echo "Creating local virtual environment…"
  python -m venv .venv
  echo "Installing dependencies (first run can take a while on Termux)…"
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -r requirements.txt
fi

HOST="${AGENTICS_HOST:-127.0.0.1}"
PORT="${AGENTICS_PORT:-8000}"
echo "Starting Agentics OS at http://${HOST}:${PORT}"
exec .venv/bin/python -m uvicorn backend.main:app --host "$HOST" --port "$PORT"
