#!/usr/bin/env python3
"""Headless Gate B smoke — the input / import / BOM flows driven in a real browser.

The page talks to the same FastAPI process that serves it; every number the
screen shows is compared with the API response. Files are uploaded through the
real file input, so the CSV path is the one the user takes.

Usage:
    R2_CHROMIUM_LIBS=... python3 scripts/r2/smoke_ui_gate_b.py --evidence-dir /tmp/r2-gb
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
    parser.add_argument("--port", type=int, default=8124)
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

    import_csv = evidence_dir / "gate-b-import.csv"
    import_csv.write_text(
        "\n".join(
            [
                "부품코드,크기,광효율,소비전력,단가,통화,단위,적용일,출처",
                "LED-0001,5.5,150,1.0,1200,KRW,EA,2026-12-15,거래처 견적",
                'LED-0002,3.0,160,1.2,"1,350",KRW,EA,2026-12-15,거래처 견적',
                "NOPE-1,3.0,160,1.2,1300,KRW,EA,2026-12-15,",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    server_log = open(evidence_dir / "server-gate-b.log", "w", encoding="utf-8")  # noqa: SIM115
    # SQLite state (WO-R2-B01-0001): start from the sample baseline so the flow below
    # (100 parts, empty history, blocked model) is the same on every run.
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

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    try:
        wait_for(f"{base}/api/v2/meta/health")
        chromium_libs = os.environ.get(
            "R2_CHROMIUM_LIBS",
            "/workspace/.tools/chromelibs2/usr/lib/x86_64-linux-gnu:"
            "/workspace/.tools/libs/root/usr/lib/x86_64-linux-gnu",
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
            check("최상위 메뉴 4개 유지", len(tabs) == 4, ", ".join(tabs))

            # ------------------------------------------------------------------
            # 부품 추가 (사양 스키마 편집)
            # ------------------------------------------------------------------
            page.get_by_role("button", name="부품 DB").click()
            page.wait_for_selector(".table--list tbody tr")
            page.get_by_test_id("open-part-create").click()
            page.wait_for_selector("[data-testid=part-create-drawer]")
            drawer = page.get_by_test_id("part-create-drawer")
            drawer.get_by_label("부품 코드").fill("LED-0101")
            drawer.get_by_label("부품명").fill("LED C99 시험")
            drawer.get_by_label("분류", exact=True).fill("LED")
            drawer.get_by_label("사양 1 이름").fill("칩 크기")
            drawer.get_by_label("사양 1 단위").fill("mm")
            drawer.get_by_role("button", name="+ 사양 추가").click()
            drawer.get_by_label("사양 2 이름").fill("광속")
            drawer.get_by_label("사양 2 형식").select_option("integer")
            drawer.get_by_role("button", name="부품 등록").click()
            page.wait_for_selector(".notice", timeout=10000)
            created = api_json(base, "/api/v2/parts/LED-0101")
            check(
                "부품 추가 → 사양 스키마 저장",
                created["part"]["name"] == "LED C99 시험" and len(created["part"]["spec_definitions"]) == 2,
                json.dumps(created["part"]["spec_definitions"], ensure_ascii=False)[:160],
            )
            check("새 부품이 목록에 표시", page.get_by_text("LED C99 시험").count() >= 1)

            # ------------------------------------------------------------------
            # Excel/CSV 가져오기 — 오류 행 분리
            # ------------------------------------------------------------------
            page.wait_for_selector(".table--list tbody tr")
            page.get_by_test_id("open-import").click()
            page.wait_for_selector("[data-testid=import-drawer]")
            page.get_by_test_id("import-file").set_input_files(str(import_csv))
            page.get_by_role("button", name="검증 (반영 안 함)").click()
            page.wait_for_selector("[data-testid=import-errors]", timeout=10000)
            chips = page.locator("[data-testid=import-drawer] .chips").inner_text()
            check("가져오기 검증: 읽은 행 2 · 오류 1", "읽은 행 2건" in chips and "오류 1건" in chips, chips)
            error_rows = page.locator("[data-testid=import-errors] tbody tr")
            check(
                "오류 행 번호가 파일 행과 일치",
                error_rows.count() == 1 and error_rows.first.locator("td").first.inner_text().strip() == "4",
                error_rows.first.inner_text() if error_rows.count() else "no rows",
            )
            if shots_dir:
                path = shots_dir / "gate-b-import.png"
                page.screenshot(path=str(path), full_page=True)
                screenshots.append(str(path.resolve().relative_to(ROOT)))
            page.get_by_test_id("import-apply").click()
            page.wait_for_selector("[data-testid=import-drawer] .notice", timeout=15000)
            page.locator(".drawer__head button").click()
            table = api_json(base, "/api/v2/parts/LED-0001/price-table")
            imported = [row for row in table["rows"] if row["unit_price"] == 1200.0 and row["effective_from"] == "2026-12-15"]
            check("가져온 행이 확정 단가로 저장", len(imported) == 1, json.dumps(imported[:1], ensure_ascii=False))
            updates = api_json(base, "/api/v2/updates")["items"]
            check(
                "가져오기가 갱신 이력에 남음",
                any(item["kind"] == "price_import" for item in updates),
                ", ".join(item["kind"] for item in updates),
            )

            # ------------------------------------------------------------------
            # 일괄 가격 입력 (붙여넣기)
            # ------------------------------------------------------------------
            page.fill("input[type=search]", "LED-0003")
            page.get_by_role("button", name="검색").click()
            page.wait_for_timeout(600)
            page.locator(".table--list tbody tr").first.click()
            page.wait_for_selector("[data-testid=price-table]")
            page.get_by_test_id("open-bulk").click()
            page.wait_for_selector("[data-testid=bulk-drawer]")
            page.get_by_test_id("bulk-textarea").fill("4.0\t120\t0.9\t777\t2026-12-15")
            page.get_by_role("button", name="검증 (반영 안 함)").click()
            page.wait_for_timeout(800)
            bulk_chips = page.locator("[data-testid=bulk-drawer] .chips").inner_text()
            check("일괄 입력 검증", "읽은 행 1건" in bulk_chips and "오류 0건" in bulk_chips, bulk_chips)
            page.get_by_test_id("bulk-apply").click()
            page.wait_for_selector("[data-testid=bulk-drawer] .notice", timeout=15000)
            page.locator(".drawer__head button").click()
            led3 = api_json(base, "/api/v2/parts/LED-0003/price-table")
            check(
                "붙여넣은 단가가 저장",
                any(row["unit_price"] == 777.0 for row in led3["rows"]),
                str([row["unit_price"] for row in led3["rows"]][:5]),
            )

            # ------------------------------------------------------------------
            # 제품 모델 — BOM 라인 추가 · 고정단가 · 삭제 · 복원
            # ------------------------------------------------------------------
            page.get_by_role("button", name="제품 모델").click()
            page.wait_for_selector("[data-testid=product-total]")
            product_id = api_json(base, "/api/v2/products")["items"][0]["product_model_id"]
            before_total = api_json(base, f"/api/v2/products/{product_id}")["cost"]["total_material_cost"]
            before_lines = len(api_json(base, f"/api/v2/products/{product_id}")["cost"]["lines"])
            check("제품 상세 표시", page.get_by_test_id("product-total").is_visible())

            page.get_by_test_id("add-line").click()
            page.wait_for_selector("[data-testid=part-picker]")
            page.get_by_label("부품 검색어").fill("LED-0001")
            page.get_by_role("button", name="검색").click()
            page.wait_for_timeout(600)
            page.locator("[data-testid=part-picker] tbody tr").first.click()
            page.wait_for_selector("[data-testid=line-editor]", timeout=10000)
            editor = page.get_by_test_id("line-editor")
            editor.get_by_label(re.compile("^수량")).fill("3")
            editor.get_by_test_id("line-apply").click()
            page.wait_for_timeout(400)
            rows_before_save = page.locator("[data-testid=bom-table] tbody tr").count()
            check("BOM 라인 추가됨(저장 전)", rows_before_save >= before_lines, f"{before_lines} → {rows_before_save}")
            page.get_by_test_id("save-bom").click()
            page.wait_for_selector(".notice", timeout=15000)
            after_add = api_json(base, f"/api/v2/products/{product_id}")
            check(
                "BOM 저장 → 서버 재계산",
                len(after_add["cost"]["lines"]) == before_lines + 1,
                f"lines {before_lines} → {len(after_add['cost']['lines'])}",
            )
            ui_total = page.get_by_test_id("product-total").inner_text()
            api_total = after_add["cost"]["total_material_cost"]
            expected = "산출 불가" if api_total is None else f"{round(api_total):,}원"
            check("총재료비 화면값 = API 값", ui_total == expected, f"ui={ui_total!r} api={expected!r}")
            check(
                "총재료비가 변함",
                after_add["cost"]["total_material_cost"] != before_total,
                f"{before_total} → {after_add['cost']['total_material_cost']}",
            )

            # 고정단가 라인 (출처 필수) — 라인 수정 drawer에서 입력
            page.locator("[data-testid=bom-table] tbody tr").last.get_by_role("button", name="수정").click()
            page.wait_for_selector("[data-testid=line-editor]", timeout=10000)
            fixed_editor = page.get_by_test_id("line-editor")
            fixed_editor.get_by_label("단가 방식").select_option("fixed")
            fixed_editor.get_by_role("spinbutton", name="고정 단가").fill("1000")
            fixed_editor.get_by_label("출처 (필수)").fill("2026년 계약")
            fixed_editor.get_by_test_id("line-apply").click()
            page.wait_for_timeout(300)
            if shots_dir:
                path = shots_dir / "gate-b-bom-edit.png"
                page.screenshot(path=str(path), full_page=True)
                screenshots.append(str(path.resolve().relative_to(ROOT)))
            page.get_by_test_id("save-bom").click()
            page.wait_for_selector(".notice", timeout=15000)
            fixed_detail = api_json(base, f"/api/v2/products/{product_id}")
            fixed_line = fixed_detail["cost"]["lines"][-1]
            check(
                "고정단가 라인 저장(contract_fixed)",
                fixed_line["price_basis"] == "contract_fixed" and fixed_line["unit_price"] == 1000.0,
                f"{fixed_line['price_basis']} {fixed_line['unit_price']}",
            )

            # 라인 삭제
            page.locator("[data-testid=bom-table] tbody tr").last.get_by_role("button", name="라인 삭제").click()
            page.get_by_test_id("save-bom").click()
            page.wait_for_selector(".notice", timeout=15000)
            deleted = api_json(base, f"/api/v2/products/{product_id}")
            check(
                "BOM 라인 삭제 저장",
                len(deleted["cost"]["lines"]) == before_lines,
                f"lines {len(deleted['cost']['lines'])}",
            )

            # ------------------------------------------------------------------
            # 갱신 이력 — 복원
            # ------------------------------------------------------------------
            page.get_by_role("button", name="갱신 이력", exact=True).click()
            page.wait_for_selector(".updatelist li")
            page.wait_for_timeout(600)
            check("갱신 이력에 BOM 변경 기록", any(
                item["kind"] == "bom_change" for item in api_json(base, "/api/v2/updates")["items"]
            ))
            page.wait_for_selector("[data-testid=restore-button]")
            page.get_by_label("복원 사유").fill("시험 복원")
            if shots_dir:
                path = shots_dir / "gate-b-updates.png"
                page.screenshot(path=str(path), full_page=True)
                screenshots.append(str(path.resolve().relative_to(ROOT)))
            page.get_by_test_id("restore-button").click()
            page.wait_for_selector(".notice", timeout=15000)
            restored = api_json(base, f"/api/v2/products/{product_id}")
            check(
                "복원 후 BOM 라인 수가 돌아옴",
                len(restored["cost"]["lines"]) == before_lines + 1,
                f"lines {len(restored['cost']['lines'])} (기대 {before_lines + 1})",
            )
            check(
                "복원 기록이 이력에 남음",
                any(item["kind"] == "restore" for item in api_json(base, "/api/v2/updates")["items"]),
            )

            # ------------------------------------------------------------------
            # 근거 없는 금액은 null / 확정·추정 구분 / 통계 설정 없음
            # ------------------------------------------------------------------
            products = api_json(base, "/api/v2/products")["items"]
            incomplete = next((item for item in products if item["completeness"] == "incomplete"), None)
            check("불완전 모델이 데이터에 존재", incomplete is not None)
            if incomplete is not None:
                page.get_by_role("button", name="제품 모델").click()
                page.wait_for_selector(".productlist li")
                page.get_by_text(incomplete["name"], exact=False).first.click()
                page.wait_for_selector("[data-testid=incomplete-banner]", timeout=10000)
                total_text = page.get_by_test_id("product-total").inner_text()
                check("불완전 모델 총액은 '산출 불가'", total_text == "산출 불가", total_text)
                check(
                    "불완전 모델 API 총액도 null",
                    api_json(base, f"/api/v2/products/{incomplete['product_model_id']}")["cost"][
                        "total_material_cost"
                    ]
                    is None,
                )

            page.get_by_role("button", name="부품 DB").click()
            page.wait_for_selector("[data-testid=price-table]")
            body_text = page.locator("main").inner_text()
            forbidden = [word for word in ("알고리즘", "학습률", "p-value", "CV", "다항", "모델 승격") if word in body_text]
            check("기본 화면에 통계 설정 없음", not forbidden, ", ".join(forbidden))
            check(
                "부품 화면에 업무 원가율 없음",
                "원가율" not in page.locator("main").inner_text(),
                "구성비 라벨은 Dashboard에만 존재",
            )

            page.get_by_role("button", name="Dashboard").click()
            page.wait_for_selector(".kpi__value")
            label = page.locator(".label").first.inner_text()
            check(
                "대시보드 구성비 라벨 분모 명시",
                "재료비 합계" in label and "원가율" in label,
                label.replace("\n", " ")[:120],
            )
            if shots_dir:
                path = shots_dir / "gate-b-dashboard.png"
                page.screenshot(path=str(path), full_page=True)
                screenshots.append(str(path.resolve().relative_to(ROOT)))

            check("콘솔 오류 없음", not console_errors, "; ".join(console_errors[:3]))
            check("실패한 요청 없음", not failed_requests, "; ".join(failed_requests[:3]))
            browser.close()
    except Exception as error:  # noqa: BLE001 - reported, not raised
        server_log.flush()
        tail = (evidence_dir / "server-gate-b.log").read_text(encoding="utf-8")[-800:]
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
        "gate": "B — WO-R2-B01-0003 input / import / BOM UX",
        "base_url": base,
        "checks": checks,
        "passed": passed,
        "total": len(checks),
        "screenshots": screenshots,
        "console_errors": console_errors,
        "failed_requests": failed_requests,
    }
    target = evidence_dir / "smoke-ui-gate-b.json"
    target.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for item in checks:
        print(f"[{'PASS' if item['ok'] else 'FAIL'}] {item['check']} {item['detail']}")
    print(f"{passed}/{len(checks)} checks passed — {target}")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
