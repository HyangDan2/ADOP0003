/**
 * Offline report bundles (JSON / CSV / HTML download).
 *
 * Every number in a report is copied from an API response or from a diagnostics object the
 * engine returned — this module formats, it does not compute models. The HTML is fully
 * self-contained (inline CSS, no fonts, no scripts, no remote images) so it opens inside a
 * closed network with no outbound request at all.
 */

import type { EvaluationMetrics, ResponseEntity } from '../api/types';
import type { ModelCoefficients, PredictionRecord } from '../api/wire';
import type { ModelVersionFull } from '../api/wire';
import { escapeCsv, toCsv } from './delimited';
import { intervalPoints, normalizeDiagnostics, optionalMetrics } from './diagnostics';
import { formatDateTime, formatMetric } from './format';
import { strategyLabel } from './strategies';

export type ReportFormat = 'json' | 'csv' | 'html';

export type ReportCell = string | number | null;

export interface ReportSection {
  title: string;
  headers: string[];
  rows: ReportCell[][];
  note?: string;
}

export interface ReportBundle {
  kind: string;
  title: string;
  subject_id: string | null;
  generated_at: string;
  meta: Array<{ key: string; value: string }>;
  sections: ReportSection[];
}

export interface RenderedReport {
  content: string;
  filename: string;
  mime: string;
  format: ReportFormat;
}

const MIME: Record<ReportFormat, string> = {
  json: 'application/json;charset=utf-8',
  csv: 'text/csv;charset=utf-8',
  html: 'text/html;charset=utf-8',
};

export function reportFilename(bundle: ReportBundle, format: ReportFormat): string {
  const stamp = bundle.generated_at.replace(/[:.]/g, '-').slice(0, 19);
  const subject = (bundle.subject_id ?? 'report').replace(/[^A-Za-z0-9_-]+/g, '_');
  return `${bundle.kind}_${subject}_${stamp}.${format}`;
}

export function renderReport(bundle: ReportBundle, format: ReportFormat): RenderedReport {
  return {
    content:
      format === 'json'
        ? JSON.stringify(bundle, null, 2)
        : format === 'csv'
          ? reportToCsv(bundle)
          : reportToHtml(bundle),
    filename: reportFilename(bundle, format),
    mime: MIME[format],
    format,
  };
}

/** CSV keeps the section title in its own header row so one file can hold several tables. */
export function reportToCsv(bundle: ReportBundle): string {
  const blocks: string[] = [];
  blocks.push(toCsv(['report', 'value'], [[bundle.kind, bundle.title]]));
  if (bundle.meta.length > 0) {
    blocks.push(toCsv(['field', 'value'], bundle.meta.map((item) => [item.key, item.value])));
  }
  for (const section of bundle.sections) {
    blocks.push(`# ${escapeCsv(section.title)}`);
    blocks.push(toCsv(section.headers, section.rows));
  }
  return blocks.join('\r\n');
}

export function escapeHtml(value: ReportCell): string {
  if (value === null || value === undefined) return '';
  return String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

export function reportToHtml(bundle: ReportBundle): string {
  const metaRows = bundle.meta
    .map((item) => `<tr><th>${escapeHtml(item.key)}</th><td>${escapeHtml(item.value)}</td></tr>`)
    .join('\n');
  const sections = bundle.sections
    .map((section) => {
      const header = section.headers.map((cell) => `<th>${escapeHtml(cell)}</th>`).join('');
      const body = section.rows
        .map(
          (row) =>
            `<tr>${row.map((cell) => `<td>${escapeHtml(cell)}</td>`).join('')}</tr>`,
        )
        .join('\n');
      const note = section.note ? `<p class="note">${escapeHtml(section.note)}</p>` : '';
      return `<section><h2>${escapeHtml(section.title)}</h2>${note}<table><thead><tr>${header}</tr></thead><tbody>${body}</tbody></table></section>`;
    })
    .join('\n');

  return `<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>${escapeHtml(bundle.title)}</title>
<style>
  :root { color-scheme: light dark; }
  body { font-family: system-ui, -apple-system, "Malgun Gothic", sans-serif; margin: 24px; color: #1b1d21; background: #fff; }
  h1 { font-size: 20px; margin: 0 0 4px; }
  h2 { font-size: 14px; margin: 20px 0 6px; }
  p.meta { color: #5b6167; font-size: 12px; margin: 0 0 16px; }
  p.note { color: #5b6167; font-size: 11px; margin: 0 0 6px; }
  table { border-collapse: collapse; font-size: 12px; margin-bottom: 8px; }
  th, td { border: 1px solid #d7dade; padding: 3px 7px; text-align: left; }
  thead th { background: #f1f3f5; }
  td { font-variant-numeric: tabular-nums; }
  footer { margin-top: 24px; color: #5b6167; font-size: 11px; }
  @media (prefers-color-scheme: dark) {
    body { background: #16181b; color: #e8eaed; }
    th, td { border-color: #33373d; }
    thead th { background: #22262b; }
    p.meta, p.note, footer { color: #9aa1a9; }
  }
</style>
</head>
<body>
<h1>${escapeHtml(bundle.title)}</h1>
<p class="meta">${escapeHtml(bundle.kind)}${bundle.subject_id ? ` · ${escapeHtml(bundle.subject_id)}` : ''} · 생성 ${escapeHtml(formatDateTime(bundle.generated_at))}</p>
<table class="meta-table"><tbody>${metaRows}</tbody></table>
${sections}
<footer>ADOP0003 AMRE Workbench — 오프라인 보고서 (외부 요청 없음). 수치는 서버 API 응답을 그대로 기록했습니다.</footer>
</body>
</html>
`;
}

function responseLabel(responses: ResponseEntity[], responseId: string): string {
  const response = responses.find((item) => item.response_id === responseId);
  if (!response) return responseId;
  return response.unit ? `${response.display_name} (${response.unit})` : response.display_name;
}

function metricCell(value: number | null | undefined): ReportCell {
  return value === null || value === undefined ? null : value;
}

const ALGORITHM_NOTE: Record<string, string> = {
  huber: 'Huber 강건 회귀 — R1.1 계약 후보. 정상 구간 악화 ≤1% AND 오염 구간 ≥10% 개선일 때만 후보로 인정됩니다.',
};

export function buildModelReport(params: {
  model: ModelVersionFull;
  responses: ResponseEntity[];
  coefficients?: ModelCoefficients | null;
  generatedAt?: string;
}): ReportBundle {
  const { model, responses } = params;
  const metrics: EvaluationMetrics | null = model.evaluation_metrics;
  const diagnostics = normalizeDiagnostics(model.training_diagnostics);
  const generatedAt = params.generatedAt ?? new Date().toISOString();

  const meta: Array<{ key: string; value: string }> = [
    { key: '모델 버전', value: model.version_label },
    { key: '모델 ID', value: model.model_version_id },
    { key: '상태', value: model.status },
    { key: '알고리즘', value: model.algorithm },
    { key: '전략', value: model.update_strategy ? strategyLabel(model.update_strategy) : '기록 없음' },
    { key: '스냅샷', value: model.snapshot_id ?? '없음' },
    { key: '학습 시각', value: model.trained_at ?? '없음' },
    {
      key: '전처리',
      value: `${model.preprocessing_config.polynomial_degree}차항 · 교호작용 ${
        model.preprocessing_config.include_interactions ? '사용' : '미사용'
      } · ${model.preprocessing_config.encoder}`,
    },
    ...(ALGORITHM_NOTE[model.algorithm]
      ? [{ key: '알고리즘 주의', value: ALGORITHM_NOTE[model.algorithm] }]
      : []),
  ];

  const metricRows: ReportCell[][] = Object.entries(metrics?.response_metrics ?? {}).map(
    ([responseId, value]) => [
      responseLabel(responses, responseId),
      metricCell(value.rmse),
      metricCell(value.mae),
      metricCell(value.r2),
      metricCell(value.mape),
      value.n_train,
      value.n_test,
    ],
  );

  const optionalRows: ReportCell[][] = optionalMetrics(metrics).map((field) => [
    field.label,
    field.value === null ? '미제공' : field.value,
    field.hint,
  ]);

  const coefficientRows: ReportCell[][] = (params.coefficients?.terms ?? []).map((term) => [
    responseLabel(responses, term.response_id),
    term.term,
    term.coefficient,
    term.std_error,
  ]);
  const rawTerms = params.coefficients?.raw_terms ?? [];
  const rawRows: ReportCell[][] = rawTerms.map((term) => [
    String(term.response_id ?? ''),
    String(term.term ?? ''),
    typeof term.coefficient === 'number' ? term.coefficient : null,
    typeof term.std_error === 'number' ? term.std_error : null,
  ]);

  const vifRows: ReportCell[][] = diagnostics.vif.map((entry) => [
    entry.term,
    entry.value,
    entry.level === 'high' ? '참고 기준 초과(>10)' : entry.level === 'watch' ? '주의(5~10)' : '안정(≤5)',
  ]);

  const outlierRows: ReportCell[][] = diagnostics.outliers.map((entry) => [entry.id, entry.detail]);

  return {
    kind: 'model_report',
    title: `모델 보고서 — ${model.version_label}`,
    subject_id: model.model_version_id,
    generated_at: generatedAt,
    meta,
    sections: [
      {
        title: '응답별 성능',
        headers: ['응답', 'RMSE', 'MAE', 'R²', 'MAPE', 'train', 'test'],
        rows: metricRows,
        note: metrics ? undefined : '이 모델에는 평가 지표가 기록되어 있지 않습니다.',
      },
      {
        title: 'R1.1 선택 지표',
        headers: ['지표', '값', '의미'],
        rows: optionalRows,
        note: '값이 "미제공"이면 엔진이 그 지표를 산출하지 않은 것입니다(0으로 채우지 않음).',
      },
      {
        title: '회귀계수',
        headers: ['응답', '항', '계수', '표준오차'],
        rows: coefficientRows,
        note: coefficientRows.length === 0 ? '계수를 불러오지 않았습니다.' : undefined,
      },
      {
        title: '원 스케일 항 (raw_terms)',
        headers: ['응답', '항', '계수', '표준오차'],
        rows: rawRows,
        note:
          rawRows.length === 0
            ? 'raw_terms 미제공 — 표준화 해제 계수는 엔진이 제공할 때만 기록됩니다.'
            : '표준화 해제 계수입니다. 원 스케일에서 같은 모델이 재현되어야 합니다(1e-9).',
      },
      {
        title: '수치 진단',
        headers: ['항', 'VIF', '참고 기준'],
        rows: vifRows,
        note:
          vifRows.length === 0
            ? 'training_diagnostics에 VIF가 없습니다(엔진 미제공).'
            : `조건수 ${diagnostics.conditionNumber ?? '미제공'} · 잔차 요약 ${
                diagnostics.residuals ? JSON.stringify(diagnostics.residuals) : '미제공'
              }`,
      },
      {
        title: '이상치 후보',
        headers: ['대상', '상세'],
        rows: outlierRows,
        note: outlierRows.length === 0 ? '이상치 목록이 없습니다(엔진 미제공 또는 없음).' : undefined,
      },
      {
        title: '엔진 경고',
        headers: ['경고'],
        rows: diagnostics.warnings.map((warning) => [warning]),
        note: diagnostics.warnings.length === 0 ? '경고 없음 또는 미제공.' : undefined,
      },
    ],
  };
}

export function buildEvaluationReport(params: {
  model: ModelVersionFull;
  responses: ResponseEntity[];
  generatedAt?: string;
}): ReportBundle {
  const base = buildModelReport({ ...params, coefficients: null });
  return {
    ...base,
    kind: 'evaluation_report',
    title: `평가 보고서 — ${params.model.version_label}`,
    sections: base.sections.filter((section) =>
      ['응답별 성능', 'R1.1 선택 지표', '수치 진단'].includes(section.title),
    ),
  };
}

export function buildDiagnosticsReport(params: {
  model: ModelVersionFull;
  generatedAt?: string;
}): ReportBundle {
  const diagnostics = normalizeDiagnostics(params.model.training_diagnostics);
  const generated = params.generatedAt ?? new Date().toISOString();
  const extraRows: ReportCell[][] = diagnostics.extra.map((entry) => [entry.key, entry.value]);
  return {
    kind: 'diagnostics_report',
    title: `수치 진단 보고서 — ${params.model.version_label}`,
    subject_id: params.model.model_version_id,
    generated_at: generated,
    meta: [
      { key: '모델 ID', value: params.model.model_version_id },
      { key: '알고리즘', value: params.model.algorithm },
      { key: '진단 제공', value: diagnostics.provided ? '예' : '아니오 (training_diagnostics = null)' },
      { key: '조건수', value: diagnostics.conditionNumber === null ? '미제공' : String(diagnostics.conditionNumber) },
      {
        key: '잔차 요약',
        value: diagnostics.residuals
          ? `n=${diagnostics.residuals.count ?? '—'} · mean=${formatMetric(diagnostics.residuals.mean)} · std=${formatMetric(diagnostics.residuals.std)} · max|r|=${formatMetric(diagnostics.residuals.maxAbs)}`
          : '미제공',
      },
    ],
    sections: [
      {
        title: 'VIF',
        headers: ['항', 'VIF', '참고 기준'],
        rows: diagnostics.vif.map((entry) => [
          entry.term,
          entry.value,
          entry.level === 'high' ? '참고 기준 초과(>10)' : entry.level === 'watch' ? '주의(5~10)' : '안정(≤5)',
        ]),
        note: '임계값은 표시용 관례입니다. 엔진 판정이 아닙니다.',
      },
      {
        title: '이상치',
        headers: ['대상', '상세'],
        rows: diagnostics.outliers.map((entry) => [entry.id, entry.detail]),
      },
      {
        title: '경고',
        headers: ['경고'],
        rows: diagnostics.warnings.map((warning) => [warning]),
      },
      {
        title: '기타 진단 키',
        headers: ['키', '값'],
        rows: extraRows,
        note: extraRows.length === 0 ? '해석하지 않은 추가 키가 없습니다.' : 'UI가 해석하지 않는 키를 그대로 기록했습니다.',
      },
    ],
  };
}

export function buildPredictionReport(params: {
  modelId: string;
  modelLabel?: string | null;
  records: PredictionRecord[];
  responses: ResponseEntity[];
  responseId: string;
  generatedAt?: string;
}): ReportBundle {
  const points = intervalPoints(params.records, params.responseId);
  const response = params.responses.find((item) => item.response_id === params.responseId);
  return {
    kind: 'prediction_report',
    title: `예측 보고서 — ${response?.display_name ?? params.responseId}`,
    subject_id: params.modelId,
    generated_at: params.generatedAt ?? new Date().toISOString(),
    meta: [
      { key: '모델', value: params.modelLabel ?? params.modelId },
      {
        key: '구간 수준',
        value: points.find((point) => point.level !== null)?.level?.toFixed(2) ?? '미제공',
      },
      { key: '예측 수', value: String(points.length) },
      {
        key: '구간 포함 예측',
        value: String(points.filter((point) => point.prediction !== null).length),
      },
      {
        key: '제약 위반',
        value: String(points.filter((point) => point.violations.length > 0).length),
      },
      { key: '도메인 밖', value: String(points.filter((point) => point.outOfDomain).length) },
    ],
    sections: [
      {
        title: '예측과 구간',
        headers: [
          'combination_id',
          '예측',
          'CI 하한',
          'CI 상한',
          'PI 하한',
          'PI 상한',
          '제약 처리',
          '제약 위반',
          '도메인 밖',
        ],
        rows: points.map((point) => [
          point.combinationId ?? point.predictionId,
          point.point,
          point.confidence?.[0] ?? null,
          point.confidence?.[1] ?? null,
          point.prediction?.[0] ?? null,
          point.prediction?.[1] ?? null,
          point.constraintApplied,
          point.violations.join(' | ') || null,
          point.outOfDomain ? 'Y' : 'N',
        ]),
        note:
          'CI는 평균응답 구간, PI는 새 관측 구간입니다. 두 값을 서로 환산하지 않습니다. 비어 있으면 해당 구간을 엔진이 산출하지 않은 것입니다.',
      },
    ],
  };
}

/** Human-readable one-liner for a bundle (used in toasts after a download). */
export function reportSummary(bundle: ReportBundle): string {
  const rows = bundle.sections.reduce((total, section) => total + section.rows.length, 0);
  return `${bundle.title} · 표 ${bundle.sections.length}개 · 행 ${rows}개`;
}
