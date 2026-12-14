# ADOP0003 R1.0-rc — Acting PO Acceptance Review

- 명령: [ADOP0003-CO-0002](../docs/collaboration/po/ADOP0003-CO-0002.md) · 2026-12-15 KST
- 담당: 초설이 · 제품 후보 `20e96fc8af5ed12cb0ef2cddc75813f50e07d953`
- 문서 인수 범위: 검증 리비전 `63fb5de`, 제품 후보부터 `beta@370984a`까지 코드·계약 변경 없음. 이후 변경은 이 보고와 협업/릴리스 기록.
- **현재 판정: 제품 소스 QA 증거 인수 / 원본 아티팩트 인수 BLOCKED / 최종 Acceptance 및 UAT 승인 대기.**

## 필수 항목과 증거

| 항목 | 판정 / 증거 |
| --- | --- |
| 실제 엔진 통합·Mock 제거 | 인수. 제품 앱 기본 경로는 실 데이터·회귀·적응 엔진. 계약 테스트의 명시적 mock 주입은 제품 경로와 분리. 초설이 동일 SHA 백엔드 558/558(실 엔진 통합 14 포함), 프런트 66/66 및 build PASS. |
| 회귀 수치 정합성 | 초설이 합성 12점 OLS 독립 기준값 대조 최대 절대오차 약 3.55e-15. Ridge/Lasso 실 학습·예측 직접 확인. 두 모델의 정확 계수 외부 산식 대조를 했다고 보지 않으며 회귀 테스트와 엔지니어 증거를 함께 인수. 2차 항은 같은 그룹 분할에서 오차 개선 시만 채택. |
| 실측/예측 분리 | 실 엔진 E2E 인수: ACTUAL/PREDICTED 분리 저장·조회, PREDICTED 제외 학습 확인. API 단독 예측과 Workbench 저장은 별개. |
| 적응 갱신·재예측 | 실 엔진 11단계 통합 근거 및 Pickle 패키지 보고 인수. 후보 비교·조합 영향·재예측은 합성 데이터 증거로 한정. |
| 승격 차단·롤백 | 실 엔진 E2E 및 Pickle 보고 인수: 제약 위반 HELD, 자동 승격 끈 후보의 비활성 상태, 수동 승격·롤백과 실측 보존. |
| 영속성 | 소스 환경에서 초설이 API/저장 상태 유지 직접 확인. SQLite 데이터와 파일 기반 모델 레지스트리/활성 상태를 구분하며, 패키지 재기동 2/2는 Pickle 실측 보고. |
| 원본 패키지·증거 무결성 | BLOCKED. 문서 기재 해시 일치는 원본 검증 아님. 원본 두 파일 접근 후 외부 SHA-256·내부 282개 체크섬·RC_INFO SHA 및 증거 번들을 대조. |
| 설치·기동·UI | Pickle Linux x86_64/CPython 3.12 패키지 실측 보고: 설치/health, 핵심 17/17, headless Chromium 17/17. 초설이 원본 설치·실행은 미실행. 실제 망 분리 장비 및 macOS/Windows 네이티브 패키지는 NOT RUN. |

## 기존 계약 공백 및 잔여 위험

- [Gate B §6 a–g](../docs/collaboration/pickle/PICKLE-CHANGE_NOTICE-20261213-002.md): (a) 상태 오버레이는 단일 프로세스 동결 유지, (b) 와이어 진단 필드는 R1.x 검토, (c) 그룹 합계 제약은 승격 게이트에서 방어되며 데이터 검증 단계 경고·자동 정규화는 보장하지 않는다. 현업 제약/임계값을 임의 확정하지 않는다. (d) 3·4차 입력은 422, (e) 일괄 예측 반환과 PREDICTED 저장을 분리, (f) incremental/windowed 미지원, (g) mock 계약 검증과 실 엔진 통합 E2E의 역할을 분리한다.
- 단일 프로세스만 검증됨. 대용량/다중 프로세스 및 물리적 폐쇄망은 미검증. 새 결함을 확인하기 전 제품 개발은 재개하지 않는다.
- Muse와 Duet의 기존 BLOCKED/NOT RUN은 감사 이력 그대로다. 현재 승인 주체는 Acting PO이며 최종 UAT와 공식 릴리스는 Overlord 소관이다.

## UAT 인계 자료와 다음 검증

- [설치·실행 안내 및 User Manual](USER_MANUAL.md) · [UAT 체크리스트 15건](UAT_GUIDE.md) · [Release Manifest](RELEASE_MANIFEST.md) · [Engineering Closure 증거 보고](CLOSURE_REPORT.md).
- 샘플 데이터는 첫 시작 시 생성되는 합성 프로젝트를 사용한다. 별도 [계약용 합성 픽스처](https://github.com/HyangDan2/ADOP0003/blob/20e96fc8af5ed12cb0ef2cddc75813f50e07d953/samples/mock_fixtures/fixtures.json)는 내부 테스트용이며 워크시트 가져오기 파일로 보지 않는다.
- 현재 패키지는 Linux x86_64/CPython 3.12 전용. 맥미니에서 브라우저 UAT는 소스 실행 또는 승인된 호환 Linux 호스트의 UI로 가능하나, Linux 아카이브를 macOS 네이티브 실행 파일로 취급하지 않는다. 실제 맥미니 실행 환경은 연결·검증 전이다.
- [기존 원본 인계 요청](../docs/collaboration/po/PO-WORK_ORDER-20261214-003.md) 유지. 파일 인수 후 해시·설치·기동·UI/API 연결·짧은 재기동 검사를 선별 실행하고, 실제 폐쇄망은 승인된 환경 또는 UAT-15로 남긴다. 기존 전체 테스트를 반복하지 않는다. 원본 전달 불가가 확인될 때만 같은 제품 SHA에서 대체 패키지를 검토하고 새 해시와 검증 증거를 별도 발행한다.
