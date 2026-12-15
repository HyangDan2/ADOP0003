# A1 — Schema & API Contract (R2 B0.1)

- Contract version: `ADOP0003-R2-B01-CONTRACT-1`
- Product version: `R2 B0.1` · wire prefix `/api/v2` · 내부 schema `r2.b0.1`
- 실행 형태: `r2/backend/core/contracts/` (Pydantic v2 entity/DTO) + `r2/docs/openapi-r2-b01.json` (OpenAPI 3.1)
- 계약 테스트: `tests/r2/test_contracts.py` (21건), `tests/r2/test_api.py` (21건)

## 1. 아키텍처

```
Part Database (부품·사양 정의·확정 단가 실적·가격 이력)
   → Adaptive Pricing Engine (부품별 가격 관계 학습: Price = f(사양 A, B, C…))
   → Product BOM (제품 모델 = 부품 + 사양 + 수량)
   → Material Cost Calculation (부품 재료비 = 단가 × 수량, 총재료비 = 합계)
   → Dashboard (KPI·차트·목록은 모두 위 계산 결과에서 파생)
```

엔진은 하나이고 부품별 학습 상태만 독립입니다(N개 부품 = N개 모델 상태). 사용자는 알고리즘·학습
전략·검증 설정을 고르지 않습니다.

## 2. 엔티티 (계약)

| 엔티티 | 의미 | 핵심 필드 · 불변식 |
|---|---|---|
| `SpecDefinition` | 부품별 동적 사양 열 정의 | `key`(slug) · `label`(한국어) · `value_type`(number/integer/text/category) · `unit` · `options`(category 전용) · `min/max`(수치 전용). category는 options 필수, 수치는 options 금지 |
| `Part` | 관리 부품 | `part_id`·`code`(`LED-0001`)·`category`·`spec_definitions`(1개 이상, key 유일)·`default_currency`·`default_price_unit`·`status`·`revision` |
| `PriceObservation` | 사양 1조합의 **확정** 단가 실적 1건 | `spec_values`·`unit_price>0`·`currency`·`price_unit`·`effective_from`·`source`·`recorded_at`·`revision_no`·`supersedes`·`superseded_by`·`state`(active/void). 개정은 새 행이며 1회차는 `supersedes` 없음, 2회차부터 필수 |
| `PricingModel` | 부품 1개의 가격 관계 (내부) | `feature_keys`·`coefficients`(feature_keys와 정확히 일치)·`intercept`·`metrics`(n_observations/rmse/mae/r2/baseline_rmse)·`trained_at`·`training_fingerprint` |
| `PriceQuote` | 사양 1조합에 대한 가격 응답 | `basis`(confirmed/estimated_model/estimated_similar/needs_review)·`unit_price`(needs_review면 **null**)·`source_observation_id`(confirmed 필수)·`model_id`(estimated_model 필수)·`issues`·`confidence` |
| `ProductModel` | 제품 모델 | `product_model_id`·`code`(`M-001`)·`name`·`currency`·`revision` |
| `BomLine` | 제품 모델의 부품 적용 | `part_id`·`spec_values`·`quantity>0`·`quantity_unit`·`price_mode`(auto/fixed). fixed는 `fixed_unit_price`+`fixed_currency` 필수, auto는 둘 다 금지 |
| `BomLineCost` | 라인 재료비 계산 결과 | `unit_price`·`price_basis`·`line_cost`·`issues`. needs_review는 가격·금액 null + issues 필수, 그 외 basis는 금액 필수 + issues 금지 |
| `MaterialCost` | 제품 모델 재료비 (파생) | `completeness`(complete/incomplete)·`total_material_cost`·`shares`. **incomplete는 total null**, **complete는 total = Σline_cost**(±0.01)이고 shares 합 = 1 |
| `CostSnapshot` | 갱신 전/후 스냅샷 | `trigger`·`completeness`·`total_material_cost`·`lines` |
| `UpdateEvent` | 갱신 이력 1건 | `kind`·`status`·`part_ids`·`affected`·`before/after_snapshot_ids`(affected와 1:1)·`restored_from` |
| `ProductCostDelta` | 영향 모델 변동 | `before_total`·`after_total`·`delta_amount`(= after−before)·`delta_pct`(= amount/before). before가 불완전이면 수치 변동 null |

대시보드 projection: `KpiSet` · `ProductCostBar` · `CostComposition`(분모 이름 `MATERIAL_COST_SUM`) ·
`PartChangeRow` · `AttentionRow` · `TrendPoint` · `DashboardSummary`.

## 3. API (23 paths / 26 operations)

| 화면 | Method · Path | 용도 |
|---|---|---|
| 공통 | `GET /api/v2/meta/health` | 상태·버전·데이터 규모 |
| 공통 | `GET /api/v2/meta` | 버전·4개 메뉴·capabilities·limits |
| Dashboard | `GET /api/v2/dashboard?model_id=` | KPI·제품별 총재료비·부품 비용 구성·가격 변동 상위·확인 필요·30일 실적 추이 |
| 부품 DB | `GET /api/v2/parts?q=&category=&sort=&limit=&offset=` | 검색·분류·페이징 |
| 부품 DB | `POST /api/v2/parts` | 부품(사양 스키마) 등록 |
| 부품 DB | `GET /api/v2/parts/{ref}` | 부품 상세 (ref = part_id 또는 code) |
| 부품 DB | `GET /api/v2/parts/{ref}/price-table` | 사양별 확정 단가표 |
| 부품 DB | `GET /api/v2/parts/{ref}/price-trend` | 가격 추이 + 모델 상태 |
| 부품 DB | `POST /api/v2/parts/{ref}/estimate` | 사양 입력 → 예상 가격(quote) |
| 부품 DB | `POST /api/v2/parts/{ref}/prices` | 신규/개정 단가 등록 (자동 학습·재계산) |
| 부품 DB | `POST /api/v2/prices/bulk` | 일괄 등록 (`dry_run` 지원) |
| 부품 DB | `POST /api/v2/prices/import` | Excel/CSV 가져오기 (열 자동 추론) |
| 부품 DB | `GET /api/v2/prices/export` | 부품 단가 Excel 내보내기 |
| 제품 모델 | `GET /api/v2/products` | 모델 목록 + 총재료비·상태 |
| 제품 모델 | `POST /api/v2/products` | 모델 생성(BOM 포함) |
| 제품 모델 | `GET /api/v2/products/{ref}` | 모델 상세 + 라인별 재료비 + 이전 상태 |
| 제품 모델 | `PUT /api/v2/products/{ref}/bom` | BOM 교체 (`revision` 낙관적 잠금) → 즉시 재계산 |
| 제품 모델 | `GET /api/v2/products/{ref}/export` | BOM·재료비 Excel |
| 갱신 | `POST /api/v2/pricing/refresh` | 가격 갱신 (대기 실적 반영 + 영향 모델 재계산) |
| 갱신 | `GET /api/v2/scenarios` · `POST /api/v2/scenarios/{id}/stage` · `DELETE /api/v2/scenarios/pending` | 샘플 신규 가격 실적 추가(대기) |
| 갱신 이력 | `GET /api/v2/updates` · `GET /api/v2/updates/{id}` | 이력 목록·상세(스냅샷) |
| 갱신 이력 | `POST /api/v2/updates/{id}/restore` | 이전 상태 복원 |

오류: `404 not_found` · `409 conflict`(stale revision, 복원 불가) · `422 validation_error`(사양/통화/단위 위반).

## 4. 계약이 막는 것 (테스트로 고정)

1. **부분 합계 위장 금지** — `MaterialCost(completeness=incomplete)`에 `total_material_cost`가 있으면 ValidationError.
2. **근거 없는 가격 금지** — `PriceQuote(needs_review)`에 `unit_price`가 있으면 ValidationError, issues 필수.
3. **확정/추정 혼동 금지** — confirmed는 관측 ID 필수, 추정은 관측 ID 금지.
4. **금액 산술 일관성** — complete total = Σline_cost, shares 합 = 1, delta = after − before, delta_pct = delta/before.
5. **통화·단위 무단 환산 금지** — 부품 기준 통화/단위와 다른 입력은 422, BOM 라인 통화 불일치는 해당 라인 `currency_mismatch`.
6. **사양 스키마 준수** — 미정의 key·필수 누락·범위 위반·category 이외 options는 422.
7. **사용자 통계 설정 없음** — 요청 DTO에 algorithm/CV/degree/learning rate 필드가 존재하지 않음(테스트로 필드 집합 확인).
8. **이력 불변** — 확정 실적은 삭제 대신 개정·취소(state=void), 갱신은 스냅샷과 1:1 대응.

## 5. 버전 정책

- 제품 버전(`R2 B0.1`)과 wire 호환 버전(`/api/v2`, `r2.b0.1`)을 분리 표기합니다.
- Gate A 동결 후 변경은 계약 문서 개정 + `CHANGE_NOTICE`로만 합니다(Gate B의 계약 확장은 Acting PO 판단).

## 6. 검증 (실행 결과)

| 항목 | 명령 | 결과 |
|---|---|---|
| 계약 불변식 | `python3 -m pytest tests/r2/test_contracts.py -q` | **21 passed** |
| 참조 API + AC 설계 | `python3 -m pytest tests/r2/test_api.py -q` | **21 passed** |
| OpenAPI export | `python3 scripts/r2/export_openapi.py` | 23 paths / 26 ops, 결정적 |
| 스키마-구현 정합 | `tests/r2/test_api.py::test_no_statistical_setting_is_required_anywhere` | PASS (export된 OpenAPI 파라미터 검사) |
