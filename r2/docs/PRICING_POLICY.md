# B1 — 제품 단가 근거 · 미결 정책 6건 집행 결과 (R2 B0.1 Gate B / WO-R2-B01-0002)

- 대상: `PO-GATE_A-PASS-20261215-001`의 **미결 정책 6건**과 `PO-WORK_ORDER-20261215-002` §2·§4의
  ”단가 근거·실측 반영·영향 범위”.
- 기준 SHA: `feat/r2-b01-cost-intelligence@444bb3d` (Gate A 동결). 개발 브랜치 `feat/r2-b01-wo-0002`.
- 이 문서는 Gate A 문서(A1 `SCHEMA_AND_API_CONTRACT.md`, A2 `DOMAIN_BOUNDARIES.md`)의 **동결을 깨지 않고**
  Gate B에서 실제로 집행한 내용을 덧붙이는 부속 문서입니다. A1/A2 본문 수정은 Acting PO 승인 + CHANGE_NOTICE
  대상이므로 이 워크스트림에서 손대지 않았습니다(§6 참조).

## 1. 미결 정책 6건 — 집행 위치와 증빙

정책은 코드에 하나의 레지스터(`r2/backend/service/policy.py: POLICY_REGISTER`)로 존재합니다.
화면에는 노출되지 않으며(AC-11), 테스트가 레지스터의 6건·집행 위치·증빙 테스트 이름을 함께 검사합니다
(`test_the_six_fixed_policies_are_all_registered_with_their_evidence`).

| # | PO 결정 | B0.1 집행 동작 | 집행 위치 | 증빙 테스트 |
|---|---|---|---|---|
| P-01 | 통화 환산 없음 — 다른 통화는 섞어 더하지 말고 사유와 함께 차단 | 등록 단계: 기준 통화와 다른 입력은 **422 + “환산 규칙 없음” 사유**. BOM 라인: 그 라인만 `currency_mismatch`로 막고 `reason`에 통화·사유 표기, 총액 `null`. 견적: `needs_review`(가격 null) | `engine._build_observation`, `pricing.make_quote`, `costing.compute_material_cost` | `test_policy_01_a_foreign_currency_is_blocked_not_added`, `test_policy_01_a_quote_for_another_currency_carries_no_price` |
| P-02 | 단위 자동 환산 없음 — 동일 단위만 계산, 불일치는 확인 필요 | 수량 단위 ≠ 부품 단가 단위면 계산하지 않고 `unit_mismatch` + 사유. 고정 단가 라인도 동일 | `pricing.make_quote`, `costing.compute_material_cost`, `engine._validate_line_input` | `test_policy_02_a_different_unit_is_never_converted`, `test_policy_02_a_quote_for_another_unit_carries_no_price` |
| P-03 | 적용일 도달 유효 실적 중 최신값 — 만료 정책 추가 금지, 적용일·오래된 가격 표시 유지 | 계산 기준일(`as_of`, 기본 오늘)에 효력이 발생한 실적만 후보. **미래 적용일은 그 날짜 전 계산·학습에 쓰지 않음**. 만료 필드(`effective_to`) 없음. 적용일·경과일·`stale`(≥270일)은 응답에 유지하고 가격은 계속 사용 | `pricing.latest_active_observation`, `pricing._training_rows`, `engine._price_in_force`, `engine.spec_price_table`, `engine.cost_as_of` | `test_policy_03_only_observations_effective_by_the_calculation_date_apply`, `…_a_backdated_correction_replaces_the_value_it_corrects`, `…_a_voided_revision_leaves_the_previous_value_in_force`, `…_a_scheduled_price_is_not_the_parts_current_price`, `…_revisions_chain_to_the_newest_revision`, `…_an_old_price_stays_in_force_and_is_marked_stale` |
| P-04 | 고정 단가는 명시 입력·출처 표기된 BOM 라인에만, 승인/만료 체계 신규 개발 없음, 확정 실적·학습에 섞지 않음 | `price_mode=fixed` 라인은 **출처(`fixed_source` 또는 합성 데이터 출처)가 있어야만** 적용. 없으면 `fixed_source_required` + 사유로 차단. 고정 단가는 관측(`PriceObservation`)이 되지 않고 학습 표본에도 들어가지 않음. 승인·만료 워크플로 없음 | `policy.fixed_price_source`, `costing.compute_material_cost`, `engine._apply_observation`(관측 저장 경로 분리) | `test_policy_04_a_fixed_price_needs_provenance_and_stays_out_of_learning`, `…_a_fixed_price_source_comes_from_the_line_or_the_dataset` |
| P-05 | 가격 실적·학습은 부품 ID별 격리, 같은 부품 ID를 쓰는 모델은 재계산, 다른 부품 ID 간 공유 금지 | 학습 입력은 **그 부품의 실적만**(타 부품 행이 섞이면 `ValueError`로 거부). 모델 ID·계수·학습 지문은 부품별 독립. 재계산 대상은 그 부품을 BOM에 가진 모델로 한정 | `pricing._part_observations`, `pricing.train_pricer`, `engine._retrain`, `engine.products_using`, `engine._recalculate` | `test_policy_05_price_evidence_never_crosses_part_ids`, `…_a_foreign_part_observation_is_refused_not_shared`, `…_two_parts_with_the_same_schema_learn_separately` |
| P-06 | 유사 사양 0.25는 합성 시험용 참고값 — 실사용에서는 검증된 근거 없으면 무조건 확인 필요, 임계 확대·임의 가격 생성 금지 | 임계 상수는 **0.25 고정**(`SIMILAR_DISTANCE_IS_SYNTHETIC_REFERENCE = True`). 합성(`origin=sample`) 부품에서만 참고값으로 사용하고, **사용자 데이터 부품**은 거리와 무관하게 `similar_needs_approval` + 가격 null. 임계를 넓히는 경로 없음 | `policy.similar_substitute_allowed`, `policy.similar_distance_allowed`, `pricing.make_quote` | `test_policy_06_similar_substitution_is_a_sample_reference_only` |

## 2. 단가 근거(evidence) — 모든 가격에 붙는 것

가격을 표시하는 모든 경로(`estimate`, 제품 상세 라인, 갱신 이력 스냅샷, BOM Excel)에서 근거가 함께 나갑니다.

`PriceEvidence` (계약 추가, `r2/backend/core/contracts/entities.py`):

| 필드 | 의미 |
|---|---|
| `basis` / `kind` | 산출 규칙(`confirmed`·`estimated_model`·`estimated_similar`·`contract_fixed`·`needs_review`)와 **확정가/추정가/고정단가/없음** 구분 |
| `as_of` | 계산 기준일 |
| `observation_id` · `effective_from` · `source` · `source_ref` · `revision_no` | 확정가의 출처(어느 실적, 언제부터, 어디서) |
| `age_days` · `stale` | 적용일 경과일과 오래된 가격 표시(만료 아님) |
| `model_id` · `model_trained_at` · `training_observations` | 추정가를 만든 학습 관계와 표본 수 |
| `similar_distance` | 유사 사양 대체를 쓸 때의 상대거리 |
| `provenance` | 고정 단가의 출처 텍스트 |
| `note` | 사람이 읽는 한 줄 사유·설명 |

`PriceQuote.evidence`, `BomLineCost.evidence`로 노출되고, 차단된 라인은 `BomLineCost.reason`에 사유가 들어갑니다.

## 3. 실측 반영 · 재계산 증빙

- 신규 확정 실적 등록 → 그 부품만 재학습 → 그 부품을 쓰는 모델만 재계산(`affected`), 변화 없는 모델은
  `unchanged`로 남고 스냅샷도 만들지 않음(B-13).
- 같은 값·같은 적용일 재등록은 이력은 남기되 `affected`가 비고 스냅샷 ID도 비어 있음
  (`test_an_unchanged_value_records_history_without_recalculating_anything`).
- 갱신 1건당 모델별 `before`/`after` 스냅샷 1쌍, `delta_amount = after − before`, `delta_pct = amount / before`.
- `GET /api/v2/updates/{id}` 응답에 **라인 단위 증빙**(`line_changes: BomLineDelta[]`)이 추가되어,
  어느 라인이·얼마에서 얼마로·어떤 근거로 바뀌었는지 서버가 계산해 줍니다(프런트 재계산 없음, B-15).
  라인 델타 합 = 모델 델타 금액(테스트로 고정).
- 과거 시점 재현: `engine.cost_as_of(product_id, as_of)` — 그 날짜에 효력 있는 실적과 그 시점 학습 상태로 계산.

## 4. 계약 변경 (전부 **추가형**, 경로·오퍼레이션 불변)

| 변경 | 위치 | 비고 |
|---|---|---|
| `PriceEvidence`, `PriceKind`, `BomLineDelta` 추가 | `contracts/entities.py`, `enums.py` | 신규 스키마 3건 |
| `PriceQuote.evidence`, `BomLineCost.evidence`·`reason` | 동일 | 선택 필드(기본값 있음) |
| `BomLine.fixed_source`, `BomLineInput.fixed_source` | 동일 / `dto.py` | 고정 단가 출처(선택) |
| `SpecPriceRow.in_effect`·`age_days`·`stale` | `dto.py` | 적용 예정·오래된 가격 표시 |
| `UpdateDetailResponse.line_changes` | `dto.py` | 재계산 증빙 |
| `IssueCode.FIXED_SOURCE_REQUIRED`, `SIMILAR_NEEDS_APPROVAL` | `enums.py` | 새 사유 코드 2건 |

- OpenAPI 재생성: `python3 scripts/r2/export_openapi.py` → **23 paths / 25 operations 그대로**, 스키마 추가만
  (삭제·필수 필드 변경 0건). `r2/docs/openapi-r2-b01.json` 갱신.
- 기존 Gate A 요청 DTO의 필수 필드·의미는 바뀌지 않았습니다(프런트엔드는 새 필드를 무시해도 동작).
  단, 새 `IssueCode` 값 2건은 화면 라벨 매핑이 필요합니다(WO-R2-B01-0003 담당).

## 5. 검증 (실행 결과)

```bash
python3 -m pytest tests/r2 -q          # 72 passed
#   test_contracts.py 21 · test_api.py 21 (Gate A 기준선 유지)
#   test_pricing_policy.py 17 · test_pricing_evidence.py 6 · test_recalculation_scope.py 7 (Gate B 신규 30)
python3 scripts/r2/export_openapi.py   # 23 paths, 결정적
git diff --stat 20e96fc -- backend tests ':!tests/r2'   # 변경 0줄 (R1.x 동결 유지)
```

Gate A 기준선(`tests/r2/test_contracts.py`·`test_api.py` 42건)은 **한 줄도 수정하지 않고** 통과합니다.

## 6. Acting PO 판단이 필요한 남은 것

1. **A2 B-04 문구 보정**: “가장 늦은 유효시작일” 규칙에 “개정으로 대체된 행은 후속 개정이 효력을 가진
   시점부터 후보에서 빠진다”를 명시해야 합니다(소급 정정·미래 적용일 처리). 현 구현 동작이며,
   Gate A 문서는 이 경우를 규정하지 않았습니다.
2. **A2 §4 “미결 정책” 표 갱신**: 위 6건은 이제 “미결”이 아니라 집행 중입니다. A2 본문 개정은 PO 승인 +
   CHANGE_NOTICE 대상이라 이 브랜치에서 수정하지 않았습니다.
3. **합성 데이터 경계 확인**: 유사 사양 대체(0.25)는 `origin=sample` 부품에서만 동작합니다. 실DB(W-0001)
   전환 시 합성 부품을 계속 `sample`로 표기할지, 아니면 대체 기능을 완전히 끌지는 PO 결정 사항입니다.
4. **화면 라벨**: `fixed_source_required`·`similar_needs_approval` 두 사유 코드의 한국어 라벨 정의(0003).
   → **통합 완료(2026-12-15)**: `r2/frontend/src/lib/format.ts`의 `issueLabel`에
   `고정 단가 출처 필요`·`유사 사양 확인 필요`로 추가했고, 계약의 모든 `IssueCode`가 라벨을 가지는지
   `tests/r2/test_contracts.py::test_every_issue_code_has_a_korean_screen_label`이 검사합니다.
