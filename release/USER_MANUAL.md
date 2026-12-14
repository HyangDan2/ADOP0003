# ADOP0003 AMRE R1.0 Release Candidate — User Manual

- 제품: **ADOP0003 Adaptive Material Ratio Engine (AMRE)**
- 릴리스: **R1.0 Release Candidate** (공식 Release 아님)
- 제품 후보 SHA: `20e96fc8af5ed12cb0ef2cddc75813f50e07d953` (`HyangDan2/ADOP0003`, branch `beta`)
- 계약 버전: R1.0 · API `3.1` · 프론트 React 19 + TypeScript + Vite
- 대상 환경: **외부 네트워크가 없는 폐쇄망 Linux x86_64**

이 문서는 RC 패키지를 받은 운영·검증 담당자가 설치부터 핵심 업무 흐름까지 스스로 수행할 수 있도록
쓴 안내서입니다. 계약·아키텍처의 정본은 저장소의 `docs/architecture/`(CONTRACT_LOCK, API_SPEC,
ARCHITECTURE)이며, 이 문서는 그 계약을 바꾸지 않고 사용 절차만 설명합니다.

---

## 1. 이 제품이 하는 일

배합 비율(Material Ratio) 설계 · 실측 데이터 축적 · 회귀모델 학습 · 미측정 배합 예측 ·
신규 데이터에 따른 적응 갱신을 **폐쇄망 안에서 단독으로** 수행합니다.

| 단계 | 화면 | 내용 |
| --- | --- | --- |
| 1. 인자·응답 정의 | 인자·응답 | 연속형(범위·이산값)·범주형 인자, 응답과 제약(연속·상하한·비율·합계 100 그룹) |
| 2. 배합 설계 | 배합 워크시트 | 전체 요인 설계(full factorial) 조합 생성, 제외(exclusion) 관리 |
| 3. 실측 입력 | 배합 워크시트 | 셀 직접 입력, CSV/XLSX 가져오기, 일괄 등록 |
| 4. 모델 학습 | 모델 스튜디오 | OLS(1차·2차), Ridge, Lasso 적합·평가·계수·중요도, 1차 vs 2차 비교 |
| 5. 예측 | 배합 워크시트·모델 스튜디오 | 단건·배치 예측, PREDICTED는 실측과 분리 저장 |
| 6. 적응 갱신 | 적응 갱신 | 11단계 갱신 작업, 승격 게이트(7종), 운영자 승격, 롤백 |
| 7. 영향 분석 | 영향 분석 | 모델 교체 전후 배합별 예측 변화·가중치 변화·실측 오차 개선/악화 |
| 8. 이력·설정 | 이력·설정 | 스냅샷, 모델 버전, 갱신 이력, 저장 경로 확인 |

R1.0 모델 범위(고정): **OLS/다중선형회귀, Ridge, Lasso 필수**. 다항항은 1차(기본)·2차(선택) 입력
옵션이며 별도 알고리즘으로 등록하지 않습니다. Elastic Net·트리 계열(Random Forest, Gradient
Boosting)은 R1.0 범위가 아닙니다. 계약에 없는 알고리즘·3차 이상 다항 요청은 `422`로 거절됩니다.

---

## 2. 패키지 구성

```
adop0003-amre-R1.0-rc-20e96fc-linux-x86_64-py312/
├── app/                  제품 트리 (후보 SHA 그대로, git archive)
├── web/                  프론트엔드 빌드 결과 (같은 SHA에서 빌드)
├── wheels/               런타임 wheel 27개 (cp312 linux_x86_64)
├── requirements.lock.txt 런타임 의존성 고정 목록
├── server.py             API + UI 동시 제공 런처 (릴리스 도구)
├── install.sh            오프라인 설치 (venv + pip --no-index)
├── start.sh              기동 스크립트
├── rc/                   폐쇄망 스모크 드라이버·UI 점검·소켓 감사·네트워크 가드
├── USER_MANUAL.md        이 문서
├── MANIFEST.md           패키지 구성·빌드 방법
├── RC_INFO.json          제품 SHA·빌드 정보
└── SHA256SUMS.txt        패키지 내 모든 파일의 SHA-256
```

`app/`은 후보 SHA의 트리를 **그대로** 담습니다. 패키지가 추가하는 것은 `server.py`,
설치·기동 스크립트, `rc/` 검증 도구, 문서뿐이며 제품 코드·계약 파일은 수정하지 않습니다.

---

## 3. 요구 사항

| 항목 | 요구 값 | 확인 방법 |
| --- | --- | --- |
| OS | Linux x86_64, glibc 2.17 이상 | `uname -srm` |
| Python | **CPython 3.12.x** | `python3 -V` |
| 디스크 | 약 400 MiB | `df -h` |
| 네트워크 | 설치·기동·사용 중 외부 연결 불필요 | — |
| 브라우저 | 최신 Chromium 계열 또는 Firefox (로컬 접속) | — |

Python 3.12가 없는 폐쇄망에서는 배포판 설치 미디어로 3.12를 먼저 설치해야 합니다.
패키지의 wheel은 cp312 전용이며, 다른 버전에서는 `install.sh`가 즉시 중단합니다.

---

## 4. 설치

```bash
tar -xzf adop0003-amre-R1.0-rc-20e96fc-linux-x86_64-py312.tar.gz
cd adop0003-amre-R1.0-rc-20e96fc-linux-x86_64-py312
sha256sum -c SHA256SUMS.txt      # 패키지 무결성 확인
./install.sh
```

- `install.sh`는 `env/` 가상환경을 새로 만들고 `wheels/`만 사용해 설치합니다
  (`pip --no-index --find-links wheels`). 네트워크 인덱스를 조회하지 않습니다.
- 재설치가 필요하면 `./install.sh`를 다시 실행합니다(`env/`를 새로 만듭니다). 데이터(`var/`)는
  건드리지 않습니다.
- 설치가 끝나면 런타임 버전 표가 출력됩니다. `release` 검증 환경과 같은 버전:

| 패키지 | 버전 |
| --- | --- |
| fastapi | 0.162.0 |
| pydantic | 2.14.1 |
| uvicorn | 0.54.0 |
| numpy | 2.5.4 |
| pandas | 3.1.1 |
| scipy | 1.18.1 |
| scikit-learn | 1.10.0 |
| openpyxl | 3.1.5 |
| python-multipart | 0.0.32 |

---

## 5. 기동과 접속

```bash
./start.sh                        # 기본: 127.0.0.1:8000
AMRE_PORT=8080 ./start.sh         # 포트 변경
```

| 주소 | 용도 |
| --- | --- |
| `http://127.0.0.1:8000/` | Workbench UI (모든 화면) |
| `http://127.0.0.1:8000/docs` | OpenAPI 문서 (계약 확인) |
| `http://127.0.0.1:8000/api/v1/health` | 상태 확인 (`{"status":"ok","seeded":true,...}`) |

- 서버는 **127.0.0.1에만** 바인딩됩니다. 다른 PC에서 접속해야 하면 SSH 포트 전달 등 폐쇄망 내부
  수단을 사용하십시오(외부 노출 목적의 0.0.0.0 바인딩은 하지 않습니다).
- 종료는 실행 창에서 `Ctrl+C`입니다.
- 최초 기동 시 데이터베이스가 비어 있으면 **합성 샘플 프로젝트**(인자 5 · 응답 6 · 배합 108 ·
  실측 638)가 자동 생성됩니다. 실제 데이터를 쓰려면 `AMRE_SEED=0`으로 기동하거나 샘플을 지우고
  새 프로젝트를 만드십시오.

### 저장 위치와 환경변수

| 환경변수 | 기본값 | 내용 |
| --- | --- | --- |
| `AMRE_DATA_DIR` | `<패키지>/var` | 아래 경로들의 기준 디렉터리 |
| `AMRE_DATA_DB` | `<데이터>/amre.sqlite3` | 프로젝트·인자·배합·측정·스냅샷 (SQLite, WAL) |
| `AMRE_MODEL_REGISTRY` | `<데이터>/models/registry.json` | 모델 버전 레지스트리 (재기동 후 유지) |
| `AMRE_ARTIFACT_DIR` | `<데이터>/artifacts` | 모델 아티팩트 JSON |
| `AMRE_ADAPTIVE_STATE` | `<데이터>/adaptive/state.json` | 갱신 작업·승격·활성 모델 포인터 |
| `AMRE_PROMOTION_POLICY` | 없음 | 승격 게이트 임계값 JSON (선택) |
| `AMRE_SEED` | `1` | `0`이면 샘플 프로젝트를 만들지 않음 |
| `AMRE_PORT` | `8000` | 수신 포트 |
| `AMRE_LOG_LEVEL` | `info` | uvicorn 로그 수준 |

백업은 `AMRE_DATA_DIR` 디렉터리 전체를 서비스 중지 후 복사하는 방식이 가장 확실합니다
(SQLite WAL 파일 포함). 복원은 같은 경로에 되돌려 놓고 기동하면 됩니다.

---

## 6. 핵심 업무 흐름

각 화면 오른쪽 위 **튜토리얼** 버튼에서 8단계 안내를 다시 볼 수 있습니다.

### 6.1 프로젝트와 인자·응답

1. 상단 프로젝트 선택기에서 프로젝트를 고르거나 새로 만듭니다.
2. **인자·응답** 화면에서 인자를 추가합니다.
   - 연속형: 이름, 표시명, 범위(min/max/step), 이산값 목록
   - 범주형: 수준(level) 목록
3. 응답을 추가합니다. 제약 유형: `continuous`, `bounded`(상·하한), `percentage_0_100`,
   `sum_100_group`(그룹 합 100).
4. 이미 모델이 참조하는 인자·응답은 삭제가 차단됩니다(계약상 보호).

### 6.2 배합 설계와 실측 입력

1. **배합 워크시트**에서 `전체 요인 설계`로 조합을 생성합니다(최대 개수 지정).
2. 필요 없는 조합은 제외(exclusion) 처리합니다. 제외 배합의 실측은 학습에 쓰이지 않으며
   검증 리포트에 경고로 표시됩니다.
3. 실측값은 셀을 눌러 직접 입력하거나 `가져오기`로 CSV/XLSX를 올립니다.
   - 가져오기는 미리보기(dry run)로 검증 결과를 먼저 확인할 수 있습니다.
   - 같은 배합·응답 행은 중복으로 인식되어 건너뜁니다.
4. `내보내기`로 현재 데이터를 CSV/XLSX로 받을 수 있습니다(예측값 포함 여부 선택).
5. PREDICTED는 실측(ACTUAL)이 아니며 학습 입력으로 쓰이지 않습니다. 두 값은 항상 별도 열입니다.

### 6.3 모델 학습 (OLS·Ridge·Lasso)

**모델 스튜디오**에서 알고리즘(OLS / Ridge / Lasso), 다항 차수(1차 기본, 2차 선택), 교호작용,
결측 처리, 표준화, 테스트 비율, CV 폴드를 정하고 `모델 학습`을 실행합니다.

- **1차 vs 2차 비교**: 2차를 선택하면 같은 배합 그룹 분할(교집합 0), 같은 지표(RMSE)로 두 모형을
  비교하고, 검증 오차가 **엄격히 더 낮을 때만** 2차를 채택합니다. 채택/유지 결정과 사유가 모델에
  기록되어 화면에서 확인할 수 있습니다.
- 2차 모형을 추정할 수 없는 데이터(모든 연속 인자가 2수준 등)에서는 1차를 유지하고 사유를 남깁니다.
- 학습 결과에는 응답별 RMSE·MAE·R²·MAPE, train/test 건수, 계수, 표준화 계수 기반 중요도가 포함됩니다.
- 학습된 모델은 `CANDIDATE`로 등록되며, 운영 모델이 되려면 적응 갱신의 게이트와 승격 절차를
  거쳐야 합니다.

### 6.4 예측

- 워크시트에서 모델을 선택하고 `예측`을 실행하면 미측정 셀에 PREDICTED가 채워집니다.
- 단건 예측은 배합을 지정하거나 인자값을 직접 넣어 실행할 수 있습니다.
- 배치 예측은 예측 이벤트를 반환하며, 화면에서 PREDICTED로 저장하는 2단계 절차를 사용합니다.

### 6.5 적응 갱신·승격·롤백

1. **적응 갱신**에서 `갱신 작업`을 만듭니다. 전략은 `full_retrain`(R1.0 지원), `auto_promote` 여부를
   정합니다. `incremental`/`windowed`는 R1.0에서 `422`로 거절됩니다(ADR-0003-01).
2. `학습 실행`을 누르면 11단계가 순서대로 수행됩니다:
   실측 등록 → 데이터 스냅샷 → 활성 모델 조회 → 후보 학습 → 모델 비교 → 품질·제약 검증 →
   전체 배합 재예측 → 영향 분석 → 승격 결정 → 원자적 활성화 → 변경 이력.
3. 승격 게이트 7종: 학습 성공, 검증 성능, 수치 안정성, 응답 제약, 과도한 예측 변동, 데이터 충분성,
   전체 재예측. 하나라도 실패하면 후보는 `CANDIDATE`로 남고 운영 모델은 바뀌지 않습니다.
4. `auto_promote=false`이면 게이트를 통과한 후보가 `VALIDATED`로 남고, 운영자가 `승격`해야
   `ACTIVE`가 됩니다(무단 교체 없음). 승격 시 `expected_active_model_version_id`로 동시 변경을
   방지합니다.
5. `롤백`은 지정한 모델을 다시 운영 모델로 되돌리고, 직전 모델은 `ARCHIVED`로 보관합니다.
   실측 데이터는 승격·롤백으로 삭제되지 않습니다.

### 6.6 영향 분석과 이력

- **영향 분석**: 교체 전후 모델의 배합별 예측 변화, 최대 변화, Heatmap, 실측 오차 개선/악화 건수.
- **이력·설정**: 스냅샷 목록(복원 가능), 모델 버전, 갱신 작업 이력, 현재 저장 경로.
- 스냅샷은 불변이며 `content_hash`로 내용을 증명합니다.

---

## 7. API로 직접 쓰기

UI와 동일한 계약이 `/api/v1`에 있습니다. 예:

```bash
B=http://127.0.0.1:8000/api/v1
curl -s $B/health
curl -s "$B/projects"                             # 프로젝트 목록
curl -s "$B/projects/<prj_id>/detail"             # 인자·응답·건수·활성 모델
curl -s "$B/projects/<prj_id>/dataset/validate"   # 데이터 검증 리포트
curl -s -X POST "$B/projects/<prj_id>/models/fit" \
  -H 'Content-Type: application/json' \
  -d '{"algorithm":"ridge","response_ids":["<rsp_id>"],"preprocessing":{"polynomial_degree":1}}'
```

전체 스키마는 `/openapi.json` 또는 `/docs`, 정본은 저장소 `docs/architecture/API_SPEC.json`입니다.
모든 오류는 `{code, message, details, request_id, timestamp, contract_version}` 봉투로 돌아옵니다.

패키지에 포함된 스모크 드라이버로 핵심 흐름 전체를 한 번에 확인할 수 있습니다.

```bash
./rc/rc_smoke.py --base http://127.0.0.1:8000 --phase full --state rc_state.json
./rc/rc_smoke.py --base http://127.0.0.1:8000 --phase persist --state rc_state.json  # 재기동 후
```

`rc_smoke.py`는 데이터 업로드/조회, OLS 1·2차 비교, Ridge·Lasso, 예측, 거절 검증, CSV 왕복,
적응 갱신·승격·롤백, 정적 UI 제공까지 순서대로 확인하고 항목별 PASS/FAIL을 출력합니다.
주의: 이 스크립트는 데이터를 **추가로 만듭니다**(연습용 프로젝트 2개). 실제 운영 데이터가 들어 있는
DB에서는 실행하지 마십시오.

---

## 8. 문제 해결

| 증상 | 원인/조치 |
| --- | --- |
| `install: CPython 3.12.x is required` | Python 버전 불일치. 3.12 설치 후 `PYTHON=/path/python3.12 ./install.sh` |
| `install: 'python3' not found` | `PYTHON=/usr/bin/python3.12 ./install.sh` |
| `No matching distribution found ... --no-index` | `wheels/`가 없거나 손상. `sha256sum -c SHA256SUMS.txt`로 확인 후 재해제 |
| 기동은 되는데 화면이 안 뜸 | `web/` 누락 여부 확인(`web/index.html`). 서버 로그의 `workbench UI NOT MOUNTED` 메시지 확인 |
| `address already in use` | 다른 포트 사용: `AMRE_PORT=8080 ./start.sh` |
| 브라우저에서 API 오류(4xx/5xx) | `/docs`에서 같은 요청을 재현하고 오류 `code`를 확인. `CONSTRAINT_VIOLATION`은 게이트가 의도한 차단 |
| 모델이 계속 `CANDIDATE` | 승격 게이트 실패. 적응 갱신 화면의 게이트 사유 확인(응답 제약·예측 변동 등) |
| 데이터를 잘못 넣음 | 스냅샷 복원 또는 측정값 수정(patch). 삭제는 모델이 참조하지 않는 항목만 가능 |
| 재기동 후 모델이 사라짐 | `AMRE_DATA_DIR`을 바꿔 기동했는지 확인(경로가 바뀌면 다른 DB를 봄) |

로그: 기동 터미널 출력(access log 포함). 별도 보관이 필요하면
`./start.sh > server.log 2>&1` 형태로 리다이렉트하십시오.

---

## 9. 보안·폐쇄망 원칙

- 외부 API·LLM·CDN·폰트 서버를 사용하지 않습니다. UI 번들·폰트·아이콘은 패키지에 포함됩니다.
- 서버는 루프백에만 바인딩되고 인증은 R1.0 범위가 아닙니다(단일 사용자 워크스테이션 전제).
  여러 사람이 쓰려면 폐쇄망 내부 프록시·인증 계층을 별도로 두어야 합니다.
- 데이터·모델·상태 파일은 모두 로컬 파일입니다. 자격증명·토큰을 요구하지 않습니다.
- 이 패키지에는 합성 데이터만 들어 있습니다(샘플 프로젝트). 실제 재료비율·사내 데이터는 포함되지
  않았으며, 운영 데이터는 사용자가 직접 가져오기로 넣습니다.

---

## 10. 이 RC 패키지의 검증 상태

검증 환경(릴리스 검증 호스트): Linux x86_64 · CPython 3.12.16 · Playwright headless Chromium.

| 항목 | 결과 | 근거 |
| --- | --- | --- |
| 패키지 무결성 | PASS | `sha256sum -c SHA256SUMS.txt` 전 파일 일치 |
| 폐쇄망 설치 | PASS | `pip --no-index --find-links wheels` (설치 로그에 인덱스 조회 0건) |
| 기동 | PASS | `start.sh` → `/api/v1/health` `status=ok`, UI·API 동일 오리진 |
| 데이터 업로드·조회 | PASS | 배합 12건 일괄 실측 업로드, CSV 내보내기→가져오기, 시드 프로젝트 108배합·실측 638 |
| 회귀 학습·예측 | PASS | OLS 1차·2차 비교(채택/유지 사유), Ridge, Lasso, 단건·배치 예측, 트리·3차 거절 |
| 적응 갱신 | PASS | 11단계 작업 SUCCEEDED, 후보 VALIDATED → 운영자 승격 → 롤백, 실측 보존 |
| 재기동 유지 | PASS | 모델 레지스트리·활성 포인터·작업 이력 유지, 시드 중복 없음 |
| Workbench UI | PASS | 7개 화면 순회, 화면 수치/API 일치, 콘솔·페이지 오류 0, 외부 요청 0 |
| 외부 연결 | PASS(제약 있음) | 실행 프로세스의 비루프백 소켓 0건, 비루프백 connect/DNS 시도 0건. **커널 네트워크 네임스페이스 격리는 검증 호스트 권한 제약으로 미실행** |
| 다중 사용자 동시성 | NOT RUN | 단일 프로세스 전제(§9) |
| Windows/macOS 패키지 | NOT RUN | Linux x86_64 패키지만 빌드·검증 |
| 실사용 데이터·현업 임계값 | NOT RUN | 합성 데이터만 사용, 승격 임계값은 기본값 |

상세 증거·명령·로그 위치는 저장소 `release/CLOSURE_REPORT.md`, `release/RELEASE_MANIFEST.md`와
검증 증거 디렉터리에 있습니다. 이 문서의 PASS는 **RC 패키지 자체 검증**이며, 독립 QA(Muse) 판정,
Overlord UAT, Release Audit을 대체하지 않습니다.

---

## 11. 문의와 이관

- 변경 요청·결함 보고: `HyangDan2/ADOP0003` 저장소의 `docs/collaboration/` 프로토콜
  (`po/` Acting PO, `muse/` 독립 QA, `pickle/` Lead Engineer 송신함).
- 이 RC의 기준 커밋: `beta@20e96fc8af5ed12cb0ef2cddc75813f50e07d953`.
- 공식 Release·`main` 병합·태그는 Acting PO/Overlord 승인 사항이며 이 패키지에 포함되지 않습니다.
