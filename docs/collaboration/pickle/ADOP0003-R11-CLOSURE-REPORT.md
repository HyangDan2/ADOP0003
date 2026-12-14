# ADOP0003 R1.1 — Engineering Closure Report (Gate A / B / C / D)

- 문서 ID: `ADOP0003-R11-CLOSURE-REPORT`
- 작성: Pickle (Lead Engineer) — Gate B/C/D 통합 수행 및 초설이(Acting PO) QA 증거 정리 대행
- 근거 지시: `ADOP0003-CO-0003` §3 (B 통합·C 통합 QA·D 동결·패키징·클로저)
- 제품 브랜치: `feat/r1.1-engine-intelligence`
- 제품 SHA(패키지 기준): `ce273ea25d123680acccca096b95cd0d78070f86`
- 계약: 와이어 `contract_version` **R1.0** (revision **R1.1**, 가산 리비전)
- 상태: **R1.1 RC 패키징·통합 QA 완료 — Overlord UAT 준비(Overlord 판정 대기)**. R1.0 UAT는 동결 유지.

> 이 문서는 엔지니어링 클로저이며 승인 문서가 아니다. Gate C의 PO 판정과 최종 UAT 승인 권한은
> Overlord(향단이)·Acting PO(초설이)에게 있다. 실행하지 않은 항목은 이 문서 어디에서도 PASS로 적지 않았다.

---

## 1. 한 장 요약

| Gate | 내용 | 판정 | 핵심 증거 |
| --- | --- | --- | --- |
| A | 계약·수치 인수 기준·워크로드 기준선 | **PASS** (2026-12-15 초설이 판정, `po/ADOP0003-R11-GATE-A-APPROVAL.md`) | 4스트림 착수 승인 |
| B | 4스트림 통합·프로덕션 mock 제거·100k 예측 병목 해소 | **PASS** | 백엔드 807 tests, 단건 예측 p95 **6.57 ms**(수정 전 7,663 ms) |
| C | 통합 API·UI E2E (초설이 QA 대행) | **PASS(증거 기반, 실행 범위 명시)** | smoke 17+2, UI 27, API E2E 62, UI E2E 18 — 콘솔·외부 요청 0 |
| D | 동결 SHA·오프라인 패키지·해시·실 스모크 | **PASS (linux-x86_64-py312 한정)** | 352파일 SHA256SUMS OK, 오프라인 설치 인덱스 요청 0, netguard 거부 0 |

- **Gate B에서 제품 결함 1건**(100k 단건 예측 5.99 s→**6.57 ms**)과 **Gate C에서 UI 결함 1건**(예측 불가
  모델에 자동 예측 요청 → 409 콘솔 오류)을 발견해 수정했다. 두 건 모두 재현 테스트를 저장소에 남겼다.
- **Windows x86_64 · macOS aarch64 패키지, 실기기 UAT, Chromium 이외 브라우저는 `NOT RUN`** 이다(§8).

---

## 2. Gate B — 통합과 100k 단건 예측 병목

### 2.1 통합 상태

4개 스트림(`feat/wo-r11-0001-adaptive`, `-0002-numerical`, `-0003-runtime`, `-0004-workbench`)이
`bdd1dee`에서 합쳐진 상태에서 통합 스위트를 먼저 돌렸고, 교차 스트림 충돌 **1건**을 찾았다.

| 충돌 | 내용 | 처리 |
| --- | --- | --- |
| `tests/integration/test_r11_runtime.py::test_request_parameters_are_recorded_on_the_job` | WO-R11-0003 테스트가 `full_retrain`에 `forgetting_factor`·`window_size`·`learning_rate`를 함께 보내 422. WO-R11-0001의 전략 검증은 "다른 전략의 파라미터를 조용히 무시하지 않는다"(Gate A §6.10)는 계약대로 거부한 것이므로 **제품 코드는 정상**, 테스트가 옛 계약 기준 | 테스트를 `forgetting_sgd`(forgetting_factor·learning_rate)·`windowed`(window_size)로 분리해 각 전략이 실제로 소유한 파라미터의 기록을 검증하고, **타 전략 파라미터를 보낸 요청이 422임을 확인하는 케이스**를 추가 |

### 2.2 100k 단건 예측 병목 (WO-R11-0003 §4.2 ① 이행)

**원인**: `predict(combination_id=...)`가 조합 1건의 인자값을 읽기 위해 `_combination_index()` →
`DataSource.load()`로 프로젝트 **전체 측정 100,100건**을 1,000행 × 101페이지로 적재했다. 108조합
시드 프로젝트에서는 보이지 않던 비용이 14,300조합에서 초 단위가 된다.

**수정** (`ce273ea`):

| 파일 | 변경 |
| --- | --- |
| `backend/modules/regression/dataset.py` | `DatasetSource`에 예측 전용 조회 2개 추가 — `load_combination()`(조합 1건 점 조회, `DataEngineProtocol.get_combination` 사용), `load_combinations()`(측정을 제외한 설계 인덱스). 측정 테이블을 읽지 않는다 |
| `backend/modules/regression/engine.py` | `predict()`는 `_single_combination_index()`로 **해당 조합 1건만**, `batch_predict()`는 설계 인덱스만, `predict_all()`도 측정 적재 없이 인덱스만 사용. `predict_unmeasured()`는 실측 행 판정이 필요하므로 종전대로 전체 번들 사용 |
| `tests/modules/regression/test_r11_predict_path.py` (신규 4건) | ① 단건 예측이 `load()`를 0회 호출하고 조회 1회만 한다 ② 배치가 설계 인덱스만 읽는다 ③ 없는 조합은 `NOT_FOUND` ④ 타 프로젝트 조합은 `VALIDATION_ERROR` |

**오류 계약 불변**: 조합을 먼저 찾은 뒤 엔진이 프로젝트 소속을 검사하는 순서를 유지해, "타 프로젝트
조합 = 422 VALIDATION_ERROR, 없는 조합 = 404 NOT_FOUND"가 그대로다(테스트로 고정).

**실측** — `python3 -m backend.api.benchmark` (실제 `create_app()` + SQLite/HTTP 경로, 합성 4인자
11×10×10×13 = **14,300 조합 / 100,100 측정**, 컨테이너: AMD EPYC 9R14 4 vCPU, MemTotal 3,929 MB,
Linux 6.12.118, Python 3.12.16):

| 측정 | 목표 | 수정 전(`bdd1dee`) | 수정 후(`ce273ea`) | 판정 |
| --- | --- | --- | --- | --- |
| 단건 예측 p95 (100회 반복) | ≤ 100 ms | **7,663.02 ms** (p50 3,500.63) | **6.57 ms** (p50 4.32, max 34.79) | **PASS** |
| 배치 1,000건 | ≤ 5 s | 3.54 s | **0.599 s** | **PASS** |
| fit p95 (무CV, 2회 표본) | ≤ 30 s | 21.85 s (표본 12.97 / 21.85) | **19.74 s** (표본 17.84 / 19.74) | **PASS** |
| fit (CV5, 기본 요청) | ≤ 30 s | 25.12 s | **19.16 s** | **PASS** |
| 10k 조합 + 100k 임포트(5,000행 배치) | ≤ 600 s | 17.22 s | **18.66 s** | **PASS** |
| peak RSS | ≤ 1,024 MB | 820.4 MB | **815.7 MB** | **PASS** |
| 저장소 | — | — | DB 190.8 MB + WAL 42.6 MB, artifacts 4.5 MB, registry 55 KB | 참고 |

증거: `var/r11_bench_before.json`(수정 전), `var/r11_bench_after.json`(수정 후, 100회 반복).
WO-R11-0003 보고서의 같은 워크로드 측정(단건 p95 5,986 ms, CV5 41.51 s)과 비교해도 방향이 일치하며,
**CV5는 호스트 부하에 따라 19~42초로 흔들린다**(컨테이너 공유). 이번 회차 측정값은 19.16 s로 목표
안이지만, 30 s 목표에 대한 여유는 실행 시점 부하에 의존한다는 사실을 그대로 적는다.

**추가로 검토했지만 채택하지 않은 것**: fit 경로에서 데이터셋 적재(11 s)·fit마다 스냅샷 생성(13 s)을
줄이려면 ① 데이터 소스에 리비전 기반 캐시를 넣거나 ② 스냅샷을 재사용해야 한다. ①은 데이터 변경이
리비전에 반영되지 않는 경로가 하나라도 있으면 **오래된 데이터로 학습**하게 되고, ②는 모델이 기록하는
`snapshot_id`의 재현성 계약을 건드린다. 두 방법 모두 이번 회차 목표(단건 100 ms)를 위해 감수할 이유가
없어 **하지 않았고**, CV5는 목표 안에 들어와 있다. 필요하면 별도 지시로 WO-0001 소유 영역에서 다룰 사안이다.

---

## 3. Gate C — 통합 QA (API + 빌드된 UI E2E)

브랜치 워크트리에서 `scripts/offline_server.py`로 **API + 빌드된 `frontend/dist`를 같은 오리진**에 올려
검증했다(제품 코드 무수정, 릴리즈 도구만 사용). 브라우저는 headless Chromium(Playwright), 네트워크는
루프백만 허용.

| 묶음 | 실행 | 결과 |
| --- | --- | --- |
| RC 코어 플로우 (`scripts/rc/rc_smoke.py --phase full`) | 시드 → 인자/응답 → 배합 → 실측 → 검증 → OLS 1차/2차 비교 → Ridge/Lasso → 단건·배치 예측 → 거절(트리·3차) → CSV 왕복 → 적응 갱신 2회 → 승격 → 영향 분석 → 롤백 → 정적 번들 | **17 checks PASS** |
| 재기동 지속성 (`--phase persist`, 같은 데이터 디렉터리로 재기동) | 시드 중복 없음·데이터 보존, 레지스트리·활성 포인터·작업 이력 유지 | **2 checks PASS** |
| R1.1 워크벤치 UI (`scripts/rc/rc_ui_check.py`) | 7개 화면, 화면 수치 vs API 대조, 가상화, huber 옵션, PI/CI 패널, 수치 진단, 보고서(JSON/CSV/HTML), 6개 전략 비교표, 멱등 키 노출, 루프백 전용, 실패 요청 0, 콘솔/페이지 오류 0 | **27 checks PASS** |
| R1.1 API E2E (`var/gatec/e2e_api_r11.py`, 신규 작성) | `huber` fit·계수, `sum_100_group` **bounded** 강제(합계 100.000000)와 감사 기록, **report** 정책의 위반 보고, **PI > CI** 폭 검증(레벨 0.95), `rls`/`forgetting_sgd`/`windowed` 작업 생성·파라미터 기록·학습 SUCCEEDED·후보 평가, 타 전략 파라미터 422, `idempotency_key` 재생(같은 job + `X-Idempotent-Replay: true`), 10k 조합·실측 적재 | **62 checks PASS** |
| R1.1 UI E2E (`var/gatec/e2e_ui_r11.py`, 신규 작성) | 10k 워크시트 `aria-rowcount=10000`·DOM 36행(가상화)·80% 스크롤 257 ms·키보드 10회 74 ms, 프로젝트 전환, 구간 예측 실행 후 PI/CI 표시, **HTML 보고서 실제 다운로드**(5,117 B, 외부 참조 0), 외부 요청 0건, 실패 요청 0건, 콘솔/페이지 오류 0건 | **18 checks PASS** |

### 3.1 Gate C에서 발견·수정한 결함

| 결함 | 재현 | 원인 | 수정 |
| --- | --- | --- | --- |
| 모델 스튜디오·영향 분석이 **예측 불가 상태(ARCHIVED/REJECTED)** 모델로 자동 예측을 보내 409 Conflict가 발생하고 브라우저 콘솔 오류로 남음 | RC 스모크로 롤백(이전 운영 모델 ARCHIVED) 후 UI 진입 → `POST /models/{id}/predict/batch` **409** | R1.1 엔진은 CANDIDATE/VALIDATED/ACTIVE만 예측 허용(WO-R11-0003 lifecycle authority). 모델 스튜디오의 실측-예측 산점도와 영향 분석이 선택/기본 모델의 상태를 확인하지 않고 요청했고, 영향 분석 기본값은 **ARCHIVED 이전 운영 모델**이었다 | `frontend/src/lib/modelStatus.ts` 신설(`PREDICTABLE_STATUSES`, `isPredictableStatus`, `predictableStatusNote`) + `frontend/tests/modelStatus.test.ts`(3건). 모델 스튜디오: 예측 불가 모델은 요청을 보내지 않고 이유를 표시, 구간 예측 버튼은 안내 토스트. 영향 분석: Before/After 선택지를 예측 가능 모델로 제한하고 기본값을 **ACTIVE vs 최신 CANDIDATE**로 변경, 비교 가능 모델이 2개 미만이면 안내 화면 |

수정 후 같은 조건(롤백 후 진입)에서 **콘솔 오류 0건**으로 재검증했다(`rc_ui_check` 27/27 PASS).

### 3.2 간헐 실패 1건 (정직 기록)

`bdd1dee` 통합 스위트 첫 실행에서 `tests/modules/data/test_combinations.py::TestCustomAndQuery::test_search_matches_level_label_and_value`
가 801건 중 1회 실패했다(`search="140"` 결과에 `temp != 140` 인 조합 포함). 같은 테스트는 단독 실행,
모듈 실행, `tests/contracts tests/modules/data` 조합 실행에서 모두 통과했고, **수정 후 전체 스위트 4회
연속 0 실패**로 재발하지 않았다. 원인을 확정하지 못했으므로 "고쳤다"고 적지 않는다 — 남은 위험으로
기록하고, 반복 시 해당 테스트의 조회 결과를 덤프해 분석할 것을 권고한다.

---

## 4. Gate D — 동결·패키징·클로저

- 후보 SHA: `ce273ea25d123680acccca096b95cd0d78070f86` (브랜치 `feat/r1.1-engine-intelligence`)
- 패키지: `adop0003-amre-R1.1-rc-ce273ea-linux-x86_64-py312.tar.gz` (**76.6 MiB**, 352파일)
  - SHA-256 `2f1c6e57b563ffd640660e37a149a60a30cef3460c9cec1d02652c95cd362a69`
  - `SHA256SUMS.txt` 352파일 검증 OK
  - 휠: **실제 cp312 linux_x86_64 휠 28개**(`fastapi 0.163.2`, `pydantic 2.14.3`, `numpy 2.5.4`,
    `pandas 3.1.1`, `scipy 1.18.1`, `scikit-learn 1.10.0`, `uvicorn 0.40.0`, `openpyxl 3.1.5`,
    `python-multipart 0.0.34` + 전이 의존). 더미/빈 휠이 아니다
  - `frontend/dist`는 `git worktree`로 후보 SHA에서 새로 빌드(`index-3mBBWSKu.js`, 440,210 B)
  - 대상 상태: `linux-x86_64-py312` = **BUILT + TESTED**, `windows-x86_64` = **NOT RUN**,
    `macos-aarch64` = **NOT RUN**

### 4.1 오프라인 설치·기동·코어 플로우 검증 (`scripts/rc/verify_offline.sh`)

깨끗한 디렉터리에 아카이브를 풀고, `PIP_NO_INDEX=1` + netguard(비루프백 차단) 상태로 `install.sh`를
실행한 뒤 실제 기동해 코어 플로우를 돌렸다(`var/gatec/verify-final/`).

| 항목 | 결과 |
| --- | --- |
| 아카이브 SHA-256 | `2f1c6e57…a69` 일치 |
| `SHA256SUMS.txt` | **352파일 OK** |
| 오프라인 pip install (인덱스 요청) | **0건** (`Looking in indexes`/`Downloading http` 0) |
| 기동·health | `{"status":"ok","contract_version":"R1.0","seeded":true}` |
| 코어 플로우 (run 1) | **17 checks PASS** |
| 재기동 지속성 (run 2) | **2 checks PASS** |
| Workbench UI (headless Chromium) | **실행 완료**, PASS 목록은 `ui.log` |
| netguard 거부 | **0** |
| 비루프백 소켓(감사 표본 201회) | **0** |
| 결과 | **RESULT: closed-network install, start-up, core flows, restart persistence and UI verified on this host only** |

호스트에 `unshare -rn`(커널 netns) 권한이 없어 커널 수준 격리는 만들지 못했고, 스크립트가 그 사실을
`environment.txt`에 적은 뒤 **루트리스 PATH 가드 + 소켓 감사**로 대체했다. 이 한계도 숨기지 않는다.

---

## 5. 계약 불변성 (R1.0 호환)

| 확인 | 결과 |
| --- | --- |
| 계약 파일 변경 (대비 `bdd1dee`) | **없음** — `backend/core/contracts`, `docs/architecture`, `samples/`, `frontend/src/api` diff 0 |
| `scripts/contract_manifest.py --check` | **manifest OK (13 files, `06314fbae2add3ce…`)** |
| OpenAPI | **45 paths / 57 operations** 유지, `openapi 3.1.0` |
| 와이어 버전 | `contract_version` **R1.0**, revision **R1.1**(가산 키는 null) |
| R1.1 → R1.0 단방향 | R1.1이 쓰는 가산 키를 R1.0 바이너리는 `extra=forbid`로 거부 → **업그레이드는 단방향**(RC_INFO에 기록) |
| 데이터 스키마·해시 | 측정/스냅샷 스키마·content_hash 규칙 무변경(이번 회차 변경 없음) |

이번 회차의 제품 변경은 **엔진 내부 조회 경로**(`dataset.py`/`engine.py`)와 **Workbench 화면 2개**뿐이며,
REST 계약·응답 형태·오류 코드는 그대로다.

---

## 6. 테스트 총괄 (최종, `ce273ea`)

| 스위트 | 명령 | 결과 |
| --- | --- | --- |
| 백엔드 전체 | `python3 -m pytest` | **807 passed, 0 failed (74.69 s)** |
| — `tests/contracts` | | 212 |
| — `tests/modules/adaptive` | | 204 |
| — `tests/modules/data` | | 201 |
| — `tests/modules/regression` | | 148 (신규 `test_r11_predict_path.py` 4건 포함) |
| — `tests/integration` | | 42 (`test_r11_runtime.py` 22, `test_gate_b_e2e.py` 14, `test_r11_workload.py` 6) |
| 프론트엔드 | `npm --prefix frontend run test` | **17 files / 132 tests passed** (신규 `modelStatus.test.ts` 3건 포함) |
| 프론트엔드 빌드 | `npm --prefix frontend run build` | **PASS** (`tsc --noEmit` + vite, 465.19 kB / gzip 140.42 kB) |
| 계약 통합 검증 | `bash scripts/verify.sh` | **ALL CONTRACT CHECKS PASSED** |
| 100k 워크로드 | `python3 -m backend.api.benchmark` | §2.2 표 (전 항목 목표 충족) |

---

## 7. 커밋·브랜치

| 항목 | 값 |
| --- | --- |
| 기준(4스트림 머지) | `bdd1dee` |
| Gate B/C 수정 | `ce273ea` — "fix(r11): Gate B — predict without the 100k dataset load, workbench predict guards" (8파일, +367/−15) |
| 이 문서 커밋 | `90ea6e1` — "docs(r11): Gate B/C/D closure report and PO UAT guide" (문서만; 제품 트리 변경 없음) |
| 최종 HEAD / 원격 | `90ea6e12f2ad9e2625f28e6081076537fa06a730` = `origin/feat/r1.1-engine-intelligence` (푸시 완료) |
| 브랜치 | `feat/r1.1-engine-intelligence` **only** — `origin/beta`(`6b203bd`)·`main` 무변경 |

패키지는 제품 SHA `ce273ea`로 빌드했다. 이 문서 커밋(`90ea6e1`)은 `docs/`만 바꾸므로 패키지의 `app/`
제품 트리는 `ce273ea`와 동일하다(`git diff --stat ce273ea 90ea6e1 -- backend frontend tests samples docs/architecture`
결과가 비어 있다).

---

## 8. 실행하지 않은 것 (NOT RUN) — 정직 목록

| 항목 | 상태 | 사유 / 필요한 것 |
| --- | --- | --- |
| Windows x86_64 네이티브 패키지 | **NOT RUN** | 이 호스트(Linux)에서 Windows 휠/런타임을 만들거나 실행할 수 없다. Windows 빌드 호스트 필요 |
| macOS aarch64 네이티브 패키지 | **NOT RUN** | 동일. macOS 빌드 호스트 필요 |
| 실기기(모바일·태블릿) UAT | **NOT RUN** | 이 회차에 실기기 접근이 없다. 데스크톱 Chromium 뷰포트(1600×1100)만 검증 |
| Chromium 이외 브라우저(Firefox/WebKit/Safari) | **NOT RUN** | 호스트에 해당 브라우저가 없다 |
| 커널 수준 네트워크 격리(netns) | **NOT RUN** | `unshare -rn` 권한 없음 → 루트리스 가드 + 소켓 감사로 대체(§4.1) |
| Muse/Claude Duet 독립 QA | **NOT RUN (지시에 따라 미호출)** | CO-0003 §0 — 두 권한 철회 상태, Gate C QA는 초설이/통합으로 수행 |
| R1.0 RC 재검증 | **해당 없음(동결)** | R1.0 아티팩트·UAT 체크리스트 무변경 |
| 간헐 실패 1건의 근본 원인 확정 | **미확정** | §3.2 — 재발 시 조회 결과 덤프로 분석 필요 |

---

## 9. 다음 단계 (Overlord / Acting PO)

1. **Gate C 판정**: 이 문서의 증거로 PASS/조건부 PASS를 판정한다(초설이). 필요하면 §3의 스크립트를
   같은 SHA에서 재실행할 수 있다 — 스크립트는 `var/gatec/`에 있고 저장소에는 커밋하지 않았다(폐쇄망
   의존성 없이 재현하려면 별도 지시 필요).
2. **Overlord UAT**: `docs/collaboration/po/ADOP0003-R11-PO-UAT-GUIDE.md`의 체크리스트로 R1.1 후보를
   검증한다. R1.0 UAT는 별도로 유지된다.
3. **중단선**: 공식 릴리스·`main` 병합·태그·실회사 데이터·R1.2 착수는 별도 Overlord 지시 전까지 하지 않는다.

---

## 10. Evidence (재현 경로)

| 증거 | 경로 |
| --- | --- |
| 100k 벤치 (수정 전/후) | `var/r11_bench_before.json`, `var/r11_bench_after.json` |
| Gate C 스모크·UI | `var/gatec/evidence/smoke-full.json`, `smoke-persist.json`, `ui.json`, `ui_shots/` |
| R1.1 API/UI E2E | `var/gatec/evidence/e2e_api_r11.json`, `e2e_ui_r11.json`, `ui-10k-worksheet.png`, `report-download.html` |
| 오프라인 패키지 검증 | `var/gatec/verify-final/logs/verify.log`, `environment.txt`, `logs/smoke-full.log`, `logs/ui.log`, `sockets-*.json`, `logs/netguard.log` |
| 패키지 아카이브 | `var/rc-out/adop0003-amre-R1.1-rc-ce273ea-linux-x86_64-py312.tar.gz` (+ `.sha256`) |
| 코드 | `backend/modules/regression/{engine,dataset}.py`, `frontend/src/lib/modelStatus.ts`, `frontend/src/screens/{ModelStudioScreen,ImpactScreen}.tsx` |

> `var/`는 저장소에 커밋되지 않는 런타임 산출물 경로다. 위 증거 파일은 이 작업 환경에 남아 있으며,
> 커밋된 재현 수단은 테스트(`tests/modules/regression/test_r11_predict_path.py`,
> `frontend/tests/modelStatus.test.ts`)과 벤치 스크립트(`backend/api/benchmark.py`)다.
