#!/usr/bin/env bash
# ADOP0003 AMRE R1.0 RC — closed-network launcher.
# Serves the frozen API and the prebuilt Workbench UI from one loopback origin.
# All state stays under this package's var/ directory unless AMRE_* paths are given.
set -euo pipefail

PKG_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ ! -x "${PKG_DIR}/env/bin/python" ]; then
  echo "start: the virtual environment is missing — run ${PKG_DIR}/install.sh first." >&2
  exit 2
fi

DATA_DIR="${AMRE_DATA_DIR:-${PKG_DIR}/var}"
mkdir -p "${DATA_DIR}"

export AMRE_DATA_DB="${AMRE_DATA_DB:-${DATA_DIR}/amre.sqlite3}"
export AMRE_ADAPTIVE_STATE="${AMRE_ADAPTIVE_STATE:-${DATA_DIR}/adaptive/state.json}"
export AMRE_MODEL_REGISTRY="${AMRE_MODEL_REGISTRY:-${DATA_DIR}/models/registry.json}"
export AMRE_ARTIFACT_DIR="${AMRE_ARTIFACT_DIR:-${DATA_DIR}/artifacts}"
export AMRE_HOST="${AMRE_HOST:-127.0.0.1}"
export AMRE_PORT="${AMRE_PORT:-8000}"
# Keep any caller-provided PYTHONPATH (the offline verification guard uses it).
export PYTHONPATH="${PKG_DIR}/app${PYTHONPATH:+:${PYTHONPATH}}"

exec "${PKG_DIR}/env/bin/python" "${PKG_DIR}/server.py" \
  --host "${AMRE_HOST}" \
  --port "${AMRE_PORT}" \
  --web-dir "${PKG_DIR}/web"
