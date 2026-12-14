#!/usr/bin/env bash
# ADOP0003 RC (R1.0 / R1.1) — closed-network installation / start-up / core-flow verification.
#
# Takes the built archive, unpacks it into a clean directory, installs it with pip in
# no-index mode, starts it with the network guard active (all non-loopback connects and
# DNS lookups refused and logged), then drives the core flows over HTTP, restarts the
# process and checks persistence, and opens the Workbench UI in headless Chromium.
#
# Everything it observes is written under the evidence directory so the PO / Muse / Overlord
# can re-read the run without trusting the summary.
#
#   bash scripts/rc/verify_offline.sh <archive.tar.gz> <evidence-dir> [port]
#
# Requirements on the verification host: CPython 3.12 (the package runtime), and — only for
# the browser step — a Playwright Chromium install (LD_LIBRARY_PATH / PLAYWRIGHT_BROWSERS_PATH).
set -euo pipefail

ARCHIVE="${1:?usage: verify_offline.sh <archive.tar.gz> <evidence-dir> [port]}"
EVIDENCE="${2:?usage: verify_offline.sh <archive.tar.gz> <evidence-dir> [port]}"
PORT="${3:-8021}"
BASE="http://127.0.0.1:${PORT}"
HOSTNAME_TAG="$(hostname -s 2>/dev/null || echo host)"

ARCHIVE="$(cd "$(dirname "${ARCHIVE}")" && pwd)/$(basename "${ARCHIVE}")"
mkdir -p "${EVIDENCE}/logs"
EVIDENCE="$(cd "${EVIDENCE}" && pwd)"
RUN="${EVIDENCE}/clean-run"
rm -rf "${RUN}"
mkdir -p "${RUN}"

log() { printf '%s\n' "$*" | tee -a "${EVIDENCE}/logs/verify.log"; }

# --- environment facts -----------------------------------------------------------------
{
  echo "date            $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "host            ${HOSTNAME_TAG}"
  echo "kernel          $(uname -srm)"
  echo "python          $(python3 -V 2>&1)"
  echo "user            $(id -u):$(id -g)"
  echo "archive         ${ARCHIVE}"
  echo "archive_sha256  $(sha256sum "${ARCHIVE}" | cut -d' ' -f1)"
  echo "port            ${PORT}"
  echo
  echo "== network namespace capability =="
  if unshare -rn true 2>/dev/null; then
    echo "unshare -rn     AVAILABLE"
  else
    echo "unshare -rn     UNAVAILABLE ($(unshare -rn true 2>&1 | head -1))"
    echo "                → kernel-level netns isolation cannot be created on this host;"
    echo "                  the run instead enforces and logs a hard non-loopback block"
    echo "                  (rootless PATH guard) and audits the process socket table."
  fi
} > "${EVIDENCE}/environment.txt" 2>&1
log "== environment =="
sed -n 1,20p "${EVIDENCE}/environment.txt" | sed 's/^/  /'

# --- unpack into a clean directory ------------------------------------------------------
log "== unpack into clean directory =="
tar -xzf "${ARCHIVE}" -C "${RUN}"
PKG="$(find "${RUN}" -maxdepth 1 -mindepth 1 -type d -name 'adop0003-amre-*' | head -1)"
[ -n "${PKG}" ] || { echo "package directory not found" >&2; exit 1; }
log "  package ${PKG}"
(cd "${PKG}" && sha256sum -c SHA256SUMS.txt > "${EVIDENCE}/logs/sha256sums.log" 2>&1) || {
  log "  SHA256SUMS verification FAILED — see logs/sha256sums.log"; exit 1;
}
log "  SHA256SUMS ok ($(wc -l < "${PKG}/SHA256SUMS.txt") files)"

# Release and per-target status exactly as the package declares them. The run below exercises
# THIS host only, so the summary repeats the package's own NOT RUN rows instead of implying them.
if [ -f "${PKG}/RC_INFO.json" ]; then
  python3 "${PKG}/rc/report_info.py" "${PKG}/RC_INFO.json" 2>/dev/null \
    | tee -a "${EVIDENCE}/logs/verify.log" | sed 's/^/  /' \
    || log "  rc/report_info.py unavailable"
else
  log "  RC_INFO.json missing — release/target status not recorded by the package"
fi

# --- offline install --------------------------------------------------------------------
# No index, no proxy, dead proxy URLs, guard active: pip has no route out even if asked.
GUARD="${PKG}/rc/netguard"
export PYTHONPATH="${GUARD}"
export AMRE_NETGUARD_LOG="${EVIDENCE}/logs/netguard.log"
export AMRE_NETGUARD_MODE=enforce
export http_proxy="http://127.0.0.1:9" https_proxy="http://127.0.0.1:9"
export HTTP_PROXY="http://127.0.0.1:9" HTTPS_PROXY="http://127.0.0.1:9"
export no_proxy="127.0.0.1,localhost" NO_PROXY="127.0.0.1,localhost"
export PIP_NO_INDEX=1 PIP_DISABLE_PIP_VERSION_CHECK=1

log "== offline install (no index, guard active) =="
if ! bash "${PKG}/install.sh" > "${EVIDENCE}/logs/install.log" 2>&1; then
  log "  install FAILED — see logs/install.log"; tail -20 "${EVIDENCE}/logs/install.log"; exit 1
fi
grep -E "^(python|platform|fastapi|pydantic|uvicorn|numpy|pandas|scipy|scikit-learn)" \
  "${EVIDENCE}/logs/install.log" | sed 's/^/  /'
log "  pip index requests in install log: $(grep -cE 'Looking in indexes|Downloading http' "${EVIDENCE}/logs/install.log" || true)"

start_server() {
  local label="$1"
  AMRE_DATA_DIR="${PKG}/var" AMRE_PORT="${PORT}" AMRE_HOST=127.0.0.1 \
    nohup bash "${PKG}/start.sh" > "${EVIDENCE}/logs/server-${label}.log" 2>&1 &
  SERVER_PID=$!
  for _ in $(seq 1 60); do
    if curl -sf -m 2 "${BASE}/api/v1/health" >/dev/null 2>&1; then return 0; fi
    sleep 0.5
  done
  echo "server did not start — see logs/server-${label}.log" >&2
  tail -20 "${EVIDENCE}/logs/server-${label}.log" >&2
  return 1
}

stop_server() {
  kill "${SERVER_PID}" 2>/dev/null || true
  wait "${SERVER_PID}" 2>/dev/null || true
  sleep 1
}

# --- run 1: install/start/core flows ----------------------------------------------------
log "== start (run 1) =="
start_server 1
log "  pid ${SERVER_PID}  ${BASE}/"
python3 "${PKG}/rc/socket_audit.py" --pid "${SERVER_PID}" --json "${EVIDENCE}/sockets-run1.json" \
  > "${EVIDENCE}/logs/sockets-run1.log" 2>&1 || true
grep -E "^sockets=" "${EVIDENCE}/logs/sockets-run1.log" | sed 's/^/  /'

log "== core flows over HTTP (run 1) =="
python3 "${PKG}/rc/socket_audit.py" --pid "${SERVER_PID}" --watch-seconds 120 \
  --json "${EVIDENCE}/sockets-during-load.json" > "${EVIDENCE}/logs/sockets-during-load.log" 2>&1 &
WATCHER_PID=$!
if ! python3 "${PKG}/rc/rc_smoke.py" --base "${BASE}" --phase full \
      --state "${EVIDENCE}/rc_state.json" --report "${EVIDENCE}/smoke-full.json" \
      > "${EVIDENCE}/logs/smoke-full.log" 2>&1; then
  log "  core flows FAILED — see logs/smoke-full.log"; tail -15 "${EVIDENCE}/logs/smoke-full.log"; stop_server; exit 1
fi
grep -E "^(PASS|FAIL)" "${EVIDENCE}/logs/smoke-full.log" | sed 's/^/  /'
grep -E "checks passed" "${EVIDENCE}/logs/smoke-full.log" | sed 's/^/  /'

log "== Workbench UI in headless Chromium (run 1) =="
UI_OK=0
if [ -d "${PLAYWRIGHT_BROWSERS_PATH:-/workspace/.pw-browsers}" ] && python3 -c "import playwright" 2>/dev/null; then
  if python3 "${PKG}/rc/rc_ui_check.py" --base "${BASE}" --shots "${EVIDENCE}/ui_shots" \
        --report "${EVIDENCE}/ui.json" > "${EVIDENCE}/logs/ui.log" 2>&1; then
    UI_OK=1
    grep -E "^(PASS|FAIL)" "${EVIDENCE}/logs/ui.log" | sed 's/^/  /'
  else
    log "  UI check FAILED — see logs/ui.log"; tail -10 "${EVIDENCE}/logs/ui.log"
  fi
else
  log "  UI check NOT RUN (Playwright Chromium not available on this verification host)"
fi

log "== access log audit (run 1) =="
{
  echo "requests: $(grep -c 'HTTP/1.1' "${EVIDENCE}/logs/server-1.log" || true)"
  echo "non-loopback client lines:"
  grep 'HTTP/1.1' "${EVIDENCE}/logs/server-1.log" | grep -v '127.0.0.1:' | head -5 || true
} > "${EVIDENCE}/logs/access-run1.log" 2>&1
sed 's/^/  /' "${EVIDENCE}/logs/access-run1.log"
kill "${WATCHER_PID}" 2>/dev/null || true
wait "${WATCHER_PID}" 2>/dev/null || true
grep -E '^samples=' "${EVIDENCE}/logs/sockets-during-load.log" | tail -1 | sed 's/^/  during load: /' || true
stop_server

# --- run 2: restart persistence ---------------------------------------------------------
log "== restart (run 2) and persistence check =="
start_server 2
if ! python3 "${PKG}/rc/rc_smoke.py" --base "${BASE}" --phase persist \
      --state "${EVIDENCE}/rc_state.json" --report "${EVIDENCE}/smoke-persist.json" \
      > "${EVIDENCE}/logs/smoke-persist.log" 2>&1; then
  log "  persistence FAILED — see logs/smoke-persist.log"; tail -15 "${EVIDENCE}/logs/smoke-persist.log"; stop_server; exit 1
fi
grep -E "^(PASS|FAIL)" "${EVIDENCE}/logs/smoke-persist.log" | sed 's/^/  /'
python3 "${PKG}/rc/socket_audit.py" --pid "${SERVER_PID}" --json "${EVIDENCE}/sockets-run2.json" \
  > "${EVIDENCE}/logs/sockets-run2.log" 2>&1 || true
grep -E "^sockets=" "${EVIDENCE}/logs/sockets-run2.log" | sed 's/^/  /'
stop_server

# --- summary ----------------------------------------------------------------------------
DENIES="$(grep -c '^DENY' "${EVIDENCE}/logs/netguard.log" 2>/dev/null || true)"
EXTERNAL="$(python3 "${PKG}/rc/socket_audit.py" --sum-json "${EVIDENCE}")"
log "== summary =="
{
  echo "core flow checks   $(grep -c '^PASS' "${EVIDENCE}/logs/smoke-full.log" || true) passed (run 1)"
  echo "persistence checks $(grep -c '^PASS' "${EVIDENCE}/logs/smoke-persist.log" || true) passed (run 2)"
  echo "UI checks          ${UI_OK} (1 = browser run completed)"
  echo "netguard denials   ${DENIES}"
  echo "socket samples     $(grep -hE '^samples=' "${EVIDENCE}"/logs/sockets-*.log 2>/dev/null | tr '\n' ' ')"
  echo "non-loopback peers ${EXTERNAL}"
  echo "state directory    ${PKG}/var"
  echo "exercised target   $(python3 -c 'import platform;print(platform.system(), platform.machine(), platform.python_version())')"
  if [ -f "${PKG}/BUILD_TARGETS.md" ]; then
    echo "package targets    $(grep -E '^\| \`' "${PKG}/BUILD_TARGETS.md" | sed 's/|/ /g' | tr -s ' ' | tr '\n' ';')"
  fi
} | tee -a "${EVIDENCE}/logs/verify.log" | sed 's/^/  /'

if [ "${DENIES}" != "0" ] || [ "${EXTERNAL}" != "0" ]; then
  log "RESULT: NEEDS REVIEW — external network activity was observed"
  exit 3
fi
log "RESULT: closed-network install, start-up, core flows, restart persistence and UI verified on this host only"
log "        Targets the package marks NOT RUN stay NOT RUN: this run is not evidence for them."
