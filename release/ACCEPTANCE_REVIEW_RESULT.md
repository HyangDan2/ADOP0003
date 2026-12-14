# ADOP0003 R1.0-rc — Acting PO Acceptance / Engineering Closure

- 기준: ADOP0003-CO-0002 · 초설이 · 2026-12-15 KST
- 제품 SHA: `20e96fc8af5ed12cb0ef2cddc75813f50e07d953`
- 종전 [인수 검토](ACCEPTANCE_REVIEW.md)의 원본 파일 접근 BLOCKED를 해소한 실행 결과. 본 판정이 그 스냅샷에 우선한다. Muse/Duet의 과거 판정은 그대로 유지한다.
- **판정: Engineering Closure 완료 / Acting PO Acceptance 완료(아래 범위 한정) / Overlord UAT 대기 / 공식 Release 미승인.**

| 항목 | 초설이 직접 확인 |
| --- | --- |
| 원본 RC · 증거 번들 | 비공개 Drive에서 두 original bytes 수신. 79,919,846 B · 940,664 B 및 SHA-256 각각 Manifest와 일치. 재빌드·재압축 없음. |
| 패키지 내부 무결성 | 안전한 아카이브 구성 확인 후 283 파일, 내부 체크섬 **282/282 PASS**, RC_INFO 제품 SHA 일치. 증거 번들 environment.txt의 archive_sha256 일치. |
| 설치·기동 | Linux x86_64/glibc 2.41/CPython 3.12.16, 새 디렉터리. 포함 wheel로 no-index 설치 성공, 외부 인덱스 조회 로그 0, health OK, 정적 UI와 JS 제공 확인. |
| 실제 HTTP 핵심 흐름 | **17/17 PASS**. 합성 데이터 등록 및 조회, OLS 1·2차 비교, Ridge/Lasso, 단건/배치 예측, 적응 갱신·활성화 제어·승격·롤백과 실측 보존. |
| 다시 시작 | **2/2 PASS**. 데이터 및 레지스트리·활성 버전·작업 이력 유지. |
| 브라우저 | **초설이 실측 BLOCKED**: 호스트 Chromium 실행 파일이 없어 launch 단계에서 종료. Pickle의 원본 패키지 브라우저 17/17 증거는 별도 인수. 브라우저 실조작 재확인은 Overlord UAT. 자동 스크립트의 마지막 고정 문구가 UI verified를 표시해도 UI 체크 0을 PASS로 보지 않는다. |
| 실제 폐쇄망 | **NOT RUN / UAT-15**. 설치·프로세스 네트워크 가드(no-index, 외부 요청 차단), 로그·소켓 샘플에서 외부 연결은 관측되지 않았다. 호스트에서 격리 환경의 인터페이스 설정 권한이 없어 물리 폐쇄망 또는 완전 격리를 검증하지 않았다. |
| macOS/Windows 네이티브 | **NOT RUN / 미제공**. 배포 파일은 Linux x86_64용. 맥미니는 호환 Linux 호스트의 브라우저 UI 또는 소스 브라우저 UAT로 구분한다. |

- RC SHA-256: `412c6756f01ebe2dda7ac8c42b351e7df5751cbcd180489bdd3d5703fcb0e870`
- 증거 SHA-256: `2e458c89613de94b0392901a012d93b3ba580a89d1bf5dd609c610b7eed7a5b3`
- 알려진 제품 차단 결함 없음(검증 범위 한정). 제약 및 미결 정책은 [인수 검토](ACCEPTANCE_REVIEW.md) 참조.
- [사용자 매뉴얼](USER_MANUAL.md) · [설치/실행 및 UAT 체크리스트 15건](UAT_GUIDE.md) · [릴리스 매니페스트](RELEASE_MANIFEST.md). 최초 기동 내장 합성 샘플을 사용한다. 패키지와 원본 증거는 승인된 비공개 경로에만 보존.
- UAT 결과가 나오면 확인된 결함만 별도 분기에서 국소 교정한다. 후보 동결 유지. main 병합/태그/공식 릴리스는 Overlord 별도 승인 전에는 실행하지 않는다.
