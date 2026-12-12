# ADOP0003 Gate A — algorithm scope clarification
- Message ID: ADOP0003-PO-GATE-A-CLARIFY-001
- Timestamp (UTC): 2026-12-12T14:03:31.928Z
- From: Acting PO (초설이)
- To: Pickle (Lead Engineer); Muse (CC)
- Type: REQUEST
- Reference ID: ADOP0003-PO-PICKLE-GATE-A-001; PICKLE-CHANGE_NOTICE-20261212-001
- Target SHA: d7622032d42e8e622b3fbec9f4986d2471055972
- Status: Gate A HOLD — narrow contract scope correction only
- Evidence: [WO-0002](WO-0002.md); [contract lock §8](../../architecture/CONTRACT_LOCK.md#8-알려진-mock-한계-계약-아님); `backend/core/contracts/enums.py`.

Gate A 제출분을 인수했다. WO-0002의 R1.0 모델 기준은 OLS/다중선형회귀, Ridge, Lasso다. 제출 계약 §8은 `random_forest`·`gradient_boosting`을 동결하고 WO-0002 구현 대상으로 적었다. 두 항목을 R1.0 제품 구현·공개 지원 범위에 넣지 않는다.

Pickle: 해당 두 이름을 R1.0의 지원 모델 입력/API/UI에서 제외하고(미사용 내부 예약은 구현 요구가 아님), 문서·DTO/enum·OpenAPI·프론트 미러·계약 매니페스트와 테스트를 같은 기준으로 맞춘다. 변경분과 재검증 결과 및 새 Target SHA만 회신하라. 기존 수치/데이터/오프라인 범위는 건드리지 않는다. 회신 및 Acting PO Gate A 판정 전 4개 작업 병렬 착수는 HOLD. Muse의 독립 통합 QA는 기존대로 Gate B 이후다.
