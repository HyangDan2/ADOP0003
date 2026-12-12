# Contract Lock — ADOP0003 (AMRE) R1.0

- Declared: **2026-12-12 (KST)**
- Owner: PO (승인) · Pickle (계약 유지)
- Scope: WO-0001 (Data), WO-0002 (Regression), WO-0003 (Adaptive), WO-0004 (Frontend)
- Spec of record: [`API_SPEC.json`](API_SPEC.json) (OpenAPI 3.1.0, 57 operations / 45 paths)
- Change log: 이 문서 §7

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
| 7 | 버전 상수 (R1.0 / 1.0.0 / v1 / 3.1.0) | `backend/core/contracts/version.py` |
| 8 | REST 경로·operationId·에러 봉투 | `backend/api/routers/*`, `API_SPEC.json` |
| 9 | CSV/XLSX/JSON 교환 규칙 | `docs/architecture/DATA_FORMAT.md` |
| 10 | 공통 Synthetic Dataset | `samples/mock_fixtures/fixtures.json` |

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

## 5. 계약 검증 (완료 증빙)

```
python3 -m pytest tests/contracts -q      → 136 passed
cd frontend && npm run test               → 7 passed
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
| `test_model_scope.py` | R1.0 모델 범위 — 트리 앙상블 미포함(DTO/enum/OpenAPI/프론트 미러/API 422), `impurity` 422 |
| `frontend/tests/contract.test.ts` | 프론트 enum ↔ OpenAPI enum 동등성, 외부 리소스 금지 |

## 6. 변경 절차 (break-glass 포함)

1. **제안**: 변경 사유·영향받는 operation/필드·마이그레이션을 `docs/collaboration/pickle/`에
   `REQUEST`로 등록한다.
2. **PO 승인**: 승인 없이는 계약 파일을 수정하지 않는다.
3. **구현**: additive면 R1.x, breaking이면 R2.0. `version.py` 상수를 함께 올린다.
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

## 8. 알려진 mock 한계 (계약 아님)

`backend/api/mock/`은 계약 검증용 참조 구현이며 제품 품질이 아닙니다.

- 회귀는 표준화 최소제곱(다항 차수 지원)만 사용합니다. R1.0 모델 범위는 OLS/다중선형회귀(`ols`),
  Ridge, Lasso이며 트리 앙상블(`random_forest`/`gradient_boosting`)은 계약에 포함되지 않습니다
  (`ADOP0003-PO-GATE-A-CLARIFY-001`).
- 업데이트 작업은 동기 실행입니다(WO-0003는 워커 큐로 대체 가능).
- 저장소는 메모리이며 재시작 시 픽스처로 초기화됩니다.
- `sum_100_group` 검증은 ACTUAL 전체가 있는 경우에만 합을 판정합니다.
- Feature importance의 `impurity`는 트리 모델 전용 중요도이므로 R1.0(선형 모델)에서는 422를
  반환합니다.

이 한계들은 계약 위반이 아니며, WO-0001~0003의 실제 구현이 대체합니다.
