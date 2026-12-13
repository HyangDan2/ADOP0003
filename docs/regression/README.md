# WO-0002 — Regression Engine (Subagent B)

계약: [`../architecture/CONTRACT_LOCK.md`](../architecture/CONTRACT_LOCK.md)
Protocol: `RegressionEngineProtocol` (12 methods)

## 책임

`DatasetSnapshot`/현재 데이터에서 모델을 적합하고, 예측·평가·계수·중요도·직렬화를 제공합니다.

- `fit_model`: response_ids, algorithm, preprocessing(encoder, missing_policy, standardize,
  polynomial_degree(기본 1), include_interactions, random_seed), test_size, cv_folds,
  hyperparameters, parent model, snapshot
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
5. R1.0 지원 알고리즘은 `ols`, `ridge`, `lasso` **정확히 세 가지**입니다. 그 외 입력
   (`elastic_net`, `polynomial`, `random_forest`, `gradient_boosting`)은 요청 검증 422입니다.
6. 다항항·교호작용은 알고리즘이 아니라 **사용자 선택형 입력 특성**입니다. `polynomial_degree`
   기본값은 1(1차항)이고, 사용자가 2(연속형 인자의 2차항)를 명시 선택할 수 있습니다.
   `include_interactions`는 연속형 인자 간 교호작용을 켜는 독립 옵션입니다. 선택값은
   `ModelVersion.preprocessing_config`에 기록되고 학습·예측에 동일하게 적용됩니다.
7. 1차/2차 비교는 **동일한 미관측 배합 검증 분할**과 **동일한 오차 지표**로 수행합니다.
   같은 배합의 반복 측정은 배합 ID(`combination_id`)로 묶어 학습/검증에 동시에 들어가지
   않게 하고, 전처리는 학습 분할에만 적합합니다. 2차는 검증 오차를 줄였을 때만 채택하며,
   그렇지 않거나 검증 데이터가 부족하면 1차를 유지하고 사유를 `DegreeComparison`에 기록합니다.
   현업 판정 기준·오차 임계값은 계약에서 임의 확정하지 않습니다.
   (`ADOP0003-PO-GATE-A-CLARIFY-002` / `-REV01`)

## 참고

- `backend/api/mock/regression_engine.py` — mock 참조 구현(최소제곱)
- `docs/architecture/ARCHITECTURE.md` §5, §6
