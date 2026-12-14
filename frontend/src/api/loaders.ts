/** Paged loaders and multi-step workflows built from the frozen API. */

import { api } from './client';
import type { ApiClient } from './client';
import type {
  BatchPredictionResult,
  DatasetSnapshot,
  MeasurementBulkRow,
  ModelVersionFull,
  UpdateJobFull,
} from './wire';
import type { Combination, Measurement, Page, ResponseEntity } from './types';

export interface LoadingWindow<T> {
  items: T[];
  total: number;
  truncated: boolean;
}

async function drain<T>(
  loader: (limit: number, offset: number) => Promise<Page<T>>,
  pageSize: number,
  cap: number,
): Promise<LoadingWindow<T>> {
  const items: T[] = [];
  let total = 0;
  let offset = 0;
  for (;;) {
    const page = await loader(pageSize, offset);
    total = page.total;
    items.push(...page.items);
    offset += page.items.length;
    if (page.items.length === 0) break;
    if (offset >= page.total) break;
    if (items.length >= cap) break;
  }
  return { items, total, truncated: items.length < total };
}

export function loadCombinations(
  client: ApiClient = api,
  projectId: string,
  cap = 20000,
): Promise<LoadingWindow<Combination>> {
  return drain((limit, offset) => client.combinations.query(projectId, { limit, offset }), 500, cap);
}

export function loadMeasurements(
  client: ApiClient = api,
  projectId: string,
  cap = 60000,
): Promise<LoadingWindow<Measurement>> {
  return drain((limit, offset) => client.measurements.query(projectId, { limit, offset }), 1000, cap);
}

export function loadModels(client: ApiClient = api, projectId: string): Promise<ModelVersionFull[]> {
  return drain((limit, offset) => client.models.list(projectId, { limit, offset }), 500, 1000).then(
    (window) => window.items,
  );
}

export function loadSnapshots(
  client: ApiClient = api,
  projectId: string,
): Promise<DatasetSnapshot[]> {
  return drain((limit, offset) => client.snapshots.list(projectId, { limit, offset }), 500, 1000).then(
    (window) => window.items,
  );
}

export function loadJobs(client: ApiClient = api, projectId: string): Promise<UpdateJobFull[]> {
  return drain((limit, offset) => client.jobs.list(projectId, { limit, offset }), 500, 1000).then(
    (window) => window.items,
  );
}

export interface PredictionRun {
  batch: BatchPredictionResult;
  rows: MeasurementBulkRow[];
  committed: number;
  errors: { row_index: number; code: string; message: string }[];
}

/**
 * Predicts the given combinations with one model and records the results as PREDICTED
 * measurements (never ACTUAL). `skip` holds cells that already carry a value.
 */
export async function predictIntoDataset(
  params: {
    projectId: string;
    modelId: string;
    combinationIds: string[];
    responses: ResponseEntity[];
    skip?: Set<string>;
    note?: string;
  },
  client: ApiClient = api,
): Promise<PredictionRun> {
  const { projectId, modelId, combinationIds, responses, skip, note } = params;
  const rows: MeasurementBulkRow[] = [];
  const responsesToRecord = responses;
  let batchResult: BatchPredictionResult | null = null;
  const chunkSize = 100;

  for (let index = 0; index < combinationIds.length; index += chunkSize) {
    const chunk = combinationIds.slice(index, index + chunkSize);
    const result = await client.models.batchPredict(modelId, {
      batch_id: `wo4-${Date.now()}-${index}`,
      items: chunk.map((combinationId) => ({ combination_id: combinationId })),
    });
    batchResult = result;
    for (const record of result.records) {
      if (!record.combination_id) continue;
      for (const response of responsesToRecord) {
        const value = record.predicted_values[response.response_id];
        if (value === undefined || value === null) continue;
        const key = `${record.combination_id}::${response.response_id}`;
        if (skip?.has(key)) continue;
        rows.push({
          combination_id: record.combination_id,
          response_id: response.response_id,
          value_type: 'PREDICTED',
          value,
          model_version_id: modelId,
          source_note: note ?? 'workbench prediction',
        });
      }
    }
  }

  let committed = 0;
  const errors: PredictionRun['errors'] = [];
  for (let index = 0; index < rows.length; index += 500) {
    const slice = rows.slice(index, index + 500);
    const result = await client.measurements.bulkCreate(projectId, {
      rows: slice,
      continue_on_error: true,
    });
    committed += result.committed;
    errors.push(...result.errors);
  }

  return {
    batch:
      batchResult ?? {
        batch_id: '',
        records: [],
        out_of_domain_count: 0,
        constraint_violation_count: 0,
        predicted_at: new Date().toISOString(),
      },
    rows,
    committed,
    errors,
  };
}

/** Splits an array into fixed-size chunks (batch endpoints cap their item count). */
export function chunk<T>(items: T[], size: number): T[][] {
  const chunks: T[][] = [];
  for (let index = 0; index < items.length; index += size) {
    chunks.push(items.slice(index, index + size));
  }
  return chunks;
}
