# Gate A 패키지 — ADOP0003 R2 B0.1 (Cost Intelligence & Adaptive Pricing Engine)

- 오더: `PO-WORK_ORDER-20261215-002` (ADOP0003-CO-0005 REV.01) — `Status: EXECUTE — Gate A only now`
- 브랜치: `feat/r2-b01-cost-intelligence` (분기 기준 `beta@00d9f21`, ACK `c50e3fd`)
- 제품 후보 아님: 이 패키지는 **계약·프로토타입 동결** 산출물이며 실행 제품 후보가 아닙니다.
- Gate B(WO-R2-B01-0001~0004 병렬 구현)는 Acting PO 승인 전까지 착수하지 않았습니다.

## 제출 항목 ↔ 산출물

| # | 요구 항목 | 산출물 | 검증 결과 |
|---|---|---|---|
| A1 | Schema & API contract | `r2/backend/core/contracts/` (entity·DTO·enum·version), `r2/docs/openapi-r2-b01.json` (23 paths/26 ops), `r2/docs/SCHEMA_AND_API_CONTRACT.md` | `pytest tests/r2/test_contracts.py` **21 passed** · OpenAPI export 결정적 |
| A2 | Spec / Unit-price / BOM 경계 정의 | `r2/docs/DOMAIN_BOUNDARIES.md` (경계 규칙 B-01~B-15, Cost Ratio 미산출 근거, 미결 정책 6건) | 계약 불변식 테스트로 강제 · 무단 통화/단위 환산 422 확인 |
| A3 | 4-screen prototype | `r2/frontend/` (Dashboard · 부품 DB · 제품 모델 · 갱신 이력), 캡처 `r2/docs/screenshots/`, `r2/docs/UX_PROTOTYPE.md` | `tsc --noEmit` **PASS** · `vite build` **PASS** · 헤드리스 스모크 **17/17 PASS** |
| A4 | Data-isolation & mock plan | `r2/backend/mock/generator.py` + `fixtures/dataset.json`, `r2/docs/DATA_ISOLATION_AND_MOCK_PLAN.md` | 부품 **100** · 실적 **1,224**(유효 1,221) · 모델 **8** · BOM **46** · 시나리오 **3** · 생성 결정적(커밋본 = 생성기 출력) |
| A5 | Reusable-engine inventory | `r2/docs/REUSABLE_ENGINE_INVENTORY.md` (`20e96fc` 고정, 적격 7건·조건부 4건·제외 6건) | 관련 R1.0 테스트 재실행 **89 passed** |
| A6 | Acceptance mapping AC-01~15 | `r2/docs/ACCEPTANCE_MAPPING.md` | AC-01~14 **VERIFIED(A)** · AC-15 **NOT RUN** |

## 실측 결과 요약

| 검증 | 명령 | 결과 |
|---|---|---|
| R2 계약 + 참조 API 테스트 | `python3 -m pytest tests/r2 -q` | **42 passed** |
| R1.0 재사용 자산 재검증 | `python3 -m pytest tests/modules/data/test_persistence_concurrency.py tests/modules/data/test_snapshots_history.py tests/modules/data/test_import_export.py tests/modules/regression/test_algorithms.py tests/modules/regression/test_features.py -q` | **89 passed** |
| 타입체크 | `cd r2/frontend && node node_modules/typescript/bin/tsc --noEmit` | **PASS** |
| 프로덕션 빌드 | `node node_modules/vite/bin/vite.js build` | **PASS** (JS 256 KB / gzip 79 KB, CSS 10 KB) |
| UI 스모크 (헤드리스 Chromium, 실 API 동일 오리진) | `python3 scripts/r2/smoke_ui.py --evidence-dir r2/docs/evidence --shots-dir r2/docs/screenshots` | **17/17 PASS**, 콘솔 오류 0, 실패 요청 0 |

증거 파일: `r2/docs/evidence/smoke-ui.json` (검사별 PASS/FAIL·상세), `r2/docs/evidence/server.log`, `r2/docs/screenshots/gate-a-*.png`(4장).

## Gate A에서 동결한 계약 요약

1. 4개 최상위 메뉴: Dashboard · 부품 DB · 제품 모델 · 갱신 이력.
2. 데이터 구조: `Part`(동적 `SpecDefinition`) · `PriceObservation`(개정 체인, 삭제 없음) · `ProductModel`/`BomLine`(부품+사양+수량) · `MaterialCost`(파생, 불완전 시 총액 없음) · `UpdateEvent`(+스냅샷).
3. 가격 우선순위: 확정 단가 → 학습 예측 → 유사 사양 → **확인 필요(가격 없음)**. BOM 고정 단가는 해당 라인만 우선.
4. 통화·단위 무단 환산 금지, 통화 불일치는 그 라인·모델 계산 차단.
5. 비율은 "모델 재료비 합계 대비 구성비"만(분모 이름 `MATERIAL_COST_SUM`). 업무 Cost Ratio는 분모 정의 전까지 미산출.
6. 사용자에게 통계 설정(알고리즘·CV·차수·학습률·승격)을 요구하는 필드는 계약에 없음.

## Gate B 착수 전 Acting PO 확인 요청 (판정 포인트)

1. **A1 계약 동결 승인** — 특히 `MaterialCost` 불완전 규칙(총액 null)과 `PriceQuote.needs_review`(가격 null)가 업무 기대와 일치하는지.
2. **A2 미결 정책 6건**(DOMAIN_BOUNDARIES §4): 통화 환산·단위 환산·가격 유효기간·고정 단가 승인·공통 부품·유사 사양 임계. Gate B에서 확장 가능하도록 비워 두었으나, 업무 규칙이 이미 정해져 있다면 지금 확정하는 편이 재작업이 적습니다.
3. **A3 화면 구성** — 4화면·KPI·차트 구성과 "샘플 가격 추가 → 가격 갱신" 2조작 흐름 동결 여부.
4. **A5 재사용 범위** — SQLite/회귀/특징 인코딩/패키징 도구 채택과 적응 학습 라이프사이클 **미채택** 판단.

## NOT RUN (명시)

- Windows x64 Portable 패키지 빌드·실행(AC-15), 폐쇄망 실기기 검증.
- SQLite 영속화·재시작 유지·다중 프로세스 동시성.
- 대용량 성능(1,000 부품/100,000 실적), 모바일 실기기, 스크린리더.
- 실제 회사 데이터 검증(사용 금지 지시).
