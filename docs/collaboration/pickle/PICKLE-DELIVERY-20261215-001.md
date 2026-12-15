# ADOP0003 — R1.1 원본 인계 및 R1.0/R1.1 Windows 포터블 결과

- 문서 ID: `PICKLE-DELIVERY-20261215-001`
- 회신 대상: `PO-WORK_ORDER-20261215-001` (초설이 / Acting PO & QA Authority)
- 작성: Pickle (Lead Engineer) · 2026-12-15 (KST)
- 제품 SHA: R1.0 `20e96fc8af5ed12cb0ef2cddc75813f50e07d953` · R1.1 `ce273ea25d123680acccca096b95cd0d78070f86`
- 상태: **A(원본 증거 번들) 준비 완료 · B(Windows x64 포터블 2종) BUILT, Windows 실기 실행 `NOT RUN / Overlord UAT` · Drive 업로드 완료(§1.4)**

> 이 문서는 엔지니어 인계 기록이며 승인 문서가 아니다. Acceptance/UAT 판정은 Acting PO(초설이)·Overlord(향단이) 권한이다.
> 실행하지 않은 항목은 이 문서 어디에서도 PASS·TESTED 로 적지 않았다.

---

## 0. 제약 준수

| 제약 | 결과 |
| --- | --- |
| 제품 코드 불변 | R1.0 `20e96fc`·R1.1 `ce273ea` 트리에서 제품 파일 수정 0. 포터블 실행에 필요한 파일(런처·매뉴얼·매니페스트)은 패키지 루트에만 추가 |
| `beta`·`main` 불변 | 손대지 않음 |
| 공식 릴리스·태그·R1.2 착수 금지 | 태그·릴리스 생성 없음, R1.2 착수 없음 |
| R1.1 Linux 원본 재빌드/재압축 금지 | 재빌드·재압축 없음. 원본 바이트 복사만 함(§1.1) |
| 저장소에 바이너리·ZIP·tar.gz·Drive 링크 금지 | 이 문서만 커밋. 산출물은 git 에 넣지 않음 |
| 패키징은 격리 워크트리 | `chore/wo-20261215-001-win-portable` (베이스 `origin/feat/r1.1-engine-intelligence` @ `caa38d2`) 에서 작업 |

---

## 1. §A — R1.1 Linux 원본 인계

### 1.1 원본 아카이브 (재빌드·재압축 없음)

- 파일: `adop0003-amre-R1.1-rc-ce273ea-linux-x86_64-py312.tar.gz`
- 크기: 80,314,568 B (76.6 MiB)
- SHA-256: `2f1c6e57b563ffd640660e37a149a60a30cef3460c9cec1d02652c95cd362a69` — **오더 기록값과 일치**
- 확인 절차: 기존 아카이브 해시 재계산 → 일치 → 전달 폴더로 **바이트 복사** → 복사본 해시 재계산 → 일치
- 추가 확인:
  - 아카이브 내부 `SHA256SUMS.txt` 전 항목 검증: **352/352 OK**, 실패 0 (깨끗한 압축 해제본에서 `sha256sum -c`)
  - 아카이브 `app/` 트리를 커밋 `ce273ea` 의 `git ls-tree` blob 해시와 전수 비교: **완전 일치**(409개 엔트리, `app/` 파일 전부)
  - 아카이브 내부 `RC_INFO.json`: `product_sha=ce273ea…`, `contract_version=R1.0`(revision `R1.1`), `built_at=2026-12-14T18:59:23Z`, `linux-x86_64-py312` = `BUILT + TESTED`(증거 동봉), Windows/macOS = `NOT RUN`

### 1.2 증거 번들 (1회 전달용)

- 파일: `r1.1-linux-evidence-bundle.tar.gz` (1,916,384 B, 1.8 MiB)
- SHA-256: `ade42753a9aa9384c936738a86fefa621eb8e6569cd0ce52d24473354bacadd2`
- 구성(총 95개 파일 + `README_KO.md` + `INDEX.json`):

| 폴더 | 내용 |
| --- | --- |
| `00-identity/` | 아카이브 SHA-256 sidecar, 아카이브 내부 `RC_INFO.json`·`BUILD_TARGETS.md`·`MANIFEST.md`·`SHA256SUMS.txt`·`USER_MANUAL.md`, 전체 엔트리 목록, 내부 체크섬 검증 출력 |
| `01-benchmarks/` | `r11_bench_before.json`(수정 전 `bdd1dee`), `r11_bench_after.json`(수정 후 `ce273ea`, 100회 반복), `r11_bench_quick.json`, `BENCHMARK_SUMMARY_KO.md` |
| `02-verification-scripts/` | `verify_offline.sh`, `rc_smoke.py`, `rc_ui_check.py`, `socket_audit.py`, `report_info.py`, `netguard/sitecustomize.py`, `launchers.py`, `build_rc_package.py`, `offline_server.py`, Gate C `run_gate_c.sh`·`run_e2e_r11.sh`·`e2e_api_r11.py`·`e2e_ui_r11.py`·`probe2.py`·`probe3.py` |
| `03-verification-evidence/` | 최종 회차(`verify-final`) 환경·`smoke-full`·`smoke-persist`·`ui`·`rc_state`·소켓 감사 JSON, 설치/네트워크 가드/소켓/서버/UI 로그, UI 스크린샷 11장, Gate C E2E(`e2e_api_r11.json`, `e2e_ui_r11.json`)·서버 로그·스크린샷 3장, 직전 회차(`verify-ev`, `verify-ev2`) 결과 |
| `04-risk-and-decisions/` | `R11_NUMERICAL_REPORT.md`, `ACCEPTANCE_REVIEW_R1_1.md`(HOLD), `ADOP0003-R11-CLOSURE-REPORT.md`, PO 오더 3건, Gate A 승인, UAT 가이드, `RESIDUAL_RISKS_KO.md` |
| `05-hashes/` | `hash-chain.json`(커밋→트리→프런트엔드→wheel→아카이브), Linux wheel 28종 SHA-256, 프런트엔드 dist SHA-256 |

- 벤치마크 원본(합성 4인자 11×10×10×13 = 14,300 조합 / 100,100 측정, 4 vCPU 컨테이너, CPython 3.12.16):

| 측정 | 목표 | 수정 전 `bdd1dee` | 수정 후 `ce273ea` | 판정 |
| --- | --- | --- | --- | --- |
| 단건 예측 p95 | ≤ 100 ms | 7,663.02 ms (p50 3,500.63) | **6.57 ms** (p50 4.32, max 34.79) | PASS |
| 배치 1,000건 | ≤ 5 s | 3.542 s | **0.599 s** | PASS |
| fit p95 (무CV, 2회 표본) | ≤ 30 s | 21.847 s | 19.741 s | PASS |
| 10k 조합 + 100k 임포트 | ≤ 600 s | 17.224 s | 18.659 s | PASS |
| peak RSS | ≤ 1,024 MB | 820.4 MB | 815.7 MB | PASS |

  ※ `r11_bench_before.json` 은 수정 전 통합 커밋 `bdd1dee` 측정이며, JSON 자체에 SHA 필드가 없어 이 연결은 클로저 리포트 §2.2 기록에 근거한다(번들 `hash-chain.json` 에 명시). 공유 컨테이너라 fit/CV5 가 19~42초로 흔들린다는 종전 유보를 유지한다.

### 1.3 R1.0 기존 파일·권한

- 손대지 않았다. R1.0 관련 파일·권한·구성은 그대로이며, 이번에 만든 것은 R1.1 아카이브 사본·증거 번들·Windows 포터블 2종뿐이다.

### 1.4 비공개 Drive 업로드 — 완료

- 비공개 Google Drive `(Agent)AICP/ADOP0003` 하위 폴더(`R1.1-ce273ea-linux`, `Windows-Portable-UAT`) 업로드 완료 (R1.0 기존 파일·권한 무변경).
- 올린 것: `R1.1-ce273ea-linux` — 원본 아카이브 + `.sha256`, 증거 번들 + `.sha256` / `Windows-Portable-UAT` — R1.0·R1.1 포터블 ZIP + 각 `.sha256`, 한국어 인계 문서(`DELIVERY-20261215-001-README_KO.md`).
- 업로드 후 Drive 쪽 크기·MD5 를 로컬 파일과 대조해 **4종 산출물 전부 일치**함을 확인했다.
- 기존 R1.0 파일·폴더 권한은 손대지 않았다. 공개 릴리스·저장소에는 바이너리를 올리지 않았고, 이 문서에도 사설 링크·파일 ID 를 적지 않는다.
- 수령은 비공개 Drive `(Agent)AICP/ADOP0003` 의 위 두 하위 폴더에서 하면 된다. 파일 무결성은 각 `.sha256` 로, 인계 내용은 같은 폴더의 한국어 인계 문서로 확인한다.

---

## 2. §B — Windows x64 오프라인 포터블 2종

### 2.1 산출물

| | R1.0 | R1.1 |
| --- | --- | --- |
| ZIP 파일 | `adop0003-amre-R1.0-20e96fc-win64-portable.zip` | `adop0003-amre-R1.1-ce273ea-win64-portable.zip` |
| 크기 | 88,551,730 B (84.4 MiB) | 88,895,379 B (84.8 MiB) |
| SHA-256 | `2fb9ab2ae9d3fa3564cc24a7bf98f92e5d05a60e7076e8c387a49fac4b393903` | `b67f5c5be3e7fc8a2aff1dfe5c9873db728ebc1ac12c1c6c59c7c2d6bbbd6ea6` |
| 제품 SHA | `20e96fc8af5ed12cb0ef2cddc75813f50e07d953` | `ce273ea25d123680acccca096b95cd0d78070f86` |
| 계약 | wire R1.0 | wire R1.0 / revision R1.1 |
| 기본 포트 | 18080 (사용 중이면 18081~18099 자동) | 18081 (사용 중이면 18082~18100 자동) |
| ZIP 엔트리 | 7,143 | 7,214 |
| 압축 해제 폴더 | `adop0003-amre-R1.0-20e96fc-win64-portable/` | `adop0003-amre-R1.1-ce273ea-win64-portable/` |

### 2.2 구성 (두 ZIP 동일 레이아웃)

| 경로 | 내용 |
| --- | --- |
| `app/` | 해당 SHA 의 제품 트리(`git archive`) — 제품 코드 무변경 |
| `web/` | 같은 SHA 에서 `npm ci && npm run build` 로 만든 작업대 프런트엔드 |
| `runtime/` | CPython **3.12.10** embeddable amd64(python.org 공식 ZIP SHA-256 `4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3`) + 런타임 wheel 28종을 `runtime/Lib/site-packages` 에 사전 압축 해제. `python312._pth` = `python312.zip` / `.` / `Lib\site-packages` / `import site` |
| `sample-data/` | 같은 SHA 의 `samples/` 합성 데이터(모의 fixture, R1.1 은 화면 투어 포함) |
| `portable_server.py` | 런처: 127.0.0.1 전용 바인딩, 기본 포트→자동 대체, 선택한 소켓을 uvicorn 에 직접 전달(포트 선점 경쟁 제거), `run.pid`/`run.json`/`run.lock`, `/api/v1/health` 200 확인 후 기본 브라우저 열기, 로그 `logs/server-*.log` |
| `portable_stop.py` | `run.json` 의 PID·포트로 `/__portable/status` 신원 확인(Windows 는 이미지 경로까지) → `POST /__portable/shutdown` 정상 종료 → 20초 내 미종료 시 **그 PID 하나만** `taskkill /PID <pid> /F`. 이미지 이름·포트 점유자·프로세스 트리로 죽이지 않음 |
| `start.vbs` / `start.bat` / `stop.bat` | 창 숨김 시작(권장) / 콘솔 시작(진단) / 종료. ASCII+CRLF(코드페이지 안전), `%~dp0` 인용으로 한글·공백 경로 대응 |
| `data/`, `logs/` | 이 사본 전용. `AMRE_DATA_DB`·`AMRE_MODEL_REGISTRY`·`AMRE_ADAPTIVE_STATE`·`AMRE_ARTIFACT_DIR` 를 사본 내부로 고정 |
| `README_KO.txt`, `USER_MANUAL_KO.md`, `PORTABLE_STATUS.txt` | 한국어 실행 매뉴얼(문제 해결·UAT 체크리스트 8단계 포함) 및 상태 표시 |
| `PORTABLE_MANIFEST.json` | 제품 SHA, 런타임 버전·출처·해시, wheel 28종 해시, 진입점, 포트, 격리 규칙, `BUILT` vs `NOT RUN`, 정적 검사 14건 결과, 런처 자기시험 8건 결과 |
| `SHA256SUMS.txt` | 패키지 내 모든 파일 SHA-256 (7,142 / 7,213 줄) |

요구사항 대응:

- 관리자 권한·시스템 Python·pip·인터넷 **불필요**: 런타임·라이브러리·UI 내장, 압축 해제만으로 기동.
- 외부 바인딩 금지: 런처에 `0.0.0.0` 경로 없음(정적 검사), 127.0.0.1 만 바인딩. 보안 설정 완화 없음.
- 교차 종료 금지: stop 은 신원 확인된 해당 PID 만 종료.
- 두 버전 격리: 포트 18080/18081, `data/`·`logs/`·`run.pid` 사본별.
- 한글·공백 경로: 모든 실행 경로를 `%~dp0` 에서 인용해 파생, 런처는 `__file__` 기준 절대 경로만 사용.
- 경로 길이: ZIP 내부 최장 경로 **161자**(최상위 폴더 포함). 압축 해제 위치까지 합쳐 Windows 기본 한도 260자를 넘으면 기본 압축 풀기가 일부 파일을 건너뛸 수 있어, 매뉴얼·README 에 짧은 경로(`C:\AMRE`) 안내를 넣었다.

### 2.3 검증 — 실행한 것

| 계층 | 방법 | 결과 |
| --- | --- | --- |
| 정적 검사(패키지별 14건) | 런타임 파일, `_pth`, site-packages 15종, win_amd64 `.pyd` 260개, wheel 플랫폼 태그, 프런트엔드 자산, `app/` 트리 blob 동일성, 런처 ASCII/CRLF, 경로 인용, stop PID 격리, 루프백 전용, 데이터 격리, 호스트 경로 미포함 | **14/14 PASS ×2** |
| 런처 자기시험(패키지별 8 시나리오) | 시작+health+상태 기록 / 포트 충돌 자동 대체 / 사본별 data 분리 / 제어 엔드포인트 신원 / 동일 오리진 UI / stop 이 그 인스턴스만 / 중복 시작 거부 / 두 번째 사본 종료 | **8/8 PASS ×2** |
| 전달 ZIP 자체 검증(45건, 최종 재조립본으로 재실행) | ZIP 무결성(`unzip -t` 동등), 엔트리 명·단일 최상위 폴더, `_pth`, 자산, 런타임 라이브러리, 매니페스트 SHA·상태·포트, 호스트 경로 미포함, `SHA256SUMS` 정합, 그리고 **ZIP 을 풀어 R1.0·R1.1 동시 기동 → health·UI·제어 엔드포인트·data 분리 → 각각 stop** | **45/45 PASS** |

- 실행 계층은 모두 **Linux CPython 3.12.16 대체 런타임**이다(Windows 바이너리는 이 호스트에서 실행 불가). 그러므로 위 결과는 패키지 구조·런처 로직·격리 동작의 검증이며, **Windows 실행 검증이 아니다**.

### 2.4 검증 — 실행하지 않은 것

| 항목 | 상태 |
| --- | --- |
| Windows 실기: 압축 해제 → `start.vbs` → 브라우저 자동 열림 → 샘플 가져오기 → fit/predict → stop → 재기동 시 데이터 유지 → 두 버전 동시 실행 → 한글·공백 경로 | **NOT RUN / Overlord UAT** |
| 물리 폐쇄망(인터넷 차단 PC) 실행 | **NOT RUN** |
| Windows Defender / SmartScreen 동작 | **NOT RUN** |
| Chromium 이외 브라우저 | **NOT RUN** (종전 유보 유지) |

- 패키징 성공을 TESTED 로 표기하지 않았다. `PORTABLE_MANIFEST.json` 의 `status.windows_execution` = `NOT RUN / Overlord UAT`, `PORTABLE_STATUS.txt`·`USER_MANUAL_KO.md` §12 에도 같은 문구가 들어 있다.
- Overlord UAT 는 각 ZIP 의 `USER_MANUAL_KO.md` §12 체크리스트 8단계로 수행하고, 결과를 `status.windows_execution` 에 반영해 회신하면 된다.

---

## 3. 인계 파일 목록 (로컬 전달 폴더, git 미포함)

| 파일 | SHA-256 |
| --- | --- |
| `adop0003-amre-R1.1-rc-ce273ea-linux-x86_64-py312.tar.gz` | `2f1c6e57b563ffd640660e37a149a60a30cef3460c9cec1d02652c95cd362a69` |
| `r1.1-linux-evidence-bundle.tar.gz` | `ade42753a9aa9384c936738a86fefa621eb8e6569cd0ce52d24473354bacadd2` |
| `adop0003-amre-R1.0-20e96fc-win64-portable.zip` | `2fb9ab2ae9d3fa3564cc24a7bf98f92e5d05a60e7076e8c387a49fac4b393903` |
| `adop0003-amre-R1.1-ce273ea-win64-portable.zip` | `b67f5c5be3e7fc8a2aff1dfe5c9873db728ebc1ac12c1c6c59c7c2d6bbbd6ea6` |

부속: 각 `.sha256`, 인계 문서(`DELIVERY-20261215-001-README_KO.md`), ZIP 검증 원본 기록(`portable-verification/portable-zip-verification.json`, 요약 `PORTABLE-VERIFICATION-20261215-KO.md`).

---

## 4. 남은 확인 (PO/Overlord)

1. 비공개 Drive `(Agent)AICP/ADOP0003` 업로드 완료(§1.4) — 수령 확인만 남았다.
2. Windows 실기 UAT(§2.4) — Overlord 판정.
3. RLS λ=0.90/0.82 조사·조합 검색 테스트 국소 교정은 별도 교정 오더 소관이며, 이번 패키징은 해당 SHA 를 그대로 유지했다(재패키징 요구 없음).
