import { describe, expect, it } from 'vitest';
import {
  coverageVerdict,
  hasAnyOptionalMetric,
  intervalPoints,
  intervalWidth,
  normalizeDiagnostics,
  optionalMetrics,
  vifLevel,
} from '../src/lib/diagnostics';
import type { PredictionRecord } from '../src/api/wire';

function record(overrides: Partial<PredictionRecord> = {}): PredictionRecord {
  return {
    prediction_id: 'prd_1',
    project_id: 'prj_1',
    model_version_id: 'mdl_1',
    snapshot_id: null,
    combination_id: 'cmb_1',
    batch_id: 'batch_1',
    input_values: {},
    predicted_values: { rsp_1: 120, rsp_2: 4.2 },
    out_of_domain_warning: null,
    constraint_violation: [],
    predicted_at: '2026-12-15T00:00:00Z',
    ...overrides,
  };
}

describe('training diagnostics normalisation', () => {
  it('reports "not provided" instead of inventing zeros', () => {
    for (const raw of [null, undefined, {}]) {
      const view = normalizeDiagnostics(raw);
      expect(view.provided).toBe(false);
      expect(view.vif).toEqual([]);
      expect(view.conditionNumber).toBeNull();
      expect(view.residuals).toBeNull();
      expect(view.outlierCount).toBeNull();
    }
  });

  it('reads a map-shaped VIF block and orders by severity', () => {
    const view = normalizeDiagnostics({
      vif: { resin_ratio: 2.1, cure_temp: 12.4, additive_ratio: 6.2 },
      condition_number: 184.5,
    });
    expect(view.provided).toBe(true);
    expect(view.vif.map((entry) => entry.term)).toEqual(['cure_temp', 'additive_ratio', 'resin_ratio']);
    expect(view.vif[0].level).toBe('high');
    expect(view.vif[1].level).toBe('watch');
    expect(view.vif[2].level).toBe('ok');
    expect(view.vifMax).toBe(12.4);
    expect(view.conditionNumber).toBe(184.5);
  });

  it('reads an array-shaped VIF block', () => {
    const view = normalizeDiagnostics({
      variance_inflation_factor: [
        { term: 'x1', vif: 1.4 },
        { name: 'x2', value: 8.5 },
        { term: 'x3' },
      ],
    });
    expect(view.vif).toHaveLength(2);
    expect(view.vif[0]).toMatchObject({ term: 'x2', value: 8.5, level: 'watch' });
  });

  it('reads residuals, outliers and solver warnings', () => {
    const view = normalizeDiagnostics({
      residual_summary: { n: 240, mean: 0.001, std: 1.42, max_abs: 6.8 },
      outliers: [
        { combination_id: 'cmb_7', studentized_residual: 3.9, leverage: 0.31 },
        'cmb_9',
      ],
      solver_warnings: ['rank deficiency detected'],
      warnings: [{ message: 'ill-conditioned design' }],
      solver: 'svd',
      iterations: 12,
    });
    expect(view.residuals).toEqual({ count: 240, mean: 0.001, std: 1.42, maxAbs: 6.8 });
    expect(view.outlierCount).toBe(2);
    expect(view.outliers[0].id).toBe('cmb_7');
    expect(view.outliers[0].detail).toContain('studentized 3.9');
    expect(view.outliers[1]).toEqual({ id: 'cmb_9', detail: null });
    expect(view.warnings).toEqual(['ill-conditioned design', 'rank deficiency detected']);
    // Unknown keys stay visible rather than being dropped.
    expect(view.extra).toEqual(
      expect.arrayContaining([
        { key: 'solver', value: 'svd' },
        { key: 'iterations', value: '12' },
      ]),
    );
  });

  it('labels VIF bands with the convention thresholds only', () => {
    expect(vifLevel(1)).toBe('ok');
    expect(vifLevel(5)).toBe('ok');
    expect(vifLevel(5.1)).toBe('watch');
    expect(vifLevel(10)).toBe('watch');
    expect(vifLevel(10.01)).toBe('high');
  });
});

describe('intervals (PI vs CI)', () => {
  it('keeps the two interval families separate and keyed by response', () => {
    const points = intervalPoints(
      [
        record({
          prediction_interval_lower: { rsp_1: 100 },
          prediction_interval_upper: { rsp_1: 140 },
          confidence_interval_lower: { rsp_1: 115 },
          confidence_interval_upper: { rsp_1: 125 },
          interval_level: 0.95,
          constraint_applied: { rsp_1: 'proportional' },
        }),
      ],
      'rsp_1',
    );
    expect(points[0].confidence).toEqual([115, 125]);
    expect(points[0].prediction).toEqual([100, 140]);
    expect(intervalWidth(points[0].prediction)).toBe(40);
    expect(intervalWidth(points[0].confidence)).toBe(10);
    expect(points[0].level).toBe(0.95);
    expect(points[0].constraintApplied).toBe('proportional');
  });

  it('returns null when an interval is missing or inverted', () => {
    const points = intervalPoints(
      [
        record(),
        record({ prediction_interval_lower: { rsp_1: 140 }, prediction_interval_upper: { rsp_1: 100 } }),
        record({ confidence_interval_lower: { rsp_1: 1 } }),
      ],
      'rsp_1',
    );
    expect(points[0].prediction).toBeNull();
    expect(points[0].confidence).toBeNull();
    expect(points[1].prediction).toBeNull();
    expect(points[2].confidence).toBeNull();
  });

  it('carries constraint violations and out-of-domain flags per response', () => {
    const points = intervalPoints(
      [
        record({
          constraint_violation: [
            {
              response_id: 'rsp_1',
              constraint_type: 'percentage_0_100',
              message: 'above 100',
              value: 120,
              min_value: 0,
              max_value: 100,
              group_id: null,
            },
            {
              response_id: 'rsp_2',
              constraint_type: 'bounded',
              message: 'above 5',
              value: 6,
              min_value: 0,
              max_value: 5,
              group_id: null,
            },
          ],
          out_of_domain_warning: {
            is_out_of_domain: true,
            factor_ids: ['fac_1'],
            max_relative_distance: 0.2,
            message: 'outside fitted range',
          },
        }),
      ],
      'rsp_1',
    );
    expect(points[0].violations).toEqual(['above 100']);
    expect(points[0].outOfDomain).toBe(true);
  });
});

describe('coverage verdict and optional metrics', () => {
  it('accepts 90–98% coverage and flags anything else', () => {
    expect(coverageVerdict(0.95).state).toBe('valid');
    expect(coverageVerdict(0.9).state).toBe('valid');
    expect(coverageVerdict(0.98).state).toBe('valid');
    expect(coverageVerdict(0.89).state).toBe('unverified');
    expect(coverageVerdict(0.99).state).toBe('unverified');
    expect(coverageVerdict(null).state).toBe('unknown');
    expect(coverageVerdict(undefined).label).toContain('미제공');
  });

  it('lists the R1.1 metrics with nulls preserved', () => {
    const fields = optionalMetrics(null);
    expect(fields.map((field) => field.key)).toEqual([
      'adjusted_r2_macro',
      'constraint_violation_rate',
      'interval_coverage',
    ]);
    expect(fields.every((field) => field.value === null)).toBe(true);
    expect(hasAnyOptionalMetric(null)).toBe(false);
    expect(
      hasAnyOptionalMetric({
        response_metrics: {},
        r2_macro: null,
        rmse_macro: null,
        cv_folds: null,
        cv_r2_mean: null,
        cv_rmse_mean: null,
        evaluated_at: '2026-12-15T00:00:00Z',
        snapshot_id: null,
        interval_coverage: 0.94,
      }),
    ).toBe(true);
  });
});
