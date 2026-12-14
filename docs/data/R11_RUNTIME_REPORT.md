# R1.1 Data & Runtime 보고서 (WO-R11-0003)

- 근거 지시: `ADOP0003-CO-0003` §2 (WO-R11-0003), Gate A 판정 `ADOP0003-R11-GATE-A-APPROVAL` PASS
- 대상: `HyangDan2/ADOP0003` · 브랜치 `feat/wo-r11-0003-runtime` (anchor Gate A `35cb481`)
- 편집 경계(준수): `backend/modules/data/**`, `backend/api/**`(계약 제외), `tests/modules/data/**`,
  `tests/integration/**`, 본 문서. `backend/core/contracts/**`·`backend/modules/adaptive/**`·
  `backend/modules/regression/**`·`frontend/**`·`CONTRACT_MANIFEST.json`은 **수정하지 않았다.**
- 데이터: 합성만 사용. LLM/API/CDN 의존 0. 와이어 `contract_version` = `R1.0` 유지(가산 리비전).

## 1. 한눈에

| 항목 | 결과 |
| --- | --- |
| Gate B §6 a–g 런타임 처분 | a·e·g 런타임 부분 **구현 완료**, c의 검증단 진단 **추가**(임계값은 미확정 유지), b·d·f는 Gate A에서 계약으로 종결 |
| 권위 있는 lifecycle/registry | **단일 권위 = WO-0003 lifecycle**(adaptive state). registry는 미러 + 기동 시 reconcile(역채택·ACTIVE 1개·포인터 복구) |
| 트랜잭션(active 모델 + 예측 스냅샷) | 승격/롤백이 **한 커밋**으로 pointer·snapshot·lifecycle 기록을 기록(기존 엔진 보장) + 기동 시 두 저장소 정합·포인터 저널 |
| 영속 잡·멱등 | SQLite `request_idempotency`(마이그레이션 v2)로 `idempotency_key` 1개 → 잡 1개. 스레드 경합·재시작 모두 검증 |
| 크래시 복구 | 기동 시 `RUNNING` 잡 → `FAILED(INTERRUPTED)`, 활성 모델·예측 스냅샷 불변. 미완료 멱등 예약 정리 |
| 마이그레이션 | SQLite v1→v2(가산, 데이터 보존), registry 문서 v1(R1.0)→v2(R1.1)(원본 `*.r1.0-<stamp>.json` 보존) |
| `SUM_100_GROUP` 진단 | total·deviation·tolerance·응답별 값 컨텍스트 + 조언 대역 WARNING(기본 꺼짐, R1.0 판정 불변) |
| 동시성 | 단일 프로세스·다중 스레드 **지원·검증**(WAL + `BEGIN IMMEDIATE` + 유한 재시도). 다중 프로세스는 **명시적 실패**(flock) |
| 워크로드(실측) | 14,300 조합 / 100,100 측정 / 7응답: 임포트 18.2 s, fit(무CV) p95 26.0 s(CPU 13.3 s), CV5 41.5 s, 배치 1,000 3.59 s, peak RSS 813 MB |
| 테스트 | `python3 -m pytest tests/modules/data tests/integration tests/contracts` → **453 passed, 71.9 s** (Gate A 기준선 `35cb481` 402 + 신규 51) |

## 2. 무엇을 바꿨나 (파일별)

| 파일 | 변경 |
| --- | --- |
| `backend/api/lifecycle_sync.py` (신규) | `LifecycleRegistrySync`: 미러, 기동 reconcile, 단일 ACTIVE 강제, 포인터/스냅샷 복구, 포인터 저널(`runtime-pointers.json`) |
| `backend/api/idempotency.py` (신규) | `UpdateRequestIdempotency`: 예약→실행→바인딩, 재요청 반환, 다른 본문/프로젝트 409, 요청 파라미터 잡 기록 |
| `backend/api/model_registry.py` | 문서 v2(`contract_revision: R1.1`), R1.0 문서 자동 마이그레이션 + 백업, `document_info()` |
| `backend/api/engines.py` | 두 코디네이터 wiring, 기동 순서(멱등 예약 정리 → reconcile), `recovery`/`runtime_status()` |
| `backend/api/routers/adaptive.py` | `POST update-jobs` → 멱등 코디네이터(+`X-Idempotent-Replay`), validate/promote/reject/rollback/train 후 미러 |
| `backend/api/main.py` | `app.state.{lifecycle_sync,idempotency,recovery}` 노출(mock 번들에서는 None) |
| `backend/api/benchmark.py` (신규) | 실제 `create_app()` 경로 워크로드 벤치마크 CLI/함수(하드웨어·지연·RSS·저장소 기록) |
| `backend/modules/data/runtime.py` (신규) | `SingleProcessGuard`(flock), `DeploymentModeError`, 잠금 재시도(`with_write_retry`) |
| `backend/modules/data/db.py` | 가드 연결, `deployment_info()`, `BEGIN IMMEDIATE` 유한 재시도 |
| `backend/modules/data/idempotency.py` (신규) | `UpdateIdempotencyStore`(RESERVED→BOUND, 경합 승자 1개, 기동 정리) |
| `backend/modules/data/schema.py` | 마이그레이션 2: `request_idempotency`(+인덱스). R1.0 DDL·테이블 변경 0 |
| `backend/modules/data/validation.py` | `SUM_100_GROUP` 진단 컨텍스트 확장, 조언 대역 WARNING, 미측정 응답 목록 |
| `tests/modules/data/test_r11_runtime_store.py` (신규) | 멱등 저장소·배포 가드·쓰기 재시도·DB 마이그레이션 (16) |
| `tests/modules/data/test_r11_sum100_diagnostics.py` (신규) | 그룹 합계 진단·기본 규칙 불변·스냅샷 검증 (9) |
| `tests/integration/test_r11_runtime.py` (신규) | API 멱등·크래시 복구·lifecycle/registry·동시성·registry 마이그레이션 (20) |
| `tests/integration/test_r11_workload.py` (신규) | 14,300/100,100 API·DB 경로 워크로드 (6) |
| `tests/modules/data/test_cli.py`, `test_persistence_concurrency.py` | **재핀 2건**(SQLite `schema_version` 1 → 2). 약화·삭제·skip 0 |

## 3. 설계 요지

### 3.1 하나의 권위, 두 개의 저장소 (Gate B §6 a)

- **권위**: WO-0003 lifecycle 레코드(`backend/modules/adaptive/state.py`의 상태 문서). 승격/롤백은
  lifecycle 상태 + `active[project]` + `active_prediction_snapshot[project]`를 **한 번의 `_save()`**로
  원자 기록한다(엔진 소유, 수정하지 않음).
- **미러**: API의 모든 lifecycle 이동 후 `LifecycleRegistrySync.after_transition()`이 registry 문서의
  `status`·`promotion_decision`을 권위 값으로 갱신한다. 그 결과 `RegressionEngine.list_models(status=ACTIVE)`도
  더 이상 `CANDIDATE`를 답하지 않는다(R1.0의 결함).
- **기동 reconcile**: ① lifecycle 레코드가 있으면 권위로 registry를 덮는다, ② 레코드가 없는 registry
  상태(상태 파일 유실)는 **역채택**해 lifecycle·active 포인터를 복원한다, ③ 프로젝트당 ACTIVE 1개
  (포인터 우선, 없으면 최신)로 줄이고 나머지는 계약 전이표(ACTIVE→ARCHIVED)로 보관, ④ 존재하지 않는
  모델을 가리키는 포인터는 제거 후 재선정, ⑤ ACTIVE의 예측 스냅샷 포인터가 비면 레코드 → 저널 순으로
  복구. 전 과정 멱등이며 결과는 `recovery.lifecycle_reconciliation`으로 남는다.
- **포인터 저널**(`<registry dir>/runtime-pointers.json`, 원자 교체): `ModelVersion`에 예측 스냅샷 필드가
  없으므로, 상태 문서가 유실된 경우 마지막 운영 포인터를 복원할 유일한 증거다. 상태가 정상 로드되면
  저널은 권위를 덮지 않는다.

### 3.2 멱등과 영속 잡 (Gate B §6 e/g, Gate A §6.9)

- `reserve`(SQLite PK 경합) → `request_update` 1회 → `bind`. 경합 패자는 짧게 대기 후 승자의 잡을
  반환한다(중복 실행 0). 같은 키·다른 본문/프로젝트는 **409 CONFLICT**(조용한 두 번째 잡 금지).
- `idempotency_key`·`forgetting_factor`·`window_size`·`learning_rate`는 잡 레코드에 기록되어
  `GET /update-jobs/{id}`와 재시작 후에도 남는다(R1.0 엔진은 복사하지 않던 계약 필드, Gate A §8.2 #4).
- 예약 후 바인딩 전 크래시 → 기동 시 `purge_reserved()`로 정리되어 키가 영구히 잠기지 않는다.
- 키 없는 요청은 R1.0 동작 그대로(엔진의 내용 해시 중복 제거만).

### 3.3 배포 모드 (Gate A §6.20)

- 지원: **단일 프로세스 · 다중 스레드**, SQLite WAL + `BEGIN IMMEDIATE` + `busy_timeout`(기본 15 s)
  + 잠금 시 유한 재시도(기본 6회, 지수적 백오프).
- 미지원: **다중 프로세스**. `<db>.lock`에 `flock(LOCK_EX|LOCK_NB)`을 잡고, 다른 프로세스가 이미 잡고 있으면
  기동 단계에서 `DeploymentModeError`(안내: 단일 uvicorn worker 사용 또는 `AMRE_MULTI_PROCESS_SQLITE=1`로
  외부 잠금 보장 시 명시적 예외). API 500으로 표면화되지 않는다.
- 같은 프로세스의 재진입 open은 허용(스레드·테스트), 마지막 핸들이 닫히면 잠금 해제.
- `:memory:`는 가드 없음.

### 3.4 마이그레이션

| 대상 | R1.0 | R1.1 | 증거 |
| --- | --- | --- | --- |
| SQLite | `user_version=1`, `schema_migrations=[1]` | `2`, `[1,2]` + `request_idempotency` | `test_an_r1_0_database_upgrades_in_place_and_keeps_its_data` (프로젝트·측정 보존, v1 바이트 후 가드가 파일을 바꾸지 않음) |
| Model registry JSON | `version:1`(또는 키 없음), R1.1 옵션 필드 없음 | `version:2`, `contract_revision:"R1.1"` | `test_an_r1_0_document_is_migrated_with_a_backup` (원본 `*.r1.0-<stamp>.json` 보존, 재오픈 시 무변경) |
| Adaptive state JSON | `amre-adaptive-state/1` | 동일 스키마 | R1.0 문서 그대로 파싱(엔진 소유, 손대지 않음) |

### 3.5 `SUM_100_GROUP` 검증 진단 (Gate B §6 c)

- 기존 `sum_100_group_mismatch`(ERROR, `|Σ−100| > 1e-6`)는 **판정 불변**. 컨텍스트에
  `total`·`deviation`·`tolerance`·`measured/expected`·응답별 값을 담는다.
- `sum_100_group_incomplete`(INFO)에 `missing_responses`·`measured_responses` 추가.
- 조언 대역: `AMRE_SUM_100_ADVISORY_TOLERANCE`(기본 0 = 비활성). 설정 시 그 안의 편차는
  `sum_100_group_deviation` **WARNING**(데이터셋은 유효). **현업 허용오차는 확정하지 않았다**(Gate A §6.11).

## 4. 워크로드 실측 (Gate A §6.4/§6.19)

- 하드웨어: AMD EPYC 9R14(4 vCPU 컨테이너), MemTotal 3,929 MB, Linux 6.12.118, Python 3.12.16,
  numpy 2.5.4 / pandas 3.1.1 / scipy 1.18.1 / scikit-learn 1.10.0 / FastAPI 0.163.2 / pydantic 2.14.3.
- 워크로드: 합성 4인자 격자 11×10×10×13 = **14,300 조합**, 7개 연속 응답 → **100,100 측정**.
  임포트는 5,000행 배치 3회(wide CSV, 행 하나가 7측정).
- 재현: `python3 -m backend.api.benchmark --workdir var/bench --json-out var/r11_workload.json`
  (실제 `create_app()` + TestClient, 시드 데이터 없음, 임시 워크스페이스).

| 측정 | 목표 | 실측 | 판정 |
| --- | --- | --- | --- |
| 100k 측정·7응답 fit p95 (무CV) | ≤ 30 s | **25.99 s** (샘플 17.11 / 25.99, CPU 시간 12.75 / 13.26) | **PASS**(여유 4 s, CPU 기준 2.3×) |
| 같은 워크로드 fit (CV5, 기본 요청) | ≤ 30 s | **41.51 s** | **FAIL** |
| 단건 예측 p95 | ≤ 100 ms | **5,986 ms** (p50 3,423 ms) | **FAIL** |
| 배치 1,000건 | ≤ 5 s | **3.59 s** | **PASS** |
| 10k 조합 + 100k 임포트(5,000행 배치) | ≤ 10분 | **18.23 s** (3.76 / 6.84 / 7.42) | **PASS** |
| 워크로드 peak RSS | ≤ 1,024 MB | **813 MB** | **PASS** |
| 저장소 | - | DB 190.9 MB + WAL 42.6 MB, artifacts 4.5 MB, registry 29 KB | 참고 |

같은 호스트의 다른 실행 샘플(노이즈 폭): fit(무CV) 21.0 / 26.9 / 32.5 s, CV5 46.9 / 41.5 s,
임포트 18.2 / 30.8 s. 컨테이너가 공유되어 wall-clock은 최대 1.5배 흔들리며, fit의 CPU 시간은
12.7~13.3 s로 안정적이다(30 s 목표 대비 2.3배 여유).

### 4.1 목표 미달 원인 (측정으로 분해)

`cProfile`(100k 데이터, 7응답, 무CV fit 1회, 총 49.8 s):

| 구간 | 시간 | 소유 모듈(이 WO의 편집 경계) |
| --- | --- | --- |
| 5-fold 교차검증 `_cross_validation` | 18.9 s | `backend/modules/regression` — **경계 밖** |
| fit마다 전체 데이터셋 스냅샷 생성(`_create_snapshot`→`data.create_snapshot`) | 13.6 s (그중 payload 쓰기 6.7 s) | WO-0002가 호출, 구현은 `backend/modules/data` |
| 데이터 적재 `source.load`(측정 100k를 1,000행씩 101페이지) | 11.4 s | 어댑터 `regression/dataset.py`(경계 밖) → `data.query_measurements` |
| holdout 평가 | 4.3 s | 경계 밖 |
| 실제 계수 적합 `fit_on_rows` | 2.2 s | 경계 밖 |

- **CV5 41.5 s**: Gate A 기준선의 CV5 24.0 s에 비해, fit마다 35 MB 스냅샷을 저장하는 비용(13.6 s)과
  101페이지 적재(11.4 s)가 더해진 결과.
- **단건 예측 5.99 s**: `predict`가 요청마다 `_combination_index()` → `source.load()`로 **프로젝트 전체
  측정을 적재**한다(조합 인덱스만 필요한데 측정까지 읽는다). 108조합 시드 프로젝트에서는 무시할 수준이지만
  14,300조합에서는 초 단위가 된다. 배치는 인덱스를 한 번만 만들어 3.59 s로 목표를 만족한다.
- 시도·검토한 경계 내 완화: 측정 페이징용 covering index(`ix_measurements_page`)는 효과가 없었고
  (6.0 → 6.5 s, OFFSET 누적 비용이 원인), 스냅샷 payload 압축/지연 저장은 스냅샷 불변·`content_hash`
  계약을 건드려 채택하지 않았다. 위 세 비용은 모두 `backend/modules/regression`의 호출 구조에서 나오므로
  **경계를 넘어 고치지 않았고**, 다음 조치를 제안한다.

### 4.2 제안 (경계 밖 → 소유 스트림)

> **Gate B 후속 (2026-12-15, `ce273ea`)** — 아래 1번 ①(단건 예측이 측정을 적재하지 않기)이 엔진 쪽에서
> 이행됐다. `DatasetSource`에 예측 전용 조회(`load_combination`/`load_combinations`)를 추가해 단건 예측
> p95가 **5,986 ms → 6.57 ms**로 떨어졌고, 배치도 설계 인덱스만 읽어 **3.59 s → 0.60 s**가 됐다.
> 같은 회차에서 fit은 19.74 s(무CV p95)/19.16 s(CV5)로 목표 안에 들어왔으나, fit 경로의 적재·스냅샷
> 비용(②)은 재현성·캐시 정합 위험 때문에 **하지 않았다**. 근거: `docs/collaboration/pickle/ADOP0003-R11-CLOSURE-REPORT.md` §2.2.
> 아래 §4 표의 단건 예측/배치/판정 수치는 **이 WO 시점의 기록**이며, 현재 후보의 수치는 클로저 보고서를 본다.

1. WO-0002 소유 스트림에 REQUEST: ① `predict(combination_id=...)`는 조합 인덱스만 읽기(측정 미적재),
   ② fit 시 데이터셋 스냅샷을 재사용하거나 요청 옵션으로 생략, ③ `_cross_validation`의 Python 루프
   비용 축소(또는 `cv_folds=None` 기본값 정책 결정). ②만 적용해도 fit은 ~12 s 줄고 예측은 ~6 s 줄어든다.
2. Gate C에서 100k 스케일 단건 예측 목표(100 ms)를 "요청당 전체 적재 구조" 상태로 판정할지 PO 결정 필요.
   현 상태로는 달성 불가(측정으로 입증).
3. `docs/architecture/`의 런타임 문서에 배포 모드(단일 프로세스 필수)와 마이그레이션 단방향(업그레이드)을
   UAT 매뉴얼(WO-R11-0004)에 반영.

## 5. 검증 (실행한 명령과 결과)

| 항목 | 명령 | 결과 |
| --- | --- | --- |
| 필수 스위트 | `python3 -m pytest tests/modules/data tests/integration tests/contracts` | **453 passed, 0 failed (71.9 s)** |
| 기준선 대조 | 같은 명령 @ `35cb481` worktree | **402 passed** → 현재 453(+51, 전부 신규 파일). 기존 테스트 삭제·skip 0, 재핀 2건은 개수 불변 |
| 배포 가드(다중 프로세스) | 자식 프로세스로 같은 DB open | `DeploymentModeError`(안내 문구 포함), API로는 도달 불가 |
| 쓰기 재시도 | 홀더 스레드가 1.4 s 잠금 유지 | writer 1회 재시도로 성공 |
| 크래시 복구 | 상태 문서에 `RUNNING` 주입 후 재기동 | `FAILED/INTERRUPTED`, 활성 모델·스냅샷 불변 |
| 멱등(동시) | 같은 키 6스레드 | 201 ×6, 잡 1개, 중복 실행 0 |
| lifecycle 동기화 | 승격 → 재기동 | registry·overlay·엔진 목록 모두 ACTIVE, reconcile `changed=false` |
| 상태 유실 | `adaptive/` 디렉터리 이동 후 재기동 | registry에서 ACTIVE 역채택 + 포인터·예측 스냅샷 복원 |
| ACTIVE 2개 | 상태 문서 조작 후 재기동 | 포인터 모델만 ACTIVE, 나머지 ARCHIVED |
| 워크로드 | `python3 -m backend.api.benchmark` | §4 표 |

### 5.1 R1.0 호환성

- 계약 파일·매니페스트·OpenAPI무변경: REST 45 paths / 57 operations 유지, 와이어 `contract_version` `R1.0`.
- 계약 테스트 153건 무수정 통과. R1.0 payload 파싱/직렬화 테스트 무수정.
- 데이터셋/측정/스냅샷 스키마·해시 규칙 무변경(측정 값·payload 바이트 동일).
- 재핀 2건: SQLite `schema_version` 1 → 2(`test_cli.py`, `test_persistence_concurrency.py`).
  마이그레이션이 하나 늘어난 사실만 반영했고, 그 외 어서션은 그대로다.
- 신규 마이그레이션은 **가산**(테이블 추가)이라 R1.0 데이터는 보존되고, R1.1이 쓴 registry 문서는
  R1.0 바이너리가 `extra="forbid"`로 거부한다(업그레이드 단방향 — Gate A §5.2와 동일).

## 6. 실행하지 않은 것 / 남은 위험 (NOT RUN)

| 항목 | 상태 | 이유 / 다음 |
| --- | --- | --- |
| 100k 스케일 단건 예측 목표(100 ms) | **FAIL(측정)** | 원인 §4.1, 조치 §4.2 |
| 100k·CV5 fit 목표(30 s) | **FAIL(측정)** | 원인 §4.1, 조치 §4.2 |
| 다중 프로세스 SQLite | **미지원(명시적 실패)** | 설계상 단일 프로세스 제품. 외부 잠금 시 `AMRE_MULTI_PROCESS_SQLITE=1` 명시 예외 |
| Windows/macOS 네이티브 | NOT RUN | 실행 환경 없음(WO-R11-0004 소관) |
| 실제 API/UI 브라우저 E2E(Playwright) | NOT RUN | WO-R11-0004 소관 |
| 5-fold CV 실측 커버리지·구간 등 수치 기준 | 다른 스트림(0001/0002) | 이 문서는 런타임 항목만 다룬다 |

## 7. 산출물 재현

```bash
# 필수 스위트
python3 -m pytest tests/modules/data tests/integration tests/contracts

# 런타임 벤치마크(임시 워크스페이스, 제품 상태 불변)
python3 -m backend.api.benchmark --workdir var/bench --json-out var/r11_workload.json
python3 -m backend.api.benchmark --no-cv5 --fits 1     # 빠른 확인

# 런타임 상태 확인(기동 로그 대용)
python3 -c "import json,pathlib;print(pathlib.Path('var/bench/models/runtime-pointers.json').read_text())"
```
