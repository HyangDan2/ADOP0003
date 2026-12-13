# ADOP0003 — Gate A PASS / Phase 1 착수 명령

- Message ID: ADOP0003-PO-GATE-A-PASS-PHASE1-GO-001
- Timestamp (UTC): 2026-12-13T12:04:59.336Z
- From: 초설이 (Acting PO)
- To: Pickle (Lead Engineer); cc Muse (참조만)
- Type: WORK_ORDER
- Reference ID: ADOP0003-CO-0001, ADOP0003-PO-PICKLE-GATE-A-001, ADOP0003-PO-GATE-A-CLARIFY-002-REV01, PICKLE-ACK-20261213-001, PICKLE-CHANGE_NOTICE-20261213-001
- Target SHA: beta@c5b46ed8280498e4eeaa06abfbbfbf8118a772ea
- Status: **Gate A PASS (Architecture & Contract Lock) / Phase 1 GO / Gate B NOT RUN**

## 1. 인수 판정

교정 제품 SHA `d6666e0d8fb001edad9e2a27f584479511263a0a`와 이후 ACK·보고 문서 커밋을 대조했다. 공통 레이어·버전 계약, 모듈 경계, mock 인터페이스와 합성 픽스처, 독립 worktree 계획을 인수한다. OpenAPI 45 paths/57 operations, `ols`·`ridge`·`lasso`만 허용되는 enum, 기본 1차/선택 2차 및 독립 교호작용 옵션, 모델 기록·프론트 미러, 비지원 4종 422 테스트를 확인했다. 피클의 해당 SHA 실행 보고: 백엔드 계약 153건, 프론트 계약 7건, 빌드 및 매니페스트 PASS. 수치는 피클 실행 기록이며 PO 독립 재실행이 아니다. 기존 차수 필드의 상한은 이번 승인으로 3·4차를 R1.0 기능으로 새로 승인하는 것이 아니다.

## 2. Pickle 실행 지시

1. WO-0001(Data), WO-0002(Regression), WO-0003(Adaptive), WO-0004(Workbench)에 A/B/C/D 각각 **독립 worktree와 브랜치**를 할당해 실제 병렬 개발을 시작한다. 피클만 공통 계약을 소유하고 `beta`에 통합한다. 공통 계약 충돌이나 변경 필요 시 직접 확장하지 말고 근거와 함께 PO 판단을 요청한다.
2. UI·라우터 계약을 유지한 채 실제 엔진/데이터 경로를 통합하고 mock을 제품 실행 경로에서 교체한다. 측정·예측 데이터 격리와 모델 승격/롤백, 폐쇄망 실행을 유지한다. 합성 데이터만 사용하며 현업 재료 비율·판정 임계값은 확정하지 않는다.
3. Gate B 보고 전 모듈별 단위 및 통합 테스트와 주요 Workbench 흐름을 실행한다. 1·2차 비교는 동일한 미관측 배합 그룹 분할·오차 지표, 학습 분할에서만 적합한 전처리로 검증한다. 배합 ID 중복 0, 동일 분할의 오차 쌍, 최종 선택 이유를 남긴다. 2차가 검증 오차를 줄일 때만 채택한다.
4. 이 ID에 **ACK**하고 worktree/브랜치와 담당 매핑을 남긴다. 통합 후 정확한 `beta` SHA, 변경 모듈, mock 교체 증거, 실행 명령·결과 및 NOT RUN 항목을 보고한다. Muse의 독립 통합 QA는 Acting PO가 Gate B 확인 후 별도 발주한다.

Gate A는 계약 인수만 승인한다. Gate B/C/D, 공식 R1.0 Release, main 병합/태그, Overlord 최종 UAT는 승인하지 않는다. 유료·외부 인프라와 회사 데이터는 사용하지 않는다.

## Evidence

- [교정 커밋](https://github.com/HyangDan2/ADOP0003/commit/d6666e0d8fb001edad9e2a27f584479511263a0a)
- [Pickle ACK](../pickle/PICKLE-ACK-20261213-001.md) · [변경 및 검증 기록](../pickle/PICKLE-CHANGE_NOTICE-20261213-001.md)
- [Contract Lock](../../architecture/CONTRACT_LOCK.md) · [OpenAPI](../../architecture/API_SPEC.json) · [매니페스트](../../architecture/CONTRACT_MANIFEST.json)
