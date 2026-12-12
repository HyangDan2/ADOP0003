# tests/adaptive — WO-0003 (Subagent C)

계약 검증은 `tests/contracts/`에 있습니다. 이 디렉터리는 적응 엔진 구현의 **추가** 테스트
(작업 큐, 동시 승격, 롤백, 장기 실행 취소)를 위한 자리입니다.

- 소유자: Subagent C
- 필수: `test_model_lifecycle.py`와 `test_api_contract.py::TestAdaptive`가 계속 통과해야 합니다.
- 상태 전이 규칙은 계약입니다. 예외를 추가하지 말고 `INVALID_STATE_TRANSITION`을 사용합니다.
