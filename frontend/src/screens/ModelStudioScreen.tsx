import { useEffect, useMemo, useState } from 'react';
import { api, errorMessage, isApiError } from '../api/client';
import { loadModels } from '../api/loaders';
import type {
  CombinationImpactReport,
  EvaluationReport,
  FeatureImportanceReport,
  FitModelInput,
  ModelCoefficients,
  ModelComparisonResult,
  ModelVersionFull,
  PredictionRecord,
  PreprocessingRequestInput,
} from '../api/wire';
import type { AlgorithmName, Measurement, ResponseEntity } from '../api/types';
import { useData, useProject } from '../app/ProjectContext';
import { BarChart, ChartEmpty, Histogram, ScatterPlot } from '../components/charts';
import { DiagnosticsPanel, IntervalLegend, OptionalMetricStrip, UncertaintyTable } from '../components/diagnostics';
import { useToast } from '../components/feedback';
import {
  Button,
  Checkbox,
  Empty,
  ErrorBox,
  Field,
  KeyValue,
  Loading,
  Modal,
  PageHead,
  Panel,
  Pill,
  Segmented,
  Select,
  TextInput,
} from '../components/ui';
import { formatDateTime, formatInteger, formatMetric, formatNumber, formatRate } from '../lib/format';
import { downloadText } from '../lib/files';
import { intervalPoints } from '../lib/diagnostics';
import { isPredictableStatus, predictableStatusNote } from '../lib/modelStatus';
import { ALGORITHM_OPTIONS, algorithmOption } from '../lib/algorithms';
import {
  buildDiagnosticsReport,
  buildEvaluationReport,
  buildModelReport,
  buildPredictionReport,
  renderReport,
  type ReportBundle,
  type ReportFormat,
} from '../lib/reports';

async function loadActualMeasurements(projectId: string, responseId: string): Promise<Measurement[]> {
  const items: Measurement[] = [];
  let offset = 0;
  for (;;) {
    const page = await api.measurements.query(projectId, {
      response_id: responseId,
      value_type: 'ACTUAL',
      limit: 1000,
      offset,
    });
    items.push(...page.items);
    offset += page.items.length;
    if (page.items.length === 0 || offset >= page.total || items.length >= 5000) break;
  }
  return items;
}

export function ModelStudioScreen() {
  const { project, detail, detailLoading } = useProject();
  const projectId = project?.project_id ?? '';
  const toast = useToast();

  const models = useData(() => loadModels(api, projectId), [projectId]);

  const responses = useMemo(
    () => (detail ? [...detail.responses].sort((a, b) => a.order - b.order) : []),
    [detail],
  );

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [responseId, setResponseId] = useState<string>('');
  const [algorithm, setAlgorithm] = useState<AlgorithmName>('ols');
  const [degree, setDegree] = useState<'1' | '2'>('1');
  const [interactions, setInteractions] = useState(false);
  const [encoder, setEncoder] = useState<'one_hot' | 'ordinal'>('one_hot');
  const [standardize, setStandardize] = useState(true);
  const [missingPolicy, setMissingPolicy] = useState<'drop' | 'impute_mean' | 'impute_median'>('drop');
  const [testSize, setTestSize] = useState('0.2');
  const [cvFolds, setCvFolds] = useState('5');
  const [selectedResponses, setSelectedResponses] = useState<string[]>([]);
  const [fitBusy, setFitBusy] = useState(false);
  const [fitError, setFitError] = useState<{ code: string; message: string } | null>(null);

  const [compareIds, setCompareIds] = useState<string[]>([]);
  const [metric, setMetric] = useState<'rmse' | 'mae' | 'r2' | 'mape'>('rmse');
  const [comparison, setComparison] = useState<ModelComparisonResult | null>(null);
  const [compareBusy, setCompareBusy] = useState(false);
  const [degreeBusy, setDegreeBusy] = useState(false);
  const [degreeRun, setDegreeRun] = useState<{
    first: ModelVersionFull;
    second: ModelVersionFull;
    comparison: ModelComparisonResult;
  } | null>(null);
  const [evaluation, setEvaluation] = useState<EvaluationReport | null>(null);
  const [evaluateBusy, setEvaluateBusy] = useState(false);
  const [impactSource, setImpactSource] = useState<'combination' | 'importance'>('combination');
  const [intervalRun, setIntervalRun] = useState<{
    records: PredictionRecord[];
    responseId: string;
    scanned: number;
    ranAt: string;
  } | null>(null);
  const [intervalBusy, setIntervalBusy] = useState(false);
  const [reportOpen, setReportOpen] = useState(false);

  useEffect(() => {
    if (responses.length > 0 && selectedResponses.length === 0) {
      setSelectedResponses(responses.map((response) => response.response_id));
    }
  }, [responses, selectedResponses.length]);

  useEffect(() => {
    if (responses.length > 0 && !responseId) {
      setResponseId(responses[0].response_id);
    }
  }, [responses, responseId]);

  useEffect(() => {
    if (!models.data || models.data.length === 0) return;
    setSelectedId((current) => {
      if (current && models.data?.some((model) => model.model_version_id === current)) return current;
      return (
        detail?.active_model_version_id ??
        models.data?.find((model) => model.status === 'ACTIVE')?.model_version_id ??
        models.data?.[0]?.model_version_id ??
        null
      );
    });
  }, [models.data, detail?.active_model_version_id]);

  useEffect(() => {
    if (!models.data || models.data.length === 0) return;
    const active = models.data.find((model) => model.status === 'ACTIVE')?.model_version_id;
    const candidate = models.data.find((model) => model.status === 'CANDIDATE')?.model_version_id;
    setCompareIds((current) => {
      if (current.length > 0) return current;
      return [active, candidate].filter((value): value is string => Boolean(value)).slice(0, 2);
    });
  }, [models.data]);

  const selected = useMemo(
    () => models.data?.find((model) => model.model_version_id === selectedId) ?? null,
    [models.data, selectedId],
  );

  const coefficients = useData(
    () => (selectedId ? api.models.coefficients(selectedId) : Promise.resolve(null)),
    [selectedId],
  );

  const impact = useData<CombinationImpactReport | null>(
    () =>
      selectedId && responseId
        ? api.models.impact(selectedId, responseId, { strategy: 'main_effect', top_n: 12 })
        : Promise.resolve(null),
    [selectedId, responseId],
  );

  const importance = useData<FeatureImportanceReport | null>(
    () => (selectedId ? api.models.featureImportance(selectedId, 'coefficient') : Promise.resolve(null)),
    [selectedId, selected?.updated_at],
  );

  const fitPairs = useData(
    async () => {
      // A REJECTED/ARCHIVED version stays inspectable but cannot predict (409 from the
      // engine), so the diagnostic scatter is not requested for it at all.
      if (!selectedId || !responseId || !isPredictableStatus(selected?.status)) return null;
      const actual = await loadActualMeasurements(projectId, responseId);
      const actualByCombination = new Map(
        actual
          .filter((measurement) => measurement.value !== null)
          .map((measurement) => [measurement.combination_id, measurement.value as number]),
      );
      const ids = [...actualByCombination.keys()];
      const pairs: Array<{ x: number; y: number; combinationId: string }> = [];
      let outOfDomain = 0;
      let violations = 0;
      for (let index = 0; index < ids.length; index += 100) {
        const chunk = ids.slice(index, index + 100);
        const result = await api.models.batchPredict(selectedId, {
          items: chunk.map((combinationId) => ({ combination_id: combinationId })),
        });
        outOfDomain += result.out_of_domain_count;
        violations += result.constraint_violation_count;
        for (const record of result.records) {
          if (!record.combination_id) continue;
          const predicted = record.predicted_values[responseId];
          const observed = actualByCombination.get(record.combination_id);
          if (predicted === undefined || observed === undefined) continue;
          pairs.push({ x: observed, y: predicted, combinationId: record.combination_id });
        }
      }
      return { pairs, outOfDomain, violations, actualCount: ids.length };
    },
    [projectId, selectedId, responseId, selected?.status, selected?.updated_at],
  );

  if (!project) {
    return <Empty title="프로젝트가 없습니다" description="프로젝트를 먼저 생성하세요." />;
  }
  if (detailLoading || !detail) {
    return <Loading label="모델 스튜디오를 준비하는 중입니다…" />;
  }
  if (responses.length === 0) {
    return (
      <Empty
        title="응답이 없습니다"
        description="모델을 학습하려면 최소 1개의 응답이 필요합니다."
      />
    );
  }

  const buildPreprocessing = (overrides: Partial<PreprocessingRequestInput> = {}): PreprocessingRequestInput => ({
    encoder,
    standardize,
    missing_policy: missingPolicy,
    polynomial_degree: Number(degree),
    include_interactions: interactions,
    random_seed: 42,
    ...overrides,
  });

  const runFit = async () => {
    if (selectedResponses.length === 0) {
      toast.push('응답을 1개 이상 선택하세요.', 'warn');
      return;
    }
    setFitBusy(true);
    setFitError(null);
    try {
      const body: FitModelInput = {
        response_ids: selectedResponses,
        algorithm,
        test_size: Number(testSize) || 0.2,
        cv_folds: cvFolds === '' ? null : Number(cvFolds),
        preprocessing: buildPreprocessing(),
      };
      const model = await api.models.fit(projectId, body);
      toast.push(`${model.version_label} 후보 모델을 학습했습니다.`, 'ok');
      setSelectedId(model.model_version_id);
      models.reload();
    } catch (cause) {
      if (isApiError(cause)) {
        setFitError({ code: cause.code, message: cause.message });
      } else {
        setFitError({ code: 'UNKNOWN', message: errorMessage(cause) });
      }
      toast.push(errorMessage(cause), 'danger');
    } finally {
      setFitBusy(false);
    }
  };

  const runEvaluate = async () => {
    if (!selectedId) return;
    setEvaluateBusy(true);
    try {
      const report = await api.models.evaluate(selectedId, {
        test_size: Number(testSize) || 0.2,
        cv_folds: cvFolds === '' ? null : Number(cvFolds),
        random_seed: 42,
      });
      setEvaluation(report);
      toast.push('선택 모델을 재평가했습니다.', 'ok');
      models.reload();
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
    } finally {
      setEvaluateBusy(false);
    }
  };

  const runCompare = async () => {
    if (compareIds.length < 2) {
      toast.push('비교할 모델을 2개 이상 선택하세요.', 'warn');
      return;
    }
    setCompareBusy(true);
    try {
      const result = await api.models.compare({ model_ids: compareIds, metric });
      setComparison(result);
      toast.push('모델 비교를 완료했습니다.', 'ok');
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
    } finally {
      setCompareBusy(false);
    }
  };

  const runDegreeComparison = async () => {
    if (selectedResponses.length === 0) {
      toast.push('응답을 1개 이상 선택하세요.', 'warn');
      return;
    }
    setDegreeBusy(true);
    setFitError(null);
    try {
      const common: FitModelInput = {
        response_ids: selectedResponses,
        algorithm,
        test_size: Number(testSize) || 0.2,
        cv_folds: cvFolds === '' ? null : Number(cvFolds),
      };
      const first = await api.models.fit(projectId, {
        ...common,
        preprocessing: buildPreprocessing({ polynomial_degree: 1, include_interactions: false }),
      });
      const second = await api.models.fit(projectId, {
        ...common,
        preprocessing: buildPreprocessing({ polynomial_degree: 2 }),
      });
      const result = await api.models.compare({
        model_ids: [first.model_version_id, second.model_version_id],
        metric,
      });
      setDegreeRun({ first, second, comparison: result });
      models.reload();
      toast.push('1차·2차 모델을 학습하고 같은 지표로 비교했습니다.', 'ok');
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
      if (isApiError(cause)) setFitError({ code: cause.code, message: cause.message });
    } finally {
      setDegreeBusy(false);
    }
  };

  const runIntervals = async () => {
    if (!selectedId || !responseId) return;
    if (!isPredictableStatus(selected?.status)) {
      toast.push(predictableStatusNote(selected?.status), 'warn');
      return;
    }
    setIntervalBusy(true);
    try {
      const actual = await loadActualMeasurements(projectId, responseId);
      const ids = actual
        .filter((measurement) => measurement.value !== null)
        .map((measurement) => measurement.combination_id)
        .slice(0, 200);
      if (ids.length === 0) {
        toast.push('구간을 계산할 실측 배합이 없습니다.', 'warn');
        return;
      }
      const records: PredictionRecord[] = [];
      for (let index = 0; index < ids.length; index += 100) {
        const chunk = ids.slice(index, index + 100);
        const result = await api.models.batchPredict(selectedId, {
          items: chunk.map((combinationId) => ({ combination_id: combinationId })),
        });
        records.push(...result.records);
      }
      setIntervalRun({
        records,
        responseId,
        scanned: ids.length,
        ranAt: new Date().toISOString(),
      });
      const withPi = intervalPoints(records, responseId).filter((point) => point.prediction !== null).length;
      toast.push(
        withPi > 0
          ? `구간 예측 ${records.length}건 · PI ${withPi}건`
          : `구간 예측 ${records.length}건 · PI 미산출(엔진 응답에 구간 없음)`,
        withPi > 0 ? 'ok' : 'warn',
      );
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
    } finally {
      setIntervalBusy(false);
    }
  };

  const exportPrediction = (format: ReportFormat) => {
    if (!intervalRun || !selected) return;
    const bundle = buildPredictionReport({
      modelId: selected.model_version_id,
      modelLabel: selected.version_label,
      records: intervalRun.records,
      responses,
      responseId: intervalRun.responseId,
    });
    const rendered = renderReport(bundle, format);
    downloadText(rendered.content, rendered.filename, rendered.mime);
    toast.push(`${rendered.filename} 내려받았습니다.`, 'ok');
  };

  const pairs = fitPairs.data?.pairs ?? [];
  const residualPairs = pairs.map((pair) => ({ x: pair.y, y: pair.x - pair.y }));
  const selectedResponse = responses.find((response) => response.response_id === responseId);
  const intervalPointsForRun = intervalRun ? intervalPoints(intervalRun.records, intervalRun.responseId) : [];

  return (
    <div className="screen">
      <PageHead
        eyebrow="U04 · MODEL STUDIO"
        title="모델 스튜디오"
        description="응답·특성을 선택해 후보 모델을 학습하고, 계수·성능·잔차·인자 영향도를 확인합니다."
        actions={
          <>
            <Button onClick={models.reload} disabled={fitBusy}>
              모델 목록 새로고침
            </Button>
            <Button tone="primary" onClick={runFit} busy={fitBusy}>
              모델 학습 실행
            </Button>
          </>
        }
      />

      <div className="grid-2 wide-left">
        <Panel title="모델 레지스트리" subtitle="계약 상태: CANDIDATE → VALIDATED → ACTIVE → ARCHIVED" flush>
          {models.loading ? (
            <Loading label="모델 목록을 불러오는 중입니다…" />
          ) : models.error ? (
            <ErrorBox message={models.error} />
          ) : models.data && models.data.length > 0 ? (
            <table className="dense selectable">
              <thead>
                <tr>
                  <th />
                  <th>버전</th>
                  <th>상태</th>
                  <th>알고리즘</th>
                  <th>차수·교호작용</th>
                  <th className="num">RMSE</th>
                  <th className="num">R²</th>
                  <th>학습 시각</th>
                </tr>
              </thead>
              <tbody>
                {models.data.map((model) => (
                  <tr
                    key={model.model_version_id}
                    className={model.model_version_id === selectedId ? 'selected' : ''}
                    onClick={() => setSelectedId(model.model_version_id)}
                  >
                    <td>
                      <input
                        type="radio"
                        name="model"
                        aria-label={`${model.version_label} 선택`}
                        checked={model.model_version_id === selectedId}
                        onChange={() => setSelectedId(model.model_version_id)}
                      />
                    </td>
                    <td className="mono">{model.version_label}</td>
                    <td>
                      <Pill
                        tone={
                          model.status === 'ACTIVE'
                            ? 'ok'
                            : model.status === 'CANDIDATE'
                              ? 'warn'
                              : model.status === 'VALIDATED'
                                ? 'info'
                                : model.status === 'REJECTED'
                                  ? 'danger'
                                  : 'muted'
                        }
                      >
                        {model.status}
                      </Pill>
                    </td>
                    <td className="mono">{model.algorithm}</td>
                    <td className="small">
                      {model.preprocessing_config.polynomial_degree}차
                      {model.preprocessing_config.include_interactions ? ' · 교호작용' : ''}
                    </td>
                    <td className="num mono">{formatMetric(model.evaluation_metrics?.rmse_macro ?? null)}</td>
                    <td className="num mono">{formatMetric(model.evaluation_metrics?.r2_macro ?? null)}</td>
                    <td className="small muted">{formatDateTime(model.trained_at ?? model.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <Empty title="모델이 없습니다" description="아래 학습 설정으로 첫 모델을 만드세요." />
          )}
        </Panel>

        <Panel
          title={selected ? `선택 모델 · ${selected.version_label}` : '선택 모델'}
          subtitle={selected ? selected.model_version_id : '레지스트리에서 모델을 선택하세요.'}
          actions={
            <>
              <Button size="sm" onClick={() => setReportOpen(true)} disabled={!selected}>
                보고서
              </Button>
              <Button size="sm" onClick={runEvaluate} busy={evaluateBusy} disabled={!selected}>
                재평가
              </Button>
            </>
          }
        >
          {selected ? (
            <>
              <KeyValue
                items={[
                  {
                    key: '상태',
                    value: (
                      <Pill tone={selected.status === 'ACTIVE' ? 'ok' : selected.status === 'CANDIDATE' ? 'warn' : 'info'}>
                        {selected.status}
                      </Pill>
                    ),
                  },
                  { key: '알고리즘', value: <span className="mono">{selected.algorithm}</span> },
                  { key: '전처리', value: `${selected.preprocessing_config.polynomial_degree}차항 · 교호작용 ${selected.preprocessing_config.include_interactions ? '사용' : '미사용'} · ${selected.preprocessing_config.encoder} · 표준화 ${selected.preprocessing_config.standardize ? '사용' : '미사용'}` },
                  { key: '스냅샷', value: <span className="mono small">{selected.snapshot_id ?? '—'}</span> },
                  { key: '부모 모델', value: <span className="mono small">{selected.parent_model_version_id ?? '—'}</span> },
                  { key: '학습 시각', value: formatDateTime(selected.trained_at) },
                  { key: '생성 시각', value: formatDateTime(selected.created_at) },
                ]}
              />
              {selected.promotion_decision ? (
                <p className="notice small">
                  승격 결정: <strong>{selected.promotion_decision.decision}</strong> ·{' '}
                  {selected.promotion_decision.reason} · {formatDateTime(selected.promotion_decision.decided_at)}
                </p>
              ) : null}
              {evaluation ? (
                <p className="notice small">
                  재평가 {formatDateTime(evaluation.generated_at)} · 도메인 밖 비율{' '}
                  {formatRate(evaluation.out_of_domain_rate, 2)} · 제약 위반 비율{' '}
                  {formatRate(evaluation.constraint_violation_rate, 2)}
                </p>
              ) : null}
              {selected.evaluation_metrics ? (
                <table className="dense">
                  <thead>
                    <tr>
                      <th>응답</th>
                      <th className="num">RMSE</th>
                      <th className="num">MAE</th>
                      <th className="num">R²</th>
                      <th className="num">MAPE</th>
                      <th className="num">train/test</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(selected.evaluation_metrics.response_metrics).map(([id, value]) => (
                      <tr key={id}>
                        <td>{responses.find((response) => response.response_id === id)?.display_name ?? id}</td>
                        <td className="num mono">{formatMetric(value.rmse)}</td>
                        <td className="num mono">{formatMetric(value.mae)}</td>
                        <td className="num mono">{formatMetric(value.r2)}</td>
                        <td className="num mono">{formatMetric(value.mape)}</td>
                        <td className="num mono">
                          {value.n_train}/{value.n_test}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : (
                <ErrorBox
                  title="평가 지표가 없습니다"
                  message="모델이 평가되지 않았습니다. 학습 직후라면 다시 학습하거나 평가를 실행하세요."
                />
              )}
              <OptionalMetricStrip metrics={selected.evaluation_metrics} />
              {selected.degree_comparison ? (
                <div className="degree-box">
                  <h3 className="panel-subhead">1차/2차 비교 기록</h3>
                  <p className="small">
                    비교 차수 {selected.degree_comparison.compared_degrees.join(' vs ')} · 선택{' '}
                    {selected.degree_comparison.selected_degree}차 · 결정{' '}
                    <strong>{selected.degree_comparison.decision}</strong>
                  </p>
                  <p className="muted small">{selected.degree_comparison.reason}</p>
                  <p className="mono small">
                    {Object.entries(selected.degree_comparison.validation_error)
                      .map(([key, value]) => `${key}: ${formatMetric(value)}`)
                      .join(' · ')}
                  </p>
                </div>
              ) : (
                <p className="muted small">
                  이 모델에는 차수 비교 기록(degree_comparison)이 없습니다. 통합 엔진이 동일 배합 그룹 분할로
                  비교할 때 기록됩니다.
                </p>
              )}
            </>
          ) : (
            <Empty title="모델을 선택하세요" description="레지스트리에서 행을 클릭하면 상세가 표시됩니다." />
          )}
        </Panel>
      </div>

      <Panel title="학습 설정" subtitle="다항 차수와 교호작용은 알고리즘이 아니라 입력 특성 옵션입니다.">
        <div className="form-grid four">
          <Field
            label="알고리즘"
            hint={
              algorithmOption(algorithm)?.note ??
              'R1.1 계약: ols · ridge · lasso · huber. 실행 가능 여부는 엔진이 정하고, 안 되면 422로 명시적으로 거절합니다.'
            }
          >
            <Segmented
              value={algorithm}
              onChange={(value) => setAlgorithm(value)}
              ariaLabel="알고리즘"
              options={ALGORITHM_OPTIONS.map((option) => ({
                value: option.value,
                label: option.label,
                title: `${option.since} · ${option.note}`,
              }))}
            />
          </Field>
          <Field label="다항 차수" hint="기본 1차, 2차는 연속형 인자의 2차항 명시 선택">
            <Segmented
              value={degree}
              onChange={(value) => setDegree(value)}
              ariaLabel="다항 차수"
              options={[
                { value: '1', label: '1차 (기본)' },
                { value: '2', label: '2차' },
              ]}
            />
          </Field>
          <Field label="교호작용">
            <Checkbox
              checked={interactions}
              onChange={setInteractions}
              label="include_interactions"
            />
          </Field>
          <Field label="범주형 인코딩">
            <Select
              value={encoder}
              onChange={(value) => setEncoder(value as 'one_hot' | 'ordinal')}
              options={[
                { value: 'one_hot', label: 'one_hot' },
                { value: 'ordinal', label: 'ordinal' },
              ]}
            />
          </Field>
          <Field label="결측 처리">
            <Select
              value={missingPolicy}
              onChange={(value) => setMissingPolicy(value as typeof missingPolicy)}
              options={[
                { value: 'drop', label: 'drop' },
                { value: 'impute_mean', label: 'impute_mean' },
                { value: 'impute_median', label: 'impute_median' },
              ]}
            />
          </Field>
          <Field label="표준화">
            <Checkbox checked={standardize} onChange={setStandardize} label="standardize" />
          </Field>
          <Field label="테스트 비율">
            <TextInput type="number" min={0.05} max={0.5} step={0.05} value={testSize} onChange={setTestSize} />
          </Field>
          <Field label="CV 폴드">
            <TextInput type="number" min={2} max={20} value={cvFolds} onChange={setCvFolds} />
          </Field>
        </div>
        <div className="response-picker">
          <p className="field-label">학습 응답 ({selectedResponses.length}/{responses.length})</p>
          <div className="check-grid">
            {responses.map((response) => (
              <Checkbox
                key={response.response_id}
                checked={selectedResponses.includes(response.response_id)}
                onChange={(checked) =>
                  setSelectedResponses((current) =>
                    checked
                      ? [...current, response.response_id]
                      : current.filter((id) => id !== response.response_id),
                  )
                }
                label={
                  <span>
                    {response.display_name} <span className="muted mono small">{response.name}</span>
                  </span>
                }
              />
            ))}
          </div>
        </div>
        {fitError ? (
          <ErrorBox
            title={fitError.code === 'INSUFFICIENT_DATA' ? '데이터가 부족해 모델을 만들 수 없습니다' : '모델 학습에 실패했습니다'}
            message={fitError.message}
            details={
              fitError.code === 'INSUFFICIENT_DATA'
                ? undefined
                : [{ field: null, reason: `계약 오류 코드: ${fitError.code}` }]
            }
          />
        ) : null}
        {fitError?.code === 'INSUFFICIENT_DATA' ? (
          <p className="notice warn small">
            실측(ACTUAL) 배합이 모델 파라미터 수보다 적거나, 선택한 응답에 유효한 값이 없습니다. 워크시트에서
            실측값을 더 등록하거나 응답·차수를 줄이세요. PREDICTED 값은 학습에 쓰이지 않습니다.
          </p>
        ) : null}
      </Panel>

      <div className="grid-2">
        <Panel
          title="모델 성능 비교"
          subtitle="같은 지표로 후보와 운영 모델을 비교합니다."
          actions={
            <Button size="sm" tone="primary" onClick={runCompare} busy={compareBusy}>
              비교 실행
            </Button>
          }
        >
          <div className="inline-controls">
            <Select
              value={metric}
              onChange={(value) => setMetric(value as typeof metric)}
              options={[
                { value: 'rmse', label: 'RMSE (낮을수록 좋음)' },
                { value: 'mae', label: 'MAE (낮을수록 좋음)' },
                { value: 'r2', label: 'R² (높을수록 좋음)' },
                { value: 'mape', label: 'MAPE (낮을수록 좋음)' },
              ]}
            />
          </div>
          <div className="check-grid">
            {(models.data ?? []).map((model) => (
              <Checkbox
                key={model.model_version_id}
                checked={compareIds.includes(model.model_version_id)}
                onChange={(checked) =>
                  setCompareIds((current) =>
                    checked
                      ? [...current, model.model_version_id]
                      : current.filter((id) => id !== model.model_version_id),
                  )
                }
                label={`${model.version_label} · ${model.status}`}
              />
            ))}
          </div>
          {comparison ? (
            <table className="dense">
              <thead>
                <tr>
                  <th>순위</th>
                  <th>모델</th>
                  <th>상태</th>
                  <th className="num">{comparison.metric.toUpperCase()}</th>
                  <th className="num">최고 대비</th>
                </tr>
              </thead>
              <tbody>
                {comparison.rows.map((row) => (
                  <tr key={row.model_version_id} className={row.model_version_id === comparison.winner_model_id ? 'winner' : ''}>
                    <td>{row.rank}</td>
                    <td className="mono">{row.version_label}</td>
                    <td>
                      <Pill tone={row.status === 'ACTIVE' ? 'ok' : row.status === 'CANDIDATE' ? 'warn' : 'muted'}>
                        {row.status}
                      </Pill>
                    </td>
                    <td className="num mono">{formatMetric(row.metric_value)}</td>
                    <td className="num mono">{formatMetric(row.delta_to_best)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <p className="muted small">모델 2개 이상을 선택하고 비교를 실행하세요.</p>
          )}
          <p className="muted small">{comparison?.note ?? ''}</p>
        </Panel>

        <Panel
          title="1차 vs 2차 비교"
          subtitle="동일 응답·설정으로 두 모델을 학습하고 같은 지표로 비교합니다. 채택 규칙은 엔진이 기록합니다."
          actions={
            <Button size="sm" onClick={runDegreeComparison} busy={degreeBusy}>
              1차·2차 학습·비교
            </Button>
          }
        >
          <p className="muted small">
            계약 규칙: 같은 미관측 배합 검증 분할과 같은 오차 지표를 사용하고, 2차는 검증 오차를 줄였을 때만
            채택합니다. 전처리는 학습 분할에만 적합합니다.
          </p>
          {degreeRun ? (
            <>
              <table className="dense">
                <thead>
                  <tr>
                    <th>모델</th>
                    <th>차수</th>
                    <th className="num">RMSE macro</th>
                    <th className="num">R² macro</th>
                    <th className="num">비교값</th>
                  </tr>
                </thead>
                <tbody>
                  {degreeRun.comparison.rows.map((row) => {
                    const model = row.model_version_id === degreeRun.first.model_version_id ? degreeRun.first : degreeRun.second;
                    return (
                      <tr key={row.model_version_id}>
                        <td className="mono">{row.version_label}</td>
                        <td>{model.preprocessing_config.polynomial_degree}차</td>
                        <td className="num mono">{formatMetric(model.evaluation_metrics?.rmse_macro ?? null)}</td>
                        <td className="num mono">{formatMetric(model.evaluation_metrics?.r2_macro ?? null)}</td>
                        <td className="num mono">{formatMetric(row.metric_value)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              <p className="small">
                비교 지표 <code>{degreeRun.comparison.metric}</code> · 우위 모델{' '}
                <code>{degreeRun.comparison.winner_model_id}</code>
              </p>
              {degreeRun.second.degree_comparison ? (
                <p className="muted small">
                  엔진 기록: {degreeRun.second.degree_comparison.selected_degree}차 선택 ·{' '}
                  {degreeRun.second.degree_comparison.decision} · {degreeRun.second.degree_comparison.reason}
                </p>
              ) : (
                <p className="muted small">
                  2차 모델에 <code>degree_comparison</code> 기록이 없습니다. 통합 엔진(Gate B)이 동일 배합 그룹
                  분할로 비교할 때 채택 사유가 기록됩니다. 현재 화면은 두 모델의 API 지표만 보여줍니다.
                </p>
              )}
            </>
          ) : (
            <ChartEmpty height={120} message="아직 1차·2차 비교를 실행하지 않았습니다." />
          )}
        </Panel>
      </div>

      <Panel
        title="실측 vs 예측 · 잔차"
        subtitle="선택 모델로 실측 배합을 예측해 비교합니다. 예측값은 저장하지 않습니다."
        actions={
          <Select
            value={responseId}
            onChange={setResponseId}
            ariaLabel="응답 선택"
            options={responses.map((response) => ({
              value: response.response_id,
              label: response.display_name,
            }))}
          />
        }
      >
        {fitPairs.loading ? (
          <Loading label="예측을 계산하는 중입니다…" />
        ) : fitPairs.error ? (
          <ErrorBox message={fitPairs.error} />
        ) : !isPredictableStatus(selected?.status) ? (
          <ChartEmpty message={predictableStatusNote(selected?.status)} />
        ) : pairs.length === 0 ? (
          <ChartEmpty message="선택 응답의 실측값이 없어 산점도를 그릴 수 없습니다." />
        ) : (
          <>
            <div className="chart-grid">
              <div>
                <h3 className="panel-subhead">실측값 vs 예측값</h3>
                <ScatterPlot
                  points={pairs.map((pair) => ({
                    x: pair.x,
                    y: pair.y,
                    label: `${pair.combinationId}: actual ${formatNumber(pair.x, 4)} / pred ${formatNumber(pair.y, 4)}`,
                  }))}
                  xLabel={`실측 ${selectedResponse?.unit ?? ''}`}
                  yLabel={`예측 ${selectedResponse?.unit ?? ''}`}
                  diagonal
                />
              </div>
              <div>
                <h3 className="panel-subhead">잔차 (실측 − 예측)</h3>
                <ScatterPlot
                  points={residualPairs.map((pair) => ({
                    x: pair.x,
                    y: pair.y,
                    label: `pred ${formatNumber(pair.x, 4)} / residual ${formatNumber(pair.y, 4)}`,
                    tone: pair.y >= 0 ? 'accent' : 'warn',
                  }))}
                  xLabel="예측값"
                  yLabel="잔차"
                />
              </div>
            </div>
            <div className="metrics-row small">
              <span>실측 배합 {formatInteger(pairs.length)}</span>
              <span>도메인 밖 {fitPairs.data?.outOfDomain ?? 0}</span>
              <span>제약 위반 {fitPairs.data?.violations ?? 0}</span>
              <span className="muted">잔차 평균 {formatMetric(pairs.reduce((total, pair) => total + (pair.x - pair.y), 0) / pairs.length)}</span>
            </div>
            <div>
              <h3 className="panel-subhead">잔차 분포</h3>
              <Histogram
                values={residualPairs.map((pair) => pair.y)}
                xLabel="실측 − 예측"
                binCount={10}
                height={220}
              />
            </div>
          </>
        )}
      </Panel>

      <Panel
        title="불확실성 — 예측구간(PI) vs 신뢰구간(CI)"
        subtitle="선택 모델로 실측 배합을 예측해 구간을 모으고, 제약 위반과 함께 표시합니다. 구간은 엔진이 산출한 값만 보여줍니다."
        actions={
          <>
            <Button size="sm" onClick={() => exportPrediction('json')} disabled={!intervalRun}>
              JSON
            </Button>
            <Button size="sm" onClick={() => exportPrediction('csv')} disabled={!intervalRun}>
              CSV
            </Button>
            <Button size="sm" onClick={() => exportPrediction('html')} disabled={!intervalRun}>
              HTML
            </Button>
            <Button size="sm" tone="primary" onClick={runIntervals} busy={intervalBusy} disabled={!selected}>
              구간 예측 실행
            </Button>
          </>
        }
      >
        <IntervalLegend level={intervalPointsForRun.find((point) => point.level !== null)?.level ?? null} />
        {intervalRun ? (
          <UncertaintyTable
            points={intervalPointsForRun}
            unit={selectedResponse?.unit ?? null}
            responseName={selectedResponse?.display_name ?? intervalRun.responseId}
            limit={60}
          />
        ) : (
          <ChartEmpty
            height={140}
            message="구간 예측을 아직 실행하지 않았습니다. 버튼을 누르면 선택 모델의 실제 응답을 읽어 구간을 모읍니다."
          />
        )}
        {intervalRun ? (
          <p className="muted small">
            스캔 {formatInteger(intervalRun.scanned)}개 배합 · 실행 {formatDateTime(intervalRun.ranAt)} · 예측은
            저장하지 않습니다(화면 표시와 보고서만).
          </p>
        ) : null}
      </Panel>

      <DiagnosticsPanel model={selected} />

      <div className="grid-2">
        <Panel title="회귀계수" subtitle="응답별 계수와 절편 (API 계산값)" flush>
          {coefficients.loading ? (
            <Loading />
          ) : coefficients.error ? (
            <ErrorBox message={coefficients.error} />
          ) : coefficients.data ? (
            <CoefficientTable data={coefficients.data} labels={Object.fromEntries(responses.map((response) => [response.response_id, response.display_name]))} />
          ) : (
            <Empty title="계수 없음" description="모델을 선택하세요." />
          )}
        </Panel>
        <Panel
          title="인자별 영향도"
          subtitle={`${selectedResponse?.display_name ?? ''} · ${
            impactSource === 'combination' ? 'main effect' : 'coefficient importance'
          }`}
          actions={
            <Segmented
              value={impactSource}
              onChange={setImpactSource}
              ariaLabel="영향도 소스"
              options={[
                { value: 'combination', label: '인자 효과' },
                { value: 'importance', label: '특성 중요도' },
              ]}
            />
          }
        >
          {impactSource === 'combination' ? (
            impact.loading ? (
              <Loading />
            ) : impact.error ? (
              <ErrorBox message={impact.error} />
            ) : impact.data && impact.data.entries.length > 0 ? (
              <BarChart
                items={[...impact.data.entries]
                  .sort((left, right) => Math.abs(right.effect) - Math.abs(left.effect))
                  .map((entry) => ({
                    label: `${entry.factor_name}${entry.value !== null ? ` = ${entry.value}` : ''}`,
                    value: entry.effect,
                    tone: entry.effect >= 0 ? 'accent' : 'info',
                    hint: `평균 ${formatNumber(entry.predicted_mean, 3)} · 효과 ${formatNumber(entry.effect, 3)}`,
                  }))}
                valueLabel="인자 효과"
                formatValue={(value) => formatNumber(value, 3)}
              />
            ) : (
              <ChartEmpty message="영향도 데이터가 없습니다." />
            )
          ) : importance.loading ? (
            <Loading />
          ) : importance.error ? (
            <ErrorBox message={importance.error} />
          ) : importance.data && importance.data.entries.length > 0 ? (
            <>
              <BarChart
                items={importance.data.entries.map((entry) => ({
                  label: entry.feature_name,
                  value: entry.importance,
                  tone: 'accent',
                  hint: `${entry.feature_name} · ${entry.direction} · rank ${entry.rank}`,
                }))}
                valueLabel="특성 중요도"
                formatValue={(value) => formatNumber(value, 2)}
              />
              <p className="muted small">
                method <code>{importance.data.method}</code> · {importance.data.note || 'API 계산값'}
              </p>
            </>
          ) : (
            <ChartEmpty message="특성 중요도 데이터가 없습니다." />
          )}
          <p className="muted small">
            인자 효과는 기준 예측 평균 대비 이동량, 특성 중요도는 선택한 방법(계약 기본 coefficient)의 순위입니다.
            화면에서 계수·중요도를 다시 계산하지 않습니다.
          </p>
        </Panel>
      </div>

      {reportOpen && selected ? (
        <ReportModal
          model={selected}
          responses={responses}
          coefficients={coefficients.data ?? null}
          intervalRun={intervalRun}
          onClose={() => setReportOpen(false)}
        />
      ) : null}
    </div>
  );
}

function ReportModal({
  model,
  responses,
  coefficients,
  intervalRun,
  onClose,
}: {
  model: ModelVersionFull;
  responses: ResponseEntity[];
  coefficients: ModelCoefficients | null;
  intervalRun: { records: PredictionRecord[]; responseId: string } | null;
  onClose: () => void;
}) {
  const toast = useToast();
  const [kind, setKind] = useState<'model' | 'evaluation' | 'diagnostics' | 'prediction'>('model');
  const [format, setFormat] = useState<ReportFormat>('html');

  const build = (): ReportBundle | null => {
    if (kind === 'model') return buildModelReport({ model, responses, coefficients });
    if (kind === 'evaluation') return buildEvaluationReport({ model, responses });
    if (kind === 'diagnostics') return buildDiagnosticsReport({ model });
    if (!intervalRun) return null;
    return buildPredictionReport({
      modelId: model.model_version_id,
      modelLabel: model.version_label,
      records: intervalRun.records,
      responses,
      responseId: intervalRun.responseId,
    });
  };

  const bundle = build();

  const run = () => {
    if (!bundle) return;
    const rendered = renderReport(bundle, format);
    downloadText(rendered.content, rendered.filename, rendered.mime);
    toast.push(`${rendered.filename} 내려받았습니다.`, 'ok');
    onClose();
  };

  return (
    <Modal
      title={'보고서 내보내기'}
      open
      onClose={onClose}
      width={620}
      footer={
        <>
          <Button onClick={onClose}>취소</Button>
          <Button tone="primary" onClick={run} disabled={!bundle}>
            내려받기
          </Button>
        </>
      }
    >
      <div className="form-grid">
        <Field label="보고서 종류">
          <Select
            value={kind}
            onChange={(value) => setKind(value as typeof kind)}
            options={[
              { value: 'model', label: '모델 보고서 (계수 · 성능 · 진단)' },
              { value: 'evaluation', label: '평가 보고서 (성능 · R1.1 지표 · 진단)' },
              { value: 'diagnostics', label: '수치 진단 보고서 (VIF · 잔차 · 이상치)' },
              { value: 'prediction', label: '예측 보고서 (PI/CI · 제약)' },
            ]}
          />
        </Field>
        <Field label="형식">
          <Segmented
            value={format}
            onChange={(value) => setFormat(value)}
            ariaLabel="보고서 형식"
            options={[
              { value: 'html', label: 'HTML 요약' },
              { value: 'json', label: 'JSON' },
              { value: 'csv', label: 'CSV' },
            ]}
          />
        </Field>
      </div>
      {kind === 'prediction' && !intervalRun ? (
        <p className="notice warn small">
          예측 보고서는 구간 예측을 실행한 뒤 만들 수 있습니다. 보고서 창을 닫고 '구간 예측 실행'을 먼저
          누르세요.
        </p>
      ) : null}
      {bundle ? (
        <table className="dense">
          <thead>
            <tr>
              <th>표</th>
              <th className="num">행</th>
            </tr>
          </thead>
          <tbody>
            {bundle.sections.map((section) => (
              <tr key={section.title}>
                <td>{section.title}</td>
                <td className="num mono">{formatInteger(section.rows.length)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
      <p className="muted small">
        HTML은 인라인 스타일만 쓰는 단일 파일입니다. 외부 폰트·스크립트·이미지를 요청하지 않으므로 폐쇄망에서
        그대로 열립니다. 값이 없는 항목은 "없음/미제공"으로 기록되며 0으로 채우지 않습니다.
      </p>
    </Modal>
  );
}

function CoefficientTable({
  data,
  labels,
}: {
  data: ModelCoefficients;
  labels: Record<string, string>;
}) {
  const [responseId, setResponseId] = useState<string>(Object.keys(data.intercept)[0] ?? '');
  const terms = data.terms.filter((term) => term.response_id === responseId);
  return (
    <>
      <div className="inline-controls pad">
        <Select
          value={responseId}
          onChange={setResponseId}
          ariaLabel="응답별 계수"
          options={Object.keys(data.intercept).map((id) => ({
            value: id,
            label: labels[id] ?? id,
          }))}
        />
        <span className="muted small">계산 {formatDateTime(data.computed_at)}</span>
      </div>
      <table className="dense">
        <thead>
          <tr>
            <th>항</th>
            <th className="num">계수</th>
            <th className="num">표준오차</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td className="mono">intercept</td>
            <td className="num mono">{formatNumber(data.intercept[responseId], 5)}</td>
            <td className="num muted">—</td>
          </tr>
          {terms.map((term) => (
            <tr key={`${term.term}-${term.response_id}`}>
              <td className="mono">{term.term}</td>
              <td className="num mono">{formatNumber(term.coefficient, 5)}</td>
              <td className="num mono muted">{term.std_error === null ? '—' : formatNumber(term.std_error, 5)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}
