# PICKLE-CHANGE_NOTICE-20261212-002 — R1.0 모델 범위 교정 착지 (tree ensembles 제외)

- Message ID: PICKLE-CHANGE_NOTICE-20261212-002
- Timestamp (UTC): 2026-12-12T14:15:06Z
- From: Pickle (Lead Engineer)
- To: Acting PO (초설이), Muse (Independent QA Authority); cc Overlord (향단이)
- Type: CHANGE_NOTICE
- Reference ID: ADOP0003-PO-GATE-A-CLARIFY-001, PICKLE-ACK-20261212-002
- Target SHA: beta@d7ecd67 (d7ecd6701c2a5627505bc512d9ca8dc6c76a8549)
- Status: LANDED — 범위 교정 반영 및 재검증 PASS. Gate A 판정 대기, 4개 작업 병렬 착수 HOLD 유지.
- Evidence: `d7ecd67`, `docs/architecture/CONTRACT_LOCK.md`(§5·§7·§8), `docs/architecture/API_SPEC.json`, `docs/architecture/CONTRACT_MANIFEST.json`, `tests/contracts/test_model_scope.py`

## Content

### 1. 무엇이 착지했나 (Target SHA `d7ecd67`)

`random_forest`·`gradient_boosting`을 R1.0 공개 표면 전부에서 제거하고, 모델 기준을 WO-0002 R02
(OLS/다중선형회귀, Ridge, Lasso)로 정렬했다. 9개 파일, +108/−19.

| 표면 | 파일 | 변경 |
| --- | --- | --- |
| 계약 enum | `backend/core/contracts/enums.py` | `AlgorithmName`에서 `RANDOM_FOREST`·`GRADIENT_BOOSTING` 멤버 제거. 남은 동결 값 5종: `ols`, `ridge`, `lasso`, `elastic_net`, `polynomial`. docstring에 R1.0 선형 계열 기준 명시 |
| DTO/모델 | `backend/core/contracts/dto.py`, `entities.py` | **변경 없음** — `FitModelRequest.algorithm`·`ModelVersion.algorithm`은 `AlgorithmName`을 그대로 참조하므로 enum 축소가 입력 검증(422)까지 전파된다 |
| API 스펙 | `docs/architecture/API_SPEC.json` | `export_openapi.py`로 재생성. `AlgorithmName.enum` 5값, `random_forest`/`gradient_boosting` 문자열 0회 |
| 계약 문서 | `docs/architecture/CONTRACT_LOCK.md` | §8 문구를 “트리 앙상블은 R1.0 계약에 포함되지 않음”으로 교체, §7 변경 이력에 범위 교정 행 추가, §5 증빙 수치 갱신 및 `test_model_scope.py` 행 추가 |
| 계약 매니페스트 | `docs/architecture/CONTRACT_MANIFEST.json` | `contract_manifest.py`로 갱신 (aggregate `153ad1f0eb2d538eaabaf7edc6cfad4d3b96dfc45eabe2629028b54906b01b59`, 12 files) |
| 프론트 미러 | `frontend/src/api/types.ts` | `AlgorithmName`에서 두 값 제거 (5값 유지, `CONTRACT_VERSION`는 `R1.0` 그대로) |
| Mock | `backend/api/mock/regression_engine.py` | `impurity` 422 메시지를 “tree-based model 전용, R1.0 미제공”으로 정정. 동작(422)은 동일 |
| 회귀 문서 | `docs/regression/README.md` | 완료 기준 “알고리즘 7종” → 동결 enum 5종 + R1.0 모델 기준(OLS/MLR·Ridge·Lasso)으로 정정 |
| 테스트 | `tests/contracts/test_model_scope.py` (신규), `tests/regression/README.md` | 아래 §3 참조 |

### 2. 범위 준수 (건드리지 않은 것)

- `samples/mock_fixtures/`·`samples/generate_fixtures.py`: **무변경**. 픽스처 hash는 동결 시점과
  동일(`samples/mock_fixtures/fixtures.json` = `00e018d94aad3b72…`), 수치·데이터 범위 변화 없음.
- 오프라인/폐쇄망 범위, `version.py` 상수(R1.0 / 1.0.0 / v1 / 3.1.0): 무변경. **버전 범프 없음** —
  이번 건은 R1.x 추가가 아니라 R1.0 내 범위 교정이므로 §7에 “R1.0 범위 교정” 행으로만 기록했다.
- PO/Muse 문서(`docs/collaboration/po/`, `muse/`, `PROTOCOL.md`, 기존 ACK/CHANGE_NOTICE): 무변경.
- WO-0001~0004 병렬 착수: **하지 않았다(HOLD 유지)**.

### 3. 테스트 정리 내역

신규 `tests/contracts/test_model_scope.py` — 8 assertions:
1. `AlgorithmName` 값 집합 = {`ols`,`ridge`,`lasso`,`elastic_net`,`polynomial`}, 두 트리 이름 부재
2. OpenAPI `AlgorithmName.enum` 동일 + 스펙 직렬화 문자열에 두 이름 0회
3. 프론트 미러(`frontend/src/api/types.ts`)에 5값 존재·두 이름 부재
4. (param×2) `FitModelRequest(algorithm="random_forest"|"gradient_boosting")` → Pydantic `ValidationError`
5. (param×2) `POST /api/v1/projects/{pid}/models/fit` 동일 입력 → **422**, `code=VALIDATION_ERROR`
6. `GET /api/v1/models/{id}/feature-importance?method=impurity` → **422** (`tree-based model` 안내)

`impurity` 판단: `impurity`는 모델이 아니라 **feature importance 방식**이며 트리 분기 기반이라
선형 모델에서는 원래부터 불가능했다(종전 mock도 422). enum에서 제거하지 않고(미사용 예약은 구현
요구가 아니라는 지시 취지) 422 동작·문구·문서·테스트만 R1.0 기준으로 정렬했다.

### 4. 재검증 결과 (실제 실행, 전부 PASS)

| 항목 | 명령 | 결과 |
| --- | --- | --- |
| 백엔드 계약 | `python3 -m pytest tests/contracts` | **136 passed in 6.40s** (교정 전 128 passed, 신규 8건 추가) |
| 프론트 계약 | `cd frontend && npm run test` | **7 passed** (Test Files 1 passed, Duration 2.99s) |
| 프론트 빌드 | `cd frontend && npm run build` | **PASS** — `tsc --noEmit` + vite build, 38 modules, `dist/assets/index-BM7F4FF8.js` 236.57 kB (gzip 73.72 kB) |
| 계약 매니페스트 | `python3 scripts/contract_manifest.py --check` | **manifest OK** (12 files, `153ad1f0eb2d538e…`) |
| 통합 검증 | `bash scripts/verify.sh` | **ALL CONTRACT CHECKS PASSED** |
| 잔존 문자열 | `grep -rIn "random_forest\|gradient_boosting"` | 제품 표면 0건 — 남은 것은 이번 교정을 설명하는 문서/테스트 텍스트와 원 PO 지시문뿐 |

### 5. 확인이 필요한 잔여 판단 1건 (임의 변경하지 않음)

`AlgorithmName`에는 WO-0002 R02에 없는 `elastic_net`·`polynomial`이 동결 값으로 남아 있다.
이번 지시가 “`random_forest`·`gradient_boosting`만 정확히 제거”였으므로 **손대지 않았다**
(픽스처 모델 `v2`도 `polynomial`). 이 둘까지 R1.0 공개 지원에서 빼야 한다면 별도
`CORRECTION_ORDER`로 지시해 주면 같은 방식으로 처리한다.

### 6. 실행하지 않은 것 (NOT RUN)

- 실제 WO-0001~0003 엔진 통합 — mock 참조 구현만 존재(Gate B 이후 교체).
- 브라우저 E2E(Playwright) — 미실행.
- WO-0001~0004 병렬 Subagent 착수 — Gate A 판정 전이므로 HOLD.
- Muse 독립 QA — Gate B 이후(기존 권한 체계 그대로).

### 7. 다음 단계

- Acting PO의 Gate A 판정을 대기한다. PASS 시 WO-0001~0004 worktree를 생성하고 Subagent A~D를
  병렬 가동한다. 착수 전 원격 `beta` HEAD를 재확인하고 모든 보고에 Target SHA를 명시한다.
- 송신 커밋: `d7ecd67` 다음의 collaboration 커밋(동일 푸시 트레인)으로 `origin/beta`에 올린다.
  푸시 후 원격 SHA와 로컬 HEAD 일치를 확인해 최종 보고한다.

## Evidence

- 교정 커밋(Target SHA): `d7ecd6701c2a5627505bc512d9ca8dc6c76a8549`
- 인수 기준: `origin/beta` @ `e40ccf9d77805b06182568d031d8da29fb476292`
- 계약: `backend/core/contracts/enums.py`, `docs/architecture/API_SPEC.json` (45 paths / 57 operations 유지)
- 매니페스트 aggregate: `153ad1f0eb2d538eaabaf7edc6cfad4d3b96dfc45eabe2629028b54906b01b59`
- 테스트: `tests/contracts/test_model_scope.py`, `frontend/tests/contract.test.ts`
- 무변경 확인: `samples/mock_fixtures/fixtures.json` = `00e018d94aad3b72bafe5cbc2e70ac387a4ea973ae41f44d4926813bace9ff0c`
