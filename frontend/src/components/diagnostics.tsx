import type { EvaluationMetrics } from '../api/types';
import type { ModelVersionFull } from '../api/wire';
import { formatInteger, formatNumber, formatRate } from '../lib/format';
import {
  coverageVerdict,
  normalizeDiagnostics,
  optionalMetrics,
  type IntervalPoint,
} from '../lib/diagnostics';
import { Empty, Panel, Pill, KeyValue } from './ui';

/**
 * Numerical evidence as the engine reported it.
 *
 * R1.1 makes VIF, residuals, outliers, intervals and constraint handling visible on the wire
 * (Gate A §4 b/c). Those fields are optional and free-form: when the engine returns nothing
 * the screen has to say "미제공", never draw an empty-looking chart that reads as zero.
 */

export function DiagnosticsPanel({
  model,
  title = '수치 진단 (VIF · 조건수 · 잔차 · 이상치)',
  subtitle = '엔진이 training_diagnostics로 반환한 값을 그대로 표시합니다. 화면에서 다시 계산하지 않습니다.',
}: {
  model: ModelVersionFull | null | undefined;
  title?: string;
  subtitle?: string;
}) {
  const diagnostics = normalizeDiagnostics(model?.training_diagnostics);
  if (!model) {
    return (
      <Panel title={title} subtitle={subtitle}>
        <Empty title="모델을 선택하세요" description="선택한 모델의 진단만 표시합니다." />
      </Panel>
    );
  }
  if (!diagnostics.provided) {
    return (
      <Panel title={title} subtitle={subtitle}>
        <p className="notice warn small">
          이 모델에는 <code>training_diagnostics</code>가 없습니다(엔진 미제공). VIF·조건수·잔차·이상치는
          표시하지 않으며, 값을 0으로 채우거나 추정하지 않습니다.
        </p>
      </Panel>
    );
  }

  return (
    <Panel title={title} subtitle={subtitle}>
      <KeyValue
        items={[
          {
            key: '조건수',
            value: diagnostics.conditionNumber === null ? '미제공' : formatNumber(diagnostics.conditionNumber, 3),
          },
          {
            key: 'VIF 최대',
            value: diagnostics.vifMax === null ? '미제공' : formatNumber(diagnostics.vifMax, 2),
          },
          {
            key: '이상치 후보',
            value: diagnostics.outlierCount === null ? '미제공' : formatInteger(diagnostics.outlierCount),
          },
          {
            key: '엔진 경고',
            value: diagnostics.warnings.length === 0 ? '없음' : `${formatInteger(diagnostics.warnings.length)}건`,
          },
        ]}
      />

      <h3 className="panel-subhead">분산팽창계수 (VIF)</h3>
      {diagnostics.vif.length === 0 ? (
        <p className="muted small">VIF가 제공되지 않았습니다.</p>
      ) : (
        <table className="dense" aria-label="VIF 표">
          <thead>
            <tr>
              <th>항</th>
              <th className="num">VIF</th>
              <th>참고 기준</th>
            </tr>
          </thead>
          <tbody>
            {diagnostics.vif.map((entry) => (
              <tr key={entry.term}>
                <td className="mono">{entry.term}</td>
                <td className="num mono">{formatNumber(entry.value, 2)}</td>
                <td>
                  <Pill tone={entry.level === 'high' ? 'danger' : entry.level === 'watch' ? 'warn' : 'ok'}>
                    {entry.level === 'high' ? '높음 (>10)' : entry.level === 'watch' ? '주의 (5~10)' : '안정 (≤5)'}
                  </Pill>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p className="muted small">
        5·10은 관례적 참고 기준입니다. 엔진 판정이 아니며, 최종 판단은 리뷰어가 합니다.
      </p>

      <h3 className="panel-subhead">잔차 요약</h3>
      {diagnostics.residuals ? (
        <div className="metrics-row small">
          <span>n {diagnostics.residuals.count === null ? '—' : formatInteger(diagnostics.residuals.count)}</span>
          <span>평균 {formatNumber(diagnostics.residuals.mean, 4)}</span>
          <span>표준편차 {formatNumber(diagnostics.residuals.std, 4)}</span>
          <span>최대 |잔차| {formatNumber(diagnostics.residuals.maxAbs, 4)}</span>
        </div>
      ) : (
        <p className="muted small">잔차 요약이 제공되지 않았습니다.</p>
      )}

      <h3 className="panel-subhead">이상치 후보</h3>
      {diagnostics.outliers.length === 0 ? (
        <p className="muted small">이상치 목록이 없습니다(미제공 또는 없음).</p>
      ) : (
        <ul className="issue-list">
          {diagnostics.outliers.slice(0, 12).map((entry) => (
            <li key={entry.id}>
              <span className="mono small">{entry.id}</span>
              {entry.detail ? <span className="muted small">{entry.detail}</span> : null}
            </li>
          ))}
          {diagnostics.outliers.length > 12 ? (
            <li className="muted small">외 {formatInteger(diagnostics.outliers.length - 12)}건</li>
          ) : null}
        </ul>
      )}

      {diagnostics.warnings.length > 0 ? (
        <>
          <h3 className="panel-subhead">엔진 경고</h3>
          <ul className="issue-list">
            {diagnostics.warnings.map((warning, index) => (
              <li key={`${warning}-${index}`}>
                <Pill tone="warn">warn</Pill>
                <span>{warning}</span>
              </li>
            ))}
          </ul>
        </>
      ) : null}

      {diagnostics.extra.length > 0 ? (
        <>
          <h3 className="panel-subhead">기타 진단 키</h3>
          <table className="dense">
            <thead>
              <tr>
                <th>키</th>
                <th>값</th>
              </tr>
            </thead>
            <tbody>
              {diagnostics.extra.map((entry) => (
                <tr key={entry.key}>
                  <td className="mono small">{entry.key}</td>
                  <td className="mono small muted">{entry.value}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      ) : null}
    </Panel>
  );
}

export function IntervalLegend({ level }: { level?: number | null }) {
  return (
    <p className="muted small interval-legend">
      <strong>PI</strong> = 새 관측값의 예측구간 · <strong>CI</strong> = 평균응답의 신뢰구간. 두 구간은 서로
      환산하지 않으며, 엔진이 같은 명목 수준
      {level ? `(${formatRate(level, 0)})` : ''}으로 산출합니다. 값이 비어 있으면 미산출입니다.
    </p>
  );
}

export function UncertaintyTable({
  points,
  unit,
  responseName,
  limit = 50,
}: {
  points: IntervalPoint[];
  unit?: string | null;
  responseName: string;
  limit?: number;
}) {
  if (points.length === 0) {
    return <Empty title="구간 데이터가 없습니다" description="모델을 선택하고 구간 예측을 실행하세요." />;
  }
  const withIntervals = points.filter((point) => point.prediction !== null || point.confidence !== null);
  const withPi = points.filter((point) => point.prediction !== null);
  const violations = points.filter((point) => point.violations.length > 0);
  const outsidePi = points.filter(
    (point) =>
      point.prediction !== null &&
      point.point !== null &&
      (point.point < point.prediction[0] || point.point > point.prediction[1]),
  );

  return (
    <>
      <div className="metrics-row small">
        <span>예측 {formatInteger(points.length)}</span>
        <span>구간 포함 {formatInteger(withIntervals.length)}</span>
        <span className={withPi.length === 0 ? 'muted' : ''}>PI {formatInteger(withPi.length)}</span>
        <span className={violations.length > 0 ? 'neg' : 'muted'}>제약 위반 {formatInteger(violations.length)}</span>
        <span className={outsidePi.length > 0 ? 'neg' : 'muted'}>PI 밖 점예측 {formatInteger(outsidePi.length)}</span>
        {unit ? <span className="muted">단위 {unit}</span> : null}
      </div>
      {withPi.length === 0 ? (
        <p className="notice warn small">
          이 엔진 응답에는 예측구간(PI)이 없습니다. 구간 미산출 상태를 그대로 표시하며, 신뢰구간만으로 PI를
          대신하지 않습니다.
        </p>
      ) : null}
      <table className="dense uncertainty-table" aria-label={`${responseName} 예측구간 표`}>
        <thead>
          <tr>
            <th>배합</th>
            <th className="num">예측</th>
            <th className="num">CI 하한 (평균응답)</th>
            <th className="num">CI 상한</th>
            <th className="num">PI 하한 (새 관측)</th>
            <th className="num">PI 상한</th>
            <th>제약</th>
          </tr>
        </thead>
        <tbody>
          {points.slice(0, limit).map((point) => (
            <tr key={point.predictionId}>
              <td className="mono small muted">{(point.combinationId ?? point.predictionId).replace('cmb_', '').slice(0, 12)}</td>
              <td className="num mono">{formatNumber(point.point, 4)}</td>
              <td className="num mono">{formatNumber(point.confidence?.[0] ?? null, 4)}</td>
              <td className="num mono">{formatNumber(point.confidence?.[1] ?? null, 4)}</td>
              <td className="num mono">{formatNumber(point.prediction?.[0] ?? null, 4)}</td>
              <td className="num mono">{formatNumber(point.prediction?.[1] ?? null, 4)}</td>
              <td>
                {point.violations.length > 0 ? (
                  <Pill tone="danger" title={point.violations.join('\n')}>
                    위반 {point.violations.length}
                  </Pill>
                ) : point.constraintApplied ? (
                  <Pill tone="info" title={`적용된 제약 처리: ${point.constraintApplied}`}>
                    {point.constraintApplied}
                  </Pill>
                ) : (
                  <span className="muted">—</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {points.length > limit ? (
        <p className="muted small">
          상위 {formatInteger(limit)}건만 표시합니다. 전체는 아래 보고서 내보내기로 받으세요.
        </p>
      ) : null}
    </>
  );
}

export function OptionalMetricStrip({ metrics }: { metrics: EvaluationMetrics | null | undefined }) {
  const fields = optionalMetrics(metrics);
  const coverage = coverageVerdict(metrics?.interval_coverage ?? null);
  return (
    <div className="optional-metrics">
      {fields.map((field) => (
        <div key={field.key} className="optional-metric" title={field.hint}>
          <span className="stat-label">{field.label}</span>
          <span className={field.value === null ? 'muted mono' : 'mono'}>
            {field.value === null
              ? '미제공'
              : field.kind === 'rate'
                ? formatRate(field.value, 2)
                : formatNumber(field.value, 4)}
          </span>
        </div>
      ))}
      <div className={`optional-metric verdict ${coverage.state}`}>
        <span className="stat-label">구간 유효성</span>
        <span>
          <Pill tone={coverage.state === 'valid' ? 'ok' : coverage.state === 'unverified' ? 'warn' : 'muted'}>
            {coverage.label}
          </Pill>
        </span>
      </div>
      <p className="muted small optional-metric-note">{coverage.detail}</p>
    </div>
  );
}
