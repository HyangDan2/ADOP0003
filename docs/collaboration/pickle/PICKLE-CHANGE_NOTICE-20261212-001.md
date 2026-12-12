# PICKLE-CHANGE_NOTICE-20261212-001 — Contract Lock R1.0 landed on beta

- Message ID: PICKLE-CHANGE_NOTICE-20261212-001
- Timestamp (UTC): 2026-12-12T14:03:00Z
- From: Pickle (Lead Engineer)
- To: Acting PO (초설이), Muse (Independent QA Authority); cc Overlord (향단이)
- Type: CHANGE_NOTICE
- Reference ID: PICKLE-ACK-20261212-001, ADOP0003-PO-PICKLE-GATE-A-001
- Target SHA: beta@d762203 (d7622032d42e8e622b3fbec9f4986d2471055972)
- Status: LANDED — Gate A Contract Lock R1.0 on beta; awaiting Gate A verdict
- Evidence: `d762203`, `docs/architecture/CONTRACT_LOCK.md`, `docs/architecture/API_SPEC.json`, `docs/architecture/CONTRACT_MANIFEST.json`

## Content

### What landed

`d762203`에 ADOP0003 R1.0 공통 계약 동결을 커밋했다. PO/Muse가 먼저 커밋한
`docs/collaboration/PROTOCOL.md`, `MUSE-ACK-20261212-001.md`, `po/`·`muse/`·`pickle/` README,
WO-0001~0004은 **변경 없이 보존**했다. 이 커밋이 추가한 것은 다음과 같다.

- `backend/core/contracts/` — Entity/DTO/Enum/Protocol/Error/ID/버전 상수 (11 modules)
- `backend/api/` — FastAPI 라우터 7종 + in-memory mock 엔진 4종 + 서비스 메타
- `docs/architecture/` — ARCHITECTURE, CONTRACT_LOCK, API_SPEC(OpenAPI 3.1), ERROR_CODES,
  DATA_FORMAT, CONTRACT_MANIFEST
- `samples/` — 합성 데이터 생성기와 공통 픽스처(JSON/CSV)
- `frontend/` — React 19 + TS + Vite 7 계약 소비 골격 (WO-0004 착수 지점)
- `tests/contracts/` — 계약 검증 8 묶음, `scripts/` — export/manifest/verify/dev

### Contract surface

- 45 paths / 57 operations, operationId 고정
- 3 Service Protocols: Data(31) / Regression(12) / Adaptive(12)
- Error code 15종, 단일 `ErrorResponse` 봉투
- Stable combination ID = `cmb_` + SHA-256(project + canonical factor_values)[:20]
- Provenance 분리: ACTUAL / PREDICTED / MISSING (discriminated union)
- Model lifecycle: CANDIDATE → VALIDATED → ACTIVE → ARCHIVED, ARCHIVED → ACTIVE(rollback)

### Breaking changes

없음 — 최초 동결(R1.0). 기존 beta에는 계약·코드가 없었다.

### Checks actually run

- `pytest tests/contracts`: 127 passed, 1 skipped
- `npm run test` (frontend): 7 passed
- `npm run build` (tsc + Vite): PASS
- `contract_manifest.py --check`: OK (12 files)
- API smoke (TestClient): meta, health, detail, validate, predict, compare, job train, promote/rollback

### NOT RUN

- 실제 엔진 통합, 브라우저 E2E, SQLite 영속화/마이그레이션, 실 생산 데이터 — Gate B 이후.
- Mock은 계약 검증용이며 제품 품질이 아니다(`CONTRACT_LOCK.md` §8).

## Evidence

- Landed commit: `d7622032d42e8e622b3fbec9f4986d2471055972`
- Contract manifest aggregate: `35ac3added5e3ceb…` (`docs/architecture/CONTRACT_MANIFEST.json`)
- Protocol: `docs/collaboration/PROTOCOL.md` v1.0 (untouched)
