/** Display formatting shared by every Workbench screen (consistent digits and units). */

const groupFormatter = new Intl.NumberFormat('ko-KR', { maximumFractionDigits: 20 });

export function formatInteger(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  return groupFormatter.format(Math.round(value));
}

export function formatNumber(
  value: number | null | undefined,
  digits = 3,
): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  if (!Number.isFinite(value)) return '—';
  const magnitude = Math.abs(value);
  const effective = magnitude >= 1000 ? Math.min(digits, 1) : digits;
  return new Intl.NumberFormat('ko-KR', {
    minimumFractionDigits: 0,
    maximumFractionDigits: effective,
  }).format(value);
}

/** Metrics get four significant places, but very large RMSE values stay readable. */
export function formatMetric(value: number | null | undefined, digits = 4): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  if (!Number.isFinite(value)) return '—';
  if (value !== 0 && Math.abs(value) < 0.0001) {
    return value.toExponential(2);
  }
  return new Intl.NumberFormat('ko-KR', {
    maximumFractionDigits: Math.abs(value) >= 100 ? 2 : digits,
  }).format(value);
}

/** Ratio in [0,1] rendered as a percentage. */
export function formatRate(ratio: number | null | undefined, digits = 1): string {
  if (ratio === null || ratio === undefined || Number.isNaN(ratio)) return '—';
  return `${new Intl.NumberFormat('ko-KR', { maximumFractionDigits: digits }).format(ratio * 100)}%`;
}

/** Signed change values: keeps tiny deltas readable instead of printing “0”. */
export function formatDelta(value: number | null | undefined, digits = 3): string {
  if (value === null || value === undefined || Number.isNaN(value)) return '—';
  if (value !== 0 && Math.abs(value) < 0.001) return value.toExponential(2);
  const formatted = formatNumber(value, digits);
  return value > 0 ? `+${formatted}` : formatted;
}

export function formatWithUnit(
  value: number | null | undefined,
  unit: string | null,
  digits = 3,
): string {
  const text = formatNumber(value, digits);
  if (text === '—' || !unit) return text;
  return unit === '%' ? `${text}%` : `${text} ${unit}`;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const pad = (input: number) => String(input).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(
    date.getHours(),
  )}:${pad(date.getMinutes())}`;
}

export function formatDate(iso: string | null | undefined): string {
  const stamp = formatDateTime(iso);
  return stamp === '—' ? stamp : stamp.slice(0, 10);
}

export function shortId(id: string | null | undefined, keep = 10): string {
  if (!id) return '—';
  if (id.length <= keep + 4) return id;
  return `${id.slice(0, keep)}…`;
}

/** Ratio of a over b, guarding division by zero. */
export function ratio(a: number, b: number): number | null {
  if (!b) return null;
  return a / b;
}

export function sum(values: number[]): number {
  return values.reduce((total, value) => total + value, 0);
}

export function mean(values: number[]): number | null {
  if (values.length === 0) return null;
  return sum(values) / values.length;
}
