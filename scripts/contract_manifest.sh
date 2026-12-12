#!/usr/bin/env bash
# Freeze evidence: hash every contract artifact and optionally verify it.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

python3 scripts/contract_manifest.py "$@"
