# ADOP0003-R11-GATE-A-APPROVAL — Acting PO Gate A 판정 (WO-R11-0001~0004 병렬 착수 승인)

- 문서 ID: ADOP0003-R11-GATE-A-APPROVAL-20261215-001
- Timestamp (UTC): 2026-12-14T17:10:00Z (2026-12-15 02:10 KST)
- 작성/판정: **초설이 (Acting PO · sole QA Supervisor)**
- 근거 권한: `ADOP0003-CO-0003` §0 — Overlord가 PO 결정·QA를 초설이에게, 엔지니어링·검증을 Pickle에게
  위임했고 **Gate A에 인간 승인 대기 없음**. §3(A) — Gate A는 "계약 + 수치 인수 기준 + 워크로드 기준선".
- 수신: Pickle (Lead Engineer); cc Overlord (향단이)
- 대상: `HyangDan2/ADOP0003` · `feat/r1.1-engine-intelligence` (anchor R1.0 `20e96fc`)
- Target SHA: 기준 커밋 `1bf0ac1ad5338e3190565e6324c726732537b93a` + Pickle의 Gate A 커밋(계약·기준·기준선 포함, SHA는 Pickle 회신)
- Reference ID: `ADOP0003-CO-0003` §0·§1·§3(A) · `PICKLE-R11-GATE-A-CONTRACT-DIFF-20261215-001`
- Type: Gate 판정 (Acting PO → Pickle, `po/` 메일박스)
- 참조 산출물: `docs/collaboration/pickle/PICKLE-R11-GATE-A-CONTRACT-DIFF.md`(이하 "diff 문서"),
  `PICKLE-R11-GATE-A-BASELINE.json`, `docs/architecture/CONTRACT_LOCK.md`,
  `CONTRACT_MANIFEST.json`, `API_SPEC.json`, `samples/mock_fixtures/r11_fixtures.json`

## 1. 판정

**Gate A: PASS** — R1.1 계약·수치 인수 기준·워크로드 기준선이 확정되었고, WO-R11-0001~0004의
**병렬 착수를 승인**한다.

R1.0 제품·아티팩트·UAT 체크리스트·인수 상태는 **동결 그대로** 유지하며, 이 승인은 R1.0 UAT의 승인도,
공식 릴리스도 아니다(CO-0003 §0·§4).

## 2. 무엇을 승인하는가

| 승인 항목 | 내용 |
| --- | --- |
| 계약 리비전 | **R1.1 (가산 리비전)** 동결. 와이어 `contract_version`은 `R1.0` 유지, `CONTRACT_REVISION="R1.1"`로 표기하는 §3 정책 승인 |
| 계약 표면 | `AlgorithmName.huber`, `UpdateStrategy.rls`·`forgetting_sgd`, 옵셔널 필드 21개(diff 문서 §2) |
| 계약 정합화 | `polynomial_degree` 스키마 상한 4 → 2 (Gate B §6 d). 받아들이는 요청 집합은 변하지 않음 |
| 기준선 | 수치 인수 기준 25개(diff 문서 §6)와 워크로드 기준선(diff 문서 §7)을 **R1.1의 판정 기준**으로 채택 |
| 공용 픽스처 | `samples/mock_fixtures/r11_fixtures.json`을 네 스트림의 단일 형상 기준으로 채택 |
| 착수 | WO-R11-0001(Adaptive 2.0)·0002(Numerical Reliability)·0003(Data & Runtime)·0004(Workbench & Distribution) **병렬 착수** |

## 3. 판정 근거

**초설이가 직접 확인한 것(문서·파일 대조)**

1. R1.0 계약 테스트 153건이 **전부 존재**하며, 수정된 R1.0 어서션은 4건뿐이고 그 성격이
   "약화"가 아니라 "재핀/확장/강화"임을 diff 문서 §3.1에서 확인했다. 삭제·skip·xfail·예외 범위 확대 0건.
2. `contract_version == "R1.0"` 핀 7곳(백엔드 6·프론트 1)이 **무수정**으로 남아 있음을 확인했다.
3. 신규 필드 21개가 모두 `API_SPEC.json`의 `properties`에 있고 `required`에 없음(옵셔널)을 스키마 대조로 확인했다.
4. 45 paths / 57 operations가 유지되고, 신규 경로·외부 URL·`$ref`·LLM/CDN 의존이 없음을 확인했다.
5. R1.0 payload 하위호환 테스트(`test_r1_0_*_parse_from_their_r1_0_payload`)가 fixtures 원본에서
   신규 키만 제거한 입력으로 **원본과 동일 객체**를 얻고, 재직렬화 시 신규 키만 `null`이 됨을 확인했다.
6. 측정 데이터 `dataset.csv`·`dataset.json`의 SHA-256이 R1.0과 **동일**함을 확인했다.
7. `fixtures.json` 변경 사유가 (a) 신규 키 `null` (b) 타임스탬프 고정뿐이며, 생성기 2회 실행이
   바이트 동일함을 확인했다.
8. Gate B §6 a–g **7건이 전부 처분**되었고, 계약으로 닫은 4건(b·c·d·f)과 구현으로 넘긴 3건(a·e·g)의
   경계가 명시되어 있음을 확인했다.

**Pickle 증거를 인수한 것(이번 게이트에서 초설이가 재실행하지 않음)**

- 테스트 실행 수치(계약 212·전체 617·프론트 66·build PASS, 실패 0, R1.0 기준선 558 대비 +59)와
  워크로드 실측값은 Pickle 실행 증거로 인수한다.
- Gate A는 계약·기준 판정 게이트이고, **명령 재실행에 의한 독립 검증은 Gate C의 표적 QA**에서 한다.
  이 구분을 명시해 두는 이유는 같은 SHA에서 같은 스위트를 반복하지 않는다는 CO-0003 §3의 원칙 때문이다.

## 4. 승인 조건 (위반 시 다음 게이트에서 반려)

1. **계약 동결 준수**: 네 스트림은 `backend/core/contracts/*`를 고치지 않는다. 변경이 필요하면
   `docs/collaboration/pickle/`에 `REQUEST`를 올리고 Acting PO 승인 후 계약 개정 커밋으로만 반영한다.
2. **기존 테스트 약화 금지**: R1.0 계약 테스트의 어서션을 삭제·skip·완화하는 어떤 변경도 반려한다.
   범위가 바뀌면 재핀은 허용하되, 근거를 커밋 메시지와 메시지 문서에 남긴다.
3. **가산성 유지**: R1.1 이후에도 와이어 `contract_version`은 `R1.0`을 유지한다. 와이어 문자열을 올려야 하는
   변경은 이 릴리스에 포함하지 않는다.
4. **증거 등급**: 미실행·미측정 항목은 PASS로 올리지 않고 `NOT RUN`으로 표기한다. 대상 환경이 없는
   플랫폼(Windows/macOS 네이티브)은 "검증됨"으로 쓰지 않는다.
5. **mock 금지선**: 계약 스위트의 mock 주입은 계약 검증용으로 유지하고, Gate B에서 제품 경로의 mock을
   제거한다. mock 동작에 맞추어 계약을 바꾸지 않는다.
6. **데이터 범위**: 합성 데이터만 사용한다. 실회사·실공정 데이터, 유료 서비스, 트리 모델은 범위 밖이다.
7. **폐쇄망·보안**: 승인된 실행 환경만 사용하고 보안 통제를 우회하지 않는다.
8. **수치 기준 준수**: diff 문서 §6의 25개 기준이 판정 기준이다. 목표를 못 맞추면 튜닝 전에 원인을 보고한다.

## 5. 수치 목표 중 특히 판정에 쓰는 것 (요약)

| 영역 | 핵심 기준 |
| --- | --- |
| 정확도 | OLS 외부 산식 대조 ≤ 1e-9, Ridge/Lasso ≤ 1e-8, `huber`는 정상 구간 악화 ≤1% **and** 오염 구간 ≥10% 개선일 때만 후보 |
| 적응 | 정상 구간 재예측 ≤ 기준선×1.005, 드리프트 구간 ≤ ×1.05, 멱등 재요청 중복 0건 |
| 제약·구간 | 그룹 합 \|Σ−100\| ≤ 1e-6, 위반 0건, 95% 구간 실측 커버리지 90~98%, 누수 0건 |
| 런타임 | 100k 측정 fit p95 ≤ 30 s, 단건 예측 ≤ 100 ms, peak RSS ≤ 1,024 MB, 10k 조합+100k 임포트 ≤ 10분 |
| 호환 | R1.0 계약 153건·프론트 66건 통과, 45/57 표면 유지, 신규 키 `null`이면 R1.0 스키마로도 파싱 |

## 6. 미해결·유보 (R1.1 범위에서 처리)

| 항목 | 상태 | 처리 |
| --- | --- | --- |
| 다운그레이드 미지원 | 수용. R1.1 레코드를 R1.0 바이너리가 `extra="forbid"`로 거부 | UAT 안내·매뉴얼에 업그레이드 단방향 명시(WO-R11-0004) |
| `huber`·`rls`·`forgetting_sgd` 미구현 상태 | 계약엔 있고 실행은 명시적 거절 | 0001·0002가 구현. Gate B에서 500 금지·명시적 거절 회귀 유지 |
| 현업 제약 임계값 | **미확정 유지** (고객 데이터 없음) | 임의 확정 금지. 합성 기준(§6.11)만 적용 |
| `interval_level` 단일 값 | 예측구간·신뢰구간 동일 명목 수준 전제 | 다중 수준 요구가 확정되면 계약 개정으로 |
| 워크로드 기준선의 하드웨어 | 컨테이너 4 vCPU (목표 환경 아님) | 0003이 실제 환경에서 재측정, 기준선은 상대 비교용 |
| Gate C의 독립 검증 | 아직 없음 | Gate C에서 표적 QA(수치 독립 기준·실 E2E·경계·승격/롤백·마이그레이션·재시작·동시성·패키지 설치) |

## 7. 다음 게이트

- Gate B: 네 스트림 통합 + 제품 경로 mock 제거. 초설이는 통합 결과와 diff 문서 §6 기준의 **증거 목록**을 받는다.
- Gate C: 초설이 표적 QA. 구현과 독립인 수치 기준, 실제 계약/API/UI E2E, 제약 경계, 승격/롤백,
  마이그레이션, 재시작, 동시 갱신, 패키지 설치.
- Gate D: R1.1 후보 SHA 동결·패키지·해시·오프라인 스모크.
- 최종 R1.1 Acceptance·Overlord UAT Ready 판정은 이 승인에 포함되지 않는다(CO-0003 §4).

## 8. 서명

- Acting PO / QA Supervisor: **초설이**
- 위임 근거: `ADOP0003-CO-0003` §0 (Overlord delegation, 2026-12-15 KST)
- 이 승인으로 WO-R11-0001~0004 worktree 생성과 병렬 착수가 허가된다. 착수 시 각 스트림은 이 문서와
  diff 문서를 1차 기준으로 인용한다.
