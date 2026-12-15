import { useCallback, useMemo, useState } from 'react';
import DashboardScreen from './screens/DashboardScreen';
import PartsScreen from './screens/PartsScreen';
import ProductsScreen from './screens/ProductsScreen';
import UpdatesScreen from './screens/UpdatesScreen';

export type ScreenKey = 'dashboard' | 'parts' | 'products' | 'updates';

const TABS: { key: ScreenKey; label: string; icon: string }[] = [
  { key: 'dashboard', label: 'Dashboard', icon: 'M3 13h7V4H3v9zm0 7h7v-5H3v5zm9 0h9V11h-9v9zm0-16v5h9V4h-9z' },
  {
    key: 'parts',
    label: '부품 DB',
    icon: 'M4 5h16v4H4V5zm0 6h16v4H4v-4zm0 6h10v2H4v-2z',
  },
  {
    key: 'products',
    label: '제품 모델',
    icon: 'M12 2 3 7l9 5 9-5-9-5zm-9 10 9 5 9-5v5l-9 5-9-5v-5z',
  },
  {
    key: 'updates',
    label: '갱신 이력',
    icon: 'M12 3a9 9 0 1 0 8.94 10.06h-2.02A7 7 0 1 1 12 5v3l4-4-4-4v3z',
  },
];

export default function App() {
  const [screen, setScreen] = useState<ScreenKey>('dashboard');
  const [partId, setPartId] = useState<string | null>(null);
  const [productId, setProductId] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const bump = useCallback(() => setVersion((current) => current + 1), []);

  const openPart = useCallback((next: string) => {
    setPartId(next);
    setScreen('parts');
  }, []);
  const openProduct = useCallback((next: string) => {
    setProductId(next);
    setScreen('products');
  }, []);

  const body = useMemo(() => {
    switch (screen) {
      case 'parts':
        return (
          <PartsScreen
            partId={partId}
            onSelectPart={setPartId}
            onChanged={bump}
            onOpenUpdates={() => setScreen('updates')}
            version={version}
          />
        );
      case 'products':
        return (
          <ProductsScreen
            productId={productId}
            onSelectProduct={setProductId}
            onChanged={bump}
            onOpenUpdates={() => setScreen('updates')}
            version={version}
          />
        );
      case 'updates':
        return <UpdatesScreen onChanged={bump} version={version} />;
      default:
        return (
          <DashboardScreen
            onOpenPart={openPart}
            onOpenProduct={openProduct}
            onOpenUpdates={() => setScreen('updates')}
            onChanged={bump}
            version={version}
          />
        );
    }
  }, [screen, partId, productId, version, bump, openPart, openProduct]);

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <span className="brand__mark" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="20" height="20">
              <path d="M4 18V9l4-3 4 3v9H4zm8 0V6l4-2 4 2v12h-8z" fill="currentColor" />
            </svg>
          </span>
          <span className="brand__name">부품 원가 지능</span>
          <span className="brand__version">R2 B0.1</span>
        </div>
        <nav className="tabs" aria-label="주요 메뉴">
          {TABS.map((tab) => (
            <button
              key={tab.key}
              type="button"
              className={screen === tab.key ? 'tab is-active' : 'tab'}
              onClick={() => setScreen(tab.key)}
              aria-current={screen === tab.key ? 'page' : undefined}
            >
              <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
                <path d={tab.icon} fill="currentColor" />
              </svg>
              {tab.label}
            </button>
          ))}
        </nav>
        <span className="dataset-badge" title="모든 수치는 합성 데이터입니다.">
          합성 데이터
        </span>
      </header>
      <main className="content">{body}</main>
    </div>
  );
}
