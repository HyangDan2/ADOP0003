# ADOP0003 — R2 B0.1 (Cost Intelligence & Adaptive Pricing Engine)

R2 B0.1 제품 트리입니다. 저장소 루트의 R1.x(`backend/`, `frontend/`, `tests/`)는 동결된
과거 후보이고, 이 디렉터리는 그와 **프로그램·데이터 디렉터리가 완전히 분리**된 R2 제품입니다
(ADOP0003-CO-0005 REV.01 §1, WO-R2-B01-0004 §4). `r2/` 아래 코드는 R1.x 모듈을 import 하지 않습니다.

- 제품 버전: **R2 B0.1** (b0.1) / 내부 계약: `ADOP0003-R2-B01-CONTRACT-1` / wire: `/api/v2`
- 이번 단계: **Gate A — Architecture & UX Freeze** (구현 워크스트림 4개는 Gate B)
- 데이터: 전부 합성. `r2/backend/mock/generator.py`(seed 20261215)로만 생성합니다.

## 구조

```
r2/
  backend/
    core/contracts/   동결 계약 (entity · DTO · enum · 버전)
    service/          참조 서비스 (pricing · costing · engine · transfer)
    storage/          SQLite 영속화 (db · schema · paths · records · store · persistent_engine)
    api/app.py        API (FastAPI, SQLite 바인딩) + 빌드된 UI 동일 오리진 제공
    mock/generator.py 결정적 합성 데이터 생성기
    mock/fixtures/dataset.json  생성 결과 (커밋 대상)
  frontend/           4화면 프로토타입 (React 19 + TS + Vite, 외부 CDN 없음)
  docs/               패키지 문서 · OpenAPI · 스모크/재기동 증거 · 화면 캡처
  tests/r2/           (저장소 루트) 계약 불변식 + 참조 API/AC + SQLite 영속화 검증
scripts/r2/           데이터 생성 · OpenAPI export · 헤드리스 UI 스모크
```

## 데이터 저장

상태는 SQLite 파일에 저장됩니다. demo(합성)와 운영(ops)은 **파일·디렉터리가 분리**되어 있습니다.

```
<R2_DATA_DIR>/demo/adop0003-r2-demo.sqlite3    합성 데이터(기본 모드, 최초 기동 시 자동 시드)
<R2_DATA_DIR>/ops/adop0003-r2-ops.sqlite3      운영 데이터(빈 상태로 시작, 샘플 시드 거부)
```

`R2_DATA_DIR`(기본 `var/r2`), `R2_DATA_MODE`(`demo`|`ops`), `R2_DEMO_RESET=1`(샘플 초기화).
설계·원자성·재시작 증거: [STORAGE_PERSISTENCE](docs/STORAGE_PERSISTENCE.md).

## 실행

```bash
# 1) 계약·API 검증 (R2 디렉터리만)
python3 -m pytest tests/r2 -q

# 2) 프로토타입 빌드 (node_modules 는 R1.x frontend 것을 링크해 오프라인 빌드)
cd r2/frontend && ln -sfn ../../frontend/node_modules node_modules
node node_modules/typescript/bin/tsc --noEmit && node node_modules/vite/bin/vite.js build

# 3) 동일 오리진 실행 (API + dist)
python3 -m uvicorn r2.backend.api.app:create_app --factory --host 127.0.0.1 --port 8123
#    → http://127.0.0.1:8123/  (화면)  ·  /api/v2/docs (계약)

# 4) 헤드리스 스모크 (실행 중 서버를 스스로 띄우고 4화면을 조작)
python3 scripts/r2/smoke_ui.py --evidence-dir /tmp/r2-smoke --shots-dir r2/docs/screenshots

# 5) 계약 재export / 데이터 재생성
python3 scripts/r2/export_openapi.py
python3 -m r2.backend.mock.generator
```

`dist/`와 `node_modules/`는 생성물이라 커밋하지 않습니다. 오프라인 실행에 필요한 것은
`r2/frontend/dist`(빌드 산출)와 `r2/backend/mock/fixtures/dataset.json`(커밋됨)뿐입니다.

## Gate A에서 동결한 것

|축|동결 내용|문서|
|---|---|---|
|Schema & API|`r2/backend/core/contracts/` + OpenAPI 23 paths / 26 operations|[SCHEMA_AND_API_CONTRACT](docs/SCHEMA_AND_API_CONTRACT.md)|
|경계 정의|Spec · 단가 · BOM · 재료비 · Cost Ratio 경계, 통화·단위·유효시점 정책|[DOMAIN_BOUNDARIES](docs/DOMAIN_BOUNDARIES.md)|
|UX|4개 최상위 메뉴 프로토타입 (Dashboard · 부품 DB · 제품 모델 · 갱신 이력)|[UX_PROTOTYPE](docs/UX_PROTOTYPE.md)|
|데이터|합성 100부품 · 1,224 실적 · 8모델 · 3시나리오, R1.x와 디렉터리 분리|[DATA_ISOLATION_AND_MOCK_PLAN](docs/DATA_ISOLATION_AND_MOCK_PLAN.md)|
|재사용|`20e96fc` 고정, 적격 자산·제외 근거|[REUSABLE_ENGINE_INVENTORY](docs/REUSABLE_ENGINE_INVENTORY.md)|
|인수|AC-01 ~ AC-15 매핑|[ACCEPTANCE_MAPPING](docs/ACCEPTANCE_MAPPING.md)|

Gate A 패키지 요약은 [GATE_A_PACKAGE.md](docs/GATE_A_PACKAGE.md)에 있습니다.

## Gate A에서 하지 않은 것 (명시)

- 4개 워크스트림(WO-R2-B01-0001~0004) 병렬 구현 — Acting PO의 Gate A 승인 후 착수.
- SQLite 영속화·다중 사용자·패키징 — Gate B/C. 현재 참조 서비스는 **메모리 상태**입니다.
- Windows x64 Portable 패키지와 폐쇄망 실기기 실행(AC-15) — **NOT RUN**.
