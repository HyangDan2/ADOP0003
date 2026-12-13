# ADOP0003 — Gate B 통합·검증 보고 (Phase 1 · mock 교체 · Beta)

- Message ID: PICKLE-CHANGE_NOTICE-20261213-002
- Timestamp (UTC): 2026-12-13T13:55:00Z
- From: Pickle (Lead Engineer)
- To: 초설이 (Acting PO); cc Muse (참조)
- Type: CHANGE_NOTICE
- Reference ID: ADOP0003-PO-GATE-A-PASS-PHASE1-GO-001, ADOP0003-CO-0001, PICKLE-ACK-20261213-002
- Target SHA: `beta@20e96fc8af5ed12cb0ef2cddc75813f50e07d953` (Step 1)
- Status: **Phase 1 통합 완료 / mock 제품 경로 교체 완료 / 자체 검증 PASS / Gate B 판정은 PO 몫 (Gate C·D, Release 미승인)**

## 1. 요약

Gate A PASS 지시(§2-1~3)에 따라 WO-0001~0004의 4개 feature 브랜치를 `beta`에 통합하고, 제품 실행 경로
(`create_app()`)에서 참조 mock 엔진을 실 엔진으로 교체했다. 폐쇄망·합성 데이터만 사용했고, 동결 계약
(`backend/core/contracts/`, `CONTRACT_LOCK.md`, `API_SPEC.json`, `CONTRACT_MANIFEST.json`,
`frontend/src/api/types.ts`, `docs/collaboration/po/`, `docs/collaboration/muse/`, `PROTOCOL.md`)은
한 줄도 수정하지 않았다. `main` 병합·태그·Release는 하지 않았다.

| 항목 | 결과 |
| --- | --- |
| 브랜치 통합 | 4/4 clean merge (충돌 0, `types.ts` 무변경) |
| mock → 실 엔진 교체 | 완료 (`SqliteDataEngine` + `RegressionEngine` + `AdaptiveLearningEngine`) |
| 계약 테스트 | 153 passed (참조 mock + 공통 픽스처, 테스트 본문 무변경) |
| 모듈·통합 테스트 | 405 passed (data 176 · regression 80 · adaptive 135 · **integration 14**) |
| 전체 백엔드 | 558 passed |
| 매니페스트 | `manifest OK (12 files, 39727bd6c7390f6a…)` |
| `scripts/verify.sh` | `ALL CONTRACT CHECKS PASSED` |
| 프론트 | 66 tests passed · `tsc --noEmit` + vite build OK |
| 헤드리스 UI | 7개 화면 · 콘솔/페이지 오류 **0** · 실패 API 요청 **0** |
| 미실행 | Muse 독립 QA, Gate C/D, UAT, Release, 다중 프로세스, 대용량 성능 (§8) |

## 2. 브랜치 통합 (지시 §2-1)

`beta@206c136`에서 순서대로 병합했고 충돌은 없었다. 4개 브랜치의 변경 파일 집합이 겹치지 않았다
(각 모듈 `__init__.py`, `tests/modules/<module>/`, `frontend/`).

| 브랜치 | 브랜치 HEAD | 병합 커밋 |
| --- | --- | --- |
| `feat/wo-0001-data` | `4653f37` | `533361c` |
| `feat/wo-0002-regression` | `e17ed3c` | `a0013d4` |
| `feat/wo-0003-adaptive` | `88bc42c` | `b001a6e` |
| `feat/wo-0004-workbench` | `87b60dc` | `7249935` |
| **Step 1 (통합 코드 + 실 엔진 + E2E)** | — | **`20e96fc`** |

`git diff --stat 206c136..20e96fc`: 89 files changed, 27,399 insertions(+), 46 deletions(-)
(그중 통합 레이어 직접 변경은 14 files / +1,530 / −43 — §7).

## 3. mock → 실 엔진 교체 (지시 §2-2)

### 3.1 배선 구조

```
backend/api/main.py        create_app(seed=None, *, engine_factory=None)
                            └─ 기본: backend/api/engines.py:create_engine_bundle(seed)
                                 ├─ SqliteDataEngine(AMRE_DATA_DB)
                                 ├─ RegressionEngine(data, repository=JsonModelRepository,
                                 │                   snapshot_reader=data.get_snapshot_payload,
                                 │                   artifact_dir=AMRE_ARTIFACT_DIR)
                                 ├─ AdaptiveLearningEngine(data, regression, state_path=AMRE_ADAPTIVE_STATE,
                                 │                         policy=PromotionPolicy[.from_file])
                                 └─ EngineHooks(model_scope, factor_referenced,
                                                response_referenced, active_model)
                            └─ 라우터는 backend/api/deps.py의 Protocol 타입만 본다(변경 없음)
```

- **EngineHooks**: `model_scope`(PREDICTED 측정값의 모델 존재·프로젝트 일치·예측 응답 확인),
  `factor_referenced`/`response_referenced`(모델이 참조하는 인자·응답 삭제 차단),
  `active_model`(`ProjectSummary`/`ProjectDetail.active_model_version_id`).
  `active_model`은 WO-0003 상태 파일의 포인터를 **재진입 없이** 읽는다(WO-0001이 읽기 트랜잭션 안에서
  훅을 호출하므로 `adaptive.get_active_model()`을 부르면 같은 연결에 `BEGIN`이 중복돼 실패한다 —
  통합 중 발견해 우회한 지점).
- **모델 레지스트리**: `backend/api/model_registry.py`의 `JsonModelRepository`(temp→fsync→`os.replace`,
  손상 문서는 `.corrupt-<ts>`로 격리). WO-0002 `InMemoryModelRepository`는 프로세스 로컬이라
  재시작하면 승격된 모델을 잃는다(WO-0003 기술문서 §13-2). 지속 저장소를 주입해 재시작 후에도
  `GET /models/{id}`, 활성 모델, 작업 이력이 유지됨을 E2E로 확인했다.
  - 통합 중 결함 1건 발견·수정: 이 클래스가 `__len__`을 제공해 **빈 레지스트리가 falsy**가 되었고,
    `RegressionEngine.__init__`의 `repository or InMemoryModelRepository()`가 조용히 인메모리로
    대체했다. 재시작 테스트가 잡았고, `__bool__`(항상 True)로 고친 뒤 배선 가드(`is not registry`면
    RuntimeError)를 추가했다.
- **lifecycle 오버레이**(`backend/api/lifecycle.py`): WO-0002는 모델을 항상 `CANDIDATE`로 돌려주고
  상태 setter가 없다(동결 계약). `GET /models/{id}`, `GET /projects/{id}/models?status=`가 WO-0003의
  권위 상태·승격 결정을 덮어 반환한다. 이걸 빼면 승격한 모델이 UI에 영원히 후보로 보인다.
  `GET /projects/{id}/detail`의 활성 모델도 같은 방식(포인터)으로 읽는다.
- **시드**: `create_app(seed=True)`(기본, `AMRE_SEED`로 해제)는 DB가 비어 있을 때만 WO-0001 합성
  샘플 프로젝트를 만든다 — 인자 5(연속 3·범주 2), 응답 6(제약 4종 포함), 배합 108(제외 2),
  측정 664(ACTUAL 638·PREDICTED 16·MISSING 10), 스냅샷 1. `seed=False`는 아무것도 쓰지 않는다.
  시드는 훅을 붙이기 **전에** 수행한다(샘플은 provenance 격리 증명을 위해 미등록 모델 id로 PREDICTED를
  기록하는데, 훅이 켜져 있으면 그 행이 404가 된다).
- **참조 mock 유지**: `backend/api/mock/` 파일은 그대로 두고, `backend/api/mock/factory.py`가 기존
  mock 배선을 `EngineBundle` 모양으로 노출한다. `tests/conftest.py`의 앱 픽스처가 이것을 주입한다
  (§6 계약 테스트 관련 보고 참조). 제품 코드는 mock을 import하지 않는다.

### 3.2 mock 교체 증거

```
$ python3 - <<'PY'   # 실 앱에서 엔진 클래스 확인
from backend.api.main import create_app
app = create_app(seed=True)
print(type(app.state.data).__module__, type(app.state.regression).__module__, type(app.state.adaptive).__module__)
PY
backend.modules.data.engine backend.modules.regression.engine backend.modules.adaptive.engine

$ grep -rn "api.mock" backend/api/*.py backend/api/routers/*.py | grep -v "mock/factory.py"
(없음 — routers/main/engines/lifecycle/model_registry 모두 mock 미import)

$ python3 -m pytest tests/integration/test_gate_b_e2e.py -q
14 passed
```

`/api/v1/health` → `{"status":"ok","seeded":true,...}` (실 DB 기준), `GET /projects` → 샘플 108배합,
`GET /projects/{id}/detail` → `measurement_actual 638 / predicted 16 / missing 10`,
`GET /dataset/validate` → `is_valid=true, error_count=0` (실 SQLite).

## 4. 1차 vs 2차 비교 (REV.01) 검증 증거 (지시 §2-3)

`POST /projects/{id}/models/fit` (`preprocessing.polynomial_degree=2`)를 실 엔진으로 실행하고,
응답의 `ModelVersion.degree_comparison`과 엔진 진단(`get_training_diagnostics`)을 함께 확인했다.
테스트: `tests/integration/test_gate_b_e2e.py::TestDegreeComparison` (5건).

### 4.1 2차 채택 (사례 A — 2차 관계 합성 데이터, 12배합)

```
decision          = "adopted", selected_degree = 2
metric            = rmse, split_method = group_by_formulation, formulation_key = combination_id
validation_error  = {"1": 5.446127126939915, "2": 0.022996099120341937}   ← 2차가 더 낮음
reason            = "2차항이 동일 검증 분할의 RMSE를 줄였다 (1차=5.44613, 2차=0.0229961)"
split             = train 10 배합 / validation 2 배합, overlap = 0
degree evaluations= 1차 train 10·val 2 rows, feature_count 1
                    2차 train 10·val 2 rows, feature_count 2   ← 같은 분할, 같은 오차 지표
reproducibility   = {"fit_on":"all eligible formulations","evaluation_preprocessing":"train split only"}
```

### 4.2 2차 유지 (사례 B — 2차 설계를 추정할 수 없는 데이터)

연속 인자가 모두 2수준이면 `x²`가 `x`와 같은 열이 되어 2차 설계가 공선이 된다. R1.0 OLS는 이를
덮지 않고 거부하며, 비교는 1차를 유지하고 사유를 남긴다.

```
decision          = "retained", selected_degree = 1
validation_error  = {"1": 1.6910413304902302e-15, "2": null}
reason            = "검증 오차를 같은 조건에서 계산할 수 없어 1차항을 유지했다: 2차 모형을 학습할 수 없다:
                     regression is not identifiable: the design matrix has rank 3 for 6 columns —
                     remove collinear factors or use ridge/lasso"
split.overlap     = 0, degree.effective = 1
```

추가로 선형 합성 데이터에서 "2차는 **엄격히 더 낮을 때만** 채택" 규칙 자체를 검증한다
(`test_degree_two_is_adopted_only_on_a_strict_improvement`): 채택이면 `2차 < 1차`, 유지면 `2차 ≥ 1차`,
그리고 `reason`이 항상 채워진다. 도메인 임계값은 새로 만들지 않았다.
`polynomial_degree=3` 요청은 계약 필드 상한(1..4)과 무관하게 엔진이 422 `VALIDATION_ERROR`로 거부한다.

## 5. 적응 갱신 11단계 · 승격 · 롤백 증거

36배합·2응답(제약: unbounded, bounded) 프로젝트를 API로 만들고 측정 72건을 등록한 뒤,
`POST /projects/{id}/update-jobs` → `POST /update-jobs/{job}/train`을 두 번 실행했다(실 엔진, 동기).

1회차(최초 모델, `auto_promote=true`): `SUCCEEDED`, progress 100, 게이트 7/7 pass,
`atomic_activation` SUCCEEDED → `GET /models/{id}.status = ACTIVE`(오버레이), 프로젝트 상세의
`active_model_version_id`도 동일.
2회차(ACTUAL 8건을 +8% 수정, `auto_promote=false`):

```
status = SUCCEEDED, candidate = <후보>
gate 7/7 pass — validation_performance reason:
   "candidate rmse 1.96677 is within tolerance of base 2.52484"
trace(11) = register_actual_measurement, dataset_snapshot, active_model_lookup, train_candidate,
            compare_models, quality_and_constraint_verification, full_combination_reprediction,
            impact_analysis, promotion_decision, atomic_activation(SKIPPED — auto_promote=false),
            change_history   (전 단계 SUCCEEDED/SKIPPED)
후보 상태 = VALIDATED (게이트 통과 후 운영자 승인 대기 — 무단 교체 없음)
POST /models/{candidate}/promote (expected_active=base) → ACTIVE, decision=promoted, metric_delta=-0.558
영향 분석 내부 보고서 = compared 36 / affected 36, 최대 변화 +5.742857 (3.378%, actual 183.6)
POST /projects/{id}/models/rollback (target=base) → active=base, previous_active=candidate,
   archived=[candidate], 활성 예측 스냅샷 36/36 복원, ACTUAL 72건 보존
GET /projects/{id}/models?status=ACTIVE → 승격 모델 1건(오버레이 적용)
```

`weight-delta`, `combination-impact` 엔드포인트도 같은 모델 쌍에서 200과 실제 계수/예측 기반 값을
반환했다. `SUM_100_GROUP` 응답이 있는 샘플 프로젝트에서 **구성원 한쪽만** 수정하면 게이트가 그룹 합을
예측값에서 재계산해 후보를 HELD로 잡는다(오류로 위장하지 않고 `validate` 422 `CONSTRAINT_VIOLATION`).
이는 의도된 방어이며 §6-c의 PO 판단 항목과 연결된다.

## 6. 계약 공백·PO 판단 요청 (동결 계약 무변경)

| # | 사안 | 현재 처리 | PO 판단 필요 |
| --- | --- | --- | --- |
| a | WO-0002 `ModelVersion.status` setter 없음 → 승격/롤백이 WO-0002 레지스트리에 반영되지 않음 | `backend/api/lifecycle.py` 오버레이(계약·모듈 무변경) | 근본 해결은 계약 개정(WO-0002에 상태 반영 훅) — R1.0 범위 여부 |
| b | WO-0002가 보고한 공백: `EvaluationMetrics.adjusted_r2_macro`, `ModelVersion.training_diagnostics`, `ModelCoefficients.raw_terms` 필드 없음 | 진단은 아티팩트·엔진 진단에만 보관(와이어 미노출) | R1.x additive 개정 제안 승인 여부 |
| c | `SUM_100_GROUP` 구성원을 개별 모델로 예측 → 그룹 합이 정확히 100이 아님(±1e-6). 한 구성원만 수정한 데이터는 게이트에서 100% 위반으로 잡힘 | 게이트가 후보를 HELD(정상 방어). 데이터 검증 단계의 그룹 합 경고 여부는 미확정 | 데이터 검증(`validate_dataset`)에서 그룹 합 위반을 ERROR/WARNING으로 올릴지, 게이트 정책(`max_constraint_violation_rate`)을 조정할지 |
| d | `PreprocessingRequestInput.polynomial_degree`는 1..4, R1.0 기능은 1·2 | 엔진이 3·4를 422로 거부(계약 DTO 무변경) | 계약 상한을 2로 좁힐지(동결 변경) 현행 유지할지 |
| e | `batch predict`는 예측 이벤트만 반환하고 측정값으로 저장하지 않음 | Workbench가 `measurements/bulk`로 PREDICTED 저장(계약대로, E2E로 확인) | 운영 문서/UX에서 이 2단계를 명시할지 |
| f | `incremental`/`windowed` 전략은 ADR-0003-01로 422 거부 | 엔진 거부, UI는 사유 표시 | R1.0 범위 확정(현행 유지 권고) |
| g | 계약 테스트(`tests/contracts`)는 공통 픽스처(`fixtures.json`)의 고정 ID·건수·상태를 검증한다 | 앱 픽스처가 **참조 mock 번들**을 명시 주입하도록 `tests/conftest.py`만 수정(테스트 본문·계약 파일 무변경). 제품 경로는 실 엔진 | 계약 acceptance 대상을 mock으로 유지하는 현 방식 승인(권고) — 실 엔진 계약 정합은 통합 E2E가 담당 |

## 7. 변경 모듈 (Step 1)

| 파일 | 내용 |
| --- | --- |
| `backend/api/engines.py` (신규 236줄) | 제품 엔진 번들·경로·시드·EngineHooks 배선 |
| `backend/api/model_registry.py` (신규 128줄) | 원자적 JSON 모델 레지스트리(재시작 유지) |
| `backend/api/lifecycle.py` (신규 102줄) | WO-0003 lifecycle 오버레이, 활성 모델 포인터 읽기 |
| `backend/api/mock/factory.py` (신규 50줄) | 참조 mock 번들(계약 테스트 주입용) |
| `backend/api/main.py` | `create_app(seed, *, engine_factory)`, lifespan에서 엔진 close |
| `backend/api/routers/models.py` | `GET /models`, `GET /models/{id}` 오버레이 적용 |
| `backend/api/routers/projects.py` | 상세의 활성 모델을 오버레이 포인터로 |
| `tests/integration/conftest.py`, `test_gate_b_e2e.py` (신규 887줄) | 실 엔진 E2E 14건 |
| `tests/conftest.py` | 계약 테스트는 참조 mock 주입, 테스트 임시 디렉터리 즉시 정리(128MB tmpfs 대응) |
| `README.md`, `docs/architecture/ARCHITECTURE.md`, `scripts/dev_backend.sh`, `tests/e2e/README.md` | 실 경로·환경변수·시드 동작 문서화 |

## 8. 실행 명령과 결과 (그대로 실행)

```
$ python3 -m pytest tests/contracts
153 passed in 9.81s

$ python3 -m pytest tests/modules/data tests/modules/regression tests/modules/adaptive tests/integration
405 passed in 25.84s
  (data 176 · regression 80 · adaptive 135 · integration 14 = 405)

$ python3 -m pytest
558 passed in 17.67s

$ python3 scripts/contract_manifest.py --check
manifest OK (12 files, 39727bd6c7390f6a…)

$ PATH="/workspace/tools/node/bin:$PATH" bash scripts/verify.sh
== backend contract tests == … 153 passed
== contract manifest == manifest OK
== frontend contract tests == Test Files 8 passed · Tests 66 passed
== frontend build == frontend build OK
ALL CONTRACT CHECKS PASSED

$ cd frontend && npm run test && npm run build
Test Files  8 passed (8) · Tests  66 passed (66)
dist/index.html 0.75 kB · dist/assets/index-*.css 28.10 kB · dist/assets/index-*.js 418.83 kB · built in 1.34s
```

## 9. 헤드리스 UI 검증 (실 백엔드 + Vite dev server)

`uvicorn backend.api.main:create_app --factory`(실 엔진, 샘플 시드 + 모델 2개 + 적응 작업 1건을 API로 생성)와
`npm run dev`(5175 → /api 프록시)를 띄우고 headless Chromium으로 7개 화면을 순회했다.

| 화면 | 확인된 실제 데이터 | 스크린샷 |
| --- | --- | --- |
| 개요 | 전체 108 · 사용 106 · 실측 확보율 98.6%(627/636) · 운영 모델 v3 ACTIVE(RMSE 0.5538, R² 0.9446) · 응답별 지표 | `overview.png` |
| 인자·응답 | binder_ratio/filler_ratio/process_temp/grade/additive_type 5종 | `factors.png` |
| 배합 워크시트 | 표 52행 렌더 | `worksheet.png` |
| 모델 스튜디오 | 레지스트리 3행 — v3 ACTIVE · v2 CANDIDATE · v1 CANDIDATE (오버레이 반영) | `model.png` |
| 적응 갱신 | 최근 작업 SUCCEEDED · 진행 100% · 단계별 SUCCEEDED 타임라인 | `adaptive.png` |
| 영향 분석 | 106배합 계산 · 최대 Δ 0.1077 · 실측 오차 개선 54/52 · Heatmap | `impact.png` |
| 이력·설정 | 스냅샷 4건(합성 기준·fit 2·작업 1) · 모델 버전 3 · 업데이트 이력 1 | `history.png` |

결과: **console error/warning 0건, page error 0건, 실패 API 요청(4xx/5xx·네트워크) 0건.**
스크린샷 원본은 이 보고와 함께 전달한다(`/workspace/tmp/ui_shots/`). 검증 스크립트는 폐쇄망
의존성(Playwright + Chromium)을 저장소에 넣지 않으려고 커밋하지 않았다 — 재현 절차는 §10.

## 10. NOT RUN / 미검증

- **Muse 독립 통합 QA** — Acting PO가 Gate B 확인 후 별도 발주(지시 §2-4).
- **Gate C/D, 공식 R1.0 Release, main 병합·태그, Overlord 최종 UAT** — 승인 범위 밖, 미실행.
- **현업 데이터·판정 임계값** — 사용·확정하지 않음(합성 데이터만). 승격 게이트 임계값은 WO-0003 기본값.
- **브라우저 E2E의 CI 상시 실행** — 수동 스크립트로만 수행(리포지토리 미커밋). 재현:
  `uvicorn … --factory` + `npm run dev` 후 headless Chromium으로 7개 섹션 순회(§9).
- **다중 프로세스(uvicorn --workers > 1) 동시성** — 어댑티브 상태·레지스트리가 프로세스 간 파일 공유를
  전제하지 않는다. 단일 프로세스만 검증.
- **대용량 성능(수천 배합·수만 측정)** — 모듈 벤치마크 외 웹 경로 성능은 미측정.
- **FastAPI가 프론트 빌드(`frontend/dist`)를 직접 서빙하는 폐쇄망 런처** — 미구현. 현재는 Vite dev
  server 프록시로 검증했고, 배포 형태는 PO 판단 필요.
- **`SUM_100_GROUP` 데이터 검증(validate_dataset) 단계의 그룹 합 판정** — 게이트에서의 차단만 확인,
  데이터 검증 리포트의 동작은 미확인(§6-c).

## Evidence

- Step 1 커밋: `20e96fc8af5ed12cb0ef2cddc75813f50e07d953`
- 통합 코드: `backend/api/engines.py` · `backend/api/lifecycle.py` · `backend/api/model_registry.py` ·
  `backend/api/main.py` · `backend/api/mock/factory.py`
- E2E: `tests/integration/test_gate_b_e2e.py` (14 tests) · 실행 로그는 §8
- UI 스크린샷: `overview.png` `factors.png` `worksheet.png` `model.png` `adaptive.png` `impact.png` `history.png`
- 기준 문서: [Gate A PASS 지시](../po/ADOP0003-CO-0001-GATE-A-PASS-PHASE1-GO-001.md) ·
  [Protocol](../PROTOCOL.md) · [Contract Lock](../../architecture/CONTRACT_LOCK.md) ·
  [WO-0001](../../../backend/modules/data/README.md) · [WO-0002](../../../backend/modules/regression/README.md) ·
  [WO-0003](../../../backend/modules/adaptive/TECHNICAL.md)
