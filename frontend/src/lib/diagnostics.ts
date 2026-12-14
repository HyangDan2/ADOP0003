/**
 * Reading R1.1 numerical evidence off the wire.
 *
 * The R1.1 contract (PICKLE-R11-GATE-A-CONTRACT-DIFF §2) puts engine diagnostics in a
 * free-form `ModelVersion.training_diagnostics` object and adds optional interval fields to
 * `PredictionRecord`. The engine, not this UI, decides what those numbers mean, so this
 * module never computes a diagnostic: it normalises what arrived, keeps every unknown key
 * visible instead of dropping it, and reports "not provided" when a field is null.
 *
 * That distinction matters for Gate C/D: a screen that invents a VIF or draws an interval
 * the engine did not return would look like evidence while being none.
 */

import type { EvaluationMetrics } from '../api/types';
import type { PredictionRecord } from '../api/wire';

export type VifLevel = 'ok' | 'watch' | 'high';

export interface VifEntry {
  term: string;
  value: number;
  level: VifLevel;
}

export interface ResidualSummary {
  count: number | null;
  mean: number | null;
  std: number | null;
  maxAbs: number | null;
}

export interface OutlierEntry {
  id: string;
  detail: string | null;
}

export interface DiagnosticsView {
  /** True when the model carried a non-empty diagnostics object. */
  provided: boolean;
  vif: VifEntry[];
  vifMax: number | null;
  conditionNumber: number | null;
  residuals: ResidualSummary | null;
  outliers: OutlierEntry[];
  outlierCount: number | null;
  warnings: string[];
  /** Keys the UI does not interpret, shown verbatim so nothing is silently hidden. */
  extra: Array<{ key: string; value: string }>;
  raw: Record<string, unknown> | null;
}

export const EMPTY_DIAGNOSTICS: DiagnosticsView = {
  provided: false,
  vif: [],
  vifMax: null,
  conditionNumber: null,
  residuals: null,
  outliers: [],
  outlierCount: null,
  warnings: [],
  extra: [],
  raw: null,
};

/**
 * Display thresholds only — the textbook conventions (5 / 10), not an engine verdict.
 * Gate A §6.15 requires VIF and condition number to be *reported*; judging them is the
 * reviewer's job, so the UI labels them as reference bands.
 */
export function vifLevel(value: number): VifLevel {
  if (!Number.isFinite(value)) return 'ok';
  if (value > 10) return 'high';
  if (value > 5) return 'watch';
  return 'ok';
}

function asNumber(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

function asRecord(value: unknown): Record<string, unknown> | null {
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    return value as Record<string, unknown>;
  }
  return null;
}

function asString(value: unknown): string | null {
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  return null;
}

function parseVif(raw: unknown): VifEntry[] {
  const entries: VifEntry[] = [];
  if (Array.isArray(raw)) {
    for (const item of raw) {
      const record = asRecord(item);
      if (!record) continue;
      const term = asString(record.term ?? record.name ?? record.feature ?? record.column);
      const value = asNumber(record.vif ?? record.value ?? record.score);
      if (!term || value === null) continue;
      entries.push({ term, value, level: vifLevel(value) });
    }
    return entries.sort((left, right) => right.value - left.value);
  }
  const record = asRecord(raw);
  if (record) {
    for (const [term, value] of Object.entries(record)) {
      const numeric = asNumber(value);
      if (numeric === null) continue;
      entries.push({ term, value: numeric, level: vifLevel(numeric) });
    }
  }
  return entries.sort((left, right) => right.value - left.value);
}

function parseResiduals(raw: unknown): ResidualSummary | null {
  const record = asRecord(raw);
  if (!record) return null;
  const summary: ResidualSummary = {
    count: asNumber(record.count ?? record.n ?? record.samples),
    mean: asNumber(record.mean ?? record.mean_residual ?? record.bias),
    std: asNumber(record.std ?? record.sd ?? record.std_residual),
    maxAbs: asNumber(record.max_abs ?? record.maxabs ?? record.max_absolute ?? record.max),
  };
  if (
    summary.count === null &&
    summary.mean === null &&
    summary.std === null &&
    summary.maxAbs === null
  ) {
    return null;
  }
  return summary;
}

function parseOutliers(raw: unknown): OutlierEntry[] {
  if (!Array.isArray(raw)) return [];
  const entries: OutlierEntry[] = [];
  for (const [index, item] of raw.entries()) {
    if (typeof item === 'string' || typeof item === 'number') {
      entries.push({ id: String(item), detail: null });
      continue;
    }
    const record = asRecord(item);
    if (!record) continue;
    const id =
      asString(
        record.combination_id ?? record.id ?? record.index ?? record.term ?? record.row ?? null,
      ) ?? `#${index + 1}`;
    const detailParts = [
      asString(record.residual) !== null ? `잔차 ${asString(record.residual)}` : null,
      asString(record.studentized_residual) !== null
        ? `studentized ${asString(record.studentized_residual)}`
        : null,
      asString(record.leverage) !== null ? `leverage ${asString(record.leverage)}` : null,
      asString(record.reason),
    ].filter((part): part is string => Boolean(part));
    entries.push({ id, detail: detailParts.length ? detailParts.join(' · ') : null });
  }
  return entries;
}

function parseWarnings(raw: unknown): string[] {
  if (typeof raw === 'string' && raw.trim()) return [raw.trim()];
  if (!Array.isArray(raw)) return [];
  return raw
    .map((item) => {
      if (typeof item === 'string') return item;
      const record = asRecord(item);
      if (!record) return null;
      return asString(record.message ?? record.code ?? record.warning);
    })
    .filter((item): item is string => Boolean(item));
}

const INTERPRETED_KEYS = new Set([
  'vif',
  'variance_inflation_factor',
  'condition_number',
  'conditionnumber',
  'kappa',
  'residuals',
  'residual_summary',
  'outliers',
  'outlier_count',
  'warnings',
  'solver_warnings',
]);

function formatExtra(value: unknown): string {
  if (value === null || value === undefined) return 'null';
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  if (typeof value === 'string') return value;
  try {
    const serialized = JSON.stringify(value);
    return serialized.length > 240 ? `${serialized.slice(0, 237)}…` : serialized;
  } catch {
    return String(value);
  }
}

export function normalizeDiagnostics(
  raw: Record<string, unknown> | null | undefined,
): DiagnosticsView {
  if (!raw || Object.keys(raw).length === 0) return { ...EMPTY_DIAGNOSTICS };
  const vif = parseVif(raw.vif ?? raw.variance_inflation_factor);
  const conditionNumber = asNumber(
    raw.condition_number ?? raw.conditionNumber ?? raw.kappa ?? null,
  );
  const residuals = parseResiduals(raw.residuals ?? raw.residual_summary);
  const outliers = parseOutliers(raw.outliers);
  const outlierCount =
    asNumber(raw.outlier_count ?? raw.outliers_count ?? null) ??
    (outliers.length > 0 ? outliers.length : null);
  const warnings = [...parseWarnings(raw.warnings), ...parseWarnings(raw.solver_warnings)];
  const extra: Array<{ key: string; value: string }> = [];
  for (const [key, value] of Object.entries(raw)) {
    if (INTERPRETED_KEYS.has(key.toLowerCase())) continue;
    extra.push({ key, value: formatExtra(value) });
  }
  return {
    provided: true,
    vif,
    vifMax: vif.length > 0 ? vif[0].value : null,
    conditionNumber,
    residuals,
    outliers,
    outlierCount,
    warnings,
    extra,
    raw,
  };
}

// ---------------------------------------------------------------------------
// Intervals (prediction interval vs confidence interval)
// ---------------------------------------------------------------------------

export interface IntervalPoint {
  predictionId: string;
  combinationId: string | null;
  responseId: string;
  point: number | null;
  /** Interval for the model's mean response — never narrowed into a PI or vice versa. */
  confidence: [number, number] | null;
  /** Interval for a new observation — always at least as wide as the CI when both exist. */
  prediction: [number, number] | null;
  level: number | null;
  constraintApplied: string | null;
  violations: string[];
  outOfDomain: boolean;
}

function pair(
  lower: Record<string, number> | null | undefined,
  upper: Record<string, number> | null | undefined,
  responseId: string,
): [number, number] | null {
  const lo = lower?.[responseId];
  const hi = upper?.[responseId];
  if (typeof lo !== 'number' || typeof hi !== 'number') return null;
  if (!Number.isFinite(lo) || !Number.isFinite(hi)) return null;
  return lo <= hi ? [lo, hi] : null;
}

export function intervalPoints(records: PredictionRecord[], responseId: string): IntervalPoint[] {
  return records.map((record) => ({
    predictionId: record.prediction_id,
    combinationId: record.combination_id,
    responseId,
    point: record.predicted_values[responseId] ?? null,
    confidence: pair(record.confidence_interval_lower, record.confidence_interval_upper, responseId),
    prediction: pair(record.prediction_interval_lower, record.prediction_interval_upper, responseId),
    level: record.interval_level ?? null,
    constraintApplied: record.constraint_applied?.[responseId] ?? null,
    violations: record.constraint_violation
      .filter((violation) => violation.response_id === responseId)
      .map((violation) => violation.message),
    outOfDomain: record.out_of_domain_warning?.is_out_of_domain ?? false,
  }));
}

export function intervalWidth(interval: [number, number] | null): number | null {
  return interval ? interval[1] - interval[0] : null;
}

export interface CoverageVerdict {
  state: 'valid' | 'unverified' | 'unknown';
  label: string;
  detail: string;
}

/**
 * Gate A §6.13: a nominal 95% prediction interval has to land in 90–98% empirical
 * out-of-sample coverage. Anything outside that band is shown as unverified rather than as
 * a working interval, and a missing value stays "unknown" instead of being filled in.
 */
export function coverageVerdict(coverage: number | null | undefined): CoverageVerdict {
  if (coverage === null || coverage === undefined || !Number.isFinite(coverage)) {
    return {
      state: 'unknown',
      label: '커버리지 미제공',
      detail: '엔진이 interval_coverage를 반환하지 않았습니다. 구간의 통계적 유효성은 확인되지 않았습니다.',
    };
  }
  if (coverage >= 0.9 && coverage <= 0.98) {
    return {
      state: 'valid',
      label: '커버리지 확인 구간',
      detail: `실측 커버리지 ${(coverage * 100).toFixed(1)}% — Gate A §6.13 목표(90~98%) 안입니다.`,
    };
  }
  return {
    state: 'unverified',
    label: '통계적 유효성 미확인',
    detail: `실측 커버리지 ${(coverage * 100).toFixed(1)}% — Gate A §6.13 목표(90~98%) 밖입니다. 구간을 그대로 신뢰하지 마세요.`,
  };
}

// ---------------------------------------------------------------------------
// Optional R1.1 metrics
// ---------------------------------------------------------------------------

export interface MetricField {
  key: 'adjusted_r2_macro' | 'constraint_violation_rate' | 'interval_coverage';
  label: string;
  value: number | null;
  kind: 'score' | 'rate';
  hint: string;
}

export function optionalMetrics(metrics: EvaluationMetrics | null | undefined): MetricField[] {
  return [
    {
      key: 'adjusted_r2_macro',
      label: '조정 R² (macro)',
      value: metrics?.adjusted_r2_macro ?? null,
      kind: 'score',
      hint: '응답별 조정 R²의 거시 평균 — 항 수에 벌점을 준 값입니다.',
    },
    {
      key: 'constraint_violation_rate',
      label: '제약 위반율',
      value: metrics?.constraint_violation_rate ?? null,
      kind: 'rate',
      hint: '채점된 예측 중 제약을 벗어난 비율입니다.',
    },
    {
      key: 'interval_coverage',
      label: '구간 커버리지',
      value: metrics?.interval_coverage ?? null,
      kind: 'rate',
      hint: '구간의 표본외 실측 커버리지입니다. Gate A 목표는 90~98%입니다.',
    },
  ];
}

export function hasAnyOptionalMetric(metrics: EvaluationMetrics | null | undefined): boolean {
  return optionalMetrics(metrics).some((field) => field.value !== null);
}
