# ADOP0003 R2 B0.1 — 폐쇄망 실행 패키지 (Linux x64, 데모 모드)

이 디렉터리는 **외부 인터넷 없이** 설치·기동하는 R2 B0.1 실행 패키지입니다.
들어 있는 데이터는 전부 **합성 데이터**이며 실제 회사 데이터가 아닙니다.
패키지 구성과 빌드 이력은 `MANIFEST.md`, 고정한 제품 커밋은 `RC_INFO.json`을 보세요.

## 요구 사항

| 항목 | 값 |
| --- | --- |
| OS | Linux x86_64 (glibc) |
| 런타임 | CPython **3.12.x** (내장 wheel이 cp312입니다) |
| 네트워크 | 설치·기동·사용 중 외부 연결 없음 (wheel·UI 모두 내장) |
| 디스크 | 약 350 MiB (압축 해제 + `env/` 가상환경) |
| 권한 | 관리자 권한 불필요, 사용자 홈 어디에 풀어도 됩니다 |

## 설치

```bash
tar -xzf adop0003-r2-b01-<sha>-linux-x86_64-py312.tar.gz
cd adop0003-r2-b01-<sha>-linux-x86_64-py312
./install.sh            # env/ 생성 + wheels/ 만으로 설치 (pip --no-index)
```

## 기동

```bash
./start.sh              # http://127.0.0.1:8000/
./start.sh --demo-reset # 샘플 초기화 후 기동
```

| 환경변수 | 기본값 | 의미 |
| --- | --- | --- |
| `R2_PORT` | `8000` | 수신 포트 (호스트는 `127.0.0.1` 고정) |
| `R2_DATA_HOME` | `<패키지>/var/r2` | 데이터 루트 |
| `R2_DEMO_DB` | `<데이터>/demo/demo.sqlite3` | **합성(데모) DB** (fixture 원본) |
| `R2_OPERATING_DB` | `<데이터>/ops/adop0003-r2-ops.sqlite3` | 운영 DB (데모 모드에서는 열지도 만들지도 않음) |

제품 상태(입력한 단가·BOM·갱신 이력)는 같은 `demo/` 디렉터리의
`adop0003-r2-demo.sqlite3`에 저장되며 재기동해도 유지됩니다.
`./start.sh --demo-reset`은 fixture DB와 이 저장소를 함께 샘플 기준선으로 되돌립니다.

화면: `http://127.0.0.1:8000/` · 계약 문서: `http://127.0.0.1:8000/api/v2/docs`

## 확인

```bash
curl -s http://127.0.0.1:8000/api/v2/meta/health   # dataset.origin=sample, parts=100, 유효 실적 1221
curl -s http://127.0.0.1:8000/api/v2/dashboard     # KPI·제품별 총재료비
```

합성 데이터 구성: 부품 100 · 가격 실적 1,224(유효 1,221) · 제품 모델 8 · BOM 46 · 시나리오 3.
화면 상단의 `합성 데이터` 표시는 지우지 마세요.

## 샘플 데이터 관리

```bash
PYTHONPATH=app env/bin/python -m r2.backend.mock.demo_db status     # 현재 데모 DB 상태
PYTHONPATH=app env/bin/python -m r2.backend.mock.demo_db verify     # 무결성·원본 대조
PYTHONPATH=app env/bin/python -m r2.backend.mock.demo_db reset      # 샘플 초기화
PYTHONPATH=app env/bin/python -m r2.backend.mock.demo_db init       # 합성 fixture 적재
```

데모 DB는 `<데이터>/demo/demo.sqlite3`에만 만들어지고 운영 DB 경로에는 절대 쓰지 않습니다.
B0.1 참조 서비스는 계산 상태를 메모리에 두므로, 기동 중에 입력한 값은 재기동하면
합성 초기 상태로 돌아갑니다(영속화는 후속 워크스트림).

## 오프라인 검증 (선택)

```bash
python3 rc/verify_offline_bundle.py --archive <archive.tar.gz> --evidence <증거 디렉터리>
```

패키지를 깨끗한 디렉터리에 풀어 `SHA256SUMS` 확인 → `PIP_NO_INDEX` 설치 → 네트워크 가드
(`rc/netguard`) 상태로 기동 → 헬스체크·데모 모드·가격 갱신/복원·샘플 초기화 → 외부 소켓 0건
까지 자동으로 확인하고 `verify-report.json`을 남깁니다.
