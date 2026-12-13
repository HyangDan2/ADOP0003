import { describe, expect, it } from 'vitest';
import type { Combination, Factor, Measurement, ResponseEntity } from '../src/api/types';
import {
  buildRows,
  exportMatrix,
  filterRows,
  rangeBetween,
  sortFactors,
  sortRows,
  summarize,
  withFactorLabels,
} from '../src/lib/worksheet';

const factors: Factor[] = [
  {
    factor_id: 'fct_a',
    project_id: 'prj_1',
    name: 'resin_ratio',
    display_name: '수지',
    factor_type: 'continuous',
    unit: 'wt%',
    description: '',
    levels: [],
    range: { min: 30, max: 60, step: 5 },
    discrete_values: [],
    order: 0,
    created_at: '',
    updated_at: '',
  },
  {
    factor_id: 'fct_b',
    project_id: 'prj_1',
    name: 'substrate',
    display_name: '기재',
    factor_type: 'categorical',
    unit: null,
    description: '',
    levels: [
      { level_id: 'lvl_pet', factor_id: 'fct_b', label: 'PET', description: '', order: 0 },
      { level_id: 'lvl_pc', factor_id: 'fct_b', label: 'PC', description: '', order: 1 },
    ],
    range: null,
    discrete_values: [],
    order: 1,
    created_at: '',
    updated_at: '',
  },
];

const responses: ResponseEntity[] = [
  {
    response_id: 'rsp_v',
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
    created_at: '',
    updated_at: '',
  },
  {
    response_id: 'rsp_a',
    project_id: 'prj_1',
    name: 'adhesion',
    display_name: '밀착력',
    unit: 'grade',
    constraint_type: 'bounded',
    min_value: 0,
    max_value: 5,
    group_id: null,
    target_value: null,
    description: '',
    order: 1,
    created_at: '',
    updated_at: '',
  },
] as ResponseEntity[];

function combination(id: string, resin: number, substrate: string, excluded = false): Combination {
  return {
    combination_id: id,
    project_id: 'prj_1',
    factor_values: { fct_a: resin, fct_b: substrate },
    exclusion_status: excluded ? 'excluded' : 'included',
    exclusion_reason: excluded ? '설비 점검' : null,
    created_at: '',
    updated_at: '',
  };
}

function measurement(
  id: string,
  combinationId: string,
  responseId: string,
  type: Measurement['value_type'],
  value: number | null,
): Measurement {
  return {
    measurement_id: id,
    project_id: 'prj_1',
    combination_id: combinationId,
    response_id: responseId,
    value_type: type,
    value,
    repeats: [],
    timestamp: '2026-12-01T00:00:00Z',
    source_note: '',
    model_version_id: type === 'PREDICTED' ? 'mdl_1' : null,
    missing_reason: null,
    created_at: '',
  };
}

const combos = [
  combination('cmb_a', 45, 'lvl_pet'),
  combination('cmb_b', 50, 'lvl_pc'),
  combination('cmb_c', 55, 'lvl_pet'),
  combination('cmb_d', 60, 'lvl_pc', true),
];

const measurements = [
  measurement('m1', 'cmb_a', 'rsp_v', 'ACTUAL', 980),
  measurement('m2', 'cmb_a', 'rsp_a', 'ACTUAL', 3.2),
  measurement('m3', 'cmb_b', 'rsp_v', 'ACTUAL', 1010),
  measurement('m4', 'cmb_b', 'rsp_a', 'PREDICTED', 3.4),
  measurement('m5', 'cmb_c', 'rsp_v', 'PREDICTED', 1024),
  measurement('m6', 'cmb_c', 'rsp_a', 'PREDICTED', 3.5),
  measurement('m7', 'cmb_d', 'rsp_a', 'ACTUAL', 4.1),
];

const issues = [
  {
    code: 'excluded_combination_measured',
    severity: 'warning' as const,
    message: 'excluded combination carries ACTUAL data',
    combination_id: 'cmb_d',
    response_id: null,
    factor_id: null,
    row_index: null,
    context: {},
  },
];

describe('worksheet model', () => {
  const rows = withFactorLabels(buildRows(combos, measurements, responses, issues), factors);

  it('separates ACTUAL, PREDICTED and MISSING per cell and per row', () => {
    expect(rows[0].provenance).toBe('ACTUAL');
    expect(rows[0].actual.rsp_v?.value).toBe(980);
    expect(rows[0].predicted.rsp_v).toBeNull();

    expect(rows[1].provenance).toBe('PARTIAL');
    expect(rows[1].actual.rsp_v?.value).toBe(1010);
    expect(rows[1].predicted.rsp_a?.value).toBe(3.4);
    expect(rows[1].missing.rsp_a).toBe(false);

    expect(rows[2].provenance).toBe('PREDICTED');
    expect(rows[2].actual.rsp_v).toBeNull();
    expect(rows[2].predicted.rsp_v?.value).toBe(1024);
    expect(rows[2].missing.rsp_v).toBe(false);

    const emptyRow = buildRows([combination('cmb_e', 35, 'lvl_pet')], [], responses)[0];
    expect(emptyRow.provenance).toBe('MISSING');
    expect(emptyRow.missingCount).toBe(2);
  });

  it('never treats a predicted value as ACTUAL', () => {
    expect(rows[2].actualCount).toBe(0);
    expect(rows[2].predictedCount).toBe(2);
  });

  it('counts validation issues per combination', () => {
    expect(rows[3].issueCount).toBe(1);
    expect(rows[3].warnings).toHaveLength(1);
    expect(rows[3].errors).toHaveLength(0);
  });

  it('labels factor values with level labels', () => {
    expect(rows[0].factorLabels.fct_b).toBe('PET');
    expect(rows[1].factorLabels.fct_b).toBe('PC');
  });

  it('filters by text, status and exclusion', () => {
    expect(filterRows(rows, { text: 'pc', status: 'all', exclusion: 'all', issueOnly: false }, factors)).toHaveLength(2);
    expect(
      filterRows(rows, { text: '', status: 'missing', exclusion: 'all', issueOnly: false }, factors).map(
        (row) => row.combinationId,
      ),
    ).toEqual(['cmb_d']);
    expect(
      filterRows(rows, { text: '', status: 'all', exclusion: 'excluded', issueOnly: false }, factors),
    ).toHaveLength(1);
    expect(
      filterRows(rows, { text: '', status: 'all', exclusion: 'all', issueOnly: true }, factors).map(
        (row) => row.combinationId,
      ),
    ).toEqual(['cmb_d']);
  });

  it('sorts by actual measurement with empty values last', () => {
    const sorted = sortRows(rows, { key: 'actual:rsp_v', direction: 'desc' });
    expect(sorted[0].combinationId).toBe('cmb_b');
    expect(sorted[sorted.length - 1].combinationId).toBe('cmb_d');
  });

  it('summarises coverage without mixing provenance', () => {
    const summary = summarize(rows, responses.length);
    expect(summary.rows).toBe(4);
    expect(summary.actualCells).toBe(4);
    expect(summary.predictedCells).toBe(3);
    expect(summary.missingCells).toBe(1);
    expect(summary.excluded).toBe(1);
    expect(summary.rowsComplete).toBe(1);
    expect(summary.errorRows).toBe(1);
  });

  it('exports actual and predicted in separate columns', () => {
    const matrix = exportMatrix(rows, factors, responses);
    expect(matrix[0]).toContain('viscosity__actual');
    expect(matrix[0]).toContain('viscosity__predicted');
    expect(matrix[1][0]).toBe('cmb_a');
    // combination_id, exclusion, reason, 2 factors, then viscosity actual/predicted
    expect(matrix[2][5]).toBe('1010');
    expect(matrix[2][6]).toBe('');
  });

  it('computes shift ranges over visible rows only', () => {
    expect(rangeBetween(rows, 'cmb_b', 'cmb_d')).toEqual(['cmb_b', 'cmb_c', 'cmb_d']);
    expect(rangeBetween(rows, 'cmb_a', 'cmb_missing')).toEqual([]);
  });

  it('orders factors by their declared order', () => {
    expect(sortFactors([factors[1], factors[0]]).map((factor) => factor.factor_id)).toEqual(['fct_a', 'fct_b']);
  });
});
