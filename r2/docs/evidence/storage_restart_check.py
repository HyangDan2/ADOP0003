#!/usr/bin/env python3
"""Process-level restart evidence for WO-R2-B01-0001.

Starts the real uvicorn server twice on the same demo data directory (two separate
OS processes), exercises register → stage → refresh → restore over HTTP, and records
what is identical after the restart. Unlike the pytest restart tests (a new store in
the same process), this closes every Python object between the two runs.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PORT = 8137
BASE = f"http://127.0.0.1:{PORT}"


def request(method: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        BASE + path, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as response:  # noqa: S310 - loopback
            body = response.read().decode("utf-8")
            return response.status, (json.loads(body) if body else {})
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8") or "{}")


def wait_ready(timeout: float = 60.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            status, _ = request("GET", "/api/v2/meta/health")
            if status == 200:
                return
        except (urllib.error.URLError, ConnectionError):
            pass
        time.sleep(0.3)
    raise RuntimeError("server did not become ready")


def start(data_dir: str, log_path: Path) -> subprocess.Popen:
    env = dict(os.environ, R2_DATA_DIR=data_dir, R2_DATA_MODE="demo")
    handle = open(log_path, "a", encoding="utf-8")  # noqa: SIM115 - closed with the process
    process = subprocess.Popen(  # noqa: S603 - fixed argv
        [
            sys.executable, "-m", "uvicorn", "r2.backend.api.app:create_app", "--factory",
            "--host", "127.0.0.1", "--port", str(PORT), "--log-level", "warning",
        ],
        cwd=str(ROOT),
        env=env,
        stdout=handle,
        stderr=subprocess.STDOUT,
    )
    process._log_handle = handle  # type: ignore[attr-defined]
    wait_ready()
    return process


def stop(process: subprocess.Popen) -> None:
    process.send_signal(signal.SIGTERM)
    try:
        process.wait(timeout=20)
    except subprocess.TimeoutExpired:  # pragma: no cover
        process.kill()
        process.wait(timeout=10)
    process._log_handle.close()  # type: ignore[attr-defined]


def totals() -> dict:
    return {item["product_model_id"]: item["total_material_cost"] for item in request("GET", "/api/v2/products?limit=200")[1]["items"]}


def main() -> int:
    data_dir = tempfile.mkdtemp(prefix="adop0003-r2-restart-")
    evidence_dir = ROOT / "r2" / "docs" / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    log_path = evidence_dir / "storage-restart-server.log"
    log_path.write_text("", encoding="utf-8")
    evidence: dict = {"data_dir": data_dir, "port": PORT, "runs": []}

    process = start(data_dir, log_path)
    try:
        _, health_at_start = request("GET", "/api/v2/meta/health")
        totals_at_start = totals()
        part = request("GET", "/api/v2/parts?category=PCB&limit=1")[1]["items"][0]
        price_row = request("GET", f"/api/v2/parts/{part['part_id']}/price-table")[1]["rows"][0]
        status, registered = request(
            "POST",
            f"/api/v2/parts/{part['part_id']}/prices",
            {
                "spec_values": price_row["spec_values"],
                "unit_price": round(price_row["unit_price"] * 1.06, 4),
                "effective_from": "2026-12-15",
                "source": "manual",
            },
        )
        assert status == 201, registered
        staged = request("POST", "/api/v2/scenarios/S-01/stage")[1]
        _, refresh = request("POST", "/api/v2/pricing/refresh", {})
        update_id = refresh["event"]["update_id"]
        detail = request("GET", f"/api/v2/updates/{update_id}")[1]
        before = {
            "health": request("GET", "/api/v2/meta/health")[1],
            "totals_after_update": totals(),
            "updates": request("GET", "/api/v2/updates")[1]["items"],
            "part_detail": request("GET", f"/api/v2/parts/{part['part_id']}")[1],
            "price_table": request("GET", f"/api/v2/parts/{part['part_id']}/price-table")[1],
            "product_detail": request("GET", "/api/v2/products/PM-001")[1],
            "dashboard": request("GET", "/api/v2/dashboard")[1],
            "update_detail": detail,
            "registered_update": registered["update"]["update_id"],
            "staged": staged["staged"],
            "health_at_start": health_at_start,
            "totals_at_start": totals_at_start,
        }
    finally:
        stop(process)

    db = Path(data_dir) / "demo" / "adop0003-r2-demo.sqlite3"
    files_before = {"db": db.stat().st_size if db.exists() else 0, "wal": (db.parent / (db.name + "-wal")).stat().st_size if (db.parent / (db.name + "-wal")).exists() else 0}

    process = start(data_dir, log_path)
    try:
        after = {
            "health": request("GET", "/api/v2/meta/health")[1],
            "totals_after_update": totals(),
            "updates": request("GET", "/api/v2/updates")[1]["items"],
            "part_detail": request("GET", f"/api/v2/parts/{part['part_id']}")[1],
            "price_table": request("GET", f"/api/v2/parts/{part['part_id']}/price-table")[1],
            "product_detail": request("GET", "/api/v2/products/PM-001")[1],
            "dashboard": request("GET", "/api/v2/dashboard")[1],
            "update_detail": request("GET", f"/api/v2/updates/{update_id}")[1],
        }
        restore = request(
            "POST", f"/api/v2/updates/{update_id}/restore", {"reason": "process restart evidence"}
        )[1]
        restored_totals = totals()
        evidence["runs"].append(
            {
                "update_id": update_id,
                "registered_update": before["registered_update"],
                "staged_rows": before["staged"],
                "affected_models": len(refresh["affected"]),
                "db_files_before_restart": files_before,
                "identical_after_restart": {
                    "dataset_counts": after["health"]["dataset"] == before["health"]["dataset"],
                    "totals": after["totals_after_update"] == before["totals_after_update"],
                    "update_list": after["updates"] == before["updates"],
                    "price_table": after["price_table"] == before["price_table"],
                    "product_detail_same_cost": after["product_detail"]["cost"]["total_material_cost"]
                    == before["product_detail"]["cost"]["total_material_cost"],
                    "product_lines": [
                        (line["bom_line_id"], line["unit_price"], line["line_cost"], line["price_basis"])
                        for line in after["product_detail"]["cost"]["lines"]
                    ]
                    == [
                        (line["bom_line_id"], line["unit_price"], line["line_cost"], line["price_basis"])
                        for line in before["product_detail"]["cost"]["lines"]
                    ],
                    "dashboard_kpis": after["dashboard"]["summary"] == before["dashboard"]["summary"],
                    "dashboard_product_costs": after["dashboard"]["product_costs"]
                    == before["dashboard"]["product_costs"],
                    "update_snapshot_totals": [
                        (snapshot["snapshot_id"], snapshot["total_material_cost"])
                        for snapshot in after["update_detail"]["before"]
                    ]
                    == [
                        (snapshot["snapshot_id"], snapshot["total_material_cost"])
                        for snapshot in before["update_detail"]["before"]
                    ],
                    "learned_weights": after["part_detail"]["diagnostics"] == before["part_detail"]["diagnostics"],
                },
                "model_trained_at_before": before["part_detail"]["diagnostics"]["trained_at"],
                "model_trained_at_after": after["part_detail"]["diagnostics"]["trained_at"],
                "restore": {
                    "status_kind": restore["event"]["kind"],
                    "restored_status": restore["restored_event"]["status"],
                    "totals_after_restore": restored_totals,
                    "totals_equal_to_pre_update": restored_totals == before["totals_at_start"],
                    "totals_differ_from_updated": restored_totals != before["totals_after_update"],
                },
                "dataset_counts_grew_with_the_update": before["health"]["dataset"]
                != before["health_at_start"]["dataset"],
            }
        )
    finally:
        stop(process)

    evidence["database_files"] = {
        str(path.relative_to(data_dir)): path.stat().st_size
        for path in sorted(Path(data_dir).rglob("*"))
        if path.is_file()
    }
    evidence["all_identical"] = all(
        value for value in evidence["runs"][0]["identical_after_restart"].values()
    ) and evidence["runs"][0]["restore"]["totals_equal_to_pre_update"]
    out = evidence_dir / "storage-restart-evidence.json"
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    shutil.rmtree(data_dir, ignore_errors=True)
    print(json.dumps({"evidence": str(out), "all_identical": evidence["all_identical"], "run": evidence["runs"][0]["identical_after_restart"], "restore": evidence["runs"][0]["restore"]}, ensure_ascii=False, indent=1))
    return 0 if evidence["all_identical"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
