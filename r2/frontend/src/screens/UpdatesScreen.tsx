import { useEffect, useState } from 'react';
import { api } from '../api';
import type { UpdateDetailResponse, UpdateListResponse } from '../api';
import { dayTime, kindLabel, money, percent, statusLabel } from '../lib/format';

interface Props {
  onChanged: () => void;
  version: number;
}

export default function UpdatesScreen({ onChanged, version }: Props) {
  const [list, setList] = useState<UpdateListResponse | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [detail, setDetail] = useState<UpdateDetailResponse | null>(null);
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
    setNotice(null);
    api
      .updateDetail(selected)
      .then(setDetail)
      .catch((cause: Error) => setError(cause.message));
  }, [selected, version]);

  async function restore() {
    if (!detail) return;
    setBusy(true);
    setError(null);
    try {
      const result = await api.restore(detail.event.update_id, '갱신 이력 화면에서 복원');
      setNotice(`이전 상태로 복원했습니다. ${result.affected.length}개 모델이 원래 금액으로 돌아갔습니다.`);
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
        <ul className="updatelist">
          {(list?.items ?? []).map((item) => (
            <li
              key={item.update_id}
              className={item.update_id === selected ? 'is-selected' : undefined}
              onClick={() => setSelected(item.update_id)}
            >
              <div>
                <strong>{kindLabel[item.kind] ?? item.kind}</strong>
                <small className="muted">
                  {dayTime(item.at)} · {item.part_count}개 부품
                </small>
              </div>
              <div className="updatelist__right">
                <span className={`chip ${item.status === 'succeeded' ? 'chip--ok' : item.status === 'rolled_back' ? 'chip--muted' : 'chip--warn'}`}>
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
          {list && list.items.length === 0 && <li className="empty">아직 갱신 기록이 없습니다.</li>}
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
              </div>
            </header>

            {error && <p className="error">{error}</p>}
            {notice && <p className="notice">{notice}</p>}

            <div className="row row--end">
              <button
                type="button"
                className="btn btn--primary"
                onClick={restore}
                disabled={busy || !detail.restorable}
              >
                이전 상태 복원
              </button>
            </div>

            <div className="scroll">
              <table className="table">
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
                      <td className="num">{delta.delta_amount === null ? '—' : money(delta.delta_amount, delta.currency)}</td>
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

            {detail.before.length > 0 && (
              <div className="grid grid--2">
                {detail.before.map((snapshot) => {
                  const after = detail.after.find((item) => item.product_model_id === snapshot.product_model_id);
                  return (
                    <div className="card card--flat" key={snapshot.snapshot_id}>
                      <header className="card__head">
                        <h3>{snapshot.product_model_id} 라인 상세</h3>
                        <span className="muted">{snapshot.lines.length}개 부품</span>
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
                            const changed = next && next.unit_price !== line.unit_price;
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
                    </div>
                  );
                })}
              </div>
            )}
          </>
        )}
      </section>
    </div>
  );
}
