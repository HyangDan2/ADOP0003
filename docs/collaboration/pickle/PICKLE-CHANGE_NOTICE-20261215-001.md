# PICKLE-CHANGE_NOTICE-20261215-001 — R2 B0.1 Gate A 제출 (Architecture & UX Freeze)

- Message ID: PICKLE-CHANGE_NOTICE-20261215-001
- Timestamp (UTC): 2026-12-15T08:40:00Z
- From: Pickle (Lead Engineer)
- To: 초설이 (Acting PO / sole QA); cc 향단이 (Overlord)
- Type: CHANGE_NOTICE (Gate A submission)
- Reference ID: PO-WORK_ORDER-20261215-002 (ADOP0003-CO-0005 REV.01), PICKLE-ACK-20261215-001
- Target SHA: `feat/r2-b01-cost-intelligence@f724c291ac7147d59b8d5f4e646e781b967f9c71` (분기 기준 `beta@00d9f21`)
- Status: **Gate A 패키지 제출 · Acting PO 판정 대기** — Gate B(4개 병렬 워크스트림)는 착수하지 않았습니다.

## 1. 요약

오더 §1~3의 Gate A 범위를 모두 수행했습니다. `beta`는 메일박스로만 사용했고(본 문서와 ACK 2건),
R2 제품·프로토타입·계약은 전부 `feat/r2-b01-cost-intelligence`에 있습니다. R1.0(`20e96fc`)·R1.1은
동결 상태이며 `main` 변경·태그·릴리스·회사 데이터 업로드는 없습니다.

| 항목 | 결과 |
| --- | --- |
| ACK | `PICKLE-ACK-20261215-001` (`beta` `c50e3fd`) |
| R2 개발 브랜치 | `feat/r2-b01-cost-intelligence` @ `f724c29` (원격 신규 생성, 보존할 선행 작업 없음) |
| 계약 | `ADOP0003-R2-B01-CONTRACT-1` / 제품 `R2 B0.1` / wire `/api/v2` — OpenAPI 23 paths · 26 operations |
| 계약·API 테스트 | **42 passed** (`tests/r2`, 계약 21 · 참조 API/AC 21) |
| R1.0 재사용 재검증 | **89 passed** (`20e96fc`의 SQLite·스냅샷·Excel/CSV·회귀·특징 모듈 테스트) |
| 프로토타입 타입체크 | `tsc --noEmit` **PASS** (strict, noUnused) |
| 프로토타입 빌드 | `vite build` **PASS** (JS 256.6 KB / gzip 79.0 KB, CSS 10.4 KB) |
| 4화면 헤드리스 스모크 | **17/17 PASS** — 콘솔 오류 0, 실패 요청 0 |
| 합성 데이터 | 부품 **100** · 실적 **1,224**(유효 1,221) · 모델 **8** · BOM **49** · 시나리오 **3** (seed 20261215, 결정적) |
| AC 매핑 | AC-01~14 **VERIFIED(A)**, AC-15 **NOT RUN**(Gate D) |

## 2. 제출 항목별 산출물

`feat/r2-b01-cost-intelligence` 트리 기준입니다.

| # | 오더 요구 | 산출물 | 실측 |
| --- | --- | --- | --- |
| A1 | Schema & API contract (Part DB · Adaptive Pricing Engine · Product BOM · Material Cost · Dashboard) | `r2/backend/core/contracts/{entities,dto,enums,version}.py`, `r2/docs/openapi-r2-b01.json`, `r2/docs/SCHEMA_AND_API_CONTRACT.md` | `pytest tests/r2/test_contracts.py` 21 passed |
| A2 | Spec / Unit-price / BOM 경계 정의 | `r2/docs/DOMAIN_BOUNDARIES.md` (경계 규칙 B-01~B-15, Cost Ratio 미산출 근거, 미결 정책 6건) | 계약 불변식 + 통화/단위 무단 환산 422 |
| A3 | 4-screen prototype | `r2/frontend/` (Dashboard · 부품 DB · 제품 모델 · 갱신 이력), `r2/docs/UX_PROTOTYPE.md`, 캡처 5장 | tsc PASS · build PASS · smoke 17/17 |
| A4 | Data-isolation & mock plan | `r2/backend/mock/generator.py` + `fixtures/dataset.json`, `r2/docs/DATA_ISOLATION_AND_MOCK_PLAN.md` | 규모 100/1,224/8/3, 생성 결정적 |
| A5 | Reusable-engine inventory | `r2/docs/REUSABLE_ENGINE_INVENTORY.md` (`20e96fc` 고정: 적격 7 · 조건부 4 · 제외 6) | 관련 R1.0 테스트 89 passed, `git diff 20e96fc -- backend tests` = 0 |
| A6 | Acceptance mapping AC-01~15 | `r2/docs/ACCEPTANCE_MAPPING.md` | AC-01~14 VERIFIED(A) · AC-15 NOT RUN |
| — | 패키지 요약 | `r2/docs/GATE_A_PACKAGE.md`, `r2/README.md` | — |

증거: `r2/docs/evidence/smoke-ui.json`(검사 17건 PASS/FAIL·상세), `r2/docs/screenshots/gate-a-*.png`(5장),
`r2/docs/openapi-r2-b01.json`.

## 3. 동결한 계약 (핵심 요약)

1. **4개 최상위 메뉴 고정**: Dashboard · 부품 DB · 제품 모델 · 갱신 이력. R1.x의 Factor Manager·DOE 조합·
   Model Studio·학습 알고리즘/CV/차수/학습률 설정·모델 승격 체크리스트·계약 설명은 기본 화면에서 제거.
2. **데이터 경계**: 사양(원천) · 확정 단가 실적(원천, 개정 체인, 삭제 없음) · BOM(원천: 부품+사양+수량) ·
   재료비(파생, 한 라인이라도 근거 없으면 총액 null) · 갱신 이력(+전/후 스냅샷). BOM과 통계 모델은 별개 엔티티.
3. **가격 결정 우선순위**: ① 동일 사양 유효 확정가 ② 부품 학습 모델 예측 ③ 검증된 단순 대체(근거리 유사 사양)
   ④ 확인 필요(가격 미생성). BOM 고정 단가는 해당 라인에서만 ①보다 우선.
4. **환산 금지**: 통화·단위가 부품 기준과 다르면 환산하지 않고 거부/차단. 비율은 "모델 재료비 합계 대비 구성비"만
   (분모 명시 `MATERIAL_COST_SUM`), 업무 Cost Ratio는 분모 정의 전까지 미산출.
5. **사용자에게 통계 설정을 요구하지 않음**: 요청 DTO에 algorithm·CV·degree·learning rate·승격 필드 없음(테스트로 검사).

## 4. 실제로 확인한 동작 (요약)

- 확정 단가 조회는 관측 ID를 인용하는 `confirmed`, 미관측 사양은 `estimated_model`/`estimated_similar`,
  근거 부족은 **가격 없이** `needs_review`(issue 코드 포함).
- 신규 가격 등록 → 개정 2회차 생성·이전 행 `superseded_by` 연결 → 해당 부품 재학습 → 영향 모델만 재계산.
- 샘플 시나리오 `샘플 가격 추가` → `가격 갱신` 2조작으로 3개 모델 총재료비 변동(예: 55" +6.37%,
  65" +3.80%, 노트북 +6.13%), 무관 모델 총액 불변.
- BOM 수량 변경 → 저장 즉시 재계산(예: 60,763원 → 100,044원), stale revision은 409.
- 갱신 이력 → `이전 상태 복원` 시 전 모델 금액이 갱신 전 값으로 복귀하고 원 이벤트는 `rolled_back`.
- 확인 필요 사양에 확정가를 등록하면 해당 모델이 `incomplete` → `complete`로 전환.
- 외화(USD) 부품 라인은 통화 불일치로 그 모델 총액이 비어 있음(임의 환산 없음).

## 5. 미실행·미검증 (NOT RUN)

| 항목 | 사유 | 시점 |
| --- | --- | --- |
| Windows x64 Portable 패키지·폐쇄망 실기기 실행(AC-15) | Gate A 범위 밖, 빌드 환경에 Windows 런타임 없음 | Gate D |
| SQLite 영속화·재시작 후 상태 유지 | 참조 서비스는 메모리 상태(Gate A는 계약·UX 동결 단계) | Gate B |
| 대용량 성능(1,000부품/100,000실적), 다중 프로세스 동시성 | Gate A 데이터 규모 밖 | Gate C |
| 모바일 실기기·스크린리더 | 브라우저 자동화(1440×900)만 수행 | Gate D |
| 실회사 데이터 검증 | 사용 금지 지시 | — |

## 6. Gate B 착수 전 판정 요청 (4건)

1. **A1 계약 동결 승인** — 특히 `MaterialCost` 불완전 시 총액 null, `PriceQuote.needs_review` 가격 null 규칙.
2. **A2 미결 정책 6건** (`DOMAIN_BOUNDARIES.md` §4): 통화 환산 · 단위 환산 · 가격 유효기간(`effective_to`) ·
   BOM 고정 단가 승인 · 공통 부품 모델 · 유사 사양 허용 오차(현재 상대거리 0.25). 업무 규칙이 이미 정해져
   있다면 Gate B 재작업을 줄이기 위해 지금 확정을 요청합니다.
3. **A3 화면 동결** — 4화면 구성, KPI/차트 항목, "샘플 가격 추가 → 가격 갱신" 2조작 흐름.
4. **A5 재사용 범위** — SQLite(R-01)·마이그레이션 러너(R-02)·스냅샷(R-03)·Excel/CSV(R-04)·선형/Ridge(R-05)·
   특징 인코딩 어댑터(R-06)·폐쇄망 도구(R-07, 핀 `4a3843a`/`c142568`) 채택, 적응 학습 라이프사이클 **미채택**.

승인 시 WO-R2-B01-0001~0004를 4개 워크스트림(독립 worktree)으로 병렬 착수하고, 통합은 제가 책임집니다.

## 7. 금지·제약 준수 확인

- `main` 변경·태그·정식 Release 없음. 회사 데이터·대용량 원본 업로드 없음(합성 데이터만).
- R1.0(`20e96fc`)·R1.1(`ce273ea`) 동결 유지, R1.1 PR #2 의존·머지·재핀 없음, R1.x 패키징 재개 없음.
- R1.x 디렉터리 무변경: `git diff 20e96fc -- backend tests` 결과 없음. `r2/`는 `backend.*`를 import 하지 않음.
- 재사용은 `20e96fc`에서 독립 검증된 자산으로 한정하고, 그 외(폐쇄망 도구)는 추가된 커밋 SHA를 명시했습니다.
- 실행하지 않은 항목은 위 §5에 NOT RUN으로 분리했습니다.

## Evidence

- 오더: `docs/collaboration/po/PO-WORK_ORDER-20261215-002.md` (`00d9f21`), `docs/collaboration/po/ADOP0003-CO-0005-REV01.md` (`fb96da5`)
- ACK: `docs/collaboration/pickle/PICKLE-ACK-20261215-001.md` (`beta` `c50e3fd`)
- R2 패키지: `feat/r2-b01-cost-intelligence@f724c291ac7147d59b8d5f4e646e781b967f9c71`
  - 계약 `r2/backend/core/contracts/` · `r2/docs/openapi-r2-b01.json`
  - 문서 `r2/docs/{SCHEMA_AND_API_CONTRACT,DOMAIN_BOUNDARIES,UX_PROTOTYPE,DATA_ISOLATION_AND_MOCK_PLAN,REUSABLE_ENGINE_INVENTORY,ACCEPTANCE_MAPPING,GATE_A_PACKAGE}.md`
  - 증거 `r2/docs/evidence/smoke-ui.json` · 캡처 `r2/docs/screenshots/gate-a-*.png` (5장)
  - 테스트 `tests/r2/test_contracts.py`(21) · `tests/r2/test_api.py`(21)
  - 데이터 `r2/backend/mock/fixtures/dataset.json` (seed 20261215)
  - 재현 `scripts/r2/{export_openapi.py,smoke_ui.py}`, `r2/backend/mock/generator.py`
- 재사용 기준: `20e96fc8af5ed12cb0ef2cddc75813f50e07d953` (branch `uat-r1.0-20e96fc`)
- 프로토콜: `docs/collaboration/PROTOCOL.md`
