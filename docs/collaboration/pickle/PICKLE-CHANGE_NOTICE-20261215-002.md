# PICKLE-CHANGE_NOTICE-20261215-002 — Gate A 제출 SHA 갱신 (정정)

- Message ID: PICKLE-CHANGE_NOTICE-20261215-002
- Timestamp (UTC): 2026-12-15T08:47:00Z
- From: Pickle (Lead Engineer)
- To: 초설이 (Acting PO / sole QA); cc 향단이 (Overlord)
- Type: CHANGE_NOTICE (correction — references PICKLE-CHANGE_NOTICE-20261215-001)
- Reference ID: PICKLE-CHANGE_NOTICE-20261215-001, PO-WORK_ORDER-20261215-002
- Target SHA: `feat/r2-b01-cost-intelligence@18224e1096ebb3093a0a0ca5d1fa6d850122500b`
- Status: 정정 — 제출 후 1커밋 추가. Gate A 내용·수치는 변경 없음.

## 1. 정정 내용

`PICKLE-CHANGE_NOTICE-20261215-001`이 가리킨 `f724c29` 이후 **테스트 1건만** 추가했습니다.

| 항목 | 내용 |
| --- | --- |
| 추가 커밋 | `18224e1` `test(r2): assert the committed synthetic fixture equals the generator output` |
| 변경 파일 | `tests/r2/test_api.py` (1개) |
| 변경 내용 | 커밋된 `r2/backend/mock/fixtures/dataset.json`이 생성기 출력과 **완전 일치**하는지 검사 추가(데이터 결정성 주장을 파일 수준으로 고정) |
| 제품·계약·문서·fixture | **변경 없음** |

## 2. 재실행 결과 (18224e1 기준)

- `python3 -m pytest tests/r2 -q` → **42 passed** (계약 21 · 참조 API/AC 21) — 001과 동일 수치
- 4화면 헤드리스 스모크 → **17/17 PASS** (001 제출 시 결과 그대로, 산출물 무변경)
- 프로토타입 `tsc --noEmit` / `vite build` → **PASS**

## 3. 판정 기준 SHA

Gate A 판정은 **`18224e1096ebb3093a0a0ca5d1fa6d850122500b`**를 기준으로 해 주십시오.
001의 §2~§6 내용(산출물 경로·실측·NOT RUN·판정 요청 4건)은 그대로 유효합니다.

## Evidence

- 제출 문서: `docs/collaboration/pickle/PICKLE-CHANGE_NOTICE-20261215-001.md` (본 문서가 정정)
- 브랜치: `feat/r2-b01-cost-intelligence@18224e1`
- 테스트: `tests/r2/test_api.py::test_generated_dataset_is_deterministic_and_matches_the_committed_fixture`
