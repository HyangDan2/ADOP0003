import { describe, expect, it } from 'vitest';
import {
  buildDiagnosticsReport,
  buildEvaluationReport,
  buildModelReport,
  buildPredictionReport,
  renderReport,
  reportToCsv,
  reportToHtml,
} from '../src/lib/reports';
import type { ModelCoefficients, ModelVersionFull, PredictionRecord } from '../src/api/wire';
import type { ResponseEntity } from '../src/api/types';

const responses = [
  {
    response_id: 'rsp_1',
    project_id: 'prj_1',
    name: 'viscosity',
    display_name: '점도',
    unit: 'cP',
    constraint_type: 'continuous',
    min_value: 0,
    max_value: null,
    group_id: null,
    target_value: null,
    description: '',
    order: 0,
    created_at: '2026-12-15T00:00:00Z',
    updated_at: '2026-12-15T00:00:00Z',
  },
] as ResponseEntity[];

function model(overrides: Partial<ModelVersionFull> = {}): ModelVersionFull {
  return {
    model_version_id: 'mdl_1',
    project_id: 'prj_1',
    version_label: 'v007',
    status: 'ACTIVE',
    parent_model_version_id: 'mdl_0',
    snapshot_id: 'snp_1',
    algorithm: 'huber',
    preprocessing_config: {
      encoder: 'one_hot',
      missing_policy: 'drop',
      standardize: true,
      polynomial_degree: 1,
      include_interactions: false,
      random_seed: 42,
    },
    degree_comparison: null,
    update_strategy: 'rls',
    training_diagnostics: {
      vif: { cure_temp: 12.4, resin_ratio: 2.1 },
      condition_number: 184.5,
      residuals: { count: 40, mean: 0.01, std: 1.2, max_abs: 5.4 },
      outliers: ['cmb_7'],
      warnings: ['ill-conditioned design'],
      solver: 'svd',
    },
    evaluation_metrics: {
      response_metrics: {
        rsp_1: { response_id: 'rsp_1', r2: 0.94, rmse: 12.5, mae: 9.1, mape: 0.03, n_train: 180, n_test: 60 },
      },
      r2_macro: 0.94,
      adjusted_r2_macro: 0.9312,
      rmse_macro: 12.5,
      constraint_violation_rate: 0.02,
      interval_coverage: 0.95,
      cv_folds: 5,
      cv_r2_mean: 0.93,
      cv_rmse_mean: 13.1,
      evaluated_at: '2026-12-15T01:00:00Z',
      snapshot_id: 'snp_1',
    },
    artifact_path: null,
    trained_at: '2026-12-15T00:00:00Z',
    created_at: '2026-12-15T00:00:00Z',
    updated_at: '2026-12-15T00:00:00Z',
    ...overrides,
  };
}

const coefficients: ModelCoefficients = {
  intercept: { rsp_1: 101.2 },
  terms: [
    { term: 'cure_temp', response_id: 'rsp_1', coefficient: 2.4, std_error: 0.31 },
    { term: 'resin_ratio', response_id: 'rsp_1', coefficient: -0.8, std_error: 0.22 },
  ],
  raw_terms: [{ term: 'cure_temp', response_id: 'rsp_1', coefficient: 2.4 }],
  computed_at: '2026-12-15T00:00:00Z',
};

const records: PredictionRecord[] = [
  {
    prediction_id: 'prd_1',
    project_id: 'prj_1',
    model_version_id: 'mdl_1',
    snapshot_id: null,
    combination_id: 'cmb_1',
    batch_id: 'b1',
    input_values: {},
    predicted_values: { rsp_1: 120 },
    out_of_domain_warning: null,
    constraint_violation: [],
    prediction_interval_lower: { rsp_1: 100 },
    prediction_interval_upper: { rsp_1: 140 },
    confidence_interval_lower: { rsp_1: 115 },
    confidence_interval_upper: { rsp_1: 125 },
    interval_level: 0.95,
    constraint_applied: { rsp_1: 'proportional' },
    predicted_at: '2026-12-15T00:00:00Z',
  },
  {
    prediction_id: 'prd_2',
    project_id: 'prj_1',
    model_version_id: 'mdl_1',
    snapshot_id: null,
    combination_id: 'cmb_2',
    batch_id: 'b1',
    input_values: {},
    predicted_values: { rsp_1: 98 },
    out_of_domain_warning: {
      is_out_of_domain: true,
      factor_ids: ['fac_1'],
      max_relative_distance: 0.2,
      message: 'outside fitted range',
    },
    constraint_violation: [
      {
        response_id: 'rsp_1',
        constraint_type: 'bounded',
        message: 'below 100',
        value: 98,
        min_value: 100,
        max_value: 200,
        group_id: null,
      },
    ],
    predicted_at: '2026-12-15T00:00:00Z',
  },
];

describe('model report', () => {
  it('records the engine evidence section by section', () => {
    const bundle = buildModelReport({ model: model(), responses, coefficients });
    expect(bundle.kind).toBe('model_report');
    expect(bundle.subject_id).toBe('mdl_1');
    expect(bundle.meta).toEqual(
      expect.arrayContaining([
        { key: '알고리즘', value: 'huber' },
        { key: '전략', value: expect.stringContaining('RLS') },
      ]),
    );

    const titles = bundle.sections.map((section) => section.title);
    expect(titles).toEqual(
      expect.arrayContaining(['응답별 성능', 'R1.1 선택 지표', '회귀계수', '원 스케일 항 (raw_terms)', '수치 진단']),
    );

    const performance = bundle.sections.find((section) => section.title === '응답별 성능');
    expect(performance?.rows[0]).toEqual(['점도 (cP)', 12.5, 9.1, 0.94, 0.03, 180, 60]);

    const optional = bundle.sections.find((section) => section.title === 'R1.1 선택 지표');
    expect(optional?.rows.map((row) => row[0])).toEqual(['조정 R² (macro)', '제약 위반율', '구간 커버리지']);
    expect(optional?.rows[0][1]).toBe(0.9312);

    const diagnostics = bundle.sections.find((section) => section.title === '수치 진단');
    expect(diagnostics?.rows[0]).toEqual(['cure_temp', 12.4, '참고 기준 초과(>10)']);
  });

  it('records "not provided" rather than zero when fields are absent', () => {
    const bundle = buildModelReport({
      model: model({ training_diagnostics: null, evaluation_metrics: null, update_strategy: null }),
      responses,
      coefficients: null,
    });
    expect(bundle.meta).toEqual(expect.arrayContaining([{ key: '전략', value: '기록 없음' }]));
    const optional = bundle.sections.find((section) => section.title === 'R1.1 선택 지표');
    expect(optional?.rows.every((row) => row[1] === '미제공')).toBe(true);
    const raw = bundle.sections.find((section) => section.title.startsWith('원 스케일'));
    expect(raw?.note).toContain('raw_terms 미제공');
    const diagnostics = bundle.sections.find((section) => section.title === '수치 진단');
    expect(diagnostics?.note).toContain('VIF가 없습니다');
  });

  it('builds evaluation and diagnostics reports from the same evidence', () => {
    const evaluation = buildEvaluationReport({ model: model(), responses });
    expect(evaluation.kind).toBe('evaluation_report');
    expect(evaluation.sections.map((section) => section.title)).not.toContain('회귀계수');

    const diagnostic = buildDiagnosticsReport({ model: model() });
    expect(diagnostic.kind).toBe('diagnostics_report');
    expect(diagnostic.meta).toEqual(
      expect.arrayContaining([{ key: '진단 제공', value: '예' }, { key: '조건수', value: '184.5' }]),
    );
    const extra = diagnostic.sections.find((section) => section.title === '기타 진단 키');
    expect(extra?.rows).toEqual([['solver', 'svd']]);
  });
});

describe('prediction report', () => {
  it('lists PI and CI per combination and flags violations', () => {
    const bundle = buildPredictionReport({
      modelId: 'mdl_1',
      modelLabel: 'v007',
      records,
      responses,
      responseId: 'rsp_1',
    });
    const section = bundle.sections[0];
    expect(section.headers).toEqual([
      'combination_id',
      '예측',
      'CI 하한',
      'CI 상한',
      'PI 하한',
      'PI 상한',
      '제약 처리',
      '제약 위반',
      '도메인 밖',
    ]);
    expect(section.rows[0]).toEqual(['cmb_1', 120, 115, 125, 100, 140, 'proportional', null, 'N']);
    expect(section.rows[1][7]).toBe('below 100');
    expect(section.rows[1][8]).toBe('Y');
    expect(bundle.meta).toEqual(
      expect.arrayContaining([
        { key: '구간 수준', value: '0.95' },
        { key: '제약 위반', value: '1' },
      ]),
    );
  });
});

describe('report rendering', () => {
  const bundle = buildModelReport({ model: model(), responses, coefficients });

  it('renders JSON that round-trips the bundle', () => {
    const rendered = renderReport(bundle, 'json');
    const parsed = JSON.parse(rendered.content) as typeof bundle;
    expect(parsed.kind).toBe(bundle.kind);
    expect(parsed.sections).toHaveLength(bundle.sections.length);
    expect(rendered.filename.endsWith('.json')).toBe(true);
    expect(rendered.mime).toContain('application/json');
  });

  it('renders CSV with a section header per table and quoted cells', () => {
    const csv = reportToCsv(bundle);
    expect(csv).toContain('report,value');
    expect(csv).toContain('model_report');
    expect(csv).toContain('# 응답별 성능');
    expect(csv).toContain('점도 (cP),12.5,9.1,0.94,0.03,180,60');
    expect(csv.split('\r\n').length).toBeGreaterThan(10);
  });

  it('renders a self-contained HTML file with no remote reference', () => {
    const html = reportToHtml(bundle);
    expect(html.startsWith('<!doctype html>')).toBe(true);
    expect(html).toContain('<meta charset="utf-8" />');
    expect(html).toContain('모델 보고서');
    expect(html).toContain('<style>');
    expect(html).not.toMatch(/https?:\/\//);
    expect(html).not.toContain('<script');
    expect(html).not.toContain('<link');
    expect(html).toContain('오프라인 보고서');
    expect(renderReport(bundle, 'html').mime).toContain('text/html');
  });

  it('escapes markup that came from data', () => {
    const hostile = buildDiagnosticsReport({
      model: model({ training_diagnostics: { warnings: ['<script>alert(1)</script>'] } }),
    });
    const html = reportToHtml(hostile);
    expect(html).not.toContain('<script>alert(1)</script>');
    expect(html).toContain('&lt;script&gt;');
  });
});
