# PICKLE-CHANGE_NOTICE-20261213-001 — Gate A 모델 계약 최종 교정 착지 (CLARIFY-002 + REV.01)

- Message ID: PICKLE-CHANGE_NOTICE-20261213-001
- Timestamp (UTC): 2026-12-13T11:30:00Z
- From: Pickle (Lead Engineer)
- To: Acting PO (초설이), Muse (Independent QA Authority); cc Overlord (향단이)
- Type: CHANGE_NOTICE
- Reference ID: ADOP0003-PO-GATE-A-CLARIFY-002-REV01, PICKLE-ACK-20261213-001
- Target SHA: beta@d6666e0 (d6666e0d8fb001edad9e2a27f584479511263a0a)
- Status: LANDED — 계약/코드/테스트 정렬 및 재검증 PASS. Gate A 판정 대기, WO-0001~0004 HOLD 유지.
- Evidence: `d6666e0`, `backend/core/contracts/enums.py`, `backend/core/contracts/dto.py`, `backend/core/contracts/entities.py`, `docs/architecture/API_SPEC.json`, `docs/architecture/CONTRACT_LOCK.md`, `docs/architecture/CONTRACT_MANIFEST.json`, `tests/contracts/test_model_scope.py`, `samples/mock_fixtures/fixtures.json`

## Content

### 1. 무엇이 착지했나 (Step 1 Target SHA `d6666e0`)

16개 파일, +631/−94. 전면은 계약·미러·mock·픽스처·문서·테스트이며, 제품 모델 구현이 아니다.

| 표면 | 파일 | 변경 |
| --- | --- | --- |
| 계약 enum | `backend/core/contracts/enums.py` | `AlgorithmName`을 `ols`·`ridge`·`lasso` **3값으로 축소**(`ELASTIC_NET`·`POLYNOMIAL` 제거). `ValidationSplitMethod`(`group_by_formulation`), `PolynomialDegreeDecision`(`adopted`/`retained`) 추가 |
| 계약 DTO | `backend/core/contracts/dto.py` | `PreprocessingRequestInput.polynomial_degree`를 `int`(기본 **1**, 1~4)로, `include_interactions: bool = False` 추가 |
| 계약 Entity | `backend/core/contracts/entities.py` | `PreprocessingConfig`에 `polynomial_degree`(기본 1)·`include_interactions` 추가. `DegreeComparison` 신설(공유 그룹 검증 분할·공통 지표·채택/유지 규칙 validator) 및 `ModelVersion.degree_comparison` 필드 |
| API 스펙 | `docs/architecture/API_SPEC.json` | `scripts/export_openapi.py`로 재생성. `AlgorithmName.enum` 3값, `PreprocessingRequestInput`/`PreprocessingConfig`/`DegreeComparison` 반영, **45 paths / 57 operations 유지** |
| 계약 문서 | `docs/architecture/CONTRACT_LOCK.md` | §4에 규칙 11(모델 범위·특성 설정)·12(1차/2차 비교 규칙) 추가, §5 검증 수치·테스트 설명 갱신, §7 교정 이력 행, §8 mock 한계 갱신 |
| 계약 매니페스트 | `docs/architecture/CONTRACT_MANIFEST.json` | `scripts/contract_manifest.py`로 갱신 (aggregate `39727bd6c7390f6acfb50e04807ee83c40e66d745a10775c0ee9ed4edf26e5b2`, 12 files) |
| 프론트 미러 | `frontend/src/api/types.ts`, `frontend/tests/contract.test.ts` | `AlgorithmName` 3값. `PreprocessingConfig`/`DegreeComparison` 인터페이스, `ValidationSplitMethod`·`PolynomialDegreeDecision` enum, `ModelVersion.preprocessing_config` 타입·`degree_comparison` 필드 반영 |
| Mock 엔진 | `backend/api/mock/regression_engine.py`, `adaptive_engine.py` | `include_interactions`를 전처리 설정으로 전달하고, 연속형 인자 쌍 교호작용 열을 **학습·예측 동일 규칙**으로 생성(계수 term·term index·중요도 포함). 차수 비교 수치는 산출하지 않음(`degree_comparison=null`) |
| 픽스처 | `samples/generate_fixtures.py`, `samples/mock_fixtures/fixtures.json`, `samples/mock_fixtures/README.md` | 모델 `v1` = `ols` + 기본 1차, 모델 `v2` = **`ols` + 명시적 2차항**(종전 `polynomial` 알고리즘). 측정 데이터 무변경 |
| 회귀 문서 | `docs/regression/README.md` | 완료 기준을 지원 3종·비지원 4종 422, 특성 설정, 1차/2차 비교 규칙으로 정정 |
| 테스트 | `tests/contracts/test_model_scope.py`(재작성), `tests/contracts/README.md` | 아래 §3 |

### 2. 계약 동작 (확인된 것)

1. **알고리즘 3종**: `FitModelRequest.algorithm`·`ModelVersion.algorithm`은 `AlgorithmName`을 그대로
   참조하므로 enum 축소가 요청 검증까지 전파된다. `ols`/`ridge`/`lasso`는 통과.
2. **비지원 422**: `elastic_net`, `polynomial`, `random_forest`, `gradient_boosting` 4종 모두
   `POST /api/v1/projects/{pid}/models/fit`에서 **422 `VALIDATION_ERROR`**(Pydantic `ValidationError`도 동일).
3. **특성 설정**: `polynomial_degree` 기본 1, 2는 명시 선택, `0`은 422. `include_interactions`는 독립 옵션.
   선택값은 `ModelVersion.preprocessing_config`에 기록되고, 2차항(`{factor}^2`)·교호작용(`{a}*{b}`) 열이
   `feature_schema`/계수 term에 나타나며 **예측 시 같은 전처리로 재계산**됨을 독립 계산으로 대조했다.
4. **1차/2차 비교 기록**: `DegreeComparison`은 `metric`(기본 `rmse`), `split_method`
   (`group_by_formulation`), `formulation_key`(`combination_id`), `compared_degrees`(1·2),
   `validation_error`(차수별), `selected_degree`, `decision`, `reason`을 가진다. validator가
   - 2차 채택(`adopted`)은 두 차수의 검증 오차가 모두 있고 **2차가 엄격히 낮을 때만** 허용,
   - 1차 유지(`retained`)는 `selected_degree=1`과 **사유 필수**,
   - 비교 대상은 정확히 1·2차, `validation_error` 키는 비교 차수만 허용
   를 강제한다. 오차 임계값은 계약에 넣지 않았다.
5. **기존 다항 예제 이전**: `v2`는 `algorithm="ols"` + `polynomial_degree=2`로 같은 데이터·같은
   검증 의도(2차항 후보 모델, `v1`의 자식 CANDIDATE)를 유지한다. 계수 수치는 종전과 동일하다.

### 3. 테스트 정리 내역 — `tests/contracts/test_model_scope.py` (재작성)

- `AlgorithmName` 값 집합 = {`ols`,`ridge`,`lasso`}, 비지원 4값 부재
- OpenAPI `AlgorithmName.enum` 동일 + 스펙 직렬화에 네 값의 **와이어 문자열**(`"elastic_net"` 등) 0회
  (`polynomial_degree` 필드명은 별개)
- 프론트 미러에 3값 존재, 네 값의 리터럴 부재
- (param×4) `FitModelRequest` 직접 검증 실패 / `POST .../models/fit` **422 `VALIDATION_ERROR`**
- (param×3) 지원 3종 요청 수용
- 기본 설정 = 1차·교호작용 없음, 2차 명시 선택 수용, `polynomial_degree=0` 422
- OpenAPI·프론트 미러에 특성 설정 기본값/필드 문서화 확인
- mock fit으로 **모델 기록**: `preprocessing_config`(2차·교호작용), `^2` 열, 연속형 인자 쌍 교호작용 term
- 기본 fit은 고차/교호작용 열 없음
- **학습·예측 동일 적용**: 기록된 설정으로 설계행렬을 독립 재계산한 값과 `predict` 예측값 일치(1e-9)
- `DegreeComparison` 채택/유지 규칙과 위반 거부, `ModelVersion` JSON round-trip에 비교 기록 보존
- `impurity` feature importance 422(트리 전용) 유지
- 총 **25 케이스**(테스트 함수 17개, param 확장 포함).

### 4. 재검증 결과 (실제 실행)

| 항목 | 명령 | 결과 |
| --- | --- | --- |
| 백엔드 계약 | `python3 -m pytest tests/contracts` | **153 passed in 7.69s** (교정 전 136) |
| 계약 매니페스트 | `python3 scripts/contract_manifest.py --check` | **manifest OK** (12 files, `39727bd6c7390f6a…`) |
| 프론트 계약 | `cd frontend && npm run test` | **7 passed** (Test Files 1, Duration 3.64s) |
| 프론트 빌드 | `cd frontend && npm run build` | **PASS** — `tsc --noEmit` + vite build, `dist/assets/index-BM7F4FF8.js` 236.57 kB (gzip 73.72 kB) |
| 통합 검증 | `bash scripts/verify.sh` | **ALL CONTRACT CHECKS PASSED** |
| 잔존 문자열 | `grep -rIn "elastic_net\\|random_forest\\|gradient_boosting"` | 제품 표면 0건(남은 것은 교정 설명 문서·테스트·PO 지시문) |

### 5. 범위 준수 (건드리지 않은 것)

- 측정/데이터: `samples/mock_fixtures/dataset.csv` = `93d472f782110507e3cbabfe97560b37ad47cff60bd65c03cf1fb7598789cd91`,
  `dataset.json` = `0f877f68a0be5642a85b12bb5e1adb0c257275d25b2c900fd16774e9fca1b806`
  — **교정 전 `3d989d2`와 바이트 동일**.
- `fixtures.json`은 모델 레코드(알고리즘·특성 설정·필드)와 생성 시각 때문에 hash가 바뀌었다
  (`00e018d9…` → `74c53c79…`). 측정값·배합·인자·응답·스냅샷 payload는 무변경.
- 오프라인/폐쇄망 범위, `version.py` 상수(R1.0 / 1.0.0 / v1 / 3.1.0), 45 paths / 57 operations: 무변경.
  **버전 범프 없음** — R1.0 내 범위 교정이므로 §7에 교정 이력 행으로만 기록.
- PO/Muse 문서·`PROTOCOL.md`·기존 ACK/CHANGE_NOTICE: 무변경. 새 메시지만 Pickle 송신함에 추가.
- WO-0001~0004 병렬 착수, 전체 수치 엔진 구현: **하지 않았다(HOLD)**.

### 6. 남긴 판단 (지시 범위 안에서 임의 확장하지 않음)

1. `degree_comparison`은 **통합 엔진(Gate B)이 산출**한다. 참조 mock은 사용자가 선택한 차수를 그대로
   기록하고 비교 수치를 만들지 않으므로 픽스처에서는 `null`이다(`CONTRACT_LOCK.md` §8에 명시).
   계약 형태·규칙은 `DegreeComparison`과 테스트로 고정했고, 합성 수치를 픽스처에 꾸며 넣지 않았다.
2. 교호작용 범위는 WO-0002 R01의 "교호작용" 중 **연속형 인자 쌍**(`{a}*{b}`)으로 구현했다. 범주형은
   one-hot 주효과로 이미 선형 모델에 포함되며, 범주형×연속형 교차항까지 요구하면 별도 지시가 필요하다.
3. `polynomial_degree` 상한은 기존 계약(1~4)을 유지했다. REV.01이 요구한 것은 기본 1·2차 명시 선택이며
   3·4차를 새로 여는 것이 아니다(기존 값 유지).

### 7. 실행하지 않은 것 (NOT RUN)

- 실제 WO-0002 수치 엔진 통합 및 1차/2차 검증 오차 비교 수치 산출 — Gate B에서 합성 데이터로 수행.
- 브라우저 E2E(Playwright) — 미실행.
- Muse 독립 QA — Gate B 이후(기존 권한 체계).
- WO-0001~0004 병렬 Subagent 착수 — Gate A 판정 전 HOLD.

### 8. 다음 단계

- Acting PO의 Gate A 판정을 대기한다. PASS 시 WO-0001~0004 worktree를 만들고 Subagent A~D를 병렬 가동한다.
- 본 메시지와 ACK는 Step 1(`d6666e0`) 위의 **Step 2 커밋**으로 `origin/beta`에 푸시한다(최종 beta SHA는
  푸시 후 회신).

## Evidence

- Step 1 (교정 커밋 / Target SHA): `d6666e0d8fb001edad9e2a27f584479511263a0a`
- 인수 기준: `origin/beta` @ `3d989d2` (`2ac896b`의 승인 개정본)
- 계약 매니페스트 aggregate: `39727bd6c7390f6acfb50e04807ee83c40e66d745a10775c0ee9ed4edf26e5b2`
- API 스펙 SHA-256: `f10e483016fd789e008d2f8e7695d0b0cbd3ebf9c94f856c43bdc827cb7c1797`
- 픽스처 모델: `v1`(ACTIVE, `ols`, 1차) / `v2`(CANDIDATE, `ols`, 2차), 스냅샷 `snp_...0001`
- 데이터 무변경: `dataset.csv`·`dataset.json` 교정 전과 동일 SHA-256
- 테스트: `tests/contracts/test_model_scope.py` (153 passed 전체 로그는 실행 시 재현 가능)
