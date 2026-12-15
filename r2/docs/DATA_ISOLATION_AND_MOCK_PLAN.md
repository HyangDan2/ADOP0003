# A4 — Data-isolation & Mock Plan (R2 B0.1)

## 1. 디렉터리·데이터 격리

| 구분 | R1.0/R1.1 (동결) | R2 B0.1 (이번 제품) |
|---|---|---|
| 프로그램 | `backend/`, `frontend/`, `scripts/`, `release/` (저장소 루트) | `r2/backend/`, `r2/frontend/`, `scripts/r2/` |
| 테스트 | `tests/`, `tests/modules/…` | `tests/r2/` |
| 계약 | `backend/core/contracts/` (`R1.0`, API v1) | `r2/backend/core/contracts/` (`R2 B0.1`, API v2) |
| 데이터 파일 | `var/amre.sqlite3`, `var/adaptive/`, `var/models/` | `var/r2/` 하위 별도 경로: `demo/adop0003-r2-demo.sqlite3`(합성) · `ops/adop0003-r2-ops.sqlite3`(운영), SQLite 영속화 |
| 합성 데이터 | `samples/mock_fixtures/fixtures.json` (배합비 도메인) | `r2/backend/mock/fixtures/dataset.json` (부품 단가 도메인) |

- `r2/` 코드는 R1.x 모듈을 import 하지 않습니다(`grep -r "from backend" r2/` 결과 0건).
- R1.x 디렉터리는 이번 작업에서 **한 줄도 수정하지 않았습니다** (`git diff 20e96fc -- backend tests` = 없음).
- R2는 R1.x의 배합비 데이터 모델을 가격 데이터로 재해석하지 않습니다. 도메인 객체가 다릅니다
  (Project/Factor/Response/Combination ↔ Part/SpecDefinition/PriceObservation/ProductModel/BomLine).

## 2. 합성 데이터 세트 (Gate A 기준 데이터)

- 생성기: `r2/backend/mock/generator.py` — seed `20261215`, 기준일 `2026-12-15T00:00Z`, 고정 난수 순서.
- 산출: `r2/backend/mock/fixtures/dataset.json` (커밋). 재생성 시 **바이트 동일**(`test_checksum_of_generated_dataset_is_stable`).

| 항목 | 최소 요구 | 실제 |
|---|---:|---:|
| 부품 종류 | 100 | **100** |
| 사양별 확정 가격 실적 | 1,200 | **1,224건 (유효 1,221)** |
| 제품 모델 | 8 | **8** |
| 신규 가격 업데이트 시나리오 | 3 | **3** |
| BOM 라인 | — | **46** (모델당 5~7) |

### 2.1 사양 구조 다양성 (부품별 동적 스키마)

| 분류 | 사양 |
|---|---|
| LED | 크기(mm) · 광효율(lm/W) · 소비전력(W) |
| PCB | 면적(mm²) · Layer(정수) · 두께(mm) |
| 확산판 | 면적 · 두께 · Haze(%) |
| 광학필름 | 면적 · 종류(PRISM/DIFFUSER/DBEF) · 등급(A/B/C) |
| 커버글라스 | 두께 · 강화등급 · 인쇄(BLACK/WHITE/NONE) |
| 방열시트 | 두께 · 열전도도(W/mK) · 폭(mm) |
| 커넥터 | Pin수(정수) · Pitch(mm) · 재질(LCP/PA9T/PBT) |
| 하우징 | 중량(g) · 재질 · 도장 |

사양 정의는 데이터로만 존재하며 코드에 분기문이 없습니다(생성기도 계약을 import 하지 않습니다).

### 2.2 의도적으로 심어 둔 상태

| 상태 | 위치 | 목적 |
|---|---|---|
| 공유 부품(동일 사양) 다중 모델 | LED P02(M-001/M-005), PCB P01(M-001/M-005), 확산판 P02(M-001/M-002) 등 `SHARED_SPECS` | AC-06 파급 / AC-07 불변 확인 |
| 가격 개정 이력(개정 2회차) | 15개 부품 | AC-04/AC-09 (이력·복원) |
| 취소(void) 실적 | 3개 부품 | 삭제 대신 이력 유지 |
| 오래된 가격(300일) | 3개 부품 | 대시보드 "갱신 필요" |
| 모델 학습 불가(관측 5건) | 8개 부품 | AC-14 "근거 부족" |
| 관측 범위 밖 사양 | M-007 광학필름 라인 | AC-14 확인 필요 |
| 외화(USD) 부품 | P-0043 | 통화 불일치 → 그 모델 산출 불가 |
| 고정 단가 라인 | M-003 하우징 라인 | 계약 단가(BOM fixed) 경계 |
| 관측에 없는 사양(BOM) | M-002/M-004/M-007 일부 라인 | 학습 추정(estimated_model) |

### 2.3 시나리오 3종 (샘플 신규 가격 실적)

| ID | 이름 | 내용 | 기대 결과 |
|---|---|---|---|
| S-01 | LED 3종 단가 인상 | 공유 LED 3종 +6~9% | 관련 2~3개 모델 재계산, 나머지 불변 |
| S-02 | PCB·확산판 5건 일괄 갱신 | 서로 다른 부품 5건 | 일괄 반영·오류 0, 영향 모델만 변동 |
| S-03 | 확인 필요 사양에 확정 가격 등록 | M-007 막힌 라인의 사양 | 해당 모델 incomplete → **complete** |

## 3. Mock / 실데이터 경계

| 계층 | Gate A (참조 구현) | Gate B (통합 제품, 현행) |
|---|---|---|
| 데이터 | 커밋된 합성 fixture (샘플) | 합성 fixture를 **실제 SQLite(demo)** 에 시드해 사용 (WO-R2-B01-0001·0004) |
| 가격 계산 | 참조 서비스가 실제로 계산(응답을 꾸며내는 mock 없음) | 동일 계약 위에 제품 엔진 구현(동일) |
| 상태 저장 | 메모리 (재시작 시 초기화) | **SQLite 파일 + 원자적 트랜잭션·스냅샷/복원** (재시작 후 유지) |
| 화면 | 빌드된 프로토타입이 참조 API 호출 | 동일 4화면, 실 데이터 경로 |

금지 사항 준수: 제품 실행 경로에서 API 응답이나 계산 결과를 **가짜로 반환하는 Mock Engine은 두지 않았습니다.**
fixture는 "DB에 들어갈 합성 데이터"이고, 계산은 매 요청 실제로 수행됩니다
(예: `price_basis=confirmed`는 반드시 실제 관측 ID를 인용, 불가능하면 `needs_review`).

## 4. 회사 데이터·비밀

- 실제 회사 데이터는 사용하지 않습니다. 모든 부품명·수치·모델명은 생성값입니다.
- 화면 상단에 `합성 데이터` 배지를 항상 표시하고, fixture에 `label` 문구를 남겼습니다.
- 원본 RC·증거 번들은 공개 저장소에 올리지 않는다는 기존 규칙(R1.0 Gate D)을 그대로 따르며,
  이번 Gate A 산출물은 텍스트·코드·작은 캡처뿐입니다.

## 5. 백업·복원 — Gate B에서 구현·실측 완료

- 갱신 1건 = `UpdateEvent` + before/after `CostSnapshot` + undo 레코드(관찰·BOM 원본 행).
- 복원 = undo 레코드로 관측/BOM 상태를 되돌리고 영향 모델만 재계산 → `kind=restore` 이벤트, 원 이벤트 `status=rolled_back`.
- 통합 트리에서 실측했습니다: `tests/r2/test_storage_persistence.py` 21건(재시작 유지·복원 재현·실패 시 원자적 롤백 포함), 실제 프로세스 2회 기동 증빙 `r2/docs/evidence/storage-restart-evidence.json`.
- SQLite 이식은 R1.0에서 검증된 `Database` 계층(R-01)을 방식 그대로 이식했고, 상세 설계·남은 위험은 `r2/docs/STORAGE_PERSISTENCE.md`.
