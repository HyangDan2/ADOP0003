import { useEffect, useMemo, useState } from 'react';
import { api, errorMessage } from '../api/client';
import { loadCombinations } from '../api/loaders';
import type { ModelVersionFull } from '../api/wire';
import type { Combination, Factor, Measurement } from '../api/types';
import { useData, useProject } from '../app/ProjectContext';
import { BarChart, ChartEmpty, Heatmap, Histogram, type HeatmapCell } from '../components/charts';
import { useToast } from '../components/feedback';
import {
  Button,
  Empty,
  ErrorBox,
  Field,
  Loading,
  PageHead,
  Panel,
  Pill,
  Segmented,
  Select,
  Stat,
} from '../components/ui';
import { formatDateTime, formatDelta, formatInteger, formatMetric, formatNumber, mean } from '../lib/format';
import { downloadText } from '../lib/files';
import { toCsv } from '../lib/delimited';
import { xlsxBlob } from '../lib/xlsx';
import { displayFactorValue } from '../lib/worksheet';
import { isPredictableStatus, predictableStatusNote } from '../lib/modelStatus';

const DELTA_EPSILON = 1e-9;

/** |오차| 변화가 표시 임계값을 넘을 때만 개선/악화로 판정한다. */
function errorVerdict(entry: ImpactEntry): 'improved' | 'worsened' | 'same' {
  if (entry.errorBefore === null || entry.errorAfter === null) return 'same';
  const tolerance = Math.max(DELTA_EPSILON, Math.abs(entry.errorBefore) * 1e-6);
  if (Math.abs(entry.errorAfter - entry.errorBefore) <= tolerance) return 'same';
  return entry.errorAfter < entry.errorBefore ? 'improved' : 'worsened';
}

interface ImpactEntry {
  combinationId: string;
  labels: Record<string, string>;
  before: number;
  after: number;
  delta: number;
  actual: number | null;
  errorBefore: number | null;
  errorAfter: number | null;
  violations: string[];
  outOfDomain: boolean;
}

async function loadActuals(projectId: string, responseId: string): Promise<Map<string, number>> {
  const map = new Map<string, number>();
  let offset = 0;
  for (;;) {
    const page = await api.measurements.query(projectId, {
      response_id: responseId,
      value_type: 'ACTUAL',
      limit: 1000,
      offset,
    });
    for (const measurement of page.items as Measurement[]) {
      if (measurement.value !== null) map.set(measurement.combination_id, measurement.value);
    }
    offset += page.items.length;
    if (page.items.length === 0 || offset >= page.total) break;
  }
  return map;
}

export function ImpactScreen({ onNavigate }: { onNavigate: (section: 'model') => void }) {
  const { project, detail, detailLoading } = useProject();
  const projectId = project?.project_id ?? '';
  const toast = useToast();

  const models = useData(() => api.models.list(projectId, { limit: 500 }), [projectId]);
  const combinations = useData(() => loadCombinations(api, projectId, 1000), [projectId]);

  const responses = useMemo(
    () => (detail ? [...detail.responses].sort((a, b) => a.order - b.order) : []),
    [detail],
  );
  const factors = useMemo(
    () => (detail ? [...detail.factors].sort((a, b) => a.order - b.order) : []),
    [detail],
  );

  const [baseId, setBaseId] = useState('');
  const [compareId, setCompareId] = useState('');
  const [responseId, setResponseId] = useState('');
  const [valueMode, setValueMode] = useState<'delta' | 'abs'>('delta');
  const [axisA, setAxisA] = useState('');
  const [axisB, setAxisB] = useState('');
  const [otherFilters, setOtherFilters] = useState<Record<string, string>>({});
  const [entries, setEntries] = useState<ImpactEntry[]>([]);
  const [runMeta, setRunMeta] = useState<{
    scanned: number;
    outOfDomain: number;
    violations: number;
    ranAt: string;
  } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!models.data || models.data.items.length === 0) return;
    // Before/After are both *predictions*, so both ends have to be versions the engine
    // still predicts with (WO-R11-0003 refuses ARCHIVED/REJECTED with 409). The previous
    // operating model is usually ARCHIVED after a promotion, so the default pair is the
    // current ACTIVE model against the newest CANDIDATE/VALIDATED one.
    const items = models.data.items.filter((model) => isPredictableStatus(model.status));
    if (items.length === 0) return;
    const active = items.find((model) => model.status === 'ACTIVE');
    const candidate = items.find((model) => model.status === 'CANDIDATE' || model.status === 'VALIDATED');
    const base = active ?? items[0];
    const compare = candidate ?? items.find((model) => model.model_version_id !== base.model_version_id) ?? base;
    setBaseId((current) =>
      items.some((model) => model.model_version_id === current) ? current : base.model_version_id,
    );
    setCompareId((current) =>
      items.some((model) => model.model_version_id === current) ? current : compare.model_version_id,
    );
  }, [models.data]);

  useEffect(() => {
    if (responses.length > 0) setResponseId((current) => current || responses[0].response_id);
  }, [responses]);

  useEffect(() => {
    if (factors.length >= 2) {
      setAxisA((current) => current || factors[0].factor_id);
      setAxisB((current) => current || factors[1].factor_id);
    }
  }, [factors]);

  useEffect(() => {
    setOtherFilters((current) => {
      const next: Record<string, string> = {};
      for (const factor of factors) {
        if (factor.factor_id === axisA || factor.factor_id === axisB) continue;
        next[factor.factor_id] = current[factor.factor_id] ?? 'all';
      }
      return next;
    });
  }, [factors, axisA, axisB]);

  const baseModel = models.data?.items.find((model) => model.model_version_id === baseId) ?? null;

  const runAnalysis = async () => {
    if (!detail || !combinations.data || !baseId || !compareId || !responseId) return;
    const baseStatus = models.data?.items.find((model) => model.model_version_id === baseId)?.status;
    const compareStatus = models.data?.items.find((model) => model.model_version_id === compareId)?.status;
    if (!isPredictableStatus(baseStatus) || !isPredictableStatus(compareStatus)) {
      const note = predictableStatusNote(!isPredictableStatus(baseStatus) ? baseStatus : compareStatus);
      setError(note);
      toast.push(note, 'warn');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const included = combinations.data.items.filter(
        (combination) => combination.exclusion_status === 'included',
      );
      const actuals = await loadActuals(projectId, responseId);
      const beforeMap = new Map<string, { values: Record<string, number>; violations: string[]; outOfDomain: boolean }>();
      let outOfDomain = 0;
      let violations = 0;
      for (let index = 0; index < included.length; index += 100) {
        const chunk = included.slice(index, index + 100);
        const result = await api.models.batchPredict(baseId, {
          items: chunk.map((combination) => ({ combination_id: combination.combination_id })),
        });
        outOfDomain += result.out_of_domain_count;
        violations += result.constraint_violation_count;
        for (const record of result.records) {
          if (!record.combination_id) continue;
          beforeMap.set(record.combination_id, {
            values: record.predicted_values,
            violations: record.constraint_violation.map((violation) => violation.message),
            outOfDomain: record.out_of_domain_warning?.is_out_of_domain ?? false,
          });
        }
      }
      const next: ImpactEntry[] = [];
      for (let index = 0; index < included.length; index += 100) {
        const chunk = included.slice(index, index + 100);
        const result = await api.models.batchPredict(compareId, {
          items: chunk.map((combination) => ({ combination_id: combination.combination_id })),
        });
        outOfDomain += result.out_of_domain_count;
        violations += result.constraint_violation_count;
        for (const record of result.records) {
          if (!record.combination_id) continue;
          const before = beforeMap.get(record.combination_id);
          const after = record.predicted_values[responseId];
          const previous = before?.values[responseId];
          if (after === undefined || previous === undefined) continue;
          const combination = included.find((item) => item.combination_id === record.combination_id);
          const labels: Record<string, string> = {};
          for (const factor of factors) {
            labels[factor.factor_id] = displayFactorValue(
              factor,
              combination?.factor_values[factor.factor_id],
            );
          }
          const actual = actuals.get(record.combination_id) ?? null;
          next.push({
            combinationId: record.combination_id,
            labels,
            before: previous,
            after,
            delta: after - previous,
            actual,
            errorBefore: actual !== null ? Math.abs(actual - previous) : null,
            errorAfter: actual !== null ? Math.abs(actual - after) : null,
            violations: record.constraint_violation.map((violation) => violation.message),
            outOfDomain: record.out_of_domain_warning?.is_out_of_domain ?? false,
          });
        }
      }
      setEntries(next);
      setRunMeta({
        scanned: included.length,
        outOfDomain,
        violations,
        ranAt: new Date().toISOString(),
      });
      toast.push(`${formatInteger(next.length)}개 배합의 예측 변화를 계산했습니다.`, 'ok');
    } catch (cause) {
      setError(errorMessage(cause));
      toast.push(errorMessage(cause), 'danger');
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (baseId && compareId && responseId && combinations.data && entries.length === 0 && !busy) {
      void runAnalysis();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [baseId, compareId, responseId, combinations.data]);

  const stats = useMemo(() => {
    if (entries.length === 0) return null;
    const deltas = entries.map((entry) => entry.delta);
    const abs = deltas.map((value) => Math.abs(value));
    const improved = entries.filter((entry) => errorVerdict(entry) === 'improved');
    const worsened = entries.filter((entry) => errorVerdict(entry) === 'worsened');
    const changedCells = entries.filter((entry) => Math.abs(entry.delta) > DELTA_EPSILON).length;
    return {
      count: entries.length,
      changed: changedCells,
      maxAbs: Math.max(...abs),
      maxEntry: entries.reduce((worst, entry) => (Math.abs(entry.delta) > Math.abs(worst.delta) ? entry : worst), entries[0]),
      meanAbs: mean(abs) ?? 0,
      increased: deltas.filter((value) => value > 1e-9).length,
      decreased: deltas.filter((value) => value < -1e-9).length,
      improved,
      worsened,
      withActual: entries.filter((entry) => entry.actual !== null).length,
      hasSignal: changedCells > 0,
    };
  }, [entries]);

  const factorValueUniverse = (factor: Factor): string[] => {
    if (!combinations.data) return factor.levels.map((level) => level.label);
    const values = new Set<string>();
    for (const combination of combinations.data.items as Combination[]) {
      values.add(displayFactorValue(factor, combination.factor_values[factor.factor_id]));
    }
    if (values.size === 0) return factor.levels.map((level) => level.label);
    return [...values].sort((left, right) => {
      const numericLeft = Number(left);
      const numericRight = Number(right);
      if (!Number.isNaN(numericLeft) && !Number.isNaN(numericRight)) return numericLeft - numericRight;
      return left.localeCompare(right, 'ko');
    });
  };

  const filteredEntries = useMemo(() => {
    return entries.filter((entry) => {
      for (const [factorId, value] of Object.entries(otherFilters)) {
        if (value === 'all') continue;
        if (entry.labels[factorId] !== value) return false;
      }
      return true;
    });
  }, [entries, otherFilters]);

  const heatmap = useMemo(() => {
    const factorA = factors.find((factor) => factor.factor_id === axisA);
    const factorB = factors.find((factor) => factor.factor_id === axisB);
    if (!factorA || !factorB) return null;
    const rowValues = factorValueUniverse(factorA);
    const columnValues = factorValueUniverse(factorB);
    const cells: HeatmapCell[] = [];
    for (let row = 0; row < rowValues.length; row += 1) {
      for (let column = 0; column < columnValues.length; column += 1) {
        const bucket = filteredEntries.filter(
          (entry) =>
            entry.labels[factorA.factor_id] === rowValues[row] &&
            entry.labels[factorB.factor_id] === columnValues[column],
        );
        const value =
          bucket.length === 0
            ? null
            : valueMode === 'abs'
              ? mean(bucket.map((entry) => Math.abs(entry.delta)))
              : mean(bucket.map((entry) => entry.delta));
        cells.push({ row, column, value });
      }
    }
    return { rows: rowValues, columns: columnValues, cells, factorA, factorB };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filteredEntries, axisA, axisB, factors, valueMode, combinations.data]);

  if (!project) {
    return <Empty title="프로젝트가 없습니다" description="프로젝트를 먼저 생성하세요." />;
  }
  if (detailLoading || !detail) {
    return <Loading label="영향 분석 데이터를 준비하는 중입니다…" />;
  }
  if (!models.data || models.data.items.length < 1) {
    return (
      <Empty
        title="모델이 없습니다"
        description="영향 분석은 두 모델 버전의 예측 차이를 계산합니다. 먼저 모델을 학습하세요."
        action={
          <Button tone="primary" onClick={() => onNavigate('model')}>
            모델 스튜디오로
          </Button>
        }
      />
    );
  }

  const predictableModels = models.data.items.filter((model: ModelVersionFull) =>
    isPredictableStatus(model.status),
  );
  if (predictableModels.length < 2) {
    return (
      <Empty
        title="비교할 예측 가능 모델이 부족합니다"
        description="영향 분석은 두 모델 버전의 예측을 비교합니다. 보관(ARCHIVED)·반려(REJECTED) 버전은 예측할 수 없으므로, 후보 또는 운영 모델을 두 개 이상 준비하세요."
        action={
          <Button tone="primary" onClick={() => onNavigate('model')}>
            모델 스튜디오로
          </Button>
        }
      />
    );
  }

  const exportRows = filteredEntries.map((entry) => [
    entry.combinationId,
    ...factors.map((factor) => entry.labels[factor.factor_id] ?? ''),
    entry.actual ?? '',
    entry.before,
    entry.after,
    entry.delta,
    entry.errorBefore ?? '',
    entry.errorAfter ?? '',
    entry.violations.join(' | '),
    entry.outOfDomain ? 'Y' : 'N',
  ]);
  const exportHeaders = [
    'combination_id',
    ...factors.map((factor) => factor.name),
    'actual',
    'predicted_before',
    'predicted_after',
    'delta',
    'abs_error_before',
    'abs_error_after',
    'constraint_violations',
    'out_of_domain',
  ];

  const exportCsv = () => {
    const summaryRows = [
      ['base_model', baseId],
      ['compare_model', compareId],
      ['response', responses.find((response) => response.response_id === responseId)?.name ?? responseId],
      ['combinations', String(filteredEntries.length)],
      ['changed', String(stats?.changed ?? 0)],
      ['max_abs_delta', String(stats?.maxAbs ?? '')],
      ['generated_at', runMeta?.ranAt ?? ''],
    ];
    downloadText(
      `${toCsv(['metric', 'value'], summaryRows)}\n${toCsv(exportHeaders, exportRows)}`,
      `impact_${responseId}_${Date.now()}.csv`,
    );
    toast.push('영향 분석 CSV를 내려받았습니다.', 'ok');
  };

  const exportXlsx = () => {
    const blob = xlsxBlob([
      {
        name: 'Impact',
        rows: [
          exportHeaders,
          ...exportRows.map((row) => row.map((cell) => (cell === '' ? null : (cell as string | number)))),
        ],
      },
      {
        name: 'Run',
        rows: [
          ['base_model', baseId],
          ['compare_model', compareId],
          ['response', responses.find((response) => response.response_id === responseId)?.name ?? responseId],
          ['combinations', filteredEntries.length],
          ['changed', stats?.changed ?? 0],
          ['max_abs_delta', stats?.maxAbs ?? ''],
          ['out_of_domain_cells', runMeta?.outOfDomain ?? 0],
          ['constraint_violations', runMeta?.violations ?? 0],
          ['generated_at', runMeta?.ranAt ?? ''],
        ],
      },
    ]);
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = `impact_${responseId}_${Date.now()}.xlsx`;
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast.push('영향 분석 XLSX를 내려받았습니다.', 'ok');
  };

  const modelOptions = predictableModels.map((model: ModelVersionFull) => ({
    value: model.model_version_id,
    label: `${model.version_label} · ${model.status} · ${model.algorithm}`,
  }));

  return (
    <div className="screen">
      <PageHead
        eyebrow="U06 · IMPACT ANALYSIS"
        title="영향 분석"
        description="모델 버전 교체가 배합별 예측값과 실측 오차에 미치는 영향을 비교합니다."
        actions={
          <>
            <Button onClick={exportCsv} disabled={filteredEntries.length === 0}>
              CSV
            </Button>
            <Button onClick={exportXlsx} disabled={filteredEntries.length === 0}>
              XLSX
            </Button>
            <Button tone="primary" onClick={runAnalysis} busy={busy}>
              분석 실행
            </Button>
          </>
        }
      />

      <Panel title="비교 조건" subtitle="같은 배합 집합에 두 모델을 적용해 Before/After를 계산합니다.">
        <div className="form-grid four">
          <Field label="Before 모델">
            <Select value={baseId} onChange={setBaseId} options={modelOptions} />
          </Field>
          <Field label="After 모델">
            <Select value={compareId} onChange={setCompareId} options={modelOptions} />
          </Field>
          <Field label="응답">
            <Select
              value={responseId}
              onChange={setResponseId}
              options={responses.map((response) => ({
                value: response.response_id,
                label: response.display_name,
              }))}
            />
          </Field>
          <Field label="Heatmap 값">
            <Segmented
              value={valueMode}
              onChange={setValueMode}
              ariaLabel="Heatmap 값 모드"
              options={[
                { value: 'delta', label: '평균 Δ' },
                { value: 'abs', label: '평균 |Δ|' },
              ]}
            />
          </Field>
        </div>
        <p className="muted small">
          {baseModel
            ? `Before ${baseModel.version_label} (${baseModel.status}, ${baseModel.preprocessing_config.polynomial_degree}차) · `
            : ''}
          배합 {formatInteger(combinations.data?.items.filter((item) => item.exclusion_status === 'included').length ?? 0)}개
          · 실행 {formatDateTime(runMeta?.ranAt ?? null)}
        </p>
        {error ? <ErrorBox message={error} /> : null}
      </Panel>

      {busy && entries.length === 0 ? <Loading label="두 모델의 예측을 계산하는 중입니다…" /> : null}

      {stats ? (
        <>
          <section className="stats-grid compact">
            <Stat label="변화한 조합" value={formatInteger(stats.changed)} sub={`분석 ${formatInteger(stats.count)}`} tone="info" />
            <Stat
              label="최대 변화"
              value={formatMetric(stats.maxAbs)}
              sub={stats.maxEntry ? stats.maxEntry.combinationId.replace('cmb_', '').slice(0, 10) : ''}
              tone="warn"
            />
            <Stat label="평균 |Δ|" value={formatMetric(stats.meanAbs)} sub={`증가 ${stats.increased} · 감소 ${stats.decreased}`} />
            <Stat
              label="실측 오차 개선"
              value={`${formatInteger(stats.improved.length)} / ${formatInteger(stats.worsened.length)}`}
              sub={`개선 / 악화 · 실측 있는 조합 ${formatInteger(stats.withActual)}`}
              tone={
                stats.improved.length + stats.worsened.length === 0
                  ? 'default'
                  : stats.worsened.length > stats.improved.length
                    ? 'warn'
                    : 'ok'
              }
            />
            <Stat
              label="도메인 밖 · 제약 위반"
              value={`${formatInteger(runMeta?.outOfDomain ?? 0)} / ${formatInteger(runMeta?.violations ?? 0)}`}
              sub="After 모델 예측 기준"
              tone={(runMeta?.violations ?? 0) > 0 ? 'warn' : 'default'}
            />
          </section>

          <div className="grid-2">
            <Panel title="예측값 변화 분포" subtitle={`${responses.find((response) => response.response_id === responseId)?.display_name ?? ''} · After − Before`}>
              {stats.hasSignal ? (
                <Histogram
                  values={entries.map((entry) => entry.delta)}
                  xLabel="Δ 예측값"
                  binCount={12}
                  height={240}
                  formatValue={(value) => formatDelta(value, 2)}
                />
              ) : (
                <ChartEmpty
                  height={240}
                  message="두 모델의 예측값이 사실상 같습니다 (모든 |Δ| ≤ 1e-9)."
                />
              )}
            </Panel>
            <Panel title="인자 효과 상위" subtitle="평균 Δ 기준 상위 인자 조합">
              {!stats.hasSignal ? (
                <ChartEmpty height={240} message="표시할 만큼 변한 배합이 없습니다." />
              ) : (
              <BarChart
                items={[...entries]
                  .sort((left, right) => Math.abs(right.delta) - Math.abs(left.delta))
                  .slice(0, 10)
                  .map((entry) => ({
                    label: entry.combinationId.replace('cmb_', '').slice(0, 8),
                    value: entry.delta,
                    tone: entry.delta >= 0 ? 'accent' : 'info',
                    hint: `${factors.map((factor) => `${factor.display_name}=${entry.labels[factor.factor_id]}`).join(', ')} · ${formatNumber(entry.before, 2)} → ${formatNumber(entry.after, 2)}`,
                  }))}
                formatValue={(value) => formatDelta(value, 3)}
              />
              )}
            </Panel>
          </div>

          <Panel
            title="예측값 변화 Heatmap"
            subtitle="2개 인자를 축으로, 나머지 인자는 필터로 구성합니다."
            actions={
              <div className="inline-controls">
                <Select
                  ariaLabel="가로축 인자"
                  value={axisB}
                  onChange={setAxisB}
                  options={factors.map((factor) => ({ value: factor.factor_id, label: factor.display_name }))}
                />
                <Select
                  ariaLabel="세로축 인자"
                  value={axisA}
                  onChange={setAxisA}
                  options={factors.map((factor) => ({ value: factor.factor_id, label: factor.display_name }))}
                />
              </div>
            }
          >
            <div className="filter-row">
              {factors
                .filter((factor) => factor.factor_id !== axisA && factor.factor_id !== axisB)
                .map((factor) => (
                  <Field key={factor.factor_id} label={factor.display_name} inline>
                    <Select
                      value={otherFilters[factor.factor_id] ?? 'all'}
                      onChange={(value) =>
                        setOtherFilters((current) => ({ ...current, [factor.factor_id]: value }))
                      }
                      options={[
                        { value: 'all', label: '전체' },
                        ...factorValueUniverse(factor).map((value) => ({ value, label: value })),
                      ]}
                    />
                  </Field>
                ))}
            </div>
            {heatmap ? (
              <div className="heatmap-wrap">
                <Heatmap
                  rows={heatmap.rows}
                  columns={heatmap.columns}
                  cells={heatmap.cells}
                  diverging={valueMode === 'delta'}
                  formatValue={(value) => formatDelta(value, 2)}
                  rowLabel={heatmap.factorA.display_name}
                  columnLabel={heatmap.factorB.display_name}
                />
              </div>
            ) : (
              <ChartEmpty message="인자가 2개 이상 필요합니다." />
            )}
            <p className="muted small">
              셀 값은 해당 인자 조합에 속한 배합들의 평균 {valueMode === 'abs' ? '|Δ|' : 'Δ'}입니다. 빈 셀은
              해당 조합의 배합이 없음을 뜻합니다.
            </p>
          </Panel>

          <div className="grid-2">
            <Panel title="변화 상위 조합" subtitle="|Δ| 내림차순" flush>
              <table className="dense">
                <thead>
                  <tr>
                    <th>배합</th>
                    <th className="num">Before</th>
                    <th className="num">After</th>
                    <th className="num">Δ</th>
                    <th className="num">실측</th>
                    <th>제약</th>
                  </tr>
                </thead>
                <tbody>
                  {[...entries]
                    .sort((left, right) => Math.abs(right.delta) - Math.abs(left.delta))
                    .slice(0, 20)
                    .map((entry) => (
                      <tr key={entry.combinationId}>
                        <td className="mono small" title={factors.map((factor) => `${factor.display_name}=${entry.labels[factor.factor_id]}`).join(' · ')}>
                          {entry.combinationId.replace('cmb_', '').slice(0, 10)}
                        </td>
                        <td className="num mono">{formatNumber(entry.before, 3)}</td>
                        <td className="num mono">{formatNumber(entry.after, 3)}</td>
                        <td className={`num mono ${entry.delta >= 0 ? 'pos' : 'neg'}`}>
                          {formatDelta(entry.delta, 3)}
                        </td>
                        <td className="num mono muted">{entry.actual === null ? '—' : formatNumber(entry.actual, 3)}</td>
                        <td>
                          {entry.violations.length > 0 ? (
                            <Pill tone="danger" title={entry.violations.join('\n')}>
                              위반 {entry.violations.length}
                            </Pill>
                          ) : entry.outOfDomain ? (
                            <Pill tone="warn">도메인 밖</Pill>
                          ) : (
                            <span className="muted">—</span>
                          )}
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </Panel>

            <Panel title="실측 오차 개선 · 악화" subtitle="실측이 있는 배합만 비교합니다." flush>
              {stats.improved.length === 0 && stats.worsened.length === 0 ? (
                <Empty title="비교할 실측값이 없습니다" description="워크시트에서 실측을 등록하면 오차 비교가 표시됩니다." />
              ) : (
                <table className="dense">
                  <thead>
                    <tr>
                      <th>배합</th>
                      <th className="num">|오차| Before</th>
                      <th className="num">|오차| After</th>
                      <th>판정</th>
                    </tr>
                  </thead>
                  <tbody>
                    {[...stats.improved, ...stats.worsened]
                      .sort(
                        (left, right) =>
                          Math.abs((right.errorAfter ?? 0) - (right.errorBefore ?? 0)) -
                          Math.abs((left.errorAfter ?? 0) - (left.errorBefore ?? 0)),
                      )
                      .slice(0, 20)
                      .map((entry) => {
                        const improved = errorVerdict(entry) === 'improved';
                        return (
                          <tr key={entry.combinationId}>
                            <td className="mono small">{entry.combinationId.replace('cmb_', '').slice(0, 10)}</td>
                            <td className="num mono">{formatNumber(entry.errorBefore, 3)}</td>
                            <td className="num mono">{formatNumber(entry.errorAfter, 3)}</td>
                            <td>
                              <Pill tone={improved ? 'ok' : 'danger'}>{improved ? '개선' : '악화'}</Pill>
                            </td>
                          </tr>
                        );
                      })}
                  </tbody>
                </table>
              )}
            </Panel>
          </div>

          <Panel title="배합별 상세" subtitle={`${formatInteger(filteredEntries.length)}개 (필터 적용)`} flush>
            <div className="sheet-wrap tall">
              <table className="dense">
                <thead>
                  <tr>
                    <th>배합</th>
                    {factors.map((factor) => (
                      <th key={factor.factor_id}>{factor.display_name}</th>
                    ))}
                    <th className="num">실측</th>
                    <th className="num">Before</th>
                    <th className="num">After</th>
                    <th className="num">Δ</th>
                    <th className="num">|오차| Before</th>
                    <th className="num">|오차| After</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredEntries.slice(0, 200).map((entry) => (
                    <tr key={entry.combinationId}>
                      <td className="mono small">{entry.combinationId.replace('cmb_', '').slice(0, 10)}</td>
                      {factors.map((factor) => (
                        <td key={factor.factor_id} className="factor-cell">
                          {entry.labels[factor.factor_id]}
                        </td>
                      ))}
                      <td className="num mono muted">{entry.actual === null ? '—' : formatNumber(entry.actual, 3)}</td>
                      <td className="num mono">{formatNumber(entry.before, 3)}</td>
                      <td className="num mono">{formatNumber(entry.after, 3)}</td>
                      <td className={`num mono ${entry.delta >= 0 ? 'pos' : 'neg'}`}>{formatDelta(entry.delta, 3)}</td>
                      <td className="num mono">{formatNumber(entry.errorBefore, 3)}</td>
                      <td className="num mono">{formatNumber(entry.errorAfter, 3)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {filteredEntries.length > 200 ? (
              <p className="muted small">화면에는 200개까지 표시합니다. 전체는 CSV/XLSX로 내보내세요.</p>
            ) : null}
          </Panel>
        </>
      ) : (
        !busy && (
          <Empty
            title="분석 결과가 없습니다"
            description="비교 모델과 응답을 고르고 분석을 실행하세요."
            action={<Button onClick={runAnalysis}>분석 실행</Button>}
          />
        )
      )}
    </div>
  );
}
