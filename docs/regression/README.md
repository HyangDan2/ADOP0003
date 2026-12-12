# WO-0002 — Regression Engine (Subagent B)

계약: [`../architecture/CONTRACT_LOCK.md`](../architecture/CONTRACT_LOCK.md)
Protocol: `RegressionEngineProtocol` (12 methods)

## 책임

`DatasetSnapshot`/현재 데이터에서 모델을 적합하고, 예측·평가·계수·중요도·직렬화를 제공합니다.

- `fit_model`: response_ids, algorithm, preprocessing(encoder, missing_policy, standardize,
  polynomial_degree, random_seed), test_size, cv_folds, hyperparameters, parent model, snapshot
- `predict` / `batch_predict`: combination 또는 ad-hoc factor_values, out-of-domain 경고,
  constraint violation 계산
- `evaluate_model`: per-response R²/RMSE/MAE/MAPE, macro, fold scores, out-of-domain rate
- `get_coefficients`, `get_feature_importance`(coefficient/permutation/impurity)
- `serialize_model` / `deserialize_model`: checksum 있는 JSON artifact
- `validate_prediction`: 저장된 예측의 제약/도메인 재검증

## 동결 규칙

1. 학습·평가에는 **ACTUAL만** 사용합니다. PREDICTED는 절대 입력이 되지 않습니다.
2. `ModelVersion.feature_schema`/`response_schema`는 학습 시점 스냅샷이며, 이후 인자/응답이
   바뀌어도 모델은 그 스키마로만 예측합니다.
3. 예측은 `PredictionRecord`로만 저장하고, 데이터셋에 자동 기록하지 않습니다.
4. `ModelVersion`은 `CANDIDATE`로 생성됩니다. 상태 변경은 WO-0003만 수행합니다.
5. `coefficients`/`feature_stats`/preprocessing은 재현 가능해야 합니다.

## 완료 기준

1. 12개 Protocol 메서드 구현, `tests/contracts/test_protocols.py` 통과.
2. `samples/mock_fixtures`에서 v1/v2를 재현할 수 있고, `evaluate_model`이 NaN 없이 동작.
3. `serialize_model` → `deserialize_model` round-trip에서 예측값이 동일.
4. out-of-domain(범위 밖/미지 level)과 constraint violation이 기록됨.
5. 동결된 알고리즘 enum 5종(`ols`, `ridge`, `lasso`, `elastic_net`, `polynomial`)의 이름과
   hyperparameter 계약 유지. R1.0 모델 기준은 본 WO R02의 OLS/다중선형회귀, Ridge, Lasso이며
   트리 앙상블(`random_forest`/`gradient_boosting`)은 R1.0 계약에 없다
   (`ADOP0003-PO-GATE-A-CLARIFY-001`).

## 참고

- `backend/api/mock/regression_engine.py` — mock 참조 구현(최소제곱)
- `docs/architecture/ARCHITECTURE.md` §5, §6
