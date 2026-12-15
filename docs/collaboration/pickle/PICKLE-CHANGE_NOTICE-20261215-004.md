# PICKLE-CHANGE_NOTICE-20261215-004 — R2 B0.1 Gate B 통합 검증 및 제출

- Message ID: PICKLE-CHANGE_NOTICE-20261215-004
- Timestamp (UTC): 2026-12-15T12:10:00Z
- From: Pickle (Lead Engineer)
- To: 초설이 (Acting PO / sole QA); cc 향단이 (Overlord)
- Type: CHANGE_NOTICE (Gate B 통합 제출 — `beta` 메일박스 기록)
- Reference ID: PO-WORK_ORDER-20261215-002, PO-GATE_A-PASS-20261215-001, PICKLE-ACK-20261215-002
- Target SHA: `feat/r2-b01-cost-intelligence@36d9bf2541fe787e0d2aa6cc4c1a1abe54a84f01` (**후보 SHA**, 원격 푸시 완료)
- Base SHA: `444bb3d357e8e4c7282369bb144b386def666da1` (Gate A 동결 판정 SHA)
- Status: SUBMITTED — Gate B 4개 워크스트림 병합·통합 검증·통합 결함 교정·번들 재빌드·푸시 완료. Gate C 진입 판정 대기.

## 0. 한 줄 요약

`WO-R2-B01-0001~0004`를 `feat/r2-b01-cost-intelligence`에 모두 병합하고, 통합 상태에서
`pytest tests/r2` **140 passed**, Gate A 스모크 **17/17**, Gate B 스모크 **27/27**, Linux 폐쇄망 번들 검증
**45 PASS / 0 FAIL / 1 NOT RUN**을 실측했습니다. 병합 직후 **워크스트림 간 불일치 2건**을 발견해 교정했고(§6),
계약(OpenAPI)은 **23 paths / 25 operations 그대로**입니다(추가형 스키마만). R1.x는 **0줄 변경**입니다.

## 1. 통합 이력 (14 커밋, 80 파일 +13,829/−534)

| SHA | 성격 | 내용 |
| --- | --- | --- |
| `f1678e4` | WO-0004 | 데모(합성) DB·데모 모드·Linux 오프라인 번들 |
| `1720330` `887593e` | WO-0004 | 번들 검증기 강화(패키지 프로세스 증명·불완전/불변 모델 증거) |
| `9871c59` `a1bc1c3` | WO-0002 | 단가 근거(`PriceEvidence`)·미결 정책 6건 집행 |
| `ad8cfab` `f5cf4b3` `f0703a1` | WO-0001 | SQLite 영속화·원자적 복원·demo/ops 물리 분리, fixture 해시 분리, 재시작 증거 재생성 |
| `e0a4f4f` | WO-0003 | 입력·가져오기·BOM UX |
| `4aa3611` `eecbf73` `3faaf6e` `1127210` | merge | 4개 워크스트림 순차 병합 |
| `36d9bf2` | 통합 | 통합 결함 교정 + 문서 현행화 + 계약↔UI 라벨 통합 (§6) |

변경 경계(전수 확인): `444bb3d..36d9bf2`의 변경 파일은 `r2/`(60) · `scripts/r2/`(10) · `tests/r2/`(10)뿐이며,
`backend/`·`frontend/`·`tests/modules`·`release/`·`samples/`·`docs/architecture/` 변경은 **0건**입니다.

## 2. 통합 테스트 (`feat/r2-b01-cost-intelligence@36d9bf2`)

```
python3 -m pytest tests/r2 -q        # 140 passed, 0 failed
```

| 파일 | 건수 | 워크스트림 |
| --- | ---: | --- |
| `test_contracts.py` | 22 | Gate A 21 + 통합 1(계약 `IssueCode` ↔ 화면 라벨) |
| `test_api.py` | 21 | Gate A 기준선(무수정 통과) |
| `test_pricing_policy.py` | 17 | WO-0002 — 미결 정책 6건·근거 |
| `test_pricing_evidence.py` | 7 | WO-0002 — `PriceEvidence`·`line_changes` |
| `test_recalculation_scope.py` | 7 | WO-0002 — 영향 범위·불변 모델 |
| `test_storage_persistence.py` | 21 | WO-0001 — 재시작·원자적 롤백·복원 |
| `test_transfer.py` | 21 | WO-0003 — 가져오기/내보내기·오류 행 |
| `test_packaging_and_demo.py` | 24 | WO-0004 22 + 통합 2(store 경로·샘플 초기화) |

WO-0001(`persistent_engine.py`·`store.py`·`records.py`)과 WO-0002(`pricing.py`·`costing.py`·`engine.py`·
`policy.py`, `PriceEvidence`·`fixed_source`·`line_changes`) 사이의 **계약·엔진 수준 불일치는 없었습니다**
(WO-0002는 엔진을 수정하지 않고 근거·정책을 덧붙였고, WO-0001은 엔진을 상속해 저장소만 바꿨습니다).
Gate A 기준선 42건은 한 줄도 수정하지 않고 통과합니다.

### 프론트엔드

```
npx tsc --noEmit     # PASS (strict, noUnused*)
npm run build        # PASS — dist/index.html + JS 290.86 kB(gzip 87.91) + CSS 14.48 kB
```

- WO-0002가 추가한 `IssueCode` 2건의 한국어 라벨을 화면 라벨 맵에 넣었습니다:
  `fixed_source_required` → `고정 단가 출처 필요`, `similar_needs_approval` → `유사 사양 확인 필요`
  (`r2/frontend/src/lib/format.ts`). 계약의 모든 `IssueCode`가 라벨을 갖는지 테스트가 검사합니다
  (`test_every_issue_code_has_a_korean_screen_label`).

### 스모크 (통합 서버, 실제 브라우저)

| 검증 | 결과 | 증거 |
| --- | --- | --- |
| Gate A 회귀 `scripts/r2/smoke_ui.py` | **17/17 PASS**, 콘솔 오류 0, 실패 요청 0 | `r2/docs/evidence/smoke-ui.json` |
| Gate A 회귀 2회차(상태 오염 없음 확인) | **17/17 PASS** | `r2/docs/evidence/smoke-ui-gate-a-regression-after-gate-b.json` |
| Gate B `scripts/r2/smoke_ui_gate_b.py` | **27/27 PASS**, 콘솔 오류 0, 실패 요청 0 | `r2/docs/evidence/smoke-ui-gate-b.json` |

상태가 파일(SQLite)이 된 뒤로는 두 스모크 모두 **매 실행을 샘플 기준선에서 시작**하도록 바꿨습니다(`R2_DEMO_RESET=1`
전달). 그래서 같은 명령을 연속 2회 실행해도 동일한 결과가 나옵니다(위 표의 2회차). 화면 캡처 9장은 통합 트리에서
재촬영했습니다(`r2/docs/screenshots/`).

## 3. SQLite 재시작 · 원자적 복원 (통합 상태 실측)

`r2/docs/evidence/storage-restart-evidence.json`을 **통합 코드로 재생성**했습니다(`r2/docs/evidence/storage_restart_check.py`,
uvicorn 실제 프로세스 2회 기동, `all_identical: true`).

| 항목 | 결과 |
| --- | --- |
| 재시작 후 동일 | 데이터셋 건수 · 제품 총액 · 갱신 이력 · 가격표 · 제품 라인 단가/근거 · 대시보드 KPI·제품별 총액 · 스냅샷 총액 · **학습 가중치**(`trained_at` 값 동일 → 재학습 아님) — 10개 항목 전부 true |
| 복원 | `kind=restore`, 원 이벤트 `status=rolled_back`, 복원 후 총액 = 갱신 전 총액(갱신 후 값과는 다름) |
| 원자성 | `test_failed_write_rolls_back_every_row_of_the_transaction`, `test_failed_restore_leaves_state_and_history_untouched` — 예외 주입 시 행·이력·총액 불변, `integrity_check=ok`, 재시도 1회 반영 |
| 물리 분리 | demo `var/r2/demo/adop0003-r2-demo.sqlite3` ↔ ops `var/r2/ops/adop0003-r2-ops.sqlite3`(미생성). 모드 마커·경로·시드 3중 가드 |

재시작 유지가 실측되었으므로 Gate A 문서의 `재시작 유지 NOT RUN` 표기는 **VERIFIED(B)**로 현행화했습니다
(`ACCEPTANCE_MAPPING.md` AC-05·AC-09, `DATA_ISOLATION_AND_MOCK_PLAN.md` §1·§3·§5).

## 4. 미결 정책 6건 집행 결과

레지스터 `r2/backend/service/policy.py: POLICY_REGISTER`(6건) — 화면 비노출(AC-11), 테스트가 6건·집행 위치·증거를 함께 검사.

| # | 결정 | 집행 결과(통합 상태) | 증빙 |
| --- | --- | --- | --- |
| P-01 | 통화 환산 금지 | 등록 422 + 사유, BOM 라인 `currency_mismatch`(총액 null), 견적 `needs_review` | `test_policy_01_*` (2건), 가져오기 `currency_mismatch` 행 오류 |
| P-02 | 단위 자동 환산 금지 | 단위 불일치는 계산 없이 `unit_mismatch` + 사유(고정 단가 라인 포함) | `test_policy_02_*` (2건) |
| P-03 | 적용일 도달 최신 실적·만료 정책 없음 | `as_of` 기준 유효 실적만 사용, 미래 적용일은 그 전 계산·학습에 미사용, `stale`(≥270일) 표시하되 계속 사용 | `test_policy_03_*` (6건) |
| P-04 | 고정 단가 격리 | `price_mode=fixed` + 출처 필수(없으면 `fixed_source_required`), 관측·학습 표본에 불포함, 승인/만료 워크플로 없음 | `test_policy_04_*` (2건) |
| P-05 | 부품 ID별 격리 | 타 부품 실적은 학습 입력에서 거부, 모델 ID·지문 독립, 재계산은 그 부품 사용 모델로 한정 | `test_policy_05_*` (3건) |
| P-06 | 유사 사양 0.25는 합성 참고값 | 임계 0.25 고정·확대 경로 없음, `origin=sample`에서만 참고, 사용자 데이터 부품은 거리 무관 `similar_needs_approval`+가격 null | `test_policy_06_*` (1건) |

정책 회귀: `test_pricing_policy`(17) + `test_pricing_evidence`(7) + `test_recalculation_scope`(7) = **31 passed**
(공유 부품 인상 시 관련 3모델만 변동, 무관 모델 총액 불변 포함).

## 5. AC-01 ~ AC-15 증거 및 변경 경계

| AC | 인수 조건 | 통합 실측 증거 | 상태 | 변경 경계 |
| --- | --- | --- | --- | --- |
| AC-01 | 최초 실행 즉시 샘플 대시보드 | 번들 기동 후 `GET /api/v2/dashboard` 8개 제품 카드, `dashboard_served`·`parts_100_listed` PASS, 스모크 #2–3 | **VERIFIED(B, Linux)** · Windows 패키지 NOT RUN | WO-0004(mock·bundle) |
| AC-02 | 부품 100종 이상 | `parts_100_listed` 100, 제품 store 시드 100 | VERIFIED | WO-0001·0004 |
| AC-03 | 사양 입력 가격 예측 | 스모크 #11 `221.87 KRW/EA`(확정/추정/유사/확인 필요 근거 chip 함께 표시) | VERIFIED | WO-0002·0003 |
| AC-04 | 기존 가격 실적 업데이트 | 개정 체인 `revision_no`/`supersedes` 유지, 재시작 후에도 체인 동일, 가져오기 100행 왕복 | VERIFIED | WO-0001·0002·0003 |
| AC-05 | 신규 가격 후 자동 학습·갱신 | 등록→해당 부품 재학습→영향 모델만 재계산, **재시작 후 가중치 재사용**(`trained_at` 동일) | **VERIFIED(B)** — 재시작 유지 실측 | WO-0001·0002 |
| AC-06 | 공유 부품 모델 자동 재계산 | S-01 인상 → `affected=[PM-001, PM-002, PM-005]`, 스모크 #4 affected 4 | VERIFIED | WO-0002 |
| AC-07 | 무관 모델 가격 불변 | `unrelated_model_total_unchanged` — PM-006/003/004 총액 전후 동일 | VERIFIED | WO-0002 |
| AC-08 | BOM 변경 즉시 재계산 | 스모크 #12 60,763원 → 100,044원(BOM 저장 후 API 재계산), Gate B 스모크 #6 UI 총액 = API 총액 | VERIFIED | WO-0001·0003 |
| AC-09 | 이력·이전 상태 복원 | 복원 후 전액 일치, **재시작 후 복원 재현**(`test_restore_after_restart_*`), 번들 `restart_keeps_the_update_history`(UPD-…-001~003 유지)·`restart_keeps_snapshots_and_line_changes` | **VERIFIED(B)** — 재시작 유지 실측 | WO-0001·0003 |
| AC-10 | Excel 가져오기/내보내기 | `test_transfer` 21건(내보내기→가져오기 100행 오류 0, 오류 행 번호, CP949/탭, 통화·단위 거부), Gate B 스모크 #3–5 | VERIFIED | WO-0003 |
| AC-11 | 통계 설정 없이 완료 | DTO에 알고리즘·CV·차수·학습률 없음(`test_no_user_facing_algorithm_setting_in_dtos`), 화면 텍스트 검사 PASS, 기본 흐름 3조작 | VERIFIED | WO-0002·0003 |
| AC-12 | 4개 최상위 메뉴 | `four_menus_frozen` = Dashboard/부품 DB/제품 모델/갱신 이력, 스모크 #1 | VERIFIED | WO-0003 |
| AC-13 | 대시보드 수치 = 실제 데이터 | `dashboard_matches_health`(KPI=health), 스모크 UI↔API 값 대조, 구성비 분모(`MATERIAL_COST_SUM`)·업무 원가율 미산출 명시 | VERIFIED | WO-0003 |
| AC-14 | 데이터 부족 시 임의 가격 방지 | `incomplete_models_have_no_total`(PM-007/008 null), Gate B 스모크 #10 `산출 불가`+API null, S-03으로 막힌 모델 해소(27594.12) | VERIFIED | WO-0002·0003 |
| AC-15 | 폐쇄망 패키지 실행 | Linux x86_64/py312 번들 설치·기동·핵심 흐름·복원·초기화·소켓 감사(비루프백 0, netguard DENY 0) | **VERIFIED(B, Linux)** · **Windows x64 Portable NOT RUN → Gate D 또는 UAT 범위** | WO-0004 |

계약·문서:

- `python3 scripts/r2/export_openapi.py` 1회 재생성 → `r2/docs/openapi-r2-b01.json` **diff 없음**
  (23 paths / 25 operations / 72 schemas, Gate A 동결과 동일. WO-0002의 변경은 추가형 스키마뿐).
- `r2/docs/DATA_ISOLATION_AND_MOCK_PLAN.md`, `r2/docs/ACCEPTANCE_MAPPING.md`의 "메모리 상태"·"재시작 유지 NOT RUN"
  문구를 Gate B 실측 기준으로 현행화. `STORAGE_PERSISTENCE.md` §8의 "동결 문서 수정 요청" 항목도 처리 완료로 정리.
  `OFFLINE_DEMO_BUNDLE.md`는 데이터 경로·리셋 동작을 통합 결과로 고쳤고, `GATE_B_WO_0003_REPORT.md` §5에는
  "이 문서는 WO-0003 브랜치 기록이며 통합 후 상태는 SQLite 영속화" 정정 문단을 넣었습니다.
- **R1.x 동결 확인**: `git diff --stat 20e96fc 36d9bf2 -- backend tests ':!tests/r2'` → 빈 출력(0줄),
  `-- frontend` → 빈 출력(0줄). R2 작업 커밋(`444bb3d..36d9bf2`)이 건드린 디렉터리는 `r2/`·`scripts/r2/`·`tests/r2/`뿐입니다.

## 6. 통합에서 발견·교정한 결함 (2건)

Gate A 동결 베이스에서 병렬로 개발된 탓에, 병합 후에만 드러난 불일치입니다.

1. **"샘플 초기화"가 제품 상태를 되돌리지 못함** — WO-0004는 참조 서비스가 메모리 상태임을 전제로
   "reset + 재기동 = 합성 기준선"을 문서·검증기(`restart_returns_to_sample_state`)에 넣었지만, WO-0001 병합 후
   제품 상태는 `demo/adop0003-r2-demo.sqlite3`에 남아 **이력이 그대로 살아 있었습니다**(실측: reset 후 재기동 시
   갱신 이력 1건 잔존, 검증기 FAIL 예상). 교정: `open_runtime`/`create_app`에 `demo_reset` 인자를 명시적으로 열고,
   데모 런처가 fixture DB를 (재)적재할 때 제품 store도 함께 기준선으로 재시드합니다(`--demo-reset` =
   `R2_DEMO_RESET`). 검증기는 이제 **무초기화 재기동(이력 유지 = AC-05/AC-09)** 과 **`--demo-reset` 재기동(기준선
   복귀)** 을 각각 검사합니다.
2. **운영 DB 경로가 두 가지로 선언됨** — WO-0004는 `<home>/amre.sqlite3`을, WO-0001(`storage/paths.py`)은
   `<home>/ops/adop0003-r2-ops.sqlite3`을 운영 DB로 썼습니다. 데모 모드가 운영 DB를 열지 않는다는 증거가
   실제 파일이 아닌 유령 경로를 검사하게 되므로, WO-0004 쪽을 `storage/paths.py` 상수에서 가져오도록 정렬했습니다
   (`demo_db.OPERATING_DB_NAME = OPS_DATABASE_NAME`). 번들 검증은 이제 실 경로와 `ops/` 디렉터리 **미생성**을 확인합니다.

추가로, 제품 store가 항상 데모 데이터 홈(`--home`) 아래로 열리게 해서, `--home`을 옮겼을 때 fixture DB와 store가
따로 노는 문제를 없앴습니다(회귀 테스트 2건: `test_product_store_lives_under_the_same_data_home_as_the_demo_fixture`,
`test_a_restart_keeps_history_and_a_demo_reset_returns_to_baseline`).

## 7. 오프라인 번들 (재빌드·검증)

```
python3 scripts/r2/build_offline_bundle.py --sha HEAD \
    --wheels var/r2/wheels --requirements r2/requirements-r2.lock.txt \
    --web-dist r2/frontend/dist --outdir var/r2/dist
python3 scripts/r2/verify_offline_bundle.py \
    --archive var/r2/dist/adop0003-r2-b01-36d9bf2-linux-x86_64-py312.tar.gz \
    --evidence var/r2/evidence/verify
```

| 항목 | 값 |
| --- | --- |
| Archive | `adop0003-r2-b01-36d9bf2-linux-x86_64-py312.tar.gz` (20.6 MiB, 131 files) |
| Archive SHA256 | `9ebf26d50fa348d8177d5e5f6cda1e7ec0293da8e58b309308ea45cb1bca12bb` |
| Product SHA (빌드 고정) | `36d9bf2541fe787e0d2aa6cc4c1a1abe54a84f01` |
| Wheelhouse | 18 wheels (`requirements-r2.lock.txt` 고정, pip --no-index 설치 성공) |
| 검증 결과 | **45 PASS · 0 FAIL · 1 NOT RUN** (`ui_headless_interaction` — 번들 내부 headless Chromium 미가동) |
| 주요 PASS | SHA256SUMS 131건 · R1.x 트리 미포함 · 데모 DB 행수 100/1,224/1,221/8/46/3 · 제품 store 시드 100/1,224/8/46/update 0 · demo/ops 물리 분리(ops 미생성) · 4메뉴 · 가격 갱신(관련 3모델 변동·무관 3모델 불변) · 복원 · 재기동 이력 유지 · `--demo-reset` 기준선 복귀 · UI 동일 오리진 · 비루프백 소켓 0 · netguard DENY 0 |

외부 공개 업로드는 하지 않았습니다(번들·wheelhouse·증거는 `var/` 로컬 보관, `.gitignore`).

## 8. BUILT vs TESTED (분리 명시)

| 구분 | 내용 |
| --- | --- |
| **BUILT** | Linux x86_64 / CPython 3.12 번들 1종(`36d9bf2`) — 제품 트리·UI·wheelhouse·검증기·런처 포함 |
| **TESTED (실행)** | `pytest tests/r2` 140 · Gate A 스모크 17/17(2회) · Gate B 스모크 27/27 · `tsc`/`vite build` · 번들 설치·기동·핵심 흐름·복원·초기화 45검사 · 프로세스 재기동 증빙 |
| **BUILT 이나 미실행** | Windows x64 Portable 패키지 **R2용으로 빌드하지 않음**(R1.0/R1.1 Portable만 존재) → **Gate D 또는 UAT 범위** |
| **미실행 (범위 밖)** | 다중 프로세스 동시 쓰기(WAL 설계만, 실측 없음) · 대용량(부품 1,000/실적 100,000) 성능 · 모바일 실기기·스크린리더 · 번들 내부 headless UI 상호작용(정적 서빙은 확인, 화면 조작은 통합 트리에서 실측) |

## 9. 판정 요청

1. **Gate C 진입 여부**: 위 실측으로 Gate B 종료를 선언하고 Gate C(초설이 단독 QA)로 넘길지.
2. **Windows x64 Portable**: Gate D 산출물로 빌드할지, UAT 범위로 넘길지(현재 R2용 Windows 패키지는 없습니다).
3. **Gate A 문서 2건 현행화 승인**: `ACCEPTANCE_MAPPING.md` AC-05/AC-09 상태 표기와 `DATA_ISOLATION_AND_MOCK_PLAN.md`
   §1 데이터 파일 행을 Gate B 실측으로 바꾼 것(동결 산출물 수정에 해당하는지 확인 부탁드립니다).
4. **PRICING_POLICY §6-3 잔여 판단**: 합성 부품의 유사 사양 대체(0.25)를 실DB 전환 후에도 `sample` 표기로 유지할지,
   기능 자체를 끌지 — 현재는 `origin=sample` 부품에서만 동작합니다.

## Evidence

- 후보 브랜치/ SHA: `feat/r2-b01-cost-intelligence@36d9bf2541fe787e0d2aa6cc4c1a1abe54a84f01` (원격 푸시 완료, 이 문서의 `beta` 커밋과 별개)
- 코드·문서: `r2/backend/{storage,mock,service,api,core}/`, `r2/frontend/src/`, `scripts/r2/`, `r2/docs/`
- 테스트: `tests/r2/` 140건 · 스모크 증거 `r2/docs/evidence/smoke-ui.json`·`smoke-ui-gate-b.json`·`smoke-ui-gate-a-regression-after-gate-b.json`
- 재시작 증빙: `r2/docs/evidence/storage_restart_check.py` → `r2/docs/evidence/storage-restart-evidence.json` (`all_identical: true`)
- 번들: `var/r2/dist/adop0003-r2-b01-36d9bf2-linux-x86_64-py312.tar.gz`, 검증 요약 `var/r2/evidence/verify/verify-summary.json`
- 상세 문서: `r2/docs/STORAGE_PERSISTENCE.md`, `r2/docs/PRICING_POLICY.md`, `r2/docs/GATE_B_WO_0003_REPORT.md`, `r2/docs/OFFLINE_DEMO_BUNDLE.md`, `r2/docs/ACCEPTANCE_MAPPING.md`
