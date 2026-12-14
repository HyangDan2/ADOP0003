/**
 * Row windowing for the worksheet.
 *
 * A 10,000-row combination table cannot be handed to the DOM row by row: the browser
 * freezes while it lays out tens of thousands of cells. The grid therefore renders only
 * the rows inside the viewport (plus a small overscan) and stands in for the rest with
 * two spacer rows, so scrolling still reaches every row and the scrollbar is honest.
 *
 * Everything here is pure arithmetic — no DOM measurement — so the rendered window from a
 * given scroll position is reproducible in tests and identical on screen.
 */

export interface WindowParams {
  rowCount: number;
  rowHeight: number;
  viewportHeight: number;
  scrollTop: number;
  /** Rows rendered above and below the viewport to avoid blank bands while scrolling. */
  overscan?: number;
}

export interface WindowRange {
  /** First rendered row index (inclusive). */
  start: number;
  /** Last rendered row index (exclusive). */
  end: number;
  /** Height of the spacer row above the rendered rows, in px. */
  topPad: number;
  /** Height of the spacer row below the rendered rows, in px. */
  bottomPad: number;
  /** Height the body would have if every row were rendered, in px. */
  totalHeight: number;
  /** Rows rendered in this window. */
  rendered: number;
}

export const DEFAULT_ROW_HEIGHT = 26;
export const DEFAULT_VIEWPORT_HEIGHT = 520;
export const DEFAULT_OVERSCAN = 6;

export function clampIndex(value: number, count: number): number {
  if (count <= 0) return 0;
  if (!Number.isFinite(value)) return 0;
  return Math.min(count - 1, Math.max(0, Math.trunc(value)));
}

export function computeWindow({
  rowCount,
  rowHeight,
  viewportHeight,
  scrollTop,
  overscan = DEFAULT_OVERSCAN,
}: WindowParams): WindowRange {
  const height = Math.max(1, rowHeight);
  const count = Math.max(0, Math.trunc(rowCount));
  if (count === 0) {
    return { start: 0, end: 0, topPad: 0, bottomPad: 0, totalHeight: 0, rendered: 0 };
  }
  const visibleRows = Math.max(1, Math.ceil(Math.max(1, viewportHeight) / height));
  const maxScrollTop = Math.max(0, count * height - Math.max(1, viewportHeight));
  const requested = Number.isFinite(scrollTop) ? scrollTop : 0;
  const top = Math.min(maxScrollTop, Math.max(0, requested));
  const firstVisible = Math.floor(top / height);
  const start = Math.max(0, firstVisible - Math.max(0, overscan));
  const end = Math.min(count, firstVisible + visibleRows + Math.max(0, overscan));
  return {
    start,
    end,
    topPad: start * height,
    bottomPad: Math.max(0, (count - end) * height),
    totalHeight: count * height,
    rendered: Math.max(0, end - start),
  };
}

/** Scroll position that brings `index` into view with one row of margin. */
export function scrollTopForIndex(
  index: number,
  rowHeight: number,
  viewportHeight: number,
  currentTop: number,
): number {
  const height = Math.max(1, rowHeight);
  const top = Math.max(0, index) * height;
  const bottom = top + height;
  if (top < currentTop) return top;
  if (bottom > currentTop + viewportHeight) {
    return Math.max(0, bottom - viewportHeight + height);
  }
  return currentTop;
}

export function indexOfId(rows: Array<{ combinationId: string }>, id: string | null): number {
  if (!id) return -1;
  return rows.findIndex((row) => row.combinationId === id);
}

/**
 * Page slice used when the user prefers pagination over windowing. Shared so both modes
 * show exactly the same rows for the same filters.
 */
export function pageSlice<T>(rows: T[], page: number, pageSize: number): T[] {
  const size = Math.max(1, Math.trunc(pageSize));
  const current = Math.max(1, Math.trunc(page));
  return rows.slice((current - 1) * size, current * size);
}

export function pageCountFor(rowCount: number, pageSize: number): number {
  return Math.max(1, Math.ceil(Math.max(0, rowCount) / Math.max(1, pageSize)));
}
