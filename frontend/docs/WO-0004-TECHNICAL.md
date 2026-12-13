# WO-0004 Frontend Technical Document — Manufacturing AX Workbench

- 제품: ADOP0003 AMRE (Adaptive Material Ratio Engine)
- 범위: WO-0004 Interactive Workbench & Visualization (U01~U08)
- 계약: R1.0 / OpenAPI 3.1.0 (`docs/architecture/API_SPEC.json`, 45 paths / 57 operations)
- 스택: React 19 + TypeScript 5.9 + Vite 7, 런타임 의존성은 `react`·`react-dom` 뿐
- 실행: `npm ci && npm run dev` (Vite proxy `/api` → 127.0.0.1:8000)

## 1. 구조

```
frontend/src/
  api/
    types.ts        # 계약 미러(동결). enum/엔티티 이름 변경 금지
    wire.ts         # DTO·확장 엔티티(ModelVersionFull 등) 추가 계층
    client.ts       # 45 path / 57 operation 타입 클라이언트, ApiError 매핑
    loaders.ts      # 페이지 전체 로딩(상한), 예측→PREDICTED 저장 워크플로
  app/
    ProjectContext  # 프로젝트 목록/상세, 전역 새로고침, useData 훅
    UiContext       # 테마·밀도(로컬 저장)
    nav.ts          # 7개 워크스페이스 섹션
    Onboarding.tsx  # 최초 실행: 샘플 프로젝트/빈 프로젝트
    Tutorial.tsx    # U08 8단계 워크스루
  components/
    ui.tsx          # Panel, Toolbar, Field, Select, Pill, ProvenanceBadge, Modal, Tabs, 상태 UI
    charts.tsx      # Scatter/Bar/Histogram/Heatmap/Line (자체 SVG)
    feedback.tsx    # Toast, Confirm(파괴적 작업 확인)
  lib/
    format.ts       # 숫자·비율·시각·델타 포맷(일관된 소수점/단위)
    worksheet.ts    # 워크시트 파생 모델(필터/정렬/요약/내보내기 행렬)
    provenance.ts   # ACTUAL/PREDICTED/MISSING 어휘
    delimited.ts    # CSV/TSV 파서(따옴표·개행 지원)
    xlsx.ts         # 의존성 없는 XLSX writer(ZIP stored + OOXML)
    sampleProject.ts# U08 합성 샘플 프로젝트(API로 생성)
    settings.ts     # 브라우저 로컬 설정(정책/규칙/테마/튜토리얼)
  screens/          # Overview, FactorManager, Worksheet, ModelStudio, Adaptive, Impact, History
  styles/           # tokens.css(라이트/다크), app.css(워크벤치 밀도)
tests/              # 계약, 클라이언트, 워크시트 모델, 포맷, 구분자, XLSX, 컴포넌트, 번들 가드
docs/               # 이 문서, 매핑표, 완료 보고
```

## 2. 데이터 흐름

1. `ProjectProvider`가 `meta_get`, `projects_list`를 읽고 선택 프로젝트의
   `projects_get_detail`(인자·응답·카운트)을 유지합니다.
2. 각 화면은 `useData(loader, deps)`로 자기 데이터를 읽고, 변경 후 `reload()`로 서버 상태를 다시 읽습니다.
   화면 간 변경(예: 모델 학습)은 해당 화면이 다시 마운트될 때 새로 읽습니다.
3. 모든 쓰기는 `api.*` → `/api/v1/...`로 나가며, 실패는 `ApiError(code, message, status, details)`로
   통일됩니다. 화면은 HTTP status가 아니라 `ErrorCode`로 분기합니다.
4. 파생 수치(확보율, 요약, 정렬)는 API 응답의 합산·비율일 뿐이며, 회귀계수·예측·승격 판단은
   프론트에서 다시 계산하지 않습니다.

## 3. 계약 준수

- `api/types.ts`는 동결 미러입니다. WO-0004는 이 파일의 enum/필드를 바꾸지 않고,
  `api/wire.ts`에 요청 DTO와 확장 필드(`ModelVersionFull.coefficients`, `promotion_decision`,
  `degree_comparison` 등)를 추가했습니다.
- 배치 예측은 계약대로 `{ items: [{ combination_id }] }`를 보냅니다(초기 구현에서 흔한
  `combination_ids` 오류를 테스트로 고정).
- 목록 응답은 `{items,total,limit,offset}`, 삭제는 204, 오류는 `ErrorResponse` 하나의 형태를 전제로 합니다.
- `tests/guards.test.ts`가 45개 path 전부에 대응하는 클라이언트 호출 문자열이 존재하는지 검사합니다.

## 4. Provenance 불변식

- ACTUAL / PREDICTED / MISSING은 색·문자·기호를 동시에 사용합니다(`● ACTUAL`, `◇ PREDICTED`, `— MISSING`).
  워크시트는 실측/예측을 항상 별도 열로 두고, 상태 열에는 행 요약(ACTUAL/PREDICTED/PARTIAL/MISSING)을 표시합니다.
- 셀 편집은 ACTUAL만 대상입니다. 기존 ACTUAL이 있으면 `PATCH`, 없으면 `POST`(value_type=ACTUAL)입니다.
- "미측정 예측"은 `models_batch_predict` 결과를 `measurements_bulk_create`로 PREDICTED 저장합니다.
  ACTUAL이 이미 있는 셀은 건너뛰며, PREDICTED를 ACTUAL로 승격하는 UI는 없습니다.
- 데이터 확보율은 실측(분자=ACTUAL 셀)과 예측(분자=PREDICTED 셀)을 별도 카드로 분리하고,
  분모(사용 배합 × 응답 수)를 함께 표기합니다.

## 5. 화면별 구현 메모

| 화면 | 구현 |
| --- | --- |
| 개요 U01 | 전체/부분 배합, 실측·예측·미입력 셀, 두 확보율 분리, 운영 모델·MAE/RMSE/R², 최근 데이터/모델 시각, 검증 이슈, 인자·응답 요약 |
| 인자·응답 U02 | 범주형 수준/연속형 범위·이산값 편집, 응답 제약 편집, 후보 수 미리보기(엔진과 동일 규칙), 대규모 경고, 제외 규칙(브라우저 저장) → 일괄 적용 |
| 워크시트 U03 | 동적 열, 셀 편집, 다중 선택(Shift 범위), 정렬/필터/검색, 방향키·Enter·Tab, Ctrl/Cmd+C, TSV 붙여넣기, CSV/XLSX 가져오기·내보내기, 페이지네이션, 이슈 표시 |
| 모델 스튜디오 U04 | 응답/알고리즘(ols·ridge·lasso)/차수(1·2)/교호작용 독립 토글, 학습, 계수 표, 재평가, 모델 비교, 1차·2차 학습·비교, 실측vs예측 산점도, 잔차 산점도·분포, 인자 효과/특성 중요도, 부족 데이터 설명 |
| 적응 갱신 U05 | 실측 등록, 갱신 요청, 후보 학습, 실제 UpdateJob 진행/단계(폴링), 후보 vs 운영 비교, Weight Delta, 성능 변화, 영향 조합 계산, 승격 게이트 체크리스트, 승인(자동 VALIDATED)/반려/롤백, 정책(로컬) |
| 영향 분석 U06 | 두 모델 배치 예측 → Before/After/Δ, 최대·평균 변화, 개선/악화(임계값), Heatmap(2축+필터), 분포, 상위 조합, 상세 표, CSV/XLSX |
| 이력·설정 U07 | 스냅샷 생성·dry-run/복원, 모델 이력·상세·아티팩트 내보내기, Weight Evolution, 작업 단계/실패 사유, 프로젝트 생성·이름·보관·삭제, 테마/밀도, 진단 |
| 튜토리얼 U08 | 8단계 내비게이션+진행 저장, 합성 샘플 프로젝트를 별도 프로젝트로 API 생성(36 배합·56 실측·8 미측정) |

## 6. 시각화

plotly.js는 동결 번들에 없고 폐쇄망 데스크톱 앱에 3MB 차트 런타임은 과합니다. WO-0004는
Scatter/Bar/Histogram/Heatmap/Line을 자체 SVG로 구현했습니다. 축 눈금은 nice tick, 값은
`format.ts`를 공유하며, 데이터가 없을 때는 빈 축 대신 이유를 표시합니다. 차트는 `role="img"`와
`aria-label`, 각 마크의 `<title>` 툴팁을 제공합니다.

## 7. 가져오기/내보내기

- 내보내기/가져오기 본문은 백엔드 `dataset_export`/`dataset_import`(base64)입니다. 파일 선택은
  브라우저에서 base64로 읽어 전송하고, 내보내기는 서버가 만든 파일명 그대로 저장합니다.
- 영향 분석 결과는 백엔드 데이터셋이 아니므로 CSV는 `lib/delimited.ts`, XLSX는 `lib/xlsx.ts`로
  클라이언트에서 생성합니다. XLSX는 stored ZIP + 최소 OOXML 파트(워크북·시트·스타일)로,
  Excel/LibreOffice에서 열리는 형식입니다.

## 8. 오프라인·보안

- 외부 CDN·폰트 서버·이미지 호스트를 쓰지 않습니다. 시스템 폰트 토큰만 사용하고 `@import`가 없습니다.
- `index.html` CSP는 `default-src 'self'`, `connect-src 'self' <로컬 API>`입니다.
- `tests/guards.test.ts`가 `src/` 전체에서 외부 origin(허용: OOXML/W3 XML namespace)과 fixture 분기를 금지합니다.
- 정적 빌드 결과물은 로컬 FastAPI가 같은 origin에서 서빙하는 구성을 전제로 합니다.

## 9. 테스트와 빌드

```
cd frontend
npm ci
npm run test     # 8 files / 66 tests
npm run build    # tsc --noEmit && vite build
```

테스트 묶음:

| 파일 | 검증 |
| --- | --- |
| `contract.test.ts` | enum ↔ OpenAPI 동등성, 57 operation, 외부 리소스 금지(기존 계약 테스트 유지) |
| `client.test.ts` | 경로/쿼리/헤더/본문, 에러 봉투 → ApiError, 204, batch `items` 계약, 예측→PREDICTED 워크플로 |
| `worksheet.test.ts` | provenance 분리, 필터/정렬/요약, 내보내기 행렬, Shift 범위 |
| `format.test.ts` | 숫자·비율·시각·델타 포맷 |
| `delimited.test.ts` | CSV/TSV 파서(따옴표·개행), 숫자 셀 검증, base64 |
| `xlsx.test.ts` | ZIP 시그니처, OOXML 파트, 숫자/문자 셀, XML 이스케이프, 시트명 절단 |
| `components.test.tsx` | ProvenanceBadge(문자+기호+톤), Stat/Empty/ErrorBox, Button busy, Tabs, 차트 마크/빈 상태 |
| `guards.test.ts` | 외부 origin 금지, fixture 제거, CSP/폰트, 45 path 클라이언트 커버리지, 7개 섹션 마운트 |

## 10. 알려진 제한

- 백엔드는 계약 검증용 mock 엔진입니다. `degree_comparison`은 mock에서 `null`이므로 화면은
  "엔진이 기록하지 않음"을 명시하고 두 모델의 API 지표만 비교합니다. 통합 엔진(Gate B)이 기록을 채웁니다.
- 자동 갱신 정책은 정책 저장 엔드포인트가 없어 브라우저 로컬에만 저장됩니다. 화면은 이를 명시하며
  서버 스케줄러처럼 보이게 하지 않습니다.
- 제외 규칙도 로컬 규칙이며, "일괄 적용" 시 `combinations_bulk_update`로 실제 배합 상태를 바꿉니다.
- 워크시트/개요는 한 번에 최대 2,000 배합·5,000 측정을 읽고, 초과 시 상한 도달을 알립니다.
  영향 분석 상세 표는 200행까지 표시하며 CSV/XLSX로 전체를 내보냅니다.
- `projects_get`, `combinations_get/update/delete`, `measurements_delete`, `models_get`, `models_predict`,
  `models_deserialize`, `predictions_get/validate`, `snapshots_get`은 화면에서 호출하지 않습니다.
  타입 클라이언트에는 계약 완전성을 위해 구현되어 있습니다(매핑표 참조).
