/**
 * Frozen wire types for the ADOP0003 contract (R1.0 + the additive R1.1 revision).
 *
 * This file mirrors backend/core/contracts. `tests/contract.test.ts` compares every
 * enum below with docs/architecture/API_SPEC.json, so a contract revision fails the
 * frontend test suite until this file follows.
 *
 * R1.1 only adds optional fields and enum members (ADOP0003-CO-0003): every R1.0
 * payload still satisfies these types, and every R1.1 addition is optional.
 *
 * WO-0004 may extend UI-only types, but must not rename or reshape these.
 */

export const CONTRACT_VERSION = 'R1.0' as const;
export const CONTRACT_REVISION = 'R1.1' as const;
export const API_PREFIX = '/api/v1' as const;

export const FactorType = {
  CATEGORICAL: 'categorical',
  CONTINUOUS: 'continuous',
} as const;
export type FactorType = (typeof FactorType)[keyof typeof FactorType];

export const ExclusionStatus = {
  INCLUDED: 'included',
  EXCLUDED: 'excluded',
} as const;
export type ExclusionStatus = (typeof ExclusionStatus)[keyof typeof ExclusionStatus];

export const ConstraintType = {
  CONTINUOUS: 'continuous',
  BOUNDED: 'bounded',
  PERCENTAGE_0_100: 'percentage_0_100',
  SUM_100_GROUP: 'sum_100_group',
} as const;
export type ConstraintType = (typeof ConstraintType)[keyof typeof ConstraintType];

export const DataValueType = {
  ACTUAL: 'ACTUAL',
  PREDICTED: 'PREDICTED',
  MISSING: 'MISSING',
} as const;
export type DataValueType = (typeof DataValueType)[keyof typeof DataValueType];

export const ModelLifecycleStatus = {
  CANDIDATE: 'CANDIDATE',
  VALIDATED: 'VALIDATED',
  ACTIVE: 'ACTIVE',
  REJECTED: 'REJECTED',
  ARCHIVED: 'ARCHIVED',
} as const;
export type ModelLifecycleStatus = (typeof ModelLifecycleStatus)[keyof typeof ModelLifecycleStatus];

export const AlgorithmName = {
  OLS: 'ols',
  RIDGE: 'ridge',
  LASSO: 'lasso',
  /** R1.1 robust-regression candidate (WO-R11-0002). */
  HUBER: 'huber',
} as const;
export type AlgorithmName = (typeof AlgorithmName)[keyof typeof AlgorithmName];

export const PreprocessingEncoder = {
  ONE_HOT: 'one_hot',
  ORDINAL: 'ordinal',
} as const;
export type PreprocessingEncoder = (typeof PreprocessingEncoder)[keyof typeof PreprocessingEncoder];

export const ImportanceMethod = {
  COEFFICIENT: 'coefficient',
  PERMUTATION: 'permutation',
  IMPURITY: 'impurity',
} as const;
export type ImportanceMethod = (typeof ImportanceMethod)[keyof typeof ImportanceMethod];

export const GenerationStrategy = {
  FULL_FACTORIAL: 'full_factorial',
  RANDOM: 'random',
  LATIN_HYPERCUBE: 'latin_hypercube',
  CUSTOM: 'custom',
} as const;
export type GenerationStrategy = (typeof GenerationStrategy)[keyof typeof GenerationStrategy];

export const MetricName = {
  RMSE: 'rmse',
  MAE: 'mae',
  R2: 'r2',
  MAPE: 'mape',
} as const;
export type MetricName = (typeof MetricName)[keyof typeof MetricName];

export const ValidationSplitMethod = {
  GROUP_BY_FORMULATION: 'group_by_formulation',
} as const;
export type ValidationSplitMethod =
  (typeof ValidationSplitMethod)[keyof typeof ValidationSplitMethod];

export const PolynomialDegreeDecision = {
  ADOPTED: 'adopted',
  RETAINED: 'retained',
} as const;
export type PolynomialDegreeDecision =
  (typeof PolynomialDegreeDecision)[keyof typeof PolynomialDegreeDecision];

export const ImpactStrategy = {
  MAIN_EFFECT: 'main_effect',
  RANGE_SWEEP: 'range_sweep',
} as const;
export type ImpactStrategy = (typeof ImpactStrategy)[keyof typeof ImpactStrategy];

export const UpdateTriggerType = {
  MANUAL: 'manual',
  SCHEDULED: 'scheduled',
  DATA_THRESHOLD: 'data_threshold',
  DRIFT_DETECTED: 'drift_detected',
  PERFORMANCE_DEGRADATION: 'performance_degradation',
  API: 'api',
} as const;
export type UpdateTriggerType = (typeof UpdateTriggerType)[keyof typeof UpdateTriggerType];

export const UpdateStrategy = {
  FULL_RETRAIN: 'full_retrain',
  INCREMENTAL: 'incremental',
  WINDOWED: 'windowed',
  CHALLENGER: 'challenger',
  /** R1.1 recursive least squares (WO-R11-0001). */
  RLS: 'rls',
  /** R1.1 SGD with a forgetting weight (WO-R11-0001). */
  FORGETTING_SGD: 'forgetting_sgd',
} as const;
export type UpdateStrategy = (typeof UpdateStrategy)[keyof typeof UpdateStrategy];

export const JobStatus = {
  QUEUED: 'QUEUED',
  RUNNING: 'RUNNING',
  SUCCEEDED: 'SUCCEEDED',
  FAILED: 'FAILED',
  CANCELLED: 'CANCELLED',
} as const;
export type JobStatus = (typeof JobStatus)[keyof typeof JobStatus];

export const JobStep = {
  VALIDATE_INPUT: 'validate_input',
  BUILD_SNAPSHOT: 'build_snapshot',
  TRAIN_CANDIDATE: 'train_candidate',
  EVALUATE_CANDIDATE: 'evaluate_candidate',
  COMPARE_MODELS: 'compare_models',
  VALIDATE_CANDIDATE: 'validate_candidate',
  PROMOTE: 'promote',
  REJECT: 'reject',
  FINALIZE: 'finalize',
} as const;
export type JobStep = (typeof JobStep)[keyof typeof JobStep];

export const StepStatus = {
  PENDING: 'PENDING',
  RUNNING: 'RUNNING',
  SUCCEEDED: 'SUCCEEDED',
  FAILED: 'FAILED',
  SKIPPED: 'SKIPPED',
} as const;
export type StepStatus = (typeof StepStatus)[keyof typeof StepStatus];

export const ValidationSeverity = {
  ERROR: 'error',
  WARNING: 'warning',
  INFO: 'info',
} as const;
export type ValidationSeverity = (typeof ValidationSeverity)[keyof typeof ValidationSeverity];

export const DatasetFormat = {
  CSV: 'csv',
  XLSX: 'xlsx',
  JSON: 'json',
} as const;
export type DatasetFormat = (typeof DatasetFormat)[keyof typeof DatasetFormat];

export const PromotionDecisionType = {
  PROMOTED: 'promoted',
  REJECTED: 'rejected',
  HELD: 'held',
} as const;
export type PromotionDecisionType = (typeof PromotionDecisionType)[keyof typeof PromotionDecisionType];

export const ErrorCode = {
  VALIDATION_ERROR: 'VALIDATION_ERROR',
  NOT_FOUND: 'NOT_FOUND',
  CONFLICT: 'CONFLICT',
  IMMUTABLE_RESOURCE: 'IMMUTABLE_RESOURCE',
  CONSTRAINT_VIOLATION: 'CONSTRAINT_VIOLATION',
  VALUE_TYPE_MIXING: 'VALUE_TYPE_MIXING',
  INVALID_STATE_TRANSITION: 'INVALID_STATE_TRANSITION',
  OUT_OF_DOMAIN: 'OUT_OF_DOMAIN',
  MODEL_NOT_ACTIVE: 'MODEL_NOT_ACTIVE',
  SNAPSHOT_MISMATCH: 'SNAPSHOT_MISMATCH',
  INSUFFICIENT_DATA: 'INSUFFICIENT_DATA',
  IMPORT_FORMAT_ERROR: 'IMPORT_FORMAT_ERROR',
  ARTIFACT_UNAVAILABLE: 'ARTIFACT_UNAVAILABLE',
  PAYLOAD_TOO_LARGE: 'PAYLOAD_TOO_LARGE',
  INTERNAL_ERROR: 'INTERNAL_ERROR',
} as const;
export type ErrorCode = (typeof ErrorCode)[keyof typeof ErrorCode];

// ---------------------------------------------------------------------------
// Entities (wire shapes)
// ---------------------------------------------------------------------------

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface NumericRange {
  min: number;
  max: number;
  step: number | null;
}

export interface FactorLevel {
  level_id: string;
  factor_id: string;
  label: string;
  description: string;
  order: number;
}

export interface Factor {
  factor_id: string;
  project_id: string;
  name: string;
  display_name: string;
  factor_type: FactorType;
  unit: string | null;
  description: string;
  levels: FactorLevel[];
  range: NumericRange | null;
  discrete_values: number[];
  order: number;
  created_at: string;
  updated_at: string;
}

export interface ResponseEntity {
  response_id: string;
  project_id: string;
  name: string;
  display_name: string;
  unit: string | null;
  constraint_type: ConstraintType;
  min_value: number | null;
  max_value: number | null;
  group_id: string | null;
  target_value: number | null;
  description: string;
  order: number;
  created_at: string;
  updated_at: string;
}

export interface Combination {
  combination_id: string;
  project_id: string;
  factor_values: Record<string, number | string>;
  exclusion_status: ExclusionStatus;
  exclusion_reason: string | null;
  created_at: string;
  updated_at: string;
}

export interface Measurement {
  measurement_id: string;
  project_id: string;
  combination_id: string;
  response_id: string;
  value_type: DataValueType;
  value: number | null;
  repeats: number[];
  timestamp: string;
  source_note: string;
  model_version_id: string | null;
  missing_reason: string | null;
  created_at: string;
}

export interface SnapshotCounts {
  factor_count: number;
  response_count: number;
  combination_count: number;
  included_combination_count: number;
  excluded_combination_count: number;
  measurement_total: number;
  measurement_actual: number;
  measurement_predicted: number;
  measurement_missing: number;
}

export interface Project {
  project_id: string;
  name: string;
  description: string;
  is_archived: boolean;
  schema_version: string;
  contract_version: string;
  created_at: string;
  updated_at: string;
}

export interface ProjectSummary {
  project_id: string;
  name: string;
  description: string;
  is_archived: boolean;
  factor_count: number;
  response_count: number;
  combination_count: number;
  included_combination_count: number;
  actual_measurement_count: number;
  active_model_version_id: string | null;
  updated_at: string;
}

export interface ProjectDetail {
  project: Project;
  factors: Factor[];
  responses: ResponseEntity[];
  active_model_version_id: string | null;
  counts: SnapshotCounts;
}

export interface ResponseMetrics {
  response_id: string;
  r2: number | null;
  rmse: number;
  mae: number | null;
  mape: number | null;
  n_train: number;
  n_test: number;
}

export interface EvaluationMetrics {
  response_metrics: Record<string, ResponseMetrics>;
  r2_macro: number | null;
  /** R1.1: macro mean of per-response adjusted R² (optional). */
  adjusted_r2_macro?: number | null;
  rmse_macro: number | null;
  /** R1.1: share of scored predictions outside its constraint, 0..1 (optional). */
  constraint_violation_rate?: number | null;
  /** R1.1: empirical out-of-sample coverage of the reported intervals, 0..1 (optional). */
  interval_coverage?: number | null;
  cv_folds: number | null;
  cv_r2_mean: number | null;
  cv_rmse_mean: number | null;
  evaluated_at: string;
  snapshot_id: string | null;
}

export interface PreprocessingConfig {
  encoder: PreprocessingEncoder;
  missing_policy: 'drop' | 'impute_mean' | 'impute_median';
  standardize: boolean;
  /** 1 = 1차항(기본), 2 = 연속형 인자의 2차항 */
  polynomial_degree: number;
  include_interactions: boolean;
  random_seed: number;
}

export interface DegreeComparison {
  metric: MetricName;
  split_method: ValidationSplitMethod;
  formulation_key: string;
  compared_degrees: number[];
  validation_error: Record<string, number | null>;
  selected_degree: number;
  decision: PolynomialDegreeDecision;
  reason: string;
}

export interface ModelVersion {
  model_version_id: string;
  project_id: string;
  version_label: string;
  status: ModelLifecycleStatus;
  parent_model_version_id: string | null;
  snapshot_id: string | null;
  algorithm: AlgorithmName;
  preprocessing_config: PreprocessingConfig;
  degree_comparison: DegreeComparison | null;
  /** R1.1: engine diagnostics (VIF, residual/outlier summary, warnings); optional. */
  training_diagnostics?: Record<string, unknown> | null;
  /** R1.1: strategy that produced this version (an UpdateStrategy wire value); optional. */
  update_strategy?: string | null;
  evaluation_metrics: EvaluationMetrics | null;
  artifact_path: string | null;
  trained_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface JobStepLog {
  step: JobStep;
  status: StepStatus;
  started_at: string | null;
  finished_at: string | null;
  message: string;
}

export interface UpdateJob {
  job_id: string;
  project_id: string;
  trigger_type: UpdateTriggerType;
  strategy: UpdateStrategy;
  status: JobStatus;
  requested_by: string;
  requested_at: string;
  started_at: string | null;
  finished_at: string | null;
  base_model_version_id: string | null;
  snapshot_id: string | null;
  candidate_model_id: string | null;
  auto_promote: boolean;
  /** R1.1: client idempotency key recorded on the job (optional). */
  idempotency_key?: string | null;
  /** R1.1: exponential forgetting weight in (0, 1] (optional). */
  forgetting_factor?: number | null;
  /** R1.1: observations kept by a windowed run (optional). */
  window_size?: number | null;
  /** R1.1: step size of a gradient-based strategy (optional). */
  learning_rate?: number | null;
  progress: number;
  steps: JobStepLog[];
  notes: string;
}

export interface ServiceMeta {
  service: string;
  contract_version: string;
  schema_version: string;
  api_version: string;
  openapi_version: string;
  server_time: string;
  closed_network: boolean;
}

export interface ErrorDetail {
  field: string | null;
  reason: string;
}

export interface ErrorResponse {
  code: ErrorCode;
  message: string;
  details: ErrorDetail[];
  request_id: string | null;
  timestamp: string;
  contract_version: string;
}
