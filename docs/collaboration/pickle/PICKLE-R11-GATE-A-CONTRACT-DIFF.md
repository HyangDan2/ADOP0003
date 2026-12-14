# PICKLE-R11-GATE-A-CONTRACT-DIFF — R1.1 가산 계약·수치 인수 기준·워크로드 기준선

- Message ID: PICKLE-R11-GATE-A-CONTRACT-DIFF-20261215-001
- Timestamp (UTC): 2026-12-14T17:05:00Z (2026-12-15 02:05 KST)
- From: Pickle (Lead Engineer)
- To: Acting PO (초설이); cc Overlord (향단이)
- Type: CHANGE_NOTICE (Gate A 산출물)
- Reference ID: `ADOP0003-CO-0003` §1·§3(A), `ADOP0003-PO-GATE-A-CLARIFY-002-REV01`, `PICKLE-CHANGE_NOTICE-20261213-001`, `release/ACCEPTANCE_REVIEW.md`(Gate B §6 a–g)
- Target SHA: `feat/r1.1-engine-intelligence` @ 기준 커밋 `1bf0ac1ad5338e3190565e6324c726732537b93a` + 이 Gate A 커밋(본 문서·계약·기준선을 포함하며 SHA는 커밋 후 별도 회신)
- Repository / branch: `HyangDan2/ADOP0003` · `feat/r1.1-engine-intelligence`
  (anchor: R1.0 동결 제품 SHA `20e96fc`, release tooling carry-forward `1bf0ac1`)
- Status: **LANDED** — Gate A 계약·기준·기준선 산출 완료. Acting PO 판정 대기. WO-R11-0001~0004 착수 전.
- Evidence: `backend/core/contracts/{enums,dto,entities,version}.py`,
  `docs/architecture/API_SPEC.json` (SHA-256 `6997d204…`), `docs/architecture/CONTRACT_MANIFEST.json`
  (aggregate `06314fbae2add3ce…`, 13 files), `samples/mock_fixtures/r11_fixtures.json`,
  `scripts/r11_workload_probe.py`, `PICKLE-R11-GATE-A-BASELINE.json`,
  `tests/contracts/test_r11_additions.py`
- Note on naming: 이 파일명은 CO-0003 §1이 지시한 Gate A 산출물 고정 이름이다(개별 메시지 명명 규칙
  `<FROM>-<TYPE>-<YYYYMMDD>-<NNN>.md` 대신 산출물 이름을 쓴다). 메시지 필드는 `PROTOCOL.md`를 그대로 따른다.

---

## 1. 한눈에

| 항목 | 결과 |
| --- | --- |
| 계약 리비전 | **R1.1 (가산)** — 와이어 `contract_version`은 `R1.0` 유지, `CONTRACT_REVISION="R1.1"`로 표기 |
| 추가 표면 | enum 2종 값 3개(`huber`, `rls`, `forgetting_sgd`), 옵셔널 필드 21개(7개 스키마) |
| R1.0 페이로드 | 전부 그대로 파싱됨. 직렬화에서만 신규 키가 `null`로 붙는다(가산) |
| 계약 테스트 | **212 passed** (기존 153건 전부 포함, 어서션 약화·skip·삭제 **0건**) |
| 프론트 | **66 passed**, `tsc --noEmit` + vite build PASS |
| 전체 백엔드 | **617 passed, 실패 0** — R1.0 기준선 `1bf0ac1` 558건 대비 +59(신규 58 + DTO 파라미터 1), 테스트 함수 삭제·개명 0 |
| REST 표면 | 45 paths / 57 operations **불변**, 외부 URL·`$ref` 0 |
| 프로토콜 | `DataEngineProtocol`·`RegressionEngineProtocol`·`AdaptiveEngineProtocol` **시그니처 무변경** |
| 측정 데이터 | `dataset.csv`·`dataset.json` SHA-256 **동일** (R1.0과 바이트 동일) |
| Gate B §6 a–g | 7건 전부 처분 완료(§4), 계약으로 닫은 것 4건 · 구현 과제로 넘긴 것 3건 |
| 워크로드 기준선 | 100k 측정 실측: fit 4.9 s(무CV) / 24.0 s(CV5), peak RSS 250 MB (§7) |

---

## 2. 계약 diff (파일별)

### 2.1 `backend/core/contracts/enums.py`

| 심볼 | 변경 | 와이어 값 | 비고 |
| --- | --- | --- | --- |
| `AlgorithmName` | 값 추가 | `huber` | 같은 선형모형의 강건 추정 후보(WO-R11-0002). `ols`·`ridge`·`lasso` 유지. **트리 모델은 계약 밖**(`random_forest`·`gradient_boosting` 422 유지) |
| `UpdateStrategy` | 값 추가 | `rls`, `forgetting_sgd` | `full_retrain`·`incremental`·`windowed`·`challenger` 유지. `full_retrain`이 기준·폴백 |

### 2.2 `backend/core/contracts/entities.py`

| 스키마 | 추가 필드 | 타입 · 기본값 | 의미 / 불변식 |
| --- | --- | --- | --- |
| `EvaluationMetrics` | `adjusted_r2_macro` | `float \| None = None` | 응답별 조정 R²의 거시 평균(항 수에 벌점) |
| | `constraint_violation_rate` | `float \| None = None`, `0 ≤ x ≤ 1` | 채점된 예측 중 제약 위반 비율 |
| | `interval_coverage` | `float \| None = None`, `0 ≤ x ≤ 1` | 구간의 표본외 실측 커버리지 |
| `ModelVersion` | `training_diagnostics` | `dict[str, Any] \| None = None` | VIF·조건수·잔차/이상치 요약·솔버 경고 등 엔진 자유 형식 |
| | `update_strategy` | `str \| None = None` (≤40자) | 이 버전을 만든 `UpdateStrategy` 값 |
| `ModelCoefficients` | `raw_terms` | `list[dict[str, Any]] \| None = None` | 원 스케일(표준화 해제) 항. 각 항목은 최소 `{"term": str, "response_id": str, "coefficient": number}`. `term="intercept"` 항목이 표준화 해제 절편. validator가 `term` 비어있음·비수치 `coefficient`를 거부 |
| `PredictionRecord` | `prediction_interval_lower/_upper` | `dict[response_id, float] \| None` | **새 관측값**의 예측구간. 응답별 dict |
| | `confidence_interval_lower/_upper` | `dict[response_id, float] \| None` | **평균응답**의 신뢰구간. 예측구간과 서로 환산 금지 |
| | `interval_level` | `float \| None`, `0 < x < 1` | 두 구간 계열의 명목 커버리지(예: 0.95). 구간 미산출이면 `null` |
| | `constraint_applied` | `dict[response_id, str] \| None` | 그 응답에 적용한 제약 처리 식별자(어휘는 엔진 소관, 계약은 형식만) |
| `UpdateJob` | `idempotency_key` | `str \| None` (≤120자) | 키 1개 → 작업 1개 |
| | `forgetting_factor` | `float \| None`, `0 < x ≤ 1` | 지수 망각 가중(1.0 = 망각 없음) |
| | `window_size` | `int \| None`, `≥1` | windowed 실행이 유지하는 최근 관측 수 |
| | `learning_rate` | `float \| None`, `>0` | 경사 기반 전략의 보폭 |

`PredictionRecord` validator(신규): 구간 하한/상한 동시 제공, 두 dict 키 집합 동일, 키 ⊆ `predicted_values`,
응답별 하한 ≤ 상한, `constraint_applied` 키 ⊆ `predicted_values`·빈 토큰 금지. 모든 필드가 `None`이면
기존 레코드는 validator를 그대로 통과한다.

### 2.3 `backend/core/contracts/dto.py`

| 스키마 | 변경 |
| --- | --- |
| `UpdateRequest` | `idempotency_key`, `forgetting_factor`, `window_size`, `learning_rate` 옵셔널 추가(동일 경계) |
| `PreprocessingRequestInput` | `polynomial_degree` **상한 4 → 2** (§6 d, §5.4 참조) |

### 2.4 `backend/core/contracts/version.py`

`CONTRACT_VERSION = "R1.0"`(유지) · **`CONTRACT_REVISION = "R1.1"`(신규)** · `SCHEMA_VERSION="1.0.0"`·
`API_VERSION="v1"`·`OPENAPI_VERSION="3.1.0"` 유지. 근거는 §3.

### 2.5 파생 산출물

- `docs/architecture/API_SPEC.json` — `scripts/export_openapi.py`로 재생성. 45 paths / 57 ops 불변.
  `AlgorithmName.enum` 4값, `UpdateStrategy.enum` 6값, 신규 21필드는 모두 `required`에 없음(옵셔널 문서화).
  `polynomial_degree` `maximum: 2`.
- `docs/architecture/CONTRACT_MANIFEST.json` — `contract_version: "R1.0"`, `contract_revision: "R1.1"`,
  13 files, aggregate `06314fbae2add3ced462d87f86ae20d1b547d7aa5c43e0f15236830feb9a4aa0`.
- `frontend/src/api/types.ts` — enum 미러 4/6값, `EvaluationMetrics`·`ModelVersion`·`UpdateJob` 옵셔널 필드,
  `CONTRACT_VERSION='R1.0'` 유지 + `CONTRACT_REVISION='R1.1'` 추가.
- `frontend/src/api/wire.ts` — 마이크로 미러에 없던 `PredictionRecord`·`ModelCoefficients`·`UpdateRequestInput`·
  `UpdateJobFull`·`ModelVersionFull`의 신규 필드를 옵셔널로 추가(UI가 구간·진단을 읽을 수 있게).
- `samples/mock_fixtures/r11_fixtures.json` — **네 스트림 공용 R1.1 형상 픽스처**(§4 g). `synthetic: true`,
  각 수치의 계산 규칙을 `derivation`에 명시. `fixtures.json`은 건드리지 않았다(엔진 증거와 형상 픽스처 분리).
  `huber`는 **모델 레코드를 만들지 않았다** — huber 적합 결과를 흔내내는 레코드는 증거를 속이기 때문이다.
  허용 여부는 enum/DTO/OpenAPI/프론트 미러 테스트로 잠그고, 실제 모델 레코드는 WO-R11-0002 산출물로 받는다.
- `scripts/r11_workload_probe.py` — §7 기준선 재현 스크립트(읽기 전용, 제품 상태·네트워크 불변).

### 2.6 의도적으로 바꾸지 않은 표면

| 표면 | 왜 그대로인가 |
| --- | --- |
| `protocols.py` | R1.1 능력은 DTO 필드로 실린다. 시그니처를 늘리면 mock·실 엔진·라우터를 동시에 고쳐야 하고, 지금 필요한 새 메서드가 없다. "프로토콜 호환 유지"가 CO-0003이 허용한 두 선택지 중 하나 |
| `errors.py` (ErrorCode) | 새 오류 코드가 필요 없다. 계약상 유효하나 미구현인 알고리즘은 `VALIDATION_ERROR`(422)로 명확히 거절한다(내부 오류 금지) |
| `ALLOWED_MODEL_TRANSITIONS` | 상태 전이표는 R1.0 동결 그대로. §6 a의 문제는 계약이 아니라 런타임 소유권 |
| `backend/modules/regression/benchmark.py` `algorithm_scope: [ols,ridge,lasso]` | 이 벤치가 실제로 측정한 범위다. `huber` 측정은 WO-R11-0002가 구현과 함께 추가한다 |
| REST 경로·operationId | 45/57 유지. Gate A는 표면을 늘리지 않고 기존 표면에 필드만 더한다 |

---

## 3. 버전 정책 — 와이어 `contract_version`을 R1.0으로 둔 이유

R1.0은 `contract_version`을 7곳에서 핀으로 검증한다: `tests/contracts/test_api_contract.py` 3곳,
`tests/contracts/test_openapi.py`(`CONTRACT_VERSION == "R1.0"`), `tests/modules/data/test_api_integration.py`,
`tests/modules/data/test_import_export.py`, `frontend/tests/contract.test.ts`. 게다가 제품 코드가 같은 문자열을
직접 쓴다(`backend/modules/data/transfer.py`, `backend/api/mock/data_engine.py`, `samples/generate_fixtures.py`,
`index.json`). 저장된 프로젝트 레코드의 `contract_version` 컬럼도 R1.0이다.

R1.1은 **옵셔널 필드와 enum 값 추가**뿐이므로, 와이어 문자열을 올리면 (i) 위 핀 7곳과 제품 하드코딩·픽스처를
전부 고쳐야 하고 (ii) 이미 저장된 프로젝트가 R1.1 바이너리에서 "다른 계약"으로 보이게 된다. 얻는 것은 표시뿐이다.
그래서 `CONTRACT_LOCK.md` §6.3을 다음과 같이 정밀화하고 이번 리비전에 적용했다.

> 가산 리비전은 `CONTRACT_VERSION`(와이어 문자열)을 유지하고 `CONTRACT_REVISION`만 올린다.
> 와이어 문자열을 올려야 하는 변경은 R1.0 클라이언트·저장 레코드를 깨므로 major로 다룬다.

리비전 표기는 `version.py`의 `CONTRACT_REVISION`, 매니페스트의 `contract_revision`, 프론트
`CONTRACT_REVISION`, `CONTRACT_LOCK.md` §7 이력, 이 문서로 한다(4곳).

### 3.1 R1.0 계약 테스트 중 수정한 어서션 (전량)

| 파일 | 테스트 | 수정 | 성격 |
| --- | --- | --- | --- |
| `tests/contracts/test_model_scope.py` | `test_algorithm_enum_matches_r1_0_scope` | 기대 집합 3값 → 4값(**동등 비교 유지**, 비지원 4종 부재 단언 유지) | 재핀 — 약화 아님 |
| 〃 | `test_openapi_algorithm_enum_matches_r1_0_scope` | OpenAPI enum 기대 3값 → 4값 | 재핀 |
| 〃 | `test_fit_request_accepts_supported_algorithms` | 파라미터 3 → 4(`huber` 추가) | 범위 확장(케이스 +1) |
| `tests/modules/regression/test_features.py` | `test_engine_rejects_degrees_that_are_not_r1_0_features` | DTO가 3·4차를 먼저 422로 거절하므로 DTO 단언 추가, 엔진 가드는 `model_construct`로 우회해 **계속 검증** | 강화(커버리지 유지) |

- 삭제 0건 · `skip` 0건 · `xfail` 0건 · 예외 범위 확대 0건. 위 4건 외 R1.0 계약 테스트는 한 글자도 바뀌지 않았다.
- `contract_version == "R1.0"` 핀 7곳은 **무수정 통과**. 프론트 `pins the contract version` 테스트도 무수정.
- 기존 153건은 전부 그대로 존재하며 모두 통과한다(총 212 = 153 + DTO 파라미터 +1 + 신규 58).
- 테스트 **함수** 단위 대조(R1.0 HEAD worktree ↔ Gate A 트리): 기존 543개가 **전부 존재**하고
  삭제·개명은 0건이다. 신규 추가만 28개 함수다.

---

## 4. Gate B §6 a–g 처분 (`release/ACCEPTANCE_REVIEW.md`의 7건)

| # | Gate B 지적 | R1.0 상태 | **R1.1 처분** | 닫는 곳 / 검증 |
| --- | --- | --- | --- | --- |
| a | 모델 상태 소유권 | 단일 프로세스 상태 오버레이 동결, 다중 프로세스 미검증 | **구현 과제로 이관.** 계약은 이미 단일 lifecycle(`ALLOWED_MODEL_TRANSITIONS`)만 표현한다. R1.1은 "권위 있는 레지스트리 1개 + ACTIVE 모델·예측 스냅샷 트랜잭션 + 재시작 복구"를 구현 요구로 고정하고 계약은 바꾸지 않는다 | WO-R11-0003 · Gate C(동시 갱신·재시작 후 ACTIVE 1개, 롤백 기록) |
| b | 진단/raw term 와이어 노출 | 와이어에 없음("R1.x 검토") | **계약으로 닫음.** `ModelVersion.training_diagnostics`, `ModelCoefficients.raw_terms` 추가. 형식·불변식과 "원 스케일에서 동일 모델 재현(1e-9)" 규칙을 테스트로 고정 | 계약 + WO-R11-0002 산출 · `test_raw_terms_replay_the_standardised_model` |
| c | 그룹 합계 제약 | 승격 게이트에서만 방어, 데이터 검증 단계 경고·자동 정규화 없음, 현업 임계값 미확정 | **계약으로 닫음 + 임계값은 명시적 미확정 유지.** `constraint_applied`(처리 기록) + `constraint_violation_rate`(위반율 보고) 추가. 합 100 목표·경계 케이스는 §6.6. 현업 허용오차는 고객 데이터 없이 확정하지 않는다 | WO-R11-0002 · Gate C(경계 케이스) |
| d | 다항 계약 | 스키마는 `polynomial_degree` 1~4를 광고하는데 엔진은 3·4차를 422로 거절 | **계약으로 닫음.** 스키마 상한을 2로 맞춘다. 3·4차는 R1.0에서도 422였으므로 **와이어 동작 불변**, 스키마만 정직해진다 | 계약 · `test_api_rejects_degrees_outside_one_and_two` |
| e | 예측 영속 워크플로 | 일괄 예측 반환과 `PREDICTED` 저장이 분리 | **계약 유지로 닫음.** 반환 경로는 저장하지 않고, `PREDICTED` 저장은 `MeasurementCreate(value_type=PREDICTED)` 명시 호출로만 한다(중복 필드 추가 없음). R1.1은 트랜잭션 저장·중복 방지를 구현 요구로 고정 | WO-R11-0003 · Gate C |
| f | 전략 노출 | `incremental`/`windowed` 미지원, 요청 시 명시적 거부 | **계약으로 닫음.** `rls`·`forgetting_sgd` 추가 + `idempotency_key`·`forgetting_factor`·`window_size`·`learning_rate`를 요청/작업에 옵셔널로. 계약이 값을 받는 것과 빌드가 실행하는 것은 분리하고, 실행 불가면 조용한 폴백 없이 명시적 거절 | WO-R11-0001 · Gate C |
| g | mock 계약 검증 vs 실 엔진 E2E | 역할 분리(계약 스위트 = mock 주입, `tests/integration` = `create_app()` 실 엔진) | **유지 + 공유 픽스처 추가.** 두 스트림이 각자 픽스처를 만들지 않도록 `r11_fixtures.json` 하나로 형상을 고정하고, 같은 문서를 양쪽에서 파싱하는 테스트를 둔다 | 계약 · `test_r11_additions.py` |

§6 항목은 이것으로 **전부 처분**됐다. 계약으로 닫힌 4건(b·c·d·f), 구현으로 넘긴 3건(a·e·g의 나머지 부분).

---

## 5. 호환성·마이그레이션

### 5.1 저장 레이어 — DDL 변경 0건

| 개체 | 저장 위치 | R1.1 영향 |
| --- | --- | --- |
| `ModelVersion` | 모델 레지스트리 JSON 문서(`AMRE_MODEL_REGISTRY`) | 필드 추가뿐. 기존 문서 그대로 파싱 |
| `PredictionRecord`·`UpdateJob` | 엔진 상태 JSON(`AMRE_ADAPTIVE_STATE`)·메모리 | 동일 |
| 측정·배합·스냅샷 | SQLite (`payload_json`·정규화 테이블) | **변경 없음**. `migrations` 신규 0건 |

### 5.2 읽기·쓰기 방향

- **읽기(R1.0 JSON → R1.1 코드)**: 신규 필드가 없으면 `None`. `test_r1_0_*_parse_from_their_r1_0_payload`
  가 `fixtures.json`의 모델·예측·작업 원본에서 신규 키만 제거한 payload로 파싱해 **원본과 동일한
  객체, 재직렬화 시 신규 키만 `null`** 임을 확인한다.
- **쓰기(R1.1 코드가 저장)**: 신규 키를 `null`로 포함한다. R1.0 바이너리는 `extra="forbid"`이므로 이 문서를
  **거부**한다 → **다운그레이드 미지원(업그레이드 단방향)**. R1.0 UAT 아티팩트는 별도 동결되어 있으므로 문제없고,
  R1.1 패키지는 R1.0 데이터를 그대로 연 채 업그레이드만 지원한다. UAT 안내에 명시한다(WO-R11-0004).
- **와이어**: 응답에 신규 키가 `null`로 추가된다. 닫힌 스키마 파서는 이론적으로 깨질 수 있으나, 제품은
  폐쇄망 단일 제품 + 자체 프론트(옵셔널로 완화)라 외부 SDK 소비자가 없다. 위험 0으로 판단한 근거이며,
  실제 UAT에서 클라이언트는 항상 같은 릴리스로 배포된다.

### 5.3 enum 확장의 방향

`AlgorithmName`·`UpdateStrategy`는 서버가 응답에 새 값을 담을 수 있다(모델 레코드·작업 레코드).
R1.0 클라이언트가 enum을 닫힌 집합으로 강제하면 새 값을 모르지만, 배포 단위가 제품 하나이므로 문제없다.
프론트 미러는 같은 커밋에서 4/6값으로 갱신했고 `tests/contract.test.ts`가 OpenAPI와 **동등**임을 강제한다.

### 5.4 `polynomial_degree` 상한 4 → 2

- R1.0 동작: `POST /models/fit`에 3·4차를 보내면 엔진이 422 `VALIDATION_ERROR`
  ("R1.0 supports polynomial_degree 1 ... or 2"). 즉 계약 스키마(1~4)와 실제 허용(1~2)이 불일치했다.
- R1.1: 스키마를 1~2로 맞춘다. 같은 요청이 여전히 422 `VALIDATION_ERROR`이고, 차이는 오류
  `details`의 위치(스키마 검증 → `preprocessing.polynomial_degree`)뿐이다. 저장된 모델 레코드에 3·4차는
  존재할 수 없다(엔진이 막았다).
- 이 항목만 유일하게 "값을 좁히는" 변경이다. 입력 계약을 좁히지만 받아들이는 요청 집합은 변하지 않는다.

### 5.5 측정 데이터

`dataset.csv`(`93d472f7…`)·`dataset.json`(`0f877f68…`)은 R1.0과 **바이트 동일**. `fixtures.json`은
(a) 신규 키 `null`(가산), (b) 모델 레코드 타임스탬프 고정(재생성 재현성) 때문에 해시가 바뀌었다
(`74c53c79…` → `25c6cd12…`). 측정값·배합·인자·응답·스냅샷 payload는 무변경이며, 생성기는 이제
같은 입력에 대해 **바이트 동일**로 재생성된다(2회 실행 검증).

---

## 6. 수치 인수 기준 (Gate A가 고정; 튜닝 전에 확정)

합성 데이터만 사용한다. 각 항목은 담당 스트림과 검증 게이트를 함께 고정한다.

### 6.1 회귀 정확도·정합성

| # | 기준 | 측정 방법 | 담당/게이트 |
| --- | --- | --- | --- |
| 1 | OLS 계수는 외부 독립 산식과 최대 절대오차 **≤ 1e-9** | 합성 12점 설계를 독립 계산(정규방정식)과 대조. R1.0 실측 3.55e-15를 넘지 않게 유지 | 0002 / C |
| 2 | Ridge·Lasso는 독립 구현(sklearn) 대조 **≤ 1e-8** | 같은 설계·같은 α로 대조 | 0002 / C |
| 3 | `huber` 도입은 두 조건 **동시** 만족 시에만 후보 인정: 정상 잔차 구간 holdout RMSE가 OLS 대비 악화 **≤ 1%**, 5% 오염 구간에서 OLS 대비 RMSE **≥ 10% 개선** | 고정 시드 합성(오염률 0%/5%), 5-fold 배합 그룹 CV | 0002 / C |
| 4 | 2차 채택은 동일 그룹 분할 검증 오차가 엄격히 낮을 때만. 채택/유지 사유 기록 **100%** | `DegreeComparison` 레코드 검사 | 0002 / C |
| 5 | 미검증 모델 승격 **0건**(자동 승격 차단 100%) | 승격 게이트 시나리오(제약 위반·CV 미달·스냅샷 불일치) | 0003 / C |

### 6.2 적응 학습

| # | 기준 | 측정 방법 | 담당/게이트 |
| --- | --- | --- | --- |
| 6 | 정상(stationary) 구간에서 갱신 후 재예측 RMSE **≤ full_retrain × 1.005** | 12단계 스트림, 단계별 재예측 | 0001 / C |
| 7 | 드리프트 구간에서 재예측 RMSE **≤ full_retrain × 1.05** | 급격·점진 드리프트 2종 | 0001 / C |
| 8 | RLS는 동결 기저에서 OLS와 **≤ 1e-9** 일치, 순서 의존성 재현 | 기존 ADR-0003-01 벤치 확장 | 0001 / C |
| 9 | `idempotency_key` 재요청 시 작업 **중복 0건**, 중단 후 재개 시 상태·진행률 일관 | 같은 키 2회, 프로세스 강제 종료 후 재기동 | 0003 / C |
| 10 | 전체 재학습 폴백이 항상 가능(전략 실패 시 기준선 유지), 조용한 폴백 0건 | 전략별 강제 실패 주입 | 0001 / C |

### 6.3 제약·불확실성

| # | 기준 | 측정 방법 | 담당/게이트 |
| --- | --- | --- | --- |
| 11 | `sum_100_group` 예측 합 \|Σ−100\| **≤ 1e-6**, `nonnegative`·범위 제약 위반 **0건** | 그룹 응답 3개 이상 합성 설계 | 0002 / C |
| 12 | 누락·0·무효 입력 각각 정의된 오류/경고 반환 **100%**(침묵 통과 0) | 경계 케이스 표 | 0002 / C |
| 13 | 명목 95% 예측구간의 표본외 실측 커버리지 **90~98%**(n≥200 예측) | 홀드아웃 반복 측정. 벗어나면 UI에 "통계적 유효성 미확인" 표기 | 0002 / C |
| 14 | 구간 산출에 검증 데이터 미사용(누수 **0**), 신뢰구간 ⊂ 예측구간 | 코드 경로 점검 + 수치 대조 | 0002 / C |
| 15 | VIF·조건수 보고 **100%**(조건수 < 1e10인 모든 모델), 이상치 지목 재현성 100% | 같은 입력 2회 실행 비교 | 0002 / C |

### 6.4 런타임·워크로드

| # | 기준 | 측정 방법 | 담당/게이트 |
| --- | --- | --- | --- |
| 16 | 100k 측정·7응답 fit p95 **≤ 30 s** | 실제 API 경로, 하드웨어 기록 | 0003 / C |
| 17 | 단건 예측 p95 **≤ 100 ms**, 배치 1,000건 **≤ 5 s** | API 경로 100회 반복 | 0003 / C |
| 18 | 100k 측정 워크로드 peak RSS **≤ 1,024 MB** | 측정 중 RSS 샘플링 | 0003 / C |
| 19 | 10k 조합 생성 + 100k 측정 임포트(5,000행 배치) 총 **≤ 10분**, 실패 0 | API 경로 | 0003 / C |
| 20 | 동시 예측 20 요청 오류 0, 동시 갱신은 직렬화되어 활성 모델 **1개** 유지, 미지원 모드는 명시적 실패(500 금지) | 동시성 시나리오 | 0003 / C |
| 21 | 재시작 후 영속성: 모델·활성 상태·예측 스냅샷 유지 **100%** | 2회 재기동 | 0003 / D |

### 6.5 호환성·품질 게이트

| # | 기준 | 측정 방법 | 담당/게이트 |
| --- | --- | --- | --- |
| 22 | R1.0 계약 테스트 153건 전부 통과(약화 0), 프론트 66건 통과, build PASS | `bash scripts/verify.sh` | 전 스트림 / 매 게이트 |
| 23 | 45 paths / 57 operations 유지, 외부 URL·`$ref` 0, LLM/CDN 의존 0 | `pytest tests/contracts/test_openapi.py` | 전 스트림 / 매 게이트 |
| 24 | R1.1 레코드의 신규 키가 `null`이면 R1.0 스키마로도 파싱(가산성 회귀 없음) | `test_r1_0_*_parse_from_their_r1_0_payload` | 전 스트림 / B |
| 25 | 미실행 대상은 PASS로 올리지 않는다(NOT RUN 표기). Windows/macOS 네이티브는 실행 환경이 있을 때만 "검증됨" | 릴리스 증거 표 | 0004 / D |

---

## 7. 워크로드 기준선 (측정 완료, 재현 가능)

CO-0003가 요구한 "**튜닝 전** 목표 설정"을 위해 R1.1 계약 상태의 현재 엔진을 실측했다.
측정 코드는 `scripts/r11_workload_probe.py`, 원자료는 `PICKLE-R11-GATE-A-BASELINE.json`.

- 환경: AMD EPYC 9R45 (4 vCPU 컨테이너), Linux 6.12, CPython 3.12.16, numpy 2.5.4, pandas 3.1.1,
  scipy 1.18.1, scikit-learn 1.10.0
- 측정 범위: **in-process `RegressionEngine.fit_model`** (합성 설계 5인자인자 4연속 + 4수준 범주, 7응답).
  실제 API/UI 경로와 목표 하드웨어 측정은 WO-R11-0003 소관이며 이 표를 기준선으로 비교한다.

| 워크로드 | CV | 데이터 구성 시간 | fit 시간 | peak RSS |
| --- | --- | --- | --- | --- |
| 10,000 조합 / 70,000 측정 | 없음 | 0.84 s | **2.05 s** | 182 MB |
| 14,300 조합 / **100,100 측정** | 없음 | 1.20 s | **4.92 s** | 250 MB |
| 14,300 조합 / **100,100 측정** | 5-fold(그룹) | 1.15 s | **23.96 s** | 253 MB |
| 10,000 조합 / 70,000 측정 | 5-fold(그룹) | 0.86 s | 10.82 s | 189 MB |

재현:

```bash
python3 scripts/r11_workload_probe.py                      # 10k 조합 / 70k 측정
python3 scripts/r11_workload_probe.py --target-workload    # 100k 측정 (목표 워크로드)
python3 scripts/r11_workload_probe.py --target-workload --cv-folds 5
```

목표(§6.4)는 이 기준선의 **약 6배(fit)·4배(메모리)** 여유로 잡았다. RLS·SGD·구간·제약이 붙어도
"최소 6배 느려지지 않으면 수용"이라는 뜻이며, 초과하면 최적화가 아니라 원인 분석을 먼저 보고한다.

---

## 8. 리스크 · 남긴 판단 · NOT RUN

### 8.1 리스크와 완화

| 리스크 | 내용 | 완화 |
| --- | --- | --- |
| 다운그레이드 | R1.1이 쓴 JSON을 R1.0 바이너리가 `extra="forbid"`로 거부 | 업그레이드 단방향을 UAT/매뉴얼에 명시(0004). R1.0 아티팩트는 별도 동결 |
| `huber` 미구현 상태 | 계약은 받아들이는데 이 빌드는 실행 못 함 | `resolve_hyperparameters`가 **명시적 422**("contract-accepted but not implemented") — 500 금지 테스트 추가. 0002가 구현하면 사라진다 |
| `rls`·`forgetting_sgd` 미구현 | 계약 값이지만 실행 거부 | 기존처럼 명시적 거부(ADR-0003-01 이벤트 기록). 0001이 검증된 것만 `SUPPORTED_STRATEGIES`에 추가 |
| 구간의 통계적 타당성 | 구간이 "합법적으로 보이는데 틀린" 경우 | §6.13 커버리지 목표 + §6.14 누수 0 + 미달 시 UI 표기 |
| 워크로드 기준선의 대표성 | 컨테이너 4 vCPU 측정은 목표 하드웨어가 아님 | 기준선은 상대 비교용. 절대 목표(§6.4)는 0003이 실제 환경에서 재측정 |

### 8.2 남긴 판단 (임의 확장하지 않음)

1. **`interval_level`은 한 값**이다. 예측구간과 신뢰구간을 같은 명목 수준으로 산출하는 것을 전제한다.
   다른 수준을 동시에 노출해야 하면 별도 필드가 필요하고, 그건 0002의 요구가 확정된 뒤 계약 개정으로 다룬다.
2. **`raw_terms` 어휘는 `term`·`response_id`·`coefficient`(+선택 `std_error`)** 로 최소 고정했다.
   진단 지표의 키 이름은 계약이 정하지 않는다(`training_diagnostics`는 자유 형식) — 0002가 실제 산출물을
   만들 때 키를 확정하고, 그때 필요하면 계약에 명시 필드를 올린다.
3. **현업 제약 임계값은 확정하지 않았다.** Gate B §6 c의 미확정 사항은 그대로 유지하며, 합성 기준(§6.11)만 둔다.
4. **`UpdateJob.forgetting_factor` 등은 "기록" 계약**이다. R1.0 엔진은 요청 값을 작업에 복사하지 않으므로
   지금은 `null`로 남는다. 실제 기록·멱등 처리는 0003의 구현 요구이며, 계약 형태는 미리 고정했다.
5. **R1.1 형상 픽스처는 `fixtures.json`을 오염시키지 않는다.** 엔진 증거(측정·모델)와 형상 예시를 분리해
   `r11_fixtures.json`(`synthetic: true`, 계산 규칙 명시)로 두었다. 0001~0004는 이 파일 하나를 공유한다.

### 8.3 실행하지 않은 것 (NOT RUN)

- `huber` 실제 적합·벤치마크 → 0002 (Gate B)
- RLS·forgetting SGD 실측 비교, 드리프트 검출 → 0001 (Gate B)
- 예측구간 커버리지 실측, VIF·이상치 진단 산출 → 0002 (Gate B)
- 10k/100k **실제 API/UI 경로** 벤치마크, 동시성·재시작 복구 → 0003 (Gate B~C)
- 브라우저 E2E(Playwright), 패키지 설치·오프라인 스모크 → 0004 (Gate D)
- Windows/macOS 네이티브 빌드·실행 → 0004, 승인된 빌드 환경이 있을 때만
- Muse/Duet 독립 QA → 철회 유지(CO-0003 §0). 판정 주체는 Acting PO

---

## 9. 검증 결과 (실제 실행)

| 항목 | 명령 | 결과 |
| --- | --- | --- |
| 백엔드 계약 | `python3 -m pytest tests/contracts -q` | **212 passed** (기존 153 + DTO 파라미터 1 + 신규 58) |
| 백엔드 전체 | `python3 -m pytest -q` | **617 passed, 실패 0** (계약 + 모듈 + 통합 + Gate B E2E) |
| R1.0 기준선 대조 | R1.0 HEAD `1bf0ac1` worktree에서 같은 명령 | **558 passed** → 현재 617 (+59), 테스트 함수 삭제·개명 0 |
| 계약 매니페스트 | `python3 scripts/contract_manifest.py --check` | **manifest OK** (13 files, `06314fbae2add3ce…`) |
| 프론트 계약 | `cd frontend && npm run test` | **66 passed** (8 files) |
| 프론트 빌드 | `cd frontend && npm run build` | **PASS** (`tsc --noEmit` + vite) |
| 통합 | `bash scripts/verify.sh` | **ALL CONTRACT CHECKS PASSED** |
| 픽스처 재현성 | `python3 samples/generate_fixtures.py` ×2 | **바이트 동일**(fixtures / r11 / README) |
| 측정 데이터 | `sha256sum samples/mock_fixtures/dataset.{csv,json}` | R1.0과 **동일** (`93d472f7…`, `0f877f68…`) |

---

## 10. 다음 단계

1. Acting PO의 Gate A 판정을 대기한다(`ADOP0003-R11-GATE-A-APPROVAL.md`에 판정 초안 기재).
2. PASS 시 이 커밋에서 worktree 4개를 갈라 WO-R11-0001~0004를 병렬 착수한다.
   - 공통 기준: 이 문서 §2(계약), §6(수치 기준), §7(기준선), 그리고 `r11_fixtures.json`.
   - 각 스트림은 계약 파일을 고치지 않는다. 계약 변경이 필요하면 `REQUEST` → Acting PO 승인 → 계약 개정.
3. Gate B에서 mock 제거·실 엔진 통합, Gate C에서 초설이 표적 QA, Gate D에서 후보 동결·패키지.
