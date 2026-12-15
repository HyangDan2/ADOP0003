# PICKLE-CORRECTION-20261215-002 — 정상 합성 데이터에서 RLS 수치 불안정: 원인 규명·국소 교정

- Message ID: PICKLE-CORRECTION-20261215-002
- Timestamp (UTC): 2026-12-15T04:32:00Z
- From: Pickle (Lead Engineer)
- To: Acting PO (초설이), Muse (Independent QA Authority); cc Overlord (향단이)
- Type: CORRECTION_REPORT
- Reference ID: PO-CORRECTION_ORDER-20261215-002, ADOP0003-CO-0004, ADOP0003-R11-CLOSURE-REPORT
- Branch: `fix/co-20261215-002-rls-stability` (base `origin/feat/r1.1-engine-intelligence` @ `caa38d2`)
- Status: **REPRODUCED → ROOT CAUSED → FIXED → VERIFIED**. PR: https://github.com/HyangDan2/ADOP0003/pull/2 — 머지하지 않았고, 인수 판정을 요청한다.
- Evidence: `backend/modules/adaptive/strategies.py`, `tests/modules/adaptive/test_strategies.py`, `tests/modules/adaptive/test_strategy_update.py`

## 1. 재현 (PO 지시 스니펫 그대로, `seed 1526/7/42` × `λ=1.0/0.95/0.90/0.82`)

지시서의 스니펫을 수정 없이 실행해 증상을 그대로 재현했다. 실패 행 번호도 지시서와 일치한다(84~87, 48~51).

| seed | λ | cond(w·X) | 교정 전 | 교정 후 | 교정 후 최대 계수오차 vs NumPy WLS | 교정 후 `recursion_delta` |
| ---: | ---: | ---: | --- | --- | ---: | ---: |
| 1526 | 1.00 | 1.2322 | ok (오차 8.60e-16) | ok | 8.604e-16 | 1.1e-14 |
| 1526 | 0.95 | 1.3807 | ok (오차 1.55e-15) | ok | 1.554e-15 | 3.3e-15 |
| 1526 | 0.90 | 1.5822 | **DIVERGED (84행)** | ok | 5.523e-15 | 5.6e-15 |
| 1526 | 0.82 | 1.8295 | **DIVERGED (48행)** | ok | 1.332e-15 | 6.7e-16 |
| 7 | 1.00 | 1.3425 | ok (오차 6.66e-16) | ok | 6.661e-16 | 1.6e-14 |
| 7 | 0.95 | 1.3287 | ok (오차 1.28e-15) | ok | 1.277e-15 | 7.8e-16 |
| 7 | 0.90 | 1.6592 | **DIVERGED (85행)** | ok | 1.138e-15 | 3.8e-15 |
| 7 | 0.82 | 2.1343 | **DIVERGED (49행)** | ok | 8.882e-16 | 7.2e-16 |
| 42 | 1.00 | 1.1956 | ok (오차 4.44e-16) | ok | 4.441e-16 | 1.6e-14 |
| 42 | 0.95 | 1.1961 | ok (오차 4.66e-15) | ok | 4.663e-15 | 2.4e-15 |
| 42 | 0.90 | 1.4492 | **DIVERGED (87행)** | ok | 8.327e-16 | 1.3e-15 |
| 42 | 0.82 | 1.8098 | **DIVERGED (51행)** | ok | 9.992e-16 | 2.2e-15 |

- 실패 시점의 `message` = `recursive update lost a positive definite denominator`, `iterations` = 84/85/87, 48/49/51. 그때 반환되던 계수는 WLS 기준과 8.6e-2 ~ 2.1e-1 벗어난 중간값이었다(그 값이 후보로 쓰이지는 않고 fallback 되지만, 증거로 남는 수치가 틀렸다).
- **λ=1.0 / 0.95 기존 동작 유지**: 반환 계수는 교정 전 코드와 **비트 단위로 동일**하다(같은 `gram`/`rhs` 누적 → 같은 `lstsq`). 바뀐 것은 `recursion_delta`(재귀 추정 vs 정확해 차이)뿐이며, 1.5e-6·1.2e-3 → 1e-14 수준으로 좋아졌다.

## 2. 원인 (수학적·구현적)

### 2.1 결함의 정체: 공분산 형식의 소거 오차

교정 전 구현은 역공분산 `P`를 Sherman–Morrison 형식으로 갱신했다.

```
K = P x / (λ + xᵀ P x)
β ← β + K (y − xᵀ β)
P ← (P − K xᵀ P) / λ
```

수식은 맞지만 계산이 틀리다. `K xᵀ P ≈ P`(여기서 `den = λ + xᵀPx`가 지배적)이므로 갱신은 **거의 같은 두 행렬의 차**를 만든다. 그 차가 `P`의 작은 고유방향(= 식별되는 방향) 값을 담당하고, 큰 고유방향(= 데이터가 여기지 않는 방향)은 1e12 규모로 남는다. 즉 한 번의 갱신에서 약 12자리 유효숫자를 잃는다.

### 2.2 1e12 사전공분산과 `1/λ` 증폭

`DEFAULT_PRIOR_COVARIANCE = 1e12` 때문에 첫 행부터 공분산의 고유값 간격이 12 decade다. seed 1526, λ=0.90 근처의 실측:

| 시점 | min eig(P) | max eig(P) | `λ + xᵀPx` |
| --- | ---: | ---: | ---: |
| 1행 | 1.000e+12 | 1.000e+12 | 2.636e+12 |
| 2행 | 3.792e-01 | 1.111e+12 | 1.867e+12 |
| 10행 | 1.243e-01 | 1.261e+00 | 2.101e+00 |
| 40행 | 5.286e-02 | 2.295e-01 | 1.243e+00 |
| 60행 | 5.052e-02 | 1.723e-01 | 2.752e+00 |
| 70행 | 6.838e-02 | 1.809e-01 | 1.550e+00 |
| 80행 | **−1.452e-01** | 1.763e-01 | 6.103e-01 |
| 83행 | **−1.044e+00** | 1.520e-01 | 1.427e-01 |
| **84행** | **−6.423e+00** | 5.803e-02 | **−1.042e+01** |

λ=0.82(1526)도 같은 모양이다: 40행 +5.92e-2 → 47행 −8.71e-1 → **48행 −5.96e+00**, 분모 −9.21e+00.

- 2행의 `min/max` 간격이 곧 손실된 유효숫자다. 그때 주입된 반올림 오차는 `ε·P0 ≈ 2.2e-4`이고, 이후 매 행 `P ← …/λ`로 **오차만 `1/λ`씩 증폭**된다(참 `P`는 `c·G⁻¹`, `c = λ(1−λ)/(1−(1−λ)p)` = 0.9에서 0.15로 유계). 반면 80~84행 구간에서 식별되는 방향의 참 고유값은 5e-2 ~ 1.8e-1로 거의 일정하다 — **데이터는 끝까지 정상**이고, 음의 고유값만 커지다가 `xᵀPx < −λ`가 되어 분모가 뒤집힌다.
- 실패 행은 해석적으로 예측된다: `k ≈ ln(λ / (ε·P0)) / ln(1/λ)` → λ=0.90 **79행**(실측 84), λ=0.82 **41행**(실측 48). 즉 실패 시점은 데이터가 아니라 `λ`와 `P0`이 정한다.
- 결론: **분모 검사(`denominator <= 0`)는 옳다.** 검사가 잡은 것은 "발산"이 아니라 "이미 양정치성을 잃은 `P`"다. 고칠 곳은 검사가 아니라 `P`를 그렇게 만드는 계산이다.

### 2.3 왜 λ가 작을수록 빨리 죽는가

증폭률이 `1/λ`이므로 실패 행이 `1/ln(1/λ)`에 반비례한다. 이는 허용 파라미터 범위(0, 1] 안에서 λ=0.90·0.82가 "정상 입력에서 항상 실패"하는 이유다. **λ=1.0·0.95가 살아남은 것은 데이터가 좋아서가 아니라 지시서 스트림이 120행에서 끝났기 때문이다** — 같은 정상 스트림을 λ=0.95로 400행까지 늘리면 교정 전 코드는 **150행에서 같은 문구로 실패**한다(해석식 예측 163행, 실측 150행). 같은 스트림 λ=0.90/0.82의 실패 행도 행 수를 늘려도 84/48로 고정이다(그 전에 이미 죽으므로).

### 2.4 실제 적응 갱신 경로의 영향

엔진 기저(128행, 인자 2개 + 2수준 범주형 → 설계 5열/rank 4)에서 `strategy=rls, forgetting_factor=0.90` 요청 1건:

| | 교정 전 | 교정 후 |
| --- | --- | --- |
| `fallback` | **True** | True (사유가 다름) |
| `fallback_reason` | `the run diverged (recursive update lost a positive definite denominator); the design's condition number inf exceeds the policy bound; accuracy is 72.3735% worse than the full-retrain reference (bound 0.50% for stationary data)` | `accuracy is 10.2835% worse than the full-retrain reference (bound 0.50% for stationary data)` |
| `numerical.diverged` | True | **False** |
| `numerical.message` | `recursive update lost a positive definite denominator` | `""` |
| `numerical.condition_number` / 유한 | None / False | 1.4142 / **True** |
| `numerical.recursion_delta` | None | 1.2479 |
| `numerical.degradation_vs_reference` | 0.7237 (폐기된 중간 계수 기준) | 0.1028 (실제 RLS 계수 기준) |

- 즉 교정 전에는 **수치 실패가 정확도 판정을 가로채** 사유 3건이 한꺼번에 기록됐고, 후보는 참조 모델이었다(요청한 전략이 평가조차 되지 않음). 교정 후 남는 fallback은 **설계된 정확도 기준 한 건**뿐이다(정상(stationary) 구간 0.5% 한도를 포기 인자 추정기가 못 맞추는 것은 의도된 동작이며 완화하지 않았다).
- `forgetting_factor=0.99`(정확도 한도를 통과하는 값)에서는 전후 모두 **실제 RLS 후보**가 생성·승격되고 `degradation_vs_reference`가 1.5745573964758286e-3으로 **소수 16자리까지 동일**하다. 교정이 정상 동작하던 경로를 바꾸지 않았음을 보여준다.
- 전략 레지스트리(`run_controlled_comparison` → `evaluate_strategies`): 384행·λ=0.90/0.82에서 교정 전에는 §7-2의 별건 결함(`TypeError`)으로 **판정 자체가 생성되지 않았고**, 교정 후에는 판정이 나온다(`diverged=False`, stationary 비율 1.0823/1.1194로 정확도 사유 `rejected`). 수치 사유가 섞이지 않는다.
- 승격 방어는 그대로다: `numerical.diverged=True` 증거를 가진 후보는 Gate `numerical_stability`에서 차단되고(기존 `test_gate_blocks_a_diverged_strategy`), 발산한 전략은 명시적 `UPDATE_STRATEGY_FALLBACK` 이벤트와 사유를 남긴다(기존 `test_diverged_strategy_falls_back_loudly` — SGD runaway로 여전히 통과).

## 3. 수정 (범위: RLS 수치 구현 + RLS 검증 테스트)

`backend/modules/adaptive/strategies.py` 한 파일. 추가 3개 헬퍼 + `fit_recursive_least_squares` 본문 교체. **공개 계약·기본값·판정 기준·파라미터 범위는 무변경.**

### 3.1 알고리즘: 정보행렬의 제곱근(Cholesky) 형식

`G_k = λ G_{k-1} + x xᵀ`, `g_k = λ g_{k-1} + y x`, `β_k = G_k⁻¹ g_k` (초기 `G_0 = I / prior_covariance`) — 교정 전 재귀와 **같은 추정기**를 다른 계산으로 수행한다.

| 헬퍼 | 역할 |
| --- | --- |
| `rank_one_cholesky_update(factor, row)` | `L Lᵀ + row rowᵀ`의 Cholesky 인수를 Givens 회전으로 `O(p²)`에 계산. 대각을 `hypot(L_kk, row_k)`로 **재구성**하므로 뺄셈 소거가 없다 |
| `forward_substitution` / `back_substitution` | 삼각 해법 2회로 `β = G⁻¹g` (`O(p²)`) |

본문 순서: `gram`/`rhs` 누적(교정 전과 동일) → 인수 갱신 → 유한성 검사 → `β` 계산 → 기존 검사 3종(비유한 상태, 계수 상한).

### 3.2 부수적으로 고쳐야 했던 것: 비여기 방향의 windup

정보 형식만 바꾸면 **다른 형태의 같은 결함**이 남는다. 사전정보를 `1/λ`로 함께 잊으면 데이터가 여기지 않는 방향의 정보가 `λ^k/P0`로 줄고, 그 방향 계수는 `1/λ^k`로 커진다. 동일 구조(설계 5열/rank 4, 128행) 스트림 실측: λ=0.90에서 최대계수 3.4e3, λ=0.82에서 5.1e8 — 각각 약 310행·160행이면 1e12 상한을 넘겨 **다시 거짓 발산**한다(엔진 기저 실측 λ=0.90 128행에서 `recursion_delta`가 2536까지 올라 있었다). 엔진 기저는 범주형 더미를 전부 유지하므로(설계 5열/rank 4) 이 방향이 **제품에서 항상 존재**한다.

따라서 **사전정보(`1/prior_covariance`)는 잊지 않는다**: 매 행 인수 대각을 `max(대각, 1/√prior_covariance)`로 유지한다. 데이터가 여기지 않는 방향은 사전 평균(=0)에 머물고, 데이터가 여기하는 방향은 그 수준보다 6~12 decade 위라 영향이 없다(전 항목 오차 1e-15~1e-10 유지). 사전정보 수준 `1/P0 = 1e-12`는 교정 전 공분산 형식이 이미 쓰던 값과 같으므로 **새 눈금을 도입한 것이 아니다.**

### 3.3 검사·기준의 이동 (완화 아님)

| 검사 | 교정 전 | 교정 후 |
| --- | --- | --- |
| 양정치성 | `denominator <= 0` (양정치성 상실 시) | 인수 유한성(`np.isfinite`) — 유한 입력에서 대각은 구조적으로 양수 |
| 비유한 상태 | β·P 유한성 | β 유한성 |
| 계수 상한 | `DIVERGENCE_BOUND = 1e12` | **동일** |
| 설계 조건수 | `MAX_CONDITION_NUMBER = 1e8` (변경 없음) | **동일** |
| 정확도·드리프트 한도 | 0.5% / 5% (변경 없음) | **동일** |
| 파라미터 범위 | λ ∈ (0, 1], window ≥ 1, lr > 0 | **동일**. `prior_covariance <= 0`은 정책(`PolicyError`)과 같은 규칙을 학습기에서도 명시 거부(새 `StrategyError`) |

- 발산 판정 문구는 `recursive update produced a non-finite information factor`(비유한 입력) / `…non-finite state` / `…exceeded the coefficient bound`로 정리했다. 교정 전 문구 `lost a positive definite denominator`는 유한 입력에서 도달 불가능해졌다.

### 3.4 비용

행당 `O(p²)` 유지(교정 전과 같은 차수). 상수는 커졌다(삼각해법·회전 2회). 실측(λ=1.0, `fit_recursive_least_squares` 1회):

| p | n | 교정 전 | 교정 후 |
| ---: | ---: | ---: | ---: |
| 5 | 128 | 2.5 ms | 8.5 ms |
| 5 | 14,300 | 191 ms | 572 ms |
| 15 | 14,300 | 209 ms | 1,408 ms |
| 40 | 500 | 10 ms | 126 ms |
| 100 | 500 | 20 ms | 314 ms |

갱신 작업은 요청 경로가 아니고 같은 작업에서 전면 재학습(§6.4 기준선 4.9 s/100k 측정)을 이미 수행하므로 수용 가능한 범위로 판단했다. 더 줄이려면 LAPACK 삼각해법·배치 인수분해 도입이 필요한데, 이는 이번 교정 범위 밖이라 하지 않았다(§7-3).

## 4. 검증

### 4.1 실행 결과

| 항목 | 명령 | 결과 |
| --- | --- | --- |
| 적응 모듈 | `python3 -m pytest tests/modules/adaptive` | **239 passed** (교정 전 204) |
| 전체 백엔드 | `python3 -m pytest tests` | **842 passed** (교정 전 807) |
| 계약 매니페스트 | `python3 scripts/contract_manifest.py --check` | **manifest OK** (13 files, `06314fbae2add3ce…` 무변경) |
| 회귀 증명 | 교정 전 `strategies.py`로 새 테스트 실행 | **27 failed** (아래 §4.2 테스트들이 실제로 결함을 잡는다) |

### 4.2 추가한 RLS 검증 테스트 (`tests/modules/adaptive/test_strategies.py`, +33 케이스)

| 테스트 | 무엇을 고정하는가 |
| --- | --- |
| `test_forgetting_rls_stays_stable_on_the_correction_order_stream` (3 seed × 4 λ = 12) | 지시서 스니펫 그대로: `diverged=False`, 120행 완주, 유한 조건수, NumPy 가중 WLS와 ≤1e-9, `recursion_delta ≤ 1e-9` |
| `test_the_previously_working_forgetting_factors_are_unchanged` (λ=1.0, 0.95) | 기존 동작 유지(≤1e-12) |
| `test_the_failure_row_is_set_by_lambda_not_by_the_data` (λ=0.95, 400행) | 실패 시점이 데이터가 아니라 λ가 정한다는 것 — 교정 전 코드는 150행에서 실패 |
| `test_a_wide_design_stays_positive_definite_under_forgetting` (p=10, 40, 60 × λ=0.95/0.90/0.82) | 양정치성이 파라미터 수에 의존하지 않음(교정 전 p=40에서도 실패) |
| `test_zero_rows_do_not_break_the_information_factor` | 중간 20행이 0인 스트림에서도 안정 |
| `test_an_unidentifiable_direction_does_not_wind_up` (λ=0.95/0.90/0.82, 600행 더미트랩) | §3.2의 windup 차단: `diverged=False`, `max|β| < 1e3`, 예측 일치 |
| `test_rank_one_cholesky_update_matches_a_fresh_factorisation` (3 seed) | `L Lᵀ = LLᵀ + row rowᵀ`(신규 분해 대조), 하삼각, 대각 양수, 삼각해법 = `np.linalg.solve` |
| `test_a_non_finite_target_is_still_reported_as_diverged` (NaN/±inf) | **진짜 비정상 입력 차단 유지**: `diverged=True`, 실패 행 기록 |
| `test_a_non_finite_design_row_is_still_reported_as_diverged` | 설계 NaN 차단 유지 |
| `test_a_runaway_stream_still_trips_the_coefficient_bound` | 계수 상한(1e12) 차단 유지 |
| `test_a_rank_deficient_design_is_reported_but_not_discarded` | 특이 설계는 발산이 아님, 최소노름 해와 예측 일치(≤1e-8) |
| `test_a_non_positive_prior_covariance_is_refused` | 잘못된 사전공분산 거부 |

### 4.3 추가한 적응 경로 종단 테스트 (`tests/modules/adaptive/test_strategy_update.py`, +2 케이스)

| 테스트 | 내용 |
| --- | --- |
| `test_a_forgetting_rls_job_is_not_discarded_as_diverged` | 128행·λ=0.90 요청: `rows_used=128`, `numerical.diverged=False`, 조건수 유한, `recursion_delta` 존재. fallback이 남더라도 사유는 **정확도**뿐이고 `diverged` 문구가 없음 |
| `test_a_forgetting_rls_job_that_wins_promotes_its_own_model` | 128행·λ=0.99: `fallback=False`, 후보의 `update_strategy=rls`, `STRATEGY_CANDIDATE_CREATED` 존재·`UPDATE_STRATEGY_FALLBACK` 부재 |

두 테스트의 프로젝트는 측정 순서를 결정적으로 고정한다(모의 스토어의 삽입 id가 무작위라 정렬 후 셔플). 이 정렬이 없으면 비율이 실행마다 달라져 판정이 흔들린다.

## 5. 외부 산식 비교 (NumPy 가중 최소제곱)

`w = sqrt(λ**(n-1-i))`, `ref = lstsq(w·X, w·y)`, `max|β_rls − β_ref|`:

- λ=1.00 → 4.4e-16 ~ 8.6e-16 (전 seed)
- λ=0.95 → 1.3e-15 ~ 4.7e-15
- λ=0.90 → 8.3e-16 ~ 5.5e-15  *(교정 전: 전 seed DIVERGED)*
- λ=0.82 → 9.9e-16 ~ 2.2e-15  *(교정 전: 전 seed DIVERGED)*

추가 스트레스(p=40/60, n=120/500, λ=1.0~0.82, seed 고정)에서 최대 1.1e-10, 발산 0건. p=100·n=500·λ=0.82에서도 발산하지 않는다(오차는 조건수 제곱에 비례해 커지지만 유한).

### 5.2 정상 동작 경로가 바뀌지 않았다는 증거

- 반환 계수는 λ=1.0/0.95에서 교정 전과 **비트 동일**(`np.array_equal` 확인).
- λ=0.99 엔진 후보의 `degradation_vs_reference`가 전후 1.5745573964758286e-3으로 동일.
- 계약 매니페스트 지문(`06314fbae2add3ce…`)·API 스펙·프론트 미러: 무변경(이번 교정은 계약 표면을 건드리지 않았다).

## 6. 범위 준수 (건드리지 않은 것)

- 기존 기준 완화: 없음(`MAX_CONDITION_NUMBER`, `DIVERGENCE_BOUND`, 정확도 0.5%/5%, 드리프트 임계값 모두 그대로).
- 파라미터 범위·기본값 변경: 없음(`DEFAULT_FORGETTING_FACTOR`, `DEFAULT_PRIOR_COVARIANCE`, `DEFAULT_WINDOW_SIZE`, `DEFAULT_LEARNING_RATE`, `DEFAULT_SGD_EPOCHS` 그대로).
- 광범위 재시험: 하지 않았다(적응 모듈 + 전체 백엔드 테스트 + 계약 매니페스트만). 프론트·E2E·워크로드 프로브 미실행.
- `ce273ea` 재패키징·새 제품 후보 지정: 없음. R1.1 원본 SHA와 Windows 포터블 발주는 그대로 진행 대상이다.
- R1.0 / 공식 Release / 버전 상수·`beta` 브랜치: 무변경. 머지하지 않았다.
- PO 문서(`docs/collaboration/po/*`)·`PROTOCOL.md`·기존 ACK/CHANGE_NOTICE: 무변경. 새 메시지만 추가.

## 7. 남긴 판단 (지시 범위 안에서 임의 확장하지 않음)

1. **`recursion_delta`가 비특이 설계에서는 1e-14로 작아지고, 엔진 기저(rank 4/5)에서는 0.5~1.2로 커진다.** 계수가 유일하지 않은 설계에서 정확해는 최소노름 해, 재귀 추정은 사전평균(0) 해이므로 계수 벡터가 다른 것이 정상이다. 이 경우 **예측값은 2.8e-14까지 일치**함을 확인했다(엔진 기저, λ=0.90/0.99). `recursion_delta`는 게이트 임계가 아니라 증거 필드이므로 값 자체로 판정이 바뀌지 않는다. 의미를 "계수 차이"에서 "예측 차이"로 바꾸는 것은 계약 해석 문제라 하지 않았다.
2. **별건 결함(이번 범위 밖, 미수정): 발산한 전략이 하나라도 있으면 `run_controlled_comparison`의 판정 집계가 `TypeError`로 죽는다.** `strategies.py:1421`(교정 전 1347) `stable = all(math.isfinite(value) and value <= MAX_CONDITION_NUMBER for value in conditions)`에서 `finite_number()`가 비유한 조건수를 `None`으로 바꿔 넘기기 때문이다. 재현: `run_controlled_comparison(rows=96, candidates=[UpdateStrategy.FORGETTING_SGD], sgd_learning_rate=1000.0)` → `TypeError: must be real number, not NoneType`. 교정 전에는 λ=0.90/0.82 RLS가 이 경로를 상시로 밟았다(384행 비교에서 실제 발생). 교정 후 RLS는 더 이상 밟지 않지만, **다른 발산 전략(SGD runaway 등)** 으로 여전히 재현되므로 별도 교정 지시가 필요하다고 판단해 손대지 않았다.
3. **RLS 재생 비용이 늘었다**(§3.4). 지시 범위가 수치 교정이므로 최적화(삼각해법 LAPACK화·배치 인수분해)는 하지 않았다. 필요하면 별건으로 지시해 달라.
4. **포기 인자 RLS가 정상(stationary) 데이터에서 정확도 한도(0.5%)로 fallback 되는 것은 그대로다.** 이는 "추정기가 드리프트용"이라는 설계 판단이며, 교정은 그 판단을 바꾸지 않는다(교정 전에는 이 판단에 도달하기 전에 수치 실패가 먼저 기록됐다).
5. `prior_covariance <= 0`을 학습기에서 `StrategyError`로 거부하는 검사를 추가했다. 정책 계층(`PolicyError: strategy_prior_covariance must be strictly positive`)과 같은 규칙을 학습기 단독 호출에서도 지키기 위한 방어선이며, 유효 입력의 동작은 바뀌지 않는다.

## 8. 실행하지 않은 것 (NOT RUN)

- Windows 포터블 UAT 패키지(`WO-20261215-001` 계열) — 이번 교정과 별개로 계속 진행 대상.
- 프론트엔드 계약 테스트·빌드(`npm run test` / `build`), 브라우저 E2E(Playwright) — 이번 교정 표면(백엔드 수치)과 무관해 미실행.
- `scripts/r11_workload_probe.py` 목표 워크로드(100,100 측정) 재측정 — 미실행(§3.4는 마이크로 벤치).
- Muse 독립 QA — 인수 판정 이후 절차.

## 9. 요청

- `fix/co-20261215-002-rls-stability` → `feat/r1.1-engine-intelligence` PR을 인수 검토해 달라(임의 머지하지 않았다): **https://github.com/HyangDan2/ADOP0003/pull/2** (HEAD `9a476d6`, 커밋 2건).
- §7-2(판정 집계 `TypeError`)는 RLS와 무관한 별건이므로, 교정 지시 여부를 판단해 달라.

## Evidence

- 브랜치: `fix/co-20261215-002-rls-stability`, 베이스 `origin/feat/r1.1-engine-intelligence` @ `caa38d2`
- 변경: `backend/modules/adaptive/strategies.py`(+3 헬퍼, `fit_recursive_least_squares` 본문 교체), `tests/modules/adaptive/test_strategies.py`(+33 케이스), `tests/modules/adaptive/test_strategy_update.py`(+2 종단 케이스)
- 재현 명령(지시서 원문): `python3 -c` 로 지시서 스니펫 실행 — §1 표가 그 출력
- 재현(교정 전/후 대조): `python3 -m pytest tests/modules/adaptive/test_strategies.py -k correction_order` → 교정 후 12 passed, 교정 전 12 failed
- 계약 매니페스트: `06314fbae2add3ce…` (13 files, 무변경)
