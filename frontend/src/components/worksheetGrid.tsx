import { useEffect, useMemo, useRef, useState } from 'react';
import type { Factor, ResponseEntity } from '../api/types';
import { parseTsv } from '../lib/delimited';
import { formatDateTime, formatNumber } from '../lib/format';
import {
  DEFAULT_OVERSCAN,
  DEFAULT_ROW_HEIGHT,
  DEFAULT_VIEWPORT_HEIGHT,
  clampIndex,
  computeWindow,
  indexOfId,
  scrollTopForIndex,
} from '../lib/virtualize';
import type { SortKey, SortState, WorksheetRow } from '../lib/worksheet';
import { Pill, ProvenanceBadge } from './ui';

/**
 * The worksheet grid.
 *
 * Two display modes share one body renderer:
 *   - windowed (`virtual`): every filtered row stays addressable through the scrollbar, but
 *     only the rows in the viewport (+overscan) exist in the DOM. 10k combinations render in
 *     a few dozen <tr> nodes instead of 10,000.
 *   - paged: the classic page slice, kept because it is what the R1.0 worksheet did and some
 *     operators prefer it.
 * Editing, keyboard navigation, copy/paste and provenance marking are identical in both.
 */

export interface CellRef {
  rowId: string;
  responseId: string;
}

export interface ClipboardStart {
  rowIndex: number;
  columnIndex: number;
}

export interface WorksheetGridProps {
  rows: WorksheetRow[];
  factors: Factor[];
  responses: ResponseEntity[];
  selected: Set<string>;
  active: CellRef | null;
  editing: CellRef | null;
  sort: SortState;
  virtual: boolean;
  page?: number;
  pageSize?: number;
  rowHeight?: number;
  viewportHeight?: number;
  overscan?: number;
  onSort: (key: SortKey) => void;
  onToggleRow: (id: string) => void;
  onSelectRange: (ids: string[]) => void;
  onSelectAll: (checked: boolean) => void;
  onSetActive: (cell: CellRef) => void;
  onStartEdit: (row: WorksheetRow, response: ResponseEntity) => void;
  onCommit: (row: WorksheetRow, response: ResponseEntity, text: string) => Promise<boolean>;
  onCancelEdit: () => void;
  onPasteMatrix: (matrix: string[][], start: ClipboardStart) => void;
  onCopy: (event: React.ClipboardEvent<HTMLElement>) => void;
  onRequestPage?: (index: number) => void;
  onWindowChange?: (range: { start: number; end: number }) => void;
  onIssueClick?: (rowId: string) => void;
}

export function WorksheetGrid({
  rows,
  factors,
  responses,
  selected,
  active,
  editing,
  sort,
  virtual,
  page = 1,
  pageSize = 50,
  rowHeight = DEFAULT_ROW_HEIGHT,
  viewportHeight = DEFAULT_VIEWPORT_HEIGHT,
  overscan = DEFAULT_OVERSCAN,
  onSort,
  onToggleRow,
  onSelectRange,
  onSelectAll,
  onSetActive,
  onStartEdit,
  onCommit,
  onCancelEdit,
  onPasteMatrix,
  onCopy,
  onRequestPage,
  onWindowChange,
  onIssueClick,
}: WorksheetGridProps) {
  const scroller = useRef<HTMLDivElement | null>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [viewport, setViewport] = useState(viewportHeight);
  const [lastClicked, setLastClicked] = useState<string | null>(null);

  const pageStart = Math.max(0, (Math.max(1, page) - 1) * Math.max(1, pageSize));
  const window = useMemo(
    () =>
      computeWindow({
        rowCount: rows.length,
        rowHeight,
        viewportHeight: viewport || viewportHeight,
        scrollTop,
        overscan,
      }),
    [rows.length, rowHeight, viewport, viewportHeight, scrollTop, overscan],
  );

  const start = virtual ? window.start : Math.min(pageStart, rows.length);
  const end = virtual ? window.end : Math.min(rows.length, pageStart + Math.max(1, pageSize));
  const viewRows = useMemo(() => rows.slice(start, end), [rows, start, end]);
  const topPad = virtual ? window.topPad : 0;
  const bottomPad = virtual ? window.bottomPad : 0;
  const columnCount = factors.length + responses.length * 2 + 4;

  useEffect(() => {
    onWindowChange?.({ start, end });
  }, [onWindowChange, start, end]);

  // Measure the viewport once per mount; a fixed fallback keeps tests and SSR deterministic.
  useEffect(() => {
    const element = scroller.current;
    if (!element) return;
    const height = element.clientHeight;
    if (height > 0) setViewport(height);
  }, []);

  const activeIndex = indexOfId(rows, active?.rowId ?? null);
  const activeColumn = active ? responses.findIndex((item) => item.response_id === active.responseId) : -1;

  const setActiveAt = (index: number, column: number) => {
    const row = rows[clampIndex(index, rows.length)];
    const response = responses[clampIndex(column, responses.length)];
    if (!row || !response) return;
    onSetActive({ rowId: row.combinationId, responseId: response.response_id });
    if (!virtual) {
      const pageIndex = Math.floor(index / Math.max(1, pageSize));
      if (pageIndex !== Math.max(1, page) - 1) onRequestPage?.(index);
      return;
    }
    const element = scroller.current;
    if (!element) return;
    const nextTop = scrollTopForIndex(index, rowHeight, viewport || viewportHeight, element.scrollTop);
    if (nextTop !== element.scrollTop) {
      element.scrollTop = nextTop;
      setScrollTop(nextTop);
    }
  };

  const moveActive = (rowDelta: number, columnDelta: number) => {
    if (activeIndex < 0 || activeColumn < 0) return;
    setActiveAt(activeIndex + rowDelta, activeColumn + columnDelta);
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (editing) return;
    if (!active) return;
    switch (event.key) {
      case 'ArrowDown':
        event.preventDefault();
        moveActive(1, 0);
        break;
      case 'ArrowUp':
        event.preventDefault();
        moveActive(-1, 0);
        break;
      case 'ArrowLeft':
        event.preventDefault();
        moveActive(0, -1);
        break;
      case 'ArrowRight':
      case 'Tab':
        event.preventDefault();
        moveActive(0, 1);
        break;
      case 'Enter': {
        const row = rows[activeIndex];
        const response = responses[activeColumn];
        if (row && response) {
          event.preventDefault();
          onStartEdit(row, response);
        }
        break;
      }
      default:
        break;
    }
  };

  const handlePaste = (event: React.ClipboardEvent<HTMLDivElement>) => {
    if (activeIndex < 0 || activeColumn < 0) return;
    const text = event.clipboardData.getData('text/plain');
    if (!text) return;
    event.preventDefault();
    const matrix = parseTsv(text);
    if (matrix.length === 0) return;
    onPasteMatrix(matrix, { rowIndex: activeIndex, columnIndex: activeColumn });
  };

  const sortHeader = (key: SortKey, label: string) => (
    <button
      type="button"
      className={sort.key === key ? 'sort-btn active' : 'sort-btn'}
      onClick={() => onSort(key)}
    >
      {label}
      {sort.key === key ? <span aria-hidden="true">{sort.direction === 'asc' ? ' ▲' : ' ▼'}</span> : null}
    </button>
  );

  const toggleRow = (rowId: string, shift: boolean) => {
    if (shift && lastClicked) {
      const from = rows.findIndex((row) => row.combinationId === lastClicked);
      const to = rows.findIndex((row) => row.combinationId === rowId);
      if (from >= 0 && to >= 0) {
        const [min, max] = from <= to ? [from, to] : [to, from];
        onSelectRange(rows.slice(min, max + 1).map((row) => row.combinationId));
        setLastClicked(rowId);
        return;
      }
    }
    onToggleRow(rowId);
    setLastClicked(rowId);
  };

  return (
    <div
      className="sheet-wrap"
      ref={scroller}
      tabIndex={0}
      role="grid"
      aria-label="배합 워크시트"
      aria-rowcount={rows.length}
      aria-colcount={columnCount}
      onKeyDown={handleKeyDown}
      onPaste={handlePaste}
      onCopy={onCopy}
      onScroll={(event) => {
        if (virtual) setScrollTop(event.currentTarget.scrollTop);
      }}
      data-testid="worksheet-scroller"
      data-virtual={virtual ? 'true' : 'false'}
    >
      <table className="sheet">
        <thead>
          <tr>
            <th className="sel-cell">
              <input
                type="checkbox"
                aria-label="현재 표시 행 전체 선택"
                checked={viewRows.length > 0 && viewRows.every((row) => selected.has(row.combinationId))}
                onChange={(event) => onSelectAll(event.target.checked)}
              />
            </th>
            <th className="sticky-col">상태</th>
            <th>{sortHeader('combination', '배합 ID')}</th>
            {factors.map((factor) => (
              <th key={factor.factor_id}>
                {sortHeader(`factor:${factor.factor_id}`, factor.display_name)}
                {factor.unit ? <span className="th-unit">{factor.unit}</span> : null}
              </th>
            ))}
            {responses.map((response) => (
              <th key={response.response_id} colSpan={2} className="group-head">
                {response.display_name}
                {response.unit ? <span className="th-unit">{response.unit}</span> : null}
              </th>
            ))}
            <th>검증</th>
          </tr>
          <tr className="sub-head">
            <th className="sel-cell" />
            <th className="sticky-col" />
            <th />
            {factors.map((factor) => (
              <th key={`sub-${factor.factor_id}`} />
            ))}
            {responses.map((response) => (
              <ResponseSubHeaders key={`sub-${response.response_id}`} response={response} sortHeader={sortHeader} />
            ))}
            <th />
          </tr>
        </thead>
        <tbody>
          {topPad > 0 ? (
            <tr className="pad-row" aria-hidden="true" data-testid="pad-top">
              <td colSpan={columnCount} style={{ height: topPad, padding: 0, border: 0 }} />
            </tr>
          ) : null}
          {viewRows.map((row) => (
            <tr
              key={row.combinationId}
              data-testid="worksheet-row"
              className={[
                selected.has(row.combinationId) ? 'selected' : '',
                row.exclusionStatus === 'excluded' ? 'excluded' : '',
                row.errors.length > 0 ? 'has-error' : '',
              ]
                .filter(Boolean)
                .join(' ')}
            >
              <td className="sel-cell">
                <input
                  type="checkbox"
                  aria-label={`${row.combinationId} 선택`}
                  checked={selected.has(row.combinationId)}
                  onChange={() => undefined}
                  onClick={(event) => toggleRow(row.combinationId, event.shiftKey)}
                />
              </td>
              <td className="sticky-col">
                <div className="status-cell">
                  <ProvenanceBadge state={row.provenance} />
                  {row.exclusionStatus === 'excluded' ? <Pill tone="danger">제외</Pill> : null}
                  {row.provenance === 'PARTIAL' ? (
                    <span className="muted small">
                      {row.actualCount}/{responses.length}
                    </span>
                  ) : null}
                </div>
              </td>
              <td className="mono muted" title={row.combinationId}>
                {row.combinationId.replace('cmb_', '').slice(0, 10)}
              </td>
              {factors.map((factor) => (
                <td key={`${row.combinationId}-${factor.factor_id}`} className="factor-cell">
                  {row.factorLabels[factor.factor_id] ?? '—'}
                </td>
              ))}
              {responses.map((response) => (
                <ResponseCells
                  key={`${row.combinationId}-${response.response_id}`}
                  row={row}
                  response={response}
                  active={active}
                  editing={editing}
                  setActive={onSetActive}
                  onStartEdit={onStartEdit}
                  onCommit={onCommit}
                  onCancel={onCancelEdit}
                  onMoveDown={() => setActiveAt(indexOfId(rows, row.combinationId) + 1, responses.indexOf(response))}
                />
              ))}
              <td>
                {row.issueCount > 0 ? (
                  <button
                    type="button"
                    className="issue-badge"
                    title={[...row.errors, ...row.warnings].map((issue) => issue.message).join('\n')}
                    onClick={() => onIssueClick?.(row.combinationId)}
                  >
                    {row.errors.length > 0 ? '⛔' : '⚠'} {row.issueCount}
                  </button>
                ) : (
                  <span className="muted">—</span>
                )}
              </td>
            </tr>
          ))}
          {bottomPad > 0 ? (
            <tr className="pad-row" aria-hidden="true" data-testid="pad-bottom">
              <td colSpan={columnCount} style={{ height: bottomPad, padding: 0, border: 0 }} />
            </tr>
          ) : null}
        </tbody>
      </table>
    </div>
  );
}

function ResponseSubHeaders({
  response,
  sortHeader,
}: {
  response: ResponseEntity;
  sortHeader: (key: SortKey, label: string) => React.ReactElement;
}) {
  return (
    <>
      <th className="sub actual-head">{sortHeader(`actual:${response.response_id}`, '실측')}</th>
      <th className="sub predicted-head">{sortHeader(`predicted:${response.response_id}`, '예측')}</th>
    </>
  );
}

function ResponseCells({
  row,
  response,
  active,
  editing,
  setActive,
  onStartEdit,
  onCommit,
  onCancel,
  onMoveDown,
}: {
  row: WorksheetRow;
  response: ResponseEntity;
  active: CellRef | null;
  editing: CellRef | null;
  setActive: (cell: CellRef) => void;
  onStartEdit: (row: WorksheetRow, response: ResponseEntity) => void;
  onCommit: (row: WorksheetRow, response: ResponseEntity, text: string) => Promise<boolean>;
  onCancel: () => void;
  onMoveDown: () => void;
}) {
  const actual = row.actual[response.response_id];
  const predicted = row.predicted[response.response_id];
  const isActive = active?.rowId === row.combinationId && active.responseId === response.response_id;
  const isEditing = editing?.rowId === row.combinationId && editing.responseId === response.response_id;
  const [draft, setDraft] = useState('');

  useEffect(() => {
    if (isEditing) {
      setDraft(actual?.value === null || actual?.value === undefined ? '' : String(actual.value));
    }
  }, [isEditing, actual]);

  const cellClass = [
    'num',
    'cell',
    isActive ? 'active' : '',
    actual ? 'has-actual' : '',
    !actual && predicted ? 'has-predicted' : '',
    !actual && !predicted ? 'is-missing' : '',
  ]
    .filter(Boolean)
    .join(' ');

  return (
    <>
      <td
        className={cellClass}
        tabIndex={-1}
        title={
          actual
            ? `ACTUAL ${formatNumber(actual.value, 4)} · ${formatDateTime(actual.timestamp)} · ${actual.measurement_id}`
            : '실측값 없음 — 더블클릭 또는 Enter로 입력'
        }
        onClick={() => setActive({ rowId: row.combinationId, responseId: response.response_id })}
        onDoubleClick={() => onStartEdit(row, response)}
      >
        {isEditing ? (
          <input
            className="cell-input"
            autoFocus
            value={draft}
            aria-label={`${response.display_name} 실측값`}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={async (event) => {
              if (event.key === 'Escape') {
                event.preventDefault();
                onCancel();
              } else if (event.key === 'Enter') {
                event.preventDefault();
                const ok = await onCommit(row, response, draft);
                onCancel();
                if (ok) onMoveDown();
              }
            }}
            data-testid={`cell-input-${row.combinationId}-${response.response_id}`}
          />
        ) : (
          <span className="cell-content">
            {actual ? (
              <>
                <span className="prov-glyph actual" aria-hidden="true">
                  ●
                </span>
                <span className="mono">{formatNumber(actual.value, 4)}</span>
              </>
            ) : (
              <span className="muted">—</span>
            )}
          </span>
        )}
      </td>
      <td
        className="num cell predicted-readonly"
        title={
          predicted
            ? `PREDICTED ${formatNumber(predicted.value, 4)} · model ${predicted.model_version_id ?? '—'}`
            : '예측값 없음'
        }
      >
        {predicted ? (
          <span className="cell-content">
            <span className="prov-glyph predicted" aria-hidden="true">
              ◇
            </span>
            <span className="mono">{formatNumber(predicted.value, 4)}</span>
          </span>
        ) : (
          <span className="muted">—</span>
        )}
      </td>
    </>
  );
}
