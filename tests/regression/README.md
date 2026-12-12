# tests/regression — WO-0002 (Subagent B)

계약 검증은 `tests/contracts/`에 있습니다. 이 디렉터리는 회귀 엔진 구현의 **추가** 테스트
(동결 알고리즘 5종, CV 재현성, artifact round-trip, out-of-domain)를 위한 자리입니다.

- 소유자: Subagent B
- 필수: `tests/contracts/test_protocols.py`와 `test_openapi.py`가 계속 통과해야 합니다.
- 예측값은 ACTUAL로 저장되지 않아야 하며, 이 불변식은 계약 테스트로 보호됩니다.
