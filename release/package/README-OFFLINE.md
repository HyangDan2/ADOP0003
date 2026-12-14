# ADOP0003 AMRE R1.0 RC — 폐쇄망 설치 패키지

이 디렉터리는 **외부 네트워크 없이** 설치·기동하는 Release Candidate 패키지입니다.
자세한 운영 절차는 `USER_MANUAL.md`, 패키지 구성과 빌드 방법은 `MANIFEST.md`를 보세요.

## 요구 사항

| 항목 | 값 |
| --- | --- |
| OS | Linux x86_64 (glibc) |
| 런타임 | CPython **3.12.x** (패키지에 포함된 wheel이 cp312입니다) |
| 네트워크 | 설치·기동·사용 중 외부 연결 없음 (모든 wheel과 UI 번들이 내장) |
| 디스크 | 약 400 MiB (압축 해제 + 가상환경) |

## 설치

```bash
tar -xzf adop0003-amre-R1.0-rc-<sha>-linux-x86_64-py312.tar.gz
cd adop0003-amre-R1.0-rc-<sha>-linux-x86_64-py312
./install.sh          # env/ 가상환경 생성 + 번들 wheel 설치 (pip --no-index)
```

`install.sh`는 `env/`를 새로 만들고, `wheels/` 안의 wheel만 사용합니다. 네트워크를 쓰지 않습니다.

## 기동

```bash
./start.sh            # http://127.0.0.1:8000/  (API 문서: /docs)
```

| 환경변수 | 기본값 | 의미 |
| --- | --- | --- |
| `AMRE_PORT` | `8000` | 수신 포트 (호스트는 127.0.0.1 고정) |
| `AMRE_DATA_DIR` | `<패키지>/var` | 데이터·모델·상태 저장 위치 |
| `AMRE_DATA_DB` | `<데이터>/amre.sqlite3` | SQLite 데이터베이스 |
| `AMRE_SEED` | `1` | 최초 기동 시 합성 샘플 프로젝트 생성 (0이면 생성 안 함) |

## 확인

```bash
./rc/rc_smoke.py --base http://127.0.0.1:8000 --phase full --state rc_state.json
```

## 검증 상태

- 이 패키지의 폐쇄망 설치·기동·핵심 흐름 검증 결과와 미실행 항목은
  `USER_MANUAL.md` §10 및 저장소 `release/CLOSURE_REPORT.md`에 기록되어 있습니다.
- Release Candidate이며 공식 Release가 아닙니다. `main` 병합·태그·배포는 별도 승인 사항입니다.
