# ADOP0003 AMRE R1.0 Release Candidate — Release Manifest

- 대상 오더: `PO-WORK_ORDER-20261214-001` (Gate D / R1.0 RC 준비)
- 제품: ADOP0003 Adaptive Material Ratio Engine (AMRE)
- 릴리스 명칭: **R1.0-rc** (Release Candidate — 공식 Release 아님)
- **제품 후보 SHA: `20e96fc8af5ed12cb0ef2cddc75813f50e07d953`** (`HyangDan2/ADOP0003`, branch `beta`)
- 계약 버전: R1.0 (`docs/architecture/CONTRACT_LOCK.md` 동결 계약)
- 작성: Pickle (Lead Engineer) / 2026-12-14

## 1. 아티팩트

| 항목 | 값 |
| --- | --- |
| 패키지 파일 | `adop0003-amre-R1.0-rc-20e96fc-linux-x86_64-py312.tar.gz` |
| 크기 | 79,919,846 bytes (76.2 MiB) |
| **SHA-256** | `412c6756f01ebe2dda7ac8c42b351e7df5751cbcd180489bdd3d5703fcb0e870` |
| 패키지 내 파일 수 | 283 (자체 `SHA256SUMS.txt` 포함) — 제품 트리 239 · wheel 27 · web 3 · rc 5 · 설치/런처/문서 9, 해시 목록 항목 282 |
| 전달 위치(작업 환경) | `/workspace/artifacts/adop0003-r1.0-rc/out/adop0003-amre-R1.0-rc-20e96fc-linux-x86_64-py312.tar.gz` |
| 검증 증거 번들 | `/workspace/artifacts/adop0003-r1.0-rc/evidence-rc.tar.gz`<br>SHA-256 `2e458c89613de94b0392901a012d93b3ba580a89d1bf5dd609c610b7eed7a5b3` (940,664 B) |
| 검증 증거 원본 | `/workspace/artifacts/adop0003-r1.0-rc/evidence-final/` |

> 패키지·증거 번들은 76 MiB / 919 KiB 바이너리라 `beta` 저장소에 커밋하지 않았다(공개 저장소,
> 저장소 크기·이력 오염 방지). 위 SHA-256으로 전달물 무결성을 확인하고, §5의 빌드 절차로 동일
> 아티팩트를 재생성할 수 있다. `release/SHA256SUMS.txt`에 릴리스 문서와 아티팩트 해시를 함께 둔다.

### 검증된 아티팩트 여부

- 위 SHA-256은 **최종 폐쇄망 검증 실행에 사용한 아카이브**의 해시다
  (`evidence-final/environment.txt`의 `archive_sha256`과 동일).
- 검증 실행 후 아카이브 내용은 변경되지 않았다.

## 2. 후보 SHA 고정

| 구분 | SHA | 내용 |
| --- | --- | --- |
| 제품 통합 후보 | `20e96fc8af5ed12cb0ef2cddc75813f50e07d953` | Gate B 통합본 (mock → 실 엔진, E2E 14건) |
| 이후 문서 변경 | `58bd349`, `7555469`, `5bd3c9a`, `922b1fa`, `e17877e`, `5a381fc`, `4fa9227`, `30e0070`, `bc701f5`, `4ff93dc`, `2cc1078` | 전부 `docs/`(협업·PO·프론트 문서)만 변경 |
| 오더 접수 시점 `beta` HEAD | `2cc1078b6bf611df3c105504b7d9a8d9d538756a` | `PO-WORK_ORDER-20261214-001` 발행 지점 |

`git diff --stat 20e96fc..2cc1078`은 `docs/` 아래 파일만 포함한다. 따라서 제품 후보는 `20e96fc`로
고정하고, 이후 `beta` 커밋(ACK·RC 문서)은 제품 코드에 영향을 주지 않는다.

## 3. 패키지 구성

| 경로 | 내용 | 비고 |
| --- | --- | --- |
| `app/` | 후보 SHA의 제품 트리 239 파일 | `git archive`와 **바이트 동일**(`evidence-final/product-tree-equality.txt`) |
| `web/` | `frontend/dist` (같은 SHA에서 빌드) | `index.html` · JS 400,885 B · CSS |
| `wheels/` | 런타임 wheel 27개 (cp312 linux_x86_64) | 76 MiB |
| `requirements.lock.txt` | 런타임 의존성 27종 고정 | Gate B 검증 환경과 동일 버전 |
| `server.py` | API + UI 동일 오리진 런처 | 릴리스 도구(제품 코드 아님) |
| `install.sh` / `start.sh` | 오프라인 설치·기동 | `pip --no-index` |
| `rc/` | `rc_smoke.py` · `rc_ui_check.py` · `socket_audit.py` · `netguard/` · `verify_offline.sh` | 검증 도구 |
| `USER_MANUAL.md` | 운영 매뉴얼 | 저장소 `release/USER_MANUAL.md`와 동일 |
| `MANIFEST.md` / `RC_INFO.json` / `SHA256SUMS.txt` | 패키지 자기 서술 | 빌드 시 생성 |

### 주요 파일 해시

| 파일 | SHA-256 |
| --- | --- |
| `web/index.html` | `9388cd5a899c7aeaabd6ecd03c592adbee2e1685c224b7d067aaf8bf719806fe` |
| `web/assets/index-BzgG91lD.js` | `a14aafefff537affcfd13b559b8b0a0bfa7160d80efc0ba695b2200ef675e23d` |
| `web/assets/index-Dg16A-br.css` | `efd7caedf4579087efb99e863a8850ebd717ec2c2524b18d486ae3e0c3512ba8` |
| 패키지 내 전체 목록 | `SHA256SUMS.txt` (282 항목, `sha256sum -c` 전건 일치) |

## 4. 런타임 의존성 (고정)

`fastapi 0.162.0` · `starlette 1.10.0` · `pydantic 2.14.1` · `pydantic_core 2.50.1` ·
`anyio 4.15.1` · `uvicorn 0.54.0` (standard extras 미사용, Gate B 검증 스택과 동일) ·
`numpy 2.5.4` · `pandas 3.1.1` · `scipy 1.18.1` · `scikit-learn 1.10.0` · `joblib 1.6.0` ·
`openpyxl 3.1.5` · `python-multipart 0.0.32` 외 전이 의존성. 전체 목록은 `requirements.lock.txt`.

## 5. 빌드 절차 (재생성)

```bash
# 1) 런타임 wheel 확보 (인터넷이 있는 준비 환경에서 1회)
python3 -m pip download --only-binary=:all: -d wheels -r requirements-pins.txt

# 2) 프론트엔드 빌드 (같은 SHA의 클린 worktree)
git worktree add --detach ../ADOP0003-rc 20e96fc8af5ed12cb0ef2cddc75813f50e07d953
(cd ../ADOP0003-rc/frontend && npm ci && npm run build)

# 3) 패키지 생성
python3 scripts/build_rc_package.py \
  --sha 20e96fc8af5ed12cb0ef2cddc75813f50e07d953 \
  --wheels wheels --requirements requirements.lock.txt \
  --web-dist ../ADOP0003-rc/frontend/dist --outdir out
```

`requirements-pins.txt`는 Gate B 검증 환경의 버전을 그대로 고정한 파일이며, 빌드 스크립트는
`--verify-env`로 가상환경의 `pip freeze`와 대조할 수 있다.

## 6. 검증 요약 (상세: `release/CLOSURE_REPORT.md`)

| 항목 | 결과 |
| --- | --- |
| 패키지 무결성 (`sha256sum -c`) | 282/282 항목 PASS |
| 폐쇄망 설치 (no-index) | PASS — 설치 로그 내 인덱스 조회 0건 |
| 기동 (`start.sh`) | PASS — `/api/v1/health` `status=ok` |
| 핵심 흐름 (데이터·회귀·예측·적응) | **17/17 PASS** |
| 재기동 유지 | 2/2 PASS |
| Workbench UI (headless Chromium) | **17/17 PASS** — 외부 요청 0, 콘솔·페이지 오류 0 |
| 외부 연결 차단·감사 | DENY 0건, 비루프백 소켓 0건 (부하 중 91회 샘플) |
| 커널 netns 격리 | NOT RUN (검증 호스트 권한 제약) |

## 7. 이 매니페스트가 승인하지 않는 것

- `main` 병합, 태그, 공식 Release, 배포.
- Muse 독립 QA 판정(자체 실행 위험 검사로 BLOCKED 상태)과 Overlord UAT.
- 현업 데이터·재료비율·임계값 사용, Windows/macOS 패키지.
