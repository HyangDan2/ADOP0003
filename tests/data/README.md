# tests/data — WO-0001 (Subagent A)

계약 검증은 `tests/contracts/`에 있습니다. 이 디렉터리는 데이터 엔진 구현의 **추가** 테스트
(대용량 import, XLSX round-trip, 동시성, 스냅샷 복원 정합성)를 위한 자리입니다.

- 소유자: Subagent A
- 필수: `tests/contracts/test_fixtures.py`와 `test_entities.py`가 계속 통과해야 합니다.
- 새 테스트는 계약을 바꾸지 않습니다. 계약 변경은 `docs/architecture/CONTRACT_LOCK.md` §6.
