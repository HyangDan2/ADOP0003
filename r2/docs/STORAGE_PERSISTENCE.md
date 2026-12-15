# WO-R2-B01-0001 — SQLite 영속화 · 거래/복원 · 운영/데모 데이터 물리 분리

- 오더: `PO-GATE_A-PASS-20261215-001` (Gate B, WO-R2-B01-0001) · 브랜치 `feat/r2-b01-wo-0001` · 베이스 `444bb3d`
- 범위: `r2/backend/storage/**`(신설) + `r2/backend/api/app.py`의 저장소 바인딩 + `tests/r2/`
- 계약 변경 없음: `/api/v2` 23 paths / 26 operations, entity·DTO 동결 그대로입니다. 화면·`pricing.py`·`costing.py`·`mock/**`는 손대지 않았습니다.
- R1.x(`backend/`, `tests/` 중 `tests/r2` 제외) **0줄 수정**: `git diff 20e96fc HEAD -- backend tests ':!tests/r2'` 결과 없음.

## 1. 무엇이 바뀌었나

| 항목 | Gate A (참조 서비스) | 이번 작업 |
|---|---|---|
| 상태 보관 | 프로세스 메모리(dict/list), 재시작 시 초기화 | SQLite 파일, 재시작 후 그대로 |
| 저장 대상 | fixture 로드 결과 | 부품 · 사양 정의 · 가격 실적 · 제품 모델 · BOM · 학습 가중치 · 갱신 이력 · 스냅샷 · undo |
| 쓰기 | 즉시 메모리 반영 | 연산 1건 = 트랜잭션 1건(`BEGIN IMMEDIATE … COMMIT`) |
| 실패 시 | (해당 없음) | 롤백 + 엔진 상태를 파일에서 재적재 (부분 반영 없음) |
| 데이터 경로 | 구분 없음 | demo(합성) / ops(운영) **파일·디렉터리 분리**, 교차 오염 차단 |
| 이력 | 메모리 리스트 | 행으로 보존, 복원은 삭제 대신 `present=0` 처리 |

구현 파일:

```
r2/backend/storage/
  db.py               R-01 이식: WAL · BEGIN IMMEDIATE · SAVEPOINT · busy_timeout · thread-local 연결
  schema.py           R2 DDL + forward-only 마이그레이션 목록 (R-02 메커니즘)
  paths.py            demo/ops 경로 해석과 물리 분리 강제
  records.py          엔티티 ↔ 행 매핑, EngineState, UndoRecord
  store.py            SqliteStore — 권위 상태·원자 커밋·시드·진단
  persistent_engine.py 참조 엔진을 저장소에 바인딩 (가중치 재수화, 연산별 트랜잭션)
```

## 2. 데이터 경로와 물리 분리

```
<data_dir>/demo/adop0003-r2-demo.sqlite3     합성(샘플) 데이터 전용
<data_dir>/ops/adop0003-r2-ops.sqlite3       운영 데이터 전용
```

- `<data_dir>` = `R2_DATA_DIR`(없으면 `<repo>/var/r2`, `var/`는 gitignore 대상). 모드 = `R2_DATA_MODE`(`demo` 기본) 또는 `create_app(data_mode=...)`.
- 분리 강제 3중 장치:
  1. `StoragePaths.resolve()` — 두 경로가 같은 파일/같은 디렉터리이거나 한쪽이 다른 쪽 디렉터리에 포함되면 `StoragePathError`. 모드와 디렉터리 이름이 어긋나도 거부.
  2. 파일 자신이 모드를 기록(`dataset_meta.data_mode`)하고, 다른 모드로 열면 `DataModeMismatchError`.
  3. 합성 데이터셋(`origin=sample`)은 demo 파일에만 시드 가능(`import_dataset`가 ops 모드에서 거부). demo 파일은 이미 다른 `dataset_id`가 들어 있으면 교체를 거부.
- 운영 DB는 최초 기동 시 **빈 상태**로 시작합니다(샘플 시드 없음). `health.dataset.origin`이 `sample` / `operational`로 갈립니다.
- `R2_DEMO_RESET=1`로 기동하면 demo DB를 샘플 상태로 초기화합니다(운영 DB에는 영향 없음).

## 3. 스키마 (R2 신규 DDL, R1.0 DDL 재사용 없음)

| 테이블 | 내용 | 이력 규칙 |
|---|---|---|
| `parts` | 부품(코드·분류·기준 통화/단위·상태·revision) | `present` |
| `spec_definitions` | 부품별 동적 사양 열(타입·단위·옵션·범위) | (부품에 종속) |
| `price_observations` | 확정 가격 실적 1건 = 1행(사양 해시·단가·통화·단위·적용일·출처·개정 번호·supersedes) | **행 내용 불변**, 복원 시 `present=0`+`voided_by`, 삭제 없음 |
| `products` | 제품 모델(revision 낙관적 잠금 유지) | `present` |
| `bom_lines` | 제품 리비전별 BOM 라인(부품 FK·사양·수량·단가 모드) | 리비전 바뀌면 이전 리비전 `present=0`, 이력 보존 |
| `cost_snapshots` | 갱신 전/후 재료비 스냅샷(라인 포함) | 불변 |
| `update_events` | 갱신 이력 1건(종류·상태·영향 모델·전/후 스냅샷 id) | 상태 전이만 갱신 |
| `undo_records` | 복원용 원본(관측·BOM 덤프) | 불변 |
| `pricing_models` | 부품별 학습 가중치(feature_keys·coefficients·intercept·metrics·fingerprint·trained_at) | 현재 모델 1행 |
| `pending_batch` | "샘플 신규 가격 실적 추가" 대기 배치 | 1행 |
| `dataset_meta`, `r2_meta`, `schema_migrations` | 모드·데이터셋·시드 정보, 스키마 버전 | — |

`PRAGMA foreign_keys = ON` + 실제 `REFERENCES` — 존재하지 않는 부품을 참조하는 관측/BOM 라인은 파일 수준에서 거부됩니다(테스트: `test_foreign_keys_are_enforced_by_the_file`).

## 4. 원자적 보존 (쓰기 실패/예외)

- `PersistentCostIntelligenceEngine`은 상태를 바꾸는 공개 연산(`create_part` · `register_price` · `bulk_prices` · `refresh` · `stage_scenario` · `clear_pending` · `replace_bom` · `create_product` · `restore`)을 트랜잭션 하나로 감쌉니다. 연산 → `SqliteStore.commit_state()`가 현재 상태와 파일의 차이를 같은 트랜잭션 안에서 기록 → COMMIT.
- 예외가 나면 `Database.write()`가 롤백하고, 엔진은 **파일에서 상태를 다시 읽습니다**(`reload_from_store`). 인덱스(무엇이 이미 기록됐는지)도 커밋 성공 후에만 갱신되므로, 실패한 쓰기의 흔적이 남지 않습니다.
- 중첩 호출(`refresh` → `bulk_prices`)은 savepoint가 아니라 **바깥 연산 하나로 합쳐** 한 번만 커밋합니다.
- 연결은 스레드 로컬입니다. 동기 엔드포인트는 스레드풀에서 실행되므로 읽기는 WAL 스냅샷으로 동시에 처리되고, 쓰기는 `BEGIN IMMEDIATE`로 직렬화되며 잠금 대기는 `busy_timeout`(기본 15초)이 흡수합니다.
- 증거(테스트):
  - `test_failed_write_rolls_back_every_row_of_the_transaction` — 관측/스냅샷 기록 뒤 이력 기록 직전에 예외 주입 → 행 수·이력·최신 단가·모델 총액 불변, `integrity_check=ok`, 재시도는 정확히 1회 반영(개정 번호 연속).
  - `test_failed_restore_leaves_state_and_history_untouched` — 복원 중 예외 주입 → `present` 카운트·총액·이력·복원 가능 여부 모두 불변, 재시도 성공.
  - `test_a_restored_price_fact_is_retired_not_deleted` — 복원은 삭제가 아니라 `present=0`+`voided_by`(복원 이벤트 id)로 처리, 행 수 불변.

## 5. 재시작 증빙

두 가지 수준으로 확인했습니다.

1. **테스트(새 인스턴스 재오픈)** — `tests/r2/test_storage_persistence.py`
   - `test_restart_keeps_parts_specs_prices_products_and_bom` : 부품 100·사양 스키마·최신 단가·개정 체인·제품 8·BOM/라인 단가·대시보드 KPI/추이 동일
   - `test_restart_reuses_the_stored_weights_instead_of_retraining` : `trained_at`·`model_id`·계수·관측 수 동일(재학습이면 시각이 바뀜)
   - `test_restart_keeps_update_history_snapshots_and_restore_material` : 이력·전/후 스냅샷·복원 가능 상태 동일
   - `test_restore_after_restart_returns_the_previous_totals` : 재시작 후 복원 → 갱신 전 총액으로 회귀
   - `test_staged_sample_batch_survives_restart_and_still_refreshes` : 대기 샘플 배치가 재시작 후에도 남아 가격 갱신으로 이어짐
   - `test_bom_change_persists_and_keeps_the_previous_revision` : BOM 교체가 리비전 단위로 저장되고 이전 리비전 라인은 `present=0`으로 남음, 재시작 후 동일한 라인 단가·총액
   - `test_demo_reset_restores_the_sample_state` : 사용한 demo DB를 샘플 초기화(`R2_DEMO_RESET`)해도 참조 무결성 오류 없이 기준 상태로 복귀
2. **실제 프로세스 2회 기동** — `r2/docs/evidence/storage_restart_check.py` → `r2/docs/evidence/storage-restart-evidence.json`
   - uvicorn을 실제로 띄워 `가격 등록 → S-01 대기 → 가격 갱신(UPD-…-002, 영향 3모델)` 후 SIGTERM, 같은 데이터 디렉터리로 재기동.
   - 재기동 후 동일: 데이터셋 카운트, 제품 총액, 갱신 이력, 가격표, 제품 라인 단가/근거, 대시보드 KPI·제품별 총액, 스냅샷 총액, 학습 가중치(`trained_at` 값이 재기동 전과 동일 — 재학습했다면 값이 바뀜). 복원 후 총액은 갱신 전 값과 일치(갱신 후 값과는 다름).

## 6. 재사용 (R-01/R-02/R-03)와 금지 사항

| 재사용 | 출처(핀 SHA `20e96fc`) | R2 적용 방식 |
|---|---|---|
| R-01 SQLite 접속·트랜잭션 | `backend/modules/data/db.py` | **방식 그대로 이식**(`r2/backend/storage/db.py`). WAL·BEGIN IMMEDIATE·SAVEPOINT·busy_timeout·thread-local·UTC ISO 마이크로초. 달라진 점은 실행할 DDL을 주입받는다는 것뿐 |
| R-02 forward-only 마이그레이션 러너 | `backend/modules/data/schema.py` + `Database.migrate` | 메커니즘(`Migration` dataclass + `schema_migrations` + 재실행 idempotent)만 채택, DDL은 R2 신규 |
| R-03 스냅샷·복원 패턴 | `backend/modules/data/engine.py`(스냅샷 부분) | 전/후 `CostSnapshot` + undo 레코드 + `kind=restore` 이벤트, 원 이벤트 `rolled_back` — Gate A 흐름을 SQLite로 |

금지 사항 준수:
- R1.0 DDL(`projects`/`factors`/`responses`/`combinations`/`measurements`) 재사용·가격 데이터 강제 변환 없음 — R2 테이블만 생성.
- R1.1 `feat/r1.1-engine-intelligence`·PR #2 미참조.
- `r2/` 코드에서 `backend` import 0건(테스트 `test_r2_code_does_not_import_the_frozen_r1_tree`). R1.x는 읽기 전용.
- 계약(OpenAPI) 변경 없음 → `CHANGE_NOTICE`가 필요한 계약 변경 없이 Gate B 워크스트림과 병합 가능.

## 7. 실행·측정

```bash
python3 -m pytest tests/r2                                    # 63 passed (기존 42 + 신규 21)
python3 -m pytest tests/modules/data/test_persistence_concurrency.py \
                 tests/modules/data/test_snapshots_history.py \
                 tests/modules/data/test_import_export.py \
                 tests/modules/regression/test_algorithms.py \
                 tests/modules/regression/test_features.py     # 89 passed (R-01~05 재사용 자산 회귀)
python3 r2/docs/evidence/storage_restart_check.py              # 프로세스 재기동 증빙 JSON 재생성
R2_DATA_MODE=demo python3 -m uvicorn r2.backend.api.app:create_app --factory --port 8123
```

측정(합성 100부품·1,224실적, 이 개발 환경):

| 동작 | 시간 |
|---|---|
| 최초 기동(스키마 생성 + 샘플 1,224실적 시드 + 학습 92모델) | 173 ms |
| 재기동(시드 없이 가중치 재수화) | 118 ms |
| `POST /parts/{ref}/prices` (1건 커밋) | 18–19 ms |
| `POST /pricing/refresh` (3건, 3모델 재계산) | 28 ms |
| `GET /dashboard` | 38 ms |
| DB 파일 | 640 KB(+WAL), 재기동 시 WAL 체크포인트 |

## 8. 남은 위험 · NOT RUN

- **다중 프로세스 동시 쓰기**: WAL + `busy_timeout` + `BEGIN IMMEDIATE`로 설계됐으나 이번 범위에서 실측하지 않았습니다(Gate A NOT RUN 목록 유지). 한 파일에 두 인스턴스가 동시에 쓰면 마지막 writer의 인덱스 기준 diff가 다른 쪽 변경을 덮을 수 있으므로, 제품에서는 인스턴스 1개 운용(uvicorn 단일 워커)을 전제로 합니다.
- **대용량 성능**(1,000부품/100,000실적): 미측정. 커밋마다 부품·사양 정의 시그니처를 재계산하는 비용이 부품 수에 선형입니다.
- Windows Portable 패키지·폐쇄망 실기 검증(AC-15)은 WO-R2-B01-0004/Gate D 범위로 남깁니다.
- Gate A 동결 문서의 두 문장은 Gate B 통합(2026-12-15)에서 현행화했습니다: `DATA_ISOLATION_AND_MOCK_PLAN.md` §1 데이터 파일 행과 `ACCEPTANCE_MAPPING.md` AC-05/AC-09 상태(재시작 유지) — 이 문서 §5와 `evidence/storage-restart-evidence.json` 기준입니다.
