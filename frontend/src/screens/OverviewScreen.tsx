import { useMemo } from 'react';
import { api } from '../api/client';
import { loadCombinations, loadJobs, loadMeasurements, loadModels } from '../api/loaders';
import { useData, useProject } from '../app/ProjectContext';
import type { SectionKey } from '../app/nav';
import { ChartEmpty } from '../components/charts';
import {
  Button,
  Empty,
  ErrorBox,
  KeyValue,
  Loading,
  PageHead,
  Panel,
  Pill,
  ProvenanceBadge,
  Stat,
} from '../components/ui';
import { formatDateTime, formatInteger, formatMetric, formatRate, mean, ratio } from '../lib/format';
import type { ModelVersionFull } from '../api/wire';

export function OverviewScreen({ onNavigate }: { onNavigate: (section: SectionKey) => void }) {
  const { project, detail, detailLoading, error, reloadProjects } = useProject();
  const projectId = project?.project_id ?? '';

  const data = useData(
    async () => {
      const [combinations, measurements, models, validation, jobs] = await Promise.all([
        loadCombinations(api, projectId),
        loadMeasurements(api, projectId),
        loadModels(api, projectId),
        api.datasets.validate(projectId),
        loadJobs(api, projectId),
      ]);
      return { combinations, measurements, models, validation, jobs };
    },
    [projectId],
  );

  const derived = useMemo(() => {
    if (!data.data || !detail) return null;
    const { combinations, measurements, models, validation, jobs } = data.data;
    const includedIds = new Set(
      combinations.items
        .filter((combination) => combination.exclusion_status === 'included')
        .map((combination) => combination.combination_id),
    );
    const responseCount = detail.responses.length;
    const denominator = includedIds.size * responseCount;

    const actualCellKeys = new Set<string>();
    const predictedCellKeys = new Set<string>();
    const actualCombos = new Set<string>();
    const touchedCombos = new Set<string>();
    let latestMeasurement: string | null = null;
    for (const measurement of measurements.items) {
      if (!includedIds.has(measurement.combination_id)) continue;
      const key = `${measurement.combination_id}::${measurement.response_id}`;
      if (measurement.value_type === 'ACTUAL') {
        touchedCombos.add(measurement.combination_id);
        actualCombos.add(measurement.combination_id);
        actualCellKeys.add(key);
      } else if (measurement.value_type === 'PREDICTED') {
        touchedCombos.add(measurement.combination_id);
        predictedCellKeys.add(key);
      }
      if (!latestMeasurement || measurement.timestamp > latestMeasurement) {
        latestMeasurement = measurement.timestamp;
      }
    }
    // A cell counts once: ACTUAL wins over PREDICTED, and every remaining cell of an
    // included combination is a cell with no value at all.
    let actualCells = 0;
    let predictedCells = 0;
    for (const combinationId of includedIds) {
      for (const response of detail.responses) {
        const key = `${combinationId}::${response.response_id}`;
        if (actualCellKeys.has(key)) actualCells += 1;
        else if (predictedCellKeys.has(key)) predictedCells += 1;
      }
    }
    const missingCells = Math.max(0, denominator - actualCells - predictedCells);
    const missingCombos = includedIds.size - actualCombos.size;
    const activeModel: ModelVersionFull | undefined =
      models.find((model) => model.model_version_id === detail.active_model_version_id) ??
      models.find((model) => model.status === 'ACTIVE');
    const latestJob = [...jobs].sort((left, right) =>
      right.requested_at.localeCompare(left.requested_at),
    )[0];
    const latestModel = [...models]
      .filter((model) => model.trained_at)
      .sort((left, right) => String(right.trained_at).localeCompare(String(left.trained_at)))[0];
    const maeValues = activeModel?.evaluation_metrics
      ? Object.values(activeModel.evaluation_metrics.response_metrics)
          .map((metric) => metric.mae)
          .filter((value): value is number => value !== null && value !== undefined)
      : [];
    return {
      includedCount: includedIds.size,
      excludedCount: combinations.items.length - includedIds.size,
      responseCount,
      actualCells,
      predictedCells,
      missingCells,
      denominator,
      actualCombos: actualCombos.size,
      missingCombos,
      touchedCombos: touchedCombos.size,
      latestMeasurement,
      activeModel,
      latestModel,
      latestJob,
      mae: mean(maeValues),
      validation,
      totalCombinations: combinations.total,
      truncated: combinations.truncated || measurements.truncated,
    };
  }, [data.data, detail]);

  if (!project) {
    return (
      <Empty
        title="프로젝트가 없습니다"
        description="Adaptive Update 또는 이력·설정에서 새 프로젝트를 만들면 Workbench가 채워집니다."
        action={<Button tone="primary" onClick={() => onNavigate('history')}>프로젝트 만들기</Button>}
      />
    );
  }
  if (data.loading || detailLoading) {
    return <Loading label="프로젝트 현황을 계산하는 중입니다…" />;
  }
  if (data.error) {
    return <ErrorBox message={data.error} action={<Button onClick={data.reload}>다시 시도</Button>} />;
  }
  if (!derived || !detail) {
    return <ErrorBox message={error ?? '프로젝트 데이터를 불러오지 못했습니다.'} />;
  }

  const { activeModel, validation } = derived;
  const metricOutputs = activeModel?.evaluation_metrics
    ? Object.entries(activeModel.evaluation_metrics.response_metrics).slice(0, 7)
    : [];

  return (
    <div className="screen">
      <PageHead
        eyebrow="U01 · OVERVIEW DASHBOARD"
        title={project.name}
        description={project.description || '프로젝트 설명이 없습니다.'}
        actions={
          <>
            <Button onClick={() => onNavigate('worksheet')}>워크시트 열기</Button>
            <Button tone="primary" onClick={() => onNavigate('model')}>
              모델 학습
            </Button>
          </>
        }
      />

      {derived.truncated ? (
        <div className="notice warn small">
          배합 또는 측정이 로딩 상한을 넘었습니다. 아래 수치는 로드된 범위 기준입니다.
        </div>
      ) : null}

      <section className="stats-grid" aria-label="핵심 지표">
        <Stat
          label="전체 조합"
          value={formatInteger(derived.totalCombinations)}
          sub={`사용 ${formatInteger(derived.includedCount)} · 제외 ${formatInteger(derived.excludedCount)}`}
        />
        <Stat
          label="실측 확보 조합"
          value={formatInteger(derived.actualCombos)}
          sub={`사용 ${formatInteger(derived.includedCount)}개 배합 중`}
          tone="ok"
          hint="ACTUAL 측정이 하나 이상 있는 사용 배합 수입니다."
        />
        <Stat
          label="미측정 조합"
          value={formatInteger(derived.missingCombos)}
          sub={`값이 있는 배합 ${formatInteger(derived.touchedCombos)} · 반응 ${derived.responseCount}종`}
          tone={derived.missingCombos > 0 ? 'warn' : 'default'}
          hint="사용 배합 중 ACTUAL 측정이 하나도 없는 배합 수입니다."
        />
        <Stat
          label="실측 데이터 확보율"
          value={formatRate(ratio(derived.actualCells, derived.denominator))}
          sub={`ACTUAL 셀 ${formatInteger(derived.actualCells)} / ${formatInteger(derived.denominator)}`}
          tone="ok"
          hint="사용 배합 × 반응 수를 분모로 한 실측 셀 비율입니다. 예측값은 포함하지 않습니다."
        />
        <Stat
          label="예측 데이터 확보율"
          value={formatRate(ratio(derived.predictedCells, derived.denominator))}
          sub={`PREDICTED 셀 ${formatInteger(derived.predictedCells)} / ${formatInteger(derived.denominator)}`}
          tone="info"
          hint="실측 확보율과 별개입니다. PREDICTED는 학습 입력이 되지 않습니다."
        />
        <Stat
          label="미입력 셀"
          value={formatInteger(derived.missingCells)}
          sub="ACTUAL·PREDICTED 모두 없음"
          tone={derived.missingCells > 0 ? 'warn' : 'default'}
        />
      </section>

      <div className="grid-2">
        <Panel
          title="운영 모델"
          subtitle="현재 ACTIVE로 승격된 모델과 검증 지표"
          actions={
            <Pill tone={activeModel ? 'ok' : 'warn'}>
              {activeModel ? activeModel.status : 'NO ACTIVE MODEL'}
            </Pill>
          }
        >
          {activeModel ? (
            <>
              <div className="model-head">
                <div>
                  <p className="model-version mono">{activeModel.version_label}</p>
                  <p className="mono muted small">{activeModel.model_version_id}</p>
                </div>
                <div className="model-flags">
                  <Pill tone="accent">{activeModel.algorithm}</Pill>
                  <Pill>
                    {activeModel.preprocessing_config.polynomial_degree}차항
                  </Pill>
                  <Pill>
                    교호작용 {activeModel.preprocessing_config.include_interactions ? '사용' : '미사용'}
                  </Pill>
                </div>
              </div>
              <div className="metrics-row">
                <div>
                  <p className="stat-label">MAE (응답 평균)</p>
                  <p className="metric-value">{formatMetric(derived.mae)}</p>
                </div>
                <div>
                  <p className="stat-label">RMSE (macro)</p>
                  <p className="metric-value">
                    {formatMetric(activeModel.evaluation_metrics?.rmse_macro ?? null)}
                  </p>
                </div>
                <div>
                  <p className="stat-label">R² (macro)</p>
                  <p className="metric-value">
                    {formatMetric(activeModel.evaluation_metrics?.r2_macro ?? null)}
                  </p>
                </div>
              </div>
              {metricOutputs.length > 0 ? (
                <table className="dense">
                  <thead>
                    <tr>
                      <th>응답</th>
                      <th className="num">RMSE</th>
                      <th className="num">MAE</th>
                      <th className="num">R²</th>
                      <th className="num">n train / test</th>
                    </tr>
                  </thead>
                  <tbody>
                    {metricOutputs.map(([responseId, metric]) => {
                      const response = detail.responses.find((item) => item.response_id === responseId);
                      return (
                        <tr key={responseId}>
                          <td>{response?.display_name ?? responseId}</td>
                          <td className="num mono">{formatMetric(metric.rmse)}</td>
                          <td className="num mono">{formatMetric(metric.mae)}</td>
                          <td className="num mono">{formatMetric(metric.r2)}</td>
                          <td className="num mono">
                            {metric.n_train} / {metric.n_test}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              ) : (
                <p className="muted small">평가 지표가 아직 없습니다. 모델 스튜디오에서 평가를 실행하세요.</p>
              )}
            </>
          ) : (
            <Empty
              title="운영 모델이 없습니다"
              description="모델 스튜디오에서 최초 회귀모델을 학습하고 적응 갱신에서 승격하세요."
              action={<Button onClick={() => onNavigate('model')}>모델 스튜디오로</Button>}
            />
          )}
        </Panel>

        <Panel
          title="데이터·모델 최근 활동"
          subtitle="측정 입력과 학습 시각은 API 레코드 기준입니다."
        >
          <KeyValue
            items={[
              { key: '최근 데이터 업데이트', value: formatDateTime(derived.latestMeasurement) },
              {
                key: '최근 모델 학습',
                value: derived.latestModel
                  ? `${derived.latestModel.version_label} · ${formatDateTime(derived.latestModel.trained_at)}`
                  : '—',
              },
              {
                key: '최근 갱신 작업',
                value: derived.latestJob
                  ? `${derived.latestJob.status} · ${derived.latestJob.trigger_type} · ${formatDateTime(
                      derived.latestJob.finished_at ?? derived.latestJob.requested_at,
                    )}${derived.latestJob.error ? ` · 실패 ${derived.latestJob.error.code}` : ''}`
                  : '작업 이력 없음',
              },
              { key: '프로젝트 갱신', value: formatDateTime(detail.project.updated_at) },
              { key: '스냅샷 버전', value: `${detail.project.schema_version} / ${detail.project.contract_version}` },
              { key: '응답 수', value: `${derived.responseCount}종` },
            ]}
          />
          <div className="divider" />
          <div className="validation-head">
            <h3 className="panel-subhead">검증 상태</h3>
            <Pill tone={validation.is_valid ? 'ok' : 'danger'}>
              {validation.is_valid ? 'VALID' : 'INVALID'}
            </Pill>
          </div>
          <p className="muted small">
            오류 {validation.error_count} · 경고 {validation.warning_count} · 정보{' '}
            {validation.info_count} · 확인 {formatDateTime(validation.checked_at)}
          </p>
          {validation.issues.length > 0 ? (
            <ul className="issue-list">
              {validation.issues.slice(0, 6).map((issue, index) => (
                <li key={`${issue.code}-${index}`}>
                  <Pill
                    tone={issue.severity === 'error' ? 'danger' : issue.severity === 'warning' ? 'warn' : 'info'}
                  >
                    {issue.severity}
                  </Pill>
                  <span>{issue.message}</span>
                  {issue.combination_id ? (
                    <span className="mono muted small">{issue.combination_id.slice(0, 12)}…</span>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted small">검증 이슈가 없습니다.</p>
          )}
          <div className="panel-foot-actions">
            <Button size="sm" onClick={() => onNavigate('worksheet')}>
              데이터 검증 상세
            </Button>
            <Button size="sm" onClick={() => onNavigate('history')}>
              스냅샷 이력
            </Button>
          </div>
        </Panel>
      </div>

      <div className="grid-2">
        <Panel title="인자" subtitle="설계 인자와 수준" flush>
          <table className="dense">
            <thead>
              <tr>
                <th>인자</th>
                <th>유형</th>
                <th>수준 / 범위</th>
                <th>단위</th>
              </tr>
            </thead>
            <tbody>
              {detail.factors.map((factor) => (
                <tr key={factor.factor_id}>
                  <td>
                    <span>{factor.display_name}</span>
                    <span className="mono muted small block">{factor.name}</span>
                  </td>
                  <td>
                    <Pill tone={factor.factor_type === 'categorical' ? 'info' : 'muted'}>
                      {factor.factor_type === 'categorical' ? '범주형' : '연속형'}
                    </Pill>
                  </td>
                  <td className="small">
                    {factor.factor_type === 'categorical'
                      ? factor.levels.map((level) => level.label).join(' · ')
                      : factor.discrete_values.length > 0
                        ? factor.discrete_values.join(' · ')
                        : `${factor.range?.min} – ${factor.range?.max} (step ${factor.range?.step ?? '—'})`}
                  </td>
                  <td className="muted">{factor.unit ?? '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
        <Panel title="응답" subtitle="제약과 목표값" flush>
          <table className="dense">
            <thead>
              <tr>
                <th>응답</th>
                <th>제약</th>
                <th>범위 / 목표</th>
                <th>단위</th>
              </tr>
            </thead>
            <tbody>
              {detail.responses.map((response) => (
                <tr key={response.response_id}>
                  <td>
                    <span>{response.display_name}</span>
                    <span className="mono muted small block">{response.name}</span>
                  </td>
                  <td>
                    <Pill tone="muted">{response.constraint_type}</Pill>
                  </td>
                  <td className="small mono">
                    {response.min_value !== null || response.max_value !== null
                      ? `${response.min_value ?? '−∞'} ~ ${response.max_value ?? '∞'}`
                      : response.target_value !== null
                        ? `목표 ${response.target_value}`
                        : '—'}
                  </td>
                  <td className="muted">{response.unit ?? '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
      </div>

      <Panel title="데이터 출처 구분" subtitle="실측과 예측을 색·문자·기호로 동시에 구분합니다.">
        <div className="provenance-legend">
          <div>
            <ProvenanceBadge state="ACTUAL" />
            <p className="muted small">공정·시험에서 측정한 값. 학습 입력으로 사용됩니다.</p>
          </div>
          <div>
            <ProvenanceBadge state="PREDICTED" />
            <p className="muted small">모델이 계산한 값. 학습 입력이 될 수 없고 ACTUAL로 승격되지 않습니다.</p>
          </div>
          <div>
            <ProvenanceBadge state="MISSING" />
            <p className="muted small">값이 아직 없음. 예측을 생성하거나 실측을 등록해야 합니다.</p>
          </div>
        </div>
        {metricOutputs.length === 0 ? <ChartEmpty height={80} message="차트는 모델 학습 후 표시됩니다." /> : null}
      </Panel>

      <div className="next-actions">
        <Button size="sm" onClick={() => reloadProjects()}>
          프로젝트 목록 새로고침
        </Button>
        <span className="muted small">계약 R1.0 · API 실시간 조회</span>
      </div>
    </div>
  );
}
