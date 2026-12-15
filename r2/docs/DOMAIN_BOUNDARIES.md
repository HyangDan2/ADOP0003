# A2 — Spec / Unit-price / BOM 경계 정의 (R2 B0.1)

이 문서는 "무엇이 원천 데이터이고 무엇이 파생 계산인지", 그리고 통화·단위·시점 규칙을 고정합니다.
Gate B 구현은 이 경계를 바꾸지 않고 내부만 채웁니다. 계약 불변식은 `tests/r2/test_contracts.py`로
고정되어 있습니다.

## 1. 여섯 객체의 경계

| 객체 | 원천/파생 | 정의 | **아닌 것** |
|---|---|---|---|
| Spec (사양) | 원천 (부품 스키마 + BOM 지정값) | 부품별로 자유롭게 정의되는 속성 열과 그 값 | 가격, 배합비, 실험 인자(DOE factor) |
| Price observation (단가 실적) | 원천 | (부품, 사양 1조합)에 대해 특정 시점부터 유효한 **확정** 단가 1건 | 예측값, 견적, 평균 |
| Price quote (가격 응답) | 파생 | 사양 입력에 대한 가격 + 근거(basis) + 표본 수 | 저장되는 실적 (저장 금지) |
| BOM line | 원천 (제품 모델의 구성) | 제품 모델이 쓰는 (부품, 사양, 수량, 단위) | 통계 모델, 가격 |
| Material cost (재료비) | 파생 | Σ(단가 × 수량) + 라인별 근거 + 완전성 | 저장되는 원장 (스냅샷으로만 보존) |
| Pricing model | 파생 (내부) | 부품별 `Price = f(사양…)` 계수·지표 | 사용자에게 노출되는 설정 |

원칙: **BOM(제품 구성)과 통계 모델은 서로 다른 엔티티**입니다. BOM 라인은 모델을 참조하지 않고,
가격은 라인에서 그때그때 quote로 해석됩니다.

## 2. 경계 규칙 (계약으로 강제)

| # | 규칙 | 강제 위치 |
|---|---|---|
| B-01 | 사양 스키마는 **데이터**다. 카테고리(LED/PCB/…)별 사양 이름·타입·단위·범위는 `SpecDefinition`으로만 존재하고 제품 코드에 하드코딩하지 않는다 | `Part.spec_definitions` + `mock/generator.py`(데이터만 생성) |
| B-02 | 사양 값 정규화: 수치는 소수 6자리로 정규화해 `100`과 `100.0`을 같은 조합으로 본다. fingerprint = sha256(canonical JSON) | `service/pricing.canonical_spec` / `spec_fingerprint` |
| B-03 | 단가 실적의 키는 (부품, 사양 조합, 유효시작일)이다. 같은 사양의 새 가격은 **개정**이며 이전 행은 `superseded_by`로 연결되고 삭제되지 않는다 | `PriceObservation.revision_no/supersedes` |
| B-04 | 유효 가격 선택: `effective_from ≤ 기준일` 중 **가장 늦은 유효시작일** (동률이면 `recorded_at`, `revision_no` 순). 미래 유효일 가격은 그 날짜 이전 계산에 쓰지 않는다 | `pricing.latest_active_observation` |
| B-05 | 가격은 항상 양수다. 0·음수·비유한값은 계약 위반 | `PriceObservation.unit_price > 0` |
| B-06 | 취소는 삭제가 아니라 `state=void`다. 이력은 재현 가능해야 한다(AC-09) | `ObservationState` |
| B-07 | 통화는 부품의 기준 통화(ISO 4217, 3자)와 같아야 한다. 다르면 **환산하지 않고** 거부(422)하며, BOM 라인에서는 그 라인만 `currency_mismatch`로 막힌다 | `pricing.validate` / `costing` |
| B-08 | 단위도 환산하지 않는다. BOM 수량 단위 = 부품 단가 단위여야 하며 다르면 `unit_mismatch` | `costing.compute_material_cost` |
| B-09 | 가격 결정 우선순위: ① 동일 사양 유효 확정가 ② 부품 학습 모델 예측 ③ 검증된 단순 대체(근거리 유사 사양) ④ **확인 필요(가격 없음)**. BOM에 고정 입력한 계약 단가는 그 라인에서만 ①보다 우선한다 | `pricing.make_quote`, `costing` |
| B-10 | 예측은 근거 범위를 벗어나면 만들지 않는다: 학습 표본 6건 미만, 사양이 관측 범위 밖, 예측값이 관측 가격대의 0.2~5배를 벗어남 → `needs_review`(가격 null) | `pricing.train_pricer` / `predict` |
| B-11 | 부품별 학습은 독립이다. 한 부품의 실적 추가가 다른 부품의 모델·계수를 바꾸지 않는다 | `engine._retrain([part_id])` |
| B-12 | 라인 재료비 = 단가 × 수량, 총재료비 = Σ라인. **한 라인이라도 가격이 없으면 총재료비는 null**(부분 합계 금지) | `MaterialCost` 불변식 |
| B-13 | 가격 변경 시 관련 모델만 재계산한다: 그 부품을 BOM에 가진 모델만 대상이며, 계산 결과가 동일하면 이력에 영향 모델로 넣지 않는다 | `engine._recalculate`, `_cost_changed` |
| B-14 | 실측과 추정을 분리 표기한다: 라인마다 `price_basis` + `source_observation_id`(확정) / `model_id`(추정)를 남긴다 | `BomLineCost`, `PriceQuote` |
| B-15 | 화면과 백엔드에 같은 계산을 중복 구현하지 않는다. 프런트는 받은 숫자를 표시만 한다 | `r2/frontend/src`(합계·단가 계산 코드 없음) |

## 3. Cost Ratio — 계산하지 않는 것

- 이 제품은 **재료비(총액)**와 **BOM 내 부품 비용 구성비**까지만 제공합니다.
  구성비의 분모는 그 모델의 재료비 합계이며 계약 필드 `share_denominator = "MATERIAL_COST_SUM"`으로 명시됩니다.
- 매출 대비 재료비율, 목표 원가율, `SUM_100_GROUP`식 100 합계 강제는 **이번 범위에서 산출하지 않습니다**.
  분모(매출·표준원가·판가 등)가 정의되지 않았기 때문입니다(CO-0005 §0).
- 따라서 대시보드/상세의 비율은 "이 모델 재료비 안에서의 비중"으로만 읽혀야 하며, UI도 그렇게 표기합니다.

## 4. 이번 단계에서 결정하지 않은 정책 (Gate B/C에서 PO 판단 필요)

| 항목 | 현재 계약 동작 | 필요한 결정 |
|---|---|---|
| 통화 환산 | 금지(불일치 시 계산 차단) | 환율 소스·기준일·반영 규칙 |
| 단위 환산 | 금지(불일치 시 차단) | M2↔EA 같은 환산 허용 여부와 기준 |
| 가격 유효기간 | `effective_from`부터 무기한 | 유효기간 만료(`effective_to`) 도입 여부 |
| 고정 단가(BOM fixed) 승인 | 작성자 입력값 그대로 | 승인·만료 정책 |
| 가격 재사용 범위 | 부품 단위 | 동일 사양을 여러 부품이 공유하는 "공통 부품" 모델 도입 여부 |
| 유사 사양 대체 임계 | 상대거리 0.25 | 업무 허용 오차 |

이 항목들은 계약을 깨지 않고 확장 가능하도록 필드를 비워 두었습니다(예: `effective_to`는 아직 없음).

## 5. 참조 구현에서의 적용 확인

- `tests/r2/test_api.py::test_price_in_a_foreign_currency_is_refused_not_converted` — 통화 무단 환산 금지.
- `tests/r2/test_api.py::test_incomplete_model_has_no_total_until_evidence_exists` — 부분 합계 금지.
- `tests/r2/test_api.py::test_registering_the_missing_price_completes_the_model` — 근거 추가 시 완성.
- `tests/r2/test_api.py::test_shared_part_update_recalculates_only_related_models` — 파급/불변 경계.
- `tests/r2/test_contracts.py` 21건 — 엔티티 수준 불변식.
