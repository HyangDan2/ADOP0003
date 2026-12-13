# WO-0001 — Data & Combination Engine (기술 문서)

- 소유: Subagent A · 통합: Lead Engineer(Pickle) · 계약: `backend/core/contracts` (R1.0, 변경 없음)
- 구현: Python 3.11+ / SQLite(파일 DB, WAL) / Pydantic / openpyxl — LLM·외부 API·인터넷 없이 폐쇄망에서 단독 실행
- 코드: `backend/modules/data/` · 테스트: `tests/modules/data/`
- 계약 대응: `DataEngineProtocol` 31개 메서드를 **이름·파라미터명·keyword-only 표기까지 동일**하게 구현 (`tests/modules/data/test_protocol_conformance.py`)

## 1. 구성

| 파일 | 역할 |
| --- | --- |
| `engine.py` | `SqliteDataEngine` — `DataEngineProtocol` 구현, D01~D05 오케스트레이션 |
| `db.py` | SQLite 연결(스레드별), WAL·busy_timeout·foreign_keys, `BEGIN IMMEDIATE` 트랜잭션, 중첩 SAVEPOINT, 마이그레이션 실행 |
| `schema.py` | DDL(정규화 테이블·CHECK·부분 UNIQUE 인덱스·불변 트리거)와 forward-only 마이그레이션 목록 |
| `repositories.py` | SQL만 담당. row ↔ 계약 엔티티 매핑, 페이지네이션 쿼리 |
| `design.py` | 후보값 산출, Cartesian product, RANDOM/LATIN_HYPERCUBE, 규모 추정·경고, 제외 규칙 평가 |
| `transfer.py` | CSV/XLSX/JSON 파싱·렌더링, 와이드 테이블, 컬럼 매핑, 템플릿 생성 |
| `validation.py` | `DatasetValidationReport` 생성(라이브 데이터 / 스냅샷 payload 공용) |
| `datatypes.py` | 계약 밖 확장 helper용 값 객체(설계 추정, 제외 규칙, 미리보기, 이력, 학습 프레임) + `EngineHooks` |
| `sample.py` | 합성 샘플 프로젝트 생성기(고정 시드, 도메인 중립) |
| `cli.py` | 폐쇄망 오프라인 CLI(init/demo/template/export/import/preview/validate/history/snapshot/train-frame/summary) |

계층 원칙: API 라우터·mock·FastAPI를 **import 하지 않는다**(테스트로 강제). SQL은 `repositories.py` 밖으로 나오지 않는다.

## 2. DB 스키마와 제약

| 테이블 | 핵심 제약 |
| --- | --- |
| `projects` | `revision`(데이터 변경 카운터), `created_at ≤ updated_at`은 엔티티 validator가 보장 |
| `factors` / `factor_levels` | `UNIQUE(project_id, name)`, `UNIQUE(factor_id, label)`, 범주형=레벨 필수·연속형=범위 필수 CHECK |
| `responses` | `UNIQUE(project_id, name)`, constraint_type 4종 CHECK |
| `combinations` / `combination_values` | 안정 ID(PK), `excluded ⇒ exclusion_reason NOT NULL` CHECK, 값은 REAL/TEXT 중 정확히 하나 |
| `measurements` / `measurement_repeats` | provenance CHECK(ACTUAL은 value 필수·model 금지 / PREDICTED는 model 필수 / MISSING은 value·model 금지), **부분 UNIQUE 인덱스 `ux_measurements_actual (combination_id, response_id) WHERE value_type='ACTUAL'`** |
| `dataset_snapshots` | canonical payload 원문 + `content_hash`, `BEFORE UPDATE` 트리거로 **불변** |
| `change_history` | append-only(`BEFORE UPDATE` 트리거), 프로젝트 revision 스냅숏 기록 |
| `schema_migrations` / `engine_meta` | 마이그레이션 버전, 엔진 스키마 버전 |

- `PRAGMA foreign_keys=ON`, `journal_mode=WAL`, `busy_timeout=15s`(환경변수 `AMRE_SQLITE_BUSY_TIMEOUT_MS`), `synchronous=NORMAL`.
- 모든 시각은 timezone-aware UTC ISO-8601(마이크로초 고정) → 문자열 정렬이 시간순.
- 마이그레이션은 버전별 문장 목록을 `BEGIN IMMEDIATE` 안에서 적용하고 `schema_migrations`에 기록 → 재실행 안전.

## 3. 요구사항 대응 (D01~D05)

### D01 프로젝트·인자
- 프로젝트 CRUD, 인자·레벨·응답 동적 추가/수정/삭제. 개수·수준 수 하드코딩 없음(테스트: 3인자 12조합, 5인자 108조합, 50×20×10 후보 10,000).
- 범주형은 `level_id`로 저장(라벨 변경에도 배합 참조 유지), 연속형은 `range{min,max,step}` + `discrete_values`.
- 사용 중인 레벨 삭제는 `CONFLICT`, 조합이 존재하는 인자 삭제는 `CONFLICT`. 모델 참조 여부는 `EngineHooks.factor_referenced`로 위임(계약에 모델 저장소가 없으므로).
- 인자 범위를 줄여 기존 배합 값이 범위를 벗어나면 변경은 허용하되 `change_history`에 경고 문구를 남기고, `validate_dataset`이 `out_of_range_factor` ERROR로 보고한다.

### D02 조합
- Cartesian product는 `itertools.product` + `islice`로 지연 생성(후보 10,000,000 초과 곱은 조기 중단).
- `RANDOM`/`LATIN_HYPERCUBE`: 범주형은 균형 배정, 연속형(이산값·step 없음)은 범위 전체에서 표집(LHS는 층화). 중복 행은 제거하고 LHS는 12회 재시도로 요청 규모에 근접시킨다.
- 안정 ID: `cmb_ + SHA-256(project_id + canonical factor_values)[:20]` (`contracts.ids.combination_id` 그대로 사용) → 재생성 시 중복 0.
- 제외: `update_combination`/`bulk_update_combinations`(사유 필수) + 규칙 기반 `apply_exclusion_rules()`(확장 helper, 기본 `dry_run=True`).
- 규모 사전계산·경고: `estimate_design()` → 후보 수, 값 개수, 절단 여부, 예상 측정 수, 경고 코드(`design_truncated`, `design_large`, `no_factors`, `no_responses`, `custom_via_import`). 생성 시 `truncated` 플래그와 경고가 이력에 남는다.
- 페이지네이션: `query_combinations`는 `{items,total,limit,offset}`을 SQL `LIMIT/OFFSET`+`COUNT(*)`로 처리(5,000조합에서 offset 4,900 조회 0.01s). 대량 쓰기는 SAVEPOINT 배치·`executemany`로 처리.

### D03 측정값
- `ActualMeasurement`/`PredictedMeasurement`/`MissingMeasurement` discriminated union 그대로 사용. 엔진도 저장 전 `model_validate`로 재검증.
- ACTUAL: `value` 또는 `repeats` 필수, 둘 다 있으면 `value == mean(repeats)`(1e-6) 요구. 반복 측정은 `repeats`(최대 100)로, 평균은 `effective_value`.
- ACTUAL 중복(같은 배합·응답)은 **DB 부분 UNIQUE 인덱스**가 최종 판정 → 동시 요청에서도 정확히 1건만 성공(8스레드 테스트).
- PREDICTED: `model_version_id` 필수, `mdl_...` 형식 검증. `EngineHooks.model_scope`가 주입되면 모델 존재·프로젝트 일치·해당 응답 예측 여부까지 확인. **PREDICTED는 ACTUAL로 승격 불가**(UPDATE 경로가 value_type·model_version_id를 바꾸지 않음, 테스트).
- MISSING: value 금지, `missing_reason` 허용. 같은 (배합,응답) MISSING은 import에서 중복 생성하지 않는다.
- 측정 이력: 생성/수정/삭제마다 `change_history`에 before/after JSON 기록 → `get_measurement_history()`.
- 학습 데이터 격리: `build_training_frame()`은 ACTUAL만 담고(평균값 사용), PREDICTED는 개수만 세어 버린다. `select_predicted=false` 스냅샷은 PREDICTED를 payload에서 제외한다.

### D04 Import / Export
- 포맷: CSV(UTF-8, BOM 없음), XLSX(openpyxl), JSON(rows 형식·combinations 형식 모두). 와이드 컬럼 규격은 `docs/architecture/DATA_FORMAT.md` 그대로.
- `column_mapping`(외부 컬럼명 → 계약 이름), `dry_run`, `create_snapshot=true` 기본.
- 행 단위 오류 식별: `ValidationIssue.row_index` + `code`(`missing_factor_value`, `invalid_factor_value`, `invalid_value_type`, `invalid_response_value`, `invalid_missing_value`, `duplicate_actual_skipped`, `duplicate_missing_skipped`, `predicted_row_without_model`, `exclusion_reason_missing`).
- `preview_import()`(확장 helper): 감지/매핑/미매핑 컬럼, 신규·기존 배합 수, 예상 측정 수, 중복 ACTUAL 수, 행별 파싱 결과(상태·배합 ID·값·이슈) 제공.
- `build_import_template()`: 프로젝트 인자·응답으로 헤더를 만들고 예시 행 1개(측정값은 비움)를 붙인다. `header_only` 옵션.
- 내보내기: ACTUAL > PREDICTED > MISSING 우선순위로 셀당 1개, `include_predicted`/`include_excluded` 옵션, `sha256`은 **실제 파일 바이트** 해시.
- 왕복: CSV/XLSX/JSON 모두 export → import 시 동일 배합·측정 재현(테스트). 같은 프로젝트 재import는 ACTUAL 중복으로 전부 skip되고 데이터가 변하지 않는다.

### D05 영속화·버전
- SQLite 파일 영속(재시작 후 동일 데이터), 마이그레이션·PRAGMA 검증 테스트.
- 스냅샷: canonical payload(`project/factors/responses/combinations/measurements`) + `content_hash`(SHA-256), `counts`, 부모 스냅샷 계보, `storage_ref`(`sqlite:dataset_snapshots/{id}/payload_json`). 동일 데이터 → 동일 해시(테스트), payload 변조는 `SNAPSHOT_MISMATCH`.
- 복원: hash 검증 → 선택적 `pre-restore backup` 스냅샷 → 프로젝트 데이터 교체 → `change_history`에 이전 상태 digest와 복원 요약 기록. `dry_run` 지원.
- 변경 이력: 모든 쓰기가 `projects.revision`을 증가시키고 `change_history`(entity_type/entity_id/action/before/after/actor/revision)를 append-only로 남긴다. 프로젝트 삭제 후에도 이력은 보존된다.
- 트랜잭션: import는 조합·측정·스냅샷·이력을 한 트랜잭션으로 커밋. `register_measurements(continue_on_error=False)`는 전체 롤백.

## 4. 통합 방법 (Lead Engineer)

```python
from backend.modules.data import Database, EngineHooks, SqliteDataEngine

engine = SqliteDataEngine(
    os.environ.get("AMRE_DATA_DB", "data/amre.sqlite3"),
    hooks=EngineHooks(
        model_scope=lambda mid: regression_registry.scope(mid),      # 선택
        factor_referenced=lambda fid: regression_registry.uses_factor(fid),
        response_referenced=lambda rid: regression_registry.uses_response(rid),
        active_model=lambda pid: adaptive.get_active_model(pid).model_version_id,
    ),
)
app.state.data = engine   # mock 대체. 라우터·OpenAPI 변경 불필요.
```

- `EngineHooks`는 모두 선택이다. 비워 두면 엔진은 WO-0002/0003 없이 완전히 독립 동작하고, PREDICTED 검증은 `mdl_...` 형식까지만 확인한다(계약의 데이터 소유권을 침범하지 않기 위한 경계).
- WO-0002에 넘길 데이터는 `build_training_frame(project_id, snapshot_id=...)` 또는 `get_snapshot_payload(snapshot_id)`(hash 검증 포함)로 얻는다.
- mock의 `seed_store()`로 픽스처를 넣던 경로는 통합 시 엔진 시딩 방식으로 교체해야 한다(픽스처의 고정 ID를 보존하려면 직접 seed helper가 필요 — 이번 WO 범위 밖, Lead Engineer 판단).

## 5. 계약 밖 확장 helper

계약(OpenAPI/Protocol)을 바꾸지 않고 D02·D04·D05의 UI 요구를 채우기 위한 **모듈 내부 API**다. REST 노출이 필요하면 계약 개정 절차(additive)로 Lead Engineer가 결정한다.

`estimate_design`, `add_combination`(사용자 정의 조합, 멱등), `apply_exclusion_rules`, `preview_import`, `build_import_template`, `get_snapshot_payload`, `get_history`, `get_measurement_history`, `project_revision`, `build_training_frame`, `storage_summary`.

## 6. 기준 mock과 의도적으로 다른 점

| 항목 | mock | 이 구현 | 이유 |
| --- | --- | --- | --- |
| 저장 | 메모리 dict | SQLite(WAL, FK, 인덱스) | D05 영속·동시성 |
| ACTUAL 중복 | 사전 검사만 | 사전 검사 + 부분 UNIQUE 인덱스 | 동시 요청에서도 정확히 1건 |
| RANDOM/LHS 연속형 | 후보값(양 끝점)만 표집 | 범위 전체 표집(LHS 층화) | 설계 품질 |
| 숫자 파싱 오류 | 예외 전파(500) | 행 오류로 보고하고 skip | D04 오류 행 식별 |
| `validate_dataset(snapshot_id=...)` | live 데이터 검증 | 스냅샷 payload 검증 + hash 검증 | 스냅샷 재현성 |
| import 지표 | skip/중복 혼재 | 동일 규칙 유지하되 행별 이슈·미리보기 제공 | 추적성 |
| 스냅샷 hash | project.updated_at 포함 | `updated_at` 제외 | 동일 데이터 → 동일 hash |

## 7. 실행

```bash
# 단위·통합 테스트
python3 -m pytest tests/modules/data -q          # 176 passed
python3 -m pytest tests/contracts -q             # 153 passed (계약 무변경 확인)
python3 scripts/contract_manifest.py --check     # manifest OK (12 files)

# 오프라인 CLI
python3 -m backend.modules.data.cli --db ./data/amre.sqlite3 init
python3 -m backend.modules.data.cli --db ./data/amre.sqlite3 demo --export-dir ./out
python3 -m backend.modules.data.cli --db ./data/amre.sqlite3 validate --project <prj_...>
python3 -m backend.modules.data.cli --db ./data/amre.sqlite3 import --project <prj_...> --file ./out/dataset.csv --dry-run --preview
```

`tests/modules/data` 구성: 프로토콜 정합성, 프로젝트/스키마, 설계·제외·페이지, provenance·반복측정·이력, import/export·템플릿·미리보기, 검증 리포트, 스냅샷·복원·이력, 영속성·동시성, CLI, 그리고 **실제 FastAPI 앱에 mock 대신 이 엔진을 꽂은 HTTP 통합 테스트**(`test_api_integration.py`).

## 8. 알려진 한계

- 규칙 기반 제외, 템플릿, 미리보기는 확장 helper이며 REST operation이 없다(PO 계약 개정 필요 시 Lead Engineer 요청).
- 모델 존재·참조 검사는 `EngineHooks` 주입 시에만 동작한다(계약상 Data Engine이 모델 저장소를 소유하지 않음).
- 스냅샷 payload는 SQLite row에 JSON으로 저장한다(별도 파일 아티팩트 아님). `storage_ref`로 위치를 표기한다.
- `list_projects`는 페이지마다 프로젝트별 count 쿼리를 실행한다(≤500건 페이지 가정). 프로젝트 수천 개 규모가 되면 집계 뷰로 최적화한다.
- 프론트엔드·라우터·계약 파일은 이번 WO에서 수정하지 않았다.
