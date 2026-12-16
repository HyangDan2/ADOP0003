#!/usr/bin/env python3
"""Headless smoke test for the R2 B0.1 four-screen prototype.

Runs the reference API with the built UI on one origin, then drives the real
screens in headless Chromium and compares what is displayed with what the API
returned. No mocked network: the page talks to the same FastAPI process.

Usage:
    python3 scripts/r2/smoke_ui.py --evidence-dir /tmp/r2-smoke --shots-dir r2/docs/screenshots
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def wait_for(url: str, timeout: float = 40.0) -> None:
    deadline = time.time() + timeout
    last: Exception | None = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:  # noqa: S310 - loopback
                if response.status == 200:
                    return
        except (urllib.error.URLError, ConnectionError) as error:  # pragma: no cover
            last = error
            time.sleep(0.4)
    raise RuntimeError(f"server did not start: {last}")


def api_json(base: str, path: str) -> dict:
    with urllib.request.urlopen(base + path, timeout=10) as response:  # noqa: S310 - loopback
        return json.loads(response.read().decode("utf-8"))


def _git_sha(explicit: str) -> str:
    """The product commit this smoke run is executed against."""
    if explicit:
        return explicit
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        return result.stdout.strip()
    except Exception:  # noqa: BLE001 - reported as unknown rather than guessed
        return "unknown"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8123)
    parser.add_argument("--evidence-dir", default="")
    parser.add_argument("--shots-dir", default="")
    parser.add_argument("--git-sha", default="", help="product commit under test (default git HEAD)")
    args = parser.parse_args()
    git_sha = _git_sha(args.git_sha)

    base = f"http://127.0.0.1:{args.port}"
    evidence_dir = Path(args.evidence_dir) if args.evidence_dir else ROOT / "r2" / "docs" / "evidence"
    shots_dir = Path(args.shots_dir).resolve() if args.shots_dir else None
    evidence_dir.mkdir(parents=True, exist_ok=True)
    if shots_dir:
        shots_dir.mkdir(parents=True, exist_ok=True)

    server_log = open(evidence_dir / "server.log", "w", encoding="utf-8")  # noqa: SIM115
    # Since WO-R2-B01-0001 the state is a SQLite file, so a second run would see the
    # first run's prices and history. Each smoke starts from the sample baseline.
    server = subprocess.Popen(  # noqa: S603 - fixed argv
        [
            sys.executable,
            "-m",
            "uvicorn",
            "r2.backend.api.app:create_app",
            "--factory",
            "--host",
            "127.0.0.1",
            "--port",
            str(args.port),
            "--log-level",
            "warning",
        ],
        cwd=ROOT,
        env={**os.environ, "R2_DEMO_RESET": "1"},
        stdout=server_log,
        stderr=subprocess.STDOUT,
    )
    checks: list[dict] = []
    console_errors: list[str] = []
    failed_requests: list[str] = []
    screenshots: list[str] = []

    def shown_number(text: str) -> str:
        return re.sub(r"[^0-9]", "", text or "")

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    try:
        wait_for(f"{base}/api/v2/meta/health")
        dashboard = api_json(base, "/api/v2/dashboard")
        products = api_json(base, "/api/v2/products")
        updates = api_json(base, "/api/v2/updates")
        # This verification host keeps Chromium's shared libraries (libnspr4 and
        # friends) outside the default search path. They are added only for the
        # browser process: exporting them globally would shadow the OpenSSL that
        # Python's own ssl module needs.
        chromium_libs = os.environ.get(
            "R2_CHROMIUM_LIBS",
            "/workspace/.tools/chromedeps/usr/lib/x86_64-linux-gnu:"
            "/workspace/.tools/chromedeps/lib/x86_64-linux-gnu",
        )
        if all(Path(part).exists() for part in chromium_libs.split(":")):
            current = os.environ.get("LD_LIBRARY_PATH")
            os.environ["LD_LIBRARY_PATH"] = f"{chromium_libs}:{current}" if current else chromium_libs

        if importlib.util.find_spec("playwright") is None:  # pragma: no cover
            raise RuntimeError("playwright is not installed")

        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1440, "height": 900}, locale="ko-KR")
            page.on("console", lambda message: console_errors.append(message.text) if message.type == "error" else None)
            page.on("requestfailed", lambda request: failed_requests.append(f"{request.method} {request.url}"))

            page.goto(base + "/", wait_until="networkidle")
            page.wait_for_selector(".kpi__value")

            tabs = page.locator(".tabs .tab").all_inner_texts()
            check("네 개 최상위 메뉴", len(tabs) == 4, ", ".join(tabs))

            kpi_values = page.locator(".kpi__value").all_inner_texts()
            check(
                "대시보드 관리 부품 = API",
                shown_number(kpi_values[0]) == str(dashboard["summary"]["managed_parts"]),
                f"ui={kpi_values[0]!r} api={dashboard['summary']['managed_parts']}",
            )
            check(
                "대시보드 제품 모델 수 = API",
                shown_number(kpi_values[1]) == str(dashboard["summary"]["product_models"]),
                f"ui={kpi_values[1]!r}",
            )
            bars = page.locator(".bars__row").count()
            check("제품별 총재료비 막대 8개", bars == len(products["items"]), f"ui={bars} api={len(products['items'])}")

            if shots_dir:
                path = shots_dir / "gate-a-dashboard.png"
                page.screenshot(path=str(path), full_page=True)
                screenshots.append(str(path.resolve().relative_to(ROOT)))

            # --- 가격 갱신: 샘플 추가 -> 갱신 (2번의 조작) ---
            page.select_option(".kpis__action select", "S-01")
            page.get_by_role("button", name="샘플 가격 추가").click()
            page.wait_for_selector(".notice")
            page.get_by_test_id("refresh-button").click()
            page.wait_for_selector(".affected li", timeout=15000)
            affected_ui = page.locator(".affected li").count()
            check("가격 갱신 후 영향 모델 표시", affected_ui >= 1, f"ui affected={affected_ui}")
            kpi_after = page.locator(".kpi__value").all_inner_texts()
            check(
                "최근 재료비 변동률이 채워짐",
                kpi_after[3].strip() not in ("—", ""),
                f"ui={kpi_after[3]!r}",
            )
            if shots_dir:
                path = shots_dir / "gate-a-dashboard-after-refresh.png"
                page.screenshot(path=str(path), full_page=True)
                screenshots.append(str(path.resolve().relative_to(ROOT)))

            # --- 부품 DB ---
            page.get_by_role("button", name="부품 DB").click()
            page.wait_for_selector(".table--list tbody tr")
            list_rows = page.locator(".table--list tbody tr").count()
            check("부품 목록 표시", list_rows > 0, f"rows={list_rows}")
            page.fill("input[type=search]", "LED")
            page.get_by_role("button", name="검색").click()
            page.wait_for_timeout(600)
            filtered = page.locator(".table--list tbody tr").count()
            check("부품 검색 동작", 0 < filtered <= list_rows, f"filtered={filtered} all={list_rows}")
            page.locator(".table--list tbody tr").first.click()
            page.wait_for_selector(".detail__head h2")
            first_row = page.locator(".card--flat .table tbody tr").first
            spec_cells = first_row.locator("td").count()
            check("사양·단가 테이블 표시", spec_cells >= 3, f"cells={spec_cells}")
            spark = page.locator(".spark").count()
            check("가격 추이 표시", spark >= 1)
            page.get_by_role("button", name="예상 가격 조회").click()
            page.wait_for_selector(".quote", timeout=10000)
            quote_text = page.locator(".quote strong").first.inner_text()
            check("예상 가격 조회 결과", bool(quote_text.strip()), quote_text)
            if shots_dir:
                path = shots_dir / "gate-a-parts.png"
                page.screenshot(path=str(path), full_page=True)
                screenshots.append(str(path.resolve().relative_to(ROOT)))

            # --- 제품 모델 ---
            page.get_by_role("button", name="제품 모델").click()
            page.wait_for_selector("[data-testid=product-total]")
            total_ui = page.get_by_test_id("product-total").inner_text()
            first_product = page.locator(".productlist li").first
            first_product_id = products["items"][0]["product_model_id"]
            api_total = api_json(base, f"/api/v2/products/{first_product_id}")["cost"]["total_material_cost"]
            expected = "산출 불가" if api_total is None else f"{round(api_total):,}원"
            check("제품 총재료비 = API", total_ui == expected, f"ui={total_ui!r} api={expected!r}")
            if shots_dir:
                path = shots_dir / "gate-a-products.png"
                page.screenshot(path=str(path), full_page=True)
                screenshots.append(str(path.resolve().relative_to(ROOT)))

            # 수량 변경 -> BOM 저장 -> 총재료비 재계산
            qty = page.locator(".qty").first
            before_qty = qty.input_value()
            qty.fill(str(float(before_qty) * 2))
            page.get_by_role("button", name="BOM 저장 · 재계산").click()
            page.wait_for_selector(".notice", timeout=15000)
            notice = page.locator(".notice").first.inner_text()
            check("BOM 수량 변경 재계산", "총재료비" in notice, notice)

            # --- 갱신 이력 ---
            page.get_by_role("button", name="갱신 이력").click()
            page.wait_for_selector(".updatelist li")
            events_ui = page.locator(".updatelist li").count()
            api_events = len(api_json(base, "/api/v2/updates")["items"])
            check("갱신 이력 목록", events_ui == min(api_events, 50), f"ui={events_ui} api={api_events}")
            restore_buttons = page.get_by_role("button", name="이전 상태 복원")
            check("복원 버튼 존재", restore_buttons.count() == 1)
            if shots_dir:
                path = shots_dir / "gate-a-updates.png"
                page.screenshot(path=str(path), full_page=True)
                screenshots.append(str(path.resolve().relative_to(ROOT)))

            check("콘솔 오류 없음", not console_errors, "; ".join(console_errors[:3]))
            check("실패한 요청 없음", not failed_requests, "; ".join(failed_requests[:3]))
            browser.close()
    except Exception as error:  # noqa: BLE001 - reported, not raised
        server_log.flush()
        tail = (evidence_dir / "server.log").read_text(encoding="utf-8")[-600:]
        check("스모크 실행", False, f"{type(error).__name__}: {error} | server: {tail}")
    finally:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover
            server.kill()
        server_log.close()

    passed = sum(1 for check in checks if check["ok"])
    result = {
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "product_version": "R2 B0.1",
        "git_sha": git_sha,
        "base_url": base,
        "checks": checks,
        "passed": passed,
        "total": len(checks),
        "screenshots": screenshots,
        "console_errors": console_errors,
        "failed_requests": failed_requests,
    }
    target = evidence_dir / "smoke-ui.json"
    target.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for check_item in checks:
        print(f"[{'PASS' if check_item['ok'] else 'FAIL'}] {check_item['check']} {check_item['detail']}")
    print(f"{passed}/{len(checks)} checks passed — {target}")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
