# ADOP0003 R1.1 — 조합 검색 간헐 테스트 실패 국소 교정

- Message ID: PO-CORRECTION_ORDER-20261215-001
- Timestamp (UTC): 2026-12-15T00:48:47.786Z
- From: 초설이 / Acting PO & QA Authority
- To: Pickle
- Type: CORRECTION_ORDER
- Reference ID: ADOP0003-CO-0004; ADOP0003-R11-CLOSURE-REPORT §3.2
- Target SHA: ce273ea25d123680acccca096b95cd0d78070f86
- Status: ISSUED / TEST ONLY

## Content / Evidence

후보에서 원 테스트 `tests/modules/data/test_combinations.py::TestCustomAndQuery::test_search_matches_level_label_and_value` 실패를 실 SQLite로 결정적으로 재현했다. A 범주 레벨 ID가 임의로 `lvl_140…`인 입력을 고정해 전체 요인 12조합 생성. `search=140`의 결과 8건 중 온도 140이 4건, 범주 레벨 ID `140` 문자열에 맞는 온도 100/120이 추가 4건이었다. 추가 4건은 조합 ID에 `140`이 없고 기존 assertion이 이 검색 경로를 허용하지 않아 실패했다. SQL은 `v.value_text`도 부분 검색하는 현행 동작이다. 과거 1회 발생의 실제 값을 보지 못했으므로 동일 원인이었다고 단정하지 않는다.

제품 검색 의미·SQL 및 고정 SHA 변경 금지. 테스트만 분리하여 (1) ID/값 충돌이 없는 고정 fixture에서 숫자값 검색 검증 (2) 문자열에 `140`이 들어간 범주 레벨 ID가 설계된 대로 일치하는 사례 검증. assertion의 무조건 완화 금지. 기존 테스트 실패/교정 후 통과 증빙과 관련 테스트만 회신하라. 본 교정은 패키지 재빌드/재핀을 요구하지 않는다. Linux 원본 인계와 두 Windows 패키징은 기존 오더대로 진행한다.
