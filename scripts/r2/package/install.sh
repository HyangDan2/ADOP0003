#!/usr/bin/env bash
# ADOP0003 R2 B0.1 — offline installer for the demo (합성 데이터) package.
# Creates a self-contained virtual environment from the bundled wheels only:
# pip runs with --no-index and never contacts an index, mirror or CDN.
set -euo pipefail

PKG_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_BIN="${PYTHON:-python3}"

if ! command -v "${PYTHON_BIN}" >/dev/null 2>&1; then
  echo "install: '${PYTHON_BIN}' not found. Install CPython 3.12 first (this package is built for 3.12)." >&2
  exit 2
fi

"${PYTHON_BIN}" - <<'PY'
import sys
if sys.version_info[:2] != (3, 12):
    sys.exit(
        f"install: CPython 3.12.x is required (found {sys.version.split()[0]}). "
        "The bundled wheels are cp312 linux_x86_64."
    )
print(f"install: python {sys.version.split()[0]} at {sys.executable}")
PY

rm -rf "${PKG_DIR}/env"
echo "== create virtual environment =="
"${PYTHON_BIN}" -m venv "${PKG_DIR}/env"

echo "== install bundled wheels (no index, offline) =="
PIP_NO_INDEX=1 \
PIP_DISABLE_PIP_VERSION_CHECK=1 \
PIP_INDEX_URL="http://127.0.0.1:9/no-network" \
PIP_CONFIG_FILE="${PKG_DIR}/.no-pip-config" \
"${PKG_DIR}/env/bin/python" -m pip install \
  --no-index \
  --find-links "${PKG_DIR}/wheels" \
  --requirement "${PKG_DIR}/requirements.lock.txt"

echo "== installed runtime =="
"${PKG_DIR}/env/bin/python" - <<'PY'
import platform

import fastapi
import numpy
import openpyxl
import pydantic
import uvicorn

print(f"python      {platform.python_version()}")
print(f"platform    {platform.platform()}")
print(f"fastapi     {fastapi.__version__}")
print(f"pydantic    {pydantic.VERSION}")
print(f"uvicorn     {uvicorn.__version__}")
print(f"numpy       {numpy.__version__}")
print(f"openpyxl    {openpyxl.__version__}")
PY

echo
echo "install: done. Start the demo server with:"
echo "    ${PKG_DIR}/start.sh              # http://127.0.0.1:8000/"
