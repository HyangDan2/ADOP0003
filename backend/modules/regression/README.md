# WO-0002 — Regression & Prediction Engine (Technical Document)

- Owner: Subagent B · Branch `feat/wo-0002-regression` · Base `beta@206c136`
- Scope: WO-0002 R01~R08 + `ADOP0003-PO-GATE-A-CLARIFY-002-REV01`
- Runtime: Python 3.11+, offline. NumPy / SciPy / scikit-learn available; the engine
  itself uses NumPy + SciPy only (no network, no LLM, no deep learning).
- Contract: `backend/core/contracts` is read-only for this work order. No contract file,
  `docs/`, mock, data module, adaptive module, frontend or `beta` branch was modified.

## 1. Boundary

WO-0002 owns the mathematics of fitting, predicting and evaluating. It does **not**
store datasets (WO-0001), decide when to retrain / promote / roll back (WO-0003) or
render anything (WO-0004). Datasets are read through a single seam:

```
RegressionEngine ── DatasetSource.load(project_id, snapshot_id|None) ──> DatasetBundle
                       ├── DataEngineDatasetSource   (WO-0001 adapter, snapshot hash verified)
                       └── StaticDatasetSource       (synthetic / pre-built snapshot bundles)
```

`RegressionEngine(data_engine)` wraps the WO-0001 protocol automatically and, when a
fit has no `snapshot_id`, asks WO-0001 to issue one (`create_snapshot`) so the model
record is reproducible. Model versions live in a `ModelRepository` (in-memory default);
integration can inject a shared implementation so WO-0003 sees the same registry.

## 2. Module map

| File | Responsibility |
| --- | --- |
| `engine.py` | `RegressionEngine` — the 12 frozen protocol methods + extended analysis API |
| `dataset.py` | `DatasetBundle`, WO-0001 adapter, snapshot payload hash check, training-row preparation |
| `features.py` | Feature layout, dummy/ordinal encoding, polynomial terms, interactions, imputation, scaling, prediction replay |
| `algorithms.py` | OLS / Ridge / Lasso / Huber, hyperparameter policy, identifiability, VIF, condition number, standard errors |
| `fitting.py` | Shared fit path (preprocessor → per-response linear models) |
| `splitting.py` | Formulation-grouped holdout and k-fold CV |
| `degree.py` | REV.01 1차 vs 2차 comparison and `DegreeComparison` record |
| `metrics.py` | R², adjusted R², MAE, RMSE, MAPE, residual summaries, Durbin-Watson |
| `constraints.py` | bounded / percentage / sum-100 detection, auditable proportional correction and the opt-in bounded simplex projection |
| `uncertainty.py` | Prediction vs confidence intervals (PI = t·s·√(1+h), CI = t·s·√h), leverage geometry, coverage |
| `diagnostics.py` | VIF/condition summary, studentized residuals, Cook's distance, leverage, outlier ids |
| `analysis.py` | Raw vs standardized coefficients, residuals, factor/interaction impact, prediction explanation |
| `artifacts.py` | JSON artifact, checksum, strict deserialization |
| `benchmark.py` | Offline benchmark report (`python3 -m backend.modules.regression.benchmark`) |
| `synthetic.py` | Deterministic synthetic datasets with known truth (numerical verification) |

## 2.1 R1.1 additions (WO-R11-0002 — Numerical Reliability)

Detail, measurements and limits: [`docs/regression/R11_NUMERICAL_REPORT.md`](../../../docs/regression/R11_NUMERICAL_REPORT.md).

| Addition | Contract surface (already frozen in R1.1) | Default behaviour |
| --- | --- | --- |
| Configurable constraint enforcement (`sum_100_correction`: `report`/`proportional`/`bounded`, `bounds`: `report`/`clip`) | `PredictionRecord.constraint_applied`, `EvaluationMetrics.constraint_violation_rate` | `report`/`report` — R1.0 behaviour, values never touched |
| Prediction **and** confidence intervals | `PredictionRecord.prediction_interval_*`, `confidence_interval_*`, `interval_level`, `EvaluationMetrics.interval_coverage` | Computed for every fitted model; `null` when the evidence is missing |
| VIF / condition number / studentized residuals / Cook's distance / leverage / outlier ids / adjusted R² / raw terms | `ModelVersion.training_diagnostics`, `ModelCoefficients.raw_terms`, `EvaluationMetrics.adjusted_r2_macro` | Always computed from the fitted rows |
| `huber` robust regression (IRLS) | `AlgorithmName.huber` | Available; `elastic_net`/`polynomial`/tree models remain 422 |

Performance: the per-row `set(split.*)` rebuild in the holdout/CV split selection was
hoisted out of the loops (quadratic → linear). 100,100-measurement fit: 6.3–6.9 s → 1.6 s
(5-fold CV 32 s → 2.8 s), peak RSS 250 → 268 MB.

## 3. Fit pipeline

1. Load the dataset view (snapshot or live). One row per **formulation**
   (`combination_id`): every ACTUAL measurement of a response is averaged (including
   repeats), so repeated measurements never become extra rows.
2. Validate algorithm (`ols`/`ridge`/`lasso` only), hyperparameters (unknown keys are
   rejected) and the requested degree (1 default, 2 explicit selection; 3/4 are not
   R1.0 features → `VALIDATION_ERROR`).
3. Degree 2 requested → REV.01 comparison: one grouped split over `combination_id`,
   preprocessing fitted on the train split only for each degree, both degrees scored
   with the same metric (RMSE macro) on the same validation formulations. Degree 2 is
   adopted only when its validation error is strictly lower; otherwise degree 1 is
   kept and the reason (with both numbers or the specific insufficiency) is recorded.
   Degree 1 requested → no adoption; the record states that the user chose degree 1.
4. Fit imputation/scaling on every usable formulation, then one linear model per
   response. Zero-variance columns are dropped **with a warning**; OLS refuses a
   rank-deficient design (`VALIDATION_ERROR`, "regression is not identifiable"),
   ridge/lasso fit it and record VIF/condition warnings.
5. Evaluate the selected configuration on the grouped holdout (train-only
   preprocessing) and, when `cv_folds` is given, grouped k-fold CV. Split ids are
   written to the diagnostics document.
6. Persist a JSON artifact (`AMRE_ARTIFACT_DIR`, default `var/artifacts`) with checksum
   and register the `ModelVersion` as `CANDIDATE`.

Prediction rebuilds the transformation from the columns recorded on the model version
(`FittedPreprocessor.for_prediction`) so training-time and prediction-time
preprocessing are identical, and emits `PredictionRecord` only — never ACTUAL data.
Because the recorded design is decoded by column name, the engine also replays models
built by another implementation (e.g. the reference mock's full one-hot design); its
output matches the committed fixture prediction `prd_00000000000000000001` exactly.

## 4. Requirement mapping

| ID | Implementation | Verification |
| --- | --- | --- |
| R01 feature engineering | `features.py` — dummy/ordinal encoding, continuous handling, standardization, polynomial degree, interactions, missing/invalid validation, identical replay | `test_features.py`, `test_training.py::test_prediction_replays_the_training_preprocessing_exactly` |
| R02 algorithms | `algorithms.py` — exactly OLS/MLR, Ridge, Lasso; numerics, stability, explainability | `test_algorithms.py` |
| R03 training | snapshot-based rows, feature/response selection, hyperparameters, multi-response, explicit insufficient/unidentifiable errors, multicollinearity recorded | `test_training.py`, `test_algorithms.py` |
| R04 prediction | single combination, ad-hoc inputs, `predict_all` (valid design), `predict_unmeasured`, model-version re-prediction, out-of-domain warning, replay of foreign model records | `test_prediction.py`, `test_integration_contracts.py` |
| R05 evaluation | R², adjusted R², MAE, RMSE, MAPE, residual analysis, holdout + grouped CV, leakage guards | `test_evaluation.py`, `test_degree_comparison.py` |
| R06 explainability | raw vs standardized coefficients, intercepts, factor impact, interaction impact, actual-vs-predicted residuals, model comparison | `test_explainability.py` |
| R07 constraints | continuous / bounded / percentage_0_100 / sum_100_group detection, no clipping, opt-in auditable proportional correction | `test_constraints.py` |
| R08 artifact | model id, algorithm, feature/response schema, snapshot id, coefficients, preprocessing, metrics, artifact, reproducibility metadata; JSON + checksum, strict restore | `test_artifacts.py` |
| REV.01 1차/2차 | same grouped split, train-only preprocessing, same metric, adopt only on strict improvement, reason recorded, 0 formulation overlap | `test_degree_comparison.py` (6 tests, incl. independent sklearn reference on the recorded split) |

## 5. Contract gaps found (reported to Lead Engineer, contracts not edited)

1. **Adjusted R² / validation score are not fields** of `EvaluationMetrics` (R05 requires
   adjusted R²). They are computed and exposed in the training diagnostics
   (`holdout.adjusted_r2_macro`, `holdout.validation_score`) and in
   `Diagnostics`, not persisted in the frozen entity.
2. **No place for training warnings** (dropped constant columns, VIF/condition,
   collinearity, skipped CV) on `ModelVersion`. They are stored in the module
   diagnostics and in the artifact payload (`diagnostics`), not on the entity.
3. **Raw coefficients** cannot coexist with standardized ones in `ModelCoefficients`.
   The entity stores standardized coefficients plus `feature_stats`; raw values are
   derived by `get_coefficient_analysis` (intercept conversion included).
4. **Split provenance** (train/validation formulation ids) is only representable inside
   `DegreeComparison.validation_error` numbers. Ids are recorded in diagnostics +
   artifact.
5. **Non-algorithm settings** (sum-100 correction policy) have no contract field; they
   are stored under `ModelVersion.hyperparameters["constraints"]` with a documented
   reserved key.
6. `PreprocessingRequestInput.polynomial_degree` allows 1..4 while R1.0 features are
   1–2 (`GATE-A-PASS` §1); the engine rejects 3/4 with 422 without touching the DTO.
7. `RegressionEngineProtocol` has no `residuals`/`compare_models` method; those are
   provided as extended methods (`analyze_residuals`, `compare_models`) — extra public
   methods on the concrete class do not break protocol conformance.

Recommended additive R1.x contract proposal (for the Lead/PO, not applied here):
`EvaluationMetrics.adjusted_r2_macro`, `ModelVersion.training_diagnostics` (split ids,
warnings, dropped columns), `ModelCoefficients.raw_terms`.

## 6. Benchmark report (offline, deterministic)

`python3 -m backend.modules.regression.benchmark`

| Case | Result |
| --- | --- |
| Known linear coefficients (27 formulations, noise-free) | max abs coefficient error `1.1e-15`, holdout RMSE `2.3e-15`, R² `1.0` |
| Noisy linear σ=0.5 (ols / ridge α=5 / lasso α=0.05) | holdout RMSE macro `0.388 / 1.321 / 0.601`; CV RMSE `0.534 / 1.329 / 0.723`; R² macro `0.979 / 0.927 / 0.978`; fit 6 ms each |
| Quadratic truth (2 + 0.4x²), degree 2 requested | validation RMSE 1차 `2.620` → 2차 `0.047`, decision `adopted`, split `group_by_formulation`, overlap `0` |
| Interaction truth (1 + 0.5·x1·x2) | raw interaction coefficient `0.5000000000000003` |
| Perfect collinearity (a2 == a) | OLS `VALIDATION_ERROR` (rank 1/2, not identifiable); ridge fits with VIF/condition warnings and `complete_collinearity=true` |
| sum_100_group at x=5 (raw sum 85) | `report`: sum `85`, 1 violation, values unchanged; `proportional`: sum `100`, 0 violations, values `58.82 / 41.18` |

## 7. Commands

```bash
python3 -m pytest tests/modules/regression -q   # 144 passed (WO-0002 + WO-R11-0002 suites)
python3 -m pytest tests/contracts -q            # 153 passed (unchanged)
python3 -m backend.modules.regression.benchmark
python3 scripts/contract_manifest.py --check    # manifest OK
python3 -m pytest -q                            # whole tree: 233 passed
```

The suite lives at `tests/modules/regression/`, the path the work order assigns to
Subagent B; `tests/regression/README.md` (the pre-existing placeholder) is untouched.

## 8. Known limits

- Determinism depends on dataset ids: splits shuffle formulation ids. Committed fixtures
  and synthetic datasets use stable ids; a live dataset with random ids yields a new
  split when the project is rebuilt. The split itself is always recorded.
- Each `predict` / `predict_all` call loads the live dataset view through the source.
  With the in-memory WO-0001 mock this is cheap; a production adapter should index
  combinations or cache the view (`DatasetSource` is the single place to do so).
- Lasso reports no standard errors (no closed-form sampling variance).
- Adjusted R² is reported only where it is defined: with a small validation split
  (rows ≤ predictors + 1) it is `null`, and `holdout.adjusted_r2_macro` says so.
- `missing_policy` cannot impute categorical values (the contract has no mode policy);
  such rows are dropped with a warning. `PredictRequest` cannot express a missing
  factor value, so prediction treats missing/invalid inputs as 422.
- Sum-100 correction is opt-in and proportional; the default policy reports violations
  and never clips values.
- The engine keeps model versions in its own repository; integration must inject a
  shared repository if WO-0003 needs to see them.
