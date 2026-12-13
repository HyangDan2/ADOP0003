/** Worksheet model: the spreadsheet's derived view over combinations + measurements. */

import type { Combination, Factor, Measurement, ResponseEntity } from '../api/types';
import type { ValidationIssue } from '../api/wire';
import { rowProvenance, type RowProvenance } from './provenance';

export interface WorksheetRow {
  combinationId: string;
  factorValues: Record<string, number | string>;
  factorLabels: Record<string, string>;
  exclusionStatus: Combination['exclusion_status'];
  exclusionReason: string | null;
  actual: Record<string, Measurement | null>;
  predicted: Record<string, Measurement | null>;
  missing: Record<string, boolean>;
  actualCount: number;
  predictedCount: number;
  missingCount: number;
  provenance: RowProvenance;
  issueCount: number;
  errors: ValidationIssue[];
  warnings: ValidationIssue[];
}

export interface WorksheetSummary {
  rows: number;
  included: number;
  excluded: number;
  cells: number;
  actualCells: number;
  predictedCells: number;
  missingCells: number;
  rowsComplete: number;
  rowsUntouched: number;
  errorRows: number;
}

export function displayFactorValue(
  factor: Factor,
  value: number | string | undefined,
): string {
  if (value === undefined) return '—';
  if (typeof value === 'string') {
    const level = factor.levels.find((item) => item.level_id === value);
    return level ? level.label : value;
  }
  return String(value);
}

export function sortFactors(factors: Factor[]): Factor[] {
  return [...factors].sort((a, b) => a.order - b.order || a.name.localeCompare(b.name));
}

export function buildRows(
  combinations: Combination[],
  measurements: Measurement[],
  responses: ResponseEntity[],
  issues: ValidationIssue[] = [],
): WorksheetRow[] {
  const byCell = new Map<string, { actual: Measurement | null; predicted: Measurement | null; missing: Measurement | null }>();
  for (const measurement of measurements) {
    const key = `${measurement.combination_id}::${measurement.response_id}`;
    const slot = byCell.get(key) ?? { actual: null, predicted: null, missing: null };
    if (measurement.value_type === 'ACTUAL' && !slot.actual) slot.actual = measurement;
    if (measurement.value_type === 'PREDICTED' && !slot.predicted) slot.predicted = measurement;
    if (measurement.value_type === 'MISSING' && !slot.missing) slot.missing = measurement;
    byCell.set(key, slot);
  }

  const issuesByCombination = new Map<string, ValidationIssue[]>();
  for (const issue of issues) {
    if (!issue.combination_id) continue;
    const list = issuesByCombination.get(issue.combination_id) ?? [];
    list.push(issue);
    issuesByCombination.set(issue.combination_id, list);
  }

  return combinations.map((combination) => {
    const actual: Record<string, Measurement | null> = {};
    const predicted: Record<string, Measurement | null> = {};
    const missing: Record<string, boolean> = {};
    let actualCount = 0;
    let predictedCount = 0;
    let missingCount = 0;
    for (const response of responses) {
      const slot = byCell.get(`${combination.combination_id}::${response.response_id}`);
      actual[response.response_id] = slot?.actual ?? null;
      predicted[response.response_id] = slot?.predicted ?? null;
      const isMissing = !slot?.actual && !slot?.predicted;
      missing[response.response_id] = isMissing;
      if (slot?.actual) actualCount += 1;
      if (!slot?.actual && slot?.predicted) predictedCount += 1;
      if (isMissing) missingCount += 1;
    }
    const rowIssues = issuesByCombination.get(combination.combination_id) ?? [];
    return {
      combinationId: combination.combination_id,
      factorValues: combination.factor_values,
      factorLabels: {},
      exclusionStatus: combination.exclusion_status,
      exclusionReason: combination.exclusion_reason,
      actual,
      predicted,
      missing,
      actualCount,
      predictedCount,
      missingCount,
      provenance: rowProvenance(actualCount, predictedCount, responses.length),
      issueCount: rowIssues.length,
      errors: rowIssues.filter((issue) => issue.severity === 'error'),
      warnings: rowIssues.filter((issue) => issue.severity === 'warning'),
    };
  });
}

export function withFactorLabels(rows: WorksheetRow[], factors: Factor[]): WorksheetRow[] {
  return rows.map((row) => {
    const labels: Record<string, string> = {};
    for (const factor of factors) {
      labels[factor.factor_id] = displayFactorValue(factor, row.factorValues[factor.factor_id]);
    }
    return { ...row, factorLabels: labels };
  });
}

export interface WorksheetFilters {
  text: string;
  status: 'all' | 'has-actual' | 'has-predicted' | 'missing' | 'partial';
  exclusion: 'all' | 'included' | 'excluded';
  issueOnly: boolean;
}

export const EMPTY_FILTERS: WorksheetFilters = {
  text: '',
  status: 'all',
  exclusion: 'all',
  issueOnly: false,
};

export function filterRows(rows: WorksheetRow[], filters: WorksheetFilters, factors: Factor[]): WorksheetRow[] {
  const needle = filters.text.trim().toLowerCase();
  return rows.filter((row) => {
    if (filters.exclusion !== 'all' && row.exclusionStatus !== filters.exclusion) return false;
    if (filters.issueOnly && row.issueCount === 0) return false;
    if (filters.status !== 'all') {
      if (filters.status === 'has-actual' && row.actualCount === 0) return false;
      if (filters.status === 'has-predicted' && row.predictedCount === 0) return false;
      if (filters.status === 'missing' && row.missingCount === 0) return false;
      if (filters.status === 'partial' && row.provenance !== 'PARTIAL') return false;
    }
    if (!needle) return true;
    if (row.combinationId.toLowerCase().includes(needle)) return true;
    return factors.some((factor) => {
      const label = row.factorLabels[factor.factor_id] ?? '';
      const raw = String(row.factorValues[factor.factor_id] ?? '');
      return label.toLowerCase().includes(needle) || raw.toLowerCase().includes(needle);
    });
  });
}

export type SortKey = 'combination' | 'status' | `factor:${string}` | `actual:${string}` | `predicted:${string}`;

export interface SortState {
  key: SortKey;
  direction: 'asc' | 'desc';
}

export const DEFAULT_SORT: SortState = { key: 'combination', direction: 'asc' };

function sortValue(row: WorksheetRow, key: SortKey): number | string | null {
  if (key === 'combination') return row.combinationId;
  if (key === 'status') return row.provenance;
  if (key.startsWith('factor:')) {
    const factorId = key.slice('factor:'.length);
    const label = row.factorLabels[factorId] ?? row.factorValues[factorId];
    return label ?? null;
  }
  if (key.startsWith('actual:')) {
    return row.actual[key.slice('actual:'.length)]?.value ?? null;
  }
  if (key.startsWith('predicted:')) {
    return row.predicted[key.slice('predicted:'.length)]?.value ?? null;
  }
  return null;
}

export function sortRows(rows: WorksheetRow[], sort: SortState): WorksheetRow[] {
  const factor = sort.direction === 'asc' ? 1 : -1;
  return [...rows].sort((left, right) => {
    const a = sortValue(left, sort.key);
    const b = sortValue(right, sort.key);
    if (a === null && b === null) return left.combinationId.localeCompare(right.combinationId);
    if (a === null) return 1;
    if (b === null) return -1;
    if (typeof a === 'number' && typeof b === 'number') return (a - b) * factor;
    return String(a).localeCompare(String(b), 'ko') * factor;
  });
}

export function summarize(rows: WorksheetRow[], responseCount: number): WorksheetSummary {
  let actualCells = 0;
  let predictedCells = 0;
  let missingCells = 0;
  let rowsComplete = 0;
  let rowsUntouched = 0;
  let errorRows = 0;
  let included = 0;
  for (const row of rows) {
    actualCells += row.actualCount;
    predictedCells += row.predictedCount;
    missingCells += row.missingCount;
    if (row.actualCount === responseCount) rowsComplete += 1;
    if (row.actualCount === 0 && row.predictedCount === 0) rowsUntouched += 1;
    if (row.issueCount > 0) errorRows += 1;
    if (row.exclusionStatus === 'included') included += 1;
  }
  return {
    rows: rows.length,
    included,
    excluded: rows.length - included,
    cells: rows.length * responseCount,
    actualCells,
    predictedCells,
    missingCells,
    rowsComplete,
    rowsUntouched,
    errorRows,
  };
}

export function exportMatrix(
  rows: WorksheetRow[],
  factors: Factor[],
  responses: ResponseEntity[],
): string[][] {
  const headers = [
    'combination_id',
    'exclusion_status',
    'exclusion_reason',
    ...factors.map((factor) => factor.name),
    ...responses.flatMap((response) => [`${response.name}__actual`, `${response.name}__predicted`]),
  ];
  const body = rows.map((row) => [
    row.combinationId,
    row.exclusionStatus,
    row.exclusionReason ?? '',
    ...factors.map((factor) => String(row.factorValues[factor.factor_id] ?? '')),
    ...responses.flatMap((response) => [
      cellText(row.actual[response.response_id]?.value),
      cellText(row.predicted[response.response_id]?.value),
    ]),
  ]);
  return [headers, ...body];
}

function cellText(value: number | null | undefined): string {
  return value === null || value === undefined ? '' : String(value);
}

/** Grid selection helpers (shift range over visible rows). */
export function rangeBetween(visible: WorksheetRow[], fromId: string, toId: string): string[] {
  const start = visible.findIndex((row) => row.combinationId === fromId);
  const end = visible.findIndex((row) => row.combinationId === toId);
  if (start < 0 || end < 0) return [];
  const [min, max] = start <= end ? [start, end] : [end, start];
  return visible.slice(min, max + 1).map((row) => row.combinationId);
}
