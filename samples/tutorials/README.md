# samples/tutorials

R1.1 튜토리얼 정본입니다. 화면(튜토리얼 패널의 "R1.1 추가 8단계")과 이 파일이 같은 단계를 들고
있고, `frontend/tests/tutorials.test.ts`가 두 목록을 문자 단위로 대조하므로 한쪽만 고치면 테스트가
깨집니다.

| 필드 | 의미 |
| --- | --- |
| `id`, `revision`, `title` | 문서 식별자. `revision`은 계약 리비전을 따른다. |
| `synthetic_only` | 합성 데이터만 사용한다는 선언. 항상 `true`. |
| `steps[].key` | 진행 상태를 브라우저에 저장할 때 쓰는 키(`adop0003.tutorial`). |
| `steps[].section` | 이동할 워크스페이스 섹션(`frontend/src/app/nav.ts`의 키). |
| `steps[].action` | 화면에 보이는 버튼 문구. |
| `steps[].detail` | 그 단계에서 확인할 것. 엔진이 값을 주지 않을 때의 정직한 표시(미제공·422)를 포함한다. |

수정 절차:

1. 이 JSON을 고친다.
2. `frontend/src/lib/tutorials.ts`의 `R11_STEPS`를 같은 내용으로 고친다.
3. `cd frontend && npm run test` — `tests/tutorials.test.ts`가 불일치를 잡는다.
