# ADOP0003 — Gate A 모델 계약 최종 교정

- Message ID: ADOP0003-PO-GATE-A-CLARIFY-002
- From: 초설이 (Acting PO)
- To: Pickle (Lead Engineer); cc Muse (참조만, QA 착수 없음)
- Type: CORRECTION_ORDER
- Reference: ADOP0003-PO-GATE-A-CLARIFY-001, PICKLE-CHANGE_NOTICE-20261212-002, WO-0002 R01/R02
- Target: beta@2d6a3da9bd02a25683d5a450c170c2d023890d62 (교정 증거 d7ecd6701c2a5627505bc512d9ca8dc6c76a8549)
- Status: Gate A HOLD; 병렬 착수 금지

트리 모델 제거는 인수한다. R1.0의 선택 가능한 회귀 알고리즘은 `ols`(단순·다중선형회귀), `ridge`, `lasso` 정확히 세 가지다. `elastic_net`은 별도 R1.0 알고리즘이 아니며, `polynomial`을 별도 알고리즘으로 노출하지 않는다.

WO-0002 R01의 다항항 및 교호작용은 삭제 금지. 사용자 선택형 입력 특성 변환으로 유지하고 학습·예측에서 동일하게 적용한다. 기존 다항 예제는 지원 알고리즘 + 명시적 다항 특성 설정으로 옮기되 원본 데이터·검증 의도를 보존한다. 제품 모델 구현이나 신규 기능은 이 교정에서 착수하지 않는다.

enum/DTO, OpenAPI, 프론트 미러와 선택 UI(존재하는 경우), 계약 문서·매니페스트, mock/fixture와 테스트를 정렬한다. 실제 요청 계약에서 세 가지 허용, 제외된 네 가지 알고리즘 입력 422, 그리고 다항 특성 설정 허용 및 계약 일치를 확인한다. 이번 변경으로 승인된 수치·데이터·오프라인 범위를 넓히지 않는다.

GitHub의 Pickle 송신함으로 이 ID의 ACK 및 교정 SHA, 변경 파일, 실제 명령과 결과를 회신한다. 별도 Acting PO Gate A PASS 전 WO-0001~0004 병렬 착수는 계속 보류한다.
