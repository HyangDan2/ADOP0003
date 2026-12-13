import { describe, expect, it } from 'vitest';
import { formatDateTime, formatInteger, formatMetric, formatNumber, formatRate, mean, ratio, shortId } from '../src/lib/format';

describe('display formatting', () => {
  it('formats integers with grouping and dashes for null', () => {
    expect(formatInteger(12345)).toBe('12,345');
    expect(formatInteger(0)).toBe('0');
    expect(formatInteger(null)).toBe('—');
    expect(formatInteger(undefined)).toBe('—');
  });

  it('keeps large numbers readable and small metrics precise', () => {
    expect(formatNumber(1234.5678, 3)).toBe('1,234.6');
    expect(formatNumber(12.3456, 3)).toBe('12.346');
    expect(formatNumber(null)).toBe('—');
    expect(formatMetric(0.00001234)).toBe('1.23e-5');
    expect(formatMetric(123.456)).toBe('123.46');
    expect(formatMetric(0.987654)).toBe('0.9877');
  });

  it('renders ratios as percentages with a guard for zero denominators', () => {
    expect(formatRate(0.125)).toBe('12.5%');
    expect(formatRate(ratio(3, 0))).toBe('—');
    expect(formatRate(ratio(1, 4), 0)).toBe('25%');
  });

  it('renders timestamps in local YYYY-MM-DD HH:mm form', () => {
    const formatted = formatDateTime('2026-12-13T12:34:56Z');
    expect(formatted).toMatch(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/);
    expect(formatDateTime(null)).toBe('—');
    expect(formatDateTime('not-a-date')).toBe('not-a-date');
  });

  it('shortens identifiers without hiding them completely', () => {
    expect(shortId('cmb_0123456789abcdef0123')).toBe('cmb_012345…');
    expect(shortId(null)).toBe('—');
  });

  it('averages without dividing by zero', () => {
    expect(mean([2, 4, 6])).toBe(4);
    expect(mean([])).toBeNull();
  });
});
