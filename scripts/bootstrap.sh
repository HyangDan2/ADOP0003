#!/usr/bin/env bash
# One-time local setup for the closed-network development environment.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

echo "== python packages =="
python3 -m pip install -e ".[dev]"

echo "== runtime inventory =="
python3 scripts/check_env.py

if command -v npm >/dev/null 2>&1 || [ -x /workspace/.tools/node-v22.20.0-linux-x64/bin/npm ]; then
  export PATH="/workspace/.tools/node-v22.20.0-linux-x64/bin:${PATH}"
  echo "== frontend packages =="
  (cd frontend && npm ci)
else
  echo "npm not found — frontend dependencies were not installed"
fi
