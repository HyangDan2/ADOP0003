import { useMemo, useState } from 'react';
import { api, errorMessage } from '../api/client';
import { loadJobs, loadModels, loadSnapshots } from '../api/loaders';
import type { DatasetSnapshot, JobStepLogFull, ModelVersionFull, UpdateJobFull } from '../api/wire';
import { useData, useProject } from '../app/ProjectContext';
import { useUi } from '../app/UiContext';
import { useConfirm, useToast } from '../components/feedback';
import { LineChart } from '../components/charts';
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
  Tabs,
  TextInput,
} from '../components/ui';
import { formatDateTime, formatInteger, formatMetric, formatNumber } from '../lib/format';
import { downloadText } from '../lib/files';
import type { SectionKey } from '../app/nav';

type TabKey = 'snapshots' | 'models' | 'jobs' | 'settings';

export function HistoryScreen({ onNavigate }: { onNavigate: (section: SectionKey) => void }) {
  const { project, detail, meta, projects, reloadProjects, reloadDetail, selectProject, createProject } = useProject();
  const projectId = project?.project_id ?? '';
  const toast = useToast();
  const confirm = useConfirm();
  const ui = useUi();

  const [tab, setTab] = useState<TabKey>('snapshots');
  const snapshots = useData(() => loadSnapshots(api, projectId), [projectId]);
  const models = useData(() => loadModels(api, projectId), [projectId]);
  const jobs = useData(() => loadJobs(api, projectId), [projectId]);
  const health = useData(() => api.health(), [projectId]);

  const [snapshotModal, setSnapshotModal] = useState(false);
  const [snapshotLabel, setSnapshotLabel] = useState('');
  const [snapshotIncludePredicted, setSnapshotIncludePredicted] = useState(true);
  const [restoreTarget, setRestoreTarget] = useState<DatasetSnapshot | null>(null);
  const [restoreDry, setRestoreDry] = useState<
    { snapshotId: string; combos: number; measurements: number; backup: string | null } | null
  >(null);
  const [busy, setBusy] = useState<string | null>(null);

  const [modelDetail, setModelDetail] = useState<ModelVersionFull | null>(null);
  const [jobDetail, setJobDetail] = useState<UpdateJobFull | null>(null);
  const [evolutionResponse, setEvolutionResponse] = useState('');
  const [evolutionTerm, setEvolutionTerm] = useState('');

  const [newProject, setNewProject] = useState({ name: '', description: '' });
  const [projectBusy, setProjectBusy] = useState(false);
  const [rename, setRename] = useState('');
  const [deleteOpen, setDeleteOpen] = useState(false);

  const evolutionCoefficients = useData(async () => {
    if (!models.data) return [];
    const ordered = [...models.data]
      .filter((model) => model.trained_at)
      .sort((left, right) => String(left.trained_at).localeCompare(String(right.trained_at)));
    const results = [] as Array<{ model: ModelVersionFull; coefficients: Awaited<ReturnType<typeof api.models.coefficients>> }>;
    for (const model of ordered) {
      try {
        results.push({ model, coefficients: await api.models.coefficients(model.model_version_id) });
      } catch {
        // A model without coefficients is skipped instead of failing the whole history.
      }
    }
    return results;
  }, [models.data?.map((model) => `${model.model_version_id}:${model.updated_at}`).join('|')]);

  const evolution = useMemo(() => {
    if (!evolutionCoefficients.data || evolutionCoefficients.data.length === 0) return null;
    const responses = detail?.responses ?? [];
    const response = evolutionResponse || responses[0]?.response_id;
    if (!response) return null;
    const termSet = new Set<string>();
    evolutionCoefficients.data.forEach(({ coefficients }) => {
      coefficients.terms
        .filter((term) => term.response_id === response)
        .forEach((term) => termSet.add(term.term));
    });
    const terms = [...termSet];
    const term = evolutionTerm && termSet.has(evolutionTerm) ? evolutionTerm : terms[0] ?? '';
    const points = evolutionCoefficients.data
      .map((entry, index) => {
        const match = entry.coefficients.terms.find(
          (item) => item.response_id === response && item.term === term,
        );
        return match
          ? {
              x: index,
              y: match.coefficient,
              label: `${entry.model.version_label}${
                entry.model.update_strategy ? ` (${entry.model.update_strategy})` : ''
              } · ${formatNumber(match.coefficient, 5)}`,
            }
          : null;
      })
      .filter((point): point is { x: number; y: number; label: string } => point !== null);
    return {
      response,
      term,
      terms,
      points,
      labels: evolutionCoefficients.data.map((entry) => entry.model.version_label),
    };
  }, [evolutionCoefficients.data, evolutionResponse, evolutionTerm, detail?.responses]);

  if (!project) {
    return <Empty title="프로젝트가 없습니다" description="아래 설정에서 새 프로젝트를 만드세요." />;
  }

  const createSnapshot = async () => {
    setBusy('snapshot');
    try {
      const snapshot = await api.snapshots.create(projectId, {
        label: snapshotLabel || `수동 스냅샷 ${formatDateTime(new Date().toISOString())}`,
        include_predicted: snapshotIncludePredicted,
      });
      toast.push(`스냅샷 ${snapshot.snapshot_id}을 생성했습니다.`, 'ok');
      setSnapshotModal(false);
      setSnapshotLabel('');
      snapshots.reload();
      reloadDetail();
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
    } finally {
      setBusy(null);
    }
  };

  const dryRunRestore = async (snapshot: DatasetSnapshot) => {
    setBusy('restore-dry');
    try {
      const result = await api.snapshots.restore(snapshot.snapshot_id, { dry_run: true });
      setRestoreDry({
        snapshotId: snapshot.snapshot_id,
        combos: result.restored_combinations,
        measurements: result.restored_measurements,
        backup: result.backup_snapshot_id,
      });
      toast.push(`복원 예상: 배합 ${result.restored_combinations} · 측정 ${result.restored_measurements}`, 'info');
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
    } finally {
      setBusy(null);
    }
  };

  const restore = async (snapshot: DatasetSnapshot) => {
    const ok = await confirm({
      title: '스냅샷으로 복원할까요?',
      message: (
        <p>
          스냅샷 <code>{snapshot.snapshot_id}</code> 시점으로 배합·측정을 되돌립니다. 복원 전 현재 상태는
          백업 스냅샷으로 보존됩니다.
        </p>
      ),
      confirmLabel: '복원',
      tone: 'danger',
    });
    if (!ok) return;
    setBusy('restore');
    try {
      const result = await api.snapshots.restore(snapshot.snapshot_id, { create_backup_snapshot: true });
      toast.push(
        `복원 완료 · 배합 ${formatInteger(result.restored_combinations)} · 측정 ${formatInteger(
          result.restored_measurements,
        )} · 백업 ${result.backup_snapshot_id ?? '없음'}`,
        'ok',
      );
      setRestoreTarget(null);
      setRestoreDry(null);
      snapshots.reload();
      reloadDetail();
      models.reload();
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
    } finally {
      setBusy(null);
    }
  };

  const exportArtifact = async (model: ModelVersionFull) => {
    setBusy('artifact');
    try {
      const artifact = await api.models.serialize(model.model_version_id);
      downloadText(
        JSON.stringify(artifact, null, 2),
        `${model.version_label}-artifact.json`,
        'application/json',
      );
      toast.push(`모델 아티팩트를 내려받았습니다 · checksum ${artifact.checksum.slice(0, 12)}…`, 'ok');
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
    } finally {
      setBusy(null);
    }
  };

  const rollback = async (model: ModelVersionFull) => {
    const ok = await confirm({
      title: '이전 모델로 복원할까요?',
      message: (
        <p>
          <code>{model.version_label}</code> 모델을 다시 ACTIVE로 되돌립니다. 현재 운영 모델은 ARCHIVED가
          됩니다. 계약상 ARCHIVED → ACTIVE만 허용됩니다.
        </p>
      ),
      confirmLabel: '복원',
      tone: 'danger',
    });
    if (!ok) return;
    setBusy('rollback');
    try {
      const result = await api.models.rollback(projectId, {
        target_model_version_id: model.model_version_id,
        reason: '이력 화면에서 복원',
      });
      toast.push(`활성 모델을 ${result.active_model_version_id}로 복원했습니다.`, 'ok');
      models.reload();
      reloadDetail();
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
    } finally {
      setBusy(null);
    }
  };

  const renameProject = async () => {
    if (!rename.trim()) {
      toast.push('새 이름을 입력하세요.', 'warn');
      return;
    }
    setProjectBusy(true);
    try {
      await api.projects.update(projectId, { name: rename.trim() });
      toast.push('프로젝트 이름을 변경했습니다.', 'ok');
      await reloadProjects();
      await reloadDetail();
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
    } finally {
      setProjectBusy(false);
    }
  };

  const toggleArchive = async () => {
    setProjectBusy(true);
    try {
      await api.projects.update(projectId, { is_archived: !project.is_archived });
      toast.push(project.is_archived ? '프로젝트 보관을 해제했습니다.' : '프로젝트를 보관했습니다.', 'ok');
      await reloadProjects();
    } catch (cause) {
      toast.push(errorMessage(cause), 'danger');
    } finally {
      setProjectBusy(false);
    }
  };

  return (
    <div className="screen">
      <PageHead
        eyebrow="U07 · HISTORY & SETTINGS"
        title="이력 · 설정"
        description="데이터 스냅샷, 모델 버전, 업데이트 이력과 작업 공간 설정을 관리합니다."
        actions={
          <>
            <Button onClick={() => onNavigate('adaptive')}>적응 갱신</Button>
            <Button tone="primary" onClick={() => setSnapshotModal(true)}>
              스냅샷 생성
            </Button>
          </>
        }
      />

      <Tabs
        value={tab}
        onChange={setTab}
        items={[
          { key: 'snapshots', label: '데이터 스냅샷', count: snapshots.data?.length },
          { key: 'models', label: '모델 버전', count: models.data?.length },
          { key: 'jobs', label: '업데이트 이력', count: jobs.data?.length },
          { key: 'settings', label: '설정' },
        ]}
      />

      {tab === 'snapshots' ? (
        <Panel title="Dataset Snapshot History" subtitle="스냅샷은 불변이며 content_hash가 payload를 증명합니다." flush>
          {snapshots.loading ? (
            <Loading />
          ) : snapshots.error ? (
            <ErrorBox message={snapshots.error} />
          ) : snapshots.data && snapshots.data.length > 0 ? (
            <table className="dense">
              <thead>
                <tr>
                  <th>스냅샷</th>
                  <th>라벨</th>
                  <th>생성</th>
                  <th className="num">배합</th>
                  <th className="num">실측</th>
                  <th className="num">예측</th>
                  <th className="num">미입력</th>
                  <th>content_hash</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {[...snapshots.data]
                  .sort((left, right) => right.created_at.localeCompare(left.created_at))
                  .map((snapshot) => (
                    <tr key={snapshot.snapshot_id}>
                      <td className="mono small">{snapshot.snapshot_id}</td>
                      <td>{snapshot.label || '—'}</td>
                      <td className="small muted">{formatDateTime(snapshot.created_at)}</td>
                      <td className="num mono">{formatInteger(snapshot.counts.combination_count)}</td>
                      <td className="num mono">{formatInteger(snapshot.counts.measurement_actual)}</td>
                      <td className="num mono">{formatInteger(snapshot.counts.measurement_predicted)}</td>
                      <td className="num mono">{formatInteger(snapshot.counts.measurement_missing)}</td>
                      <td className="mono small muted" title={snapshot.content_hash}>
                        {snapshot.content_hash.slice(0, 12)}…
                      </td>
                      <td>
                        <Button
                          size="sm"
                          onClick={() => {
                            setRestoreTarget(snapshot);
                            setRestoreDry(null);
                          }}
                        >
                          복원 검토
                        </Button>
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          ) : (
            <Empty title="스냅샷이 없습니다" description="스냅샷을 만들면 데이터 상태를 되돌릴 수 있습니다." />
          )}
        </Panel>
      ) : null}

      {tab === 'models' ? (
        <>
          <Panel title="Model Version History" subtitle="상태 전이와 승격 결정, 학습 설정이 기록됩니다." flush>
            {models.loading ? (
              <Loading />
            ) : models.error ? (
              <ErrorBox message={models.error} />
            ) : models.data && models.data.length > 0 ? (
              <table className="dense">
                <thead>
                  <tr>
                    <th>버전</th>
                    <th>상태</th>
                    <th>알고리즘</th>
                    <th>전략</th>
                    <th>차수</th>
                    <th>교호작용</th>
                    <th className="num">RMSE</th>
                    <th className="num">R²</th>
                    <th>스냅샷</th>
                    <th>학습</th>
                    <th>승격 결정</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {[...models.data]
                    .sort((left, right) => right.created_at.localeCompare(left.created_at))
                    .map((model) => (
                      <tr key={model.model_version_id} className={model.status === 'ACTIVE' ? 'active-row' : ''}>
                        <td className="mono">{model.version_label}</td>
                        <td>
                          <Pill
                            tone={
                              model.status === 'ACTIVE'
                                ? 'ok'
                                : model.status === 'CANDIDATE'
                                  ? 'warn'
                                  : model.status === 'REJECTED'
                                    ? 'danger'
                                    : model.status === 'VALIDATED'
                                      ? 'info'
                                      : 'muted'
                            }
                          >
                            {model.status}
                          </Pill>
                        </td>
                        <td className="mono small">{model.algorithm}</td>
                        <td className="mono small" title={model.update_strategy ?? '전략 미기록(R1.0 모델 또는 엔진 미기록)'}>
                          {model.update_strategy ?? '—'}
                        </td>
                        <td className="small">{model.preprocessing_config.polynomial_degree}차</td>
                        <td className="small">{model.preprocessing_config.include_interactions ? '사용' : '미사용'}</td>
                        <td className="num mono">{formatMetric(model.evaluation_metrics?.rmse_macro ?? null)}</td>
                        <td className="num mono">{formatMetric(model.evaluation_metrics?.r2_macro ?? null)}</td>
                        <td className="mono small muted">{model.snapshot_id?.slice(0, 10) ?? '—'}</td>
                        <td className="small muted">{formatDateTime(model.trained_at)}</td>
                        <td className="small">
                          {model.promotion_decision ? (
                            <span title={model.promotion_decision.reason}>{model.promotion_decision.decision}</span>
                          ) : (
                            <span className="muted">—</span>
                          )}
                        </td>
                        <td className="actions">
                          <Button size="sm" onClick={() => setModelDetail(model)}>
                            상세
                          </Button>
                          {model.status === 'ARCHIVED' ? (
                            <Button size="sm" tone="ghost" onClick={() => rollback(model)} busy={busy === 'rollback'}>
                              복원
                            </Button>
                          ) : null}
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            ) : (
              <Empty title="모델 이력이 없습니다" description="모델 스튜디오에서 학습하면 버전이 쌓입니다." />
            )}
          </Panel>

          <Panel
            title="Weight Evolution"
            subtitle="버전별 회귀계수 변화를 응답·항 단위로 추적합니다."
          >
            {evolution ? (
              <>
                <div className="inline-controls">
                  <Select
                    ariaLabel="응답"
                    value={evolution.response}
                    onChange={setEvolutionResponse}
                    options={(detail?.responses ?? []).map((response) => ({
                      value: response.response_id,
                      label: response.display_name,
                    }))}
                  />
                  <Select
                    ariaLabel="항"
                    value={evolution.term}
                    onChange={setEvolutionTerm}
                    options={evolution.terms.map((term) => ({ value: term, label: term }))}
                  />
                  <span className="muted small">{evolutionCoefficients.data?.length ?? 0}개 모델</span>
                </div>
                {evolution.points.length > 1 ? (
                  <LineChart
                    series={[{ name: evolution.term, points: evolution.points, tone: 'accent' }]}
                    xLabel="모델 버전"
                    yLabel="계수"
                    xTickLabels={evolution.labels}
                  />
                ) : (
                  <p className="muted small">
                    이 항의 계수가 2개 버전 이상 있어야 추세를 그릴 수 있습니다. 항을 바꾸거나 모델을 더
                    학습하세요.
                  </p>
                )}
              </>
            ) : evolutionCoefficients.loading ? (
              <Loading label="계수를 불러오는 중입니다…" />
            ) : (
              <Empty title="계수 이력이 없습니다" description="모델 학습 후 버전별 계수를 확인할 수 있습니다." />
            )}
          </Panel>
        </>
      ) : null}

      {tab === 'jobs' ? (
        <Panel title="Update History" subtitle="각 작업의 단계 상태·실패 사유를 보존합니다." flush>
          {jobs.loading ? (
            <Loading />
          ) : jobs.error ? (
            <ErrorBox message={jobs.error} />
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
                  <th>완료</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {[...jobs.data]
                  .sort((left, right) => right.requested_at.localeCompare(left.requested_at))
                  .map((job) => (
                    <tr key={job.job_id}>
                      <td className="mono small">{job.job_id}</td>
                      <td className="small">{job.trigger_type}</td>
                      <td className="small">{job.strategy}</td>
                      <td>
                        <Pill tone={job.status === 'SUCCEEDED' ? 'ok' : job.status === 'FAILED' ? 'danger' : 'info'}>
                          {job.status}
                        </Pill>
                      </td>
                      <td className="num mono">{formatNumber(job.progress, 0)}%</td>
                      <td className="mono small muted">{job.candidate_model_id ?? '—'}</td>
                      <td className="small muted">{formatDateTime(job.requested_at)}</td>
                      <td className="small muted">{formatDateTime(job.finished_at)}</td>
                      <td>
                        <Button size="sm" onClick={() => setJobDetail(job)}>
                          단계
                        </Button>
                      </td>
                    </tr>
                  ))}
              </tbody>
            </table>
          ) : (
            <Empty title="업데이트 이력이 없습니다" description="적응 갱신에서 작업을 요청하세요." />
          )}
        </Panel>
      ) : null}

      {tab === 'settings' ? (
        <div className="grid-2">
          <Panel title="프로젝트" subtitle="프로젝트 전환·이름 변경·보관">
            <Field label="프로젝트 전환">
              <Select
                value={projectId}
                onChange={selectProject}
                options={projects.map((item) => ({
                  value: item.project_id,
                  label: `${item.name}${item.is_archived ? ' (보관)' : ''}`,
                }))}
              />
            </Field>
            <Field label="이름 변경">
              <div className="inline-controls">
                <TextInput value={rename} onChange={setRename} placeholder={project.name} />
                <Button size="sm" onClick={renameProject} busy={projectBusy}>
                  변경
                </Button>
              </div>
            </Field>
            <div className="check-row">
              <Button size="sm" onClick={toggleArchive} busy={projectBusy}>
                {project.is_archived ? '보관 해제' : '보관'}
              </Button>
              <Button size="sm" tone="danger" onClick={() => setDeleteOpen(true)}>
                프로젝트 삭제
              </Button>
            </div>
            <div className="divider" />
            <h3 className="panel-subhead">새 프로젝트</h3>
            <div className="form-grid">
              <Field label="이름">
                <TextInput value={newProject.name} onChange={(value) => setNewProject({ ...newProject, name: value })} />
              </Field>
              <Field label="설명">
                <TextInput
                  value={newProject.description}
                  onChange={(value) => setNewProject({ ...newProject, description: value })}
                />
              </Field>
            </div>
            <Button
              size="sm"
              tone="primary"
              busy={projectBusy}
              onClick={async () => {
                if (!newProject.name.trim()) {
                  toast.push('프로젝트 이름을 입력하세요.', 'warn');
                  return;
                }
                setProjectBusy(true);
                try {
                  await createProject(newProject.name.trim(), newProject.description);
                  toast.push('프로젝트를 생성했습니다. 인자·응답을 정의하세요.', 'ok');
                  setNewProject({ name: '', description: '' });
                } catch (cause) {
                  toast.push(errorMessage(cause), 'danger');
                } finally {
                  setProjectBusy(false);
                }
              }}
            >
              프로젝트 생성
            </Button>
          </Panel>

          <Panel title="화면 설정" subtitle="테마·밀도·페이지 크기">
            <Field label="테마">
              <Segmented
                value={ui.prefs.theme}
                onChange={ui.setTheme}
                ariaLabel="테마"
                options={[
                  { value: 'system', label: '시스템' },
                  { value: 'light', label: '라이트' },
                  { value: 'dark', label: '다크' },
                ]}
              />
            </Field>
            <Field label="밀도">
              <Segmented
                value={ui.prefs.density}
                onChange={ui.setDensity}
                ariaLabel="밀도"
                options={[
                  { value: 'compact', label: 'Compact' },
                  { value: 'comfortable', label: 'Comfortable' },
                ]}
              />
            </Field>
            <p className="muted small">
              글꼴은 시스템 폰트만 사용합니다. 외부 폰트·CDN·이미지 호스트를 쓰지 않아 폐쇄망에서 그대로
              동작합니다.
            </p>
            <div className="divider" />
            <h3 className="panel-subhead">워크스페이스</h3>
            <p className="muted small">
              테마·정책·제외 규칙·튜토리얼 진행 등 브라우저에 저장한 설정을 초기화합니다. 서버의 데이터는
              지우지 않습니다.
            </p>
            <Button
              size="sm"
              tone="danger"
              onClick={async () => {
                const ok = await confirm({
                  title: '로컬 설정을 초기화할까요?',
                  message: <p>브라우저에 저장된 테마·정책·규칙·튜토리얼 상태를 지웁니다. 서버 데이터는 유지됩니다.</p>,
                  confirmLabel: '초기화',
                  tone: 'danger',
                });
                if (!ok) return;
                ui.reset();
                toast.push('로컬 설정을 초기화했습니다.', 'ok');
              }}
            >
              로컬 설정 초기화
            </Button>
          </Panel>

          <Panel title="자동 갱신 정책" subtitle="적응 갱신 화면과 같은 브라우저 설정">
            <p className="muted small">
              정책 값은 적응 갱신 화면에서 편집합니다. R1.0 API는 정책 저장 엔드포인트를 제공하지 않으므로
              서버 스케줄러로 위장하지 않습니다.
            </p>
            <Button size="sm" onClick={() => onNavigate('adaptive')}>
              정책 편집
            </Button>
          </Panel>

          <Panel title="계약 · 진단" subtitle="현재 연결된 API 정보">
            <KeyValue
              items={[
                { key: '서비스', value: meta?.service ?? '—' },
                { key: '계약 버전', value: meta?.contract_version ?? '—' },
                { key: '스키마', value: meta?.schema_version ?? '—' },
                { key: 'API 버전', value: meta ? `${meta.api_version} (OpenAPI ${meta.openapi_version})` : '—' },
                { key: '서버 시간', value: formatDateTime(meta?.server_time) },
                { key: '폐쇄망', value: meta?.closed_network ? 'closed_network=true' : 'false' },
                { key: '시드 데이터', value: health.data ? (health.data.seeded ? 'seeded=true' : 'seeded=false') : '—' },
                {
                  key: '가동 시간',
                  value: health.data ? `${formatInteger(Math.round(health.data.uptime_seconds))}초` : '—',
                },
                { key: 'API 프리픽스', value: '/api/v1' },
                { key: '프로젝트', value: `${projects.length}개` },
              ]}
            />
            <p className="muted small">
              이 화면은 Mock 응답을 사용하지 않습니다. 모든 수치는 <code>/api/v1</code>의 실시간 응답입니다.
            </p>
          </Panel>
        </div>
      ) : null}

      <Modal
        title="스냅샷 생성"
        open={snapshotModal}
        onClose={() => setSnapshotModal(false)}
        width={520}
        footer={
          <>
            <Button onClick={() => setSnapshotModal(false)}>취소</Button>
            <Button tone="primary" onClick={createSnapshot} busy={busy === 'snapshot'}>
              생성
            </Button>
          </>
        }
      >
        <Field label="라벨">
          <TextInput value={snapshotLabel} onChange={setSnapshotLabel} placeholder="예: 12월 배치 반영 전" />
        </Field>
        <Checkbox
          checked={snapshotIncludePredicted}
          onChange={setSnapshotIncludePredicted}
          label="PREDICTED 포함"
        />
        <p className="muted small">
          스냅샷은 frozen입니다. 생성 시점의 배합·측정·content_hash가 기록됩니다.
        </p>
      </Modal>

      <Modal
        title={`스냅샷 복원 검토 · ${restoreTarget?.snapshot_id ?? ''}`}
        open={restoreTarget !== null}
        onClose={() => {
          setRestoreTarget(null);
          setRestoreDry(null);
        }}
        width={620}
        footer={
          <>
            <Button
              onClick={() => restoreTarget && dryRunRestore(restoreTarget)}
              busy={busy === 'restore-dry'}
            >
              Dry run
            </Button>
            <Button
              tone="danger"
              onClick={() => restoreTarget && restore(restoreTarget)}
              busy={busy === 'restore'}
            >
              실제 복원
            </Button>
          </>
        }
      >
        {restoreTarget ? (
          <>
            <KeyValue
              items={[
                { key: '라벨', value: restoreTarget.label || '—' },
                { key: '생성', value: formatDateTime(restoreTarget.created_at) },
                { key: '배합', value: formatInteger(restoreTarget.counts.combination_count) },
                { key: '실측', value: formatInteger(restoreTarget.counts.measurement_actual) },
                { key: '예측', value: formatInteger(restoreTarget.counts.measurement_predicted) },
                { key: 'content_hash', value: <span className="mono small">{restoreTarget.content_hash.slice(0, 20)}…</span> },
              ]}
            />
            {restoreDry ? (
              <p className="notice small">
                Dry run 결과: 배합 {formatInteger(restoreDry.combos)} · 측정{' '}
                {formatInteger(restoreDry.measurements)} 복원 예정 · 백업{' '}
                {restoreDry.backup ?? '생성 예정'}
              </p>
            ) : (
              <p className="muted small">먼저 Dry run으로 복원 규모를 확인하세요.</p>
            )}
          </>
        ) : null}
      </Modal>

      <Modal
        title={`모델 상세 · ${modelDetail?.version_label ?? ''}`}
        open={modelDetail !== null}
        onClose={() => setModelDetail(null)}
        width={760}
        footer={
          <>
            {modelDetail ? (
              <Button tone="ghost" onClick={() => exportArtifact(modelDetail)} busy={busy === 'artifact'}>
                아티팩트 내보내기
              </Button>
            ) : null}
            <Button onClick={() => setModelDetail(null)}>닫기</Button>
          </>
        }
      >
        {modelDetail ? (
          <>
            <KeyValue
              items={[
                { key: '모델 ID', value: <span className="mono small">{modelDetail.model_version_id}</span> },
                { key: '상태', value: modelDetail.status },
                { key: '알고리즘', value: modelDetail.algorithm },
                {
                  key: '전처리',
                  value: `${modelDetail.preprocessing_config.polynomial_degree}차 · 교호작용 ${
                    modelDetail.preprocessing_config.include_interactions ? '사용' : '미사용'
                  } · ${modelDetail.preprocessing_config.encoder} · 결측 ${modelDetail.preprocessing_config.missing_policy}`,
                },
                { key: '스냅샷', value: <span className="mono small">{modelDetail.snapshot_id ?? '—'}</span> },
                { key: '부모', value: <span className="mono small">{modelDetail.parent_model_version_id ?? '—'}</span> },
                { key: '학습', value: formatDateTime(modelDetail.trained_at) },
                { key: '아티팩트', value: <span className="mono small">{modelDetail.artifact_path ?? '—'}</span> },
              ]}
            />
            {modelDetail.evaluation_metrics ? (
              <table className="dense">
                <thead>
                  <tr>
                    <th>응답</th>
                    <th className="num">RMSE</th>
                    <th className="num">MAE</th>
                    <th className="num">R²</th>
                    <th className="num">n train/test</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(modelDetail.evaluation_metrics.response_metrics).map(([id, value]) => (
                    <tr key={id}>
                      <td>{detail?.responses.find((response) => response.response_id === id)?.display_name ?? id}</td>
                      <td className="num mono">{formatMetric(value.rmse)}</td>
                      <td className="num mono">{formatMetric(value.mae)}</td>
                      <td className="num mono">{formatMetric(value.r2)}</td>
                      <td className="num mono">
                        {value.n_train}/{value.n_test}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p className="muted small">평가 지표 없음</p>
            )}
            {modelDetail.promotion_decision ? (
              <p className="notice small">
                승격 결정 {modelDetail.promotion_decision.decision} · {modelDetail.promotion_decision.reason} ·{' '}
                {formatDateTime(modelDetail.promotion_decision.decided_at)} · {modelDetail.promotion_decision.decided_by}
              </p>
            ) : null}
            {modelDetail.degree_comparison ? (
              <p className="notice small">
                차수 비교: {modelDetail.degree_comparison.compared_degrees.join(' vs ')} →{' '}
                {modelDetail.degree_comparison.selected_degree}차 · {modelDetail.degree_comparison.decision} ·{' '}
                {modelDetail.degree_comparison.reason}
              </p>
            ) : null}
          </>
        ) : null}
      </Modal>

      <Modal
        title={`업데이트 단계 · ${jobDetail?.job_id ?? ''}`}
        open={jobDetail !== null}
        onClose={() => setJobDetail(null)}
        width={720}
        footer={<Button onClick={() => setJobDetail(null)}>닫기</Button>}
      >
        {jobDetail ? (
          <>
            <KeyValue
              items={[
                { key: '상태', value: `${jobDetail.status} · ${formatNumber(jobDetail.progress, 0)}%` },
                { key: '트리거 / 전략', value: `${jobDetail.trigger_type} / ${jobDetail.strategy}` },
                { key: '후보', value: <span className="mono small">{jobDetail.candidate_model_id ?? '—'}</span> },
                { key: '스냅샷', value: <span className="mono small">{jobDetail.snapshot_id ?? '—'}</span> },
                { key: '요청', value: `${formatDateTime(jobDetail.requested_at)} · ${jobDetail.requested_by}` },
                { key: '완료', value: formatDateTime(jobDetail.finished_at) },
                { key: '메모', value: jobDetail.notes || '—' },
              ]}
            />
            {jobDetail.error ? (
              <ErrorBox
                title={`실패 사유 · ${jobDetail.error.code}`}
                message={jobDetail.error.message}
              />
            ) : null}
            <table className="dense">
              <thead>
                <tr>
                  <th>단계</th>
                  <th>상태</th>
                  <th>시작</th>
                  <th>종료</th>
                  <th>메시지</th>
                </tr>
              </thead>
              <tbody>
                {jobDetail.steps.map((step: JobStepLogFull, index: number) => (
                  <tr key={`${step.step}-${index}`}>
                    <td className="mono small">{step.step}</td>
                    <td>
                      <Pill
                        tone={
                          step.status === 'SUCCEEDED'
                            ? 'ok'
                            : step.status === 'FAILED'
                              ? 'danger'
                              : step.status === 'RUNNING'
                                ? 'info'
                                : 'muted'
                        }
                      >
                        {step.status}
                      </Pill>
                    </td>
                    <td className="small muted">{formatDateTime(step.started_at)}</td>
                    <td className="small muted">{formatDateTime(step.finished_at)}</td>
                    <td className="small">{step.message || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        ) : null}
      </Modal>

      <Modal
        title="프로젝트 삭제"
        open={deleteOpen}
        onClose={() => setDeleteOpen(false)}
        width={520}
        footer={
          <>
            <Button onClick={() => setDeleteOpen(false)}>취소</Button>
            <Button
              tone="danger"
              busy={projectBusy}
              onClick={async () => {
                const ok = await confirm({
                  title: '정말 삭제할까요?',
                  message: (
                    <p>
                      <strong>{project.name}</strong> 프로젝트와 배합·측정·모델이 모두 삭제됩니다. 이 작업은
                      되돌릴 수 없습니다.
                    </p>
                  ),
                  confirmLabel: '삭제',
                  tone: 'danger',
                });
                if (!ok) return;
                setProjectBusy(true);
                try {
                  await api.projects.remove(projectId);
                  toast.push('프로젝트를 삭제했습니다.', 'ok');
                  setDeleteOpen(false);
                  await reloadProjects();
                } catch (cause) {
                  toast.push(errorMessage(cause), 'danger');
                } finally {
                  setProjectBusy(false);
                }
              }}
            >
              삭제 실행
            </Button>
          </>
        }
      >
        <p className="muted small">
          삭제 전에 스냅샷을 만들어 두면 데이터를 보존할 수 있습니다. 스냅샷도 프로젝트와 함께 삭제되는지 여부는
          백엔드 구현을 따릅니다.
        </p>
      </Modal>
    </div>
  );
}
