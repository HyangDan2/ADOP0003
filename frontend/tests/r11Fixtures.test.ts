import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { intervalPoints, normalizeDiagnostics, optionalMetrics } from '../src/lib/diagnostics';
import { buildModelReport, buildPredictionReport, renderReport } from '../src/lib/reports';
import { summarizeStrategyRuns } from '../src/lib/strategies';
import type { ModelVersionFull, PredictionRecord, UpdateJobFull } from '../src/api/wire';
import type { ResponseEntity } from '../src/api/types';

/**
 * The R1.1 shared fixture (`samples/mock_fixtures/r11_fixtures.json`) is the one document the
 * four streams parse (Gate A §4 g). Reading it here proves the Workbench consumes the approved
 * shapes instead of a private invention.
 */
const root = resolve(process.cwd(), '..');
const fixtures = JSON.parse(
  readFileSync(resolve(root, 'samples/mock_fixtures/r11_fixtures.json'), 'utf8'),
) as {
  contract_revision: string;
  synthetic: boolean;
  models: ModelVersionFull[];
  predictions: PredictionRecord[];
  update_jobs: UpdateJobFull[];
};

const responses: ResponseEntity[] = fixtures.models[0].response_schema!.map((entry, index) => ({
  response_id: entry.response_id,
  project_id: 'prj_00000000000000000001',
  name: entry.name,
  display_name: entry.display_name,
  unit: entry.unit,
  constraint_type: entry.constraint_type,
  min_value: entry.min_value,
  max_value: entry.max_value,
  group_id: entry.group_id,
  target_value: null,
  description: '',
  order: index,
  created_at: '2026-12-01T00:00:00Z',
  updated_at: '2026-12-01T00:00:00Z',
}));

describe('R1.1 shared fixture consumption', () => {
  it('is the synthetic R1.1 document the gate approved', () => {
    expect(fixtures.contract_revision).toBe('R1.1');
    expect(fixtures.synthetic).toBe(true);
  });

  it('normalises the fixture diagnostics without inventing values', () => {
    const view = normalizeDiagnostics(fixtures.models[0].training_diagnostics);
    expect(view.provided).toBe(true);
    // The fixture declares "measured: false": no VIF, no condition number, no residuals.
    expect(view.vif).toEqual([]);
    expect(view.conditionNumber).toBeNull();
    expect(view.residuals).toBeNull();
    expect(view.outlierCount).toBeNull();
    // Every uninterpreted key stays visible.
    expect(view.extra.map((entry) => entry.key)).toEqual(
      expect.arrayContaining(['n_train', 'n_features', 'term_count', 'measured', 'computed_by']),
    );
    expect(view.extra.find((entry) => entry.key === 'measured')?.value).toBe('false');
  });

  it('reads the fixture metrics, leaving interval coverage null as declared', () => {
    const fields = optionalMetrics(fixtures.models[0].evaluation_metrics);
    const adjusted = fields.find((field) => field.key === 'adjusted_r2_macro');
    const violation = fields.find((field) => field.key === 'constraint_violation_rate');
    const coverage = fields.find((field) => field.key === 'interval_coverage');
    expect(adjusted?.value).toBeCloseTo(0.9927221206923676, 12);
    expect(violation?.value).toBe(0);
    expect(coverage?.value).toBeNull();
  });

  it('reads the fixture prediction intervals and constraint handling', () => {
    const record = fixtures.predictions[0];
    const points = intervalPoints([record], 'rsp_00000000000000000005');
    const point = points[0];
    expect(point.level).toBe(0.95);
    expect(point.prediction).not.toBeNull();
    expect(point.confidence).not.toBeNull();
    // PI must contain the CI, never the other way round.
    expect(point.prediction![0]).toBeLessThanOrEqual(point.confidence![0]);
    expect(point.prediction![1]).toBeGreaterThanOrEqual(point.confidence![1]);
    expect(point.constraintApplied).toBe('sum_100_proportional');
    // A response the fixture does not constrain stays without a handler.
    expect(intervalPoints([record], 'rsp_00000000000000000001')[0].constraintApplied).toBeNull();
  });

  it('summarises the fixture RLS job as queued, not as proven', () => {
    const runs = summarizeStrategyRuns(fixtures.update_jobs);
    const rls = runs.find((run) => run.strategy === 'rls');
    expect(rls).toMatchObject({ attempts: 1, inFlight: 1, succeeded: 0, proven: false });
    expect(fixtures.update_jobs[0].idempotency_key).toBe('r11-fixture-rls-0001');
  });

  it('renders reports from the fixture and declares null coverage as 미제공',    () => {
    const modelReport = buildModelReport({
      model: fixtures.models[0],
      responses,
      coefficients: fixtures.models[0].coefficients,
    });
    const optional = modelReport.sections.find((section) => section.title === 'R1.1 선택 지표');
    expect(optional?.rows.find((row) => row[0] === '구간 커버리지')?.[1]).toBe('미제공');

    const prediction = buildPredictionReport({
      modelId: fixtures.models[0].model_version_id,
      modelLabel: fixtures.models[0].version_label,
      records: fixtures.predictions,
      responses,
      responseId: 'rsp_00000000000000000005',
    });
    expect(prediction.meta).toEqual(expect.arrayContaining([{ key: '구간 수준', value: '0.95' }]));
    const html = renderReport(prediction, 'html').content;
    expect(html).toContain('sum_100_proportional');
    expect(html).not.toMatch(/https?:\/\//);
  });
});
