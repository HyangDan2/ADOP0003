import { describe, expect, it } from 'vitest';
import {
  clampIndex,
  computeWindow,
  indexOfId,
  pageCountFor,
  pageSlice,
  scrollTopForIndex,
} from '../src/lib/virtualize';

describe('virtualized window arithmetic', () => {
  it('renders only the viewport plus overscan for 10,000 rows', () => {
    const range = computeWindow({
      rowCount: 10000,
      rowHeight: 26,
      viewportHeight: 520,
      scrollTop: 0,
    });
    // 520/26 = 20 visible rows + 1 partial + 6 overscan
    expect(range.start).toBe(0);
    expect(range.end).toBeLessThanOrEqual(33);
    expect(range.rendered).toBeLessThanOrEqual(33);
    expect(range.totalHeight).toBe(260000);
    expect(range.topPad).toBe(0);
    expect(range.bottomPad).toBe((10000 - range.end) * 26);
    expect(range.topPad + range.rendered * 26 + range.bottomPad).toBe(range.totalHeight);
  });

  it('moves the window with the scroll position instead of growing it', () => {
    const range = computeWindow({
      rowCount: 10000,
      rowHeight: 26,
      viewportHeight: 520,
      scrollTop: 5000 * 26,
    });
    expect(range.start).toBe(5000 - 6);
    expect(range.end).toBeGreaterThanOrEqual(5020);
    // 6 overscan above + 20 visible + 6 overscan below
    expect(range.end - range.start).toBe(32);
    expect(range.topPad).toBe((5000 - 6) * 26);
  });

  it('clamps at the end of the list so the last rows are reachable', () => {
    const range = computeWindow({
      rowCount: 10000,
      rowHeight: 26,
      viewportHeight: 520,
      scrollTop: 260000,
    });
    expect(range.end).toBe(10000);
    expect(range.start).toBeGreaterThan(9900);
    expect(range.bottomPad).toBe(0);
  });

  it('handles an empty table and an oversized overscan', () => {
    expect(computeWindow({ rowCount: 0, rowHeight: 26, viewportHeight: 520, scrollTop: 0 })).toEqual({
      start: 0,
      end: 0,
      topPad: 0,
      bottomPad: 0,
      totalHeight: 0,
      rendered: 0,
    });
    const wide = computeWindow({
      rowCount: 50,
      rowHeight: 26,
      viewportHeight: 520,
      scrollTop: 0,
      overscan: 500,
    });
    expect(wide.start).toBe(0);
    expect(wide.end).toBe(50);
    expect(wide.rendered).toBe(50);
  });

  it('ignores non-finite scroll values', () => {
    const range = computeWindow({
      rowCount: 100,
      rowHeight: 26,
      viewportHeight: 260,
      scrollTop: Number.NaN,
    });
    expect(range.start).toBe(0);
    expect(range.end).toBeGreaterThan(0);
  });
});

describe('index helpers', () => {
  it('clamps indices into the row range', () => {
    expect(clampIndex(-5, 10)).toBe(0);
    expect(clampIndex(42, 10)).toBe(9);
    expect(clampIndex(3.9, 10)).toBe(3);
    expect(clampIndex(1, 0)).toBe(0);
  });

  it('finds a row by id', () => {
    const rows = [{ combinationId: 'a' }, { combinationId: 'b' }];
    expect(indexOfId(rows, 'b')).toBe(1);
    expect(indexOfId(rows, 'zzz')).toBe(-1);
    expect(indexOfId(rows, null)).toBe(-1);
  });

  it('scrolls only when the target row leaves the viewport', () => {
    expect(scrollTopForIndex(2, 26, 260, 0)).toBe(0);
    expect(scrollTopForIndex(20, 26, 260, 0)).toBe(20 * 26 + 26 - 260 + 26);
    expect(scrollTopForIndex(1, 26, 260, 520)).toBe(26);
  });
});

describe('paged slices', () => {
  it('returns the same rows a page would show', () => {
    const rows = Array.from({ length: 10 }, (_, index) => index);
    expect(pageSlice(rows, 1, 4)).toEqual([0, 1, 2, 3]);
    expect(pageSlice(rows, 3, 4)).toEqual([8, 9]);
    expect(pageSlice(rows, 9, 4)).toEqual([]);
    expect(pageCountFor(10, 4)).toBe(3);
    expect(pageCountFor(0, 4)).toBe(1);
  });
});
