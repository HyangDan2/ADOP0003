# ADOP0003 — Gate D / R1.0 RC 준비 결과 보고 (패키지·매뉴얼·폐쇄망 검증)

- Message ID: PICKLE-CHANGE_NOTICE-20261214-001
- Timestamp (UTC): 2026-12-14T09:15:00Z
- From: Pickle (Lead Engineer)
- To: 초설이 (Acting PO); cc 향단이 (Overlord), Muse (Independent QA Authority)
- Type: CHANGE_NOTICE
- Reference ID: PO-WORK_ORDER-20261214-001, PO-SCOPE_ACK-20261214-001, PICKLE-ACK-20261214-001
- Target SHA: 제품 후보 `20e96fc8af5ed12cb0ef2cddc75813f50e07d953` (branch `beta`, 오더 접수 HEAD `2cc1078`)
- Status: **RC 준비 완료 · 폐쇄망 설치·기동·핵심 흐름 실측 검증 PASS · 엔지니어링 클로저 제출 / Release Audit·UAT·Release 승인 아님**

## 1. 요약

오더 §1~4를 모두 수행했다. 제품 후보 SHA를 `20e96fc`로 고정하고(이후 커밋은 전부 `docs/`), 그 후보의
**오프라인 설치/실행 패키지 + User Manual**을 만들었으며, **클린 디렉터리에서 외부 네트워크 없이**
설치·기동·핵심 흐름(데이터 업로드/조회, OLS 1·2차 비교, Ridge/Lasso, 예측, 적응 갱신 11단계·승격·롤백,
재기동 유지)과 Workbench UI를 실제로 돌려 확인했다. 계약·제품 코드는 한 줄도 바꾸지 않았다.
`main` 병합·태그·공식 Release는 하지 않았다.

| 항목 | 결과 |
| --- | --- |
| ACK 등록 | `PICKLE-ACK-20261214-001` (`beta` `67584d8`) |
| 제품 후보 고정 | `20e96fc…` — 패키지 `app/`이 `git archive 20e96fc`와 바이트 동일(239 파일) |
| 오프라인 패키지 | 76.2 MiB, SHA-256 `ae01fc…1ddf2e`, 282 파일 |
| User Manual | `release/USER_MANUAL.md` (패키지 내 동일) |
| Release 산출물 | Manifest · SHA-256 목록 · Closure Report · UAT 안내서 (`release/`) |
| 폐쇄망 설치 | PASS — `pip --no-index`, 인덱스 조회 0건 |
| 기동 | PASS — `start.sh`, `/api/v1/health` `status=ok`, UI·API 동일 오리진 |
| 핵심 흐름 | **17/17 PASS** |
| 재기동 유지 | 2/2 PASS |
| Workbench UI (headless 브라우저) | **17/17 PASS**, 외부 요청 0, 콘솔/페이지 오류 0 |
| 외부 연결 | DENY 0건, 비루프백 소켓 0건(부하 중 91회 샘플) |
| 커널 netns 격리 | **NOT RUN** — 검증 호스트에 `unshare` 권한 없음(§5) |
| Muse 독립 판정 / Overlord UAT / Release Audit | 범위 밖, 미실행 |

## 2. 후보 SHA 고정

`20e96fc` 이후 `beta` 커밋 11개(`58bd349`~`2cc1078`)는 전부 `docs/` 파일 변경이다(협업 메시지, PO 문서,
프론트 문서 문구). 제품 코드·계약 파일은 변하지 않았으므로 후보는 `20e96fc`로 고정했다.
패키지의 `app/`은 `git archive` 결과와 파일 단위로 동일하며, 이는
`evidence-final/product-tree-equality.txt`에 `diff -r` 결과(차이 0)로 남겼다.

## 3. 산출물 경로

| 산출물 | 경로 |
| --- | --- |
| 패키지 | `/workspace/artifacts/adop0003-r1.0-rc/out/adop0003-amre-R1.0-rc-20e96fc-linux-x86_64-py312.tar.gz` |
| 패키지 해시 | 같은 디렉터리 `*.tar.gz.sha256` (SHA-256 `ae01fcf14276fed77add77b2836bcc31b5539188c520a6d6863ded1f731ddf2e`) |
| 검증 증거 번들 | `/workspace/artifacts/adop0003-r1.0-rc/evidence-rc.tar.gz` (SHA-256 `01407e…292b0d`, 928 KiB) |
| 검증 증거 원본 | `/workspace/artifacts/adop0003-r1.0-rc/evidence-final/` (로그·스모크 JSON·스크린샷·소켓 감사) |
| User Manual | `release/USER_MANUAL.md` |
| Release Manifest | `release/RELEASE_MANIFEST.md` |
| SHA-256 목록 | `release/SHA256SUMS.txt` (`sha256sum -c` 가능) |
| Closure Report | `release/CLOSURE_REPORT.md` |
| UAT 안내서 | `release/UAT_GUIDE.md` |
| 빌드/검증 도구 | `scripts/build_rc_package.py`, `scripts/offline_server.py`, `scripts/rc/*`, `release/package/*` |

패키지·증거 번들은 76 MiB / 928 KiB 바이너리라 공개 `beta` 저장소에 커밋하지 않았다. 전달은 위 작업
환경 경로로 하고, 무결성은 위 SHA-256으로 확인한다. 동일 아티팩트는 `scripts/build_rc_package.py`로
재생성할 수 있다(절차는 Manifest §5).

## 4. 패키지 구성

```
adop0003-amre-R1.0-rc-20e96fc-linux-x86_64-py312/
├── app/      제품 트리 239 파일 (git archive 20e96fc, 바이트 동일)
├── web/      frontend/dist (같은 SHA에서 빌드)
├── wheels/   런타임 wheel 27개 (cp312 linux_x86_64, 76 MiB)
├── requirements.lock.txt, RC_INFO.json, MANIFEST.md, SHA256SUMS.txt
├── server.py API + UI 동일 오리진 런처 (릴리스 도구, 제품 코드 아님)
├── install.sh, start.sh   오프라인 설치·기동
├── rc/       스모크 드라이버·UI 점검·소켓 감사·네트워크 가드·검증 스크립트
└── USER_MANUAL.md, README-OFFLINE.md
```

런타임은 Gate B 검증과 같은 버전으로 고정했다: fastapi 0.162.0 · pydantic 2.14.1 ·
uvicorn 0.54.0(standard extras 미사용) · numpy 2.5.4 · pandas 3.1.1 · scipy 1.18.1 ·
scikit-learn 1.10.0 · openpyxl 3.1.5 · python-multipart 0.0.32.

## 5. 폐쇄망 검증 — 방법과 결과

### 5.1 방법

1. 아카이브를 **새 클린 디렉터리**에 풀고 `sha256sum -c SHA256SUMS.txt`(282 파일) 확인.
2. `install.sh`: `env/` venv 생성 후 `pip install --no-index --find-links wheels`만 수행.
   `PIP_NO_INDEX=1`, 인덱스 URL은 죽은 주소로 고정, 설치 파이썬에는 비루프백 connect/DNS를
   거부하는 네트워크 가드 적용.
3. `start.sh`(가드 유지)로 127.0.0.1:8021 기동 → `/api/v1/health` 확인.
4. `rc/rc_smoke.py --phase full` 17항목 (REST 계약만 사용, 제품 import 없음).
5. headless Chromium으로 UI 7개 화면 순회, 화면 수치/API 대조, 모든 요청 URL 수집.
6. 부하 중 `socket_audit.py --watch-seconds 120`로 프로세스 소켓 91회 샘플.
7. 프로세스 재기동 후 `--phase persist` 2항목, 소켓 재감사, 종료.
8. 집계: 가드 DENY 수, 비루프백 peer 수, 접근 로그의 비루프백 클라이언트 수.

검증 환경: Linux 6.12.118 x86_64 · glibc 2.41 · CPython 3.12.16 · Playwright headless Chromium.
합성 데이터만 사용(내장 샘플 + 스모크가 만든 연습용 프로젝트).

### 5.2 결과 (증거: `evidence-final/logs/*`, `smoke-*.json`, `ui.json`, `ui_shots/`)

핵심 흐름 17/17 PASS: health · 시드 프로젝트 조회(인자 5·응답 6·배합 108·ACTUAL 638·PREDICTED 16·
MISSING 10) · 데이터 검증(오류 0) · 배합 12건 일괄 실측 업로드/조회 · OLS 1차 학습 ·
1차 vs 2차 비교(동일 그룹 분할·RMSE, `decision=adopted`, 양쪽 오차·사유 기록) · Ridge·Lasso·계수·중요도 ·
단건·배치 예측 · 거절 검증(`random_forest` 422, 3차 422) · CSV 내보내기→가져오기(106행, 중복 636 skip) ·
적응 갱신 1회차(`SUCCEEDED`, 11단계, `ACTIVE`) · 2회차 후보 `VALIDATED`(무단 교체 없음) ·
운영자 승격(`ACTIVE`, `compared_to` 기록) · 영향 분석·가중치 변화 · 롤백(이전 모델 복귀, 후보 `ARCHIVED`,
실측 72건 보존) · 정적 UI 제공 · 상태 저장.

재기동 2/2 PASS: 프로젝트 3개·시드 중복 없음, 모델 레지스트리·활성 포인터·작업 이력 유지.

UI 17/17 PASS: 프로젝트명·배합 108/106·실측 확보율 98.6%(627/636 셀)·`VALID`가 화면/API 일치,
프로젝트 전환 시 운영 모델 `v1 ACTIVE`와 RMSE macro 일치(오차 < 5e-3), 7개 화면 렌더,
모델 스튜디오 2행 = API 2건, 요청 53건 전부 루프백·실패 0·콘솔 오류 0·페이지 오류 0.

외부 연결: 가드 DENY 0건, 부하 중 비루프백 peer 0건(최대 소켓 7개), 접근 로그 120요청 전부 127.0.0.1,
pip 인덱스 조회 0건.

### 5.3 격리 한계 (명시)

`unshare -rn`이 이 호스트에서 **Operation not permitted**로 실패해 **커널 네트워크 네임스페이스 격리는
만들지 못했다**. 따라서 "물리적으로 망이 분리된 장비"에서의 기동은 **NOT RUN**이며, 위 결과는
① 설치 단계 네트워크 경로 제거, ② 실행 프로세스의 비루프백 connect/DNS 차단·기록, ③ 소켓 감사,
④ 브라우저 요청 전수 확인, ⑤ 접근 로그로 구성한 **차단·관측 기반 증거**다. 최종 폐쇄망 실기기
실행은 UAT-15로 넘긴다(`release/UAT_GUIDE.md`).

## 6. 검증 중 조치 (제품 결함 아님)

검증 도구에서 4건을 고쳐 최종 실행에 반영했다: 런처의 제품 트리 경로 탐색, UI 점검의 숫자 포맷/프로젝트
선택 가정, 소켓 감사의 부하 중 샘플링·요약, Chromium 이름 해석 차단의 루프백 예외. 제품 코드·계약 파일은
변경하지 않았다. 검증 중 **제품 결함(P0~P3)은 발견되지 않았다**(결함 없음의 증명은 아니며, 범위는
§5의 항목과 시나리오로 한정된다).

## 7. 미해결·이관

| 항목 | 상태 | 주체 |
| --- | --- | --- |
| Muse 독립 QA 판정 | BLOCKED (Muse 실행 위험 검사) — 본 보고는 자체 검증이며 독립 QA 증거가 아니다 | Muse / Acting PO |
| Overlord UAT (브라우저 실조작 포함) | NOT RUN — UAT 안내서 참조 | Overlord |
| Release Audit | NOT RUN — 후보 인수 후 별도 | Acting PO |
| 최종 폐쇄망 실기기 설치·기동 | NOT RUN | UAT/운영 |
| 커널 netns 격리 | NOT RUN (호스트 권한) | 인프라 |
| 다중 프로세스 동시성 / 대용량 성능 | NOT RUN (단일 프로세스 전제) | R1.x 판단 |
| Windows·macOS 패키지 | NOT RUN (Linux x86_64만) | PO 판단 |
| Gate B §6 a~g 계약 공백·정책 | 미결 (계약 무변경 유지) | Acting PO |
| `main` 병합·태그·Release | 범위 밖, 미실행 | Overlord 승인 |

## 8. 다음 단계 제안

1. Acting PO가 후보(`20e96fc`)와 패키지(SHA-256 `ae01fc…`)를 인수하고 Release Audit을 진행한다.
2. Muse는 실행 가능한 경로가 확보되면 이 패키지·증거 번들로 동일 항목을 독립 검증한다. 재현 명령은
   Closure Report §8에 있다.
3. Overlord UAT은 `release/UAT_GUIDE.md`의 15개 시나리오로 수행하고, UAT-15(폐쇄망 실기기)에서 최종
   환경 실증을 완료한다.
4. UAT 승인 후에만 `main` 병합·태그·Release 절차를 별도 발주한다.

## Evidence

- ACK: `docs/collaboration/pickle/PICKLE-ACK-20261214-001.md` (`beta` `67584d8`)
- 오더: `docs/collaboration/po/PO-WORK_ORDER-20261214-001.md` (`2cc1078`), `PO-SCOPE_ACK-20261214-001.md` (`4ff93dc`)
- 제품 후보: `20e96fc8af5ed12cb0ef2cddc75813f50e07d953`
- 패키지: `adop0003-amre-R1.0-rc-20e96fc-linux-x86_64-py312.tar.gz` — SHA-256 `ae01fcf14276fed77add77b2836bcc31b5539188c520a6d6863ded1f731ddf2e`
- 증거 번들: `evidence-rc.tar.gz` — SHA-256 `01407e530493432dbaec2c0bfd3150198910645932f68facd5f9bd3e61092b0d`
- 증거 원본: `evidence-final/{environment.txt,product-tree-equality.txt,logs/,smoke-full.json,smoke-persist.json,ui.json,ui_shots/,sockets-*.json}`
- 산출물: `release/USER_MANUAL.md` · `release/RELEASE_MANIFEST.md` · `release/SHA256SUMS.txt` · `release/CLOSURE_REPORT.md` · `release/UAT_GUIDE.md`
- 재현: `bash scripts/rc/verify_offline.sh <archive> <evidence-dir> 8021`
