import type { Combination, Page, ProjectSummary } from '../api/types';
import { api } from '../api/client';
import { useAsync } from '../hooks/useAsync';

export function DataScreen({ project }: { project: ProjectSummary }) {
  const combinations = useAsync<Page<Combination>>(
    () => api.listCombinations(project.project_id, 100, 0),
    [project.project_id],
  );
  const detail = useAsync(() => api.getProjectDetail(project.project_id), [project.project_id]);

  if (combinations.loading || detail.loading) {
    return <p className="muted">데이터셋을 불러오는 중입니다…</p>;
  }
  if (combinations.error || detail.error || !combinations.data || !detail.data) {
    return <p className="error">{combinations.error ?? detail.error ?? '데이터셋을 불러오지 못했습니다.'}</p>;
  }

  const factors = detail.data.factors;
  return (
    <section className="stack">
      <header className="page-head">
        <div>
          <p className="eyebrow">DATA — WO-0001</p>
          <h1>배합 설계</h1>
          <p className="muted">
            {combinations.data.total}개 배합 · ACTUAL {detail.data.counts.measurement_actual} · PREDICTED{' '}
            {detail.data.counts.measurement_predicted} · MISSING {detail.data.counts.measurement_missing}
          </p>
        </div>
      </header>

      <article className="card table-card">
        <table>
          <thead>
            <tr>
              <th>combination</th>
              {factors.map((factor) => (
                <th key={factor.factor_id}>{factor.display_name}</th>
              ))}
              <th>상태</th>
            </tr>
          </thead>
          <tbody>
            {combinations.data.items.map((combination) => (
              <tr key={combination.combination_id}>
                <td className="mono muted">{combination.combination_id.slice(0, 12)}…</td>
                {factors.map((factor) => {
                  const value = combination.factor_values[factor.factor_id];
                  const label =
                    typeof value === 'string'
                      ? factor.levels.find((level) => level.level_id === value)?.label ?? value
                      : value;
                  return <td key={factor.factor_id}>{label ?? '—'}</td>;
                })}
                <td>
                  {combination.exclusion_status === 'excluded' ? (
                    <span className="pill danger">제외</span>
                  ) : (
                    <span className="pill ok">사용</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </article>
    </section>
  );
}
