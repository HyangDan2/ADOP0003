import type { Page, ProjectSummary, UpdateJob } from '../api/types';
import { api } from '../api/client';
import { useAsync } from '../hooks/useAsync';

function statusClass(status: UpdateJob['status']): string {
  if (status === 'SUCCEEDED') return 'pill ok';
  if (status === 'RUNNING') return 'pill info';
  if (status === 'QUEUED') return 'pill warn';
  return 'pill danger';
}

export function AdaptiveScreen({ project }: { project: ProjectSummary }) {
  const jobs = useAsync<Page<UpdateJob>>(() => api.listJobs(project.project_id), [
    project.project_id,
  ]);

  if (jobs.loading) {
    return <p className="muted">업데이트 이력을 불러오는 중입니다…</p>;
  }
  if (jobs.error || !jobs.data) {
    return <p className="error">{jobs.error ?? '업데이트 이력을 불러오지 못했습니다.'}</p>;
  }

  return (
    <section className="stack">
      <header className="page-head">
        <div>
          <p className="eyebrow">ADAPTIVE — WO-0003</p>
          <h1>업데이트 작업</h1>
          <p className="muted">
            재학습은 후보 모델을 만들고, 비교·검증을 거쳐 승격 또는 거절됩니다. 진행률과 단계는 작업
            기록에 남습니다.
          </p>
        </div>
      </header>

      <div className="stack">
        {jobs.data.items.map((job) => (
          <article className="card job" key={job.job_id}>
            <div className="job-head">
              <div>
                <p className="mono muted small">{job.job_id}</p>
                <h2>
                  {job.trigger_type} · {job.strategy}
                </h2>
              </div>
              <span className={statusClass(job.status)}>{job.status}</span>
            </div>
            <div className="progress" role="progressbar" aria-valuenow={job.progress} aria-valuemin={0} aria-valuemax={100}>
              <span style={{ width: `${job.progress}%` }} />
            </div>
            <p className="muted small">
              {job.progress.toFixed(0)}% · 후보 {job.candidate_model_id ?? '—'} · 요청 {job.requested_by}
            </p>
          </article>
        ))}
        {jobs.data.items.length === 0 ? <p className="muted">등록된 작업이 없습니다.</p> : null}
      </div>
    </section>
  );
}
