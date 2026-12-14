import { useEffect, useMemo, useState } from 'react';
import { api, errorMessage, isApiError } from '../api/client';
import { loadCombinations, loadMeasurements, predictIntoDataset } from '../api/loaders';
import type { DatasetImportResult, DatasetValidationReport } from '../api/wire';
import type { ProjectDetail, ResponseEntity } from '../api/types';
import { useData, useProject } from '../app/ProjectContext';
import { useConfirm, useToast } from '../components/feedback';
import {
  Button,
  Checkbox,
  Empty,
  ErrorBox,
  Field,
  Loading,
  Modal,
  PageHead,
  Panel,
  Pill,
  Segmented,
  Select,
  Stat,
  TextInput,
  Toolbar,
} from '../components/ui';
import { WorksheetGrid, type CellRef, type ClipboardStart } from '../components/worksheetGrid';
import { formatDateTime, formatInteger, formatNumber } from '../lib/format';
import { parseNumericCell, toTsv } from '../lib/delimited';
import { fileToBase64, downloadBase64 } from '../lib/files';
import {
  DEFAULT_SORT,
  EMPTY_FILTERS,
  buildRows,
  filterRows,
  sortFactors,
  sortRows,
  summarize,
  withFactorLabels,
  type SortKey,
  type SortState,
  type WorksheetFilters,
  type WorksheetRow,
} from '../lib/worksheet';
import { pageCountFor, pageSlice } from '../lib/virtualize';
import { settings } from '../lib/settings';
import type { SectionKey } from '../app/nav';

/** Above this many filtered rows the windowed renderer is the sane default. */
const VIRTUAL_THRESHOLD = 200;

export function WorksheetScreen({ onNavigate }: { onNavigate: (section: SectionKey) => void }) {
  const { project, detail, detailLoading } = useProject();
  const projectId = project?.project_id ?? '';
  const toast = useToast();
  const confirm = useConfirm();

  const data = useData(async () => {
    // Sequential on purpose: a 10k-combination project needs ~20 paged reads, and firing
    // validation alongside them is what tips a small host over its thread limit. The
    // worksheet must still open when validation is the thing that fails.
    const combinations = await loadCombinations(api, projectId);
    const measurements = await loadMeasurements(api, projectId);
    let validation: DatasetValidationReport | null = null;
    let validationError: string | null = null;
    try {
      validation = await api.datasets.validate(projectId);
    } catch (cause) {
      validationError = errorMessage(cause);
    }
    return { combinations, measurements, validation, validationError };
  }, [projectId]);

  const [filters, setFilters] = useState<WorksheetFilters>(EMPTY_FILTERS);
  const [sort, setSort] = useState<SortState>(DEFAULT_SORT);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(settings.ui().pageSize);
  const [virtual, setVirtual] = useState(true);
  const [windowRange, setWindowRange] = useState<{ start: number; end: number }>({ start: 0, end: 0 });
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [active, setActive] = useState<CellRef | null>(null);
  const [editing, setEditing] = useState<CellRef | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [importOpen, setImportOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  const [excludeReason, setExcludeReason] = useState<{ mode: 'exclude' | 'include'; reason: string } | null>(
    null,
  );
  const [issuesOpen, setIssuesOpen] = useState(false);

  const factors = useMemo(() => (detail ? sortFactors(detail.factors) : []), [detail]);
  const responses = useMemo(
    () => (detail ? [...detail.responses].sort((a, b) => a.order - b.order) : []),
    [detail],
  );

  const rows = useMemo(() => {
    if (!data.data || !detail) return [];
    return withFactorLabels(
      buildRows(
        data.data.combinations.items,
        data.data.measurements.items,
        responses,
        data.data.validation?.issues ?? [],
      ),
      factors,
    );
  }, [data.data, detail, factors, responses]);

  const visible = useMemo(() => sortRows(filterRows(rows, filters, factors), sort), [rows, filters, factors, sort]);
  const summary = useMemo(() => summarize(rows, responses.length), [rows, responses.length]);
  const filteredSummary = useMemo(() => summarize(visible, responses.length), [visible, responses.length]);

  const pageCount = pageCountFor(visible.length, pageSize);
  const currentPage = Math.min(page, pageCount);
  const shownRows = virtual ? visible : pageSlice(visible, currentPage, pageSize);

  useEffect(() => {
    setPage(1);
  }, [filters, sort, pageSize]);

  useEffect(() => {
    if (visible.length > VIRTUAL_THRESHOLD) setVirtual(true);
  }, [visible.length]);

  useEffect(() => {
    if (!active && visible.length > 0 && responses.length > 0) {
      setActive({ rowId: visible[0].combinationId, responseId: responses[0].response_id });
    }
  }, [visible, responses, active]);

  if (!project) {
    return <Empty title="프로젝트가 없습니다" description="프로젝트를 먼저 생성하세요." />;
  }
  if (detailLoading || !detail) {
    return <Loading label="배합 설계를 불러오는 중입니다…" />;
  }
  if (data.loading) {
    return <Loading label="배합과 측정값을 불러오는 중입니다…" />;
  }
  if (data.error) {
    return <ErrorBox message={data.error} action={<Button onClick={data.reload}>다시 시도</Button>} />;
  }
  if (!data.data) {
    return <ErrorBox message="데이터를 불러오지 못했습니다." />;
  }
  if (factors.length === 0 || responses.length === 0) {
    return (
      <Empty
        title="설계가 아직 없습니다"
        description="인자와 응답을 먼저 정의하면 워크시트가 열립니다."
        action={<Button tone="primary" onClick={() => onNavigate('factors')}>인자·응답 설정</Button>}
      />
    );
  }

  const toggleSort = (key: SortKey) =>
    setSort((current) =>
      current.key === key
        ? { key, direction: current.direction === 'asc' ? 'desc' : 'asc' }
        : { key, direction: 'asc' },
    );

  const toggleRow = (rowId: string) =>
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(rowId)) next.delete(rowId);
      else next.add(rowId);
      return next;
    });

  const selectRange = (ids: string[]) =>
    setSelected((current) => {
      const next = new Set(current);
      ids.forEach((id) => next.add(id));
      return next;
    });

  const selectShown = (checked: boolean) =>
    setSelected((current) => {
      const next = new Set(current);
      const target = virtual ? visible.slice(windowRange.start, windowRange.end) : shownRows;
      target.forEach((row) => {
        if (checked) next.add(row.combinationId);
        else next.delete(row.combinationId);
      });
      return next;
    });

  const commitCell = async (row: WorksheetRow, response: ResponseEntity, text: string) => {
    const parsed = parseNumericCell(text);
    if (parsed.error) {
      toast.push(parsed.error, 'danger');
      return false;
    }
    if (parsed.value === null) {
      if (row.actual[response.response_id]) {
        toast.push('값을 지우려면 측정 레코드 삭제가 필요합니다. 워크시트는 값 입력만 지원합니다.', 'warn');
      }
      return false;
    }
    const existing = row.actual[response.response_id];
    try {
      if (existing) {
        await api.measurements.update(existing.measurement_id, { value: parsed.value });
      } else {
        await api.measurements.create(row.combinationId, {
          response_id: response.response_id,
          value: parsed.value,
          value_type: 'ACTUAL',
          source_note: 'worksheet edit',
        });
      }
      toast.push(`${response.display_name} ${existing ? '수정' : '등록'} · ${formatNumber(parsed.value, 4)}`, 'ok');
      data.reload();
      return true;
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
      return false;
    }
  };

  const handlePasteMatrix = async (matrix: string[][], start: ClipboardStart) => {
    const total = matrix.reduce((count, cells) => count + cells.length, 0);
    if (total > 100) {
      toast.push('한 번에 100셀까지 붙여넣을 수 있습니다. 범위를 나눠 주세요.', 'warn');
      return;
    }
    if (!matrix.every((cells) => cells.length <= responses.length - start.columnIndex)) {
      toast.push('붙여넣을 열이 응답 수를 넘습니다.', 'warn');
      return;
    }
    const ok = await confirm({
      title: '셀 값을 붙여넣을까요?',
      message: (
        <p>
          {matrix.length}행 × 최대 {Math.max(...matrix.map((cells) => cells.length))}열, {total}개 셀을
          실측값(ACTUAL)으로 저장합니다. 기존 실측값은 덮어씁니다.
        </p>
      ),
      confirmLabel: '저장',
    });
    if (!ok) return;

    setBusy('paste');
    let success = 0;
    const failures: string[] = [];
    for (let rowOffset = 0; rowOffset < matrix.length; rowOffset += 1) {
      const row = visible[start.rowIndex + rowOffset];
      if (!row) break;
      for (let columnOffset = 0; columnOffset < matrix[rowOffset].length; columnOffset += 1) {
        const response = responses[start.columnIndex + columnOffset];
        if (!response) break;
        const parsed = parseNumericCell(matrix[rowOffset][columnOffset]);
        if (parsed.error) {
          failures.push(`행 ${start.rowIndex + rowOffset + 1}: ${parsed.error}`);
          continue;
        }
        if (parsed.value === null) continue;
        const existing = row.actual[response.response_id];
        try {
          if (existing) {
            await api.measurements.update(existing.measurement_id, { value: parsed.value });
          } else {
            await api.measurements.create(row.combinationId, {
              response_id: response.response_id,
              value: parsed.value,
              value_type: 'ACTUAL',
              source_note: 'worksheet paste',
            });
          }
          success += 1;
        } catch (cause) {
          failures.push(`${response.display_name}: ${errorMessage(cause)}`);
        }
      }
    }
    setBusy(null);
    toast.push(`붙여넣기 ${success}셀 저장 · 실패 ${failures.length}건`, failures.length ? 'warn' : 'ok');
    if (failures.length > 0) {
      failures.slice(0, 3).forEach((message) => toast.push(message, 'danger'));
    }
    data.reload();
  };

  const handleCopy = (event: React.ClipboardEvent<HTMLElement>) => {
    if (selected.size > 0) {
      const selectedRows = visible.filter((row) => selected.has(row.combinationId));
      const matrix = selectedRows.map((row) => [
        row.combinationId,
        ...factors.map((factor) => row.factorLabels[factor.factor_id] ?? ''),
        ...responses.flatMap((response) => [
          row.actual[response.response_id]?.value ?? '',
          row.predicted[response.response_id]?.value ?? '',
        ]),
      ]);
      event.clipboardData.setData('text/plain', toTsv(matrix));
      event.preventDefault();
      toast.push(`${selectedRows.length}행을 복사했습니다.`, 'ok');
      return;
    }
    if (active) {
      const row = visible.find((item) => item.combinationId === active.rowId);
      const value = row?.actual[active.responseId]?.value;
      if (value !== undefined && value !== null) {
        event.clipboardData.setData('text/plain', String(value));
        event.preventDefault();
      }
    }
  };

  const runPredict = async () => {
    if (!detail.active_model_version_id) {
      toast.push('활성 모델이 없습니다. 모델 스튜디오에서 학습·승격하세요.', 'warn');
      return;
    }
    const targetRows = selected.size > 0 ? visible.filter((row) => selected.has(row.combinationId)) : visible;
    const included = targetRows.filter((row) => row.exclusionStatus === 'included');
    if (included.length === 0) {
      toast.push('예측할 사용 배합이 없습니다.', 'warn');
      return;
    }
    const skip = new Set<string>();
    for (const row of included) {
      for (const response of responses) {
        if (row.actual[response.response_id] || row.predicted[response.response_id]) {
          skip.add(`${row.combinationId}::${response.response_id}`);
        }
      }
    }
    const cells = included.length * responses.length - skip.size;
    if (cells <= 0) {
      toast.push('모든 대상 셀에 측정값 또는 예측값이 이미 있습니다.', 'warn');
      return;
    }
    const ok = await confirm({
      title: '미측정 배합을 예측할까요?',
      message: (
        <p>
          활성 모델 <code>{detail.active_model_version_id}</code>로 배합 {included.length}개를 예측하고{' '}
          <strong>{cells}개 셀</strong>을 PREDICTED로 저장합니다. PREDICTED는 실측이 아니며 학습 입력이
          되지 않습니다.
        </p>
      ),
      confirmLabel: '예측 실행',
    });
    if (!ok) return;
    setBusy('predict');
    try {
      const run = await predictIntoDataset({
        projectId,
        modelId: detail.active_model_version_id,
        combinationIds: included.map((row) => row.combinationId),
        responses,
        skip,
      });
      toast.push(
        `PREDICTED ${formatInteger(run.committed)}셀 저장 · 도메인 밖 ${run.batch.out_of_domain_count} · 제약 위반 ${run.batch.constraint_violation_count}`,
        run.errors.length ? 'warn' : 'ok',
      );
      data.reload();
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
    } finally {
      setBusy(null);
    }
  };

  const applyExclusion = async () => {
    if (!excludeReason) return;
    const ids = [...selected];
    if (ids.length === 0) {
      toast.push('선택된 배합이 없습니다.', 'warn');
      return;
    }
    setBusy('exclude');
    try {
      let updated = 0;
      for (let index = 0; index < ids.length; index += 500) {
        const result = await api.combinations.bulkUpdate({
          combination_ids: ids.slice(index, index + 500),
          exclusion_status: excludeReason.mode === 'exclude' ? 'excluded' : 'included',
          exclusion_reason: excludeReason.mode === 'exclude' ? excludeReason.reason : null,
        });
        updated += result.updated.length;
      }
      toast.push(`${updated}개 배합을 ${excludeReason.mode === 'exclude' ? '제외' : '포함'}로 변경했습니다.`, 'ok');
      setSelected(new Set());
      setExcludeReason(null);
      data.reload();
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="screen">
      <PageHead
        eyebrow="U03 · COMBINATION WORKSHEET"
        title="배합 워크시트"
        description="스프레드시트 방식으로 배합과 실측값을 편집합니다. 실측과 예측은 항상 별도 열입니다."
        actions={
          <>
            <Button onClick={() => setImportOpen(true)}>가져오기</Button>
            <Button onClick={() => setExportOpen(true)}>내보내기</Button>
            <Button
              tone="primary"
              onClick={runPredict}
              busy={busy === 'predict'}
              disabled={!detail.active_model_version_id}
              title={!detail.active_model_version_id ? '활성 모델이 필요합니다.' : undefined}
            >
              미측정 예측
            </Button>
          </>
        }
      />

      {data.data.combinations.truncated || data.data.measurements.truncated ? (
        <p className="notice warn small">
          로딩 상한을 넘어 일부만 표시합니다 (배합 {formatInteger(data.data.combinations.items.length)}/
          {formatInteger(data.data.combinations.total)}). 검색·필터로 범위를 좁히세요.
        </p>
      ) : null}

      <section className="stats-grid compact">
        <Stat label="표시 배합" value={formatInteger(visible.length)} sub={`전체 ${formatInteger(summary.rows)}`} />
        <Stat label="실측 셀" value={formatInteger(filteredSummary.actualCells)} sub={`전체 ${formatInteger(summary.actualCells)}`} tone="ok" />
        <Stat label="예측 셀" value={formatInteger(filteredSummary.predictedCells)} sub={`전체 ${formatInteger(summary.predictedCells)}`} tone="info" />
        <Stat label="미입력 셀" value={formatInteger(filteredSummary.missingCells)} sub={`전체 ${formatInteger(summary.missingCells)}`} tone="warn" />
        <Stat
          label="검증 이슈 배합"
          value={formatInteger(summary.errorRows)}
          sub={
            data.data.validation
              ? `오류 ${data.data.validation.error_count} · 경고 ${data.data.validation.warning_count}`
              : '검증 미응답'
          }
          tone={data.data.validation ? 'default' : 'warn'}
        />
      </section>

      <Panel flush>
        <Toolbar label="워크시트 도구">
          <div className="toolbar-search">
            <TextInput
              type="search"
              value={filters.text}
              onChange={(value) => setFilters({ ...filters, text: value })}
              placeholder="배합 ID · 인자 값 검색"
            />
          </div>
          <Select
            ariaLabel="데이터 상태 필터"
            value={filters.status}
            onChange={(value) => setFilters({ ...filters, status: value as WorksheetFilters['status'] })}
            options={[
              { value: 'all', label: '모든 상태' },
              { value: 'has-actual', label: '실측 있음' },
              { value: 'has-predicted', label: '예측 있음' },
              { value: 'partial', label: '부분 입력' },
              { value: 'missing', label: '미입력 포함' },
            ]}
          />
          <Select
            ariaLabel="제외 상태 필터"
            value={filters.exclusion}
            onChange={(value) => setFilters({ ...filters, exclusion: value as WorksheetFilters['exclusion'] })}
            options={[
              { value: 'all', label: '사용+제외' },
              { value: 'included', label: '사용만' },
              { value: 'excluded', label: '제외만' },
            ]}
          />
          <Checkbox
            checked={filters.issueOnly}
            onChange={(checked) => setFilters({ ...filters, issueOnly: checked })}
            label="이슈만"
          />
          <span className="toolbar-spacer" />
          <Button size="sm" onClick={data.reload} disabled={busy !== null}>
            새로고침
          </Button>
        </Toolbar>

        <Toolbar label="보기 · 선택 작업">
          <span className="muted small">
            선택 {formatInteger(selected.size)} ·{' '}
            {virtual
              ? `가상 스크롤 ${formatInteger(windowRange.start + 1)}–${formatInteger(windowRange.end)} / ${formatInteger(visible.length)}`
              : `페이지 ${currentPage}/${pageCount}`}
          </span>
          <Segmented
            value={virtual ? 'virtual' : 'paged'}
            onChange={(value) => setVirtual(value === 'virtual')}
            ariaLabel="표시 방식"
            options={[
              { value: 'virtual', label: '가상 스크롤', title: '10,000행도 끊기지 않게 창 안의 행만 그립니다.' },
              { value: 'paged', label: '페이지', title: '한 페이지씩 표시합니다.' },
            ]}
          />
          <Button
            size="sm"
            onClick={() => setExcludeReason({ mode: 'exclude', reason: '워크벤치에서 제외' })}
            disabled={selected.size === 0 || busy !== null}
          >
            선택 제외
          </Button>
          <Button
            size="sm"
            onClick={() => setExcludeReason({ mode: 'include', reason: '' })}
            disabled={selected.size === 0 || busy !== null}
          >
            선택 포함
          </Button>
          <Button size="sm" onClick={() => setSelected(new Set())} disabled={selected.size === 0}>
            선택 해제
          </Button>
          <span className="toolbar-spacer" />
          {virtual ? (
            <span className="muted small">스크롤로 전체 {formatInteger(visible.length)}행 탐색</span>
          ) : (
            <>
              <span className="muted small">페이지당</span>
              <Select
                ariaLabel="페이지 크기"
                value={String(pageSize)}
                onChange={(value) => {
                  const size = Number(value);
                  setPageSize(size);
                  settings.saveUi({ ...settings.ui(), pageSize: size });
                }}
                options={[25, 50, 100, 200].map((size) => ({ value: String(size), label: `${size}` }))}
              />
              <Button size="sm" onClick={() => setPage(Math.max(1, currentPage - 1))} disabled={currentPage <= 1}>
                이전
              </Button>
              <Button
                size="sm"
                onClick={() => setPage(Math.min(pageCount, currentPage + 1))}
                disabled={currentPage >= pageCount}
              >
                다음
              </Button>
            </>
          )}
        </Toolbar>

        <WorksheetGrid
          rows={visible}
          factors={factors}
          responses={responses}
          selected={selected}
          active={active}
          editing={editing}
          sort={sort}
          virtual={virtual}
          page={currentPage}
          pageSize={pageSize}
          onSort={toggleSort}
          onToggleRow={toggleRow}
          onSelectRange={selectRange}
          onSelectAll={selectShown}
          onSetActive={setActive}
          onStartEdit={(row, response) => setEditing({ rowId: row.combinationId, responseId: response.response_id })}
          onCommit={commitCell}
          onCancelEdit={() => setEditing(null)}
          onPasteMatrix={handlePasteMatrix}
          onCopy={handleCopy}
          onRequestPage={(index) => setPage(Math.floor(index / Math.max(1, pageSize)) + 1)}
          onWindowChange={setWindowRange}
          onIssueClick={(rowId) => setFilters({ ...filters, text: rowId })}
        />

        {shownRows.length === 0 ? (
          <Empty title="조건에 맞는 배합이 없습니다" description="검색어나 필터를 조정하세요." />
        ) : null}

        <div className="sheet-foot">
          <span className="muted small">
            키보드: 방향키 이동 · Enter 편집 · Tab 다음 열 · Ctrl/Cmd+C 복사 · 붙여넣기(TSV)로 여러 셀 입력
          </span>
          <span className="muted small">
            {formatInteger(visible.length)}개 중{' '}
            {formatInteger(virtual ? windowRange.end - windowRange.start : shownRows.length)}개 렌더 · 검증{' '}
            {data.data.validation ? formatDateTime(data.data.validation.checked_at) : '미응답'}
          </span>
        </div>
      </Panel>

      <Panel
        title="데이터 검증"
        subtitle="가져오기·입력 후 계약 검증 결과입니다. 셀 단위 오류는 행에 표시됩니다."
        actions={
          <Button size="sm" onClick={() => setIssuesOpen((current) => !current)}>
            {issuesOpen ? '접기' : '이슈 보기'}
          </Button>
        }
      >
        {data.data.validation ? (
          <div className="validation-row">
            <Pill tone={data.data.validation.is_valid ? 'ok' : 'danger'}>
              {data.data.validation.is_valid ? 'VALID' : 'INVALID'}
            </Pill>
            <span className="small">오류 {data.data.validation.error_count}</span>
            <span className="small">경고 {data.data.validation.warning_count}</span>
            <span className="small">정보 {data.data.validation.info_count}</span>
            <span className="muted small">
              실측 {formatInteger(data.data.validation.coverage.actual_measurements)} · 예측{' '}
              {formatInteger(data.data.validation.coverage.predicted_measurements)} · 미입력{' '}
              {formatInteger(data.data.validation.coverage.missing_measurements)}
            </span>
          </div>
        ) : (
          <p className="notice warn small">
            검증 API 응답을 받지 못했습니다{data.data.validationError ? ` (${data.data.validationError})` : ''}.
            배합·측정값은 정상 로드되었으므로 워크시트는 계속 사용할 수 있지만, 검증 이슈 표시는 비어 있습니다.
          </p>
        )}
        {issuesOpen && data.data.validation ? (
          data.data.validation.issues.length === 0 ? (
            <p className="muted small">이슈가 없습니다.</p>
          ) : (
            <table className="dense">
              <thead>
                <tr>
                  <th>심각도</th>
                  <th>코드</th>
                  <th>메시지</th>
                  <th>배합</th>
                  <th>응답</th>
                  <th>행</th>
                </tr>
              </thead>
              <tbody>
                {data.data.validation.issues.map((issue, index) => (
                  <tr key={`${issue.code}-${index}`}>
                    <td>
                      <Pill
                        tone={issue.severity === 'error' ? 'danger' : issue.severity === 'warning' ? 'warn' : 'info'}
                      >
                        {issue.severity}
                      </Pill>
                    </td>
                    <td className="mono small">{issue.code}</td>
                    <td>{issue.message}</td>
                    <td className="mono small muted">{issue.combination_id ?? '—'}</td>
                    <td className="mono small muted">{issue.response_id ?? '—'}</td>
                    <td className="mono small muted">{issue.row_index ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )
        ) : null}
      </Panel>

      {importOpen ? (
        <ImportModal
          projectId={projectId}
          onClose={() => setImportOpen(false)}
          onImported={() => {
            data.reload();
          }}
        />
      ) : null}

      {exportOpen ? <ExportModal detail={detail} projectId={projectId} onClose={() => setExportOpen(false)} /> : null}

      <Modal
        title={excludeReason?.mode === 'exclude' ? '선택 배합 제외' : '선택 배합 포함'}
        open={excludeReason !== null}
        onClose={() => setExcludeReason(null)}
        width={520}
        footer={
          <>
            <Button onClick={() => setExcludeReason(null)}>취소</Button>
            <Button
              tone={excludeReason?.mode === 'exclude' ? 'danger' : 'primary'}
              onClick={applyExclusion}
              busy={busy === 'exclude'}
            >
              적용
            </Button>
          </>
        }
      >
        <p className="muted small">
          대상 {formatInteger(selected.size)}개 배합. 제외 배합은 학습에서 빠지지만 데이터는 보존됩니다.
        </p>
        {excludeReason?.mode === 'exclude' ? (
          <Field label="제외 사유">
            <TextInput
              value={excludeReason?.reason ?? ''}
              onChange={(value) => setExcludeReason({ mode: 'exclude', reason: value })}
            />
          </Field>
        ) : null}
      </Modal>
    </div>
  );
}

function ImportModal({
  projectId,
  onClose,
  onImported,
}: {
  projectId: string;
  onClose: () => void;
  onImported: () => void;
}) {
  const toast = useToast();
  const [file, setFile] = useState<File | null>(null);
  const [format, setFormat] = useState<'csv' | 'xlsx' | 'json'>('csv');
  const [dryRun, setDryRun] = useState(false);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<DatasetImportResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    if (!file) {
      setError('파일을 선택하세요.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const dataBase64 = await fileToBase64(file);
      const response = await api.datasets.import(projectId, {
        format,
        data_base64: dataBase64,
        dry_run: dryRun,
        create_snapshot: true,
      });
      setResult(response);
      toast.push(
        dryRun
          ? `검증 완료 · 예상 배합 ${response.imported_combinations} · 측정 ${response.imported_measurements}`
          : `가져오기 완료 · 배합 ${response.imported_combinations} · 측정 ${response.imported_measurements} · 건너뜀 ${response.skipped_rows}`,
        response.validation.error_count > 0 ? 'warn' : 'ok',
      );
      if (!dryRun) onImported();
    } catch (cause) {
      setError(isApiError(cause) ? cause.message : errorMessage(cause));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      title="데이터 가져오기 (CSV / XLSX / JSON)"
      open
      onClose={onClose}
      width={720}
      footer={
        <>
          <Button onClick={onClose}>닫기</Button>
          <Button tone="primary" onClick={submit} busy={busy}>
            {dryRun ? '검증 실행' : '가져오기 실행'}
          </Button>
        </>
      }
    >
      <div className="form-grid">
        <Field label="파일">
          <input
            className="input"
            type="file"
            accept=".csv,.xlsx,.json"
            onChange={(event) => {
              const selected = event.target.files?.[0] ?? null;
              setFile(selected);
              if (selected) {
                if (selected.name.endsWith('.xlsx')) setFormat('xlsx');
                else if (selected.name.endsWith('.json')) setFormat('json');
                else setFormat('csv');
              }
            }}
          />
        </Field>
        <Field label="형식">
          <Select
            value={format}
            onChange={(value) => setFormat(value as 'csv' | 'xlsx' | 'json')}
            options={[
              { value: 'csv', label: 'CSV' },
              { value: 'xlsx', label: 'XLSX' },
              { value: 'json', label: 'JSON' },
            ]}
          />
        </Field>
      </div>
      <Checkbox
        checked={dryRun}
        onChange={setDryRun}
        label="검증만 실행 (dry_run · 데이터 저장 안 함)"
      />
      <p className="muted small">
        와이드 테이블 형식: <code>combination_id</code>, <code>exclusion_status</code>, 인자 이름, 응답
        이름, <code>&lt;response&gt;__type</code>, <code>&lt;response&gt;__model</code>,{' '}
        <code>&lt;response&gt;__note</code>. 자세한 규칙은 <code>docs/architecture/DATA_FORMAT.md</code>.
      </p>
      {error ? <ErrorBox message={error} /> : null}
      {result ? (
        <Panel
          title={result.dry_run ? '검증 결과' : '가져오기 결과'}
          subtitle={`스냅샷 ${result.snapshot?.snapshot_id ?? '생성 안 됨'}`}
          tone="default"
        >
          <div className="metrics-row">
            <div>
              <p className="stat-label">배합</p>
              <p className="metric-value">{formatInteger(result.imported_combinations)}</p>
            </div>
            <div>
              <p className="stat-label">측정</p>
              <p className="metric-value">{formatInteger(result.imported_measurements)}</p>
            </div>
            <div>
              <p className="stat-label">건너뜀</p>
              <p className="metric-value">{formatInteger(result.skipped_rows)}</p>
            </div>
            <div>
              <p className="stat-label">검증</p>
              <p className="metric-value">
                {result.validation.is_valid ? 'VALID' : 'INVALID'}
              </p>
            </div>
          </div>
          {result.validation.issues.length > 0 ? (
            <ul className="issue-list">
              {result.validation.issues.slice(0, 12).map((issue, index) => (
                <li key={`${issue.code}-${index}`}>
                  <Pill
                    tone={issue.severity === 'error' ? 'danger' : issue.severity === 'warning' ? 'warn' : 'info'}
                  >
                    {issue.severity}
                  </Pill>
                  <span>{issue.message}</span>
                  <span className="mono muted small">
                    {issue.combination_id ?? ''} {issue.row_index !== null ? `row ${issue.row_index}` : ''}
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted small">이슈 없음.</p>
          )}
        </Panel>
      ) : null}
    </Modal>
  );
}

function ExportModal({
  detail,
  projectId,
  onClose,
}: {
  detail: ProjectDetail;
  projectId: string;
  onClose: () => void;
}) {
  const toast = useToast();
  const [format, setFormat] = useState<'csv' | 'xlsx'>('csv');
  const [includeExcluded, setIncludeExcluded] = useState(false);
  const [includePredicted, setIncludePredicted] = useState(true);
  const [busy, setBusy] = useState(false);

  const run = async () => {
    setBusy(true);
    try {
      const result = await api.datasets.export(projectId, {
        format,
        include_excluded: includeExcluded,
        include_predicted: includePredicted,
      });
      downloadBase64(result.content_base64, result.filename);
      toast.push(`${result.filename} · ${formatInteger(result.row_count)}행 · sha256 ${result.sha256.slice(0, 12)}…`, 'ok');
      onClose();
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      title="데이터 내보내기"
      open
      onClose={onClose}
      width={560}
      footer={
        <>
          <Button onClick={onClose}>취소</Button>
          <Button tone="primary" onClick={run} busy={busy}>
            내보내기
          </Button>
        </>
      }
    >
      <p className="muted small">
        서버가 생성한 와이드 테이블을 그대로 내려받습니다. 같은 파일을 다시 가져오면 같은 배합·측정이
        재현됩니다.
      </p>
      <Segmented
        value={format}
        onChange={setFormat}
        ariaLabel="내보내기 형식"
        options={[
          { value: 'csv', label: 'CSV' },
          { value: 'xlsx', label: 'XLSX' },
        ]}
      />
      <div className="check-row">
        <Checkbox checked={includeExcluded} onChange={setIncludeExcluded} label="제외 배합 포함" />
        <Checkbox checked={includePredicted} onChange={setIncludePredicted} label="PREDICTED 포함" />
      </div>
      <p className="muted small">
        대상 프로젝트: <code>{detail.project.name}</code> · 응답 {detail.responses.length}종
      </p>
    </Modal>
  );
}
