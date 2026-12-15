import { useEffect, useMemo, useState } from 'react';
import { api } from '../api';
import type { UpdateDetailResponse, UpdateListResponse } from '../api';
import { dayTime, kindLabel, money, percent, statusLabel } from '../lib/format';

interface Props {
  onChanged: () => void;
  version: number;
}

const FILTERS: { key: string; label: string; kinds: string[] }[] = [
  { key: 'all', label: '전체', kinds: [] },
  { key: 'price', label: '가격', kinds: ['price_register', 'price_revise', 'price_bulk', 'price_import', 'price_void', 'pricing_refresh'] },
  { key: 'bom', label: 'BOM', kinds: ['bom_change'] },
  { key: 'restore', label: '복원', kinds: ['restore'] },
];

export default function UpdatesScreen({ onChanged, version }: Props) {
  const [list, setList] = useState<UpdateListResponse | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<UpdateDetailResponse | null>(null);
  const [filter, setFilter] = useState('all');
  const [reason, setReason] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api
      .updates()
      .then((response) => {
        setList(response);
        if (!selected && response.items.length > 0) setSelected(response.items[0].update_id);
      })
      .catch((cause: Error) => setError(cause.message));
  }, [version, selected]);

  useEffect(() => {
    if (!selected) return;
    setReason('');
    api
      .updateDetail(selected)
      .then(setDetail)
      .catch((cause: Error) => setError(cause.message));
  }, [selected, version]);

  const items = useMemo(() => {
    const all = list?.items ?? [];
    const chosen = FILTERS.find((item) => item.key === filter);
    if (!chosen || chosen.kinds.length === 0) return all;
    return all.filter((item) => chosen.kinds.includes(item.kind));
  }, [list, filter]);

  async function restore() {
    if (!detail) return;
    setBusy(true);
    setError(null);
    try {
      const result = await api.restore(detail.event.update_id, reason.trim() || '갱신 이력 화면에서 복원');
      setNotice(
        `이전 상태로 복원했습니다. ${result.affected.length}개 모델이 원래 금액으로 돌아갔습니다. 복원 기록이 새 이력으로 추가되었습니다.`,
      );
      setReason('');
      setSelected(result.event.update_id);
      onChanged();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="screen screen--split">
      <section className="panel panel--list">
        <header className="panel__head">
          <h2>갱신 이력</h2>
          <span className="muted">{list?.page.total ?? 0}건</span>
        </header>
        <div className="panel__actions">
          <select value={filter} onChange={(event) => setFilter(event.target.value)} aria-label="이력 종류">
            {FILTERS.map((item) => (
              <option key={item.key} value={item.key}>
                {item.label}
              </option>
            ))}
          </select>
        </div>
        <ul className="updatelist">
          {items.map((item) => (
            <li
              key={item.update_id}
              className={item.update_id === selected ? 'is-selected' : undefined}
              onClick={() => {
                setNotice(null);
                setSelected(item.update_id);
              }}
            >
              <div>
                <strong>{kindLabel[item.kind] ?? item.kind}</strong>
                <small className="muted">
                  {dayTime(item.at)} · {item.part_count}개 부품 · 영향 {item.affected_count}개
                </small>
              </div>
              <div className="updatelist__right">
                <span
                  className={`chip ${
                    item.status === 'succeeded' ? 'chip--ok' : item.status === 'rolled_back' ? 'chip--muted' : 'chip--warn'
                  }`}
                >
                  {statusLabel[item.status] ?? item.status}
                </span>
                {item.net_delta_amount !== null && (
                  <em className={item.net_delta_amount >= 0 ? 'delta up' : 'delta down'}>
                    {money(item.net_delta_amount)}
                  </em>
                )}
              </div>
            </li>
          ))}
          {list && items.length === 0 && <li className="empty">해당하는 갱신 기록이 없습니다.</li>}
        </ul>
      </section>

      <section className="panel panel--detail">
        {!detail ? (
          <p className="placeholder">갱신 항목을 선택하세요.</p>
        ) : (
          <>
            <header className="detail__head">
              <div>
                <h2>{kindLabel[detail.event.kind] ?? detail.event.kind}</h2>
                <span className="muted">
                  {detail.event.update_id} · {dayTime(detail.event.at)} · {detail.event.message}
                </span>
              </div>
              <div className="detail__price">
                <span className="muted">영향 제품</span>
                <strong>{detail.event.affected.length}개</strong>
                <small className="muted">
                  {detail.restorable ? '복원 가능' : detail.event.status === 'rolled_back' ? '복원됨' : '복원 정보 없음'}
                </small>
              </div>
            </header>

            {error && <p className="error">{error}</p>}
            {notice && <p className="notice">{notice}</p>}

            <div className="restorebar">
              <input
                value={reason}
                onChange={(event) => setReason(event.target.value)}
                placeholder="복원 사유 (선택)"
                aria-label="복원 사유"
              />
              <button
                type="button"
                className="btn btn--primary"
                onClick={restore}
                disabled={busy || !detail.restorable}
                data-testid="restore-button"
              >
                이전 상태 복원
              </button>
            </div>

            <div className="scroll">
              <table className="table" data-testid="affected-table">
                <thead>
                  <tr>
                    <th>제품 모델</th>
                    <th className="num">갱신 전</th>
                    <th className="num">갱신 후</th>
                    <th className="num">변동</th>
                    <th className="num">변동률</th>
                  </tr>
                </thead>
                <tbody>
                  {detail.event.affected.map((delta) => (
                    <tr key={delta.product_model_id}>
                      <td>{delta.product_name}</td>
                      <td className="num">{money(delta.before_total, delta.currency)}</td>
                      <td className="num">{money(delta.after_total, delta.currency)}</td>
                      <td className="num">
                        {delta.delta_amount === null ? '—' : money(delta.delta_amount, delta.currency)}
                      </td>
                      <td className="num">
                        {delta.delta_pct === null ? (
                          '—'
                        ) : (
                          <em className={delta.delta_pct >= 0 ? 'delta up' : 'delta down'}>{percent(delta.delta_pct)}</em>
                        )}
                      </td>
                    </tr>
                  ))}
                  {detail.event.affected.length === 0 && (
                    <tr>
                      <td colSpan={5} className="empty">
                        재료비가 바뀐 제품 모델이 없습니다.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>

            <h3>스냅샷 · 라인 상세</h3>
            {detail.before.length === 0 && <p className="muted small">이 갱신에는 스냅샷이 없습니다.</p>}
            <div className="grid grid--2">
              {detail.before.map((snapshot) => {
                const after = detail.after.find((item) => item.product_model_id === snapshot.product_model_id);
                return (
                  <div className="card card--flat" key={snapshot.snapshot_id}>
                    <header className="card__head">
                      <h3>{snapshot.product_model_id} 라인</h3>
                      <span className="muted">
                        {snapshot.lines.length}개 부품 · {snapshot.completeness === 'complete' ? '완전' : '불완전'}
                      </span>
                    </header>
                    <table className="table table--compact">
                      <thead>
                        <tr>
                          <th>부품</th>
                          <th className="num">갱신 전</th>
                          <th className="num">갱신 후</th>
                        </tr>
                      </thead>
                      <tbody>
                        {snapshot.lines.map((line) => {
                          const next = after?.lines.find((item) => item.bom_line_id === line.bom_line_id);
                          const changed = next && next.line_cost !== line.line_cost;
                          return (
                            <tr key={line.bom_line_id} className={changed ? 'is-changed' : undefined}>
                              <td>{line.part_name}</td>
                              <td className="num">{money(line.line_cost, line.currency)}</td>
                              <td className="num">{money(next?.line_cost ?? null, line.currency)}</td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                    <footer className="foot muted">
                      갱신 전 {money(snapshot.total_material_cost, snapshot.currency)} → 갱신 후{' '}
                      {money(after?.total_material_cost ?? null, snapshot.currency)}
                    </footer>
                  </div>
                );
              })}
            </div>
          </>
        )}
      </section>
    </div>
  );
}
