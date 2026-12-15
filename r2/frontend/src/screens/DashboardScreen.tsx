import { useEffect, useState } from 'react';
import { api } from '../api';
import type { DashboardResponse, ProductCostDelta, ScenarioListResponse } from '../api';
import { CostBars, CostDonut, TrendChart } from '../components/charts';
import { money, percent, reasonLabel } from '../lib/format';

interface Props {
  onOpenPart: (partId: string) => void;
  onOpenProduct: (productId: string) => void;
  onOpenUpdates: () => void;
  onChanged: () => void;
  version: number;
}

export default function DashboardScreen({ onOpenPart, onOpenProduct, onOpenUpdates, onChanged, version }: Props) {
  const [data, setData] = useState<DashboardResponse | null>(null);
  const [scenarios, setScenarios] = useState<ScenarioListResponse | null>(null);
  const [scenarioId, setScenarioId] = useState<string>('');
  const [modelId, setModelId] = useState<string>('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [affected, setAffected] = useState<ProductCostDelta[]>([]);

  useEffect(() => {
    let alive = true;
    Promise.all([api.dashboard(modelId || undefined), api.scenarios()])
      .then(([dashboard, scenarioList]) => {
        if (!alive) return;
        setData(dashboard);
        setScenarios(scenarioList);
        if (!scenarioId && scenarioList.items.length > 0) {
          setScenarioId(scenarioList.items[0].scenario_id);
        }
        if (!modelId && dashboard.cost_composition) {
          setModelId(dashboard.cost_composition.product_model_id);
        }
      })
      .catch((cause: Error) => alive && setError(cause.message));
    return () => {
      alive = false;
    };
  }, [version, modelId, scenarioId]);

  async function stage() {
    setBusy(true);
    setError(null);
    try {
      const result = await api.stageScenario(scenarioId);
      setScenarios((current) =>
        current
          ? {
              ...current,
              pending: { pending: true, label: result.name, rows: result.staged },
            }
          : current,
      );
      setAffected([]);
      setNotice(`${result.name}: ${result.staged}건을 대기열에 추가했습니다. 아래 '가격 갱신'을 누르세요.`);
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function cancelPending() {
    setBusy(true);
    setError(null);
    try {
      await api.clearPending();
      setScenarios(await api.scenarios());
      setNotice('대기 중인 샘플 가격을 비웠습니다. 반영하지 않았습니다.');
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function refresh() {
    setBusy(true);
    setError(null);
    try {
      const result = await api.refresh();
      const [dashboard, scenarioList] = await Promise.all([
        api.dashboard(modelId || undefined),
        api.scenarios(),
      ]);
      setData(dashboard);
      setScenarios(scenarioList);
      setAffected(result.affected);
      setNotice(
        result.affected.length > 0
          ? `${result.event.message} — ${result.affected.length}개 모델 재료비가 바뀌었습니다.`
          : `${result.event.message} — 변경된 모델이 없습니다.`,
      );
      onChanged();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  if (!data) {
    return <div className="placeholder">{error ? `불러오지 못했습니다: ${error}` : '불러오는 중…'}</div>;
  }

  const { summary } = data;
  const pending = scenarios?.pending.pending ?? false;

  return (
    <div className="screen">
      <section className="kpis">
        <Kpi label="관리 부품" value={summary.managed_parts.toLocaleString('ko-KR')} unit="종" />
        <Kpi label="제품 모델" value={String(summary.product_models)} unit="개" />
        <Kpi label="신규 가격 실적" value={String(summary.new_price_observations_7d)} unit="건 / 7일" />
        <Kpi
          label="최근 재료비 변동"
          value={summary.recent_cost_change_pct === null ? '—' : percent(summary.recent_cost_change_pct)}
          tone={summary.recent_cost_change_pct === null ? 'flat' : summary.recent_cost_change_pct >= 0 ? 'up' : 'down'}
        />
        <Kpi
          label="확인 필요 부품"
          value={String(summary.attention_parts)}
          unit="건"
          tone={summary.attention_parts > 0 ? 'warn' : 'flat'}
        />
        <div className="kpis__action">
          <label className="fieldfield">
            <span>샘플 가격 시나리오</span>
            <select value={scenarioId} onChange={(event) => setScenarioId(event.target.value)}>
              {(scenarios?.items ?? []).map((scenario) => (
                <option key={scenario.scenario_id} value={scenario.scenario_id}>
                  {scenario.name}
                </option>
              ))}
            </select>
          </label>
          {scenarios?.items.find((item) => item.scenario_id === scenarioId)?.description && (
            <small className="muted ellipsis" title={scenarios?.items.find((item) => item.scenario_id === scenarioId)?.description}>
              {scenarios?.items.find((item) => item.scenario_id === scenarioId)?.description}
            </small>
          )}
          <div className="row">
            <button type="button" className="btn" onClick={stage} disabled={busy || !scenarioId}>
              샘플 가격 추가
            </button>
            <button
              type="button"
              className="btn btn--primary"
              onClick={refresh}
              disabled={busy}
              data-testid="refresh-button"
            >
              가격 갱신
            </button>
          </div>
          {pending && (
            <small className="pending">
              대기 중: {scenarios?.pending.label} {scenarios?.pending.rows}건{' '}
              <button type="button" className="link" onClick={cancelPending} disabled={busy}>
                대기 취소
              </button>
            </small>
          )}
        </div>
      </section>

      {notice && <p className="notice">{notice}</p>}
      {error && <p className="error">{error}</p>}
      {affected.length > 0 && (
        <ul className="affected">
          {affected.map((delta) => (
            <li key={delta.product_model_id}>
              <button type="button" className="link" onClick={() => onOpenProduct(delta.product_model_id)}>
                {delta.product_name}
              </button>
              <span>{money(delta.before_total)} → </span>
              <strong>{money(delta.after_total)}</strong>
              {delta.delta_pct !== null && (
                <em className={delta.delta_pct >= 0 ? 'delta up' : 'delta down'}>{percent(delta.delta_pct)}</em>
              )}
            </li>
          ))}
          <li>
            <button type="button" className="link" onClick={onOpenUpdates}>
              복원 · 상세 보기 →
            </button>
          </li>
        </ul>
      )}

      <section className="grid grid--2">
        <div className="card">
          <header className="card__head">
            <h2>제품별 총재료비</h2>
            <span className="muted">단위: 원</span>
          </header>
          <CostBars bars={data.product_costs} />
        </div>

        <div className="card">
          <header className="card__head">
            <h2>부품 비용 구성</h2>
            <select
              value={modelId}
              onChange={(event) => setModelId(event.target.value)}
              aria-label="구성 볼 제품 모델"
            >
              {data.product_costs.map((bar) => (
                <option key={bar.product_model_id} value={bar.product_model_id}>
                  {bar.name}
                </option>
              ))}
            </select>
          </header>
          {data.cost_composition ? (
            <>
              <CostDonut
                slices={data.cost_composition.slices}
                total={data.cost_composition.total_material_cost}
              />
              <p className="foot muted label">
                이 모델 재료비 합계를 분모로 한 구성비입니다 · 업무 원가율(Cost Ratio)은 분모가 정해지지 않아 산출하지
                않습니다.
              </p>
            </>
          ) : (
            <p className="empty">이 모델은 가격 근거가 부족해 구성을 표시할 수 없습니다.</p>
          )}
        </div>
      </section>

      <section className="grid grid--3">
        <div className="card">
          <header className="card__head">
            <h2>신규 가격 실적</h2>
            <span className="muted">최근 30일</span>
          </header>
          <TrendChart points={data.observation_trend} />
        </div>

        <div className="card">
          <header className="card__head">
            <h2>가격 변동 상위</h2>
            <span className="muted">동일 사양 최근 2회</span>
          </header>
          <ul className="list">
            {data.price_change_top_parts.length === 0 && <li className="empty">변동 없음</li>}
            {data.price_change_top_parts.map((row) => (
              <li key={row.part_id}>
                <button type="button" className="link" onClick={() => onOpenPart(row.part_id)}>
                  {row.name}
                </button>
                <span className="muted">
                  {money(row.previous_price, row.currency)} → {money(row.latest_price, row.currency)}
                </span>
                <em className={row.change_pct >= 0 ? 'delta up' : 'delta down'}>{percent(row.change_pct)}</em>
              </li>
            ))}
          </ul>
        </div>

        <div className="card">
          <header className="card__head">
            <h2>갱신이 필요한 부품</h2>
            <span className="muted">가격 근거 · 노후</span>
          </header>
          <ul className="list">
            {data.attention_parts.length === 0 && <li className="empty">없음</li>}
            {data.attention_parts.map((row) => (
              <li key={row.part_id}>
                <button type="button" className="link" onClick={() => onOpenPart(row.part_id)}>
                  {row.name}
                </button>
                <span className="chip chip--warn">{reasonLabel[row.reason] ?? row.reason}</span>
                <span className="muted ellipsis" title={row.detail}>
                  {row.detail}
                </span>
              </li>
            ))}
          </ul>
        </div>
      </section>
    </div>
  );
}

function Kpi({
  label,
  value,
  unit,
  tone = 'flat',
}: {
  label: string;
  value: string;
  unit?: string;
  tone?: 'up' | 'down' | 'warn' | 'flat';
}) {
  return (
    <div className={`kpi kpi--${tone}`}>
      <span className="kpi__label">{label}</span>
      <strong className="kpi__value">
        {value}
        {unit && <small>{unit}</small>}
      </strong>
    </div>
  );
}
