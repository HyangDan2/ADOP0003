# WO-0004 완료 보고 — Interactive Workbench & Visualization (Subagent D)

- 저장소/브랜치: `HyangDan2/ADOP0003` · `feat/wo-0004-workbench` (base `beta@206c136`)
- 계약: R1.0 (OpenAPI 3.1.0, 45 paths / 57 operations) — 계약 파일·`beta` 무변경
- 작성자: HD2 <chunxiang2022@gmail.com>
- 상태: **구현·테스트·프로덕션 빌드·실백엔드(mock 엔진) UI 플로우 검증 완료**
  - 통합 E2E(Gate B)·실엔진 수치 정합성·PO UAT는 이 서브에이전트 범위 밖이며 **NOT RUN**입니다.

## 1. 산출물

| 산출물 | 위치 |
| --- | --- |
| Workbench 소스 (7개 화면 + 컴포넌트/차트/API 클라이언트) | `frontend/src/` |
| Typed API Client (전 operation) | `frontend/src/api/client.ts`, `wire.ts`, `loaders.ts` |
| 화면·훅 매핑표 (57 operations) | `frontend/docs/WO-0004-MAPPING.md` |
| 기술 문서 | `frontend/docs/WO-0004-TECHNICAL.md` |
| 샘플 프로젝트 + 8단계 튜토리얼 | `frontend/src/lib/sampleProject.ts`, `src/app/Tutorial.tsx` |
| 테스트 (8 파일 / 66건) | `frontend/tests/` |
| 데스크톱·모바일 스크린샷 | `frontend/docs/screenshots/` |

## 2. 화면 구현 상태

| WO | 화면 | 구현 |
| --- | --- | --- |
| U01 | Overview Dashboard | 전체/사용/제외 조합, 실측 확보 조합·미측정 조합, **실측 확보율과 예측 확보율 분리 카드**, 운영 모델·MAE/RMSE/R²·응답별 지표, 최근 데이터/모델 갱신, 검증 상태·이슈, 인자·응답 요약 |
| U02 | Factor Manager | 인자·응답 CRUD, 범주형 수준/연속형 범위·이산값, 단위, 후보 수 미리보기(엔진 규칙과 동일), 대규모 경고, 제외 규칙 저장·일괄 적용, 조합 생성(전략/상한/시드) |
| U03 | Combination Worksheet | 스프레드시트 그리드, 실측/예측 분리 열, 셀 편집(ACTUAL만), 다중 선택·Shift 범위, 정렬/필터/검색, 방향키·Enter·Tab, 복사(Ctrl/Cmd+C)·TSV 붙여넣기, CSV/XLSX 가져오기(dry-run)·내보내기, 페이지네이션, 검증 이슈 행 표시 |
| U04 | Model Studio | 응답 선택, `ols`/`ridge`/`lasso`만, 1차 기본·2차 선택, 교호작용 독립 토글, 학습, 계수 표, 재평가, 모델 비교, 1차·2차 학습·비교, 실측vs예측 Scatter, Residual plot·분포, 인자 효과/특성 중요도, 데이터 부족·무효 모델 설명 |
| U05 | Adaptive Update | 신규 실측 등록, 갱신 요청, 후보 학습, 실제 Job 진행/단계 폴링, 후보 vs 운영 비교, Weight Delta, 성능 변화, 영향 조합 계산, 승격 게이트 체크리스트, 승인(VALIDATED 선행)/반려/롤백, 정책(로컬 저장 명시) |
| U06 | Impact Analysis | 두 모델 배치 예측, 배합별 Before/After/Δ, 최대·평균 변화, 실측 오차 개선/악화(임계값), 2축 Heatmap+인자 필터, 변화 분포, 상위 조합, 상세 표, CSV/XLSX |
| U07 | History & Settings | 스냅샷 생성·dry-run·복원, 모델 이력·상세·승격 결정·아티팩트 내보내기, Weight Evolution, 업데이트 단계·실패 사유, 프로젝트 생성·이름·보관·삭제, 테마/밀도, 계약 진단 |
| U08 | Sample Project & Tutorial | 첫 실행 온보딩, 합성 샘플 프로젝트(별도 `prj_`, 36 배합·56 실측·8 미측정), 8단계 튜토리얼·진행 저장 |

## 3. 검증 증빙

### 3.1 계약·클라이언트

```
$ python3 -m pytest tests/contracts           # 153 passed in 5.22s (계약 suite 영향 없음 확인)
$ cd frontend && npm run test
 ✓ tests/worksheet.test.ts (10)
 ✓ tests/guards.test.ts (8)
 ✓ tests/components.test.tsx (14)
 ✓ tests/delimited.test.ts (7)
 ✓ tests/contract.test.ts (7)
 ✓ tests/format.test.ts (6)
 ✓ tests/xlsx.test.ts (5)
 ✓ tests/client.test.ts (9)
 Test Files  8 passed (8)
      Tests  66 passed (66)
```

`guards.test.ts`가 OpenAPI 45개 path 전부에 대응하는 클라이언트 호출이 있는지, 외부 origin·fixture
분기가 없는지, 7개 섹션이 마운트되는지 검사합니다. `contract.test.ts`(enum 동등성, 57 operations,
외부 리소스 금지)는 그대로 통과합니다.

### 3.2 프로덕션 빌드

```
$ cd frontend && npm run build
> tsc --noEmit && vite build
dist/index.html                   0.71 kB │ gzip:   0.43 kB
dist/assets/index-*.css          28.10 kB │ gzip:   5.89 kB
dist/assets/index-*.js          418.48 kB │ gzip: 125.05 kB
✓ built in 917ms
```

### 3.3 실백엔드 연동 UI 플로우 (Playwright, `uvicorn backend.api.main:create_app`)

`http://127.0.0.1:5175`에서 실제 API로 수행한 결과:

| 단계 | 결과 |
| --- | --- |
| 개요 통계 | 전체 24 · 사용 23/제외 1 · 실측 확보 21 · 미측정 2 · 실측 확보율 91.3%(147/161) · 예측 0%(0/161) · 미입력 14 |
| 워크시트 셀 편집 | 점도 셀 1,234.5 입력 → `measurements.create` → 토스트 "점도 등록 · 1,234.5" → 셀 갱신 |
| 미측정 예측 | 23개 배합 / 13개 빈 셀 → `predict/batch` + `measurements/bulk` → "PREDICTED 13셀 저장 · 도메인 밖 0 · 제약 위반 0" |
| 모델 학습 | 레지스트리 2 → 3행, "v3 후보 모델을 학습했습니다" |
| 재평가 | `models.evaluate` → "도메인 밖 비율 0% · 제약 위반 비율 0%" |
| 적응 갱신 | 요청 → 후보 학습 → Job `SUCCEEDED`, 단계 타임라인 표시 |
| 영향 분석 | 두 모델 배치 예측 23개 배합 계산, 변화 없음(|Δ|≤1e-9) 안내·Heatmap 표시 |
| 스냅샷 | 생성 3 → 4행 |
| 내보내기 | `AMRE_합성_배합_데이터_2026-12-13.csv` 다운로드 (6,522 bytes) |
| 가져오기 | 내려받은 CSV를 그대로 업로드·dry-run → "검증 결과 · 배합 23 · 측정 …" (데이터 미저장) |
| 샘플 프로젝트 | 프로젝트 2개(기존 + `샘플 프로젝트 (합성 데이터)`), 워크시트 36행 |
| 콘솔 | page error/console error 0건 |

재현 스크립트는 저장소 밖 작업 환경에 있습니다(아래 §7 참조). 수동 재현: 백엔드 실행 후
`cd frontend && npm run dev`.

### 3.4 레이아웃 검증

- 데스크톱 1440×950, 모바일 390×844 스크린샷을 `frontend/docs/screenshots/`에 첨부했습니다.
- 모바일: 상단 프로젝트 전환·테마·튜토리얼, 가로 스크롤 레일, 2열 지표 카드, 워크시트 가로 스크롤 확인.

## 4. 계약 준수 요약

- `src/api/types.ts` **무변경**(동결 미러). 확장 DTO·엔티티 필드는 `src/api/wire.ts`에만 추가.
- 알고리즘 선택지는 `ols`/`ridge`/`lasso`뿐이며 다른 값은 UI에서 만들 수 없습니다.
- 다항 차수(기본 1, 선택 2)와 `include_interactions`는 알고리즘이 아닌 독립 입력 옵션으로 구현했습니다.
- ACTUAL/PREDICTED/MISSING은 텍스트+기호+색으로 동시에 구분되고, 실측/예측 열이 분리됩니다.
- 예측 실행은 `{items:[{combination_id}]}` 계약을 사용하며(초기 `combination_ids` 오류를 테스트로 고정),
  생성된 값은 PREDICTED로만 저장됩니다.

## 5. 알려진 제한 / 인계 사항

1. **mock 엔진 한계**: `degree_comparison`이 `null`이므로 화면은 "엔진 기록 없음"을 명시하고 두 모델의
   API 지표만 비교합니다. Gate B 통합 엔진이 기록을 채우면 그대로 표시됩니다(코드 변경 불필요).
2. **자동 갱신 정책·제외 규칙**은 저장 엔드포인트가 없어 브라우저 로컬에 저장됩니다. 화면에 명시했고,
   규칙 적용은 `combinations_bulk_update`로 실제 상태를 바꿉니다.
3. **화면 미사용 operation 10개**(`projects_get`, `combinations_get/update/delete`, `measurements_delete`,
   `models_get`, `models_predict`, `models_deserialize`, `predictions_get/validate`, `snapshots_get`)
   는 타입 클라이언트에만 존재합니다. 매핑표에 표시했습니다.
4. 워크시트/개요는 2,000 배합·5,000 측정 로딩 상한, 영향 분석 표는 200행 표시 상한(전체는 export)입니다.
5. Playwright E2E 테스트는 **저장소에 추가하지 않았습니다**. WO 산출물에는 포함되어 있으나, 실행에
   브라우저 바이너리·프록시 환경이 필요해 이번에는 검증 스크립트로 수행했습니다. CI 반입 시
   `@playwright/test` 도입과 `webServer` 설정이 필요합니다(별도 WO 권장).
6. 실엔진(WO-0001~0003) 통합 후 수치 정합성(E2E §7)과 폐쇄망 실행 패키지 검증은 Pickle 통합 단계 몫입니다.

## 6. 변경 파일

추가:
```
frontend/src/api/wire.ts, loaders.ts
frontend/src/app/{ProjectContext.tsx,UiContext.tsx,nav.ts,Onboarding.tsx,Tutorial.tsx}
frontend/src/components/{ui.tsx,charts.tsx,feedback.tsx}
frontend/src/lib/{format.ts,delimited.ts,xlsx.ts,files.ts,provenance.ts,worksheet.ts,settings.ts,sampleProject.ts}
frontend/src/screens/{FactorManagerScreen,WorksheetScreen,ModelStudioScreen,ImpactScreen,HistoryScreen}.tsx
frontend/tests/{client,worksheet,format,delimited,xlsx,components,guards}.test.*
frontend/docs/{WO-0004-MAPPING.md,WO-0004-TECHNICAL.md,WO-0004-COMPLETION.md,screenshots/*}
```
수정:
```
frontend/src/App.tsx, src/api/client.ts, src/screens/{Overview,Adaptive}Screen.tsx,
src/styles/{app.css,tokens.css}, vite.config.ts, package.json, package-lock.json, index.html, .env.example
```
삭제(대체):
```
frontend/src/api/fixtures.ts, src/screens/{DataScreen,RegressionScreen}.tsx,
src/hooks/useAsync.ts, scripts/sync-fixtures.mjs, public/fixtures/*
```
삭제 사유: 최종 제품에서 mock/fixture 실행 경로를 남기지 않기 위함이며, 같은 기능은 실제 API 화면으로
대체했습니다. `samples/mock_fixtures`(계약 픽스처)는 그대로 유지됩니다.

## 7. 재현 방법

```bash
# 백엔드 (mock 엔진)
uvicorn backend.api.main:create_app --factory --host 127.0.0.1 --port 8000
# 프론트엔드
cd frontend && npm ci && npm run dev   # http://127.0.0.1:5175
npm run test && npm run build
```
