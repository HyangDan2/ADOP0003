# ADOP0003

Development and work orders are tracked on `beta`. No release has been published.

---

# ADOP0003 — Adaptive Material Ratio Engine (AMRE)

배합 비율(Material Ratio)을 설계하고, 실측 데이터를 쌓아 회귀 모델을 만들고, 새 데이터가 들어오면
후보 모델을 학습·비교·검증해 스스로 교체하는 **폐쇄망 독립 실행** 애플리케이션입니다.

이 저장소는 **0단계 Contract Lock (R1.0)** 결과물입니다. 네 개의 개발 영역(WO-0001~0004)이
서로의 구현을 기다리지 않고 동시에 착수할 수 있도록 Architecture, Data Schema, Service Interface,
REST/OpenAPI 계약을 먼저 동결했습니다.

- 계약 버전: **R1.0** (`2026-12-12`)
- API: FastAPI + Pydantic v2, OpenAPI **3.1**
- 프론트: React 19 + TypeScript + Vite
- 원칙: LLM, 외부 API, 외부 CDN, 외부 폰트 서버, 인터넷 연결 **없이** 동작

## 빠른 시작

```bash
# 1) Python 의존성 (이미 설치된 환경이면 생략)
python3 -m pip install -e ".[dev]"

# 2) 계약 검증 (백엔드 + 프론트엔드)
bash scripts/verify.sh

# 3) 백엔드 (실 엔진: SQLite + 회귀 + 적응 갱신, 최초 실행 시 합성 샘플 프로젝트 시드)
bash scripts/dev_backend.sh          # http://127.0.0.1:8000/docs

# 4) 프론트엔드
cd frontend && npm ci && npm run dev # http://127.0.0.1:5175
```

- `create_app(seed=True)`(기본)는 데이터베이스가 비어 있을 때만 합성 샘플 프로젝트(인자 5·배합 108·실측 638)를 만듭니다.
  `AMRE_SEED=0` 또는 `create_app(seed=False)`는 아무것도 쓰지 않고 시작합니다.
- 실행 상태 경로(모두 폐쇄망 로컬, `var/`는 커밋하지 않음):

  | 환경변수 | 기본값 | 내용 |
  | --- | --- | --- |
  | `AMRE_DATA_DB` | `var/amre.sqlite3` | WO-0001 SQLite 데이터베이스 |
  | `AMRE_ADAPTIVE_STATE` | `<db 폴더>/adaptive/state.json` | WO-0003 작업·lifecycle 상태 |
  | `AMRE_MODEL_REGISTRY` | `<db 폴더>/models/registry.json` | WO-0002 모델 레지스트리(재시작 후 유지) |
  | `AMRE_ARTIFACT_DIR` | `<db 폴더>/artifacts` | 모델 아티팩트 JSON |
  | `AMRE_PROMOTION_POLICY` | 없음 | 승격 게이트 임계값 JSON(선택) |

  샘플 데이터만 다시 만들려면 `AMRE_DATA_DB`가 가리키는 파일을 지우고 재시작합니다.

## 저장소 구조

```
backend/
  core/contracts/     # 동결된 계약 (Pydantic Entity/DTO, Enum, Protocol, Error, OpenAPI export)
  modules/data/       # WO-0001 — 프로젝트·인자·응답·배합·측정·스냅샷·검증
  modules/regression/ # WO-0002 — 적합·예측·평가·계수·중요도·직렬화
  modules/adaptive/   # WO-0003 — 업데이트 작업·후보 비교·승격·롤백
  api/                # FastAPI 라우터 + 실 엔진 배선(engines.py) + 참조 mock(mock/, 계약 테스트용)
frontend/             # WO-0004 — React/TS/Vite 워크스페이스 (실 API 전용)
tests/contracts/      # 계약 검증 테스트 (참조 mock + 공통 픽스처)
tests/integration/    # Gate B 통합 E2E (실 엔진 + create_app)
samples/mock_fixtures # 공통 Synthetic Material Ratio Dataset + 생성기
docs/architecture/    # ARCHITECTURE.md, CONTRACT_LOCK.md, API_SPEC.json, ERROR_CODES.md …
docs/collaboration/   # PO/Muse/Pickle 송신함 프로토콜 (origin/beta 정본)
scripts/              # 실행·검증·OpenAPI/Manifest 생성
```

## 계약이 동결하는 것

1. **Entity/DTO 필드와 Enum 값** — 와이어 이름은 snake_case, `DataValueType`/`ModelLifecycleStatus`는 대문자.
2. **세 개의 Service Protocol** — `DataEngineProtocol`, `RegressionEngineProtocol`, `AdaptiveEngineProtocol`.
3. **REST 경로·operationId·에러 봉투** — 모든 에러는 `ErrorResponse {code, message, details, request_id, timestamp, contract_version}`.
4. **식별자 규칙** — `<prefix>_<20 hex>`, 배합 ID는 프로젝트+인자값의 SHA-256 파생(안정 ID).
5. **측정 provenance** — ACTUAL / PREDICTED / MISSING은 타입으로 분리되며 서로 승격되지 않습니다.
6. **스냅샷 불변성** — `DatasetSnapshot`은 frozen, `content_hash`가 payload를 증명합니다.

자세한 목록과 변경 절차는 [`docs/architecture/CONTRACT_LOCK.md`](docs/architecture/CONTRACT_LOCK.md)를
보세요. API 문서는 [`docs/architecture/API_SPEC.json`](docs/architecture/API_SPEC.json)이 정본입니다.

## 검증

| 명령 | 내용 |
| --- | --- |
| `python3 -m pytest tests/contracts -q` | 계약 테스트 (entity·provenance·lifecycle·protocol·OpenAPI·fixture·API·manifest·collaboration) |
| `python3 scripts/export_openapi.py` | `API_SPEC.json` 재생성 (테스트가 최신 여부를 검사) |
| `python3 scripts/contract_manifest.py` | 동결 파일 SHA-256 manifest 재생성/검사 |
| `cd frontend && npm run test` | 프론트 enum ↔ OpenAPI 동등성, operation 수, 외부 리소스 금지 |
| `cd frontend && npm run build` | `tsc --noEmit` + Vite production build |
| `bash scripts/verify.sh` | 위 항목 일괄 실행 |

## 공통 픽스처

`samples/mock_fixtures/fixtures.json`은 인자 5개·응답 7개·배합 24개·측정 172개(ACTUAL 148,
PREDICTED 4, MISSING 20)·스냅샷 1개·모델 2개(v1 ACTIVE / v2 CANDIDATE)·업데이트 작업 3개를 담습니다.
`python3 samples/generate_fixtures.py`로 결정적으로 재생성됩니다. 네 에이전트는 **같은 픽스처**로
개발·검증합니다.

## 협업

에이전트 간 통신은 `origin/beta`에 이미 동결된 송신함 프로토콜을 그대로 따릅니다:
[`docs/collaboration/PROTOCOL.md`](docs/collaboration/PROTOCOL.md).

| 참여자 | 역할 | 송신함 |
| --- | --- | --- |
| Overlord 향단이 / Acting PO 초설이 | 작업 지시·Gate 판정·최종 승인 | `docs/collaboration/po/` |
| Pickle | Lead Engineer — 구현·자체 검증·교정 | `docs/collaboration/pickle/` |
| Muse | 독립 QA — PASS/FAIL/BLOCKED/NOT RUN | `docs/collaboration/muse/` |

네 구현 영역(WO-0001~0004)은 Pickle이 워크트리와 브랜치로 분리해 병렬 수행하며, 공통 계약과
`beta` 병합 권한은 Pickle에게 있습니다.

## 라이선스

사유 소프트웨어(Proprietary). 외부 배포 전 PO 승인 필요. 이 저장소는 PUBLIC이므로 회사 데이터·
공식·자격증명·내부 인프라 식별자를 포함하지 않습니다.
