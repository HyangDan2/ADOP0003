/**
 * WO-0004 wire layer.
 *
 * `types.ts` is the frozen contract mirror and stays compatible with
 * `docs/architecture/API_SPEC.json`. Everything the Workbench needs beyond that mirror
 * (request DTOs, response DTOs, entity fields the skeleton did not list) lives here so a
 * contract reviewer can diff `types.ts` without noise.
 */

export * from './types';

import type {
  AlgorithmName,
  Combination,
  ConstraintType,
  DataValueType,
  DatasetFormat,
  DegreeComparison,
  EvaluationMetrics,
  ExclusionStatus,
  FactorLevel,
  FactorType,
  GenerationStrategy,
  ImportanceMethod,
  JobStepLog,
  MetricName,
  ModelLifecycleStatus,
  Measurement,
  NumericRange,
  PreprocessingEncoder,
  PromotionDecisionType,
  SnapshotCounts,
  UpdateStrategy,
  UpdateTriggerType,
} from './types';

// ---------------------------------------------------------------------------
// Project
// ---------------------------------------------------------------------------

export interface ProjectCreateInput {
  name: string;
  description?: string;
}

export interface ProjectUpdateInput {
  name?: string | null;
  description?: string | null;
  is_archived?: boolean | null;
}

// ---------------------------------------------------------------------------
// Schema (factors / responses)
// ---------------------------------------------------------------------------

export interface FactorLevelInput {
  label: string;
  description?: string;
  level_id?: string | null;
  order?: number;
}

export interface FactorCreateInput {
  name: string;
  factor_type: FactorType;
  display_name?: string | null;
  unit?: string | null;
  description?: string;
  levels?: FactorLevelInput[];
  range?: NumericRange | null;
  discrete_values?: number[];
  order?: number;
}

export interface FactorUpdateInput {
  name?: string | null;
  display_name?: string | null;
  unit?: string | null;
  description?: string | null;
  levels?: FactorLevelInput[] | null;
  range?: NumericRange | null;
  discrete_values?: number[] | null;
  order?: number | null;
}

export interface ResponseCreateInput {
  name: string;
  display_name?: string | null;
  unit?: string | null;
  constraint_type?: ConstraintType;
  min_value?: number | null;
  max_value?: number | null;
  group_id?: string | null;
  target_value?: number | null;
  description?: string;
  order?: number;
}

export interface ResponseUpdateInput {
  name?: string | null;
  display_name?: string | null;
  unit?: string | null;
  target_value?: number | null;
  description?: string | null;
  order?: number | null;
}

// ---------------------------------------------------------------------------
// Design (combinations / measurements)
// ---------------------------------------------------------------------------

export interface CombinationGenerateInput {
  strategy?: GenerationStrategy;
  max_combinations?: number;
  random_seed?: number;
  skip_existing?: boolean;
  keep_exclusions?: boolean;
}

export interface CombinationGenerateResult {
  project_id: string;
  strategy: GenerationStrategy;
  candidates: number;
  created: Combination[];
  skipped_existing: number;
  truncated: boolean;
  generated_at: string;
}

export interface CombinationUpdateInput {
  exclusion_status: ExclusionStatus;
  exclusion_reason?: string | null;
}

export interface CombinationBulkUpdateInput {
  combination_ids: string[];
  exclusion_status: ExclusionStatus;
  exclusion_reason?: string | null;
}

export interface CombinationBulkResult {
  updated: Combination[];
  not_found: string[];
}

export interface MeasurementCreateInput {
  response_id: string;
  value?: number | null;
  value_type?: DataValueType;
  repeats?: number[];
  timestamp?: string | null;
  source_note?: string;
  model_version_id?: string | null;
  missing_reason?: string | null;
}

export interface MeasurementUpdateInput {
  value?: number | null;
  repeats?: number[] | null;
  source_note?: string | null;
  missing_reason?: string | null;
}

export interface MeasurementBulkRow {
  combination_id: string;
  response_id: string;
  value?: number | null;
  value_type?: DataValueType;
  repeats?: number[];
  timestamp?: string | null;
  source_note?: string;
  model_version_id?: string | null;
  missing_reason?: string | null;
}

export interface MeasurementBulkCreateInput {
  rows: MeasurementBulkRow[];
  continue_on_error?: boolean;
}

export interface RowError {
  row_index: number;
  code: string;
  message: string;
}

export interface MeasurementBulkResult {
  committed: number;
  created: Measurement[];
  errors: RowError[];
}

// ---------------------------------------------------------------------------
// Datasets / snapshots
// ---------------------------------------------------------------------------

export interface DatasetImportInput {
  format: DatasetFormat;
  data_base64: string;
  column_mapping?: Record<string, string>;
  create_snapshot?: boolean;
  dry_run?: boolean;
}

export interface DatasetExportInput {
  format?: DatasetFormat;
  include_excluded?: boolean;
  include_predicted?: boolean;
}

export interface DatasetExportResult {
  project_id: string;
  format: DatasetFormat;
  filename: string;
  content_base64: string;
  sha256: string;
  row_count: number;
  exported_at: string;
}

export interface ValidationIssue {
  code: string;
  severity: 'error' | 'warning' | 'info';
  message: string;
  combination_id: string | null;
  response_id: string | null;
  factor_id: string | null;
  row_index: number | null;
  context: Record<string, unknown>;
}

export interface DatasetCoverage {
  factor_count: number;
  response_count: number;
  combination_count: number;
  included_combination_count: number;
  excluded_combination_count: number;
  measured_combinations: number;
  missing_combinations: number;
  actual_measurements: number;
  predicted_measurements: number;
  missing_measurements: number;
  responses_with_data: number;
}

export interface DatasetValidationReport {
  project_id: string;
  snapshot_id: string | null;
  checked_at: string;
  is_valid: boolean;
  error_count: number;
  warning_count: number;
  info_count: number;
  issues: ValidationIssue[];
  coverage: DatasetCoverage;
}

export interface DatasetSnapshot {
  snapshot_id: string;
  project_id: string;
  label: string;
  created_at: string;
  content_hash: string;
  counts: SnapshotCounts;
  parent_snapshot_id: string | null;
  storage_ref: string | null;
}

export interface DatasetImportResult {
  project_id: string;
  dry_run: boolean;
  imported_combinations: number;
  imported_measurements: number;
  skipped_rows: number;
  validation: DatasetValidationReport;
  snapshot: DatasetSnapshot | null;
}

export interface SnapshotCreateInput {
  label?: string;
  include_predicted?: boolean;
}

export interface SnapshotRestoreInput {
  create_backup_snapshot?: boolean;
  dry_run?: boolean;
}

export interface SnapshotRestoreResult {
  snapshot_id: string;
  project_id: string;
  dry_run: boolean;
  restored_combinations: number;
  restored_measurements: number;
  backup_snapshot_id: string | null;
  restored_at: string;
}

// ---------------------------------------------------------------------------
// Regression
// ---------------------------------------------------------------------------

export interface PreprocessingRequestInput {
  encoder?: PreprocessingEncoder;
  missing_policy?: 'drop' | 'impute_mean' | 'impute_median';
  standardize?: boolean;
  polynomial_degree?: number;
  include_interactions?: boolean;
  random_seed?: number;
}

export interface FitModelInput {
  response_ids: string[];
  algorithm?: AlgorithmName;
  snapshot_id?: string | null;
  test_size?: number;
  cv_folds?: number | null;
  preprocessing?: PreprocessingRequestInput;
  hyperparameters?: Record<string, unknown>;
  parent_model_version_id?: string | null;
}

export interface CoefficientTerm {
  term: string;
  response_id: string;
  coefficient: number;
  std_error: number | null;
}

export interface ModelCoefficients {
  intercept: Record<string, number>;
  terms: CoefficientTerm[];
  /** R1.1: same terms on the original factor scale; optional. */
  raw_terms?: Array<Record<string, unknown>> | null;
  computed_at: string;
}

export interface FeatureSchemaEntry {
  factor_id: string;
  name: string;
  display_name: string;
  factor_type: FactorType;
  unit: string | null;
  levels: FactorLevel[];
  range: NumericRange | null;
  columns: string[];
}

export interface ResponseSchemaEntry {
  response_id: string;
  name: string;
  display_name: string;
  unit: string | null;
  constraint_type: ConstraintType;
  min_value: number | null;
  max_value: number | null;
  group_id: string | null;
}

export interface FeatureStat {
  column: string;
  mean: number;
  std: number;
  min_value: number | null;
  max_value: number | null;
}

export interface PromotionDecision {
  decision: PromotionDecisionType;
  reason: string;
  decided_at: string;
  decided_by: string;
  compared_to_model_id: string | null;
  metric_name: string | null;
  metric_delta: number | null;
}

/** ModelVersion with the fields the regression registry actually returns. */
export interface ModelVersionFull {
  model_version_id: string;
  project_id: string;
  version_label: string;
  status: ModelLifecycleStatus;
  parent_model_version_id: string | null;
  snapshot_id: string | null;
  algorithm: AlgorithmName;
  preprocessing_config: {
    encoder: PreprocessingEncoder;
    missing_policy: 'drop' | 'impute_mean' | 'impute_median';
    standardize: boolean;
    polynomial_degree: number;
    include_interactions: boolean;
    random_seed: number;
  };
  degree_comparison: DegreeComparison | null;
  /** R1.1: engine diagnostics; optional. */
  training_diagnostics?: Record<string, unknown> | null;
  /** R1.1: strategy that produced this version; optional. */
  update_strategy?: string | null;
  evaluation_metrics: EvaluationMetrics | null;
  coefficients?: ModelCoefficients | null;
  hyperparameters?: Record<string, unknown>;
  promotion_decision?: PromotionDecision | null;
  feature_schema?: FeatureSchemaEntry[];
  response_schema?: ResponseSchemaEntry[];
  feature_stats?: FeatureStat[];
  artifact_path: string | null;
  trained_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface FeatureImportanceEntry {
  rank: number;
  feature_name: string;
  factor_id: string;
  importance: number;
  direction: 'positive' | 'negative' | 'mixed' | 'n/a';
}

export interface FeatureImportanceReport {
  model_version_id: string;
  method: ImportanceMethod;
  entries: FeatureImportanceEntry[];
  generated_at: string;
  note: string;
}

export interface FoldScore {
  fold: number;
  r2: number | null;
  rmse: number;
  n_test: number;
}

export interface EvaluationReport {
  model_version_id: string;
  snapshot_id: string | null;
  metrics: EvaluationMetrics;
  out_of_domain_rate: number;
  constraint_violation_rate: number;
  generated_at: string;
}

export interface PredictInput {
  combination_id?: string | null;
  factor_values?: Record<string, number | string> | null;
  response_ids?: string[] | null;
}

export interface BatchPredictInput {
  items: PredictInput[];
  batch_id?: string | null;
}

export interface ConstraintViolation {
  response_id: string;
  constraint_type: ConstraintType;
  message: string;
  value: number | null;
  min_value: number | null;
  max_value: number | null;
  group_id: string | null;
}

export interface OutOfDomainWarning {
  is_out_of_domain: boolean;
  factor_ids: string[];
  max_relative_distance: number | null;
  message: string;
}

export interface PredictionRecord {
  prediction_id: string;
  project_id: string;
  model_version_id: string;
  snapshot_id: string | null;
  combination_id: string | null;
  batch_id: string | null;
  input_values: Record<string, number | string>;
  predicted_values: Record<string, number>;
  out_of_domain_warning: OutOfDomainWarning | null;
  constraint_violation: ConstraintViolation[];
  /** R1.1: interval for a new observation, keyed by response_id; optional. */
  prediction_interval_lower?: Record<string, number> | null;
  prediction_interval_upper?: Record<string, number> | null;
  /** R1.1: interval for the model's mean response, keyed by response_id; optional. */
  confidence_interval_lower?: Record<string, number> | null;
  confidence_interval_upper?: Record<string, number> | null;
  /** R1.1: coverage level both interval families were built at, in (0, 1); optional. */
  interval_level?: number | null;
  /** R1.1: constraint handling applied per response; optional. */
  constraint_applied?: Record<string, string> | null;
  predicted_at: string;
}

export interface BatchPredictionResult {
  batch_id: string;
  records: PredictionRecord[];
  out_of_domain_count: number;
  constraint_violation_count: number;
  predicted_at: string;
}

export interface PredictionValidationResult {
  prediction_id: string;
  model_version_id: string;
  is_out_of_domain: boolean;
  out_of_domain_warning: OutOfDomainWarning | null;
  constraint_violation: ConstraintViolation[];
  within_specification: boolean;
  checked_at: string;
}

export interface ModelArtifact {
  model_version_id: string;
  format: 'json';
  serializer_version: string;
  checksum: string;
  created_at: string;
  payload: Record<string, unknown>;
}

// ---------------------------------------------------------------------------
// Adaptive
// ---------------------------------------------------------------------------

export interface UpdateRequestInput {
  trigger_type?: UpdateTriggerType;
  strategy?: UpdateStrategy;
  base_model_version_id?: string | null;
  auto_promote?: boolean;
  notes?: string;
  /** R1.1: client idempotency key (optional). */
  idempotency_key?: string | null;
  /** R1.1: exponential forgetting weight in (0, 1] (optional). */
  forgetting_factor?: number | null;
  /** R1.1: observations kept by a windowed run (optional). */
  window_size?: number | null;
  /** R1.1: step size of a gradient-based strategy (optional). */
  learning_rate?: number | null;
}

export interface JobError {
  code: string;
  message: string;
  detail: Record<string, unknown>;
}

export interface JobStepLogFull extends JobStepLog {
  detail?: Record<string, unknown>;
}

export interface UpdateJobFull {
  job_id: string;
  project_id: string;
  trigger_type: UpdateTriggerType;
  strategy: UpdateStrategy;
  status: 'QUEUED' | 'RUNNING' | 'SUCCEEDED' | 'FAILED' | 'CANCELLED';
  requested_by: string;
  requested_at: string;
  started_at: string | null;
  finished_at: string | null;
  base_model_version_id: string | null;
  snapshot_id: string | null;
  candidate_model_id: string | null;
  auto_promote: boolean;
  /** R1.1: request parameters recorded on the job; optional. */
  idempotency_key?: string | null;
  forgetting_factor?: number | null;
  window_size?: number | null;
  learning_rate?: number | null;
  progress: number;
  steps: JobStepLogFull[];
  notes: string;
  error?: JobError | null;
}

export interface ModelComparisonInput {
  model_ids: string[];
  metric?: MetricName;
  snapshot_id?: string | null;
}

export interface ModelComparisonRow {
  model_version_id: string;
  version_label: string;
  status: string;
  metric_value: number;
  rank: number;
  delta_to_best: number;
}

export interface ModelComparisonResult {
  metric: MetricName;
  snapshot_id: string | null;
  winner_model_id: string;
  rows: ModelComparisonRow[];
  compared_at: string;
  note: string;
}

export interface WeightDeltaEntry {
  term: string;
  response_id: string;
  base_coefficient: number;
  candidate_coefficient: number;
  delta: number;
  relative_delta: number | null;
}

export interface WeightDeltaReport {
  candidate_model_id: string;
  base_model_version_id: string;
  entries: WeightDeltaEntry[];
  l1_delta: number;
  l2_delta: number;
  max_abs_delta: number;
  summary: string;
  generated_at: string;
}

export interface CombinationImpactEntry {
  factor_id: string;
  factor_name: string;
  level_id: string | null;
  value: number | null;
  predicted_mean: number;
  effect: number;
  rank: number;
}

export interface CombinationImpactReport {
  model_version_id: string;
  response_id: string;
  entries: CombinationImpactEntry[];
  generated_at: string;
  note: string;
}

export interface PromoteModelInput {
  reason: string;
  expected_active_model_version_id?: string | null;
  force?: boolean;
}

export interface RejectModelInput {
  reason: string;
}

export interface RollbackModelInput {
  target_model_version_id: string;
  reason: string;
}

export interface RollbackResult {
  project_id: string;
  active_model_version_id: string;
  previous_active_model_version_id: string | null;
  archived_model_ids: string[];
  rolled_back_at: string;
}

// ---------------------------------------------------------------------------
// Misc
// ---------------------------------------------------------------------------

export interface HealthStatus {
  service: string;
  status: 'ok';
  contract_version: string;
  seeded: boolean;
  uptime_seconds: number;
}
