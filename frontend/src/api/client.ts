/**
 * Typed client over the frozen ADOP0003 API (contract R1.0, 57 operations).
 *
 * Every call goes to `/api/v1/...` on the same origin: the Vite dev server proxies it to
 * 127.0.0.1:8000 and the closed-network launcher serves the build from the FastAPI app.
 * There is no mock branch — the Workbench always reads and writes real project state.
 */

import type {
  BatchPredictInput,
  BatchPredictionResult,
  CombinationBulkResult,
  CombinationBulkUpdateInput,
  CombinationGenerateInput,
  CombinationGenerateResult,
  CombinationUpdateInput,
  DatasetExportInput,
  DatasetExportResult,
  DatasetImportInput,
  DatasetImportResult,
  DatasetSnapshot,
  DatasetValidationReport,
  EvaluationReport,
  FactorCreateInput,
  FactorUpdateInput,
  FeatureImportanceReport,
  FitModelInput,
  HealthStatus,
  MeasurementBulkCreateInput,
  MeasurementBulkResult,
  MeasurementCreateInput,
  MeasurementUpdateInput,
  ModelArtifact,
  ModelCoefficients,
  ModelComparisonInput,
  ModelComparisonResult,
  ModelVersionFull,
  PredictionRecord,
  PredictionValidationResult,
  ProjectCreateInput,
  ProjectUpdateInput,
  PromoteModelInput,
  RejectModelInput,
  ResponseCreateInput,
  ResponseUpdateInput,
  RollbackModelInput,
  RollbackResult,
  SnapshotCreateInput,
  SnapshotRestoreInput,
  SnapshotRestoreResult,
  UpdateJobFull,
  UpdateRequestInput,
  WeightDeltaReport,
} from './wire';
import { API_PREFIX } from './wire';
import type {
  Combination,
  ErrorCode,
  ErrorResponse,
  Factor,
  Measurement,
  Page,
  Project,
  ProjectDetail,
  ProjectSummary,
  ResponseEntity,
  ServiceMeta,
} from './types';

export class ApiError extends Error {
  readonly code: ErrorCode | 'NETWORK_ERROR';
  readonly status: number;
  readonly details: ErrorResponse['details'];

  constructor(
    code: ErrorCode | 'NETWORK_ERROR',
    message: string,
    status: number,
    details: ErrorResponse['details'] = [],
  ) {
    super(message);
    this.name = 'ApiError';
    this.code = code;
    this.status = status;
    this.details = details;
  }
}

export function isApiError(cause: unknown): cause is ApiError {
  return cause instanceof ApiError;
}

export function errorMessage(cause: unknown): string {
  if (isApiError(cause)) {
    return cause.message;
  }
  if (cause instanceof Error) {
    return cause.message;
  }
  return '알 수 없는 오류가 발생했습니다.';
}

type QueryValue = string | number | boolean | null | undefined;

export function queryString(params: Record<string, QueryValue> = {}): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue;
    search.set(key, String(value));
  }
  const serialized = search.toString();
  return serialized ? `?${serialized}` : '';
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_PREFIX}${path}`, {
      ...init,
      headers: {
        Accept: 'application/json',
        ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
        ...(init?.headers ?? {}),
      },
    });
  } catch {
    throw new ApiError(
      'NETWORK_ERROR',
      'API 서버에 연결하지 못했습니다. 백엔드 실행 상태를 확인하세요.',
      0,
    );
  }
  if (!response.ok) {
    let body: ErrorResponse | null = null;
    try {
      body = (await response.json()) as ErrorResponse;
    } catch {
      body = null;
    }
    throw new ApiError(
      body?.code ?? 'INTERNAL_ERROR',
      body?.message ?? `요청이 실패했습니다 (HTTP ${response.status})`,
      response.status,
      body?.details ?? [],
    );
  }
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

function post<T>(path: string, body?: unknown): Promise<T> {
  return request<T>(path, {
    method: 'POST',
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
}

function patch<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, { method: 'PATCH', body: JSON.stringify(body) });
}

function remove(path: string): Promise<void> {
  return request<void>(path, { method: 'DELETE' });
}

function get<T>(path: string, params?: Record<string, QueryValue>): Promise<T> {
  return request<T>(`${path}${queryString(params)}`);
}

export const api = {
  /** meta_get */
  meta: () => get<ServiceMeta>('/meta'),
  /** health_get */
  health: () => get<HealthStatus>('/health'),

  projects: {
    /** projects_list */
    list: (params: { limit?: number; offset?: number; include_archived?: boolean } = {}) =>
      get<Page<ProjectSummary>>('/projects', params),
    /** projects_create */
    create: (body: ProjectCreateInput) => post<Project>('/projects', body),
    /** projects_get */
    get: (projectId: string) => get<Project>(`/projects/${projectId}`),
    /** projects_get_detail */
    detail: (projectId: string) => get<ProjectDetail>(`/projects/${projectId}/detail`),
    /** projects_update */
    update: (projectId: string, body: ProjectUpdateInput) =>
      patch<Project>(`/projects/${projectId}`, body),
    /** projects_delete */
    remove: (projectId: string) => remove(`/projects/${projectId}`),
  },

  factors: {
    /** factors_list */
    list: (projectId: string) => get<Factor[]>(`/projects/${projectId}/factors`),
    /** factors_create */
    create: (projectId: string, body: FactorCreateInput) =>
      post<Factor>(`/projects/${projectId}/factors`, body),
    /** factors_update */
    update: (factorId: string, body: FactorUpdateInput) =>
      patch<Factor>(`/factors/${factorId}`, body),
    /** factors_delete */
    remove: (factorId: string) => remove(`/factors/${factorId}`),
  },

  responses: {
    /** responses_list */
    list: (projectId: string) => get<ResponseEntity[]>(`/projects/${projectId}/responses`),
    /** responses_create */
    create: (projectId: string, body: ResponseCreateInput) =>
      post<ResponseEntity>(`/projects/${projectId}/responses`, body),
    /** responses_update */
    update: (responseId: string, body: ResponseUpdateInput) =>
      patch<ResponseEntity>(`/responses/${responseId}`, body),
    /** responses_delete */
    remove: (responseId: string) => remove(`/responses/${responseId}`),
  },

  combinations: {
    /** combinations_query */
    query: (
      projectId: string,
      params: {
        limit?: number;
        offset?: number;
        exclusion_status?: string;
        search?: string;
      } = {},
    ) => get<Page<Combination>>(`/projects/${projectId}/combinations`, params),
    /** combinations_generate */
    generate: (projectId: string, body: CombinationGenerateInput) =>
      post<CombinationGenerateResult>(`/projects/${projectId}/combinations/generate`, body),
    /** combinations_get */
    get: (combinationId: string) => get<Combination>(`/combinations/${combinationId}`),
    /** combinations_update */
    update: (combinationId: string, body: CombinationUpdateInput) =>
      patch<Combination>(`/combinations/${combinationId}`, body),
    /** combinations_bulk_update */
    bulkUpdate: (body: CombinationBulkUpdateInput) =>
      post<CombinationBulkResult>('/combinations/bulk-update', body),
    /** combinations_delete */
    remove: (combinationId: string) => remove(`/combinations/${combinationId}`),
  },

  measurements: {
    /** measurements_query */
    query: (
      projectId: string,
      params: {
        response_id?: string;
        value_type?: string;
        limit?: number;
        offset?: number;
      } = {},
    ) => get<Page<Measurement>>(`/projects/${projectId}/measurements`, params),
    /** measurements_create */
    create: (combinationId: string, body: MeasurementCreateInput) =>
      post<Measurement>(`/combinations/${combinationId}/measurements`, body),
    /** measurements_bulk_create */
    bulkCreate: (projectId: string, body: MeasurementBulkCreateInput) =>
      post<MeasurementBulkResult>(`/projects/${projectId}/measurements/bulk`, body),
    /** measurements_update */
    update: (measurementId: string, body: MeasurementUpdateInput) =>
      patch<Measurement>(`/measurements/${measurementId}`, body),
    /** measurements_delete */
    remove: (measurementId: string) => remove(`/measurements/${measurementId}`),
  },

  datasets: {
    /** dataset_import */
    import: (projectId: string, body: DatasetImportInput) =>
      post<DatasetImportResult>(`/projects/${projectId}/dataset/import`, body),
    /** dataset_export */
    export: (projectId: string, body: DatasetExportInput) =>
      post<DatasetExportResult>(`/projects/${projectId}/dataset/export`, body),
    /** dataset_validate */
    validate: (projectId: string, snapshotId?: string | null) =>
      get<DatasetValidationReport>(`/projects/${projectId}/dataset/validate`, {
        snapshot_id: snapshotId ?? undefined,
      }),
  },

  snapshots: {
    /** snapshots_list */
    list: (projectId: string, params: { limit?: number; offset?: number } = {}) =>
      get<Page<DatasetSnapshot>>(`/projects/${projectId}/snapshots`, params),
    /** snapshots_create */
    create: (projectId: string, body: SnapshotCreateInput = {}) =>
      post<DatasetSnapshot>(`/projects/${projectId}/snapshots`, body),
    /** snapshots_get */
    get: (snapshotId: string) => get<DatasetSnapshot>(`/snapshots/${snapshotId}`),
    /** snapshots_restore */
    restore: (snapshotId: string, body: SnapshotRestoreInput = {}) =>
      post<SnapshotRestoreResult>(`/snapshots/${snapshotId}/restore`, body),
  },

  models: {
    /** models_list */
    list: (
      projectId: string,
      params: { status?: string; limit?: number; offset?: number } = {},
    ) => get<Page<ModelVersionFull>>(`/projects/${projectId}/models`, params),
    /** models_fit */
    fit: (projectId: string, body: FitModelInput) =>
      post<ModelVersionFull>(`/projects/${projectId}/models/fit`, body),
    /** models_get */
    get: (modelId: string) => get<ModelVersionFull>(`/models/${modelId}`),
    /** models_get_coefficients */
    coefficients: (modelId: string) =>
      get<ModelCoefficients>(`/models/${modelId}/coefficients`),
    /** models_get_feature_importance */
    featureImportance: (modelId: string, method: 'coefficient' | 'permutation' | 'impurity' = 'coefficient') =>
      get<FeatureImportanceReport>(`/models/${modelId}/feature-importance`, { method }),
    /** models_predict */
    predict: (modelId: string, combinationId: string, responseIds?: string[]) =>
      post<PredictionRecord>(`/models/${modelId}/predict`, {
        combination_id: combinationId,
        ...(responseIds ? { response_ids: responseIds } : {}),
      }),
    /** models_batch_predict */
    batchPredict: (modelId: string, body: BatchPredictInput) =>
      post<BatchPredictionResult>(`/models/${modelId}/predict/batch`, body),
    /** models_evaluate */
    evaluate: (modelId: string, body: { test_size?: number; cv_folds?: number | null; random_seed?: number } = {}) =>
      post<EvaluationReport>(`/models/${modelId}/evaluate`, body),
    /** models_serialize */
    serialize: (modelId: string) => post<ModelArtifact>(`/models/${modelId}/serialize`),
    /** models_deserialize */
    deserialize: (body: { artifact: ModelArtifact; project_id: string; version_label?: string | null }) =>
      post<ModelVersionFull>('/models/deserialize', body),
    /** adaptive_compare_models */
    compare: (body: ModelComparisonInput) =>
      post<ModelComparisonResult>('/models/compare', body),
    /** adaptive_weight_delta */
    weightDelta: (
      candidateId: string,
      baseModelId: string,
      params: { response_id?: string; top_n?: number } = {},
    ) =>
      get<WeightDeltaReport>(`/models/${candidateId}/weight-delta`, {
        base_model_version_id: baseModelId,
        ...params,
      }),
    /** adaptive_combination_impact */
    impact: (
      modelId: string,
      responseId: string,
      params: { factor_id?: string; top_n?: number; strategy?: 'main_effect' | 'range_sweep' } = {},
    ) =>
      get<import('./wire').CombinationImpactReport>(`/models/${modelId}/combination-impact`, {
        response_id: responseId,
        ...params,
      }),
    /** adaptive_validate_candidate */
    validateCandidate: (modelId: string) =>
      post<ModelVersionFull>(`/models/${modelId}/validate`),
    /** adaptive_promote_model */
    promote: (modelId: string, body: PromoteModelInput) =>
      post<ModelVersionFull>(`/models/${modelId}/promote`, body),
    /** adaptive_reject_model */
    reject: (modelId: string, body: RejectModelInput) =>
      post<ModelVersionFull>(`/models/${modelId}/reject`, body),
    /** adaptive_rollback_model */
    rollback: (projectId: string, body: RollbackModelInput) =>
      post<RollbackResult>(`/projects/${projectId}/models/rollback`, body),
  },

  predictions: {
    /** predictions_get */
    get: (predictionId: string) => get<PredictionRecord>(`/predictions/${predictionId}`),
    /** predictions_validate */
    validate: (predictionId: string) =>
      post<PredictionValidationResult>(`/predictions/${predictionId}/validate`),
  },

  jobs: {
    /** adaptive_update_history */
    list: (projectId: string, params: { limit?: number; offset?: number } = {}) =>
      get<{ items: UpdateJobFull[]; total: number; limit: number; offset: number }>(
        `/projects/${projectId}/update-jobs`,
        params,
      ),
    /** adaptive_request_update */
    request: (projectId: string, body: UpdateRequestInput) =>
      post<UpdateJobFull>(`/projects/${projectId}/update-jobs`, body),
    /** adaptive_job_status */
    status: (jobId: string) => get<UpdateJobFull>(`/update-jobs/${jobId}`),
    /** adaptive_train_candidate */
    train: (jobId: string) => post<UpdateJobFull>(`/update-jobs/${jobId}/train`),
  },
};

export type ApiClient = typeof api;
