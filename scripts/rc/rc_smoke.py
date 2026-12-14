#!/usr/bin/env python3
"""ADOP0003 R1.0 RC — closed-network smoke driver (release tooling, stdlib only).

Drives the *running* RC server over HTTP on 127.0.0.1 and checks the core product flows:

    data upload / query      project, factors, responses, factor design, bulk measurements,
                             dataset validation, CSV export -> import
    regression / prediction  OLS (1st and 2nd order comparison), Ridge, Lasso, coefficients,
                             single and batch prediction, rejected algorithms/degrees
    adaptive update          11-step update job, promotion gate, operator promotion, rollback
    restart persistence      second run (`--phase persist`) re-reads the same data directory

It talks to the frozen REST contract only (no product imports), so it exercises the same
surface the Workbench UI uses.

    python3 rc_smoke.py --base http://127.0.0.1:8000 --phase full --state rc_state.json
    python3 rc_smoke.py --base http://127.0.0.1:8000 --phase persist --state rc_state.json
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import urllib.error
import urllib.request
from pathlib import Path

RESULTS: list[dict[str, object]] = []


def _log(ok: bool, item: str, detail: str = "") -> None:
    RESULTS.append({"item": item, "ok": ok, "detail": detail})
    print(f"{'PASS' if ok else 'FAIL'}  {item}" + (f"  — {detail}" if detail else ""), flush=True)
    if not ok:
        raise SystemExit(f"smoke: {item} failed — {detail}")


class Client:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/") + "/api/v1"

    def call(self, method: str, path: str, payload: object | None = None) -> tuple[int, object]:
        url = self.base + path
        data = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                body = response.read()
                status = response.status
        except urllib.error.HTTPError as error:  # non-2xx keeps the contract error envelope
            body = error.read()
            status = error.code
        if not body:
            return status, None
        try:
            return status, json.loads(body)
        except ValueError:
            return status, body.decode("utf-8", "replace")

    def ok(self, method: str, path: str, payload: object | None = None, expect: int = 200) -> object:
        status, body = self.call(method, path, payload)
        if status != expect:
            raise RuntimeError(f"{method} {path} -> {status} (expected {expect}): {body}")
        return body

    def raw(self, path: str) -> tuple[int, str, str]:
        request = urllib.request.Request(self.base.replace("/api/v1", "") + path)
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.headers.get("content-type", ""), response.read().decode(
                "utf-8", "replace"
            )


def create_project(client: Client, name: str) -> str:
    return client.ok("POST", "/projects", {"name": name}, expect=201)["project_id"]


def add_continuous(client: Client, project: str, name: str, values: list[float]) -> str:
    body = client.ok(
        "POST",
        f"/projects/{project}/factors",
        {
            "name": name,
            "display_name": name.upper(),
            "factor_type": "continuous",
            "range": {"min": min(values), "max": max(values), "step": 1.0},
            "discrete_values": values,
        },
        expect=201,
    )
    return body["factor_id"]


def add_categorical(client: Client, project: str, name: str, labels: list[str]) -> str:
    body = client.ok(
        "POST",
        f"/projects/{project}/factors",
        {
            "name": name,
            "display_name": name.upper(),
            "factor_type": "categorical",
            "levels": [{"label": label} for label in labels],
        },
        expect=201,
    )
    return body["factor_id"]


def add_response(client: Client, project: str, name: str, **extra: object) -> str:
    payload: dict[str, object] = {
        "name": name,
        "display_name": name.upper(),
        "constraint_type": "continuous",
    }
    payload.update(extra)
    return client.ok("POST", f"/projects/{project}/responses", payload, expect=201)["response_id"]


def generate(client: Client, project: str, limit: int = 500) -> list[dict]:
    body = client.ok(
        "POST",
        f"/projects/{project}/combinations/generate",
        {"strategy": "full_factorial", "max_combinations": limit},
        expect=201,
    )
    return body["created"]


def bulk(client: Client, project: str, rows: list[dict]) -> dict:
    body = client.ok("POST", f"/projects/{project}/measurements/bulk", {"rows": rows}, expect=201)
    if body.get("errors"):
        raise RuntimeError(f"bulk measurements reported errors: {body['errors'][:3]}")
    return body


def fit(client: Client, project: str, response_ids: list[str], algorithm: str, degree: int = 1) -> dict:
    return client.ok(
        "POST",
        f"/projects/{project}/models/fit",
        {
            "algorithm": algorithm,
            "response_ids": response_ids,
            "preprocessing": {"polynomial_degree": degree},
        },
        expect=201,
    )


def run_job(client: Client, project: str, *, auto_promote: bool, notes: str) -> tuple[str, dict]:
    job = client.ok(
        "POST",
        f"/projects/{project}/update-jobs",
        {"trigger_type": "manual", "strategy": "full_retrain", "auto_promote": auto_promote, "notes": notes},
        expect=201,
    )
    trained = client.ok("POST", f"/update-jobs/{job['job_id']}/train")
    return job["job_id"], trained


# ---------------------------------------------------------------------------
# phases
# ---------------------------------------------------------------------------
def phase_full(client: Client, state_path: Path) -> None:
    health = client.ok("GET", "/health")
    _log(health["status"] == "ok" and health["seeded"] is True, "health", json.dumps(health, ensure_ascii=False))

    projects = client.ok("GET", "/projects")
    sample = projects["items"][0]  # the seeded synthetic demo project
    sample_id = sample["project_id"]
    detail = client.ok("GET", f"/projects/{sample_id}/detail")
    counts = detail["counts"]
    _log(
        len(detail["factors"]) == 5
        and len(detail["responses"]) == 6
        and counts["combination_count"] == 108
        and counts["measurement_actual"] > 600
        and counts["measurement_predicted"] > 0
        and counts["measurement_missing"] > 0,
        "조회 — 시드 프로젝트 상세",
        f"factors={len(detail['factors'])} responses={len(detail['responses'])} "
        f"combos={counts['combination_count']} actual={counts['measurement_actual']} "
        f"predicted={counts['measurement_predicted']} missing={counts['measurement_missing']}",
    )
    validation = client.ok("GET", f"/projects/{sample_id}/dataset/validate")
    _log(
        validation["is_valid"] is True and validation["error_count"] == 0,
        "데이터 검증",
        f"errors={validation['error_count']} warnings={validation['warning_count']}",
    )

    # --- data upload: own project, 1 continuous factor (12 levels) + response ---------
    upload_id = create_project(client, "RC smoke upload")
    upload_factor = add_continuous(client, upload_id, "x", [float(i) for i in range(12)])
    upload_response = add_response(client, upload_id, "y")
    combos = generate(client, upload_id)
    rng = random.Random(7)
    rows = [
        {
            "combination_id": combo["combination_id"],
            "response_id": upload_response,
            "value": round(3.0 * float(combo["factor_values"][upload_factor]) + rng.uniform(-0.05, 0.05), 4),
        }
        for combo in combos
    ]
    consolidated = bulk(client, upload_id, rows)
    measurements = client.ok("GET", f"/projects/{upload_id}/measurements?value_type=ACTUAL")
    _log(
        len(combos) == 12 and len(consolidated["created"]) == 12 and measurements["total"] == 12,
        "데이터 업로드 — 배합 12건 실측(bulk) 업로드 및 조회",
        f"created={len(consolidated['created'])} actual_rows={measurements['total']}",
    )

    # --- regression: OLS 1st vs 2nd, Ridge, Lasso ------------------------------------
    ols1 = fit(client, upload_id, [upload_response], "ols", degree=1)
    ols2 = fit(client, upload_id, [upload_response], "ols", degree=2)
    comparison = ols2.get("degree_comparison")
    _log(
        ols1["algorithm"] == "ols" and ols1["status"] in {"CANDIDATE", "VALIDATED"},
        "회귀 학습 — OLS 1차",
        f"{ols1['model_version_id']} rmse={ols1['evaluation_metrics'].get('rmse_macro')}",
    )
    _log(
        bool(comparison)
        and comparison["decision"] in {"adopted", "retained"}
        and comparison.get("reason")
        and comparison["metric"] == "rmse"
        and comparison["split_method"] == "group_by_formulation"
        and comparison["validation_error"].get("1") is not None,
        "1차 vs 2차 비교 — 동일 분할·지표·사유 기록",
        f"decision={comparison and comparison['decision']} "
        f"selected_degree={comparison and comparison['selected_degree']} "
        f"validation_error={comparison and comparison['validation_error']}",
    )
    ridge = fit(client, upload_id, [upload_response], "ridge", degree=1)
    lasso = fit(client, upload_id, [upload_response], "lasso", degree=1)
    coefficients = client.ok("GET", f"/models/{ridge['model_version_id']}/coefficients")
    importance = client.ok("GET", f"/models/{ols1['model_version_id']}/feature-importance")
    _log(
        ridge["algorithm"] == "ridge" and lasso["algorithm"] == "lasso" and coefficients.get("terms"),
        "회귀 학습 — Ridge · Lasso 및 계수 조회",
        f"ridge={ridge['model_version_id']} lasso={lasso['model_version_id']} "
        f"coefficient_terms={len(coefficients.get('terms') or [])} "
        f"importance_rows={len(importance.get('entries') or [])}",
    )

    # --- prediction (single + batch) -------------------------------------------------
    predict = client.ok(
        "POST",
        f"/models/{ols1['model_version_id']}/predict",
        {"combination_id": combos[0]["combination_id"], "response_ids": [upload_response]},
        expect=201,
    )
    batch = client.ok(
        "POST",
        f"/models/{ols1['model_version_id']}/predict/batch",
        {
            "batch_id": "rc-smoke",
            "items": [
                {"combination_id": combo["combination_id"], "response_ids": [upload_response]}
                for combo in combos[:5]
            ],
        },
        expect=201,
    )
    predictions = predict.get("predicted_values") or {}
    batch_items = batch.get("records") or []
    _log(
        bool(predictions) and len(batch_items) >= 5,
        "예측 — 단건·배치 예측",
        f"single={list(predictions.values())[0] if predictions else None} batch_items={len(batch_items)}",
    )

    # --- negative contract checks ----------------------------------------------------
    rejected_algorithm = client.call(
        "POST",
        f"/projects/{upload_id}/models/fit",
        {"algorithm": "random_forest", "response_ids": [upload_response], "preprocessing": {"polynomial_degree": 1}},
    )
    rejected_degree = client.call(
        "POST",
        f"/projects/{upload_id}/models/fit",
        {"algorithm": "ols", "response_ids": [upload_response], "preprocessing": {"polynomial_degree": 3}},
    )
    _log(
        rejected_algorithm[0] in {422, 400} and rejected_degree[0] == 422,
        "거절 검증 — 트리 계열·3차항 거부",
        f"random_forest={rejected_algorithm[0]} degree3={rejected_degree[0]}",
    )

    # --- CSV export -> import (file upload path) -------------------------------------
    exported = client.ok(
        "POST", f"/projects/{sample_id}/dataset/export", {"format": "csv", "include_predicted": False}
    )
    imported = client.ok(
        "POST",
        f"/projects/{sample_id}/dataset/import",
        {"format": "csv", "data_base64": exported["content_base64"], "dry_run": True},
    )
    _log(
        exported["row_count"] == 106
        and len(exported["sha256"]) == 64
        and imported["imported_measurements"] == 0
        and imported["skipped_rows"] > 0
        and imported["validation"]["is_valid"] is True,
        "데이터 업로드 — CSV 내보내기/가져오기(중복 인식)",
        f"rows={exported['row_count']} sha256={exported['sha256'][:12]}… skipped={imported['skipped_rows']}",
    )

    # --- adaptive update project (3 factors / 2 responses / 36 formulations) ---------
    adaptive_id = create_project(client, "RC smoke adaptive")
    factor_a = add_continuous(client, adaptive_id, "a", [0.0, 1.0, 2.0, 3.0, 4.0, 5.0])
    factor_b = add_continuous(client, adaptive_id, "b", [0.0, 0.5, 1.0])
    factor_g = add_categorical(client, adaptive_id, "grade", ["STD", "HIGH"])
    response_y1 = add_response(client, adaptive_id, "y1")
    response_y2 = add_response(client, adaptive_id, "y2", constraint_type="bounded", min_value=0.0, max_value=500.0)
    adaptive_combos = generate(client, adaptive_id, limit=200)
    adaptive_detail = client.ok("GET", f"/projects/{adaptive_id}/detail")
    labels = {level["level_id"]: level["label"] for level in adaptive_detail["factors"][2]["levels"]}
    adaptive_rows = []
    for combo in adaptive_combos:
        values = combo["factor_values"]
        a = float(values[factor_a])
        b = float(values[factor_b])
        grade = labels[values[factor_g]]
        adaptive_rows.append(
            {
                "combination_id": combo["combination_id"],
                "response_id": response_y1,
                "value": round(10.0 + 2.0 * a + 5.0 * b + (1.0 if grade == "HIGH" else 0.0), 3),
            }
        )
        adaptive_rows.append(
            {
                "combination_id": combo["combination_id"],
                "response_id": response_y2,
                "value": round(100.0 + 10.0 * a + 20.0 * b, 3),
            }
        )
    bulk(client, adaptive_id, adaptive_rows)

    job1, result1 = run_job(client, adaptive_id, auto_promote=True, notes="rc smoke bootstrap")
    base_model = result1["candidate_model_id"]
    base = client.ok("GET", f"/models/{base_model}")
    active_detail = client.ok("GET", f"/projects/{adaptive_id}/detail")
    _log(
        result1["status"] == "SUCCEEDED"
        and result1["progress"] == 100.0
        and base["status"] == "ACTIVE"
        and active_detail["active_model_version_id"] == base_model,
        "적응 갱신 — 1회차 학습·게이트·자동 활성화",
        f"job={job1} status={result1['status']} model={base_model} active={base['status']}",
    )

    actuals = client.ok("GET", f"/projects/{adaptive_id}/measurements?value_type=ACTUAL&limit=8")["items"]
    for measurement in actuals:
        client.ok(
            "PATCH",
            f"/measurements/{measurement['measurement_id']}",
            {"value": round(float(measurement["value"]) * 1.08, 6)},
        )
    job2, result2 = run_job(client, adaptive_id, auto_promote=False, notes="rc smoke new data")
    candidate = result2["candidate_model_id"]
    candidate_status = client.ok("GET", f"/models/{candidate}")["status"]
    still_active = client.ok("GET", f"/projects/{adaptive_id}/detail")["active_model_version_id"]
    _log(
        result2["status"] == "SUCCEEDED"
        and candidate != base_model
        and candidate_status == "VALIDATED"
        and still_active == base_model,
        "적응 갱신 — 2회차 후보 검증(무단 교체 없음)",
        f"job={job2} candidate={candidate} status={candidate_status} active={still_active}",
    )
    promoted = client.ok(
        "POST",
        f"/models/{candidate}/promote",
        {"reason": "rc smoke", "expected_active_model_version_id": base_model},
    )
    _log(
        promoted["status"] == "ACTIVE"
        and promoted["promotion_decision"]["compared_to_model_id"] == base_model,
        "승격 — 운영자 승인",
        f"new active={candidate} compared_to={promoted['promotion_decision']['compared_to_model_id']}",
    )
    impact = client.ok("GET", f"/models/{candidate}/combination-impact?response_id={response_y1}")
    delta = client.ok("GET", f"/models/{candidate}/weight-delta?base_model_version_id={base_model}")
    _log(
        bool(impact.get("entries")) and delta["max_abs_delta"] >= 0.0,
        "영향 분석 — 배합 영향·가중치 변화",
        f"impact_entries={len(impact.get('entries') or [])} max_abs_delta={delta['max_abs_delta']}",
    )
    rollback = client.ok(
        "POST",
        f"/projects/{adaptive_id}/models/rollback",
        {"target_model_version_id": base_model, "reason": "rc smoke rollback"},
    )
    jobs = client.ok("GET", f"/projects/{adaptive_id}/update-jobs")
    actual_total = client.ok("GET", f"/projects/{adaptive_id}/measurements?value_type=ACTUAL")["total"]
    _log(
        rollback["active_model_version_id"] == base_model
        and rollback["previous_active_model_version_id"] == candidate
        and client.ok("GET", f"/models/{candidate}")["status"] == "ARCHIVED"
        and jobs["total"] == 2
        and actual_total == len(adaptive_combos) * 2,
        "롤백 — 이전 운영 모델 복귀·실측 보존",
        f"active={rollback['active_model_version_id']} archived={rollback['archived_model_ids']} "
        f"jobs={jobs['total']} actual_rows={actual_total}",
    )

    # --- built UI served from the same origin ---------------------------------------
    status, content_type, html = client.raw("/")
    asset = ""
    if 'src="/assets/' in html:
        asset = html.split('src="/assets/', 1)[1].split('"', 1)[0]
    asset_status, asset_type, asset_body = client.raw(f"/assets/{asset}") if asset else (0, "", "")
    _log(
        status == 200
        and 'id="root"' in html
        and asset_status == 200
        and len(asset_body) > 1000
        and "javascript" in asset_type,
        "Workbench UI — 같은 오리진에서 정적 번들 제공",
        f"/=200 index.html({len(html)}B) asset=/assets/{asset}({len(asset_body)}B, {asset_type})",
    )

    state_path.write_text(
        json.dumps(
            {
                "sample_project_id": sample_id,
                "sample_counts": counts,
                "upload_project_id": upload_id,
                "upload_response_id": upload_response,
                "ols1_model": ols1["model_version_id"],
                "ridge_model": ridge["model_version_id"],
                "lasso_model": lasso["model_version_id"],
                "adaptive_project_id": adaptive_id,
                "adaptive_combination_count": len(adaptive_combos),
                "base_model": base_model,
                "candidate_model": candidate,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    _log(True, "상태 저장", str(state_path))


def phase_persist(client: Client, state_path: Path) -> None:
    state = json.loads(state_path.read_text(encoding="utf-8"))
    health = client.ok("GET", "/health")
    projects = client.ok("GET", "/projects")
    detail = client.ok("GET", f"/projects/{state['sample_project_id']}/detail")
    _log(
        health["seeded"] is True
        and projects["total"] == 3
        and detail["counts"]["combination_count"] == 108,
        "재기동 — 시드 중복 없음·데이터 보존",
        f"projects={projects['total']} sample_combos={detail['counts']['combination_count']}",
    )
    base = client.ok("GET", f"/models/{state['base_model']}")
    candidate = client.ok("GET", f"/models/{state['candidate_model']}")
    active = client.ok("GET", f"/projects/{state['adaptive_project_id']}/detail")["active_model_version_id"]
    jobs = client.ok("GET", f"/projects/{state['adaptive_project_id']}/update-jobs")
    ols = client.ok("GET", f"/models/{state['ols1_model']}")
    _log(
        base["status"] == "ACTIVE"
        and candidate["status"] == "ARCHIVED"
        and active == state["base_model"]
        and jobs["total"] == 2
        and ols["model_version_id"] == state["ols1_model"],
        "재기동 — 모델 레지스트리·활성 포인터·작업 이력 유지",
        f"base={base['status']} candidate={candidate['status']} active={active} jobs={jobs['total']}",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ADOP0003 R1.0 RC closed-network smoke driver")
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--phase", choices=["full", "persist"], default="full")
    parser.add_argument("--state", default="rc_state.json")
    parser.add_argument("--report", default="", help="write the per-item results as JSON here")
    args = parser.parse_args(argv)

    client = Client(args.base)
    state_path = Path(args.state)
    if args.phase == "full":
        phase_full(client, state_path)
    else:
        phase_persist(client, state_path)

    if args.report:
        Path(args.report).write_text(
            json.dumps(
                {"base": args.base, "phase": args.phase, "items": RESULTS}, ensure_ascii=False, indent=2
            ),
            encoding="utf-8",
        )
    print(f"\n{len(RESULTS)} checks passed ({args.phase})", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
