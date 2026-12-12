import type { ProjectDetail, ProjectSummary, ServiceMeta } from '../api/types';
import { api } from '../api/client';
import { useAsync } from '../hooks/useAsync';

interface Props {
  meta: ServiceMeta;
  project: ProjectSummary;
}

export function OverviewScreen({ meta, project }: Props) {
  const detail = useAsync<ProjectDetail>(() => api.getProjectDetail(project.project_id), [
    project.project_id,
  ]);

  if (detail.loading) {
    return <p className="muted">프로젝트를 불러오는 중입니다…</p>;
  }
  if (detail.error || !detail.data) {
    return <p className="error">{detail.error ?? '프로젝트를 불러오지 못했습니다.'}</p>;
  }

  const { counts, factors, responses } = detail.data;
  return (
    <section className="stack">
      <header className="page-head">
        <div>
          <p className="eyebrow">OVERVIEW</p>
          <h1>{detail.data.project.name}</h1>
          <p className="muted">{detail.data.project.description}</p>
        </div>
      </header>

      <div className="card-grid">
        <article className="card">
          <h2>인자 / 응답</h2>
          <p className="metric">
            {counts.factor_count} <span>/ {counts.response_count}</span>
          </p>
          <p className="muted">정의된 X / Y</p>
        </article>
        <article className="card">
          <h2>배합</h2>
          <p className="metric">
            {counts.included_combination_count} <span>/ {counts.combination_count}</span>
          </p>
          <p className="muted">사용 / 전체</p>
        </article>
        <article className="card">
          <h2>측정</h2>
          <p className="metric">
            {counts.measurement_actual}
            <span> ACTUAL</span>
          </p>
          <p className="muted">
            PREDICTED {counts.measurement_predicted} · MISSING {counts.measurement_missing}
          </p>
        </article>
        <article className="card">
          <h2>활성 모델</h2>
          <p className="metric mono">{detail.data.active_model_version_id ?? '—'}</p>
          <p className="muted">승격된 모델 버전</p>
        </article>
      </div>

      <div className="two-col">
        <article className="card">
          <h2>인자</h2>
          <ul className="plain">
            {factors.map((factor) => (
              <li key={factor.factor_id}>
                <span>{factor.display_name}</span>
                <span className="muted mono">
                  {factor.factor_type === 'categorical'
                    ? `${factor.levels.length} levels`
                    : `${factor.range?.min}–${factor.range?.max} ${factor.unit ?? ''}`}
                </span>
              </li>
            ))}
          </ul>
        </article>
        <article className="card">
          <h2>응답</h2>
          <ul className="plain">
            {responses.map((response) => (
              <li key={response.response_id}>
                <span>{response.display_name}</span>
                <span className="muted mono">{response.constraint_type}</span>
              </li>
            ))}
          </ul>
        </article>
      </div>

      <footer className="meta-row">
        <span>contract {meta.contract_version}</span>
        <span>schema {meta.schema_version}</span>
        <span>OpenAPI {meta.openapi_version}</span>
        <span>{meta.closed_network ? 'closed network' : 'networked'}</span>
      </footer>
    </section>
  );
}
