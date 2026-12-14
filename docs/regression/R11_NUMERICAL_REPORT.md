# WO-R11-0002 — Numerical Reliability (R1.1)

- Message-style report for the Acting PO (초설이) and the Lead Engineer; Gate B/C evidence source.
- Authority: `ADOP0003-CO-0003` §2 (WO-R11-0002), `PICKLE-R11-GATE-A-CONTRACT-DIFF` §6.3 (§6.1 #3,
  §6.3 #11–#15), `ADOP0003-R11-GATE-A-APPROVAL` (조건 §4).
- Branch / worktree: `feat/wo-r11-0002-numerical` · `work/ADOP0003-wt-0002` (anchor Gate A `35cb481`).
- Contract: **무변경**. `backend/core/contracts/**`·`CONTRACT_MANIFEST.json`·`API_SPEC.json`·
  `frontend/**`·`backend/modules/adaptive/**`·`backend/modules/data/**`·`backend/api/**` 를 건드리지 않았다.
- 데이터: 합성만 사용. LLM/API/CDN 의존 0, 트리 모델 0.

---

## 1. 한눈에

| 요구 | 결과 | 증거 |
| --- | --- | --- |
| 제약 예측 (`nonnegative`/`bounded`/`percentage_0_100`/`sum_100_group`) | 정책 4종(`report`·`proportional`·`bounded` + `bounds: clip`) 구현·기본값은 R1.0 그대로 | `test_r11_constraints.py` (28) |
| `sum_100_group` \|Σ−100\| ≤ 1e-6 (Gate A #11) | 실측 최대 편차 **2.8e-14** (난수 2,000건), 예측 경로 5개 입력점 전부 1e-6 이내 | 〃 |
| 경계 준수 (`bounded`/`percentage`/`nonnegative`) | 클리핑·투영 후 위반 **0건** | 〃 |
| 누락·0·무효 (Gate A #12) | 4가지 경우 모두 정의된 토큰/오류/위반 반환, 침묵 통과 0 | 〃 |
| `EvaluationMetrics.constraint_violation_rate`·`constraint_applied` | 계산·기록, 강제 시 0.0 / 미강제 시 >0 | 〃 |
| 예측구간(PI)·신뢰구간(CI) 구분 | PI = ŷ±t·s·√(1+h), CI = ŷ±t·s·√h → **항상 PI > CI** | `test_r11_uncertainty.py` (11) |
| 95% PI 표본외 커버리지 90~98% (Gate A #13) | **95.8%** (홀드아웃 210 예측) | 〃 |
| 누수 0 (Gate A #14) | 예측 경로가 데이터셋을 읽지 않음(소스 호출 0), 구간 상태는 학습행만 사용 | 〃 |
| VIF·조건수·잔차/이상치 진단·`adjusted_r2_macro`·`raw_terms` (Gate A #15, Gate B §6 b) | `training_diagnostics`/`ModelCoefficients.raw_terms`에 노출, 재현성 100% | `test_r11_diagnostics.py` (12) |
| `huber` 구현 + Gate A 422 제거 (Gate A #3) | IRLS 구현, 정상 구간 악화 **−0.3%**, 5% 오염 개선 **16.1%** | `test_r11_huber.py` (13) |
| 전체 테스트 | **681 passed** (계약 212 + 모듈 144 + 데이터/적응/통합/E2E), 실패 0 | §9 |
| 100k 측정 fit | **1.56 s** (CV5 2.84 s), peak RSS **268 MB** — Gate A 목표 30 s / 1,024 MB | §8 |

---

## 2. 제약 강제·투영 (`constraints.py`)

정책은 모델 하이퍼파라미터에 기록되어 예측이 그대로 재생됩니다(`hyperparameters["constraints"]`,
R1.0과 같은 예약 키). **기본값은 R1.0 동작 그대로**(`report`/`report`)라 기존 예측·지표가
한 값도 바뀌지 않습니다.

| 설정 | 값 | 동작 |
| --- | --- | --- |
| `sum_100_correction` | `report` (기본) | 값을 바꾸지 않고 위반만 보고 |
|  | `proportional` | 합을 100으로 비례 축소(비율 보존, R1.0 옵션) |
|  | `bounded` | 구성원별 `[min,max]`로 클리핑한 뒤 **경계 보존 심플렉스 투영**으로 정확히 100 |
| `bounds` | `report` (기본) | 경계만 보고 |
|  | `clip` | 각 응답을 자기 `[min, max]`로 클리핑 |

### 2.1 경계 보존 심플렉스 투영

값을 각자 경계로 클리핑한 뒤, 남은 거리 `100 − Σ` 를 **필요한 방향의 여유분(headroom)에
비례**해 나눠 주고, 부동소수 잔여분을 여유가 남은 구성원에 마지막으로 얹습니다.

- 결과는 모든 구성원 경계 안, 합은 기계 정밀도로 100 (`|Σ−100|` 난수 2,000건 최대 **2.8e-14**).
- `Σlow > 100` 또는 `Σhigh < 100` 처럼 **해가 존재하지 않으면 `None`** 을 돌려주고 호출부가
  `sum_100_infeasible` 토큰과 경고를 남깁니다(값을 지어내지 않음).
- 경계가 모두 무한대인 그룹은 차이를 균등 배분해 합 평면으로 옮깁니다.

### 2.2 처리 식별자(`constraint_applied`)

| 토큰 | 의미 |
| --- | --- |
| `sum_100_proportional` / `sum_100_bounded` | 그 구성원에 적용한 그룹 합 처리 |
| `nonnegative_clip` / `bounds_clip` / `percentage_clip` / `lower_clip` / `upper_clip` | 실제로 값이 바뀐 경계 클리핑 |
| `sum_100_zero_total` | 합이 0 이하라 비례 보정 불가(값 그대로, 위반 보고) |
| `sum_100_incomplete_group` | 그룹 구성원이 2개 미만이거나 일부만 예측 대상 |
| `sum_100_nonfinite` / `sum_100_infeasible` | 유한하지 않은 값 / 경계로 100 도달 불가 |

`constraint_applied`는 **값이 실제로 바뀐 경우에만** 경계 클리핑 토큰을, 그룹 처리는 정책이
`report`가 아닐 때 그룹 구성원 전부에 기록합니다(감사 추적).

### 2.3 경계·무효 입력 처리 (Gate A #12)

| 경우 | 처리 | 침묵 통과 |
| --- | --- | --- |
| 결측 인자 입력 | `VALIDATION_ERROR` (422) | 없음 |
| 비수치·미지 level | `VALIDATION_ERROR` / `OUT_OF_DOMAIN` | 없음 |
| 그룹 합 0 (비례 보정) | `sum_100_zero_total` + `ConstraintViolation` | 없음 |
| 그룹 구성원 일부만 요청 | `sum_100_incomplete_group` + 합 검사 생략(정의된 동작) | 없음 |
| 비유한 예측값 | 그룹은 `ConstraintViolation`("non-finite"), 클리핑은 건너뜀 + 경고 | 없음 |
| 경계로 100 불가 | `sum_100_infeasible` + 경고, 클리핑 값 유지 | 없음 |

### 2.4 평가 경로의 제약 인지

`fit_model`의 홀드아웃 채점과 `evaluate_model`은 **전달되는 값**(투영 후)으로 채점하고
`EvaluationMetrics.constraint_violation_rate`(0~1)를 채웁니다. 강제하지 않는 모델은
위반율이 그대로 드러납니다(예: `report` 모델 > 0, `bounded`+`clip` 모델 = 0).

---

## 3. 불확실성 정량화 (`uncertainty.py`)

### 3.1 PI와 CI는 다른 양

```
PI = ŷ ± t_{1-α/2, n-p} · s · sqrt(1 + h)      # 새 관측값
CI = ŷ ± t_{1-α/2, n-p} · s · sqrt(h)          # 평균응답
s  = sqrt(RSS / (n - p))                       # 잔차 표준오차(학습행 기준)
h  = x0ᵀ (XᵀX)⁻¹ x0   (절편 열 포함 증강 설계)   # 레버리지
```

- 절편은 설계행렬 밖(응답 중심화)에서 다뤄지므로 레버리지 계산에는 **1열을 붙인 증강 설계**를
  씁니다. 그래서 표본 중심에서 CI 반폭이 0이 아니라 `t·s/√n`이 됩니다(통계적으로 옳은 값).
- `sqrt(1+h) > sqrt(h)` 이므로 같은 `interval_level`(0.95)에서 **PI가 항상 더 넓습니다**.
  테스트가 모든 입력점에서 이 부등식과 폭 공식을 독립 재계산과 1e-9로 대조합니다.
- 산출 불가(잔차 자유도 < 1, 증거 없음)면 구간 필드는 `null` — 0으로 채우지 않습니다.

### 3.2 커버리지 (Gate A #13)

| 측정 | 값 |
| --- | --- |
| 설계 | 2인자(42×10=420 배합), σ=1.0, 50% 그룹 홀드아웃 |
| 예측 표본 | **210** (요구 n ≥ 200) |
| 명목 95% PI 실측 커버리지 | **95.8%** (90~98% 목표 내) |
| `EvaluationMetrics.interval_coverage` | 위 값과 동일, 홀드아웃 상세에도 응답별 기록 |

### 3.3 누수 0 (Gate A #14)

- 구간 상태(`s`, 자유도, t 분위수, Gram 역행렬)는 **계수 적합에 쓴 행 그대로**에서 만듭니다.
  홀드아웃 평가용 구간은 그 fold의 train-only 적합에서 따로 만듭니다.
- 테스트: 적합 후 `DatasetSource.load`를 폭파하도록 바꿔도 애드혹 예측이 구간을 그대로
  돌려줍니다(데이터셋 읽기 0회). 또한 `diagnostics.uncertainty.n_train` == 최종 적합 행 수,
  홀드아웃 `train_rows`는 그보다 작음을 확인합니다.

### 3.4 저장·재시작

| 위치 | 내용 | 이유 |
| --- | --- | --- |
| `ModelVersion.training_diagnostics.uncertainty` | level·n_train·응답별 σ·자유도·t | 와이어 크기(모델 1건 ~7 KB) |
| 아티팩트 `diagnostics.uncertainty` | 위 + **Gram 역행렬**(p ≤ 64일 때) | 정확한 레버리지 재현 |
| 프로세스 상태 | 동일 문서 | 적합 직후 예측은 항상 정확 경로 |

아티팩트 복원(`deserialize_model`) 후 예측 구간이 **비트 단위로 동일**함을 테스트로 고정했습니다.
Gram 역행렬이 없는 모델(증거 없이 복원)은 평균 레버리지 `p/n`으로 폴백하고
`leverage_policy: "mean"`으로 표시합니다 — 정확한 척하지 않습니다.

---

## 4. 수치 진단 (`diagnostics.py`)

### 4.1 모델 레코드에 노출하는 항목 (`ModelVersion.training_diagnostics`)

| 블록 | 내용 |
| --- | --- |
| `algorithm`, `hyperparameters`, `n_train`, `n_features`, `degree`, `include_interactions` | 재현 메타 |
| `multicollinearity` | **모든 설계 열의 VIF**, `vif_max`, `condition_number`, `rank`, `complete_collinearity`, 고VIF 열 목록 |
| `residuals[response_id]` | `sigma`, 자유도, 최대 \|studentized\|, 최대 Cook D, 최대 레버리지, 이상치/고레버리지/영향점 개수, **상위 이상치 10건**(`combination_id`·잔차·studentized·Cook D·레버리지·플래그) |
| `uncertainty` | §3.4 |
| `constraints` | 적용 정책 |
| `adjusted_r2_macro`, `raw_terms` | 조정 R² 거시 평균, raw term 개수·위치 |
| `notes` | 경고(수렴 실패, 다중공선성, 클리핑 생략 등) |

이상치 규칙은 데이터에 맞춰 조정하지 않고 문서화된 고정 기준입니다:
\|studentized\| > 3, h > 3p/n, Cook D > 4/n. 같은 입력 2회 적합에서 **같은 id 순서**로
재현됨을 테스트가 확인합니다(Gate A #15 재현성).

### 4.2 `raw_terms` — 원 스케일 계수

`β_raw = β_std / σ_col`, `절편_raw = 절편_std − Σ β_raw·μ_col` (표준화를 끄면 `terms`와 동일).
계약 테스트 `test_raw_terms_replay_the_standardised_model`과 같은 항등식을 엔진 산출물에
대해서도 1e-9로 고정했습니다. `std_error`도 같은 스케일로 변환해 함께 담습니다.

### 4.3 `adjusted_r2_macro`

`1 − (1 − r2)·(n_test − 1)/(n_test − p − 1)`의 응답 평균. 정의되지 않는 분할(작은 홀드아웃)은
`null`로 남깁니다(R1.0 모듈 문서의 한계와 동일).

---

## 5. `huber` 강건 회귀 (`algorithms.py`)

### 5.1 구현

- IRLS: `w_i = min(1, c/|r_i|)`, `c = ε·1.4826·MAD(r)` — 잔차 스케일을 매 반복 재추정하므로
  응답 단위에 무관합니다. 시작값은 OLS(결정적).
- `epsilon=1.345`(가우스 오차에서 점근효율 ~95%), `max_iter=200`, `tol=1e-8` 기본값.
- 수렴하지 않으면 **마지막 반복 결과 + 명시적 경고**("수렴하지 않았다"), 수렴으로 보고하지 않음.
- 표준오차는 가중 샌드위치 근사(`(XᵀWX)⁻¹XᵀW²X(XᵀWX)⁻¹·σ̂²`), `notes`에 근사임을 표기.
- 1 미만 가중치가 적용된 관측 수를 경고에 기록(다운웨이팅 가시화).
- `elastic_net`·`polynomial`·`random_forest`·`gradient_boosting`은 계속 **422**
  (`UNIMPLEMENTED_ALGORITHMS`는 비었고 가드 메커니즘은 유지 — 향후 계약 값이 추가되면 명시적 422).

### 5.2 Gate A #3 판정 (고정 시드, 5-fold 그룹 CV)

측정 프로토콜(테스트와 벤치마크가 동일):

- 설계: 4연속인자 + 제곱항 2개, 160 배합, σ = 1.0 잔차.
- 오염: **학습 행의 5%** 에 ±(0.6–1.0)·20σ 총오차(단위 실수·희석 오류급).
- 채점: 오염되지 않은 홀드아웃 배합의 실측값에 대한 RMSE(그룹 CV 5-fold).

| 조건 | OLS | huber | 판정 |
| --- | --- | --- | --- |
| 정상 데이터 | 1.0627 | 1.0598 | 악화 **−0.3%** ≤ 1% ✅ |
| 5% 오염 | 1.3150 | 1.1033 | 개선 **16.1%** ≥ 10% ✅ |

3개 고정 시드(17/3/29) 중앙값: 정상 악화 **−0.06%**, 오염 개선 **16.9%** —
`python3 -m backend.modules.regression.benchmark`의 `robust_comparison` 참조.

**한계(명시)**: 오염 크기에 민감합니다. 15σ에서는 개선이 8–11%로 기준선에 걸치고, 10σ 이하에서는
홀드아웃 잔차의 비가역 오차가 지표를 지배해 개선이 5% 안팎으로 줄어듭니다. 즉 `huber`는
"총오차가 잔차 σ의 15배 이상인 소수 오염"에서만 Gate A 기준을 만족하며, 그 이하에서는
OLS와 사실상 같습니다. 또한 Ridge/Lasso는 계수 수축만으로는 총오차에 강건하지 않아
오염 구간 개선이 1% 미만임을 테스트로 함께 고정했습니다.

---

## 6. 계약·기존 동작 보존

- 계약 파일 수정 0. `API_SPEC.json`·`CONTRACT_MANIFEST.json`·프론트 미러 수정 0.
- 신규 필드는 계약이 이미 정의한 옵셔널 필드만 사용: `PredictionRecord.prediction_interval_*`·
  `confidence_interval_*`·`interval_level`·`constraint_applied`, `ModelVersion.training_diagnostics`,
  `ModelCoefficients.raw_terms`, `EvaluationMetrics.adjusted_r2_macro`·`constraint_violation_rate`·
  `interval_coverage`.
- 무제약 기본 동작: OLS/Ridge/Lasso 예측값·홀드아웃 지표·`hyperparameters["constraints"]` 모양
  (`{"sum_100_correction": "report"}`) 그대로 — 회귀 테스트로 고정.
- R1.0 테스트 어서션 약화·삭제·skip 0건.

### 6.1 계약 테스트 1건 재핀 (근거)

`tests/contracts/test_r11_additions.py::test_contract_algorithm_without_an_implementation_fails_clearly`
는 Gate A가 둔 **임시 422 가드**를 핀하고 있었고, 그 docstring 자체가 "WO-R11-0002 replaces this
guard with a working huber fit"이라고 적고 있습니다. `huber`를 구현하면 이 1건은 반드시 깨지므로
**같은 함수 하나만** 재핀했습니다(다른 계약 테스트 무수정):

- 이전: `resolve_hyperparameters(HUBER, None)`이 "not implemented" 422를 던진다.
- 이후: `huber`가 문서화된 기본값(`epsilon=1.345`, `constraints={"sum_100_correction": "report"}`)으로
  해석되고 `UNIMPLEMENTED_ALGORITHMS`에 없음을 단언. "계약상 유효한 알고리즘이 내부 오류(500)로
  가지 않는다"는 불변식은 같은 파일의 `test_api_never_returns_an_internal_error_for_a_contract_algorithm`
  이 그대로 유지합니다.
- 근거: `ADOP0003-R11-GATE-A-APPROVAL` §4.2("범위가 바뀌면 재핀은 허용, 근거를 커밋 메시지·문서에
  남긴다"), `PICKLE-R11-GATE-A-CONTRACT-DIFF` §8.1. 이 재핀은 브리프의 "tests/modules/regression만
  수정" 범위를 1건 넘는 유일한 변경이며, 위 문단이 그 사유입니다.

---

## 7. 변경 파일

| 파일 | 변경 |
| --- | --- |
| `backend/modules/regression/constraints.py` | 정책·투영·토큰·비유한 값 검사 추가(기존 API 유지) |
| `backend/modules/regression/uncertainty.py` | **신규** — PI/CI, 레버리지, 커버리지, 상태 직렬화 |
| `backend/modules/regression/diagnostics.py` | **신규** — VIF·잔차·이상치·진단 문서 |
| `backend/modules/regression/algorithms.py` | `huber` IRLS, 정책 키 확장(`bounded`/`bounds`) |
| `backend/modules/regression/engine.py` | 제약 투영·구간·raw_terms·진단·제약 인지 채점·성능 수정 |
| `backend/modules/regression/degree.py` | 분할 집합 재생성 제거(성능, §8) |
| `backend/modules/regression/benchmark.py` | `huber` 범위 추가, `robust_comparison`·`uncertainty_and_constraints` 케이스 |
| `backend/modules/regression/__init__.py` | 신규 공개 심볼 |
| `tests/modules/regression/test_r11_{constraints,uncertainty,diagnostics,huber}.py` | **신규** 64 테스트 |
| `tests/contracts/test_r11_additions.py` | §6.1 재핀 1건 |
| `docs/regression/R11_NUMERICAL_REPORT.md` | 이 문서 |

---

## 8. 성능 (Gate A §7 기준선 대비)

`python3 scripts/r11_workload_probe.py --target-workload [--cv-folds 5]` (같은 컨테이너, EPYC 9R14 ×4):

| 워크로드 | R1.0/Gate A 기준선 | 이번 브랜치 | 비고 |
| --- | --- | --- | --- |
| 100,100 측정 fit (무CV) | 6.27–6.93 s | **1.56–1.76 s** | 목표 p95 ≤ 30 s |
| 100,100 측정 fit (CV5) | 32.2 s | **2.84 s** | 목표와 무관, 회귀 방지 확인 |
| peak RSS | 250 MB | **267–268 MB** | 목표 ≤ 1,024 MB |

원인 분석과 수정:

1. `_holdout_evaluation`·`_cross_validation`·`compare_degrees`가 **행마다 `set(split.train_ids)`를
   다시 만들던** R1.0 코드를 발견 — 14,300행 × 5 fold에서 이차 시간이었습니다. 집합을 루프 밖으로
   올려(CV5 32 s → 2.8 s) 새 진단 비용을 상쇄하고도 큰 폭으로 빨라졌습니다.
2. t 분위수는 `scipy.stats.t.ppf`(약 +41 MB RSS) 대신 `scipy.special.stdtrit`(+3 MB)을 씁니다 —
   같은 값, 폐쇄망 데스크톱 제품에 맞는 비용.
3. 남은 +18 MB RSS는 잔차 진단 배열과 Gram 역행렬(작음)이며 목표의 3.8배 여유가 있습니다.

---

## 9. 검증 (실제 실행)

| 항목 | 명령 | 결과 |
| --- | --- | --- |
| 이 WO 신규 | `python3 -m pytest tests/modules/regression/test_r11_*.py` | **64 passed** (제약 28 · 구간 11 · 진단 12 · huber 13) |
| 회귀 모듈 전체 | `python3 -m pytest tests/modules/regression` | **144 passed** (기존 80 + 64) |
| 브리프 지정 | `python3 -m pytest tests/modules/regression tests/contracts` | **356 passed** |
| 전체 | `python3 -m pytest tests` | **681 passed**, 실패 0 |
| 계약 매니페스트 | `python3 scripts/contract_manifest.py --check` | `manifest OK (13 files, 06314fbae2add3ce…)` |
| 통합 | `bash scripts/verify.sh` | `ALL CONTRACT CHECKS PASSED` |
| 벤치마크 | `python3 -m backend.modules.regression.benchmark` | `algorithm_scope` 4종, 신규 케이스 2종 포함 실행 성공 |
| 실 API 스모크(수동) | `create_app()` + `TestClient` — `huber` fit 201, 그룹 합 100.0, `interval_level` 0.95, `constraint_violation` 0, `random_forest` 422 | 통과 |

---

## 10. NOT RUN / 남긴 판단

| 항목 | 상태 | 이유 · 다음 |
| --- | --- | --- |
| 프론트엔드 검증(`npm run test`/`build`) | **NOT RUN** | 이 환경에 `npm`이 없습니다(제품 코드·프론트 무수정이므로 영향 없음). Gate B/C에서 실행 필요 |
| 실제 API/UI 경로 100k 벤치·단건 예측 p95 | **NOT RUN** | WO-R11-0003 소관(§6.4 #16–#19). 이 문서의 수치는 in-process 기준 |
| 다중 수준 구간(예: 90%/99% 동시) | 미구현 | Gate A diff §8.2의 유보 그대로 — 필요하면 계약 개정 |
| 현업 제약 허용오차 | 미확정 유지 | 고객 데이터 없음. 합성 기준(§6.3 #11)만 적용 |
| `moisture` 같은 상·하한만 있는 그룹 구성원의 상호 의존 제약 | 미지원 | 그룹 합 외의 결합 제약(예: A ≤ B)은 계약에 표현이 없음 |
| 구간의 비선형 제약 왜곡 | 문서화된 동작 | 제약 강제 시에도 점을 포함하도록 구간을 min/max로 감싸고, 홀드아웃 커버리지는 **전달값 기준**으로 측정하며 `holdout.interval_coverage_basis`와 `notes`에 그 사실을 적습니다(강제 후 값은 선형 예측의 변형이므로 커버리지가 낮게 나올 수 있음 — 합성 불일치 데이터에서 0.5까지 확인). Gate A #13 검증은 제약을 켜지 않은 모델로 수행했습니다 |
| 이상치 진단의 외부 studentized 잔차 | 미구현 | 내부 studentized(leave-one-out 아님)만 제공. 표본이 작을 때 다소 보수적 |
| `interval_coverage`의 완전무결 적합(σ→0) | 0폭 구간 | 잔차가 기계 0이면 구간 폭도 0 — 커버리지 지표가 0/1로 튈 수 있음(합성 무결 데이터에서 확인) |

### 다음 게이트로 넘기는 것

- Gate B: 네 스트림 통합 시 `training_diagnostics`·`raw_terms`·`constraint_applied` 와이어 노출을
  프론트(WO-R11-0004)와 맞추는 작업. 이 브랜치는 와이어 필드를 계약 그대로만 채웁니다.
- Gate C: 독립 수치 검증 시 이 문서 §3.1·§5.2의 프로토콜을 그대로 재현하면 됩니다
  (시드·오염률·크기·채점 대상까지 고정).
