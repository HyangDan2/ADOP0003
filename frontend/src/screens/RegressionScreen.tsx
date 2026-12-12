import type { ModelVersion, Page, ProjectSummary } from '../api/types';
import { api } from '../api/client';
import { useAsync } from '../hooks/useAsync';

function format(value: number | null | undefined, digits = 4): string {
  return value === null || value === undefined ? '—' : value.toFixed(digits);
}

function statusClass(status: ModelVersion['status']): string {
  if (status === 'ACTIVE') return 'pill ok';
  if (status === 'CANDIDATE') return 'pill warn';
  if (status === 'VALIDATED') return 'pill info';
  return 'pill';
}

export function RegressionScreen({ project }: { project: ProjectSummary }) {
  const models = useAsync<Page<ModelVersion>>(() => api.listModels(project.project_id), [
    project.project_id,
  ]);

  if (models.loading) {
    return <p className="muted">모델 레지스트리를 불러오는 중입니다…</p>;
  }
  if (models.error || !models.data) {
    return <p className="error">{models.error ?? '모델을 불러오지 못했습니다.'}</p>;
  }

  return (
    <section className="stack">
      <header className="page-head">
        <div>
          <p className="eyebrow">REGRESSION — WO-0002</p>
          <h1>모델 레지스트리</h1>
          <p className="muted">버전별 상태와 홀드아웃 지표입니다. 승격은 WO-0003 적응 엔진이 담당합니다.</p>
        </div>
      </header>

      <article className="card table-card">
        <table>
          <thead>
            <tr>
              <th>버전</th>
              <th>상태</th>
              <th>알고리즘</th>
              <th>RMSE</th>
              <th>R²</th>
              <th>스냅샷</th>
            </tr>
          </thead>
          <tbody>
            {models.data.items.map((model) => (
              <tr key={model.model_version_id}>
                <td className="mono">{model.version_label}</td>
                <td>
                  <span className={statusClass(model.status)}>{model.status}</span>
                </td>
                <td className="mono">{model.algorithm}</td>
                <td>{format(model.evaluation_metrics?.rmse_macro)}</td>
                <td>{format(model.evaluation_metrics?.r2_macro)}</td>
                <td className="mono muted">{model.snapshot_id?.slice(0, 12) ?? '—'}…</td>
              </tr>
            ))}
          </tbody>
        </table>
      </article>
      <p className="muted small">
        계약은 모델 상태를 CANDIDATE → VALIDATED → ACTIVE → ARCHIVED로 고정하며, ARCHIVED만 롤백으로
        다시 ACTIVE가 될 수 있습니다.
      </p>
    </section>
  );
}
