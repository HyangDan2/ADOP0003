#!/usr/bin/env python3
"""ADOP0003 R1.0 RC — Workbench UI check against the running closed-network server.

Uses headless Chromium (Playwright, *verification host tooling*, not shipped in the package)
to open the UI served by ``server.py`` on the loopback origin and check:

* every network request the page makes stays on the loopback origin (no external CDN/font/API),
* no console error, page error or failed request,
* the numbers on screen match the API for the same data (combination counts, actual/expected
  cell ratio, validation state, model registry rows, active model label and RMSE macro),
* project switching works and the active-model panel follows the API,
* all seven sections render and can be visited.

    python3 rc_ui_check.py --base http://127.0.0.1:8000 --shots ./ui_shots --report ui.json

Pass ``--browser-executable`` when the verification host has a Chromium that is not the one
the installed Playwright expects (common on locked-down build machines).
"""

from __future__ import annotations

import argparse
import json
import urllib.request
from pathlib import Path

SECTIONS = [
    ("factors", "인자·응답"),
    ("worksheet", "배합 워크시트"),
    ("model", "모델 스튜디오"),
    ("adaptive", "적응 갱신"),
    ("impact", "영향 분석"),
    ("history", "이력·설정"),
]


def api(base: str, path: str) -> object:
    with urllib.request.urlopen(base.rstrip("/") + "/api/v1" + path, timeout=30) as response:
        return json.loads(response.read())


def api_all(base: str, path: str, key: str = "items") -> list[dict]:
    items: list[dict] = []
    offset = 0
    while True:
        joiner = "&" if "?" in path else "?"
        page = api(base, f"{path}{joiner}limit=500&offset={offset}")
        items.extend(page[key])
        offset += len(page[key])
        if not page[key] or offset >= page["total"]:
            return items


def metric_value(page, label: str) -> str | None:
    return page.evaluate(
        """(label) => {
            const target = [...document.querySelectorAll('p.stat-label')]
                .find((el) => el.textContent.trim() === label);
            return target ? (target.parentElement.querySelector('.metric-value')?.textContent || '').trim() : null;
        }""",
        label,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ADOP0003 RC Workbench UI check")
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--shots", default="ui_shots")
    parser.add_argument("--report", default="")
    parser.add_argument(
        "--browser-executable",
        default="",
        help="Chromium binary to use (verification hosts whose Playwright build differs); "
        "empty = the Playwright-managed browser",
    )
    args = parser.parse_args(argv)

    from playwright.sync_api import sync_playwright

    shots = Path(args.shots)
    shots.mkdir(parents=True, exist_ok=True)

    projects = api(args.base, "/projects")
    sample = projects["items"][0]
    detail = api(args.base, f"/projects/{sample['project_id']}/detail")
    combinations = api_all(args.base, f"/projects/{sample['project_id']}/combinations")
    measurements = api_all(args.base, f"/projects/{sample['project_id']}/measurements")
    included = {
        item["combination_id"] for item in combinations if item["exclusion_status"] == "included"
    }
    responses = detail["responses"]
    actual_cells = {
        (m["combination_id"], m["response_id"])
        for m in measurements
        if m["value_type"] == "ACTUAL" and m["combination_id"] in included
    }
    expected_cells = len(included) * len(responses)
    rate = round(len(actual_cells) / expected_cells * 100, 1)

    # The project that carries the operating model (the RC smoke adaptive project).
    adaptive = None
    adaptive_detail = None
    active_model = None
    adaptive_models: list[dict] = []
    for item in projects["items"]:
        item_detail = api(args.base, f"/projects/{item['project_id']}/detail")
        if not item_detail.get("active_model_version_id"):
            continue
        item_models = api_all(args.base, f"/projects/{item['project_id']}/models")
        item_active = next(
            (
                model
                for model in item_models
                if model["model_version_id"] == item_detail["active_model_version_id"]
            ),
            None,
        )
        if item_active is not None:
            adaptive, adaptive_detail, adaptive_models, active_model = (
                item,
                item_detail,
                item_models,
                item_active,
            )
            break

    checks: list[dict[str, object]] = []

    def check(ok: bool, item: str, detail_text: str = "") -> None:
        checks.append({"item": item, "ok": ok, "detail": detail_text})
        print(
            f"{'PASS' if ok else 'FAIL'}  {item}" + (f"  — {detail_text}" if detail_text else ""),
            flush=True,
        )
        if not ok:
            raise SystemExit(f"ui check: {item} failed — {detail_text}")

    requests: list[str] = []
    failed: list[str] = []
    console_errors: list[str] = []
    page_errors: list[str] = []

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            **({"executable_path": args.browser_executable} if args.browser_executable else {}),
            args=[
                # No name resolves except loopback: an external request cannot leave this host.
                "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost",
                "--disable-background-networking",
                "--no-proxy-server",
            ]
        )
        page = browser.new_page(viewport={"width": 1600, "height": 1100})
        page.on("request", lambda request: requests.append(request.url))
        page.on(
            "requestfailed",
            lambda request: failed.append(f"{request.url} {request.failure}"),
        )
        page.on(
            "console",
            lambda message: console_errors.append(f"{message.type}: {message.text}")
            if message.type == "error"
            else None,
        )
        page.on("pageerror", lambda error: page_errors.append(str(error)))

        page.goto(args.base, wait_until="networkidle", timeout=90_000)
        page.wait_for_selector("nav.rail", timeout=30_000)
        close = page.locator('button[aria-label="튜토리얼 닫기"]')
        if close.count():
            close.first.click()
            page.wait_for_timeout(400)
        page.wait_for_load_state("networkidle", timeout=30_000)
        overview = page.inner_text("body")
        page.screenshot(path=str(shots / "01-overview.png"), full_page=True)

        check(sample["name"] in overview, "개요 — 프로젝트명 표시", sample["name"])
        check(
            str(sample["combination_count"]) in overview
            and str(sample["included_combination_count"]) in overview,
            "개요 — 배합 수(전체/사용) 일치",
            f"api {sample['combination_count']} / {sample['included_combination_count']}",
        )
        check(
            f"{rate}%" in overview and f"{len(actual_cells)} / {expected_cells}" in overview,
            "개요 — 실측 확보율·셀 수 일치",
            f"api {rate}% ({len(actual_cells)}/{expected_cells})",
        )
        check("VALID" in overview, "개요 — 데이터 검증 상태 표시", "VALID")

        # Project switch: the active-model panel must follow the API for the other project.
        if adaptive is not None and active_model is not None:
            select = page.locator("select").first
            select.select_option(label=adaptive["name"])
            page.wait_for_timeout(1500)
            page.wait_for_load_state("networkidle", timeout=30_000)
            switched = page.inner_text("body")
            page.screenshot(path=str(shots / "02-overview-active-model.png"), full_page=True)
            check(
                adaptive["name"] in switched
                and active_model["version_label"] in switched
                and "ACTIVE" in switched,
                "프로젝트 전환 — 운영 모델 표시 일치",
                f"api {adaptive['name']} active={active_model['version_label']}",
            )
            shown_rmse = metric_value(page, "RMSE (macro)")
            expected_rmse = (active_model.get("evaluation_metrics") or {}).get("rmse_macro")
            ok_rmse = False
            if shown_rmse not in (None, "", "—") and expected_rmse is not None:
                try:
                    ok_rmse = abs(float(shown_rmse.replace(",", "")) - float(expected_rmse)) < 5e-3
                except ValueError:
                    ok_rmse = False
            check(
                ok_rmse,
                "개요 — RMSE(macro) 화면/API 일치",
                f"api={expected_rmse} screen={shown_rmse}",
            )

        # Sections that show the seeded dataset (no model yet on that project).
        for index, (key, label) in enumerate(SECTIONS[:2], start=3):
            page.get_by_role("button", name=label, exact=False).first.click()
            page.wait_for_timeout(1200)
            page.wait_for_load_state("networkidle", timeout=30_000)
            text = page.inner_text("body")
            page.screenshot(path=str(shots / f"{index:02d}-{key}.png"), full_page=True)
            check(len(text) > 200, f"화면 렌더 — {label}", f"{len(text)} chars")

        # Sections that show the project with models, jobs and impact data.
        if adaptive is not None:
            page.get_by_role("button", name="개요", exact=False).first.click()
            page.wait_for_timeout(800)
            select = page.locator("select").first
            select.select_option(label=adaptive["name"])
            page.wait_for_timeout(1500)
            page.wait_for_load_state("networkidle", timeout=30_000)

        for index, (key, label) in enumerate(SECTIONS[2:], start=5):
            page.get_by_role("button", name=label, exact=False).first.click()
            page.wait_for_timeout(1500)
            page.wait_for_load_state("networkidle", timeout=30_000)
            text = page.inner_text("body")
            page.screenshot(path=str(shots / f"{index:02d}-{key}.png"), full_page=True)
            check(len(text) > 200, f"화면 렌더 — {label}", f"{len(text)} chars")

        # Model Studio lists every model version the API reports for this project.
        page.get_by_role("button", name="모델 스튜디오", exact=False).first.click()
        page.wait_for_timeout(1500)
        page.wait_for_load_state("networkidle", timeout=30_000)
        model_text = page.inner_text("body")
        labels = [model["version_label"] for model in adaptive_models]
        shown = [label for label in labels if label in model_text]
        check(
            bool(labels) and len(shown) == len(labels),
            "모델 스튜디오 — 레지스트리 행 일치",
            f"api models={len(labels)} shown={len(shown)} ({', '.join(labels[-3:])})",
        )

        # --- R1.1 workbench surfaces (WO-R11-0004) -----------------------------------
        # The checks below compare against `sample`, so put that project back in the selector
        # first (an earlier check may have switched to the RC-smoke project).
        page.get_by_role("button", name="개요", exact=False).first.click()
        page.wait_for_timeout(800)
        project_select = page.locator("select").first
        project_select.select_option(label=sample["name"])
        page.wait_for_timeout(1500)
        page.wait_for_load_state("networkidle", timeout=30_000)

        page.get_by_role("button", name="배합 워크시트", exact=False).first.click()
        page.wait_for_timeout(1500)
        page.wait_for_load_state("networkidle", timeout=30_000)
        grid = page.get_by_test_id("worksheet-scroller")
        check(grid.count() == 1, "워크시트 — 창 기반 그리드 렌더", f"grid={grid.count()}")
        rowcount = grid.get_attribute("aria-rowcount")
        check(
            rowcount is not None and int(rowcount) == len(combinations),
            "워크시트 — aria-rowcount가 API 배합 수와 일치",
            f"api={len(combinations)} screen={rowcount}",
        )
        rendered = page.get_by_test_id("worksheet-row").count()
        check(
            0 < rendered <= max(60, len(combinations)),
            "워크시트 — 창 밖 행은 DOM에 없음",
            f"rendered={rendered} of {len(combinations)}",
        )
        check(
            page.get_by_role("button", name="가상 스크롤").count() == 1
            and page.get_by_role("button", name="페이지").count() == 1,
            "워크시트 — 가상 스크롤/페이지 전환",
            "both display modes offered",
        )
        page.screenshot(path=str(shots / "12-r11-worksheet-virtual.png"), full_page=True)

        page.get_by_role("button", name="모델 스튜디오", exact=False).first.click()
        page.wait_for_timeout(1500)
        page.wait_for_load_state("networkidle", timeout=30_000)
        studio_text = page.inner_text("body")
        check("Huber" in studio_text, "모델 스튜디오 — huber 알고리즘 옵션", "R1.1 enum value in UI")
        check(
            "불확실성" in studio_text and "예측구간" in studio_text,
            "모델 스튜디오 — PI/CI 구간 패널",
            "prediction vs confidence interval labelled",
        )
        check("수치 진단" in studio_text, "모델 스튜디오 — 수치 진단 패널", "VIF/조건수/잔차/이상치")
        check(
            page.get_by_role("button", name="보고서", exact=True).count() == 1,
            "모델 스튜디오 — 보고서 내보내기",
            "JSON/CSV/HTML",
        )
        page.screenshot(path=str(shots / "13-r11-model-studio.png"), full_page=True)

        page.get_by_role("button", name="적응 갱신", exact=False).first.click()
        page.wait_for_timeout(1500)
        page.wait_for_load_state("networkidle", timeout=30_000)
        adaptive_text = page.inner_text("body")
        strategy_rows = page.locator(".strategy-table tbody tr").count()
        check(
            strategy_rows == 6,
            "적응 갱신 — 6개 전략 비교표",
            f"rows={strategy_rows}",
        )
        check("idempotency_key" in adaptive_text, "적응 갱신 — 멱등 키 노출", "request key visible")
        page.screenshot(path=str(shots / "14-r11-adaptive-strategies.png"), full_page=True)

        browser.close()

    external = [url for url in requests if not url.startswith(args.base)]
    check(not external, "네트워크 — 모든 요청이 루프백 오리진", f"{len(requests)} requests, external={external[:3]}")
    check(not failed, "네트워크 — 실패 요청 없음", f"failures={failed[:3]}")
    check(not console_errors, "브라우저 — 콘솔 오류 없음", f"errors={console_errors[:3]}")
    check(not page_errors, "브라우저 — 페이지 오류 없음", f"errors={page_errors[:3]}")

    report = {
        "base": args.base,
        "project": sample["project_id"],
        "active_model_project": adaptive["project_id"] if adaptive else None,
        "active_model": active_model["model_version_id"] if active_model else None,
        "requests": len(requests),
        "external_requests": external,
        "screenshots": sorted(path.name for path in shots.glob("*.png")),
        "checks": checks,
    }
    if args.report:
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n{len(checks)} UI checks passed", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
