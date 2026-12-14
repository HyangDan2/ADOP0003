import { useEffect, useMemo, useState } from 'react';
import { api, errorMessage, isApiError } from '../api/client';
import { loadCombinations, loadJobs, loadModels } from '../api/loaders';
import type { JobStepLogFull, ModelVersionFull, UpdateJobFull, WeightDeltaReport } from '../api/wire';
import type { Measurement } from '../api/types';
import { useData, useProject } from '../app/ProjectContext';
import { BarChart, ChartEmpty } from '../components/charts';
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
  Select,
  Stat,
  TextInput,
} from '../components/ui';
import { formatDateTime, formatInteger, formatMetric, formatNumber, formatRate } from '../lib/format';
import {
  STRATEGY_SPECS,
  makeIdempotencyKey,
  requiresParam,
  strategyLabel,
  strategyOutcomeNote,
  strategySpec,
  summarizeStrategyRuns,
} from '../lib/strategies';
import { settings, type AutoUpdatePolicy } from '../lib/settings';
import type { SectionKey } from '../app/nav';

const STEP_LABELS: Record<string, string> = {
  validate_input: '입력 검증',
  build_snapshot: '스냅샷 생성',
  train_candidate: '후보 학습',
  evaluate_candidate: '후보 평가',
  compare_models: '모델 비교',
  validate_candidate: '후보 검증',
  promote: '승격',
  reject: '반려',
  finalize: '마무리',
};

function stepTimeline(job: UpdateJobFull | null): JobStepLogFull[] {
  if (!job) return [];
  const order: string[] = [];
  const latest = new Map<string, JobStepLogFull>();
  for (const step of job.steps) {
    if (!order.includes(step.step)) order.push(step.step);
    latest.set(step.step, step);
  }
  return order.map((key) => latest.get(key) as JobStepLogFull);
}

export function AdaptiveScreen({ onNavigate }: { onNavigate: (section: SectionKey) => void }) {
  const { project, detail, detailLoading, reloadDetail } = useProject();
  const projectId = project?.project_id ?? '';
  const toast = useToast();

  const models = useData(() => loadModels(api, projectId), [projectId]);
  const combinations = useData(() => loadCombinations(api, projectId, 2000), [projectId]);
  const jobs = useData(() => loadJobs(api, projectId), [projectId]);
  const validation = useData(() => api.datasets.validate(projectId), [projectId]);

  const [policy, setPolicy] = useState<AutoUpdatePolicy>(() => settings.policy(projectId));
  const [requestForm, setRequestForm] = useState({
    trigger_type: 'manual',
    strategy: 'full_retrain',
    auto_promote: false,
    notes: '워크벤치에서 수동 갱신',
    idempotency_key: makeIdempotencyKey(),
    forgetting_factor: '0.98',
    window_size: '500',
    learning_rate: '0.01',
  });
  const [activeJob, setActiveJob] = useState<UpdateJobFull | null>(null);
  const [jobBusy, setJobBusy] = useState(false);
  const [strategyBusy, setStrategyBusy] = useState<string | null>(null);
  // A refusal arrives before any UpdateJob exists, so the job table cannot carry it. Keeping
  // the API's own words here is what stops a rejected strategy from looking "never tried".
  const [strategyRefusals, setStrategyRefusals] = useState<Record<string, { message: string; at: string }>>(
    {},
  );

  const [candidateId, setCandidateId] = useState<string>('');
  const [baseId, setBaseId] = useState<string>('');
  const [metric, setMetric] = useState<'rmse' | 'mae' | 'r2'>('rmse');
  const [affected, setAffected] = useState<{ combos: number; cells: number; scanned: number } | null>(null);
  const [impactBusy, setImpactBusy] = useState(false);
  const [actionModal, setActionModal] = useState<'promote' | 'reject' | 'rollback' | null>(null);
  const [reason, setReason] = useState('');
  const [rollbackTarget, setRollbackTarget] = useState('');
  const [actionBusy, setActionBusy] = useState(false);

  const [newMeasurement, setNewMeasurement] = useState({
    combination_id: '',
    response_id: '',
    value: '',
    repeats: '',
    note: '',
    search: '',
  });
  const [measurementBusy, setMeasurementBusy] = useState(false);
  const [registered, setRegistered] = useState<Measurement[]>([]);

  const activeModel = useMemo(
    () =>
      models.data?.find((model) => model.status === 'ACTIVE') ??
      models.data?.find((model) => model.model_version_id === detail?.active_model_version_id) ??
      null,
    [models.data, detail?.active_model_version_id],
  );
  const candidateModel = useMemo(
    () => models.data?.find((model) => model.model_version_id === candidateId) ?? null,
    [models.data, candidateId],
  );

  useEffect(() => {
    if (activeModel && !baseId) setBaseId(activeModel.model_version_id);
  }, [_checked(activeModel), baseId]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    if (!models.data || candidateId) return;
    const next =
      models.data.find((model) => model.status === 'VALIDATED') ??
      models.data.find((model) => model.status === 'CANDIDATE') ??
      null;
    if (next && next.model_version_id !== activeModel?.model_version_id) {
      setCandidateId(next.model_version_id);
    }
  }, [models.data, candidateId, activeModel?.model_version_id]);

  useEffect(() => {
    if (jobs.data && jobs.data.length > 0 && !activeJob) {
      const latest = [...jobs.data].sort((left, right) => right.requested_at.localeCompare(left.requested_at))[0];
      setActiveJob(latest);
    }
  }, [jobs.data, activeJob]);

  useEffect(() => {
    if (!activeJob || (activeJob.status !== 'QUEUED' && activeJob.status !== 'RUNNING')) return undefined;
    const timer = window.setInterval(() => {
      api.jobs
        .status(activeJob.job_id)
        .then((next) => {
          setActiveJob(next);
          if (next.status === 'SUCCEEDED' || next.status === 'FAILED') {
            jobs.reload();
            models.reload();
            reloadDetail();
          }
        })
        .catch(() => undefined);
    }, 1500);
    return () => window.clearInterval(timer);
  }, [activeJob, jobs, models, reloadDetail]);

  const comparison = useData(
    () =>
      baseId && candidateId && baseId !== candidateId
        ? api.models.compare({ model_ids: [baseId, candidateId], metric })
        : Promise.resolve(null),
    [baseId, candidateId, metric, candidateModel?.updated_at],
  );

  const weightDelta = useData<WeightDeltaReport | null>(
    () =>
      baseId && candidateId && baseId !== candidateId
        ? api.models.weightDelta(candidateId, baseId, { top_n: 40 })
        : Promise.resolve(null),
    [baseId, candidateId, candidateModel?.updated_at],
  );

  const baseModel = models.data?.find((model) => model.model_version_id === baseId) ?? null;

  const gateItems = useMemo(() => {
    const candidateRow = comparison.data?.rows.find((row) => row.model_version_id === candidateId);
    const baseRow = comparison.data?.rows.find((row) => row.model_version_id === baseId);
    const higherIsBetter = comparison.data?.metric === 'r2';
    const better =
      candidateRow && baseRow
        ? higherIsBetter
          ? candidateRow.metric_value >= baseRow.metric_value
          : candidateRow.metric_value <= baseRow.metric_value
        : null;
    return [
      {
        label: '후보 모델 학습 완료',
        pass: Boolean(candidateModel?.trained_at),
        detail: candidateModel?.trained_at ? formatDateTime(candidateModel.trained_at) : '학습 기록 없음',
      },
      {
        label: '계약 상태 VALIDATED',
        pass: candidateModel?.status === 'VALIDATED' || candidateModel?.status === 'ACTIVE',
        detail: candidateModel?.status ?? '후보 미선택',
      },
      {
        label: '평가 지표 존재',
        pass: Boolean(candidateModel?.evaluation_metrics),
        detail: candidateModel?.evaluation_metrics ? `평가 ${formatDateTime(candidateModel.evaluation_metrics.evaluated_at)}` : '지표 없음',
      },
      {
        label: `성능 ${higherIsBetter ? '우위/동등' : '우위/동등'} (${comparison.data?.metric.toUpperCase() ?? metric.toUpperCase()})`,
        pass: better === true,
        detail:
          candidateRow && baseRow
            ? `후보 ${formatMetric(candidateRow.metric_value)} vs 운영 ${formatMetric(baseRow.metric_value)}`
            : '비교 결과 없음',
      },
      {
        label: '데이터 검증 오류 0',
        pass: (validation.data?.error_count ?? 1) === 0,
        detail: validation.data
          ? `오류 ${validation.data.error_count} · 경고 ${validation.data.warning_count}`
          : '검증 정보 없음',
      },
      {
        label: '학습 스냅샷 연결',
        pass: Boolean(candidateModel?.snapshot_id),
        detail: candidateModel?.snapshot_id ?? '스냅샷 없음',
      },
    ];
  }, [candidateModel, comparison.data, baseId, candidateId, metric, validation.data]);

  const allPass = gateItems.every((item) => item.pass);

  if (!project) {
    return <Empty title="프로젝트가 없습니다" description="프로젝트를 먼저 생성하세요." />;
  }
  if (detailLoading || !detail) {
    return <Loading label="적응 갱신 작업 영역을 준비하는 중입니다…" />;
  }

  const savePolicy = (next: AutoUpdatePolicy) => {
    setPolicy(next);
    settings.savePolicy(projectId, next);
  };

  const requestUpdate = async () => {
    setJobBusy(true);
    try {
      const strategy = requestForm.strategy as (typeof STRATEGY_SPECS)[number]['value'];
      const numeric = (value: string): number | null => {
        if (value.trim() === '') return null;
        const parsed = Number(value);
        return Number.isFinite(parsed) ? parsed : null;
      };
      const job = await api.jobs.request(projectId, {
        trigger_type: requestForm.trigger_type as 'manual',
        strategy,
        auto_promote: requestForm.auto_promote,
        base_model_version_id: baseId || null,
        notes: requestForm.notes,
        idempotency_key: requestForm.idempotency_key.trim() || null,
        ...(requiresParam(strategy, 'forgetting_factor')
          ? { forgetting_factor: numeric(requestForm.forgetting_factor) }
          : {}),
        ...(requiresParam(strategy, 'window_size') ? { window_size: numeric(requestForm.window_size) } : {}),
        ...(requiresParam(strategy, 'learning_rate')
          ? { learning_rate: numeric(requestForm.learning_rate) }
          : {}),
      });
      setActiveJob(job);
      toast.push('갱신 작업을 요청했습니다. 이제 후보 학습을 실행하세요.', 'ok');
      jobs.reload();
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
    } finally {
      setJobBusy(false);
    }
  };

  const trainCandidate = async () => {
    if (!activeJob) return;
    setJobBusy(true);
    try {
      const job = await api.jobs.train(activeJob.job_id);
      setActiveJob(job);
      toast.push(
        job.status === 'SUCCEEDED'
          ? `후보 학습 완료 · ${job.candidate_model_id ?? ''}`
          : `작업 상태 ${job.status}`,
        job.status === 'FAILED' ? 'danger' : 'ok',
      );
      jobs.reload();
      models.reload();
      reloadDetail();
      if (job.candidate_model_id) setCandidateId(job.candidate_model_id);
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
    } finally {
      setJobBusy(false);
    }
  };


  /**
   * Executes one strategy against the current base model and records the outcome the server
   * returns. A strategy this build cannot run ends as a FAILED job with its reason — that is
   * the evidence a comparison needs, so nothing is faked or silently replaced here.
   */
  const runStrategy = async (strategy: (typeof STRATEGY_SPECS)[number]['value']) => {
    setStrategyBusy(strategy);
    try {
      const job = await api.jobs.request(projectId, {
        trigger_type: 'manual',
        strategy,
        auto_promote: false,
        base_model_version_id: baseId || null,
        notes: `전략 비교 실행 · ${strategy}`,
        idempotency_key: makeIdempotencyKey(`cmp-${strategy}`),
        ...(requiresParam(strategy, 'forgetting_factor')
          ? { forgetting_factor: Number(requestForm.forgetting_factor) || null }
          : {}),
        ...(requiresParam(strategy, 'window_size') ? { window_size: Number(requestForm.window_size) || null } : {}),
        ...(requiresParam(strategy, 'learning_rate')
          ? { learning_rate: Number(requestForm.learning_rate) || null }
          : {}),
      });
      const trained = await api.jobs.train(job.job_id);
      setActiveJob(trained);
      if (trained.candidate_model_id) setCandidateId(trained.candidate_model_id);
      toast.push(
        `${strategy} · ${trained.status}${trained.error ? ` · ${trained.error.message}` : ''}`,
        trained.status === 'SUCCEEDED' ? 'ok' : 'warn',
      );
      jobs.reload();
      models.reload();
      reloadDetail();
    } catch (cause) {
      const message = isApiError(cause) ? cause.message : errorMessage(cause);
      setStrategyRefusals((current) => ({
        ...current,
        [strategy]: { message, at: new Date().toISOString() },
      }));
      toast.push(message, 'danger');
    } finally {
      setStrategyBusy(null);
    }
  };

  const computeAffected = async () => {
    if (!baseId || !candidateId || !combinations.data) return;
    setImpactBusy(true);
    try {
      const ids = combinations.data.items
        .filter((combination) => combination.exclusion_status === 'included')
        .map((combination) => combination.combination_id)
        .slice(0, 300);
      let combos = 0;
      let cells = 0;
      for (let index = 0; index < ids.length; index += 100) {
        const chunk = ids.slice(index, index + 100);
        const [before, after] = await Promise.all([
          api.models.batchPredict(baseId, { items: chunk.map((id) => ({ combination_id: id })) }),
          api.models.batchPredict(candidateId, { items: chunk.map((id) => ({ combination_id: id })) }),
        ]);
        const beforeById = new Map(before.records.map((record) => [record.combination_id, record.predicted_values]));
        for (const record of after.records) {
          const previous = beforeById.get(record.combination_id);
          if (!previous || !record.combination_id) continue;
          let changed = 0;
          for (const [responseId, value] of Object.entries(record.predicted_values)) {
            const old = previous[responseId];
            if (old !== undefined && Math.abs(old - value) > 1e-9) changed += 1;
          }
          if (changed > 0) {
            combos += 1;
            cells += changed;
          }
        }
      }
      setAffected({ combos, cells, scanned: ids.length });
      toast.push(`${formatInteger(ids.length)}개 배합 중 ${formatInteger(combos)}개 조합의 예측이 바뀝니다.`, 'ok');
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
    } finally {
      setImpactBusy(false);
    }
  };

  const registerMeasurement = async () => {
    if (!newMeasurement.combination_id || !newMeasurement.response_id) {
      toast.push('배합과 응답을 선택하세요.', 'warn');
      return;
    }
    const value = Number(newMeasurement.value);
    if (!Number.isFinite(value)) {
      toast.push('숫자 값을 입력하세요.', 'warn');
      return;
    }
    const repeats = newMeasurement.repeats
      .split(',')
      .map((item) => Number(item.trim()))
      .filter((item) => Number.isFinite(item));
    setMeasurementBusy(true);
    try {
      const created = await api.measurements.create(newMeasurement.combination_id, {
        response_id: newMeasurement.response_id,
        value,
        value_type: 'ACTUAL',
        repeats,
        source_note: newMeasurement.note || '적응 갱신 실측 등록',
      });
      setRegistered((current) => [created, ...current].slice(0, 5));
      toast.push(`실측값을 등록했습니다 · ${formatNumber(value, 4)}`, 'ok');
      setNewMeasurement({ ...newMeasurement, value: '', repeats: '', note: '' });
      reloadDetail();
      combinations.reload();
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
    } finally {
      setMeasurementBusy(false);
    }
  };

  const runAction = async () => {
    if (!actionModal) return;
    if (!reason.trim()) {
      toast.push('사유를 입력하세요.', 'warn');
      return;
    }
    setActionBusy(true);
    try {
      if (actionModal === 'promote' && candidateModel) {
        let model = candidateModel;
        if (model.status === 'CANDIDATE') {
          model = await api.models.validateCandidate(model.model_version_id);
          toast.push('후보 검증(VALIDATED)을 완료했습니다.', 'ok');
        }
        await api.models.promote(model.model_version_id, {
          reason,
          expected_active_model_version_id: activeModel?.model_version_id ?? null,
        });
        toast.push(`${model.version_label} 모델을 운영 모델로 승격했습니다.`, 'ok');
      } else if (actionModal === 'reject' && candidateModel) {
        await api.models.reject(candidateModel.model_version_id, { reason });
        toast.push('후보 모델을 반려했습니다.', 'ok');
      } else if (actionModal === 'rollback') {
        if (!rollbackTarget) {
          toast.push('복원 대상 모델을 선택하세요.', 'warn');
          return;
        }
        const result = await api.models.rollback(projectId, {
          target_model_version_id: rollbackTarget,
          reason,
        });
        toast.push(`활성 모델을 ${result.active_model_version_id}로 복원했습니다.`, 'ok');
      }
      setActionModal(null);
      setReason('');
      models.reload();
      reloadDetail();
      jobs.reload();
      validation.reload();
    } catch (cause) {
      toast.push(isApiError(cause) ? `${cause.message}` : errorMessage(cause), 'danger');
    } finally {
      setActionBusy(false);
    }
  };

  const filteredCombinations = combinations.data
    ? combinations.data.items
        .filter((combination) => {
          const needle = newMeasurement.search.trim().toLowerCase();
          if (!needle) return true;
          if (combination.combination_id.toLowerCase().includes(needle)) return true;
          return Object.values(combination.factor_values).some((value) =>
            String(value).toLowerCase().includes(needle),
          );
        })
        .slice(0, 100)
    : [];

  const timeline = stepTimeline(activeJob);
  const activeModelLabel = activeModel ? `${activeModel.version_label} (${activeModel.status})` : '없음';

  return (
    <div className="screen">
      <PageHead
        eyebrow="U05 · ADAPTIVE UPDATE"
        title="적응 갱신"
        description="신규 실측 등록 → 갱신 실행 → 후보 비교·검증 → 승격/반려/롤백을 한 작업 영역에서 처리합니다."
        actions={
          <>
            <Button onClick={() => onNavigate('history')}>이력·스냅샷</Button>
            <Button tone="primary" onClick={requestUpdate} busy={jobBusy}>
              갱신 요청
            </Button>
          </>
        }
      />

      <section className="stats-grid compact">
        <Stat label="운영 모델" value={activeModel?.version_label ?? '—'} sub={activeModel?.status ?? 'ACTIVE 없음'} tone="ok" />
        <Stat label="후보 모델" value={candidateModel?.version_label ?? '—'} sub={candidateModel?.status ?? '후보 미선택'} tone="info" />
        <Stat label="최근 작업" value={activeJob?.status ?? '—'} sub={activeJob ? formatDateTime(activeJob.requested_at) : '작업 없음'} />
        <Stat label="검증 상태" value={validation.data?.is_valid ? 'VALID' : validation.data ? 'INVALID' : '—'} sub={`오류 ${validation.data?.error_count ?? '—'} · 경고 ${validation.data?.warning_count ?? '—'}`} tone={validation.data?.is_valid ? 'ok' : 'warn'} />
      </section>

      <div className="grid-2">
        <Panel title="갱신 요청" subtitle="작업은 실제 UpdateJob을 만들고 단계 상태는 서버가 기록합니다.">
          <div className="form-grid">
            <Field label="트리거">
              <Select
                value={requestForm.trigger_type}
                onChange={(value) => setRequestForm({ ...requestForm, trigger_type: value })}
                options={[
                  { value: 'manual', label: 'manual' },
                  { value: 'scheduled', label: 'scheduled' },
                  { value: 'data_threshold', label: 'data_threshold' },
                  { value: 'drift_detected', label: 'drift_detected' },
                  { value: 'performance_degradation', label: 'performance_degradation' },
                  { value: 'api', label: 'api' },
                ]}
              />
            </Field>
            <Field label="전략" hint={strategySpec(requestForm.strategy)?.summary}>
              <Select
                value={requestForm.strategy}
                onChange={(value) => setRequestForm({ ...requestForm, strategy: value })}
                options={STRATEGY_SPECS.map((spec) => ({
                  value: spec.value,
                  label: `${spec.value} · ${spec.label}`,
                }))}
              />
            </Field>
            <Field label="기준 모델">
              <Select
                value={baseId}
                onChange={setBaseId}
                options={[
                  { value: '', label: '자동 (운영 모델)' },
                  ...(models.data ?? []).map((model) => ({
                    value: model.model_version_id,
                    label: `${model.version_label} · ${model.status}`,
                  })),
                ]}
              />
            </Field>
            <Field label="메모">
              <TextInput value={requestForm.notes} onChange={(value) => setRequestForm({ ...requestForm, notes: value })} />
            </Field>
            {requiresParam(requestForm.strategy as (typeof STRATEGY_SPECS)[number]['value'], 'forgetting_factor') ? (
              <Field label="forgetting_factor" hint="(0, 1] · 1.0 = 망각 없음">
                <TextInput
                  type="number"
                  min={0.01}
                  max={1}
                  step={0.01}
                  value={requestForm.forgetting_factor}
                  onChange={(value) => setRequestForm({ ...requestForm, forgetting_factor: value })}
                />
              </Field>
            ) : null}
            {requiresParam(requestForm.strategy as (typeof STRATEGY_SPECS)[number]['value'], 'window_size') ? (
              <Field label="window_size" hint="유지할 최근 관측 수 (≥1)">
                <TextInput
                  type="number"
                  min={1}
                  value={requestForm.window_size}
                  onChange={(value) => setRequestForm({ ...requestForm, window_size: value })}
                />
              </Field>
            ) : null}
            {requiresParam(requestForm.strategy as (typeof STRATEGY_SPECS)[number]['value'], 'learning_rate') ? (
              <Field label="learning_rate" hint="경사 기반 전략의 보폭 (>0)">
                <TextInput
                  type="number"
                  min={0.0001}
                  step={0.001}
                  value={requestForm.learning_rate}
                  onChange={(value) => setRequestForm({ ...requestForm, learning_rate: value })}
                />
              </Field>
            ) : null}
          </div>
          <Field label="멱등 키 (idempotency_key)" hint="같은 키로 다시 요청하면 새 작업을 만들지 않습니다(계약상 키 1개 → 작업 1개).">
            <div className="inline-controls">
              <TextInput
                value={requestForm.idempotency_key}
                onChange={(value) => setRequestForm({ ...requestForm, idempotency_key: value })}
              />
              <Button
                size="sm"
                onClick={() => setRequestForm({ ...requestForm, idempotency_key: makeIdempotencyKey() })}
              >
                새 키
              </Button>
            </div>
          </Field>
          <Checkbox
            checked={requestForm.auto_promote}
            onChange={(checked) => setRequestForm({ ...requestForm, auto_promote: checked })}
            label="auto_promote (게이트 통과 시 자동 승격 요청)"
          />
          <p className="muted small">
            auto_promote는 작업 레코드의 요청 값입니다. 실제 승격은 검증·비교 게이트를 통과해야 합니다. 계약이
            값을 받아도 이 빌드가 실행하지 못하는 전략은 조용히 대체하지 않고 작업 실패로 기록됩니다.
          </p>
        </Panel>

        <Panel
          title="작업 상태"
          subtitle={activeJob ? `${activeJob.job_id} · ${activeJob.trigger_type}/${activeJob.strategy}` : '작업을 선택하거나 새로 요청하세요.'}
          actions={
            <Button
              size="sm"
              tone="primary"
              onClick={trainCandidate}
              busy={jobBusy}
              disabled={!activeJob || activeJob.status === 'SUCCEEDED' || activeJob.status === 'FAILED'}
            >
              후보 학습 실행
            </Button>
          }
        >
          {activeJob ? (
            <>
              <div className="job-head">
                <div>
                  <Pill
                    tone={
                      activeJob.status === 'SUCCEEDED'
                        ? 'ok'
                        : activeJob.status === 'RUNNING'
                          ? 'info'
                          : activeJob.status === 'QUEUED'
                            ? 'warn'
                            : 'danger'
                    }
                  >
                    {activeJob.status}
                  </Pill>
                  <span className="muted small"> 진행 {formatNumber(activeJob.progress, 1)}%</span>
                </div>
                <span className="mono small muted">
                  {formatDateTime(activeJob.started_at)} → {formatDateTime(activeJob.finished_at)}
                </span>
              </div>
              <div className="progress" role="progressbar" aria-valuenow={activeJob.progress} aria-valuemin={0} aria-valuemax={100}>
                <span style={{ width: `${Math.min(100, Math.max(0, activeJob.progress))}%` }} />
              </div>
              <ol className="steps">
                {timeline.map((step) => (
                  <li key={step.step} className={`step ${step.status.toLowerCase()}`}>
                    <span className="step-dot" aria-hidden="true" />
                    <div>
                      <p className="step-name">
                        {STEP_LABELS[step.step] ?? step.step}
                        <span className="mono muted small"> {step.step}</span>
                      </p>
                      <p className="muted small">
                        {step.status} · {formatDateTime(step.started_at)} → {formatDateTime(step.finished_at)}
                        {step.message ? ` · ${step.message}` : ''}
                      </p>
                    </div>
                  </li>
                ))}
                {timeline.length === 0 ? <li className="muted small">아직 단계 기록이 없습니다.</li> : null}
              </ol>
              <KeyValue
                items={[
                  { key: '전략', value: `${strategyLabel(activeJob.strategy)} (${activeJob.strategy})` },
                  {
                    key: '멱등 키',
                    value: (
                      <span className="mono small">
                        {activeJob.idempotency_key ?? `작업 기록 없음 · 요청 값 ${requestForm.idempotency_key || '—'}`}
                      </span>
                    ),
                  },
                  ...(requiresParam(activeJob.strategy, 'forgetting_factor')
                    ? [
                        {
                          key: 'forgetting_factor',
                          value:
                            activeJob.forgetting_factor === null || activeJob.forgetting_factor === undefined
                              ? '기록 없음 (엔진 미기록)'
                              : formatNumber(activeJob.forgetting_factor, 4),
                        },
                      ]
                    : []),
                  ...(requiresParam(activeJob.strategy, 'window_size')
                    ? [
                        {
                          key: 'window_size',
                          value:
                            activeJob.window_size === null || activeJob.window_size === undefined
                              ? '기록 없음 (엔진 미기록)'
                              : formatInteger(activeJob.window_size),
                        },
                      ]
                    : []),
                  ...(requiresParam(activeJob.strategy, 'learning_rate')
                    ? [
                        {
                          key: 'learning_rate',
                          value:
                            activeJob.learning_rate === null || activeJob.learning_rate === undefined
                              ? '기록 없음 (엔진 미기록)'
                              : formatNumber(activeJob.learning_rate, 5),
                        },
                      ]
                    : []),
                  { key: '후보 모델', value: <span className="mono small">{activeJob.candidate_model_id ?? '—'}</span> },
                  { key: '스냅샷', value: <span className="mono small">{activeJob.snapshot_id ?? '—'}</span> },
                  { key: '요청자', value: activeJob.requested_by },
                  { key: '메모', value: activeJob.notes || '—' },
                ]}
              />
              {activeJob.error ? (
                <ErrorBox
                  title={`작업 실패 · ${activeJob.error.code}`}
                  message={activeJob.error.message}
                  details={Object.entries(activeJob.error.detail).map(([key, value]) => ({
                    field: key,
                    reason: String(value),
                  }))}
                />
              ) : null}
              {activeJob.status === 'FAILED' ? (
                <div className="notice warn small">
                  <strong>복구 안내</strong> · 실패 사유가 엔진 미지원이면 그 전략은 이 빌드에서 실행할 수
                  없습니다. 같은 멱등 키로 다시 요청하면 이미 있는 작업이 반환되므로, 정말 다시 실행하려면
                  &lsquo;새 키&rsquo;를 발급하세요. 기준선(<code>full_retrain</code>)은 항상 남아 있습니다.
                  진행률·단계는 서버 작업 레코드에서 다시 읽으므로 화면을 닫아도 이어집니다.
                </div>
              ) : null}
              {activeJob.status === 'SUCCEEDED' && activeJob.candidate_model_id ? (
                <p className="muted small">
                  후보 <code>{activeJob.candidate_model_id}</code>가 생성되었습니다. 아래 비교·게이트에서 승격
                  여부를 판단하세요.
                </p>
              ) : null}
            </>
          ) : (
            <Empty title="작업이 없습니다" description="우측 상단의 갱신 요청으로 시작하세요." />
          )}
        </Panel>
      </div>

      <div className="grid-2">
        <Panel title="신규 실측값 등록" subtitle="등록 즉시 ACTUAL 레코드가 생성됩니다. PREDICTED로는 등록되지 않습니다.">
          <div className="form-grid">
            <Field label="배합 검색">
              <TextInput
                value={newMeasurement.search}
                onChange={(value) => setNewMeasurement({ ...newMeasurement, search: value })}
                placeholder="배합 ID 또는 인자 값"
              />
            </Field>
            <Field label="배합">
              <Select
                value={newMeasurement.combination_id}
                onChange={(value) => setNewMeasurement({ ...newMeasurement, combination_id: value })}
                options={[
                  { value: '', label: `배합 선택 (${filteredCombinations.length})` },
                  ...filteredCombinations.map((combination) => ({
                    value: combination.combination_id,
                    label: combination.combination_id.replace('cmb_', ''),
                  })),
                ]}
              />
            </Field>
            <Field label="응답">
              <Select
                value={newMeasurement.response_id}
                onChange={(value) => setNewMeasurement({ ...newMeasurement, response_id: value })}
                options={[
                  { value: '', label: '응답 선택' },
                  ...detail.responses.map((response) => ({
                    value: response.response_id,
                    label: `${response.display_name}${response.unit ? ` (${response.unit})` : ''}`,
                  })),
                ]}
              />
            </Field>
            <Field label="값">
              <TextInput
                type="number"
                value={newMeasurement.value}
                onChange={(value) => setNewMeasurement({ ...newMeasurement, value })}
              />
            </Field>
            <Field label="반복 측정 (쉼표)">
              <TextInput
                value={newMeasurement.repeats}
                onChange={(value) => setNewMeasurement({ ...newMeasurement, repeats: value })}
                placeholder="3.1, 3.2"
              />
            </Field>
            <Field label="메모">
              <TextInput
                value={newMeasurement.note}
                onChange={(value) => setNewMeasurement({ ...newMeasurement, note: value })}
              />
            </Field>
          </div>
          <Button tone="primary" onClick={registerMeasurement} busy={measurementBusy}>
            실측값 등록
          </Button>
          {registered.length > 0 ? (
            <table className="dense">
              <thead>
                <tr>
                  <th>응답</th>
                  <th className="num">값</th>
                  <th>배합</th>
                  <th>시각</th>
                </tr>
              </thead>
              <tbody>
                {registered.map((measurement) => (
                  <tr key={measurement.measurement_id}>
                    <td>{detail.responses.find((response) => response.response_id === measurement.response_id)?.display_name ?? measurement.response_id}</td>
                    <td className="num mono">{formatNumber(measurement.value, 4)}</td>
                    <td className="mono small muted">{measurement.combination_id.replace('cmb_', '')}</td>
                    <td className="small muted">{formatDateTime(measurement.timestamp)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : null}
        </Panel>

        <Panel
          title="후보 vs 운영 모델"
          subtitle="같은 지표로 비교하고 가중치 변화·성능 변화를 확인합니다."
        >
          <div className="form-grid three">
            <Field label="운영 모델">
              <Select
                value={baseId}
                onChange={setBaseId}
                options={(models.data ?? []).map((model) => ({
                  value: model.model_version_id,
                  label: `${model.version_label} · ${model.status}`,
                }))}
              />
            </Field>
            <Field label="후보 모델">
              <Select
                value={candidateId}
                onChange={setCandidateId}
                options={[
                  { value: '', label: '후보 선택' },
                  ...(models.data ?? [])
                    .filter((model) => model.model_version_id !== baseId)
                    .map((model) => ({
                      value: model.model_version_id,
                      label: `${model.version_label} · ${model.status}`,
                    })),
                ]}
              />
            </Field>
            <Field label="비교 지표">
              <Select
                value={metric}
                onChange={(value) => setMetric(value as typeof metric)}
                options={[
                  { value: 'rmse', label: 'RMSE' },
                  { value: 'mae', label: 'MAE' },
                  { value: 'r2', label: 'R²' },
                ]}
              />
            </Field>
          </div>
          {comparison.loading ? (
            <Loading label="모델을 비교하는 중입니다…" />
          ) : comparison.error ? (
            <ErrorBox message={comparison.error} />
          ) : comparison.data ? (
            <table className="dense">
              <thead>
                <tr>
                  <th>모델</th>
                  <th>상태</th>
                  <th className="num">{comparison.data.metric.toUpperCase()}</th>
                  <th className="num">최고 대비</th>
                </tr>
              </thead>
              <tbody>
                {comparison.data.rows.map((row) => (
                  <tr key={row.model_version_id} className={row.model_version_id === comparison.data?.winner_model_id ? 'winner' : ''}>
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
            <p className="muted small">운영·후보 모델을 선택하면 자동으로 비교합니다.</p>
          )}

          {baseModel && candidateModel ? (
            <table className="dense">
              <thead>
                <tr>
                  <th>응답</th>
                  <th className="num">RMSE 운영</th>
                  <th className="num">RMSE 후보</th>
                  <th className="num">ΔRMSE</th>
                  <th className="num">R² 운영</th>
                  <th className="num">R² 후보</th>
                </tr>
              </thead>
              <tbody>
                {detail.responses.map((response) => {
                  const before = baseModel.evaluation_metrics?.response_metrics[response.response_id];
                  const after = candidateModel.evaluation_metrics?.response_metrics[response.response_id];
                  const delta = before && after ? after.rmse - before.rmse : null;
                  return (
                    <tr key={response.response_id}>
                      <td>{response.display_name}</td>
                      <td className="num mono">{formatMetric(before?.rmse ?? null)}</td>
                      <td className="num mono">{formatMetric(after?.rmse ?? null)}</td>
                      <td className={`num mono ${delta !== null && delta > 0 ? 'neg' : delta !== null && delta < 0 ? 'pos' : ''}`}>
                        {delta === null ? '—' : `${delta > 0 ? '+' : ''}${formatMetric(delta)}`}
                      </td>
                      <td className="num mono">{formatMetric(before?.r2 ?? null)}</td>
                      <td className="num mono">{formatMetric(after?.r2 ?? null)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          ) : null}

          <div className="affected-row">
            <Button size="sm" onClick={computeAffected} busy={impactBusy} disabled={!baseId || !candidateId}>
              영향받은 조합 계산
            </Button>
            {affected ? (
              <span className="small">
                {formatInteger(affected.combos)}개 조합 / {formatInteger(affected.cells)}셀 변화 · 스캔{' '}
                {formatInteger(affected.scanned)}개
              </span>
            ) : (
              <span className="muted small">두 모델의 예측 차이를 실제로 계산합니다.</span>
            )}
          </div>
        </Panel>
      </div>

      <Panel
        title="가중치 변화 (Weight Delta)"
        subtitle="후보 − 운영 계수 차이 (절대값 상위)"
      >
        {weightDelta.loading ? (
          <Loading />
        ) : weightDelta.error ? (
          <ErrorBox message={weightDelta.error} />
        ) : weightDelta.data && weightDelta.data.entries.length > 0 ? (
          <>
            <div className="chart-grid">
              <BarChart
                items={[...weightDelta.data.entries]
                  .sort((left, right) => Math.abs(right.delta) - Math.abs(left.delta))
                  .slice(0, 14)
                  .map((entry) => ({
                    label: `${entry.term}${detail.responses.find((response) => response.response_id === entry.response_id) ? ` · ${detail.responses.find((response) => response.response_id === entry.response_id)?.display_name}` : ''}`,
                    value: entry.delta,
                    tone: entry.delta >= 0 ? 'accent' : 'info',
                    hint: `base ${formatNumber(entry.base_coefficient, 5)} → cand ${formatNumber(entry.candidate_coefficient, 5)}`,
                  }))}
                formatValue={(value) => formatNumber(value, 4)}
              />
              <KeyValue
                items={[
                  { key: 'L1 변화', value: formatNumber(weightDelta.data.l1_delta, 4) },
                  { key: 'L2 변화', value: formatNumber(weightDelta.data.l2_delta, 4) },
                  { key: '최대 |Δ|', value: formatNumber(weightDelta.data.max_abs_delta, 4) },
                  { key: '항 수', value: formatInteger(weightDelta.data.entries.length) },
                  { key: '요약', value: weightDelta.data.summary || '—' },
                ]}
              />
            </div>
            <p className="muted small">생성 {formatDateTime(weightDelta.data.generated_at)}</p>
          </>
        ) : (
          <ChartEmpty message="후보와 운영 모델을 선택하면 가중치 변화가 표시됩니다." />
        )}
      </Panel>

      <div className="grid-2">
        <Panel
          title="승격 게이트 체크리스트"
          subtitle="각 항목은 API 레코드에서 계산됩니다. 모두 통과해야 승격을 권고합니다."
          actions={
            <Pill tone={allPass ? 'ok' : 'warn'}>{allPass ? '승격 가능' : '확인 필요'}</Pill>
          }
        >
          <ul className="gate-list">
            {gateItems.map((item) => (
              <li key={item.label} className={item.pass ? 'pass' : 'fail'}>
                <span className="gate-mark" aria-hidden="true">{item.pass ? '✓' : '✕'}</span>
                <div>
                  <p>{item.label}</p>
                  <p className="muted small">{item.detail}</p>
                </div>
              </li>
            ))}
          </ul>
          <div className="gate-actions">
            <Button
              tone="primary"
              disabled={!candidateModel || actionBusy}
              onClick={() => {
                setReason(`게이트 통과 승격 · ${candidateModel?.version_label ?? ''}`);
                setActionModal('promote');
              }}
            >
              승인 (Promote)
            </Button>
            <Button
              tone="danger"
              disabled={!candidateModel || actionBusy}
              onClick={() => {
                setReason('');
                setActionModal('reject');
              }}
            >
              반려 (Reject)
            </Button>
            <Button
              onClick={() => {
                setReason('');
                setRollbackTarget('');
                setActionModal('rollback');
              }}
              disabled={actionBusy}
            >
              롤백 (Rollback)
            </Button>
          </div>
          {candidateModel?.status === 'CANDIDATE' ? (
            <p className="muted small">승인 시 먼저 후보 검증(VALIDATED)을 실행한 뒤 승격합니다.</p>
          ) : null}
          <p className="muted small">
            운영 모델: <code>{activeModelLabel}</code> · 계약상 ARCHIVED → ACTIVE만 롤백으로 허용됩니다.
          </p>
        </Panel>

        <Panel
          title="자동 갱신 정책"
          subtitle="이 브라우저에만 저장되는 작업 기본값입니다. R1.0 API에는 정책 저장 엔드포인트가 없습니다."
        >
          <div className="form-grid">
            <Field label="정책 사용">
              <Checkbox checked={policy.enabled} onChange={(checked) => savePolicy({ ...policy, enabled: checked })} label="enabled" />
            </Field>
            <Field label="트리거">
              <Select
                value={policy.trigger}
                onChange={(value) => savePolicy({ ...policy, trigger: value as AutoUpdatePolicy['trigger'] })}
                options={[
                  { value: 'manual', label: 'manual' },
                  { value: 'data_threshold', label: 'data_threshold' },
                  { value: 'scheduled', label: 'scheduled' },
                  { value: 'performance_degradation', label: 'performance_degradation' },
                ]}
              />
            </Field>
            <Field label="전략">
              <Select
                value={policy.strategy}
                onChange={(value) => savePolicy({ ...policy, strategy: value as AutoUpdatePolicy['strategy'] })}
                options={STRATEGY_SPECS.map((spec) => ({ value: spec.value, label: spec.value }))}
              />
            </Field>
            <Field label="최소 신규 실측 수">
              <TextInput
                type="number"
                value={String(policy.minNewActuals)}
                onChange={(value) => savePolicy({ ...policy, minNewActuals: Number(value) || 0 })}
              />
            </Field>
          </div>
          <Checkbox
            checked={policy.autoPromote}
            onChange={(checked) => savePolicy({ ...policy, autoPromote: checked })}
            label="게이트 통과 시 auto_promote 요청"
          />
          <p className="muted small">
            저장된 정책은 갱신 요청의 기본값으로만 쓰입니다. 서버 스케줄러는 R1.0 범위가 아닙니다. 자동 실행으로
            보이게 하는 애니메이션은 사용하지 않습니다.
          </p>
          <Button
            size="sm"
            onClick={() => {
              setRequestForm((current) => ({
                ...current,
                trigger_type: policy.trigger,
                strategy: policy.strategy,
                auto_promote: policy.autoPromote,
                notes: `정책 적용 (${policy.minNewActuals}건 이상 신규 실측)`,
              }));
              toast.push('정책 값을 갱신 요청 폼에 적용했습니다.', 'info');
            }}
          >
            요청 폼에 적용
          </Button>
          <p className="muted small">
            현재 정책상 실측 {formatInteger(policy.minNewActuals)}건 이상 쌓이면 갱신 후보를 만들도록
            권고합니다. 신규 실측 누계는 개요·워크시트의 ACTUAL 수로 판단하세요.
          </p>
          <p className="muted small">검증 커버리지 {formatRate(validation.data ? validation.data.coverage.actual_measurements / Math.max(1, validation.data.coverage.included_combination_count * validation.data.coverage.response_count) : null)}</p>
        </Panel>
      </div>

      <Panel
        title="전략 비교 (Adaptive 2.0)"
        subtitle="계약의 6개 전략을 이 프로젝트의 실제 UpdateJob 기록으로 비교합니다. 실행하지 않은 전략은 '기록 없음'으로 남고, 실행할 수 없는 전략은 실패 사유가 그대로 표시됩니다."
        flush
      >
        <table className="dense strategy-table">
          <thead>
            <tr>
              <th>전략</th>
              <th>계약</th>
              <th className="num">시도</th>
              <th className="num">성공</th>
              <th className="num">실패</th>
              <th>최근 상태</th>
              <th className="num">최근 소요</th>
              <th>판정</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {summarizeStrategyRuns(jobs.data ?? []).map((summary) => (
              <tr key={summary.strategy} className={summary.proven ? 'active-row' : ''}>
                <td>
                  <div className="strategy-name">
                    <span className="mono small">{summary.strategy}</span>
                    <span className="muted small">{summary.label}</span>
                  </div>
                </td>
                <td className="small muted">{strategySpec(summary.strategy)?.since ?? '—'}</td>
                <td className="num mono">{formatInteger(summary.attempts)}</td>
                <td className="num mono">{formatInteger(summary.succeeded)}</td>
                <td className="num mono">{formatInteger(summary.failed)}</td>
                <td>
                  {summary.lastStatus ? (
                    <Pill
                      tone={
                        summary.lastStatus === 'SUCCEEDED'
                          ? 'ok'
                          : summary.lastStatus === 'FAILED'
                            ? 'danger'
                            : 'info'
                      }
                    >
                      {summary.lastStatus}
                    </Pill>
                  ) : (
                    <span className="muted small">기록 없음</span>
                  )}
                </td>
                <td className="num mono">
                  {summary.lastDurationSeconds === null ? '—' : `${formatNumber(summary.lastDurationSeconds, 2)}s`}
                </td>
                <td className="small" title={summary.lastReason ?? strategyRefusals[summary.strategy]?.message}>
                  {strategyOutcomeNote(summary)}
                  {summary.attempts === 0 && strategyRefusals[summary.strategy] ? (
                    <>
                      <br />
                      <span className="neg">
                        요청 거절 · {strategyRefusals[summary.strategy].message} (
                        {formatDateTime(strategyRefusals[summary.strategy].at)})
                      </span>
                    </>
                  ) : null}
                </td>
                <td>
                  <Button
                    size="sm"
                    onClick={() => runStrategy(summary.strategy)}
                    busy={strategyBusy === summary.strategy}
                    disabled={strategyBusy !== null || jobBusy}
                    title="이 전략으로 갱신 작업을 요청하고 후보 학습까지 실행합니다(자동 승격 없음)."
                  >
                    실행
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="muted small">
          성공/실패는 작업 레코드의 status만 셉니다. 성능 우위 판단은 아래 후보 vs 운영 비교와 Gate A §6.2
          기준(정상 구간 ≤ ×1.005, 드리프트 ≤ ×1.05)으로 합니다. 전략 실행은 후보 모델을 만들 뿐 운영 모델을
          바꾸지 않습니다.
        </p>
      </Panel>

      <Panel title="최근 작업" subtitle="전체 이력은 이력·설정에서 확인합니다." flush>
        {jobs.loading ? (
          <Loading />
        ) : jobs.data && jobs.data.length > 0 ? (
          <table className="dense">
            <thead>
              <tr>
                <th>작업</th>
                <th>트리거</th>
                <th>전략</th>
                <th>상태</th>
                <th className="num">진행</th>
                <th>후보</th>
                <th>요청</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {[...jobs.data]
                .sort((left, right) => right.requested_at.localeCompare(left.requested_at))
                .slice(0, 8)
                .map((job) => (
                  <tr key={job.job_id} className={activeJob?.job_id === job.job_id ? 'selected' : ''}>
                    <td className="mono small">{job.job_id.replace('job_', '').slice(0, 10)}</td>
                    <td className="small">{job.trigger_type}</td>
                    <td className="small">{job.strategy}</td>
                    <td>
                      <Pill tone={job.status === 'SUCCEEDED' ? 'ok' : job.status === 'FAILED' ? 'danger' : 'info'}>
                        {job.status}
                      </Pill>
                    </td>
                    <td className="num mono">{formatNumber(job.progress, 0)}%</td>
                    <td className="mono small muted">{job.candidate_model_id?.slice(-6) ?? '—'}</td>
                    <td className="small muted">{formatDateTime(job.requested_at)}</td>
                    <td>
                      <Button size="sm" onClick={() => setActiveJob(job)}>
                        선택
                      </Button>
                    </td>
                  </tr>
                ))}
            </tbody>
          </table>
        ) : (
          <Empty title="작업 이력이 없습니다" description="갱신을 요청하면 여기에 쌓입니다." />
        )}
      </Panel>

      <Modal
        title={actionModal === 'promote' ? '후보 모델 승격' : actionModal === 'reject' ? '후보 모델 반려' : '모델 롤백'}
        open={actionModal !== null}
        onClose={() => setActionModal(null)}
        width={560}
        footer={
          <>
            <Button onClick={() => setActionModal(null)}>취소</Button>
            <Button
              tone={actionModal === 'reject' ? 'danger' : 'primary'}
              onClick={runAction}
              busy={actionBusy}
            >
              {actionModal === 'promote' ? '승격' : actionModal === 'reject' ? '반려' : '롤백'}
            </Button>
          </>
        }
      >
        {actionModal === 'rollback' ? (
          <Field label="복원 대상 (ARCHIVED)">
            <Select
              value={rollbackTarget}
              onChange={setRollbackTarget}
              options={[
                { value: '', label: '모델 선택' },
                ...(models.data ?? [])
                  .filter((model) => model.status === 'ARCHIVED')
                  .map((model) => ({
                    value: model.model_version_id,
                    label: `${model.version_label} · ${formatDateTime(model.trained_at)}`,
                  })),
              ]}
            />
          </Field>
        ) : (
          <p className="muted small">
            대상: <code>{candidateModel?.version_label ?? '—'}</code> · 현재 운영:{' '}
            <code>{activeModel?.version_label ?? '없음'}</code>
          </p>
        )}
        <Field label="사유 (필수)">
          <TextInput value={reason} onChange={setReason} placeholder="승격/반려/롤백 사유" />
        </Field>
        {actionModal === 'promote' ? (
          <p className="muted small">
            gate 항목 {gateItems.filter((item) => item.pass).length}/{gateItems.length} 통과. 통과하지 못한
            항목이 있어도 사유를 남기면 진행됩니다(force는 사용하지 않음).
          </p>
        ) : null}
      </Modal>
    </div>
  );
}

function _checked(model: ModelVersionFull | null): string {
  return model?.model_version_id ?? '';
}
