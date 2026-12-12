#!/usr/bin/env bash
# Run the Vite dev server for the WO-0004 workspace.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../frontend"

if ! command -v npm >/dev/null 2>&1; then
  for candidate in \
    "${NODE_BIN:-}" \
    /workspace/.tools/node-v22.20.0-linux-x64/bin \
    /workspace/.node/node-v20.18.1-linux-x64/bin; do
    if [ -n "${candidate}" ] && [ -x "${candidate}/npm" ]; then
      export PATH="${candidate}:${PATH}"
      break
    fi
  done
fi

if [ ! -d node_modules ]; then
  npm ci
fi
exec npm run dev
