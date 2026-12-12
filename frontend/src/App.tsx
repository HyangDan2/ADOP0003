import { useState } from 'react';
import type { Page, ProjectSummary, ServiceMeta } from './api/types';
import { api } from './api/client';
import { useAsync } from './hooks/useAsync';
import { OverviewScreen } from './screens/OverviewScreen';
import { DataScreen } from './screens/DataScreen';
import { RegressionScreen } from './screens/RegressionScreen';
import { AdaptiveScreen } from './screens/AdaptiveScreen';

type Tab = 'overview' | 'data' | 'regression' | 'adaptive';

const TABS: Array<{ key: Tab; label: string; owner: string }> = [
  { key: 'overview', label: '개요', owner: 'CONTRACT' },
  { key: 'data', label: '데이터', owner: 'WO-0001' },
  { key: 'regression', label: '회귀', owner: 'WO-0002' },
  { key: 'adaptive', label: '적응', owner: 'WO-0003' },
];

export default function App() {
  const [tab, setTab] = useState<Tab>('overview');
  const meta = useAsync<ServiceMeta>(() => api.getMeta(), []);
  const projects = useAsync<Page<ProjectSummary>>(() => api.listProjects(), []);

  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">
          <span className="mark">AMRE</span>
          <span className="brand-sub">Adaptive Material Ratio Engine</span>
        </div>
        <div className="topbar-meta">
          <span className="badge">{api.fixtureMode ? 'FIXTURE' : 'API'}</span>
          <span className="badge">
            {meta.data ? `contract ${meta.data.contract_version}` : 'contract —'}
          </span>
        </div>
      </header>

      <nav className="rail" aria-label="섹션">
        {TABS.map((item) => (
          <button
            key={item.key}
            type="button"
            className={item.key === tab ? 'rail-item active' : 'rail-item'}
            onClick={() => setTab(item.key)}
          >
            <span>{item.label}</span>
            <small>{item.owner}</small>
          </button>
        ))}
      </nav>

      <main className="content">
        {meta.error ? (
          <div className="notice error">
            API에 연결하지 못했습니다. <code>uvicorn backend.api.main:create_app --factory</code>를
            실행하거나 <code>VITE_USE_FIXTURES=true</code>로 개발하세요. ({meta.error})
          </div>
        ) : null}

        {projects.loading ? <p className="muted">프로젝트를 불러오는 중입니다…</p> : null}
        {projects.error ? <p className="error">{projects.error}</p> : null}

        {projects.data && projects.data.items.length === 0 ? (
          <div className="notice">
            <h1>프로젝트가 없습니다</h1>
            <p className="muted">
              계약이 동결됐습니다. WO-0001 데이터 엔진을 연결한 뒤 프로젝트를 만들면 이 화면이 채워집니다.
            </p>
          </div>
        ) : null}

        {projects.data && projects.data.items[0] ? (
          <>
            {tab === 'overview' && meta.data ? (
              <OverviewScreen meta={meta.data} project={projects.data.items[0]} />
            ) : null}
            {tab === 'data' ? <DataScreen project={projects.data.items[0]} /> : null}
            {tab === 'regression' ? <RegressionScreen project={projects.data.items[0]} /> : null}
            {tab === 'adaptive' ? <AdaptiveScreen project={projects.data.items[0]} /> : null}
          </>
        ) : null}
      </main>

      <footer className="foot">
        <span>ADOP0003 · R1.0 contract lock</span>
        <span>LLM·외부 API·CDN 없이 동작하는 폐쇄망 구조</span>
      </footer>
    </div>
  );
}
