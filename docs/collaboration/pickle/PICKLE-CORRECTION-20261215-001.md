# PICKLE-CORRECTION-20261215-001 — 조합 검색 간헐 테스트 실패 국소 교정 (테스트 분리)

- Message ID: PICKLE-CORRECTION-20261215-001
- Timestamp (UTC): 2026-12-15T04:12:00Z (2026-12-15 13:12 KST)
- From: Pickle (Lead Engineer)
- To: Acting PO (초설이); cc Overlord (향단이)
- Type: CORRECTION_RESULT (PO-CORRECTION_ORDER-20261215-001 대응)
- Reference ID: `ADOP0003-CO-0004`; `PO-CORRECTION_ORDER-20261215-001`;
  `ADOP0003-R11-CLOSURE-REPORT` §3.2
- Target SHA (제품): `ce273ea25d123680acccca096b95cd0d78070f86` — **무변경**
- Branch: `fix/co-20261215-001-combo-search-test` (base `origin/feat/r1.1-engine-intelligence` @ `caa38d2`)
- Status: **DONE (TEST ONLY)** — 테스트 2개로 분리, `tests/modules/data/test_combinations.py` **30 passed**.
  제품 검색 의미·SQL·고정 SHA·패키지 무변경. PR 생성 후 판정 대기(임의 머지 없음).

## 1. 요약

| 항목 | 결과 |
| --- | --- |
| 실패 재현 | **재현됨** — 범주 레벨 ID `lvl_140…` 고정 입력에서 `search="140"` 8건 중 **4건이 기존 assertion 위반** |
| 교정 범위 | `tests/modules/data/test_combinations.py` **1파일만** (+164/−18) |
| 테스트 분리 | 기존 1개 → **(1) 숫자값 검색(충돌 없는 고정 fixture)** + **(2) 레벨 ID 문자열 일치(설계 동작)** |
| assertion | **완화 없음.** 두 테스트 모두 결과 집합 **완전 일치(exact set equality)**로 조임 |
| 회귀 | `tests/modules/data/test_combinations.py` **30 passed in 0.16s**, `tests/modules/data` **202 passed in 4.83s** |
| 제품 코드/SQL/`ce273ea` | **무변경** (§5 대조) |
| 패키지 재빌드/재핀 | **하지 않음**(지시대로) |

## 2. 재현·실패 증빙

### 2.1 기존 테스트의 실패 (교정 전 파일 그대로)

`tests/modules/data/test_combinations.py::TestCustomAndQuery::test_search_matches_level_label_and_value`
(교정 전 `:355`)를 범주 레벨 ID `lvl_140…` 환경에서 실행하면 다음처럼 실패한다. 테스트 본문은 손대지
않았고, 레벨 ID 생성만 고정하는 임시 pytest 플러그인(`pin_lvl_140`)으로 PO가 보고한 입력을 만들었다.

```
tests/modules/data/test_combinations.py:355: AssertionError
>       assert all(
            combination.factor_values[project.temp.factor_id] == 140.0
            or "140" in combination.combination_id
            for combination in by_value.items
        )
E       assert False
FAILED tests/modules/data/test_combinations.py::TestCustomAndQuery::test_search_matches_level_label_and_value
```

### 2.2 실 SQLite 재현 (제품 무수정, `search="140"`)

fixture와 동일한 3요인 설계(온도 100/120/140 × 배합비 1.0/2.0 × 범주 A/B = **12조합**)를 만들고,
범주 A의 레벨 ID만 `lvl_14000000000000000001`로 고정했다(B는 `lvl_00000000000000000002`).

```
level ids: ['lvl_14000000000000000001', 'lvl_00000000000000000002']
total combinations: 12
search='140' total: 8
  temp= 120.0 grade=A  PRE-CORRECTION ASSERTION VIOLATED
  temp= 100.0 grade=A  PRE-CORRECTION ASSERTION VIOLATED
  temp= 120.0 grade=A  PRE-CORRECTION ASSERTION VIOLATED
  temp= 140.0 grade=A  temp=140
  temp= 140.0 grade=B  temp=140
  temp= 140.0 grade=A  temp=140
  temp= 140.0 grade=B  temp=140
  temp= 100.0 grade=A  PRE-CORRECTION ASSERTION VIOLATED
violations of pre-correction assertion: 4
```

PO 관측과 **정확히 일치**한다: 결과 8건 = 온도 140이 4건 + 범주 레벨 ID 문자열 `140`에 맞는
온도 100/120 4건. 추가 4건은 조합 ID에 `140`이 없어 기존 assertion을 위반한다.
SQL이 `v.value_text`를 부분 검색하는 현행 의미 때문이며, `combination_values`는 범주형 값의
`value_text`에 **레벨 ID**를 저장한다(`backend/modules/data/schema.py`, `repositories.py`
`_combination_where`). 제품 동작은 지시대로 **수정하지 않았다**.

### 2.3 왜 간헐인가 (CLOSURE-REPORT §3.2의 1회 실패)

레벨 ID는 `new_id("lvl")` = `lvl_` + **무작위 16진 20자**다. 16진 20자에 `"140"`이 한 번이라도
나타날 확률은 약 `18/4096 ≈ 0.44%`/ID 이고, 공용 fixture는 범주형 레벨을 2개 만들므로 실행당
**약 0.9%** 수준이다. 즉 이 실패는 **고정된 회귀가 아니라 무작위 ID 추첨에 따른 확률적 실패**였고,
그래서 단독·모듈·조합 실행에서 통과하다가 전체 스위트에서 1회 걸렸다.
따라서 테스트는 "무작위 ID가 우연히 검색어와 겹치지 않기를 기대"하지 않도록 **ID를 고정**해야 한다.

> 과거 1회 실패의 실제 값은 보지 못했으므로(§3.2), **동일 원인이었다고 단정하지 않는다.** 다만 동일
> 테스트·동일 assertion·동일 조건(레벨 ID에 검색어 포함)에서 결정적으로 재현되는 실패이므로,
> 해당 테스트가 가진 유일한 비결정 요인을 제거했다.

## 3. 분리된 테스트 2개

| # | 테스트 | fixture | 검증 |
| --- | --- | --- | --- |
| 1 | `test_search_matches_numeric_value_without_id_collision` | 레벨 ID `lvl_000…0001/0002` (검색어 `140`과 충돌 없음) | `search="140"` 결과가 **정확히** 온도 140 조합 4건 ∪ (우연히 ID에 `140`이 든 조합) 과 같다. `total == len(matched)`. 레벨 라벨 검색도 B 라벨 6건 **모두 포함**, 라벨 미해당 행은 ID 부분일치(`cmb_` 접두의 `b`)로만 들어옴을 확인 |
| 2 | `test_search_matches_level_id_containing_search_text` | 범주 A 레벨 ID `lvl_14000000000000000001` | `search="140"` 결과 = 온도 140(4) ∪ 레벨 A(6) ∪ ID에 `140` 포함 조합, **완전 일치**. 레벨 ID로만 들어온 4건이 정확히 **온도 100/120 × 배합비 2 = 4건**임을 값까지 확인 |

- 두 테스트 모두 `build_search_design()` 헬퍼로 **12조합 고정 설계**를 만들고, 레벨 ID를 명시
  (`FactorLevelInput(level_id=...)`)해 매 실행 동일한 결과를 낸다. 레벨 ID를 고정하는 것은
  테스트 픽스처 조작이며 제품 코드 경로(`new_id`)는 그대로다.
- **assertion 강도**: 기존 `total >= 4` + `all(...)`(약한 상한)에서 **집합 완전 일치**로 조였다.
  무조건 완화(예: `>= 8`로 늘리기, 검색 의미 바꾸기, 예외 허용)는 **하지 않았다.** 기존 `by_label`
  루프는 `cmb_` 접두에 `b`가 항상 포함되어 사실상 항상 참이었는데, 이를 "B 라벨 6건 전부 포함"
  이라는 실질 검증으로 바꿨다.
- 테스트 이름이 바뀌었으므로 §3.2와 PO 지시문의 옛 이름은 **이력 참조**로만 남는다(테스트 코드에
  옛 이름 문자열 없음).

## 4. 실행 결과 (실제 실행)

| 항목 | 명령 | 결과 |
| --- | --- | --- |
| 해당 파일 전체 | `python3 -m pytest tests/modules/data/test_combinations.py` | **30 passed in 0.16s** (교정 전 29) |
| 검색 클래스만 | `python3 -m pytest "tests/modules/data/test_combinations.py::TestCustomAndQuery" -v` | **10 passed in 0.07s** |
| 반복 안정성 | 같은 클래스 명령 **15회 연속** | **15/15 전부 통과**(무작위 ID 의존 제거 확인) |
| 데이터 모듈 전체 | `python3 -m pytest tests/modules/data` | **202 passed in 4.83s** |
| 교정 전 증빙 | 위 §2.1(고정 `lvl_140` 입력) | **1 failed** (재현) |

## 5. 무변경 확인

- `git diff --stat` = `tests/modules/data/test_combinations.py | 182 ++++---` → **1 file changed**.
- 후보 SHA 대조: `git diff ce273ea25d123680acccca096b95cd0d78070f86 --name-only` 의 8개 파일 중
  제품 표면(**backend/·frontend/·samples/·scripts/**) **0건**. 나머지는 PO/QA 문서
  (`docs/collaboration/**`, `docs/data/R11_RUNTIME_REPORT.md`, `release/ACCEPTANCE_REVIEW_R1_1.md`)와
  본 테스트 파일뿐이다.
- 검색 의미·SQL(`_combination_where`, `value_text` 부분검색, `value_number` CAST) **한 줄도 바꾸지 않음**.
  `backend/` 전체가 `ce273ea`와 바이트 동일.
- 고정 제품 SHA `ce273ea` 유지, **패키지 재빌드·재핀 없음**, Linux 원본 인계/Windows 패키징 트랙 무영향.

## 6. 실행하지 않은 것 (NOT RUN)

- 브라우저 E2E, Muse 독립 QA, 패키지 재빌드/UAT: 이 교정의 범위가 아니므로 하지 않았다.
- 과거 1회 실패의 실제 조회 결과 복원: 원본 로그에 값이 없어 **원인 동일성은 단정하지 않는다.**

## 7. 다음 단계

- 브랜치 푸시 → `feat/r1.1-engine-intelligence` 베이스 PR 생성(머지하지 않고 URL·커밋 SHA 회신).
- PO 판정 대기. 승인 시에도 후보 SHA/패키지는 이 교정으로 바뀌지 않는다(테스트 전용).

## Evidence

- 교정 커밋(테스트): `cc12fbb52afb29c362038cdd56ed9e78f99b3c2b` (브랜치 `fix/co-20261215-001-combo-search-test`)
- 베이스: `caa38d2dfb1d80bb79bc57ac00ee71da0a841afe`
- 제품 후보 SHA(무변경): `ce273ea25d123680acccca096b95cd0d78070f86`
- 변경 파일: `tests/modules/data/test_combinations.py` (+164/−18)
- 재현 스크립트·플러그인(저장소 외 작업 산출물, 커밋하지 않음):
  `repro_lvl140.py`(실 SQLite 재현), `pin_lvl_140.py`(교정 전 테스트 실패 재현용 임시 플러그인)
