/** Fixture-backed data source for offline UI work (WO-0004). */

import type {
  Combination,
  Factor,
  ModelVersion,
  Page,
  Project,
  ProjectDetail,
  ProjectSummary,
  ResponseEntity,
  ServiceMeta,
  SnapshotCounts,
  UpdateJob,
} from './types';
import { CONTRACT_VERSION } from './types';

interface FixturesDocument {
  contract_version: string;
  project: Project;
  active_model_version_id: string | null;
  factors: Factor[];
  responses: ResponseEntity[];
  combinations: Combination[];
  models: ModelVersion[];
  update_jobs: UpdateJob[];
}

let cache: Promise<FixturesDocument> | null = null;

export function loadFixtures(): Promise<FixturesDocument> {
  if (!cache) {
    cache = fetch('/fixtures/fixtures.json').then((response) => {
      if (!response.ok) {
        throw new Error(`fixtures unavailable (${response.status})`);
      }
      return response.json() as Promise<FixturesDocument>;
    });
  }
  return cache;
}

function countsOf(document: FixturesDocument): SnapshotCounts {
  const excluded = document.combinations.filter(
    (item) => item.exclusion_status === 'excluded',
  ).length;
  return {
    factor_count: document.factors.length,
    response_count: document.responses.length,
    combination_count: document.combinations.length,
    included_combination_count: document.combinations.length - excluded,
    excluded_combination_count: excluded,
    measurement_total: 0,
    measurement_actual: 0,
    measurement_predicted: 0,
    measurement_missing: 0,
  };
}

export const fixtureApi = {
  async meta(): Promise<ServiceMeta> {
    return {
      service: 'ADOP0003-AMRE',
      contract_version: CONTRACT_VERSION,
      schema_version: '1.0.0',
      api_version: 'v1',
      openapi_version: '3.1.0',
      server_time: new Date().toISOString(),
      closed_network: true,
    };
  },

  async listProjects(): Promise<Page<ProjectSummary>> {
    const document = await loadFixtures();
    const summary: ProjectSummary = {
      project_id: document.project.project_id,
      name: document.project.name,
      description: document.project.description,
      is_archived: document.project.is_archived,
      factor_count: document.factors.length,
      response_count: document.responses.length,
      combination_count: document.combinations.length,
      included_combination_count: document.combinations.length - 1,
      actual_measurement_count: 148,
      active_model_version_id: document.active_model_version_id,
      updated_at: document.project.updated_at,
    };
    return { items: [summary], total: 1, limit: 50, offset: 0 };
  },

  async getProjectDetail(projectId: string): Promise<ProjectDetail> {
    const document = await loadFixtures();
    if (projectId !== document.project.project_id) {
      throw new Error('fixture project not found');
    }
    return {
      project: document.project,
      factors: document.factors,
      responses: document.responses,
      active_model_version_id: document.active_model_version_id,
      counts: countsOf(document),
    };
  },

  async listCombinations(projectId: string, limit: number, offset: number): Promise<Page<Combination>> {
    const document = await loadFixtures();
    if (projectId !== document.project.project_id) {
      return { items: [], total: 0, limit, offset };
    }
    return {
      items: document.combinations.slice(offset, offset + limit),
      total: document.combinations.length,
      limit,
      offset,
    };
  },

  async listModels(projectId: string): Promise<Page<ModelVersion>> {
    const document = await loadFixtures();
    const items = document.models.filter((model) => model.project_id === projectId);
    return { items, total: items.length, limit: 50, offset: 0 };
  },

  async listJobs(projectId: string): Promise<Page<UpdateJob>> {
    const document = await loadFixtures();
    const items = document.update_jobs.filter((job) => job.project_id === projectId);
    return { items, total: items.length, limit: 50, offset: 0 };
  },
};
