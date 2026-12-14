import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import {
  DiagnosticsPanel,
  IntervalLegend,
  OptionalMetricStrip,
  UncertaintyTable,
} from '../src/components/diagnostics';
import type { ModelVersionFull, PredictionRecord } from '../src/api/wire';
import type { IntervalPoint } from '../src/lib/diagnostics';

function model(overrides: Partial<ModelVersionFull> = {}): ModelVersionFull {
  return {
    model_version_id: 'mdl_1',
    project_id: 'prj_1',
    version_label: 'v003',
    status: 'CANDIDATE',
    parent_model_version_id: null,
    snapshot_id: 'snp_1',
    algorithm: 'ols',
    preprocessing_config: {
      encoder: 'one_hot',
      missing_policy: 'drop',
      standardize: true,
      polynomial_degree: 1,
      include_interactions: false,
      random_seed: 42,
    },
    degree_comparison: null,
    evaluation_metrics: null,
    artifact_path: null,
    trained_at: '2026-12-15T00:00:00Z',
    created_at: '2026-12-15T00:00:00Z',
    updated_at: '2026-12-15T00:00:00Z',
    ...overrides,
  };
}

function point(overrides: Partial<IntervalPoint> = {}): IntervalPoint {
  return {
    predictionId: 'prd_1',
    combinationId: 'cmb_1',
    responseId: 'rsp_1',
    point: 120,
    confidence: [115, 125],
    prediction: [100, 140],
    level: 0.95,
    constraintApplied: null,
    violations: [],
    outOfDomain: false,
    ...overrides,
  };
}

describe('diagnostics panel', () => {
  it('says the engine provided nothing instead of showing empty tables', () => {
    render(<DiagnosticsPanel model={model({ training_diagnostics: null })} />);
    expect(screen.getAllByText(/training_diagnostics/).length).toBeGreaterThan(0);
    expect(screen.getByText(/엔진 미제공/)).toBeTruthy();
    expect(screen.queryByLabelText('VIF 표')).toBeNull();
  });

  it('renders VIF, condition number and outlier evidence the engine returned', () => {
    render(
      <DiagnosticsPanel
        model={model({
          training_diagnostics: {
            vif: { cure_temp: 12.4, resin_ratio: 2.1 },
            condition_number: 184.5,
            residuals: { count: 40, mean: 0.01, std: 1.2, max_abs: 5.4 },
            outliers: ['cmb_7', { combination_id: 'cmb_9', studentized_residual: 3.2 }],
            warnings: ['ill-conditioned design'],
          },
        })}
      />,
    );
    expect(screen.getByLabelText('VIF 표')).toBeTruthy();
    expect(screen.getByText('cure_temp')).toBeTruthy();
    expect(screen.getByText('높음 (>10)')).toBeTruthy();
    expect(screen.getByText('안정 (≤5)')).toBeTruthy();
    expect(screen.getAllByText('184.5').length).toBeGreaterThan(0);
    expect(screen.getByText('cmb_7')).toBeTruthy();
    expect(screen.getByText(/studentized 3.2/)).toBeTruthy();
    expect(screen.getByText('ill-conditioned design')).toBeTruthy();
  });
});

describe('uncertainty table', () => {
  it('labels CI and PI separately and shows their values', () => {
    render(<UncertaintyTable points={[point()]} responseName="점도" unit="cP" />);
    expect(screen.getByText('CI 하한 (평균응답)')).toBeTruthy();
    expect(screen.getByText('PI 하한 (새 관측)')).toBeTruthy();
    expect(screen.getByText('115')).toBeTruthy();
    expect(screen.getByText('125')).toBeTruthy();
    expect(screen.getByText('100')).toBeTruthy();
    expect(screen.getByText('140')).toBeTruthy();
    expect(screen.getByText('제약 위반 0')).toBeTruthy();
  });

  it('marks missing prediction intervals instead of substituting the CI', () => {
    render(<UncertaintyTable points={[point({ prediction: null })]} responseName="점도" />);
    expect(screen.getByText(/예측구간\(PI\)이 없습니다/)).toBeTruthy();
    expect(screen.getByText('PI 0')).toBeTruthy();
  });

  it('shows constraint violations and the applied handling', () => {
    render(
      <UncertaintyTable
        points={[
          point({ violations: ['above 100'] }),
          point({ predictionId: 'prd_2', combinationId: 'cmb_2', constraintApplied: 'proportional' }),
        ]}
        responseName="용제 A"
      />,
    );
    expect(screen.getByText('위반 1')).toBeTruthy();
    expect(screen.getByText('proportional')).toBeTruthy();
    expect(screen.getByText('제약 위반 1')).toBeTruthy();
  });

  it('explains the interval vocabulary', () => {
    render(<IntervalLegend level={0.95} />);
    expect(screen.getByText(/PI/)).toBeTruthy();
    expect(screen.getByText(/CI/)).toBeTruthy();
    expect(screen.getByText(/95%/)).toBeTruthy();
  });
});

describe('optional R1.1 metric strip', () => {
  it('shows 미제공 for every metric the engine did not return', () => {
    render(<OptionalMetricStrip metrics={null} />);
    expect(screen.getAllByText('미제공')).toHaveLength(3);
    expect(screen.getByText('커버리지 미제공')).toBeTruthy();
  });

  it('shows the coverage verdict for a reported coverage', () => {
    render(
      <OptionalMetricStrip
        metrics={{
          response_metrics: {},
          r2_macro: null,
          adjusted_r2_macro: 0.9312,
          constraint_violation_rate: 0.02,
          interval_coverage: 0.95,
          rmse_macro: null,
          cv_folds: 5,
          cv_r2_mean: null,
          cv_rmse_mean: null,
          evaluated_at: '2026-12-15T00:00:00Z',
          snapshot_id: null,
        }}
      />,
    );
    expect(screen.getByText('0.9312')).toBeTruthy();
    expect(screen.getByText('2%')).toBeTruthy();
    expect(screen.getByText('95%')).toBeTruthy();
    expect(screen.getByText('커버리지 확인 구간')).toBeTruthy();
    expect(screen.queryByText('미제공')).toBeNull();
  });

  it('flags an out-of-band coverage as unverified', () => {
    render(
      <OptionalMetricStrip
        metrics={{
          response_metrics: {},
          r2_macro: null,
          interval_coverage: 0.72,
          rmse_macro: null,
          cv_folds: null,
          cv_r2_mean: null,
          cv_rmse_mean: null,
          evaluated_at: '2026-12-15T00:00:00Z',
          snapshot_id: null,
        }}
      />,
    );
    expect(screen.getByText('통계적 유효성 미확인')).toBeTruthy();
  });
});

describe('prediction records used by the table', () => {
  it('accepts the R1.1 optional keys on the wire type', () => {
    const record: PredictionRecord = {
      prediction_id: 'prd_1',
      project_id: 'prj_1',
      model_version_id: 'mdl_1',
      snapshot_id: null,
      combination_id: 'cmb_1',
      batch_id: null,
      input_values: {},
      predicted_values: { rsp_1: 1 },
      out_of_domain_warning: null,
      constraint_violation: [],
      prediction_interval_lower: { rsp_1: 0.5 },
      prediction_interval_upper: { rsp_1: 1.5 },
      confidence_interval_lower: { rsp_1: 0.8 },
      confidence_interval_upper: { rsp_1: 1.2 },
      interval_level: 0.95,
      constraint_applied: { rsp_1: 'clip' },
      predicted_at: '2026-12-15T00:00:00Z',
    };
    expect(record.interval_level).toBe(0.95);
  });
});
