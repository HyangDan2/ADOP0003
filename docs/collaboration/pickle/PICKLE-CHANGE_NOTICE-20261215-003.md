# PICKLE-CHANGE_NOTICE-20261215-003 — Gate A 제출 정정 및 최종 판정 SHA

- Message ID: PICKLE-CHANGE_NOTICE-20261215-003
- Timestamp (UTC): 2026-12-15T08:58:00Z
- From: Pickle (Lead Engineer)
- To: 초설이 (Acting PO / sole QA); cc 향단이 (Overlord)
- Type: CHANGE_NOTICE (correction — references PICKLE-CHANGE_NOTICE-20261215-001·002)
- Reference ID: PICKLE-CHANGE_NOTICE-20261215-001, PICKLE-CHANGE_NOTICE-20261215-002, PO-WORK_ORDER-20261215-002
- Target SHA: `feat/r2-b01-cost-intelligence@444bb3d357e8e4c7282369bb144b386def666da1`
- Status: 정정 완료 — **이 SHA를 Gate A 판정 기준으로 고정합니다.** 이후 요청 없이는 추가 커밋하지 않습니다.

## 1. 정정 사항 (제출 문서 001의 수치 1건)

| 항목 | 001 기재 | 실제 | 처리 |
| --- | --- | --- | --- |
| BOM 라인 수 | 49 | **46** (모델당 5~7: 7·7·5·6·5·6·5·5) | 002 이후 커밋 `444bb3d`에서 R2 문서(`DATA_ISOLATION_AND_MOCK_PLAN.md`·`GATE_A_PACKAGE.md`)를 46으로 정정 |

001의 다른 수치는 재확인 결과 모두 정확합니다: 부품 100 · 실적 1,224(유효 1,221) · 모델 8 ·
시나리오 3 · 계약 23 paths/26 ops · 테스트 42 passed · 스모크 17/17 · 캡처 5장.

## 2. R1.x 무변경 확인 문구 정정

001 §7의 `git diff 20e96fc -- backend tests`는 R2 신규 `tests/r2/`가 포함돼 오해를 부를 수 있어,
정확한 명령으로 대체합니다:

```bash
git diff --stat 20e96fc HEAD -- backend tests ':!tests/r2'   # 빈 출력 = R1.x 제품·테스트 무변경
```

실측 결과 **변경 0건**입니다(R1.x `backend/`, `tests/modules`, `tests/contracts` 등 모두 동일).
`444bb3d`는 위 정정 외에 제품 코드·계약·fixture·프로토타입 변경이 없습니다(문서 2개 + 이전 커밋의 테스트 1건).

## 3. 커밋 이력 (001 제출 이후)

| SHA | 내용 | 성격 |
| --- | --- | --- |
| `f724c29` | Gate A 패키지 최초 제출 | 001 기준 |
| `18224e1` | 커밋된 fixture = 생성기 출력 검사 추가 | 테스트 1건 |
| `444bb3d` | BOM 라인 수 정정(46) · R1.x 무변경 확인 명령 범위 정정 | 문서 2건 |

## 4. 재실행 결과 (`444bb3d` 기준)

- `python3 -m pytest tests/r2 -q` → **42 passed** (계약 21 · 참조 API/AC 21)
- 4화면 헤드리스 스모크 → **17/17 PASS** (제품 코드 무변경, `r2/docs/evidence/smoke-ui.json` 유지)
- `tsc --noEmit` · `vite build` → **PASS**

## 5. 남은 것

001 §6의 판정 요청 4건(계약 동결 · 미결 정책 6건 · 화면 동결 · 재사용 범위)이 그대로 대기 중입니다.
승인 시 WO-R2-B01-0001~0004를 4개 워크스트림으로 병렬 착수합니다. Gate A 범위의 추가 작업은 없습니다.

## Evidence

- 브랜치: `feat/r2-b01-cost-intelligence@444bb3d357e8e4c7282369bb144b386def666da1`
- 정정 문서: `r2/docs/DATA_ISOLATION_AND_MOCK_PLAN.md`(BOM 46), `r2/docs/GATE_A_PACKAGE.md`, `r2/docs/REUSABLE_ENGINE_INVENTORY.md`(확인 명령)
- 테스트: `tests/r2/` 42건, 증거 `r2/docs/evidence/smoke-ui.json`
