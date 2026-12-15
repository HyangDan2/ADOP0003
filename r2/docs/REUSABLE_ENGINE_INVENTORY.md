# A5 — Reusable-engine inventory (R2 B0.1)

- 재사용 기준 SHA: **`20e96fc8af5ed12cb0ef2cddc75813f50e07d953`** (branch `uat-r1.0-20e96fc`, R1.0 제품 후보, 동결)
- 오더 제약: `20e96fc`의 **독립 검증된 SQLite 및 적격 인프라만** 재사용 목록에 올리고, 그 외에는 핀된 SHA와 근거를 제시
- 이력: R1.x `backend/`·`tests/`(R2 신규 `tests/r2/` 제외)는 `20e96fc`와 **동일**
  (`git diff 20e96fc HEAD -- backend tests ':!tests/r2'` = 변경 0). 따라서 아래 수치·테스트는 Gate D에서 검증된 그 트리 그대로입니다.
- 재검증(이번 Gate A에서 부분 재실행): `python3 -m pytest tests/modules/data/test_persistence_concurrency.py tests/modules/data/test_snapshots_history.py tests/modules/data/test_import_export.py tests/modules/regression/test_algorithms.py tests/modules/regression/test_features.py` → **89 passed** (1.68s)

## 1. 적격 자산 (재사용 목록)

| # | 자산 | 고정 소스 (`20e96fc`) | 규모 | 검증 근거 | R2 적합성 판정 | R2 적용 |
|---|---|---|---|---|---|---|
| R-01 | **SQLite 접속·트랜잭션 계층** (`Database`: WAL, `BEGIN IMMEDIATE`, SAVEPOINT 중첩, busy_timeout, thread-local 연결) | `backend/modules/data/db.py` | 264 LOC | `tests/modules/data/test_persistence_concurrency.py` **11 passed** | **적격** — 도메인 무관. R2는 부품/실적/BOM/이력 테이블을 이 위에 올린다 | Gate B 이식 (방식 그대로) |
| R-02 | **forward-only 마이그레이션 러너** (`Migration` dataclass + `schema_migrations`, 재실행 idempotent) | `backend/modules/data/schema.py`(러너) + `db.py:Database.migrate` | 60 LOC 상당 | 위와 동일 + `test_projects_schema.py` | **적격(메커니즘만)** — DDL은 R2용 신규 작성 | Gate B 이식 |
| R-03 | **스냅샷·복원 패턴** (canonical payload + content hash, 스냅샷 불변) | `backend/modules/data/engine.py` (스냅샷 부분) | — | `tests/modules/data/test_snapshots_history.py` **19 passed** | **적격** — 계산 이력 되돌리기에 그대로 맞음 | Gate A에서 동등 기능을 메모리로 구현(`UpdateUndo`+`CostSnapshot`), Gate B에서 SQLite로 |
| R-04 | **Excel/CSV 입출력 기본기** (`read_rows`/`render_csv`/`render_xlsx`/`sha256_hex`, openpyxl 사용) | `backend/modules/data/transfer.py` | 392 LOC | `tests/modules/data/test_import_export.py` **39 passed** | **적격(열 매핑은 R2용 신규)** — Gate A가 별도 최소 구현을 두었고, Gate B는 이 기본기를 채택 | Gate B 이식 |
| R-05 | **선형/Ridge 회귀 솔버** (`fit_linear`: ols/ridge/lasso, 조건수·VIF 진단, 비식별 오류) | `backend/modules/regression/algorithms.py` | 420 LOC | `tests/modules/regression/test_algorithms.py` **8 passed** | **적격** — 부품별 `Price=f(사양)` 학습에 그대로 사용 | Gate B 이식 (Gate A 참조 구현은 numpy 최소해로 동일 계약 검증) |
| R-06 | **특징 인코딩·전처리기** (연속 표준화, 범주 더미(첫 수준 기준), 다항·교호작용, 결측 정책, `FittedPreprocessor` 재사용) | `backend/modules/regression/features.py` | 788 LOC | `tests/modules/regression/test_features.py` **12 passed** | **적격(어댑터 필요)** — R1.0 `Factor`/`FeatureSchemaEntry` 계약 타입을 import 하므로 R2 `SpecDefinition`으로 변환하는 어댑터가 필요. 인코딩 규칙 자체는 그대로 유효 | Gate B 이식 + 어댑터 |
| R-07 | **폐쇄망 배포 도구** (오프라인 서버, 패키지 빌더, 스모크·UI 점검·소켓 감사·네트워크 가드) | `scripts/build_rc_package.py`(259) · `scripts/offline_server.py`(125) · `scripts/rc/{rc_smoke.py 509, rc_ui_check.py 274, socket_audit.py 198, verify_offline.sh 185}` — **추가 커밋 `4a3843a`, 수정 `c142568`** | 1,550 LOC | Gate D 폐쇄망 설치·기동·핵심 흐름 17/17, UI 17/17, 비루프백 소켓 0건 (`release/CLOSURE_REPORT.md`, 증거 번들 SHA-256 `2e458c89…`) | **적격(도구)** — R2 패키지에도 동일 방법 필요. 제품 코드 아님, R2 전용 데이터 경로·스모크로 교체 | Gate D에서 적용 |

> R-07은 `20e96fc` 트리에 없고 이후 RC 커밋(`4a3843a`, `c142568`)에서 추가되었으므로 **핀 SHA를 별도로 명시**했습니다.

## 2. 조건부 (구조만 참고, 그대로 재사용하지 않음)

| 자산 | 고정 소스 | 규모 | 판정 근거 | R2 처리 |
|---|---|---|---|---|
| 적응 학습 오케스트레이션 (후보 비교·승격·롤백·가중치 진화) | `backend/modules/adaptive/` (`engine.py` 1,629 · `workflow.py` 969 · `analysis.py` 828 등, 합 6,018 LOC) | 6,018 | R2는 **사용자에게 모델 승격·전략 선택 절차를 요구하지 않는다**(WO-R2-B01-0003 §4). 내부 자동 갱신은 "신규 실적 → 학습 → 정확도 확인 → 유효 모델 적용 → 관련 모델 재계산"의 **순서만** 필요 | **미채택(설계 참고만)**. RLS는 이점이 실측으로 확인될 때만 내부 사용(오더 §3) |
| 회귀 엔진 파사드 (모델 레코드·평가·아티팩트·예측) | `backend/modules/regression/engine.py` | 1,354 | 평가·아티팩트 패턴은 유효하나, 페이로드 타입이 R1 배합비 도메인(Response/Combination)에 결합 | **부분 채택**: 평가 지표 정의·아티팩트 직렬화 관례만 참고, 코드는 R2 계약으로 재작성 |
| 데이터 엔진 파사드 | `backend/modules/data/engine.py` | 2,535 | 프로젝트·인자·응답·배합·측정 도메인 전용 | **미채택** (SQLite 계층 R-01/R-02만 채택) |
| API 배선·deps | `backend/api/*` | — | R1 v1 라우터 | **미채택** (R2 `/api/v2` 계약 사용) |

## 3. 제외 (근거)

| 제외 대상 | 이유 |
|---|---|
| R1.0 DDL 전체(`projects`·`factors`·`responses`·`combinations`·`measurements`) | 배합비 도메인. **가격 데이터로 강제 변환 금지**(CO-0005 §0). R2는 `Part`·`SpecDefinition`·`PriceObservation`·`ProductModel`·`BomLine` 신규 스키마 |
| R1.0 계약(`backend/core/contracts/`, 8,648 LOC, 45 paths) | R1 wire v1. R2는 `ADOP0003-R2-B01-CONTRACT-1`/v2 별도 동결. 혼용 시 AC-11·AC-12 위반 위험 |
| DOE 계열(`modules/data/design.py` 343, `regression/degree.py` 282, `benchmark.py` 274, `synthetic.py` 350) | 실험계획·차수 비교는 R2 범위 밖(CO-0005 §1, WO-R2-B01-0003 §4) |
| 모델 스튜디오·승격 체크리스트·Factor Manager UI(`frontend/src/screens/*`, 8화면) | R2는 4화면. "기술 설명 중심 UI 폐기" 지시 |
| R1.1 엔진 지능화 브랜치(`feat/r1.1-engine-intelligence`)·PR #2 | **미승인 후보** — 의존·머지·재핀 금지(오더 §3). 이번 작업에서 참조하지 않음 |
| R1.2 문서·계획 | REV.01로 R2 B0.1로 재분류되어 종료 |

## 4. R2 적합성 요약

- **그대로 재사용**: R-01(신뢰성 있는 SQLite 트랜잭션), R-02(마이그레이션 러너), R-03(스냅샷·복원 패턴),
  R-04(Excel/CSV 기본기), R-05(선형/Ridge 솔버), R-07(폐쇄망 도구 — 별도 핀 SHA).
- **어댑터 필요**: R-06(특징 인코딩 — 계약 타입 변환).
- **미채택**: 적응 학습 라이프사이클, R1.0 DDL/계약/API, DOE 계열, R1.1 브랜치.
- 재사용해도 **R2 계약은 바뀌지 않습니다**: 엔진 내부만 교체되고 `/api/v2` 응답 형태와 경계 규칙은 Gate A 그대로입니다.

## 5. 검증 재현

```bash
cd /workspace/repos/ADOP0003
git rev-parse 20e96fc            # 20e96fc8af5ed12cb0ef2cddc75813f50e07d953
git diff --stat 20e96fc HEAD -- backend tests ':!tests/r2'   # (빈 출력 = 동일)
python3 -m pytest tests/modules/data/test_persistence_concurrency.py \
                 tests/modules/data/test_snapshots_history.py \
                 tests/modules/data/test_import_export.py \
                 tests/modules/regression/test_algorithms.py \
                 tests/modules/regression/test_features.py -q   # 89 passed
```
