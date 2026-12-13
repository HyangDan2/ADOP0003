import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, api, errorMessage, isApiError, queryString } from '../src/api/client';
import { predictIntoDataset } from '../src/api/loaders';
import type { ApiClient } from '../src/api/client';
import type { ResponseEntity } from '../src/api/types';

function mockFetch(handler: (url: string, init?: RequestInit) => Response) {
  const spy = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) =>
    handler(String(input), init),
  );
  vi.stubGlobal('fetch', spy);
  return spy;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('typed API client', () => {
  it('builds query strings without empty values', () => {
    expect(queryString({ limit: 50, offset: 0, search: '', status: null })).toBe('?limit=50&offset=0');
    expect(queryString({})).toBe('');
  });

  it('calls the frozen /api/v1 path with JSON headers and body', async () => {
    const spy = mockFetch(
      () =>
        new Response(JSON.stringify({ project_id: 'prj_1', name: 'n' }), {
          status: 201,
          headers: { 'content-type': 'application/json' },
        }),
    );
    const project = await api.projects.create({ name: 'n' });
    expect(project.project_id).toBe('prj_1');
    const [url, init] = spy.mock.calls[0];
    expect(String(url)).toBe('/api/v1/projects');
    expect(init?.method).toBe('POST');
    expect((init?.headers as Record<string, string>)['Content-Type']).toBe('application/json');
    expect(init?.body).toBe(JSON.stringify({ name: 'n' }));
  });

  it('passes filters to list endpoints', async () => {
    const spy = mockFetch(
      () =>
        new Response(JSON.stringify({ items: [], total: 0, limit: 5, offset: 10 }), {
          status: 200,
        }),
    );
    await api.combinations.query('prj_1', { limit: 5, offset: 10, exclusion_status: 'included' });
    expect(String(spy.mock.calls[0][0])).toBe(
      '/api/v1/projects/prj_1/combinations?limit=5&offset=10&exclusion_status=included',
    );
  });

  it('maps a contract error envelope to ApiError with code and details', async () => {
    mockFetch(
      () =>
        new Response(
          JSON.stringify({
            code: 'INSUFFICIENT_DATA',
            message: 'not enough actual rows',
            details: [{ field: 'response_ids', reason: 'no data' }],
            request_id: 'req_1',
            timestamp: '2026-12-13T00:00:00Z',
            contract_version: 'R1.0',
          }),
          { status: 422 },
        ),
    );
    await expect(api.models.fit('prj_1', { response_ids: ['rsp_1'] })).rejects.toMatchObject({
      code: 'INSUFFICIENT_DATA',
      status: 422,
    });
    try {
      await api.models.fit('prj_1', { response_ids: ['rsp_1'] });
    } catch (cause) {
      expect(isApiError(cause)).toBe(true);
      if (isApiError(cause)) {
        expect(cause.details[0].field).toBe('response_ids');
        expect(errorMessage(cause)).toBe('not enough actual rows');
      }
    }
  });

  it('reports network failures as NETWORK_ERROR without a status', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new Error('offline');
      }),
    );
    await expect(api.meta()).rejects.toMatchObject({ code: 'NETWORK_ERROR', status: 0 });
  });

  it('returns undefined for 204 deletes', async () => {
    mockFetch(() => new Response(null, { status: 204 }));
    await expect(api.measurements.remove('msr_1')).resolves.toBeUndefined();
  });

  it('sends prediction batches as contract "items", not combination_ids', async () => {
    const spy = mockFetch(
      () =>
        new Response(
          JSON.stringify({
            batch_id: 'b1',
            records: [],
            out_of_domain_count: 0,
            constraint_violation_count: 0,
            predicted_at: '2026-12-13T00:00:00Z',
          }),
          { status: 201 },
        ),
    );
    await api.models.batchPredict('mdl_1', { items: [{ combination_id: 'cmb_1' }] });
    const body = JSON.parse(String(spy.mock.calls[0][1]?.body));
    expect(body.items).toEqual([{ combination_id: 'cmb_1' }]);
    expect(body.combination_ids).toBeUndefined();
  });
});

describe('prediction workflow', () => {
  const responses = [
    { response_id: 'rsp_1', name: 'viscosity' },
    { response_id: 'rsp_2', name: 'adhesion' },
  ] as ResponseEntity[];

  it('records only PREDICTED rows and honours the skip set', async () => {
    const created: unknown[] = [];
    const fake = {
      models: {
        batchPredict: async (_modelId: string, body: { items: Array<{ combination_id?: string | null }> }) => ({
          batch_id: 'b1',
          records: body.items.map((item) => ({
            prediction_id: `prd_${item.combination_id}`,
            project_id: 'prj_1',
            model_version_id: 'mdl_1',
            snapshot_id: null,
            combination_id: item.combination_id ?? null,
            batch_id: 'b1',
            input_values: {},
            predicted_values: { rsp_1: 100, rsp_2: 3.5 },
            out_of_domain_warning: null,
            constraint_violation: [],
            predicted_at: '2026-12-13T00:00:00Z',
          })),
          out_of_domain_count: 0,
          constraint_violation_count: 0,
          predicted_at: '2026-12-13T00:00:00Z',
        }),
      },
      measurements: {
        bulkCreate: async (_projectId: string, body: { rows: unknown[] }) => {
          created.push(...body.rows);
          return { committed: body.rows.length, created: [], errors: [] };
        },
      },
    } as unknown as ApiClient;

    const result = await predictIntoDataset(
      {
        projectId: 'prj_1',
        modelId: 'mdl_1',
        combinationIds: ['cmb_1', 'cmb_2'],
        responses,
        skip: new Set(['cmb_1::rsp_2']),
      },
      fake,
    );

    expect(result.rows).toHaveLength(3);
    expect(result.rows.every((row) => row.value_type === 'PREDICTED')).toBe(true);
    expect(result.rows.every((row) => row.model_version_id === 'mdl_1')).toBe(true);
    expect(result.rows.some((row) => row.combination_id === 'cmb_1' && row.response_id === 'rsp_2')).toBe(false);
    expect(result.committed).toBe(3);
  });
});

describe('ApiError', () => {
  it('keeps the contract code visible to screens', () => {
    const error = new ApiError('CONFLICT', 'state transition refused', 409, []);
    expect(error.code).toBe('CONFLICT');
    expect(error.message).toBe('state transition refused');
  });
});
