/** Typed client over the frozen ADOP0003 API (contract R1.0). */

import { fixtureApi } from './fixtures';
import type {
  Combination,
  ErrorCode,
  ErrorResponse,
  ModelVersion,
  Page,
  ProjectDetail,
  ProjectSummary,
  ServiceMeta,
  UpdateJob,
} from './types';
import { API_PREFIX } from './types';

const rawFlag = (import.meta.env.VITE_USE_FIXTURES ?? 'false').toString().toLowerCase();
export const FIXTURE_MODE = rawFlag === 'true' || rawFlag === '1';

export class ApiError extends Error {
  readonly code: ErrorCode | 'NETWORK_ERROR';
  readonly status: number;
  readonly details: ErrorResponse['details'];

  constructor(code: ErrorCode | 'NETWORK_ERROR', message: string, status: number, details: ErrorResponse['details'] = []) {
    super(message);
    this.name = 'ApiError';
    this.code = code;
    this.status = status;
    this.details = details;
  }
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
  } catch (cause) {
    throw new ApiError('NETWORK_ERROR', 'API 서버에 연결하지 못했습니다.', 0);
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
      body?.message ?? `요청이 실패했습니다 (${response.status})`,
      response.status,
      body?.details ?? [],
    );
  }
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

export const api = {
  fixtureMode: FIXTURE_MODE,
  getMeta(): Promise<ServiceMeta> {
    return FIXTURE_MODE ? fixtureApi.meta() : request<ServiceMeta>('/meta');
  },
  listProjects(): Promise<Page<ProjectSummary>> {
    return FIXTURE_MODE ? fixtureApi.listProjects() : request<Page<ProjectSummary>>('/projects');
  },
  getProjectDetail(projectId: string): Promise<ProjectDetail> {
    return FIXTURE_MODE
      ? fixtureApi.getProjectDetail(projectId)
      : request<ProjectDetail>(`/projects/${projectId}/detail`);
  },
  listCombinations(projectId: string, limit = 50, offset = 0): Promise<Page<Combination>> {
    return FIXTURE_MODE
      ? fixtureApi.listCombinations(projectId, limit, offset)
      : request<Page<Combination>>(
          `/projects/${projectId}/combinations?limit=${limit}&offset=${offset}`,
        );
  },
  listModels(projectId: string): Promise<Page<ModelVersion>> {
    return FIXTURE_MODE
      ? fixtureApi.listModels(projectId)
      : request<Page<ModelVersion>>(`/projects/${projectId}/models`);
  },
  listJobs(projectId: string): Promise<Page<UpdateJob>> {
    return FIXTURE_MODE
      ? fixtureApi.listJobs(projectId)
      : request<Page<UpdateJob>>(`/projects/${projectId}/update-jobs`);
  },
};
