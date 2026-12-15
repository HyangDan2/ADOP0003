# A6 — Acceptance mapping AC-01 ~ AC-15 (R2 B0.1 Gate A)

- Gate A의 인수 조건 매핑입니다. **Gate A에서 실제로 실행한 것**과 **Gate C에서 실행할 것**을 분리해 표기합니다.
- 상태 표기: `VERIFIED(A)` = Gate A 참조 구현에서 실측 통과 · `CONTRACT` = 계약/설계로 확정(Gate B/C에서 실측) · `NOT RUN` = 미실행
- 실행 증거: `python3 -m pytest tests/r2 -q` → **42 passed** (계약 21 · 참조 API 21), `scripts/r2/smoke_ui.py` → **17/17 PASS**
- Gate B(WO-R2-B01-0003) 이후: `pytest tests/r2` **63 passed**(전송 21 포함), Gate A 스모크 **17/17 PASS**(회귀, `r2/docs/evidence/smoke-ui-gate-a-regression-after-gate-b.json`), Gate B 스모크 **27/27 PASS**(`r2/docs/evidence/smoke-ui-gate-b.json`). 상세: `r2/docs/GATE_B_WO_0003_REPORT.md`
- Gate B 통합(WO-R2-B01-0001~0004 병합 후, 2026-12-15): `pytest tests/r2` **140 passed**, Gate A 스모크 **17/17 PASS**(`r2/docs/evidence/smoke-ui.json`), Gate B 스모크 **27/27 PASS**(`r2/docs/evidence/smoke-ui-gate-b.json`), 재시작 증빙 `r2/docs/evidence/storage-restart-evidence.json`, Linux 오프라인 번들 `verify_offline_bundle.py` **45 PASS · 0 FAIL · 1 NOT RUN**(headless UI only, Gate D/C). 재시작 유지·원자적 복원·미결 정책 6건 집행이 통합 트리에서 실측되었습니다(§Gate A 미실측 항목 갱신).

| ID | 인수 조건 | Gate A 설계 요소 | 확인 근거 (실행) | Gate C 검증 방법 | 상태 |
|---|---|---|---|---|---|
| AC-01 | 최초 실행 즉시 샘플 대시보드 표시 | 내장 fixture(커밋) + `/dashboard` 단일 호출로 5 KPI·막대·도넛·추이·목록 | `test_dashboard_first_screen_needs_no_setup`, 스모크 #2–3 | 패키지 실행 후 5초 내 대시보드 렌더, 캡처 | **VERIFIED(A)** · Linux 번들 VERIFIED(B) · Windows 패키지 NOT RUN |
| AC-02 | 부품 100종 이상 관리 | `Part` 동적 사양 스키마, 목록 검색·분류·페이징 | dataset `parts=100`, `test_dataset_scale_meets_the_work_order_minimums` | 100종 로드·검색·수정, 목록 수 = DB 수 | **VERIFIED(A)** |
| AC-03 | 사양 입력에 따른 부품 가격 예측 | 확정가 우선 → 학습 예측 → 유사 사양 → 확인 필요 | `test_confirmed_price_lookup_is_exact`, `test_unseen_spec_is_estimated_not_invented`, 스모크 #11 | 미관측 조합 20건 예측 vs 실제 held-out 오차 | **VERIFIED(A)** (참조 모델) |
| AC-04 | 기존 가격 실적 업데이트 | 개정 체인(`revision_no`/`supersedes`), 이전 행 보존 | `test_registering_a_price_creates_a_revision_and_retrains` | 동일 사양 2회 입력 후 이력 2건·최신가 적용 | **VERIFIED(A)** |
| AC-05 | 신규 가격 입력 후 자동 학습·갱신 | 등록 즉시 해당 부품 재학습 → 영향 모델만 재계산 | 같은 테스트 + `test_registering_the_missing_price_completes_the_model` | 신규 1건 입력 후 모델 지표 변화·재계산 확인, 재시작 유지 | **VERIFIED(A)** · **VERIFIED(B): 재시작 유지** (`test_restart_reuses_the_stored_weights_instead_of_retraining`, `storage-restart-evidence.json`) |
| AC-06 | 공유 부품 사용 모델 자동 재계산 | `products_using(part)` → 영향 모델만, 동일 계산은 제외 | `test_shared_part_update_recalculates_only_related_models` (3개 모델 변동), 스모크 #4 | 공유 부품 1건 인상 후 2개 이상 모델 변동 | **VERIFIED(A)** |
| AC-07 | 관련 없는 모델 가격 불변 | 갱신 이벤트 `affected`에만 포함, 불변 모델은 `unchanged` | 같은 테스트(불변 모델 총액 동일) | 갱신 전/후 무관 모델 총액 동일 | **VERIFIED(A)** |
| AC-08 | BOM 변경 시 총재료비 즉시 재계산 | `PUT /products/{ref}/bom` → 라인 재계산 → 총액·스냅샷 | `test_bom_quantity_change_recalculates_total`, 스모크 #12 | 수량 2배 변경 시 총액 = 이전 + 해당 라인 | **VERIFIED(A)** |
| AC-09 | 가격 이력 및 이전 상태 복원 | `UpdateEvent` + `CostSnapshot`(전/후) + undo → `restore` | `test_restore_returns_the_previous_state_and_closes_the_update` | 복원 후 전액 일치 + **재시작 후에도 유지** | **VERIFIED(A)** · **VERIFIED(B): 재시작 후에도 이력·복원 유지** (`test_restore_after_restart_returns_the_previous_totals`, `test_restart_keeps_update_history_snapshots_and_restore_material`) |
| AC-10 | Excel 데이터 가져오기·내보내기 | CSV/XLSX 가져오기(열 자동 추론, dry-run), XLSX 내보내기(부품 단가·BOM) | `test_csv_import_dry_run_then_apply`, `test_xlsx_import_accepts_the_exported_workbook`, `test_exports_are_real_workbooks` · Gate B: `tests/r2/test_transfer.py` 21건(오류 행 번호·통화/단위 거부·CP949/탭·제목 행·**내보내기→가져오기 왕복 100행**), Gate B 스모크 #3–5 | 왕복(내보내기→가져오기) 무변경, 오류 행 보고 | **VERIFIED(A)** · Gate B UI 실측 |
| AC-11 | 통계 설정 없이 핵심 업무 완료 | 요청 DTO에 algorithm/CV/degree/learning rate 없음, 갱신 payload는 선택적 | `test_no_statistical_setting_is_required_anywhere`, `test_no_user_facing_algorithm_setting_in_dtos` | 신규 사용자 3조작 이내 완료(사용성 테스트) | **VERIFIED(A)** · 사용성 NOT RUN |
| AC-12 | 4개 최상위 메뉴 제한 | `meta.menus` 4개 + 화면 네비 4개, R1.x 관리 화면 제거 | `test_meta_exposes_exactly_four_menus`, 스모크 #1 | 화면 내 최상위 메뉴 4개 외 없음 | **VERIFIED(A)** |
| AC-13 | 대시보드 수치와 실제 데이터 일치 | 대시보드가 동일 계산 결과 projection | `test_dashboard_numbers_match_the_underlying_data` (막대=상세, 구성비 합=1, 분모 명시), 스모크 #2·7 | 화면 수치 ↔ API ↔ DB 3자 대조 | **VERIFIED(A)** |
| AC-14 | 데이터 부족 시 임의 가격 생성 방지 | 표본 6건 미만·범위 밖·비정상 예측 → `needs_review`(가격 null), 총액 null | `test_incomplete_model_has_no_total_until_evidence_exists`, `test_needs_review_quote_cannot_carry_a_price`, `test_incomplete_cost_must_not_present_a_total` | 근거 없는 사양 조회 시 가격 미표시 + 사유 표시 | **VERIFIED(A)** |
| AC-15 | 폐쇄망 패키지 실행 검증 | R-07 도구 재사용 계획(핀 SHA `4a3843a`/`c142568`), R2 전용 데이터 경로 | — | Windows x64 Portable ZIP 해제→실행→기동→핵심 흐름, 외부 연결 0 | **NOT RUN** (Windows x64 Portable — Gate D 또는 UAT). Linux x86_64 폐쇄망 번들은 **VERIFIED(B)** |

## Gate A에서 실측하지 않은 것 (요약)

| 항목 | 사유 | 시점 |
|---|---|---|
| AC-15 Windows 패키지·폐쇄망 실기기 | Gate A 범위 아님(패키징은 Gate D), 빌드 환경에 Windows 런타임 없음 | Gate D |
| ~~재시작 후 상태 유지 (AC-05·AC-09 일부)~~ | ~~참조 서비스가 메모리 상태~~ → **Gate B(WO-R2-B01-0001)에서 SQLite 영속화로 실측 완료** | 완료 |
| 대용량(부품 1,000·실적 100,000) 성능 | Gate A 데이터 규모(100/1,224) 밖 | Gate C |
| 다중 사용자 동시 편집 | 단일 프로세스 전제 | Gate C |
| 모바일 실기기·스크린리더 | 브라우저 자동화만 수행 | Gate D |

## Gate C 사전 검증 체크리스트 (초설이 인수용, 요약)

1. 후보 패키지에서 AC-01~14를 **동일 항목·동일 데이터**로 재실행하고, 화면 캡처·API 로그·DB 덤프를 함께 보관.
2. AC-06/07은 **공유 부품 1건**으로 전/후 모델 총액을 대조(변동 모델만 변동).
3. AC-09는 복원 후 프로세스를 재기동해 금액·이력이 유지되는지 확인.
4. AC-14는 근거 부족 사양 3건(표본 부족·범위 밖·외화)에서 총액이 비어 있는지 확인.
5. AC-15는 오프라인 장비에서 ① 설치 ② 기동 ③ 핵심 흐름 ④ 외부 연결 0건을 각각 기록.
