#!/usr/bin/env bash
# ADOP0003 R2 B0.1 — closed-network launcher (demo mode).
# Serves the API and the prebuilt UI from one loopback origin, with the sample
# (합성) data loaded into the isolated demo database under this package's var/.
#   ./start.sh                # 기동 (합성 데이터)
#   ./start.sh --demo-reset   # 샘플 초기화 후 기동
set -euo pipefail

PKG_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ ! -x "${PKG_DIR}/env/bin/python" ]; then
  echo "start: the virtual environment is missing — run ${PKG_DIR}/install.sh first." >&2
  exit 2
fi

DATA_HOME="${R2_DATA_HOME:-${PKG_DIR}/var/r2}"
mkdir -p "${DATA_HOME}/demo"

export R2_DATA_HOME="${DATA_HOME}"
export R2_DEMO_DB="${R2_DEMO_DB:-${DATA_HOME}/demo/demo.sqlite3}"
export R2_OPERATING_DB="${R2_OPERATING_DB:-${DATA_HOME}/ops/adop0003-r2-ops.sqlite3}"
export R2_HOST="${R2_HOST:-127.0.0.1}"
export R2_PORT="${R2_PORT:-8000}"
# Keep a caller-provided PYTHONPATH (the offline verification guard arrives that way).
export PYTHONPATH="${PKG_DIR}/app${PYTHONPATH:+:${PYTHONPATH}}"

exec "${PKG_DIR}/env/bin/python" "${PKG_DIR}/run.py" \
  --host "${R2_HOST}" \
  --port "${R2_PORT}" \
  --home "${DATA_HOME}" \
  --web-dir "${PKG_DIR}/web" \
  "$@"
