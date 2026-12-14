# ADOP0003 AMRE R1.0 — Engineering Closure Report (Gate D / RC 준비)

- 대상 오더: `PO-WORK_ORDER-20261214-001` (Gate D / R1.0 Release Candidate 준비)
- 참조: `PO-SCOPE_ACK-20261214-001` (모델 범위), `ADOP0003-CO-0001`, `PO-WORK_ORDER-20261213-001/002`
- 작성: Pickle (Lead Engineer)
- 작성일 (UTC): 2026-12-14
- 제품 후보 SHA: `20e96fc8af5ed12cb0ef2cddc75813f50e07d953`
- 상태: **RC 준비 완료 · 엔지니어링 클로저 제출 · 독립 QA/UAT/Release 승인 아님**

---

## 1. 목적과 범위

Gate B에서 통합된 제품 후보(`20e96fc`)를 **폐쇄망에서 설치·기동·사용할 수 있는 Release Candidate
패키지**로 만들고, 외부 네트워크 없이 설치·기동·핵심 흐름이 실제로 동작함을 증거와 함께 확인한다.
오더의 명시 범위 밖인 다음 항목은 수행하지 않았다: 새 기능, 계약 변경, 현업 재료비율 가정, 유료
서비스·외부 인프라, `main` 병합·태그·공식 Release.

## 2. 후보 고정

| 구분 | SHA | 비고 |
| --- | --- | --- |
| 제품 후보 | `20e96fc8af5ed12cb0ef2cddc75813f50e07d953` | Gate B 통합본, mock → 실 엔진 |
| 오더 접수 시 `beta` HEAD | `2cc1078b6bf611df3c105504b7d9a8d9d538756a` | 이후 커밋은 전부 `docs/` |
| 이 보고 시점 `beta` HEAD | RC 문서 커밋 (저장소 `git log` 확인) | 제품 코드 변경 없음 |

`20e96fc..2cc1078` 사이 11개 커밋은 `docs/` 파일만 바꾼다. 패키지 `app/`은 `git archive
20e96fc`와 **바이트 동일**임을 확인했다(`evidence-final/product-tree-equality.txt`, 239 파일).

## 3. 산출물

| 산출물 | 위치 | 내용 |
| --- | --- | --- |
| 오프라인 패키지 | `/workspace/artifacts/adop0003-r1.0-rc/out/adop0003-amre-R1.0-rc-20e96fc-linux-x86_64-py312.tar.gz` | 76.2 MiB, SHA-256 `412c67…e870` |
| Release Manifest | `release/RELEASE_MANIFEST.md` | 아티팩트·해시·구성·빌드·검증 요약 |
| SHA-256 목록 | `release/SHA256SUMS.txt` | 릴리스 문서 + 아티팩트 + 증거 번들 |
| User Manual | `release/USER_MANUAL.md` (패키지 내 동일) | 설치·기동·화면별 업무 흐름·환경변수·트러블슈팅·검증 상태 |
| UAT 안내서 | `release/UAT_GUIDE.md` | UAT 시나리오·기대결과·기록 양식 |
| Closure Report | 이 문서 | 방법·결과·제한·미해결 |
| 검증 증거 번들 | `/workspace/artifacts/adop0003-r1.0-rc/evidence-rc.tar.gz` | 로그·스모크 JSON·스크린샷·소켓 감사 (940,664 B) |
| ACK | `docs/collaboration/pickle/PICKLE-ACK-20261214-001.md` | 오더 인수 |
| RC 준비 보고 | `docs/collaboration/pickle/PICKLE-CHANGE_NOTICE-20261214-001.md` | `beta` 회신 |

빌드·검증 도구(모두 릴리스 도구, 제품 코드 아님):
`scripts/build_rc_package.py`, `scripts/offline_server.py`, `scripts/rc/verify_offline.sh`,
`scripts/rc/rc_smoke.py`, `scripts/rc/rc_ui_check.py`, `scripts/rc/socket_audit.py`,
`scripts/rc/netguard/sitecustomize.py`, `release/package/{install.sh,start.sh,README-OFFLINE.md}`.

## 4. 검증 방법

### 4.1 환경

| 항목 | 값 |
| --- | --- |
| 호스트 | Linux `6.12.118-guest-1.2` x86_64, glibc 2.41 (Debian 13) |
| 런타임 | CPython 3.12.16 (패키지가 요구하는 3.12 계열) |
| 브라우저 | Playwright headless Chromium (검증 호스트 도구, 패키지 미포함) |
| 데이터 | 합성 데이터만 사용 (제품 내장 샘플 + 스모크 스크립트가 만든 연습용 프로젝트) |
| 포트 | 8021 (루프백) |

### 4.2 절차 (스크립트 1회 실행으로 전체 재현)

```bash
bash scripts/rc/verify_offline.sh \
  /workspace/artifacts/adop0003-r1.0-rc/out/adop0003-amre-R1.0-rc-20e96fc-linux-x86_64-py312.tar.gz \
  /workspace/artifacts/adop0003-r1.0-rc/evidence-final 8021
```

1. **클린 디렉터리 전개** — 새 디렉터리에 아카이브 해제 → `sha256sum -c SHA256SUMS.txt`(282 항목, 패키지 283 파일).
2. **오프라인 설치** — `install.sh`가 `env/` venv를 만들고 `pip install --no-index --find-links
   wheels -r requirements.lock.txt`만 수행. `PIP_NO_INDEX=1`, 인덱스 URL은 죽은 주소로 고정.
   설치 파이썬 프로세스에는 **네트워크 가드**(`rc/netguard/sitecustomize.py`)가 걸려 있어
   비루프백 `connect`/`sendto`/DNS 해석은 즉시 실패하고 시도가 로그로 남는다.
3. **기동** — `start.sh`(가드 유지)로 127.0.0.1:8021 기동, `/api/v1/health` 대기.
4. **핵심 흐름** — `rc/rc_smoke.py --phase full` (17개 항목, REST 계약만 사용).
5. **Workbench UI** — headless Chromium으로 7개 화면 순회·화면/API 수치 대조
   (`--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1`로 외부 이름 해석 차단).
6. **부하 중 소켓 감사** — `socket_audit.py --watch-seconds 120`가 0.2초 간격으로 프로세스 소켓을
   샘플링(전체 구간 91회), 비루프백 peer 기록.
7. **재기동 검증** — 프로세스 종료 후 같은 데이터 디렉터리로 재기동, `--phase persist` 2개 항목.
8. **요약** — 가드 DENY 수, 비루프백 peer 수, 접근 로그의 비루프백 클라이언트 수를 집계.

### 4.3 격리 방식 — 정확한 한계

- 이 검증 호스트에서는 `unshare -rn`이 **Operation not permitted**로 실패해 **커널 네트워크
  네임스페이스 격리를 만들 수 없었다**(`evidence-final/environment.txt`). 이 항목은 **NOT RUN**이다.
- 대신 다음을 동시에 적용해 "외부로 나가는 연결이 실제로 없다"를 증명했다.
  1. 설치 단계: pip `--no-index` + 인덱스 URL 무효화 → 패키지 색인 접근 경로 자체가 없음(로그 0건).
  2. 실행 단계: 파이썬 네트워크 가드가 비루프백 `connect`/`sendto`/`getaddrinfo`를 거부하고 시도
     시각·대상과 함께 기록(DENY 0건 = 시도 자체가 없었음).
  3. 프로세스 소켓 감사: 부하 중 91회 샘플에서 비루프백 peer 0건.
  4. 브라우저: 모든 요청 URL이 `http://127.0.0.1:8021`(53건), 실패 요청 0건, 외부 도메인 요청 0건.
  5. 서버 접근 로그: 120요청 전건 클라이언트 `127.0.0.1`, 비루프백 클라이언트 0줄.
- 즉 "외부 연결이 없었다"는 관측·차단 증거는 확보했지만, **커널 수준에서 물리적으로 차단된
  환경(예: NIC 없는 별도 장비)에서의 기동은 실증하지 못했다.** 최종 폐쇄망 실기기 실행은 UAT
  단계 항목으로 남긴다.

## 5. 검증 결과

### 5.1 핵심 흐름 (17/17 PASS, `evidence-final/logs/smoke-full.log`)

| # | 항목 | 실측 |
| --- | --- | --- |
| 1 | health | `status=ok`, `seeded=true` |
| 2 | 시드 프로젝트 조회 | 인자 5 · 응답 6 · 배합 108 · ACTUAL 638 · PREDICTED 16 · MISSING 10 |
| 3 | 데이터 검증 | `is_valid=true`, 오류 0 (경고 2: 제외 배합의 실측) |
| 4 | 데이터 업로드(일괄 실측) | 배합 12건 생성 → 실측 12건 등록·조회 일치 |
| 5 | OLS 1차 학습 | `mdl_…`, RMSE macro 기록 |
| 6 | 1차 vs 2차 비교 | 동일 그룹 분할·RMSE, `decision=adopted`, 양쪽 오차 기록, 사유 문자열 |
| 7 | Ridge · Lasso 학습 | 두 모델 적합, 계수 1항, 중요도 1행 |
| 8 | 단건·배치 예측 | 단건 `predicted_values`, 배치 5건 레코드 |
| 9 | 거절 검증 | `random_forest` 422, `polynomial_degree=3` 422 |
| 10 | CSV 내보내기→가져오기 | 106행, SHA-256 64자, 중복 636행 skip, 검증 유효 |
| 11 | 적응 갱신 1회차 | `SUCCEEDED`, progress 100, 모델 `ACTIVE`, 프로젝트 활성 포인터 일치 |
| 12 | 적응 갱신 2회차 | 후보 `VALIDATED`, 기존 활성 모델 유지(무단 교체 없음) |
| 13 | 운영자 승격 | 새 모델 `ACTIVE`, `compared_to` = 기존 모델 |
| 14 | 영향 분석·가중치 변화 | 영향 6행, `max_abs_delta` 2.14698 |
| 15 | 롤백 | 이전 모델 복귀, 후보 `ARCHIVED`, 작업 이력 2건, ACTUAL 72건 보존 |
| 16 | 정적 UI 제공 | `/` 200(index.html), `/assets/index-BzgG91lD.js` 200 (400,885 B) |
| 17 | 상태 저장 | 후속 재기동 검증용 상태 파일 |

### 5.2 재기동 유지 (2/2 PASS, `logs/smoke-persist.log`)

- 프로젝트 3개 유지, 시드 중복 생성 없음, 시드 배합 108 유지.
- 모델 레지스트리 유지: 기준 모델 `ACTIVE`, 후보 `ARCHIVED`, 활성 포인터 동일, 갱신 작업 2건,
  이전에 학습한 OLS 모델 조회 가능.

### 5.3 Workbench UI (17/17 PASS, `logs/ui.log`, `ui.json`, `ui_shots/`)

| 항목 | 결과 |
| --- | --- |
| 프로젝트명·배합 수(108/106)·실측 확보율(98.6%, 627/636 셀)·검증 상태(VALID) | 화면=API 일치 |
| 프로젝트 전환 → 운영 모델 패널 | `v1 ACTIVE` 표시, RMSE macro 화면/API 오차 < 5e-3 |
| 7개 화면 렌더 | 개요·인자·응답·배합 워크시트·모델 스튜디오·적응 갱신·영향 분석·이력·설정 |
| 모델 스튜디오 레지스트리 | API 모델 2건 = 화면 2행(v2 ARCHIVED · v1 ACTIVE) |
| 네트워크 | 요청 53건 전부 루프백, 실패 0, 콘솔 오류 0, 페이지 오류 0 |

스크린샷 8장: `ui_shots/01-overview.png` … `08-history.png`.

### 5.4 외부 연결

| 지표 | 값 |
| --- | --- |
| 네트워크 가드 DENY (비루프백 connect/DNS 시도) | **0** (`logs/netguard.log`) |
| 부하 중 소켓 샘플 | 91회, 최대 소켓 7개, 비루프백 peer **0** |
| 재기동 후 소켓 | 리스너 1개(127.0.0.1), 비루프백 peer **0** |
| 접근 로그 | 120요청 전부 `127.0.0.1` |
| pip 인덱스 조회 | 0건 |

## 6. 발견 사항·결함

검증 중 **제품 결함(P0~P3)은 발견되지 않았다.** 검증 도구 쪽에서 두 가지를 고쳐 다시 실행했다
(제품 무관, 최종 실행에는 반영됨).

| # | 내용 | 분류 | 처리 |
| --- | --- | --- | --- |
| 1 | 런처가 패키지 루트가 아닌 `scripts/`에서 실행될 때 제품 트리를 못 찾음 | 검증/도구 | 경로 후보 확장, 저장소·패키지 양쪽 동작 |
| 2 | UI 점검 스크립트의 숫자 포맷·프로젝트 선택 가정이 실제 화면과 불일치 | 검증/도구 | API 값 기반 대조로 수정 |
| 3 | 소켓 감사가 부하 중 샘플링을 못 하고 종료 시 요약이 비는 문제 | 검증/도구 | 2초 간격 진행 기록 + JSON 즉시 갱신 |
| 4 | Chromium 이름 해석 차단 규칙이 루프백까지 막아 UI 검증 불가 | 검증/도구 | `EXCLUDE 127.0.0.1` 추가 |

제품 측 관찰(결함 아님, PO 판단 항목 유지): Gate B 보고 §6 a~g의 계약 공백·정책 항목은 그대로
미결이며 이번 작업에서 계약을 바꾸지 않았다. 특히 `SUM_100_GROUP` 구성원 개별 예측 시 그룹 합이
정확히 100이 되지 않는 동작은 승격 게이트가 후보를 HELD로 잡는 의도된 방어다.

## 7. 미해결·이관 항목

| # | 항목 | 상태 | 다음 주체 |
| --- | --- | --- | --- |
| 1 | Muse 독립 QA 판정 | **BLOCKED** (Muse 실행 위험 검사) — 이 보고의 자체 검증은 독립 QA 증거가 아니다 | Muse / Acting PO |
| 2 | Overlord UAT (브라우저 실조작 포함) | NOT RUN | Overlord (향단이) — `release/UAT_GUIDE.md` |
| 3 | Release Audit (후보 인수 후 독립 감사) | NOT RUN | Acting PO (초설이) |
| 4 | 최종 폐쇄망 실기기(망 분리 장비) 설치·기동 | NOT RUN — 이번 실행은 루프백 + 연결 차단·감사 | UAT/운영 |
| 5 | 커널 네트워크 네임스페이스 격리 검증 | NOT RUN — 호스트 권한 제약 | 인프라 담당 |
| 6 | 다중 프로세스(`uvicorn --workers > 1`) 동시성 | NOT RUN — 단일 프로세스 전제 | R1.x 판단 |
| 7 | 대용량 성능(수천 배합·수만 측정) | NOT RUN | R1.x 판단 |
| 8 | Windows / macOS 패키지 | NOT RUN — Linux x86_64만 빌드·검증 | PO 판단 |
| 9 | Gate B §6 a~g 계약 공백·정책 결정 | 미결 | Acting PO |
| 10 | `main` 병합·태그·공식 Release | 범위 밖, 미실행 | Overlord 승인 |

## 8. 재현·확인 방법

```bash
# 아티팩트 무결성
sha256sum -c /workspace/artifacts/adop0003-r1.0-rc/out/*.sha256

# 전체 폐쇄망 검증 재실행 (약 1~2분, 포트 8021)
bash scripts/rc/verify_offline.sh <archive> <evidence-dir> 8021

# 증거 원본
evidence-final/logs/verify.log            # 요약
evidence-final/logs/install.log           # 오프라인 설치
evidence-final/logs/server-{1,2}.log      # 기동·접근 로그
evidence-final/logs/smoke-*.log           # 핵심 흐름·재기동
evidence-final/logs/ui.log                # UI 점검
evidence-final/logs/netguard.log          # 외부 연결 시도 기록
evidence-final/sockets-*.json             # 소켓 감사
evidence-final/ui_shots/*.png             # 7개 화면 + 운영 모델 화면
evidence-final/product-tree-equality.txt  # app/ = 후보 SHA 증명
```

## 9. 결론

- 제품 후보 `20e96fc` 기준 **R1.0 Release Candidate 패키지와 User Manual이 준비되었고**,
  클린 디렉터리에서의 오프라인 설치·기동·핵심 흐름(데이터·회귀·예측·적응 갱신)·재기동 유지·
  Workbench UI가 **실측 증거와 함께 확인**되었다.
- 외부 연결은 차단·감사 기준으로 0건이나, **커널 수준 격리·최종 폐쇄망 실기기 실행은 미실행**이다.
- 따라서 이 문서는 **엔지니어링 클로저(RC 준비 완료) 선언**이며, 독립 QA PASS·UAT 승인·Release
  승인이 아니다. 후보 인수와 Release Audit, UAT는 Acting PO/Overlord 절차로 넘긴다.
