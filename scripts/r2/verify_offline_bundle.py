#!/usr/bin/env python3
"""ADOP0003 R2 B0.1 — closed-network verification of a built bundle.

Takes the archive, unpacks it into a clean directory, checks ``SHA256SUMS.txt``,
installs it with ``PIP_NO_INDEX`` and dead proxies, starts it under the closed-network
guard (``rc/netguard``: every non-loopback connect/DNS refused and logged), then checks

* health + demo mode (dataset origin ``sample``, 100 parts, 1,221 valid observations,
  8 product models, 3 scenarios) and that the demo database on disk holds
  100 / 1,224 / 1,221 / 8 / 46 / 3 rows,
* the four-screen API surface (dashboard, parts, products, updates) and that the UI
  is served from the same origin,
* a real price update from a sample scenario: related models move, unrelated models
  keep their total, then the update is restored to the previous state,
* 샘플 초기화 (``demo_db reset`` + ``start.sh --demo-reset``) and a restart, which
  returns the product (store rows and update history) to the synthetic baseline,
* that the demo database and the operating database are separate files and that the
  operating database was never created,
* that the process opened no non-loopback socket, and how many attempts the guard denied.

Everything observed is written under ``--evidence`` so the PO/QA can re-read the run
without trusting the summary.

    python3 rc/verify_offline_bundle.py --archive <archive.tar.gz> --evidence <dir> [--port 8123]

Requirement on the verification host: CPython 3.12 and bash (the package runtime).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

CHECKS: list[dict[str, Any]] = []


def check(check_id: str, ok: bool, detail: Any = "", warn: bool = False) -> bool:
    CHECKS.append({"id": check_id, "ok": bool(ok), "detail": detail, "warn": warn})
    print(f"{'PASS' if ok else ('WARN' if warn else 'FAIL')}  {check_id}  {_short(detail)}", flush=True)
    return ok


def _short(detail: Any, limit: int = 200) -> str:
    text = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def http_json(url: str, *, method: str = "GET", body: Any = None, timeout: float = 10.0) -> Any:
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - loopback only
        return json.loads(response.read().decode("utf-8"))


def http_status(url: str, timeout: float = 10.0) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:  # noqa: S310 - loopback only
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")


def socket_inodes(pid: int) -> set[str]:
    inodes: set[str] = set()
    fd_dir = Path(f"/proc/{pid}/fd")
    try:
        for entry in fd_dir.iterdir():
            try:
                target = os.readlink(entry)
            except OSError:
                continue
            match = re.fullmatch(r"socket:\[(\d+)\]", target)
            if match:
                inodes.add(match.group(1))
    except (FileNotFoundError, PermissionError):
        pass
    return inodes


def _decode_proc_address(value: str) -> str:
    host_hex = value.split(":")[0]
    if len(host_hex) == 8:
        octets = [int(host_hex[i : i + 2], 16) for i in (6, 4, 2, 0)]
        return ".".join(str(part) for part in octets)
    words = [host_hex[i : i + 2] for i in range(0, len(host_hex), 2)]
    text = "".join(reversed(words))
    return ":".join(text[i : i + 4] for i in range(0, len(text), 4)) or "::"


def non_loopback_sockets(pid: int) -> list[dict[str, str]]:
    """Sockets owned by ``pid`` whose peer is not this machine's loopback."""

    inodes = socket_inodes(pid)
    if not inodes:
        return []
    findings: list[dict[str, str]] = []
    for table in ("tcp", "tcp6"):
        path = Path(f"/proc/{pid}/net/{table}")
        if not path.is_file():
            continue
        for line in path.read_text().splitlines()[1:]:
            fields = line.split()
            if len(fields) < 10:
                continue
            local, remote, state, inode = fields[1], fields[2], fields[3], fields[9]
            if inode not in inodes:
                continue
            if state not in {"01", "02", "03"}:  # ESTABLISHED, SYN_SENT, SYN_RECV
                continue
            peer = _decode_proc_address(remote)
            if peer.startswith("127.") or peer in {"::1", "0.0.0.0", "::"}:
                continue
            findings.append(
                {
                    "local": _decode_proc_address(local),
                    "peer": peer,
                    "state": state,
                    "table": table,
                    "inode": inode,
                }
            )
    return findings


def verify_sums(package: Path, log: Path) -> tuple[bool, int]:
    sums_file = package / "SHA256SUMS.txt"
    if not sums_file.is_file():
        return False, 0
    lines = [line for line in sums_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    problems: list[str] = []
    for line in lines:
        digest, _, relative = line.partition("  ")
        target = package / relative
        if not target.is_file():
            problems.append(f"missing {relative}")
            continue
        actual = sha256_file(target)
        if actual != digest:
            problems.append(f"mismatch {relative}")
    log.write_text("\n".join(problems) + ("\n" if problems else ""), encoding="utf-8")
    return not problems, len(lines)


def db_counts(path: Path) -> dict[str, int]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        def count(sql: str) -> int:
            return int(conn.execute(sql).fetchone()[0])

        return {
            "parts": count("SELECT COUNT(*) FROM parts"),
            "observations": count("SELECT COUNT(*) FROM price_observations"),
            "active_observations": count("SELECT COUNT(*) FROM price_observations WHERE state='active'"),
            "products": count("SELECT COUNT(*) FROM product_models"),
            "bom_lines": count("SELECT COUNT(*) FROM bom_lines"),
            "scenarios": count("SELECT COUNT(*) FROM scenarios"),
        }
    finally:
        conn.close()


def store_counts(path: Path) -> dict[str, int]:
    """Row counts of the product store (``storage/schema.py`` DDL)."""

    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        def count(table: str) -> int:
            return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])

        return {
            "parts": count("parts"),
            "observations": count("price_observations"),
            "products": count("products"),
            "bom_lines": count("bom_lines"),
            "update_events": count("update_events"),
        }
    finally:
        conn.close()


def demo_db_status(path: Path) -> dict[str, Any]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return {
            "loads": [
                dict(row)
                for row in conn.execute(
                    "SELECT action, loaded_at, parts, observations FROM demo_load_log ORDER BY load_id DESC LIMIT 5"
                )
            ]
        }
    finally:
        conn.close()


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def db_meta(path: Path) -> dict[str, str]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return {row[0]: row[1] for row in conn.execute("SELECT key, value FROM dataset_meta")}
    finally:
        conn.close()


class Server:
    def __init__(self, package: Path, port: int, log_dir: Path, guard_dir: Path | None, guard_log: Path) -> None:
        self.package = package
        self.port = port
        self.log_dir = log_dir
        self.guard_dir = guard_dir
        self.guard_log = guard_log
        self.process: subprocess.Popen | None = None
        self.log_handle = None
        self.served_by_us = False
        self.start_detail = ""
        self.base = f"http://127.0.0.1:{port}"

    def environment(self) -> dict[str, str]:
        env = dict(os.environ)
        env.update(
            {
                "R2_PORT": str(self.port),
                "R2_HOST": "127.0.0.1",
                "R2_DATA_HOME": str(self.package / "var" / "r2"),
                "PIP_NO_INDEX": "1",
                "PIP_DISABLE_PIP_VERSION_CHECK": "1",
                "http_proxy": "http://127.0.0.1:9",
                "https_proxy": "http://127.0.0.1:9",
                "HTTP_PROXY": "http://127.0.0.1:9",
                "HTTPS_PROXY": "http://127.0.0.1:9",
                "no_proxy": "127.0.0.1,localhost",
                "NO_PROXY": "127.0.0.1,localhost",
            }
        )
        if self.guard_dir is not None:
            env["PYTHONPATH"] = str(self.guard_dir)
            env["R2_NETGUARD_LOG"] = str(self.guard_log)
            env["R2_NETGUARD_MODE"] = "enforce"
        return env

    def start(self, label: str, *extra_args: str) -> bool:
        log_path = self.log_dir / f"server-{label}.log"
        self.log_handle = log_path.open("w", encoding="utf-8")
        self.process = subprocess.Popen(
            ["bash", str(self.package / "start.sh"), *extra_args],
            cwd=str(self.package),
            env=self.environment(),
            stdout=self.log_handle,
            stderr=subprocess.STDOUT,
        )
        deadline = time.time() + 90
        answered = False
        while time.time() < deadline:
            if self.process.poll() is not None:
                self.start_detail = f"process exited with {self.process.returncode}"
                return False
            try:
                status, _ = http_status(f"{self.base}/api/v2/meta/health", timeout=2)
                if status == 200:
                    answered = True
                    break
            except (urllib.error.URLError, OSError, TimeoutError):
                pass
            time.sleep(0.5)
        if not answered:
            self.start_detail = "health endpoint did not answer within 90s"
            return False
        # The port could be answered by another process on this host; only trust it when
        # our own process logged the request (its access log is the proof).
        proof_deadline = time.time() + 10
        while time.time() < proof_deadline:
            self.log_handle.flush()
            text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
            if "GET /api/v2/meta/health" in text:
                self.served_by_us = True
                return True
            time.sleep(0.5)
        self.start_detail = "health was answered but not by this package's process (access log has no request)"
        return False

    def stop(self) -> None:
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=10)
        if self.log_handle is not None:
            self.log_handle.close()
            self.log_handle = None

    def run_python(self, args: list[str], *, timeout: int = 120) -> subprocess.CompletedProcess:
        env = self.environment()
        env["PYTHONPATH"] = str(self.package / "app")
        if self.guard_dir is not None:
            env["PYTHONPATH"] = f"{self.package / 'app'}{os.pathsep}{self.guard_dir}"
        return subprocess.run(
            [str(self.package / "env" / "bin" / "python"), *args],
            cwd=str(self.package),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
        )


def _write(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(payload, str):
        path.write_text(payload, encoding="utf-8")
    else:
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify an ADOP0003 R2 B0.1 offline bundle")
    parser.add_argument("--archive", required=True)
    parser.add_argument("--evidence", required=True)
    parser.add_argument("--port", type=int, default=0, help="loopback port (0 picks a free one)")
    args = parser.parse_args(argv)
    if args.port == 0:
        args.port = free_port()

    archive = Path(args.archive).expanduser().resolve()
    evidence = Path(args.evidence).expanduser().resolve()
    logs = evidence / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    run_dir = evidence / "clean-run"
    if run_dir.exists():
        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True)

    facts = {
        "date": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "host": socket.gethostname(),
        "kernel": " ".join(os.uname()),
        "python": sys.version.split()[0],
        "archive": str(archive),
        "archive_sha256": sha256_file(archive),
        "archive_bytes": archive.stat().st_size,
        "port": args.port,
        "pip_no_index": True,
        "guard": "rc/netguard (non-loopback connect + DNS refused, mode=enforce)",
    }
    _write(evidence / "environment.json", facts)
    check("archive_present", archive.is_file(), {"sha256": facts["archive_sha256"]})

    # --- unpack into a clean directory ------------------------------------------------
    subprocess.run(["tar", "-xzf", str(archive), "-C", str(run_dir)], check=True)
    packages = [path for path in run_dir.iterdir() if path.is_dir() and path.name.startswith("adop0003-r2-b01-")]
    if not packages:
        check("unpacked", False, "package directory not found")
        return _finish(evidence, facts)
    package = packages[0]
    check("unpacked", True, str(package))

    sums_ok, sums_count = verify_sums(package, logs / "sha256sums-problems.txt")
    check("sha256sums_verified", sums_ok, {"files": sums_count})

    rc_info = json.loads((package / "RC_INFO.json").read_text(encoding="utf-8"))
    facts["rc_info"] = rc_info
    check(
        "bundle_has_no_r1x_tree",
        not any((package / "app" / legacy).exists() for legacy in ("backend", "frontend", "release", "samples")),
        {"app": sorted(path.name for path in (package / "app").iterdir())},
    )
    check("bundle_declares_product_sha", bool(rc_info.get("product_sha")), rc_info.get("product_sha"))

    guard_dir = package / "rc" / "netguard"
    guard_log = logs / "netguard.log"
    server = Server(package, args.port, logs, guard_dir if guard_dir.is_dir() else None, guard_log)

    # --- offline install --------------------------------------------------------------
    install_env = server.environment()
    install_log = logs / "install.log"
    with install_log.open("w", encoding="utf-8") as handle:
        install = subprocess.run(
            ["bash", str(package / "install.sh")],
            cwd=str(package),
            env=install_env,
            stdout=handle,
            stderr=subprocess.STDOUT,
            text=True,
        )
    install_text = install_log.read_text(encoding="utf-8", errors="replace")
    index_requests = len(re.findall(r"Looking in indexes|Downloading https?://", install_text))
    check("offline_install_succeeded", install.returncode == 0, {"returncode": install.returncode})
    check("pip_made_no_index_request", index_requests == 0, {"matches": index_requests})
    check("package_venv_created", (package / "env" / "bin" / "python").is_file(), str(package / "env"))
    runtime = server.run_python(
        [
            "-c",
            "import fastapi, numpy, openpyxl, pydantic, uvicorn;"
            "print(f'fastapi {fastapi.__version__} pydantic {pydantic.VERSION} uvicorn {uvicorn.__version__} "
            "numpy {numpy.__version__} openpyxl {openpyxl.__version__}')",
        ]
    )
    check("runtime_imports_inside_package_venv", runtime.returncode == 0, (runtime.stdout or runtime.stderr).strip())

    # --- start (run 1) ----------------------------------------------------------------
    started = server.start("1")
    check(
        "server_started",
        started,
        server.start_detail or f"{server.base}/ (pid {server.process.pid if server.process else '-'})",
    )
    check("health_answered_by_this_package", server.served_by_us, {"pid": server.process.pid if server.process else None})
    if not started:
        facts["server_log"] = (logs / "server-1.log").read_text(errors="replace")[-4000:]
        server.stop()
        return _finish(evidence, facts)

    pid = server.process.pid
    report: dict[str, Any] = {}
    try:
        health = http_json(f"{server.base}/api/v2/meta/health")
        report["health"] = health
        dataset = health.get("dataset", {})
        check(
            "health_reports_demo_dataset",
            dataset.get("origin") == "sample"
            and dataset.get("parts") == 100
            and dataset.get("price_observations") == 1221
            and dataset.get("product_models") == 8
            and dataset.get("scenarios") == 3,
            dataset,
        )
        check("health_status_ok", health.get("status") == "ok", health.get("product_version"))

        demo_db = package / "var" / "r2" / "demo" / "demo.sqlite3"
        demo_store = package / "var" / "r2" / "demo" / "adop0003-r2-demo.sqlite3"
        operating_db = package / "var" / "r2" / "ops" / "adop0003-r2-ops.sqlite3"
        counts = db_counts(demo_db) if demo_db.is_file() else {}
        report["demo_db_counts"] = counts
        check(
            "demo_db_rows",
            counts == {
                "parts": 100,
                "observations": 1224,
                "active_observations": 1221,
                "products": 8,
                "bom_lines": 46,
                "scenarios": 3,
            },
            counts,
        )
        meta = db_meta(demo_db) if demo_db.is_file() else {}
        report["demo_db_meta"] = meta
        status_payload = demo_db_status(demo_db) if demo_db.is_file() else {}
        check(
            "demo_db_is_the_fixture",
            meta.get("origin") == "sample"
            and meta.get("dataset_id") == rc_info.get("dataset_id")
            and (status_payload.get("loads") or [{}])[0].get("action") == "init",
            {
                "dataset_id": meta.get("dataset_id"),
                "loaded_at": meta.get("loaded_at"),
                "loads": status_payload.get("loads"),
            },
        )
        check(
            "demo_and_operating_paths_separate",
            demo_db.parent.name == "demo"
            and demo_db != operating_db
            and not operating_db.exists()
            and not operating_db.parent.exists(),
            {
                "demo_db": str(demo_db),
                "operating_db": str(operating_db),
                "operating_created": operating_db.exists(),
                "operating_dir_created": operating_db.parent.exists(),
            },
        )
        check(
            "product_store_lives_in_the_demo_dir",
            demo_store.is_file()
            and demo_store != demo_db
            and demo_store.parent == demo_db.parent
            and demo_store.parent != operating_db.parent,
            {"store": str(demo_store), "fixture_db": str(demo_db)},
        )
        store_rows = store_counts(demo_store) if demo_store.is_file() else {}
        report["product_store_counts"] = store_rows
        check(
            "product_store_was_seeded_from_the_demo_db",
            store_rows.get("parts") == 100
            and store_rows.get("observations") == 1224
            and store_rows.get("products") == 8
            and store_rows.get("bom_lines") == 46,
            store_rows,
        )

        meta_payload = http_json(f"{server.base}/api/v2/meta")
        report["meta"] = meta_payload
        check("four_menus_frozen", len(meta_payload.get("menus", [])) == 4, meta_payload.get("menus"))

        dashboard = http_json(f"{server.base}/api/v2/dashboard")
        report["dashboard"] = {key: dashboard[key] for key in dashboard if key != "observation_trend"}
        summary = dashboard.get("summary", {})
        check("dashboard_served", bool(dashboard.get("product_costs")), {"products": len(dashboard.get("product_costs", []))})
        check(
            "dashboard_matches_health",
            summary.get("managed_parts") == dataset.get("parts")
            and summary.get("product_models") == dataset.get("product_models")
            and summary.get("price_observations") == dataset.get("price_observations"),
            {"dashboard": summary, "health": {key: dataset.get(key) for key in ("parts", "product_models", "price_observations")}},
        )

        parts_page = http_json(f"{server.base}/api/v2/parts?limit=200")
        check("parts_100_listed", len(parts_page.get("items", [])) == 100, len(parts_page.get("items", [])))
        products_page = http_json(f"{server.base}/api/v2/products")
        check("products_8_listed", len(products_page.get("items", [])) == 8, len(products_page.get("items", [])))
        scenarios_payload = http_json(f"{server.base}/api/v2/scenarios")
        scenario_ids = [row["scenario_id"] for row in scenarios_payload.get("items", [])]
        report["scenarios"] = scenario_ids
        check("three_scenarios_available", scenario_ids == ["S-01", "S-02", "S-03"], scenario_ids)

        # --- core flow: sample price update → affected models only → restore ----------
        product_ids = [row["product_model_id"] for row in products_page.get("items", [])]
        product_costs = lambda: {  # noqa: E731 - tidy evidence capture
            product_id: http_json(f"{server.base}/api/v2/products/{product_id}")["cost"]
            for product_id in product_ids
        }
        costs_before = product_costs()
        before = {product_id: cost["total_material_cost"] for product_id, cost in costs_before.items()}
        check(
            "incomplete_models_have_no_total",
            all(
                cost["total_material_cost"] is None
                for cost in costs_before.values()
                if cost["completeness"] != "complete"
            )
            and sum(1 for cost in costs_before.values() if cost["completeness"] == "complete") >= 6,
            {
                product_id: [cost["completeness"], cost["total_material_cost"]]
                for product_id, cost in costs_before.items()
            },
        )
        staged = http_json(f"{server.base}/api/v2/scenarios/S-01/stage", method="POST")
        check("scenario_staged", staged.get("staged", 0) >= 1 and staged.get("rejected") == 0, staged)
        refreshed = http_json(f"{server.base}/api/v2/pricing/refresh", method="POST")
        affected = [row["product_model_id"] for row in refreshed.get("affected", [])]
        after = {product_id: cost["total_material_cost"] for product_id, cost in product_costs().items()}
        report["price_update"] = {"before": before, "after": after, "affected": affected}
        moved = [
            product_id
            for product_id in product_ids
            if after[product_id] is not None and after[product_id] != before[product_id]
        ]
        unchanged = [
            product_id
            for product_id in product_ids
            if product_id not in affected and after[product_id] is not None
        ]
        check("price_update_changed_related_models", len(moved) >= 2, {"moved": moved, "affected": affected})
        check(
            "affected_models_are_the_ones_that_moved",
            set(moved) <= set(affected),
            {"moved": moved, "affected": affected},
        )
        check(
            "unrelated_model_total_unchanged",
            len(unchanged) >= 2 and all(after[product_id] == before[product_id] for product_id in unchanged),
            {product_id: [before[product_id], after[product_id]] for product_id in unchanged},
        )
        updates = http_json(f"{server.base}/api/v2/updates")
        event = refreshed.get("event", {})
        check(
            "update_event_recorded",
            any(row["update_id"] == event.get("update_id") for row in updates.get("items", [])),
            {"update_id": event.get("update_id"), "kind": event.get("kind")},
        )
        restored = http_json(f"{server.base}/api/v2/updates/{event.get('update_id')}/restore", method="POST")
        after_restore = {product_id: cost["total_material_cost"] for product_id, cost in product_costs().items()}
        check(
            "restore_returns_previous_totals",
            after_restore == before,
            {"before": before, "after_restore": after_restore, "restore_event": restored.get("event", {}).get("update_id")},
        )

        # --- S-03: registering the missing price completes the blocked model ---------
        blocked = [pid for pid, cost in costs_before.items() if cost["completeness"] != "complete"]
        staged3 = http_json(f"{server.base}/api/v2/scenarios/S-03/stage", method="POST")
        http_json(f"{server.base}/api/v2/pricing/refresh", method="POST")
        completed = {
            pid: http_json(f"{server.base}/api/v2/products/{pid}")["cost"] for pid in blocked
        }
        report["missing_price_scenario"] = {
            pid: [cost["completeness"], cost["total_material_cost"]] for pid, cost in completed.items()
        }
        check(
            "missing_price_scenario_completes_the_blocked_model",
            bool(blocked)
            and staged3.get("staged", 0) >= 1
            and any(
                cost["completeness"] == "complete" and cost["total_material_cost"] is not None
                for cost in completed.values()
            ),
            {"blocked_before": blocked, "staged": staged3.get("staged"), "after": report["missing_price_scenario"]},
        )

        # --- UI on the same origin ----------------------------------------------------
        status, body = http_status(f"{server.base}/")
        asset = re.search(r'src="(/assets/[^"]+\.js)"', body)
        asset_status = http_status(f"{server.base}{asset.group(1)}")[0] if asset else None
        check(
            "ui_served_from_same_origin",
            status == 200 and 'id="root"' in body and asset_status == 200,
            {"index": status, "asset": asset_status, "asset_path": asset.group(1) if asset else None},
        )

        # --- socket audit while the process is running --------------------------------
        peers = non_loopback_sockets(pid)
        report["non_loopback_sockets"] = peers
        check("no_non_loopback_socket", not peers, {"peers": peers[:5], "pid": pid})
        history_before_stop = [row["update_id"] for row in http_json(f"{server.base}/api/v2/updates").get("items", [])]
        report["history_before_stop"] = history_before_stop
    finally:
        server.stop()

    # --- restart without reset: the committed history survives (SQLite 영속화) ---------
    restarted = server.start("2")
    check("server_restarted_without_reset", restarted, server.start_detail or server.base)
    if restarted:
        try:
            updates_kept = http_json(f"{server.base}/api/v2/updates")
            kept_ids = [row["update_id"] for row in updates_kept.get("items", [])]
            report["history_after_restart"] = kept_ids
            check("restart_keeps_the_update_history", kept_ids == history_before_stop, {
                "before": history_before_stop,
                "after": kept_ids,
            })
            if history_before_stop:
                first_event = http_json(f"{server.base}/api/v2/updates/{history_before_stop[0]}")
                check(
                    "restart_keeps_snapshots_and_line_changes",
                    bool(first_event.get("before")) and bool(first_event.get("after")),
                    {"update_id": history_before_stop[0], "keys": sorted(first_event)[:12]},
                )
        finally:
            server.stop()

    # --- 샘플 초기화 + restart ---------------------------------------------------------
    reset_run = server.run_python(["-m", "r2.backend.mock.demo_db", "reset", "--json"])
    reset_ok = reset_run.returncode == 0
    reset_payload: Any = reset_run.stdout.strip()
    try:
        reset_payload = json.loads(reset_run.stdout)
    except ValueError:
        pass
    check("sample_reset_succeeded", reset_ok, {"returncode": reset_run.returncode, "stderr": reset_run.stderr[-300:]})
    verify_run = server.run_python(["-m", "r2.backend.mock.demo_db", "verify", "--json"])
    verify_payload: Any = verify_run.stdout.strip()
    try:
        verify_payload = json.loads(verify_run.stdout)
    except ValueError:
        pass
    report["demo_db_verify"] = verify_payload if isinstance(verify_payload, dict) else verify_payload
    check(
        "demo_db_verify_after_reset",
        verify_run.returncode == 0 and isinstance(verify_payload, dict) and verify_payload.get("ok"),
        {"returncode": verify_run.returncode, "stderr": verify_run.stderr[-300:]},
    )

    restarted = server.start("3", "--demo-reset")
    check("server_restarted_after_reset", restarted, server.base)
    if restarted:
        try:
            health2 = http_json(f"{server.base}/api/v2/meta/health")
            updates2 = http_json(f"{server.base}/api/v2/updates")
            report["health_after_restart"] = health2
            check(
                "restart_serves_demo_baseline",
                health2.get("dataset", {}).get("origin") == "sample"
                and health2.get("dataset", {}).get("parts") == 100
                and health2.get("dataset", {}).get("price_observations") == 1221,
                health2.get("dataset"),
            )
            check(
                "restart_returns_to_sample_state",
                not updates2.get("items"),
                {
                    "updates_after_restart": len(updates2.get("items", [])),
                    "note": "demo store reset by start.sh --demo-reset (R2_DEMO_RESET), not by dropping a memory dict",
                },
            )
            peers2 = non_loopback_sockets(server.process.pid)
            report["non_loopback_sockets_after_restart"] = peers2
            check("no_non_loopback_socket_after_restart", not peers2, {"peers": peers2[:5]})
        finally:
            server.stop()

    denied = 0
    guard_started = False
    if guard_log.is_file():
        guard_text = guard_log.read_text(encoding="utf-8", errors="replace")
        denied = sum(1 for line in guard_text.splitlines() if line.startswith("DENY"))
        guard_started = "GUARD start mode=enforce" in guard_text
    report["netguard_denials"] = denied
    check("network_guard_active", guard_started, {"log": str(guard_log)})
    check("no_successful_outbound_attempt", denied == 0, {"denied_attempts": denied})

    check(
        "ui_headless_interaction",
        False,
        "NOT RUN: headless Chromium cannot start on this verification host (missing system libs such as "
        "libnspr4). Static UI serving is verified above; screen interaction evidence stays with Gate A "
        "(17/17) and is re-run at Gate C/D on a UI-capable host.",
        warn=True,
    )

    _write(evidence / "verify-report.json", report)
    return _finish(evidence, facts)


def _finish(evidence: Path, facts: dict[str, Any]) -> int:
    failed = [item for item in CHECKS if not item["ok"] and not item["warn"]]
    warned = [item for item in CHECKS if not item["ok"] and item["warn"]]
    summary = {
        "ok": not failed,
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "total": len(CHECKS),
        "passed": len(CHECKS) - len(failed) - len(warned),
        "failed": len(failed),
        "warned": len(warned),
        "checks": CHECKS,
        "facts": facts,
    }
    _write(evidence / "verify-summary.json", summary)
    print()
    print(f"checks {summary['passed']} passed, {summary['failed']} failed, {summary['warned']} not run")
    for item in failed:
        print(f"  FAILED {item['id']}: {_short(item['detail'], 300)}")
    print(f"RESULT: {'closed-network install/start/demo/update/restore/reset verified' if summary['ok'] else 'NEEDS REVIEW'}")
    print(f"evidence: {evidence}")
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
