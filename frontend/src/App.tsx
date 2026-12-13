import { useState } from 'react';
import { ConfirmProvider, ToastProvider } from './components/feedback';
import { ProjectProvider, useProject } from './app/ProjectContext';
import { UiProvider, useUi } from './app/UiContext';
import { Onboarding } from './app/Onboarding';
import { TutorialPanel, shouldAutoOpenTutorial } from './app/Tutorial';
import { SECTIONS, type SectionKey } from './app/nav';
import { OverviewScreen } from './screens/OverviewScreen';
import { FactorManagerScreen } from './screens/FactorManagerScreen';
import { WorksheetScreen } from './screens/WorksheetScreen';
import { ModelStudioScreen } from './screens/ModelStudioScreen';
import { AdaptiveScreen } from './screens/AdaptiveScreen';
import { ImpactScreen } from './screens/ImpactScreen';
import { HistoryScreen } from './screens/HistoryScreen';
import { Loading, Select } from './components/ui';

function Shell() {
  const [section, setSection] = useState<SectionKey>('overview');
  const [tutorialOpen, setTutorialOpen] = useState(() => shouldAutoOpenTutorial());
  const { meta, metaError, projects, project, loading, error, selectProject } = useProject();
  const ui = useUi();

  const navigate = (next: SectionKey) => {
    setSection(next);
    setTutorialOpen(false);
  };

  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">
          <span className="mark">AMRE</span>
          <span className="brand-sub">Adaptive Material Ratio Engine</span>
        </div>

        <div className="topbar-project">
          <span className="muted small">프로젝트</span>
          <Select
            ariaLabel="프로젝트 전환"
            value={project?.project_id ?? ''}
            disabled={projects.length === 0}
            onChange={selectProject}
            options={
              projects.length > 0
                ? projects.map((item) => ({
                    value: item.project_id,
                    label: `${item.name}${item.is_archived ? ' · 보관' : ''}`,
                  }))
                : [{ value: '', label: '프로젝트 없음' }]
            }
          />
        </div>

        <div className="topbar-meta">
          <span className="badge" title="동결된 계약 버전">
            {meta ? `contract ${meta.contract_version}` : 'contract —'}
          </span>
          <span className={`badge ${metaError ? 'danger' : 'ok'}`} title={metaError ?? '실시간 API 연결'}>
            {metaError ? 'API OFFLINE' : meta ? 'LIVE API' : 'CONNECTING'}
          </span>
          <button
            type="button"
            className="icon-btn"
            title={ui.theme === 'dark' ? '라이트 테마로' : '다크 테마로'}
            aria-label="테마 전환"
            onClick={() => ui.setTheme(ui.theme === 'dark' ? 'light' : 'dark')}
          >
            {ui.theme === 'dark' ? '☀' : '☾'}
          </button>
          <button type="button" className="btn sm" onClick={() => setTutorialOpen(true)}>
            튜토리얼
          </button>
        </div>
      </header>

      <nav className="rail" aria-label="워크스페이스 섹션">
        {SECTIONS.map((item) => (
          <button
            key={item.key}
            type="button"
            className={item.key === section ? 'rail-item active' : 'rail-item'}
            onClick={() => setSection(item.key)}
            title={item.hint}
          >
            <span className="rail-icon" aria-hidden="true">
              {item.icon}
            </span>
            <span className="rail-label">{item.label}</span>
            <small>{item.hint}</small>
          </button>
        ))}
        <div className="rail-foot">
          <p className="mono small">{meta?.api_version ? `/api/${meta.api_version}` : '/api/v1'}</p>
          <p className="muted small">폐쇄망 · 로컬 번들</p>
        </div>
      </nav>

      <main className="content">
        {metaError ? (
          <div className="notice warn small">
            API에 연결되지 않았습니다. <code>uvicorn backend.api.main:create_app --factory --port 8000</code>{' '}
            실행 후 새로고침하세요.
          </div>
        ) : null}
        {error ? <div className="notice warn small">{error}</div> : null}
        {loading && projects.length === 0 ? <Loading label="프로젝트 목록을 불러오는 중입니다…" /> : null}

        {!loading && !project ? <Onboarding /> : null}

        {project ? (
          <>
            {section === 'overview' ? <OverviewScreen onNavigate={navigate} /> : null}
            {section === 'factors' ? <FactorManagerScreen /> : null}
            {section === 'worksheet' ? <WorksheetScreen onNavigate={navigate} /> : null}
            {section === 'model' ? <ModelStudioScreen /> : null}
            {section === 'adaptive' ? <AdaptiveScreen onNavigate={navigate} /> : null}
            {section === 'impact' ? <ImpactScreen onNavigate={navigate} /> : null}
            {section === 'history' ? <HistoryScreen onNavigate={navigate} /> : null}
          </>
        ) : null}
      </main>

      <footer className="foot">
        <span>ADOP0003 · R1.0 contract lock · Manufacturing AX Workbench</span>
        <span>LLM·외부 API·CDN 없이 동작하는 폐쇄망 구조</span>
        <button type="button" className="link-btn" onClick={() => setTutorialOpen(true)}>
          튜토리얼 다시 열기
        </button>
      </footer>

      <TutorialPanel open={tutorialOpen} onClose={() => setTutorialOpen(false)} onNavigate={navigate} />
    </div>
  );
}

export default function App() {
  return (
    <UiProvider>
      <ToastProvider>
        <ConfirmProvider>
          <ProjectProvider>
            <Shell />
          </ProjectProvider>
        </ConfirmProvider>
      </ToastProvider>
    </UiProvider>
  );
}
