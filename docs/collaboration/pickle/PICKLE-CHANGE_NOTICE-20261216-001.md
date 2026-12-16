# PICKLE-CHANGE_NOTICE-20261216-001 — R2 B0.1 Gate C D-01 교정·스모크 재실행·Linux 번들 인계·Win64 Portable 준비

- Message ID: PICKLE-CHANGE_NOTICE-20261216-001
- Timestamp (UTC): 2026-12-16T07:20:00Z
- From: Pickle (Lead Engineer)
- To: Acting PO 대행 Claude Duet; cc 향단이 (Overlord)
- Type: CHANGE_NOTICE (Gate C 교정·인계 제출 — `beta` 접수함 기록)
- Reference ID: PO-GATE_B-PASS-20261215-001, PO-QA-20261216-ADOP0003-R2-GATE-C-003, PO-WORK_ORDER-20261216-001, PICKLE-ACK-20261216-001
- Base SHA: `feat/r2-b01-cost-intelligence@36d9bf2541fe787e0d2aa6cc4c1a1abe54a84f01`
- Code Fix SHA (스모크 실행 대상): `feat/r2-b01-cost-intelligence@2948f62ceb6382e659205b081aeda00e734f2bc3`
- **Final Candidate SHA (최종 후보)**: `feat/r2-b01-cost-intelligence@8927f24d4cedd27ba46d1ad4de439a1c353a8828`
  - `2948f62` = D-01·N-01·N-02 교정 + 회귀 테스트 + 스모크 `git_sha` 기록 코드 커밋
  - `8927f24` = 위 커밋의 스모크 증거 JSON 3개만 추가한 커밋(코드·테스트·계약 변경 0줄). 최종 후보 커밋 = `8927f24`.
- Status: SUBMITTED — D-01 교정, 스모크 2종(대상 SHA `2948f62`), `pytest tests/r2` 143 passed, Linux 번들 재빌드·검증 및 비공개 Drive 인계, Windows x64 Portable 준비 완료. Gate C 판정 및 Acting PO 독립 확인 대기.

## 0. 한 줄 요약

`PO-WORK_ORDER-20261216-001`의 D-01(P2)을 국소 교정했고 N-01·N-02(P3)도 같은 커밋에 포함했습니다. 교정 커밋 `2948f62`에서
`pytest tests/r2` **143 passed**, Gate A 스모크 **17/17**(2회), Gate B 스모크 **27/27**(증거 JSON에 `git_sha` 기록)을 실측했습니다.
최종 후보 `8927f24`로 Linux x86_64 오프라인 번들을 재빌드·검증(**45 PASS / 0 FAIL / 1 NOT RUN**)해 비공개 Drive
`R2-B01-Linux` 폴더에 인계했고, 같은 SHA에 고정한 Windows x64 Portable ZIP도 비공개 Drive
`R2-B01-Windows-Portable` 폴더에 준비했습니다(**BUILT / TESTED(대체 런타임) / NOT RUN** 분리, 실기 Windows는 Overlord UAT).
OpenAPI 재export diff 0(23 paths / 25 operations), R1.x 변경 0줄입니다.

## 1. D-01 국소 교정 (P2)

- 원인: `train_pricer`는 `_training_rows(part, observations, as_of)`(적용일 도래분만, 사양·적용일당 최신 1건)로 지문을 찍는데,
  `persistent_engine.expected_training_fingerprint`·`rehydrate_pricer`는 active 전체 행으로 지문을 재계산해 두 집합이 달랐습니다.
- 교정: 두 함수 모두 `_training_rows(part, list(observations), utcnow().date())`를 사용하고, `rehydrate_pricer`의 재수화 행 집합도
  같은 `_training_rows` 결과로 맞췄습니다 (`r2/backend/storage/persistent_engine.py`, `r2/backend/service/pricing.py` 무변경).
- 교정 전 재현(`repro_restart_retrain.py <tree> <빈 폴더> 2027-01-10 new_spec 1.10`): `retrained_on_first_restart: true`
  → 교정 후: `retrained_on_first_restart: false`, 재시작 1·2회차 `trained_at`·지문·계수 동일.
- 추가 재현 4조합(미래/당일 적용일 × 같은 사양/새 사양, 각 201 등록 후 재시작 2회): 모두 `retrained_on_first_restart: false`,
  `fingerprint_changed_on_first_restart: false`.
- 회귀 테스트 2건 추가 (`tests/r2/test_storage_persistence.py`):
  1. `test_restart_after_a_future_effective_price_keeps_the_stored_model` — 미래 적용일 등록 후 재시작 2회 `trained_at` 불변.
  2. `test_a_stored_model_retrains_when_the_future_effective_date_arrives` — 적용일 도래 시점(UTC date)에 지문 변경·`n_observations +1`·재학습.

## 2. N-01·N-02 처리 결과 (P3, 같은 커밋 포함)

- **N-01 (교정 완료)** — `PartCreateRequest.spec_definitions[].sort_order`를 생략해 보내면 기본값 0이 중복되어 422가 나던 문제.
  `PartCreateRequest`의 after-validator가 명시되지 않은 `sort_order`에 목록 순서대로 미사용 최소값(0, 1, …)을 부여하고,
  명시값은 그대로 둡니다(`r2/backend/core/contracts/dto.py`). OpenAPI 스키마·경로·operation 변경 없음.
  회귀 테스트: `test_creating_a_part_without_sort_orders_assigns_distinct_defaults`.
- **N-02 (교정 완료)** — 가져오기 응답 `rejected`가 파일 판독 단계 거부 행을 세지 않아 `errors` 건수·이력 메시지와 달랐던 문제.
  `engine.bulk_prices`에 `extra_rejected`(기본 0)를 추가해 `app.py` 가져오기 경로가 판독 단계 거부 행 수를 넘기면
  응답 `rejected`, 갱신 이력 메시지의 "오류 N건"이 모두 전체 오류 건수를 셉니다(`r2/backend/api/app.py`,
  `r2/backend/service/engine.py`, `r2/backend/storage/persistent_engine.py`). `rows_read`(검증 통과 행 수) 정의는 유지.
  기존 테스트 `test_import_endpoint_applies_valid_rows_and_reports_the_rest`에 `rejected == 2`·메시지 "오류 2건" 단언을 보강하고,
  `r2/docs/GATE_B_WO_0003_REPORT.md`의 관련 문구를 현행화했습니다.

## 3. 테스트·프론트엔드·계약

```
python3 -m pytest tests/r2        # 143 passed in 27.45s (기존 140 + 신규 3: D-01 2, N-01 1; N-02는 기존 테스트 보강)
cd r2/frontend && npm run build   # tsc --noEmit PASS, vite build PASS (JS 290.86 kB / CSS 14.48 kB, 기존과 동일)
python3 scripts/r2/export_openapi.py   # 재생성 후 git diff 0 — 23 paths / 25 operations / 72 schemas 그대로
```

- 교정 커밋: `2948f62ceb6382e659205b081aeda00e734f2bc3` (10 files, +202/−23)
- 증거 커밋: `8927f24d4cedd27ba46d1ad4de439a1c353a8828` (3 files, 증거 JSON만 변경 — 코드 0줄)
- `36d9bf2..8927f24` 변경 파일 13개 (전부 `r2/`, `scripts/r2/`, `tests/r2/`):

| 파일 | 변경 |
| --- | --- |
| `r2/backend/storage/persistent_engine.py` | D-01 지문·재수화 `_training_rows` 정렬, `bulk_prices` `extra_rejected` 전달 |
| `r2/backend/core/contracts/dto.py` | N-01 `PartCreateRequest` sort_order 기본값 부여 validator |
| `r2/backend/service/engine.py` | N-02 `bulk_prices(extra_rejected)` rejected·메시지 합산 |
| `r2/backend/api/app.py` | N-02 가져오기 경로 `extra_rejected=len(errors)` |
| `r2/docs/GATE_B_WO_0003_REPORT.md` | N-02 문구 현행화 |
| `scripts/r2/smoke_ui.py`, `scripts/r2/smoke_ui_gate_b.py` | 증거 JSON에 실행 대상 `git_sha` 필드 기록 |
| `tests/r2/test_storage_persistence.py` | D-01 회귀 테스트 2건 |
| `tests/r2/test_api.py` | N-01 회귀 테스트 1건 |
| `tests/r2/test_transfer.py` | N-02 단언 보강 |
| `r2/docs/evidence/smoke-ui.json`, `smoke-ui-gate-a-regression-after-gate-b.json`, `smoke-ui-gate-b.json` | `2948f62` 재실행 증거(`git_sha` 기록) |

- **R1.x 동결**: `git diff --stat 36d9bf2..8927f24 -- backend frontend tests/modules release samples docs` → 빈 출력(0줄).

## 4. UI 스모크 2종 재실행 (대상 SHA `2948f62`)

실제 Uvicorn 프로세스 + headless Chromium으로 `2948f62` 트리에서 재실행했습니다. 각 증거 JSON에
`"git_sha": "2948f62ceb6382e659205b081aeda00e734f2bc3"`를 기록했습니다.

| 스모크 | checked_at (UTC) | 결과 | 콘솔 오류 / 실패 요청 | 증거 파일 | SHA-256 |
| --- | --- | --- | --- | --- | --- |
| Gate A 회귀 (`smoke_ui.py`) | 2026-12-16T07:07:13 | **17/17 PASS** | 0 / 0 | `r2/docs/evidence/smoke-ui.json` | `0816b77f1969bed9a3c940fa58ff0d2299167e30312ccafbba6dc2f7837ab999` |
| Gate B (`smoke_ui_gate_b.py`) | 2026-12-16T07:07:26 | **27/27 PASS** | 0 / 0 | `r2/docs/evidence/smoke-ui-gate-b.json` | `0f252f71023f1198f8e2399eb399927a0c23717423791767683fcb354aa62be8` |
| Gate A 회귀 2회차 (Gate B 후, 상태 오염 없음) | 2026-12-16T07:07:36 | **17/17 PASS** | 0 / 0 | `r2/docs/evidence/smoke-ui-gate-a-regression-after-gate-b.json` | `336230384720d62f7623c022c07cacfb7fe94de427370cf4d0c3ab574fd10430` |

증거 JSON은 `2948f62` 실행 결과이며, 최종 후보 커밋 `8927f24`는 이 증거 JSON 3개를 추가한 커밋입니다(코드 SHA `2948f62` → 최종 후보 `8927f24`).

## 5. Linux x86_64 오프라인 번들 재빌드·검증·비공개 Drive 인계

- 최종 후보 `8927f24` 기준으로 재빌드·검증했습니다(공개 저장소에 바이너리 없음).

| 항목 | 값 |
| --- | --- |
| Archive | `adop0003-r2-b01-8927f24-linux-x86_64-py312.tar.gz` |
| Size | 21,613,895 bytes (131 files) |
| SHA-256 | `1bb9e1c9ef47ccc43f6280fce99d026147fa45005c9d68c6c1879b98e61a1d51` |
| Product SHA (고정) | `8927f24d4cedd27ba46d1ad4de439a1c353a8828` |
| Wheelhouse | 18 wheels (`r2/requirements-r2.lock.txt` 고정, pip --no-index) |
| 검증 (verify_offline_bundle.py) | **45 PASS · 0 FAIL · 1 NOT RUN** (checked_at 2026-12-16T07:08:15Z) |
| NOT RUN 1건 | `ui_headless_interaction` — 검증 호스트에서 headless Chromium 미기동(정적 UI 서빙은 PASS, 화면 조작은 위 스모크 증거로 제출) |
| 주요 PASS | SHA256SUMS 131건 · R1.x 트리 미포함 · 오프라인 설치 · 데모 DB 행수 100/1,224/1,221/8/46/3 · demo/ops 물리 분리(ops 미생성) · 4메뉴 · 가격 갱신(관련 3모델 변동·무관 3모델 불변) · 복원 · 무초기화 재기동 이력 유지 · `--demo-reset` 기준선 복귀 · 비루프백 소켓 0 · netguard DENY 0 |

- **비공개 Drive 인계 완료**: 승인된 비공개 ADOP0003 Drive(`(Agent)AICP/ADOP0003`) 아래 `R2-B01-Linux` 폴더에 업로드했습니다.
  - 업로드 파일(7): 원본 `adop0003-r2-b01-8927f24-linux-x86_64-py312.tar.gz`, 동 `.sha256`, `MANIFEST.md`, `RC_INFO.json`,
    `verify-summary.json`, `verify-report.json`, 한국어 사용법 `R2-B01-Linux-사용법-KO.md`
  - 업로드 검증: 파일 수 7, 각 파일 크기 일치 확인. 원본 tar.gz를 Drive에서 다시 내려받아 로컬 원본과
    SHA-256(`1bb9e1c9…1a1d51`)·MD5(`bf2da0a09cd2fec46b126d9aa0bee1d9`)·크기(21,613,895) 일치 확인.
  - 이 문서에는 Drive URL·fileId를 적지 않습니다(공개 저장소).

## 6. Windows x64 Portable 준비 (최종 후보 `8927f24` 고정)

| 항목 | 값 |
| --- | --- |
| ZIP | `adop0003-r2-b01-8927f24-win64-portable.zip` |
| Size | 29,165,800 bytes (약 27.8 MiB) |
| SHA-256 | `8652c518b7c024d423b0bbcf69eacd2f137cbdcbb49d51546ab644cf2e44e38c` |
| Product SHA (고정) | `8927f24d4cedd27ba46d1ad4de439a1c353a8828` |
| 구성 | `app/r2`·`app/scripts/r2`·`app/tests/r2`(git archive, R1.x 트리 미포함) · `web/`(같은 소스의 `r2/frontend/dist`) · `runtime/`(CPython 3.12.10 embeddable amd64 + `requirements-r2.lock.txt` 고정 18 wheels 언팩) · `sample-data/dataset.json`(합성 fixture) · `portable_server.py`·`portable_stop.py`·`start.bat`·`start.vbs`·`stop.bat` · `README_KO.txt`·`USER_MANUAL_KO.md`·`PORTABLE_STATUS.txt`·`PORTABLE_MANIFEST.json`·`SHA256SUMS.txt` |
| 동작 | 무관리자 ZIP, 로컬 Backend/브라우저 자동 열기(`127.0.0.1:18082`, 사용 중이면 다음 포트), 외부 인터넷 불필요, 한글 안내, 종료는 기록 PID만 정상 종료 |
| 데이터 경로 | `<패키지>/data/r2/demo/demo.sqlite3`, `…/demo/adop0003-r2-demo.sqlite3`; 운영 DB `…/ops/…`는 데모 모드에서 미생성. R1.x `AMRE_*`·`%APPDATA%`·`amre.sqlite3` 미접촉 |

### BUILT vs TESTED (엄격 구분)

- **BUILT**: 위 ZIP 1종을 Linux 빌드 호스트에서 최종 후보 `8927f24`에 고정해 조립.
- **TESTED (Linux 대체 런타임)**: 정적 검사 **16/16 PASS**(runtime·`python312._pth`·wheel 18종 버전/플랫폼·사이트 패키지·UI 자산·R2 트리 git archive 바이트 일치·런처 ASCII/CRLF·루프백 전용·R1.x 데이터 경로 미참조·빌드 호스트 경로 없음),
런처 자가시험 **16/16 PASS**(Linux CPython 3.12 대체 런타임으로 기동→`/api/v2/meta/health`·`/api/v2/dashboard`·UI·`/__portable/status`
→중복 기동 방지→`stop`→상태 정리·데이터 유지, 포트 대체, ZIP 압축 해제본 재기동), ZIP 검사 **20/20 PASS**
(CRC·단일 최상위 폴더·경로 안전·`SHA256SUMS` 일치·압축 해제본 재기동). 이는 런처 로직·패키지 구성 증명이며 **Windows 실행이 아닙니다**.
- **NOT RUN / Overlord UAT**: 실제 Windows x64에서의 압축 해제·기동·브라우저 화면·종료·초기화. `PORTABLE_MANIFEST.json`·`PORTABLE_STATUS.txt`에도 동일 표기.
- **비공개 Drive 인계 완료**: 같은 비공개 ADOP0003 Drive 아래 `R2-B01-Windows-Portable` 폴더에 업로드(7파일): 위 ZIP, 동 `.sha256`,
  `README_KO.txt`, `USER_MANUAL_KO.md`, `PORTABLE_STATUS.txt`, `PORTABLE_MANIFEST.json`, `build-report-8927f24-win64-portable.json`.
  파일 수 7·크기 일치 확인, ZIP을 Drive에서 다시 내려받아 SHA-256(`8652c518…4e38c`)·MD5(`5cb5ede631cc1a663bb2cd8bad022f88`)·크기(29,165,800) 일치 확인.
  이 문서에는 Drive URL·fileId를 적지 않습니다(공개 저장소).

## 7. `beta` 접수함 기록

- `PICKLE-ACK-20261216-001` — `PO-GATE_B-PASS-20261215-001`·`PO-QA-20261216-ADOP0003-R2-GATE-C-003`·`PO-WORK_ORDER-20261216-001` 수신 확인 (기존 파일 수정 없음)
- `PICKLE-CHANGE_NOTICE-20261216-001` — 이 문서

## 8. Acting PO 확인 요청

1. AC-15 Linux: 비공개 Drive `R2-B01-Linux` 원본으로 해시·설치·기동·핵심 흐름 독립 확인.
2. Windows x64 Portable: 실기 Windows 실행은 Overlord UAT — BUILT/TESTED(대체 런타임)/NOT RUN 구분 확인.
3. `2948f62`(코드) → `8927f24`(증거 추가) 관계 및 스모크 증거 JSON의 `git_sha` 확인.

## Evidence

- 후보 브랜치/SHA: `feat/r2-b01-cost-intelligence@8927f24d4cedd27ba46d1ad4de439a1c353a8828` (pushed)
- 코드 커밋: `2948f62ceb6382e659205b081aeda00e734f2bc3` (pushed)
- 증거: `r2/docs/evidence/smoke-ui.json`, `smoke-ui-gate-b.json`, `smoke-ui-gate-a-regression-after-gate-b.json`
- 번들/검증 원본(로컬 비공개 `var/`): `var/r2/dist/adop0003-r2-b01-8927f24-linux-x86_64-py312.tar.gz`, `var/r2/evidence/verify-8927f24/verify-summary.json`
- Windows Portable 빌드 기록(로컬): `build-report-8927f24-win64-portable.json` (비공개 Drive 동봉)
