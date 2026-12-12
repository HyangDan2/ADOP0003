#!/usr/bin/env bash
# Full contract verification: backend tests, manifest, frontend types/build.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

if ! command -v npm >/dev/null 2>&1; then
  for candidate in \
    "${NODE_BIN:-}" \
    /workspace/.tools/node-v22.20.0-linux-x64/bin \
    /workspace/.node/node-v20.18.1-linux-x64/bin \
    /usr/local/bin; do
    if [ -n "${candidate}" ] && [ -x "${candidate}/npm" ]; then
      export PATH="${candidate}:${PATH}"
      break
    fi
  done
fi

echo "== backend contract tests =="
python3 -m pytest tests/contracts -q

echo "== contract manifest =="
python3 scripts/contract_manifest.py --check

if command -v npm >/dev/null 2>&1; then
  echo "== frontend contract tests =="
  (cd frontend && npm run test --silent)

  echo "== frontend build =="
  (cd frontend && npm run build --silent >/dev/null)
  echo "frontend build OK"
else
  echo "npm not found — skipped frontend verification"
fi

echo "ALL CONTRACT CHECKS PASSED"
