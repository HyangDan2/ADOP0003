# WO-R11-0004 — Workbench & Distribution 완료 보고

- 오더: `ADOP0003-CO-0003` §2 (WO-R11-0004), Gate A PASS 이후
- Worktree: `work/ADOP0003-wt-0004` · branch `feat/wo-r11-0004-workbench`
- Anchor: Gate A SHA `35cb481` (R1.1 가산 계약 · 수치 기준 · 워크로드 기준선)
- 범위 파일: `frontend/**`, `scripts/build_rc_package.py`, `scripts/offline_server.py`,
  `scripts/rc/**`, `samples/tutorials/**`
- 손대지 않은 것: `frontend/src/api/types.ts` · `wire.ts`(Gate A 동결, 소비만),
  `backend/**`, `samples/mock_fixtures/**`, `docs/**`, `release/**`

## 1. 한눈에

| 항목 | 결과 |
| --- | --- |
| 가상화 워크시트 | 10,000행에서 DOM 행 **29~36개**만 렌더, 스크롤·키보드 즉시 반응 |
| 수치 진단·불확실성 | PI/CI 분리 표시, VIF·조건수·잔차·이상치, 제약 위반 표시, `huber` 선택 |
| Adaptive 2.0 UI | 6개 전략 비교표(실제 작업 기록), 멱등 키, 진행률·복구 안내, 가중치 변화 |
| 보고서 내보내기 | 모델/평가/진단/예측 → HTML·JSON·CSV, 외부 요청 0 |
| 샘플·튜토리얼 | 합성 샘플에 합계 100 제약 그룹 추가, R1.1 8단계 트랙(정본 JSON과 테스트로 동기화) |
| 패키징 | `R1.1-rc` 라벨, `BUILD_TARGETS.md`로 대상별 상태 표기, Linux 빌드·기동 검증 |
| 프론트 테스트 | **129 passed** (기존 66 + 신규 63), 16 files |
| 프론트 빌드 | `tsc --noEmit` + `vite build` **PASS** |
| 브라우저 실사용 | 10k 워크시트 · 모델 스튜디오 · 적응 갱신 콘솔/페이지 오류 0 |

## 2. 워크시트 가상화

- `src/lib/virtualize.ts` — DOM 측정 없는 순수 계산. `computeWindow()`가
  `{start, end, topPad, bottomPad, totalHeight}`를 돌려주므로 같은 스크롤 위치에서 항상 같은
  창이 나온다(테스트 재현 가능).
- `src/components/worksheetGrid.tsx` — 헤더 2단(그룹/실측·예측)·상태 열·인라인 편집·방향키/Tab/
  Enter·복사/붙여넣기(TSV, 따옴표 파서 재사용)·Shift 범위 선택을 한 컴포넌트로 옮기고, 위/아래
  스페이서 행으로 스크롤바 길이를 실제 행 수와 맞췄다.
- 표시 방식은 **가상 스크롤 / 페이지** 두 가지. 필터 결과가 200행을 넘으면 가상 스크롤을 기본으로
  켠다. CSV/XLSX/JSON 가져오기·내보내기 경로는 R1.0 그대로(서버 `dataset_import`/`dataset_export`).
- 로딩 상한 상향: 배합 20,000 / 측정 60,000(기존 2,000 / 5,000). 10k 프로젝트에서 조합 20페이지를
  순차로 읽고, 검증 API는 그 뒤에 따로 호출한다. 검증이 실패해도 워크시트는 열리고 "검증 미응답"
  상태로 남는다(아래 §7 참조).

실측(브라우저, 10,000 조합 합성 프로젝트):

| 측정 | 값 |
| --- | --- |
| 워크시트 준비 | 3.2 s (조합 10,000 + 측정 500 로드 후 첫 렌더) |
| `aria-rowcount` | 10,000 |
| DOM 행 수 | 29 (초기) / 35 (75% 스크롤) |
| 스크롤 반응 | 181 ms에 새 창 렌더 |
| 방향키 10회 | 50 ms |
| 페이지 모드 | 50행 · 1/200 페이지 · 2페이지 이동 정상 |

## 3. 수치 진단과 불확실성

`src/lib/diagnostics.ts`는 엔진이 준 것만 읽는다. `training_diagnostics`는 계약상 자유 형식이므로
VIF(맵/배열 두 형태), 조건수, 잔차 요약, 이상치, 경고, 그리고 **해석하지 않은 키까지 그대로**
노출한다. 값이 없으면 `미제공`이며 0으로 채우지 않는다.

- VIF 5·10 기준은 **표시용 관례**임을 화면에 명시했다(엔진 판정 아님).
- PI(새 관측)/CI(평균응답)는 항상 별도 열과 별도 문구로 표시하고, 한쪽이 없으면 그 사실을 쓴다.
  CI를 PI로 대신하지 않는다.
- `interval_coverage`가 90~98%(Gate A §6.13) 밖이면 "통계적 유효성 미확인", 없으면 "커버리지 미제공".
- 선택 지표 `adjusted_r2_macro`·`constraint_violation_rate`·`interval_coverage`를 모델 상세에 추가.
- `huber`를 알고리즘 선택지에 추가(`src/lib/algorithms.ts`). 이 트리의 엔진은 아직 huber를 실행하지
  않으므로 서버가 422로 명시 거절하고, UI는 그 메시지를 그대로 보여준다(조용한 OLS 대체 없음).

## 4. Adaptive 2.0 UI

- 전략 선택지 6종(`full_retrain`·`rls`·`forgetting_sgd`·`windowed`·`incremental`·`challenger`)과
  전략별 파라미터(`forgetting_factor`·`window_size`·`learning_rate`) 입력.
- **전략 비교표**: `summarizeStrategyRuns()`가 실제 `UpdateJob` 기록만으로 시도/성공/실패/최근
  소요/판정을 만든다. 실행하지 않은 전략은 "기록 없음", 실행할 수 없는 전략은 서버 거절 문구를
  행에 남긴다(`요청 거절 · …`). 실행은 후보 모델만 만들고 자동 승격하지 않는다.
- **멱등 키**: 요청 폼에서 확인·재발급, 작업 패널에 기록 값 표시(엔진이 기록하지 않으면
  "작업 기록 없음 · 요청 값 …"으로 구분).
- **복구 안내**: 작업이 FAILED일 때 같은 키 재요청은 기존 작업이 반환된다는 점과 새 키 발급/기준선
  전략 사용을 안내. 진행률·단계는 서버 레코드에서 재조회한다(화면 애니메이션으로 위조하지 않음).
- 계수 이력: 이력 화면 모델 표에 `update_strategy` 열, Weight Evolution 라벨에 전략 병기.

실측(브라우저):

| 시나리오 | 결과 |
| --- | --- |
| `rls` 실행 | 요청 즉시 422 `update strategy 'rls' is not supported in R1.0 …` → 표에 거절 사유 기록 |
| `full_retrain` 실행 | job 생성 → 후보 학습 SUCCEEDED 0.37 s, 표가 `성공 1회 · 검증된 전략`으로 갱신 |
| 렌더 오류 | 0건 (전략 실행 후에도 6행 유지) |

## 5. 보고서 내보내기

`src/lib/reports.ts`:

- 종류: 모델(`model_report`) · 평가(`evaluation_report`) · 진단(`diagnostics_report`) ·
  예측(`prediction_report`).
- 형식: JSON(번들 그대로), CSV(섹션 헤더 + 표), HTML(인라인 CSS 단일 파일, 스크립트/링크/원격
  참조 0). 값이 없으면 `미제공`/`없음`으로 적고 0으로 채우지 않는다.
- 리포트는 API 응답을 옮겨 적기만 한다(화면에서 계수·구간을 재계산하지 않음). 같은 데이터로
  HTML/CSV/JSON이 같은 수치를 담는지 테스트로 고정했다.
- 브라우저 스모크에서 `model_report_…html` 실제 다운로드 확인.

## 6. 샘플 · 튜토리얼

- `samples/tutorials/r11_tutorial.json` — R1.1 8단계(제약 그룹 → huber → PI/CI → 진단 → 전략 비교
  → 멱등·복구 → 보고서 → 롤백) 정본. `frontend/src/lib/tutorials.ts`가 같은 단계를 들고 있고
  `tests/tutorials.test.ts`가 key·title·section·action·detail을 **문자 단위로 대조**한다.
- 튜토리얼 패널에 "기본 8단계 / R1.1 추가 8단계" 전환 추가(기존 U08 8단계는 그대로).
- 샘플 프로젝트에 합계 100 제약 그룹(용제 A/B)을 추가해 제약 표시를 실제 데이터로 볼 수 있게 했다.
  B = 100 − A(소수 2자리)로 합이 정확히 100이므로 검증 오류가 생기지 않는다.

## 7. 패키징·배포 도구

`scripts/build_rc_package.py`

- `--release-label`(기본 `R1.1-rc`) · `--platform-tag` · `--smoke-evidence` 추가. 패키지 이름과
  `RC_INFO.json`에 릴리스 라벨, 계약 버전/리비전(`backend/core/contracts/version.py`에서 읽음),
  업그레이드 단방향 정책을 기록.
- **대상 상태 보고**: `BUILD_TARGETS.md`를 패키지에 넣고 `RC_INFO.targets`에
  `linux-x86_64-py312=BUILT`, `windows-x86_64=NOT RUN`, `macos-aarch64=NOT RUN`을 기록.
  교차 툴체인(wine/mingw/osxcross/docker/podman) 유무는 근거로만 적고, 존재해도 "검증됨"으로
  올리지 않는다. `--smoke-evidence`를 줘야 호스트 대상이 `BUILT + TESTED`가 된다.
- `release/package/*`(install.sh/start.sh/README-OFFLINE.md)는 **저장소에 커밋된 적이 없어**
  깨끗한 체크아웃에서 빌드가 실패했다. 저장소 사본이 있으면 그대로 쓰고, 없으면
  `scripts/rc/launchers.py`의 동등 런처를 생성하며 `RC_INFO.launchers`·MANIFEST에 출처를 남긴다.

`scripts/offline_server.py`: 릴리스 라벨·계약 버전/리비전·대상 상태를 기동 시 출력하고,
R1.1 데이터는 R1.0 바이너리가 거부하는 **업그레이드 단방향**임을 명시.

`scripts/rc/`: `report_info.py`(패키지가 선언한 릴리스/대상 상태 출력), `verify_offline.sh`가 이를
로그에 남기고 "이 실행은 이 호스트만 검증했다"를 요약에 적는다. `rc_ui_check.py`에
`--browser-executable` 옵션과 R1.1 화면 검사 8건(가상 그리드·행 수 일치·창 밖 행 미렌더·모드 전환·
huber·PI/CI 패널·진단 패널·보고서 버튼·6전략 표·멱등 키)을 추가.

## 8. 검증 결과

| 항목 | 명령/방법 | 결과 |
| --- | --- | --- |
| 프론트 테스트 | `npm run test` | **16 files / 129 tests passed** (기존 66 + 신규 63) |
| 프론트 빌드 | `npm run build` (`tsc --noEmit` + vite) | PASS (464 kB js / 29 kB css) |
| 10k 워크시트 | 실제 API + 헤드리스 브라우저 | 29행 렌더, 스크롤 181 ms, 키보드 50 ms, 오류 0 |
| 모델 스튜디오 | 실제 API | huber 옵션·PI/CI 표·진단 패널·보고서 다운로드 확인 |
| 적응 갱신 | 실제 API | rls 422 기록, full_retrain SUCCEEDED 0.37 s, 6전략 표 |
| RC 스모크 | `rc_smoke.py --phase full` | **17 checks passed** |
| RC UI 검사 | `rc_ui_check.py` | **27 checks passed** (외부 요청 0, 콘솔/페이지 오류 0) |
| 패키지 빌드 | `build_rc_package.py --release-label R1.1-rc` | 성공, `BUILD_TARGETS.md`·RC_INFO 확인 |
| 패키지 기동 | 패키지 `start.sh` → `/api/v1/health` | 200, UI(`web/`) 제공 확인 |

## 9. NOT RUN (PASS로 올리지 않음)

- **Windows x86_64 / macOS arm64 네이티브 패키지**: 이 컨테이너에 승인된 빌드·실행 환경이 없다.
  교차 툴체인도 없다. `BUILD_TARGETS.md`에 `NOT RUN`으로 기록했다.
- **패키지 내부 Playwright E2E**: 패키지에는 브라우저가 없고, 이번 실행은 워크스페이스의
  Chromium으로 UI를 검증했다. Gate D의 패키지 설치 후 브라우저 스모크는 `verify_offline.sh` 절차로
  수행해야 한다(이번 범위에서는 미실행).
- **실제 휠 설치**: 오프라인 wheel 번들이 이 환경에 없어 `install.sh`의 pip 단계는 실행하지
  못했다. 런처·기동·UI 제공 경로는 검증했고, wheel 설치는 Gate D 소관으로 남긴다.
- **huber 실제 적합 / RLS·forgetting SGD 실행 / 구간 커버리지 실측**: 엔진 스트림(0001·0002)
  산출물이 이 트리에 없어 UI는 "미제공/명시 거절"로만 표시한다.

## 10. 남긴 판단

1. **가상 스크롤 기본값**: 200행 초과 시 자동으로 켠다. 페이지 모드를 없애지 않았다 — R1.0 워크시트
   동작을 그대로 원하는 사용자를 위해 토글로 남겼다.
2. **VIF 5/10**: 계약이 진단 키 이름을 정하지 않으므로 표시 기준을 화면에 명시하고 판정은 리뷰어에게
   남겼다. 계약 개정 없이 바꿀 수 있는 UI 상수다.
3. **전략 실행 버튼**: 사용자가 누를 때만 작업을 만든다. 자동으로 6개를 돌려 프로젝트에 후보를
   쌓지 않는다. 실행 결과는 모두 서버 기록에서 읽는다.
4. **검증 API 분리 호출**: 10k 프로젝트에서 조합·측정 로딩과 검증을 동시에 던지면 작은 호스트의
   스레드 한도에 걸려 500이 났다(실측). 순차 호출 + 검증 실패 허용으로 바꿨고, 그 사실을 화면에
   남긴다.
5. **런처 대체**: 저장소에 없는 `release/package/*`를 몰래 다른 동작으로 바꾸지 않기 위해, 출처를
   패키지 자기서술에 남기고 저장소 사본이 있으면 항상 그것을 쓴다.
