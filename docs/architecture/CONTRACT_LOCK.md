# Contract Lock — ADOP0003 (AMRE) R1.0 + R1.1 가산 리비전

- Declared: **2026-12-12 (KST)** · R1.1 가산 리비전: **2026-12-15 (KST)**
- Owner: PO (승인) · Pickle (계약 유지)
- Scope: WO-0001 (Data), WO-0002 (Regression), WO-0003 (Adaptive), WO-0004 (Frontend)
- Spec of record: [`API_SPEC.json`](API_SPEC.json) (OpenAPI 3.1.0, 57 operations / 45 paths)
- Change log: 이 문서 §7

R1.1은 R1.0 와이어 계약에 **옵셔널 필드와 enum 값만 더한 가산 리비전**입니다
(`ADOP0003-CO-0003` Gate A). 따라서 와이어 `contract_version`은 `R1.0` 그대로이고 리비전은
`CONTRACT_REVISION="R1.1"`·매니페스트 `contract_revision`·§7로만 표시합니다. R1.0 클라이언트와
저장 레코드는 새 필드를 `null`로만 보게 됩니다(`tests/contracts/test_r11_additions.py` §6).

## 1. 동결 선언

R1.0은 **네 영역이 동시에 개발을 시작할 수 있는 최소 계약**입니다. 아래 항목은 동결되었으며,
구현 편의를 이유로 바꿀 수 없습니다. 변경은 §6의 절차를 따릅니다.

| # | 동결 대상 | 정본 |
| --- | --- | --- |
| 1 | Entity 필드·타입·validator | `backend/core/contracts/entities.py` |
| 2 | Enum 값(와이어 문자열) | `backend/core/contracts/enums.py` |
| 3 | Request/Response DTO | `backend/core/contracts/dto.py` |
| 4 | Service Protocol 시그니처 | `backend/core/contracts/protocols.py` |
| 5 | Error code · HTTP mapping | `backend/core/contracts/errors.py` |
| 6 | 식별자 형식·파생 규칙 | `backend/core/contracts/ids.py` |
| 7 | 버전 상수 (R1.0 / 1.0.0 / v1 / 3.1.0 · R1.1 가산 리비전) | `backend/core/contracts/version.py` |
| 8 | REST 경로·operationId·에러 봉투 | `backend/api/routers/*`, `API_SPEC.json` |
| 9 | CSV/XLSX/JSON 교환 규칙 | `docs/architecture/DATA_FORMAT.md` |
| 10 | 공통 Synthetic Dataset | `samples/mock_fixtures/fixtures.json` |
| 11 | R1.1 가산 계약 형상 픽스처 | `samples/mock_fixtures/r11_fixtures.json` |

파일별 SHA-256과 전체 aggregate hash는 [`CONTRACT_MANIFEST.json`](CONTRACT_MANIFEST.json)에
기록됩니다. `python3 scripts/contract_manifest.py --check`가 현재 파일과 일치함을 검증합니다.

## 2. 동결된 공개 API (57 operations)

| 영역 | operations |
| --- | --- |
| meta | `meta_get`, `health_get` |
| projects | `projects_create`, `projects_list`, `projects_get`, `projects_get_detail`, `projects_update`, `projects_delete` |
| schema | `factors_create/list/update/delete`, `responses_create/list/update/delete` |
| design | `combinations_generate/query/get/update/bulk_update/delete`, `measurements_create/bulk_create/query/update/delete` |
| datasets | `dataset_import/export/validate`, `snapshots_create/list/get/restore` |
| regression | `models_fit/list/get/predict/batch_predict/evaluate/get_coefficients/get_feature_importance/serialize/deserialize`, `predictions_get/validate` |
| adaptive | `adaptive_request_update/update_history/job_status/train_candidate/compare_models/weight_delta/combination_impact/validate_candidate/promote_model/reject_model/rollback_model` |

모든 operationId는 고유하며 프론트 코드 생성의 키로 사용됩니다. 경로는 모두 `/api/v1` 아래에 있습니다.

## 3. 동결된 Protocol

`DataEngineProtocol` (31), `RegressionEngineProtocol` (12), `AdaptiveEngineProtocol` (12).
시그니처는 **동기(sync)** 이며, mock 엔진과 파라미터 이름·종류가 정확히 일치해야 합니다
(`tests/contracts/test_protocols.py`).

| Protocol | 대표 메서드 |
| --- | --- |
| DataEngine | `create_project`, `define_factor`, `define_response`, `generate_combinations`, `register_measurement(s)`, `import_dataset`, `export_dataset`, `validate_dataset`, `create_snapshot`, `restore_snapshot`, `query_*` |
| RegressionEngine | `fit_model`, `predict`, `batch_predict`, `evaluate_model`, `get_coefficients`, `get_feature_importance`, `validate_prediction`, `serialize_model`, `deserialize_model` |
| AdaptiveEngine | `request_update`, `train_candidate`, `compare_models`, `analyze_weight_delta`, `analyze_combination_impact`, `validate_candidate`, `promote_model`, `reject_model`, `rollback_model`, `get_update_history`, `get_job_status`, `get_active_model` |

## 4. 의미론적으로 동결된 규칙

1. **Provenance**: ACTUAL / PREDICTED / MISSING은 타입으로 분리. PREDICTED는 학습 입력이 될 수 없고,
   ACTUAL로 승격되지 않는다. PREDICTED에는 `model_version_id`가 필수다.
2. **안정 배합 ID**: `cmb_` + SHA-256(project_id + canonical factor_values)[:20].
   같은 설계 재생성 시 중복이 생기지 않는다.
3. **스냅샷 불변**: `DatasetSnapshot`은 frozen이며 `content_hash`가 payload를 증명한다.
4. **응답 제약**: `percentage_0_100`은 [0,100] 고정, `sum_100_group`은 group 합 100 검증,
   `bounded`는 min/max 필수.
5. **모델 상태**: CANDIDATE → VALIDATED → ACTIVE → ARCHIVED, ARCHIVED → ACTIVE(롤백)만 허용.
   REJECTED에서 ACTIVE로 직접 갈 수 없다.
6. **에러 봉투**: 모든 오류 응답은 `ErrorResponse` 하나의 형태.
7. **페이지**: 목록은 `{items,total,limit,offset}`. `limit` 상한은 엔드포인트별로 OpenAPI에 명시.
8. **식별자**: `<prefix>_<20 hex>` 정규식. 그 외 형식은 422.
9. **숫자·시각**: timestamp는 timezone-aware UTC ISO-8601. 결측은 `null`.
10. **필드 추가 금지**: `extra="forbid"` — 알 수 없는 필드는 422.
11. **모델 범위·특성 설정**(`ADOP0003-PO-GATE-A-CLARIFY-002` / `-REV01`): R1.0 지원
    알고리즘은 `ols`, `ridge`, `lasso` 정확히 세 가지이며 나머지 값은 422다. 다항항과
    교호작용은 알고리즘이 아니라 사용자 선택형 입력 특성이다 — `polynomial_degree` 기본값
    1(1차항), 2는 연속형 인자의 2차항 명시 선택, `include_interactions`는 독립 옵션.
    선택된 설정은 `ModelVersion.preprocessing_config`에 기록되고 학습·예측에 동일하게 적용된다.
12. **1차/2차 비교**: 동일한 미관측 배합 검증 분할·동일 오차 지표를 쓰고, 반복 측정은
    배합 ID(`combination_id`)로 묶어 학습/검증에 동시에 들어가지 않으며, 전처리는 학습
    분할에만 적합한다. 2차는 검증 오차를 줄였을 때만 채택하고, 아니면 1차 유지 사유를
    `ModelVersion.degree_comparison`(`DegreeComparison`)에 기록한다. 오차 임계값은 계약에서
    임의 확정하지 않는다.
13. **알고리즘 범위 (R1.1)**: 허용 값은 `ols`·`ridge`·`lasso`·`huber` 네 가지다(`huber`는
    같은 선형모형의 강건 추정 후보, WO-R11-0002). 트리 앙상블은 계약 밖이며 요청은 422다.
    계약이 값을 받아들이는 것과 실행 빌드가 그것을 구현했는지는 별개이며, 미구현이면 빌드가
    명시적 422로 거절한다(내부 오류 금지).
14. **갱신 전략 (R1.1)**: `full_retrain`이 기준·폴백이고 `incremental`·`windowed`·
    `challenger`에 `rls`·`forgetting_sgd`가 더해진다. 전략 파라미터는 `idempotency_key`(키 1개 →
    작업 1개), `forgetting_factor`(0,1], `window_size`(>=1), `learning_rate`(>0)로 요청과 작업에
    옵셔널로 실린다. 실행할 수 없는 전략·파라미터는 조용한 폴백 없이 명시적으로 거절한다.
15. **불확실성·진단 (R1.1)**: 모든 신규 필드는 `None` 기본값의 가산 필드다.
    - 예측구간(`prediction_interval_*`)은 **새 관측값**, 신뢰구간(`confidence_interval_*`)은
      **평균응답**의 구간이며 서로 환산하지 않는다. 응답별 dict는 `predicted_values` 키의
      부분집합이고, 하한≤상한, `interval_level`은 (0,1)이다.
    - `constraint_applied`는 응답별 제약 처리 식별자다(값 어휘는 엔진이 정한다).
    - `EvaluationMetrics`의 `adjusted_r2_macro`·`constraint_violation_rate`·`interval_coverage`와
      `ModelVersion.training_diagnostics`·`update_strategy`, `ModelCoefficients.raw_terms`는
      측정·산출하지 않았으면 `null`이며, 자리표시 숫자로 메우지 않는다.
16. **다항 차수 범위 (R1.1, Gate B §6 d)**: `polynomial_degree`는 스키마에서도 1 또는 2다.
    R1.0에서는 엔진이 3·4차를 422로 거절하면서 스키마는 1~4를 광고했으므로, R1.1은 스키마를 실제
    동작에 맞춘다(와이어 동작 불변: 3·4차는 R1.0에서도 422).

## 5. 계약 검증 (완료 증빙)

```
python3 -m pytest tests/contracts -q      → 212 passed  (R1.0 153 + R1.1 59)
cd frontend && npm run test               → 66 passed
cd frontend && npm run build              → tsc + vite build OK
python3 scripts/contract_manifest.py --check
```

| 테스트 묶음 | 검증 내용 |
| --- | --- |
| `test_entities.py` | 인자/응답/배합 형태, 제약, 안정 ID, 해시 |
| `test_measurement_provenance.py` | 세 provenance의 필수·금지 필드, discriminated union |
| `test_model_lifecycle.py` | 상태 전이, 스냅샷 frozen, UpdateJob 일관성 |
| `test_protocols.py` | 세 Protocol ↔ mock 시그니처 완전 일치, 라우터의 mock 직접 의존 금지 |
| `test_openapi.py` | 3.1.0, 57 operation, 고유 operationId, ErrorResponse 422, 외부 URL·$ref 금지, spec 최신성 |
| `test_fixtures.py` | 픽스처 엔티티 유효성, snapshot hash 재계산, PREDICTED 분리, 데이터 검증 clean |
| `test_api_contract.py` | 에러 봉투, provenance API, dataset round-trip, 모델/적응 흐름 |
| `test_model_scope.py` | 모델 범위 — 허용 알고리즘(DTO/enum/OpenAPI/프론트 미러), 비지원 4종 API 422, 1차 기본·2차 선택·교호작용 설정의 계약/모델 기록 반영과 예측 재현, 1차/2차 비교 기록 규칙, `impurity` 422 |
| `test_r11_additions.py` | R1.1 가산 리비전 — `huber`·`rls`/`forgetting_sgd` 계약 표면, 전략 파라미터 경계, 구간·제약·진단·raw term 형상과 불변식, R1.0 payload 하위호환(파싱 동일·신규 키는 `null`), OpenAPI 옵셔널 문서화, 3·4차 422 |
| `frontend/tests/contract.test.ts` | 프론트 enum ↔ OpenAPI enum 동등성, 외부 리소스 금지 |

## 6. 변경 절차 (break-glass 포함)

1. **제안**: 변경 사유·영향받는 operation/필드·마이그레이션을 `docs/collaboration/pickle/`에
   `REQUEST`로 등록한다.
2. **PO 승인**: 승인 없이는 계약 파일을 수정하지 않는다.
3. **구현**: additive면 R1.x, breaking이면 R2.0. `version.py` 상수를 함께 맞춘다 — 와이어 계약을
   깨지 않는 가산 리비전은 `CONTRACT_VERSION`(와이어 문자열)을 유지하고 `CONTRACT_REVISION`만 올린다
   (R1.1이 이 경우). 와이어 문자열을 올려야 하는 변경은 R1.0 클라이언트와 저장 레코드를 깨므로
   major로 다룬다.
4. **재동결**: `python3 scripts/export_openapi.py` → `python3 scripts/contract_manifest.py`.
5. **전파**: 네 에이전트에 `CHANGE_NOTICE` 발송, `docs/collaboration/PROTOCOL.md` §5에 따라 ACK.
6. **검증**: `bash scripts/verify.sh` 전체 통과 후 `beta`에 커밋.

금지: 계약 파일을 고치고 OpenAPI/manifest를 갱신하지 않는 것, 프론트 타입만 고치는 것,
mock 동작에 맞추어 계약을 바꾸는 것.

## 7. 변경 이력

| 버전 | 날짜 | 내용 | 승인 |
| --- | --- | --- | --- |
| R1.0 | 2026-12-12 | 최초 동결 — Entity/DTO/Protocol/OpenAPI/Fixture | PO |
| R1.0 | 2026-12-12 | Gate A 범위 교정 — `random_forest`·`gradient_boosting`을 R1.0 모델 범위에서 제외, 모델 기준을 WO-0002 R02(OLS/MLR, Ridge, Lasso)로 정렬 (`ADOP0003-PO-GATE-A-CLARIFY-001`) | Acting PO |
| R1.0 | 2026-12-13 | Gate A 모델 계약 최종 교정 — `AlgorithmName`을 `ols`·`ridge`·`lasso` 3값으로 축소하고 `elastic_net`·`polynomial` 입력을 422로 처리. 다항항(기본 1차·2차 선택)·교호작용을 `PreprocessingRequestInput`/`PreprocessingConfig`의 독립 입력 옵션으로 보존하고 모델 기록에 반영. `DegreeComparison`(동일 배합 그룹 분할·동일 지표·2차 개선 시에만 채택·유지 사유) 계약 추가. 픽스처 모델 `v2`를 지원 알고리즘(`ols`) + 명시적 2차항 설정으로 이전(데이터 무변경). (`ADOP0003-PO-GATE-A-CLARIFY-002` / `-REV01`) | Acting PO |
| **R1.1** | 2026-12-15 | R1.1 가산 리비전 동결(Gate A) — `AlgorithmName.huber`, `UpdateStrategy.rls`·`forgetting_sgd`, `UpdateRequest`/`UpdateJob`의 `idempotency_key`·`forgetting_factor`·`window_size`·`learning_rate`, `PredictionRecord`의 예측/신뢰구간·`interval_level`·`constraint_applied`, `EvaluationMetrics`의 `adjusted_r2_macro`·`constraint_violation_rate`·`interval_coverage`, `ModelVersion`의 `training_diagnostics`·`update_strategy`, `ModelCoefficients.raw_terms`. `polynomial_degree` 스키마 상한 4→2(§6 d). 와이어 `contract_version`은 R1.0 유지, `CONTRACT_REVISION`·매니페스트로 표기. 공유 형상 픽스처 `r11_fixtures.json` 신설, 생성기 타임스탬프 고정(재생성 바이트 동일). 프로토콜 시그니처 무변경. (`ADOP0003-CO-0003`, [Gate A 계약 diff](../collaboration/pickle/PICKLE-R11-GATE-A-CONTRACT-DIFF.md)) | Acting PO |

## 8. 알려진 mock 한계 (계약 아님)

`backend/api/mock/`은 계약 검증용 참조 구현이며 제품 품질이 아닙니다.

- 회귀는 표준화 최소제곱만 사용합니다(다항 차수·연속형 교호작용 지원). 모델 범위는
  OLS/다중선형회귀(`ols`), Ridge, Lasso, R1.1의 `huber` 네 가지이며 다른 알고리즘 입력은 422입니다
  (`ADOP0003-PO-GATE-A-CLARIFY-002` / `-REV01`, `ADOP0003-CO-0003`). mock은 `huber`를 별도로
  추정하지 않고 받은 값을 그대로 기록만 합니다 — 강건 추정 구현은 WO-R11-0002 소관입니다.
- mock은 R1.1 구간·`constraint_applied`·`raw_terms`·`training_diagnostics`를 산출하지 않습니다
  (모두 `null`). 형상은 `samples/mock_fixtures/r11_fixtures.json`(생성 규칙 명시, `synthetic: true`)로
  고정하고, 실제 수치 산출은 WO-R11-0002 통합 엔진이 합니다.
- mock은 사용자가 선택한 차수를 그대로 기록하고 1차/2차 비교 수치를 산출하지 않습니다
  (`degree_comparison`은 `null`). 비교·채택 규칙의 실제 수치 산출은 통합 엔진(Gate B)이
  동일 배합 그룹 분할로 수행합니다.
- 업데이트 작업은 동기 실행입니다(WO-0003는 워커 큐로 대체 가능).
- 저장소는 메모리이며 재시작 시 픽스처로 초기화됩니다.
- `sum_100_group` 검증은 ACTUAL 전체가 있는 경우에만 합을 판정합니다.
- Feature importance의 `impurity`는 트리 모델 전용 중요도이므로 R1.0(선형 모델)에서는 422를
  반환합니다.

이 한계들은 계약 위반이 아니며, WO-0001~0003의 실제 구현이 대체합니다.
