"""Fallback launcher scripts for the RC package.

The R1.0 package copied `release/package/{install.sh,start.sh,README-OFFLINE.md}`, but those
files were never committed to the repository, so a clean checkout cannot build a package with
them. `scripts/build_rc_package.py` uses the repository copies when they exist and writes these
instead when they do not, recording which source it used in RC_INFO.json and MANIFEST.md.

The fallback is deliberately plain: venv + `pip --no-index --find-links wheels`, then the
bundled launcher. It needs no network and no package manager.
"""

from __future__ import annotations

INSTALL_SH = r"""#!/usr/bin/env bash
# ADOP0003 AMRE — offline install (no index, no network).
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"

PY="${PYTHON:-python3}"
if ! command -v "$PY" >/dev/null 2>&1; then
  echo "install.sh: python3 not found. CPython 3.12 is required." >&2
  exit 1
fi
if ! "$PY" -c 'import sys; raise SystemExit(0 if sys.version_info[:2] == (3, 12) else 1)'; then
  echo "install.sh: CPython 3.12 is required (found $("$PY" -V 2>&1))." >&2
  exit 1
fi
if [ ! -d wheels ]; then
  echo "install.sh: wheels/ is missing from this package." >&2
  exit 1
fi

if [ ! -x .venv/bin/python ]; then
  echo "install.sh: creating .venv"
  "$PY" -m venv .venv
fi

echo "install.sh: installing pinned runtime from wheels/ (offline)"
./.venv/bin/python -m pip install --no-index --find-links wheels --disable-pip-version-check \
  -r requirements.lock.txt

./.venv/bin/python - <<'CHECK'
import sys

import fastapi
import numpy
import pandas
import scipy
import sklearn
import uvicorn

print(f"python           {sys.version.split()[0]}")
print(f"fastapi          {fastapi.__version__}")
print(f"uvicorn          {uvicorn.__version__}")
print(f"numpy            {numpy.__version__}")
print(f"pandas           {pandas.__version__}")
print(f"scipy            {scipy.__version__}")
print(f"scikit-learn     {sklearn.__version__}")
CHECK

mkdir -p var
echo "install.sh: done. Start with: bash start.sh"
"""

START_SH = r"""#!/usr/bin/env bash
# ADOP0003 AMRE — start the API and the built Workbench UI on one loopback origin.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"

PYBIN="${AMRE_PYTHON:-$HERE/.venv/bin/python}"
if [ ! -x "$PYBIN" ]; then
  echo "start.sh: $PYBIN is missing. Run install.sh first." >&2
  exit 1
fi

export AMRE_HOST="${AMRE_HOST:-127.0.0.1}"
export AMRE_PORT="${AMRE_PORT:-8000}"
if [ -n "${AMRE_DATA_DIR:-}" ] && [ -z "${AMRE_DATA_DB:-}" ]; then
  export AMRE_DATA_DB="$AMRE_DATA_DIR/amre.sqlite3"
fi
export AMRE_DATA_DB="${AMRE_DATA_DB:-$HERE/var/amre.sqlite3}"
mkdir -p "$(dirname "$AMRE_DATA_DB")"

if [ -n "${AMRE_WEB_DIST:-}" ]; then
  exec "$PYBIN" "$HERE/server.py" --web-dir "$AMRE_WEB_DIST"
fi
exec "$PYBIN" "$HERE/server.py"
"""

README_OFFLINE = r"""# ADOP0003 AMRE — offline package

1. `bash install.sh` — creates `.venv` and installs the pinned runtime from `wheels/`
   (no index, no network; CPython 3.12 required).
2. `bash start.sh` — starts the API and the built Workbench UI on http://127.0.0.1:8000.
   `AMRE_HOST`, `AMRE_PORT`, `AMRE_DATA_DIR` (state directory) are honoured.
3. Stop with Ctrl+C. Data lives under `var/` unless `AMRE_DATA_DIR` points elsewhere.

Verification tooling is in `rc/` (`verify_offline.sh`, `rc_smoke.py`, `rc_ui_check.py`,
`socket_audit.py`, `report_info.py`, `netguard/`). `BUILD_TARGETS.md` states which platforms
this archive was actually built and tested on; anything marked NOT RUN has no artifact here.
"""

LAUNCHERS: dict[str, tuple[str, int]] = {
    "install.sh": (INSTALL_SH, 0o755),
    "start.sh": (START_SH, 0o755),
    "README-OFFLINE.md": (README_OFFLINE, 0o644),
}
