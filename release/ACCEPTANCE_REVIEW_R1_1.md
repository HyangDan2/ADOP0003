# ADOP0003 R1.1 Acceptance Review — 초설이

- 지시: ADOP0003-CO-0004
- 제품: `ce273ea25d123680acccca096b95cd0d78070f86` · `feat/r1.1-engine-intelligence`
- 판정: **HOLD / UAT READY 미선언**. RLS 저망각계수 조사와 원본 Linux 패키지 인수·실행이 남았다. Windows/macOS/물리 폐쇄망 미실기는 이 HOLD의 사유가 아니다.
- R1.0 제품·아티팩트·UAT는 그대로. R1.2, main, 정식 Release 미착수. UAT 승인은 향단이 권한.

| 영역 | 증거 및 판정 |
| --- | --- |
| R1.0 회귀·100% 합계·런타임 | 초설이 직접 후보 소스 표적 실행 25/25 PASS. OLS/Ridge/Lasso 기본 동작, 100% 유계 합계와 불가능 입력, 단건 조회 경로, 승격·롤백 포인터/스냅샷, 중단 작업 복구, 레지스트리 복원, R1.0 마이그레이션 백업 및 손상 격리 검증. 클라우드 Linux x86_64 CPython 3.12, 런타임은 기존 검증 wheel 기반이며 실제 R1.1 배포본 실행과 구분한다. |
| 적응 수치 | 표적 테스트 6/6 PASS. 별도 가중 최소제곱 기준(120 합성행, seeds 1526/7/42)에서 RLS λ=1.00/0.95 오차 최대 4.67e-15, SGD(λ=0.95) 가중 잔차 비율 최대 1.000061. RLS λ=0.90/0.82는 각각 3/3 발산 판정 재현(가중 조건수 1.45–2.14). 안전한 fallback/승격 여부와 실제 사용 영향 확인 전 미해결. [수치 교정 오더](../docs/collaboration/po/PO-CORRECTION_ORDER-20261215-002.md). |
| 조합 검색 | 범주 레벨 ID에 140이 포함될 때 숫자값 140만 가정하는 테스트 실패를 실 SQLite로 재현. 기존 검색 명세 유지, 테스트만 국소 교정 요청. 과거 간헐 실행의 실데이터는 없어 동일 원인으로 확정하지 않는다. [테스트 교정 오더](../docs/collaboration/po/PO-CORRECTION_ORDER-20261215-001.md). |
| 대용량 | Pickle 보고(동일 후보, 14,300/100,100 조합/측정): 단건 p95 6.57 ms, 1,000건 예측 0.599 s, peak RSS 815.7 MB. 무CV fit 상단 19.74 s는 2회 표본, CV5는 최종 19.16 s이나 환경/실행에 따라 19~42 s 보고. 원본 benchmark JSON 인계 후 수치 판독; 강건한 p95 또는 사용자 장비 보장 아님. |
| 패키지 | Pickle 보고 Linux x86_64/CPython 3.12 원본 SHA-256 `2f1c6e57b563ffd640660e37a149a60a30cef3460c9cec1d02652c95cd362a69`. Drive 사본 및 독립 설치·실행 **대기**, 스크립트·원시 증거 번들 요청. 재빌드하지 않는다. |
| OS 실기 | Windows/macOS 네이티브, 물리 폐쇄망 **NOT RUN**. Windows 포터블 2종 별도 발주; 빌드/검증 판정 분리. |

Pickle의 807 백엔드·132 프런트엔드 및 통합/패키징 보고는 개발자 보고로 분리 인수했다; 전체 반복하지 않았다. [엔지니어 Closure](../docs/collaboration/pickle/ADOP0003-R11-CLOSURE-REPORT.md) · [R1.1 UAT Guide](../docs/collaboration/po/ADOP0003-R11-PO-UAT-GUIDE.md) · [원본 인계 및 Windows 오더](../docs/collaboration/po/PO-WORK_ORDER-20261215-001.md). 공식 Release/UAT 승인 문서가 아니다.

## PR 교정 인수 업데이트 (2026-12-15)

- [#1](https://github.com/HyangDan2/ADOP0003/pull/1) 조합 검색: 독립 SQLite 조합 모듈 30/30 PASS, 데이터/제품 코드 변경 없는 테스트 교정으로 feature 브랜치에 병합(`a9e200a`). `140` 문자열과 일치하는 범주 레벨 ID를 포함한 경우 및 제외한 경우를 각각 검증했다. 기존 검색 의미와 제품 핀은 유지한다.
- [#2](https://github.com/HyangDan2/ADOP0003/pull/2) RLS 교정 후보 `6714a0124606886cc867bebfe0f645b952ace3b5`: 독립 가중 최소제곱 대조 48개에서 기존 15개 → 교정 48개 PASS(120–600행, 4–40열, λ 1/.95/.90/.82, 최대 계수 오차 2.182e−12). 변경 관련 테스트 102/102 PASS, 계약 13파일 불변. 수치 교정 인수, PR 병합 및 새 후보 지정은 보류한다.
- 별도 비교 집계 결함: 발산한 SGD의 조건수가 `None`일 때 `run_controlled_comparison`이 TypeError로 종료됨을 기존/교정 코드 모두에서 직접 재현했다. [#2 국소 보완 지시](https://github.com/HyangDan2/ADOP0003/pull/2#issuecomment-7723729137): 비유한/없는 조건수는 rejected로 기록하고 다른 전략과 비교 보고서를 유지할 것. 변경된 적응 갱신 경로만 지연 전후 비교할 것.
- Drive R1.1 원본 및 검증 번들, R1.0/R1.1 Windows ZIP은 이 확인 시점에 미수신. 기존 R1.0 Linux UAT 무영향. R1.1 전체 판정은 **HOLD / UAT READY 미선언** 유지. 공식 Release, main, 새 제품 핀 없음.

## 원본 인계 및 독립 패키지 검증 (2026-12-15)

비공개 Drive에서 원본 4종을 실제로 내려받아 SHA-256 대조 완료. R1.0 기존 파일은 보존. 위치와 사용자 다운로드 링크는 비공개 인계로만 전달한다.

| 산출물 | 고정 SHA | 독립 결과 |
| --- | --- | --- |
| R1.1 Linux x64 원본 | `ce273ea` | 외부 SHA-256 `2f1c6e57b563ffd640660e37a149a60a30cef3460c9cec1d02652c95cd362a69`, 내부 352/352, 공식 고정 GitHub tar의 소스와 패키지 app 디렉터리 비교 일치 |
| R1.1 Linux 증거 | `ce273ea` | SHA-256 `ade42753a9aa9384c936738a86fefa621eb8e6569cd0ce52d24473354bacadd2` 및 벤치마크·실행 기록 열람 |
| R1.0 Windows x64 ZIP | `20e96fc` | SHA-256 `2fb9ab2ae9d3fa3564cc24a7bf98f92e5d05a60e7076e8c387a49fac4b393903`, 내부 7,142/7,142, x64 Python 런타임·한국어 매뉴얼·런처 확인. BUILT, Windows 실기 NOT RUN / Overlord UAT |
| R1.1 Windows x64 ZIP | `ce273ea` | SHA-256 `b67f5c5be3e7fc8a2aff1dfe5c9873db728ebc1ac12c1c6c59c7c2d6bbbd6ea6`, 내부 7,213/7,213, x64 Python 런타임·한국어 매뉴얼·런처 확인. BUILT, Windows 실기 NOT RUN, 후보 인수 보류 |

Linux x86_64/CPython 3.12.16 새 폴더에 오프라인 설치(no-index, 외부 패키지 다운로드 0), HTTP 핵심 검증 17/17, 재기동 영속성 2/2. 실측/예측, 적응 갱신, 후보 무단 승격 방지, 운영자 승격, 롤백 포함. Python 네트워크 가드·소켓 표본 비루프백 0, 물리 폐쇄망 증거 아님. 직접 Chromium UI는 호스트 바이너리 누락으로 미실행. 수신한 Pickle 최종 번들의 UI 결과와 스크린샷은 별도 개발 증거로 유지. macOS 네이티브·물리 폐쇄망 NOT RUN.

벤치마크 원본: 14,300개 조합, 100,100개 실측; 단건 p95 6.57 ms, 1,000건 0.599 s, peak RSS 815.7 MB. fit p95 19.741 s는 2회 표본 한계, 새 #2 SHA의 수치가 아님.

**R1.1 HOLD 유지.** 이 보고는 원래 후보의 배포 무결성/기본 실행만 인수한다. #2 비교 집계 후속 교정·영향 범위 테스트 및 새 후보 판단 전 UAT READY를 선언하지 않는다. R1.0 Windows는 실기 UAT에 별도 인계, R1.0 제품 핀 유지.
