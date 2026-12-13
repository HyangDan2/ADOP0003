#!/usr/bin/env bash
# Run the contract-locked API with the real engines (SQLite + regression + adaptive).
# The first run seeds one synthetic sample project unless AMRE_SEED=0.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

HOST="${AMRE_HOST:-127.0.0.1}"
PORT="${AMRE_PORT:-8000}"

exec python3 -m uvicorn backend.api.main:create_app \
  --factory --host "${HOST}" --port "${PORT}" --reload
