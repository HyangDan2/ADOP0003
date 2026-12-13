# WO-0004 — 45 paths / 57 operations 화면·훅 매핑표

계약 정본: `docs/architecture/API_SPEC.json` (OpenAPI 3.1.0). 클라이언트: `frontend/src/api/client.ts`. 아래 표의 operationId는 계약 그대로이며, `typed client` 표기는 화면에서 호출하지 않지만 타입 클라이언트가 계약 완전성을 위해 제공하는 경로입니다.

- paths: 45
- operations: 57

## meta

| Method | Path | operationId | Client | 화면 / 훅 | 사용 |
| --- | --- | --- | --- | --- | --- |
| GET | `/api/v1/meta` | `meta_get` | `api.meta()` | 앱 셸 · 개요 | 계약 버전 배지, 서버 시간, 폐쇄망 플래그 |

## projects

| Method | Path | operationId | Client | 화면 / 훅 | 사용 |
| --- | --- | --- | --- | --- | --- |
| GET | `/api/v1/projects` | `projects_list` | `api.projects.list()` | 전역(ProjectContext) | 프로젝트 전환기 |
| POST | `/api/v1/projects` | `projects_create` | `api.projects.create()` | 온보딩 · 이력·설정 | 빈 프로젝트/샘플 프로젝트 생성 |
| DELETE | `/api/v1/projects/{project_id}` | `projects_delete` | `api.projects.remove()` | 이력·설정 | 프로젝트 삭제(확인 필수) |
| GET | `/api/v1/projects/{project_id}` | `projects_get` | `api.projects.get()` | typed client | 단건 조회 — 화면 미사용 |
| PATCH | `/api/v1/projects/{project_id}` | `projects_update` | `api.projects.update()` | 이력·설정 | 이름 변경, 보관 |
| GET | `/api/v1/projects/{project_id}/detail` | `projects_get_detail` | `api.projects.detail()` | 전역(ProjectContext) | 인자·응답·카운트 기준 데이터 |

## factors

| Method | Path | operationId | Client | 화면 / 훅 | 사용 |
| --- | --- | --- | --- | --- | --- |
| DELETE | `/api/v1/factors/{factor_id}` | `factors_delete` | `api.factors.remove()` | 인자·응답 | 인자 삭제(409 안내) |
| PATCH | `/api/v1/factors/{factor_id}` | `factors_update` | `api.factors.update()` | 인자·응답 | 인자 수정 |
| GET | `/api/v1/projects/{project_id}/factors` | `factors_list` | `api.factors.list()` | 전역(ProjectContext) | 상세 응답에 포함 |
| POST | `/api/v1/projects/{project_id}/factors` | `factors_create` | `api.factors.create()` | 인자·응답 | 인자 추가 |

## responses

| Method | Path | operationId | Client | 화면 / 훅 | 사용 |
| --- | --- | --- | --- | --- | --- |
| GET | `/api/v1/projects/{project_id}/responses` | `responses_list` | `api.responses.list()` | 전역(ProjectContext) | 상세 응답에 포함 |
| POST | `/api/v1/projects/{project_id}/responses` | `responses_create` | `api.responses.create()` | 인자·응답 | 응답 추가 |
| DELETE | `/api/v1/responses/{response_id}` | `responses_delete` | `api.responses.remove()` | 인자·응답 | 응답 삭제(409 안내) |
| PATCH | `/api/v1/responses/{response_id}` | `responses_update` | `api.responses.update()` | 인자·응답 | 응답 수정 |

## combinations

| Method | Path | operationId | Client | 화면 / 훅 | 사용 |
| --- | --- | --- | --- | --- | --- |
| POST | `/api/v1/combinations/bulk-update` | `combinations_bulk_update` | `api.combinations.bulkUpdate()` | 워크시트 · 인자·응답(규칙) | 선택 행 제외/포함 |
| DELETE | `/api/v1/combinations/{combination_id}` | `combinations_delete` | `api.combinations.remove()` | typed client | 정리용 — 화면 미사용 |
| GET | `/api/v1/combinations/{combination_id}` | `combinations_get` | `api.combinations.get()` | typed client | 단건 — 화면 미사용 |
| PATCH | `/api/v1/combinations/{combination_id}` | `combinations_update` | `api.combinations.update()` | typed client | 단건 제외 — 화면은 bulk 사용 |
| GET | `/api/v1/projects/{project_id}/combinations` | `combinations_query` | `api.combinations.query()` | 워크시트 · 개요 · 적응 · 영향 · 제외 규칙 | 페이지/필터 조회 |
| POST | `/api/v1/projects/{project_id}/combinations/generate` | `combinations_generate` | `api.combinations.generate()` | 인자·응답 · 샘플 프로젝트 | 전체 요인 설계/샘플링 |

## measurements

| Method | Path | operationId | Client | 화면 / 훅 | 사용 |
| --- | --- | --- | --- | --- | --- |
| POST | `/api/v1/combinations/{combination_id}/measurements` | `measurements_create` | `api.measurements.create()` | 워크시트 · 적응 갱신 | 셀 편집, 신규 실측 등록 |
| DELETE | `/api/v1/measurements/{measurement_id}` | `measurements_delete` | `api.measurements.delete()` | typed client | 삭제 — 화면 미사용 |
| PATCH | `/api/v1/measurements/{measurement_id}` | `measurements_update` | `api.measurements.update()` | 워크시트 | 실측 셀 수정 |
| GET | `/api/v1/projects/{project_id}/measurements` | `measurements_query` | `api.measurements.query()` | 워크시트 · 개요 · 모델 · 영향 | provenance별 조회 |
| POST | `/api/v1/projects/{project_id}/measurements/bulk` | `measurements_bulk_create` | `api.measurements.bulkCreate()` | 워크시트 · 샘플 프로젝트 | 예측값/샘플 실측 일괄 저장 |

## dataset

| Method | Path | operationId | Client | 화면 / 훅 | 사용 |
| --- | --- | --- | --- | --- | --- |
| POST | `/api/v1/projects/{project_id}/dataset/export` | `dataset_export` | `api.datasets.export()` | 워크시트 | CSV/XLSX 내보내기 |
| POST | `/api/v1/projects/{project_id}/dataset/import` | `dataset_import` | `api.datasets.import()` | 워크시트 | CSV/XLSX/JSON 가져오기(dry_run 포함) |
| GET | `/api/v1/projects/{project_id}/dataset/validate` | `dataset_validate` | `api.datasets.validate()` | 개요 · 워크시트 · 적응 갱신 | 커버리지/이슈, 승격 게이트 |

## snapshots

| Method | Path | operationId | Client | 화면 / 훅 | 사용 |
| --- | --- | --- | --- | --- | --- |
| GET | `/api/v1/projects/{project_id}/snapshots` | `snapshots_list` | `api.snapshots.list()` | 이력·설정 | 스냅샷 이력 |
| POST | `/api/v1/projects/{project_id}/snapshots` | `snapshots_create` | `api.snapshots.create()` | 이력·설정 · 샘플 프로젝트 | 스냅샷 생성 |
| GET | `/api/v1/snapshots/{snapshot_id}` | `snapshots_get` | `api.snapshots.get()` | typed client | 단건 — 화면 미사용 |
| POST | `/api/v1/snapshots/{snapshot_id}/restore` | `snapshots_restore` | `api.snapshots.restore()` | 이력·설정 | dry-run 후 복원 |

## models

| Method | Path | operationId | Client | 화면 / 훅 | 사용 |
| --- | --- | --- | --- | --- | --- |
| POST | `/api/v1/models/deserialize` | `models_deserialize` | `api.models.deserialize()` | typed client | 아티팩트 반입 — UI 미제공 |
| GET | `/api/v1/models/{model_version_id}` | `models_get` | `api.models.get()` | typed client | 단건 — 목록 응답으로 충분 |
| GET | `/api/v1/models/{model_version_id}/coefficients` | `models_get_coefficients` | `api.models.coefficients()` | 모델 스튜디오 · 이력 | 계수 표, weight evolution |
| POST | `/api/v1/models/{model_version_id}/evaluate` | `models_evaluate` | `api.models.evaluate()` | 모델 스튜디오 | 선택 모델 재평가 |
| GET | `/api/v1/models/{model_version_id}/feature-importance` | `models_get_feature_importance` | `api.models.featureImportance()` | 모델 스튜디오 | 특성 중요도 차트 |
| POST | `/api/v1/models/{model_version_id}/predict` | `models_predict` | `api.models.predict()` | typed client | 단일 조회 예측 — 화면은 batch 사용 |
| POST | `/api/v1/models/{model_version_id}/predict/batch` | `models_batch_predict` | `api.models.batchPredict()` | 워크시트 · 모델 · 영향 · 적응 | 미측정 예측, 산점도, Before/After, 영향 조합 |
| POST | `/api/v1/models/{model_version_id}/serialize` | `models_serialize` | `api.models.serialize()` | 이력·설정 | 모델 아티팩트 JSON 내보내기 |
| GET | `/api/v1/projects/{project_id}/models` | `models_list` | `api.models.list()` | 모델 스튜디오 · 적응 · 이력 · 영향 | 모델 레지스트리 |
| POST | `/api/v1/projects/{project_id}/models/fit` | `models_fit` | `api.models.fit()` | 모델 스튜디오 | 학습, 1차/2차 비교 |

## predictions

| Method | Path | operationId | Client | 화면 / 훅 | 사용 |
| --- | --- | --- | --- | --- | --- |
| GET | `/api/v1/predictions/{prediction_id}` | `predictions_get` | `api.predictions.get()` | typed client | 단건 — UI 미사용 |
| POST | `/api/v1/predictions/{prediction_id}/validate` | `predictions_validate` | `api.predictions.validate()` | typed client | 단건 검증 — batch에 포함 |

## adaptive

| Method | Path | operationId | Client | 화면 / 훅 | 사용 |
| --- | --- | --- | --- | --- | --- |
| POST | `/api/v1/models/compare` | `adaptive_compare_models` | `api.models.compare()` | 적응 갱신 · 모델 스튜디오 | 후보 vs 운영 비교 |
| GET | `/api/v1/models/{model_version_id}/combination-impact` | `adaptive_combination_impact` | `api.models.impact()` | 모델 스튜디오 | 인자별 영향도 |
| POST | `/api/v1/models/{model_version_id}/promote` | `adaptive_promote_model` | `api.models.promote()` | 적응 갱신 | 승인 |
| POST | `/api/v1/models/{model_version_id}/reject` | `adaptive_reject_model` | `api.models.reject()` | 적응 갱신 | 반려 |
| POST | `/api/v1/models/{model_version_id}/validate` | `adaptive_validate_candidate` | `api.models.validateCandidate()` | 적응 갱신 | 승인 전 VALIDATED |
| GET | `/api/v1/models/{model_version_id}/weight-delta` | `adaptive_weight_delta` | `api.models.weightDelta()` | 적응 갱신 | 가중치 변화 차트 |
| POST | `/api/v1/projects/{project_id}/models/rollback` | `adaptive_rollback_model` | `api.models.rollback()` | 적응 갱신 · 이력 | 롤백/모델 복원 |
| GET | `/api/v1/projects/{project_id}/update-jobs` | `adaptive_update_history` | `api.jobs.list()` | 적응 갱신 · 이력 | 작업 이력 |
| POST | `/api/v1/projects/{project_id}/update-jobs` | `adaptive_request_update` | `api.jobs.request()` | 적응 갱신 | 갱신 요청 |
| GET | `/api/v1/update-jobs/{job_id}` | `adaptive_job_status` | `api.jobs.status()` | 적응 갱신 | RUNNING 폴링 |
| POST | `/api/v1/update-jobs/{job_id}/train` | `adaptive_train_candidate` | `api.jobs.train()` | 적응 갱신 | 후보 학습 실행 |

## 화면별 요약

| 화면 | 주요 operation |
| --- | --- |
| 개요 (U01) | `projects_get_detail`, `combinations_query`, `measurements_query`, `dataset_validate`, `models_list`, `meta_get` |
| 인자·응답 (U02) | `factors_*`, `responses_*`, `combinations_generate`, `combinations_bulk_update`, `combinations_query` |
| 배합 워크시트 (U03) | `combinations_query`, `measurements_*`, `combinations_bulk_update`, `dataset_import/export/validate`, `models_batch_predict` |
| 모델 스튜디오 (U04) | `models_fit`, `models_list`, `models_evaluate`, `models_get_coefficients`, `models_get_feature_importance`, `models_batch_predict`, `adaptive_combination_impact`, `adaptive_compare_models` |
| 적응 갱신 (U05) | `adaptive_request_update`, `adaptive_job_status`, `adaptive_train_candidate`, `adaptive_compare_models`, `adaptive_weight_delta`, `adaptive_validate_candidate`, `adaptive_promote_model`, `adaptive_reject_model`, `adaptive_rollback_model`, `measurements_create` |
| 영향 분석 (U06) | `models_batch_predict`, `models_list`, `combinations_query`, `measurements_query` |
| 이력·설정 (U07) | `snapshots_*`, `models_list`, `models_get_coefficients`, `models_serialize`, `adaptive_update_history`, `projects_update/delete`, `health_get` |
| 튜토리얼 (U08) | `projects_create`, `factors_create`, `responses_create`, `combinations_generate`, `measurements_bulk_create`, `snapshots_create` |
