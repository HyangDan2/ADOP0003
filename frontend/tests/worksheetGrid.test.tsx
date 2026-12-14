import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import { WorksheetGrid } from '../src/components/worksheetGrid';
import type { Factor, ResponseEntity } from '../src/api/types';
import type { WorksheetRow } from '../src/lib/worksheet';

const factors = [
  {
    factor_id: 'fac_1',
    project_id: 'prj_1',
    name: 'resin_ratio',
    display_name: '수지 배합비',
    factor_type: 'continuous',
    unit: 'wt%',
    description: '',
    levels: [],
    range: { min: 40, max: 50, step: 5 },
    discrete_values: [],
    order: 0,
    created_at: '2026-12-15T00:00:00Z',
    updated_at: '2026-12-15T00:00:00Z',
  },
] as Factor[];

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

function makeRows(count: number): WorksheetRow[] {
  return Array.from({ length: count }, (_, index) => ({
    combinationId: `cmb_${index}`,
    factorValues: { fac_1: 40 + (index % 3) * 5 },
    factorLabels: { fac_1: String(40 + (index % 3) * 5) },
    exclusionStatus: 'included',
    exclusionReason: null,
    actual: {},
    predicted: {},
    missing: { rsp_1: true },
    actualCount: 0,
    predictedCount: 0,
    missingCount: 1,
    provenance: 'MISSING',
    issueCount: 0,
    errors: [],
    warnings: [],
  }));
}

function renderGrid(overrides: Partial<React.ComponentProps<typeof WorksheetGrid>> = {}) {
  const props: React.ComponentProps<typeof WorksheetGrid> = {
    rows: makeRows(10000),
    factors,
    responses,
    selected: new Set<string>(),
    active: null,
    editing: null,
    sort: { key: 'combination', direction: 'asc' },
    virtual: true,
    rowHeight: 26,
    viewportHeight: 520,
    onSort: vi.fn(),
    onToggleRow: vi.fn(),
    onSelectRange: vi.fn(),
    onSelectAll: vi.fn(),
    onSetActive: vi.fn(),
    onStartEdit: vi.fn(),
    onCommit: vi.fn(async () => true),
    onCancelEdit: vi.fn(),
    onPasteMatrix: vi.fn(),
    onCopy: vi.fn(),
    ...overrides,
  };
  const view = render(<WorksheetGrid {...props} />);
  return { ...view, props };
}

describe('virtualized worksheet grid', () => {
  it('renders a few dozen rows for 10,000 rows instead of the whole table', () => {
    const { container } = renderGrid();
    const rendered = screen.getAllByTestId('worksheet-row');
    expect(rendered.length).toBeGreaterThan(0);
    expect(rendered.length).toBeLessThanOrEqual(40);
    expect(rendered.length).toBeLessThan(100);

    const grid = screen.getByRole('grid');
    expect(grid.getAttribute('aria-rowcount')).toBe('10000');

    const top = container.querySelector('[data-testid="pad-top"]') as HTMLElement | null;
    const bottom = container.querySelector('[data-testid="pad-bottom"]');
    // No top spacer at scroll 0; the bottom spacer carries the remaining 9,9xx rows.
    expect(top).toBeNull();
    expect(bottom).not.toBeNull();
  });

  it('moves the rendered window when the grid scrolls', () => {
    const { container } = renderGrid();
    const scroller = screen.getByTestId('worksheet-scroller');
    expect(container.querySelector('[data-testid="pad-top"]')).toBeNull();

    fireEvent.scroll(scroller, { target: { scrollTop: 5000 * 26 } });

    const rendered = screen.getAllByTestId('worksheet-row');
    // The window starts six rows before the first visible row (overscan).
    expect(rendered[0].querySelector('td.mono')?.getAttribute('title')).toBe('cmb_4994');
    expect(rendered.length).toBeLessThanOrEqual(40);
    expect(container.querySelector('[data-testid="pad-top"]')).not.toBeNull();
  });

  it('renders one page of rows in paged mode', () => {
    renderGrid({ virtual: false, page: 2, pageSize: 50 });
    const rendered = screen.getAllByTestId('worksheet-row');
    expect(rendered).toHaveLength(50);
    expect(rendered[0].querySelector('td.mono')?.getAttribute('title')).toBe('cmb_50');
    expect(screen.queryByTestId('pad-bottom')).toBeNull();
  });

  it('moves the active cell with the keyboard over the filtered list', () => {
    const onSetActive = vi.fn();
    renderGrid({ active: { rowId: 'cmb_0', responseId: 'rsp_1' }, onSetActive });
    fireEvent.keyDown(screen.getByRole('grid'), { key: 'ArrowDown' });
    expect(onSetActive).toHaveBeenCalledWith({ rowId: 'cmb_1', responseId: 'rsp_1' });
    fireEvent.keyDown(screen.getByRole('grid'), { key: 'ArrowRight' });
    expect(onSetActive).toHaveBeenCalledTimes(2);
  });

  it('hands pasted TSV to the screen with the start cell', () => {
    const onPasteMatrix = vi.fn();
    renderGrid({
      active: { rowId: 'cmb_3', responseId: 'rsp_1' },
      onPasteMatrix,
    });
    fireEvent.paste(screen.getByRole('grid'), {
      clipboardData: { getData: () => '10\t20\n30\t40' },
    });
    expect(onPasteMatrix).toHaveBeenCalledWith(
      [
        ['10', '20'],
        ['30', '40'],
      ],
      { rowIndex: 3, columnIndex: 0 },
    );
  });

  it('edits a cell in place and commits on Enter', async () => {
    const onCommit = vi.fn(async () => true);
    const onCancelEdit = vi.fn();
    renderGrid({
      active: { rowId: 'cmb_0', responseId: 'rsp_1' },
      editing: { rowId: 'cmb_0', responseId: 'rsp_1' },
      onCommit,
      onCancelEdit,
      rows: makeRows(20),
    });
    const input = screen.getByTestId('cell-input-cmb_0-rsp_1');
    fireEvent.change(input, { target: { value: '12.5' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(onCommit).toHaveBeenCalledWith(expect.objectContaining({ combinationId: 'cmb_0' }), responses[0], '12.5');
  });

  it('selects the rendered page through the header checkbox', () => {
    const onSelectAll = vi.fn();
    renderGrid({ virtual: false, page: 1, pageSize: 10, onSelectAll });
    const checkbox = screen.getByLabelText('현재 표시 행 전체 선택');
    fireEvent.click(checkbox);
    expect(onSelectAll).toHaveBeenCalledWith(true);
  });
});
