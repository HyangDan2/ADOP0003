# ADOP0003 (AMRE) — Architecture (R1.0)

- Contract: **R1.0**
- Last revised: 2026-12-12 (KST)
- Status: **FROZEN** — 4개 개발 영역(WO-0001~0004)의 공통 기준

## 1. 목적과 경계

AMRE는 배합(Material Ratio) 실험을 설계하고, 실측값으로 회귀 모델을 적합하고, 새 데이터가
들어오면 후보 모델을 만들어 기존 활성 모델과 비교한 뒤 승격·거절·롤백하는 도구입니다.

**R1.0의 목적은 제품 기능 구현이 아니라 계약 동결**입니다. 네 영역이 같은 타입과 API로
동시에 개발을 시작할 수 있어야 하며, 이 문서와 `CONTRACT_LOCK.md`가 그 기준입니다.

### 비목표

- LLM·외부 API·외부 CDN·외부 폰트 서버 사용 (금지, 테스트로 강제)
- 인터넷 연결을 전제로 한 배포·인증·텔레메트리
- 클라우드 스토리지 (모든 데이터는 로컬 파일/프로세스 저장소)

## 2. 실행 구조

```
┌──────────────────────────────┐        ┌──────────────────────────────┐
│ Browser (Vite SPA, WO-0004)  │  HTTP  │ FastAPI (backend/api)         │
│ React 19 + TS, 시스템 폰트   │ ─────► │  /api/v1 (OpenAPI 3.1)        │
│ fixture 모드 지원            │        │  공통 ErrorResponse            │
└──────────────────────────────┘        └──────────────┬───────────────┘
                                                        │ Protocol
                                        ┌───────────────┼────────────────┐
                                        ▼               ▼                ▼
                                DataEngine      RegressionEngine   AdaptiveEngine
                                 (WO-0001)         (WO-0002)          (WO-0003)
                                        └───────────────┴────────────────┘
                                                   shared Store
```

- **한 프로세스**: FastAPI가 API와 엔진을 함께 호스팅합니다(단일 사용자·로컬 우선).
- **엔진 배선**: `create_app()`은 `backend/api/engines.py`에서 실 엔진
  (`SqliteDataEngine`, `RegressionEngine`, `AdaptiveLearningEngine`)을 조립해
  `app.state.data/regression/adaptive`에 넣습니다. 라우터는 Protocol 타입만 봅니다.
- **참조 mock**: `backend/api/mock/`은 계약 테스트(`tests/contracts`)가 사용하는 픽스처
  애플리케이션입니다. 제품 경로는 mock을 import하지 않습니다.
- **lifecycle 오버레이**: 모델 상태는 WO-0003이 소유하므로 `GET /models*`는
  `backend/api/lifecycle.py`에서 WO-0002 레코드에 WO-0003 상태를 덮어 반환합니다.
- **프론트 분리**: Vite dev server(5175)가 `/api`를 127.0.0.1:8000으로 프록시합니다.
  배포 시 정적 파일을 FastAPI 또는 사내 정적 서버가 서빙합니다.

## 3. 레이어와 의존 규칙

```
backend/api/routers  ──► backend/core/contracts (DTO, Entity, Protocol, Error)
backend/api/mock     ──► backend/core/contracts
backend/modules/*    ──► backend/core/contracts          (다른 module import 금지)
frontend/src/api     ──► docs/architecture/API_SPEC.json (생성 타입/수동 미러)
```

1. `backend/core/contracts`는 **아무것도 import하지 않습니다** (표준 라이브러리 + pydantic 제외).
2. 모듈은 서로를 직접 import하지 않고, API 레이어에서 Protocol로 조립합니다.
   예외: WO-0003은 WO-0002가 필요하므로 `RegressionEngineProtocol`만 의존합니다.
3. 라우터는 Protocol 타입에만 의존하며, `app.state`에서 구현을 받습니다(`backend/api/deps.py`).
4. 프론트는 계약 타입을 `frontend/src/api/types.ts`에 미러하고, 테스트가 OpenAPI enum과
   완전 일치를 검사합니다.

## 4. 데이터 모델 (요약)

| Entity | 핵심 | 불변성 |
| --- | --- | --- |
| `Project` | 프로젝트, schema_version, contract_version | mutable |
| `Factor` | categorical(levels) / continuous(range, discrete_values) | mutable, 이름·레벨 삭제 제약 |
| `FactorLevel` | 안정 `level_id`, label | frozen |
| `Combination` | `factor_values{factor_id: float|level_id}`, exclusion 상태 | mutable(제외만) |
| `Response` | constraint_type(continuous/bounded/percentage_0_100/sum_100_group), min/max, group_id | mutable |
| `Measurement` | `value_type` discriminator, repeats, timestamp, source_note | provenance 필드 고정 |
| `DatasetSnapshot` | content_hash(sha256), counts | **frozen** |
| `PredictionRecord` | model_version_id, predicted_values, out_of_domain_warning, constraint_violation | **frozen** |
| `ModelVersion` | status lifecycle, snapshot_id, feature/response schema, coefficients, metrics, artifact_path | mutable(status만) |
| `UpdateJob` | trigger/strategy/status, step_logs, candidate_model_id, error | mutable(진행 상태) |

### 식별자

- 형식: `<prefix>_<20 lowercase hex>` — `prj, fct, lvl, rsp, cmb, msr, snp, mdl, prd, job`
- `combination_id`는 **파생 ID**: `cmb_` + SHA-256(project_id + canonical factor_values)[:20].
  같은 설계를 다시 생성해도 중복 배합이 생기지 않습니다.
- `content_hash`는 canonical JSON(키 정렬, 공백 없음)의 SHA-256입니다.

### 제약(constraint) 의미

| type | 의미 | 규칙 |
| --- | --- | --- |
| `continuous` | 자유 실수 | optional min/max |
| `bounded` | 유한 구간 | min/max **필수**, min < max |
| `percentage_0_100` | 퍼센트 | min=0, max=100 고정 |
| `sum_100_group` | 같은 `group_id` 응답들의 합=100 | group_id 필수, 각 0~100, ACTUAL 전체가 있을 때 합 검증 |

## 5. 측정 provenance — 가장 중요한 계약

`Measurement.value_type`은 **출처**이며 절대 승격·강등되지 않습니다.

| 값 | 필수 | 금지 |
| --- | --- | --- |
| `ACTUAL` | `value` (또는 `repeats`), `timestamp` | `model_version_id`, `missing_reason` |
| `PREDICTED` | `value`, `model_version_id` | `repeats`, `missing_reason` |
| `MISSING` | `missing_reason`(선택) | `value`, `model_version_id` |

규칙:

1. 모델 적합·평가·검증에는 **ACTUAL만** 사용합니다. PREDICTED는 어떤 경로로도 학습 입력이 되지 않습니다.
2. 예측은 `PredictionRecord`로 저장되며, 데이터셋에 자동 기록되지 않습니다.
   PREDICTED 측정을 남기려면 명시적 등록 API를 호출해야 합니다.
3. ACTUAL이 이미 있는 (배합, 응답) 조합에 ACTUAL을 다시 등록하면 `CONFLICT`.
   반복 측정은 `repeats`에 원값을 넣고 `value`는 그 평균으로 기록합니다.
4. provenance 변경은 **불가**합니다. 잘못된 출처는 삭제 후 재등록합니다
   (`MeasurementUpdate`에 `value_type` 필드가 없는 이유).

## 6. 모델 수명주기

```mermaid
stateDiagram-v2
    [*] --> CANDIDATE: fit / train_candidate
    CANDIDATE --> VALIDATED: validate_candidate
    CANDIDATE --> REJECTED: reject_model
    CANDIDATE --> ARCHIVED
    VALIDATED --> ACTIVE: promote_model
    VALIDATED --> REJECTED: reject_model
    VALIDATED --> ARCHIVED
    ACTIVE --> ARCHIVED: promote(other) / rollback
    REJECTED --> ARCHIVED
    ARCHIVED --> ACTIVE: rollback_model
```

- 프로젝트당 ACTIVE는 최대 1개. 승격 시 기존 ACTIVE는 ARCHIVED가 됩니다.
- `expected_active_model_version_id`로 승격 직전 상태를 검증해 경합을 막습니다.
- `PromotionDecision`은 승격/거절 판단의 사유·비교 대상·지표 차이를 남깁니다.
- 모델 아티팩트는 `artifact_path`(로컬 경로)에 JSON으로 저장되고 `checksum`으로 검증합니다.

## 7. 데이터 흐름

### 적합

```
dataset → snapshot(불변) → feature encoding(preprocessing_config)
        → least-squares/알고리즘 → ModelVersion(CANDIDATE)
        → evaluation_metrics(holdout + CV) → artifact
```

### 적응 업데이트

```
request_update(trigger, strategy) → UpdateJob(QUEUED)
  → train_candidate: 검증 → snapshot → fit → evaluate → compare
  → auto_promote(선택): validate → promote
  → UpdateJob(SUCCEEDED/FAILED, step_logs, error)
```

작업 단계(`JobStep`)는 `validate_input → build_snapshot → train_candidate →
evaluate_candidate → compare_models → validate_candidate → promote/reject → finalize`로 고정됩니다.
호출자는 `GET /update-jobs/{id}`로 진행률과 단계 로그를 폴링합니다.

## 8. 에러와 HTTP

모든 오류는 하나의 봉투를 사용합니다.

```json
{
  "code": "CONFLICT",
  "message": "an ACTUAL measurement already exists …",
  "details": [{"field": "combination_id", "reason": "…"}],
  "request_id": "req_ab12cd34ef56",
  "timestamp": "2026-12-12T13:00:00Z",
  "contract_version": "R1.0"
}
```

| HTTP | 대표 code |
| --- | --- |
| 404 | `NOT_FOUND` |
| 409 | `CONFLICT`, `INVALID_STATE_TRANSITION`, `MODEL_NOT_ACTIVE`, `IMMUTABLE_RESOURCE` |
| 413 | `PAYLOAD_TOO_LARGE` |
| 422 | `VALIDATION_ERROR`, `CONSTRAINT_VIOLATION`, `VALUE_TYPE_MIXING`, `OUT_OF_DOMAIN`, `INSUFFICIENT_DATA` |
| 500 | `INTERNAL_ERROR` |

전체 표는 [`ERROR_CODES.md`](ERROR_CODES.md).

## 9. 폐쇄망 독립 실행

- 런타임에 외부 HTTP 호출 없음. Python 의존성은 `pyproject.toml` + 사내 미러/휠로 설치.
- 프론트는 시스템 폰트만 사용하고 `index.html` CSP가 `default-src 'self'`를 강제합니다.
- npm 의존성은 `package-lock.json`으로 고정하며, 빌드 결과물은 정적 파일입니다.
- OpenAPI `servers`는 same-origin(`/`)만 선언합니다. 테스트가 `http(s)://` 부재를 검사합니다.
- 아티팩트·스냅샷은 로컬 파일(`var/artifacts/`, 모듈 저장소)에만 존재합니다.

## 10. 동시성과 일관성

- 저장소는 프로세스 로컬이며 `RLock`으로 보호합니다(단일 사용자 기준).
- 스냅샷은 생성 시점 payload의 canonical hash를 가지며, 복원은 새 스냅샷을 남길 수 있습니다.
- 장기 학습은 API 요청에서 직접 수행하지 않고 UpdateJob으로 분리합니다(실 구현 시 워커 큐 허용).
- 실 구현에서 다중 프로세스가 필요하면 계약 변경 없이 저장소 계층만 교체합니다
  (Protocol은 동기 시그니처 유지).

## 11. 확장 정책

- 새 필드/Enum 값/엔드포인트 추가는 **additive**이며 계약 minor 개정(R1.x)으로 처리합니다.
- 이름 변경·삭제·의미 변경은 **breaking**이며 R2.0과 마이그레이션 계획이 필요합니다.
- 계약 변경 시 반드시: `CONTRACT_LOCK.md` 개정 → `export_openapi.py` → manifest 갱신 →
  프론트 타입 동기화 → 네 에이전트 CHANGE_NOTICE.
