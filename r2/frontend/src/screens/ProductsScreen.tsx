import { useEffect, useState } from 'react';
import { api } from '../api';
import type { BomLineInput, ProductDetailResponse, ProductListResponse } from '../api';
import { basisLabel, dayTime, issueLabel, money, percent, price, specText } from '../lib/format';

interface Props {
  productId: string | null;
  onSelectProduct: (productId: string) => void;
  onChanged: () => void;
  version: number;
}

export default function ProductsScreen({ productId, onSelectProduct, onChanged, version }: Props) {
  const [list, setList] = useState<ProductListResponse | null>(null);
  const [detail, setDetail] = useState<ProductDetailResponse | null>(null);
  const [quantities, setQuantities] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api
      .products()
      .then((response) => {
        setList(response);
        if (!productId && response.items.length > 0) {
          onSelectProduct(response.items[0].product_model_id);
        }
      })
      .catch((cause: Error) => setError(cause.message));
  }, [version, productId, onSelectProduct]);

  useEffect(() => {
    setNotice(null);
  }, [productId]);

  useEffect(() => {
    if (!productId) return;
    api
      .productDetail(productId)
      .then((response) => {
        setDetail(response);
        const draft: Record<string, string> = {};
        response.cost.lines.forEach((line) => {
          draft[line.bom_line_id] = String(line.quantity);
        });
        setQuantities(draft);
      })
      .catch((cause: Error) => setError(cause.message));
  }, [productId, version]);

  async function save() {
    if (!detail) return;
    setBusy(true);
    setError(null);
    try {
      const lines: BomLineInput[] = detail.cost.lines.map((line) => ({
        part_id: line.part_id,
        spec_values: line.spec_values,
        quantity: Number(quantities[line.bom_line_id] ?? line.quantity),
        quantity_unit: line.quantity_unit,
        price_mode: line.price_basis === 'contract_fixed' ? 'fixed' : 'auto',
        fixed_unit_price: line.price_basis === 'contract_fixed' ? line.unit_price : null,
        fixed_currency: line.price_basis === 'contract_fixed' ? line.currency : null,
      }));
      const response = await api.saveBom(detail.product.product_model_id, detail.product.revision, lines);
      setDetail({ ...detail, product: response.product, cost: response.cost, previous_cost: response.previous_cost });
      setNotice(
        `BOM을 저장했습니다. 총재료비 ${money(response.previous_cost?.total_material_cost ?? null)} → ${money(response.cost.total_material_cost)}`,
      );
      onChanged();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const cost = detail?.cost;
  const blocked = (cost?.lines ?? []).filter((line) => line.line_cost === null);

  return (
    <div className="screen screen--split">
      <section className="panel panel--list">
        <header className="panel__head">
          <h2>제품 모델</h2>
          <span className="muted">{list?.page.total ?? 0}개</span>
        </header>
        <ul className="productlist">
          {(list?.items ?? []).map((item) => (
            <li
              key={item.product_model_id}
              className={item.product_model_id === productId ? 'is-selected' : undefined}
              onClick={() => onSelectProduct(item.product_model_id)}
            >
              <div>
                <strong>{item.name}</strong>
                <small className="muted">
                  {item.code} · {item.line_count}개 부품
                </small>
              </div>
              <div className="productlist__right">
                <strong className={item.completeness === 'incomplete' ? 'muted' : undefined}>
                  {money(item.total_material_cost, item.currency)}
                </strong>
                {item.completeness === 'complete' && item.delta_pct !== null && (
                  <em className={item.delta_pct >= 0 ? 'delta up' : 'delta down'}>{percent(item.delta_pct)}</em>
                )}
              </div>
            </li>
          ))}
        </ul>
      </section>

      <section className="panel panel--detail">
        {!detail || !cost ? (
          <p className="placeholder">제품 모델을 선택하세요.</p>
        ) : (
          <>
            <header className="detail__head">
              <div>
                <h2>{detail.product.name}</h2>
                <span className="muted">
                  {detail.product.code} · {detail.product.description} · rev {detail.product.revision}
                </span>
              </div>
              <div className="detail__price">
                <span className="muted">총재료비</span>
                <strong data-testid="product-total">{money(cost.total_material_cost, cost.currency)}</strong>
                {detail.previous_cost?.total_material_cost != null && cost.total_material_cost != null && (
                  <small className="muted">
                    이전 {money(detail.previous_cost.total_material_cost, cost.currency)}
                  </small>
                )}
              </div>
            </header>

            {error && <p className="error">{error}</p>}
            {notice && <p className="notice">{notice}</p>}

            {cost.completeness === 'incomplete' && (
              <div className="banner banner--warn" data-testid="incomplete-banner">
                <strong>총재료비를 확정할 수 없습니다</strong>
                <span>
                  {blocked.length}개 라인의 가격 근거가 없습니다:{' '}
                  {blocked
                    .map((line) => `${line.part_name}(${line.issues.map((issue) => issueLabel[issue] ?? issue).join(', ')})`)
                    .join(' / ')}
                </span>
              </div>
            )}

            <div className="row row--end">
              <button type="button" className="btn btn--primary" onClick={save} disabled={busy}>
                BOM 저장 · 재계산
              </button>
              <a className="btn" href={api.productExportUrl(detail.product.product_model_id)}>
                Excel 내보내기
              </a>
            </div>

            <div className="scroll">
              <table className="table">
                <thead>
                  <tr>
                    <th>부품</th>
                    <th>사양</th>
                    <th className="num">수량</th>
                    <th className="num">단가</th>
                    <th className="num">재료비</th>
                    <th>근거</th>
                  </tr>
                </thead>
                <tbody>
                  {cost.lines.map((line) => (
                    <tr key={line.bom_line_id} className={line.line_cost === null ? 'is-blocked' : undefined}>
                      <td>
                        <strong>{line.part_name}</strong>
                        <small className="muted">{line.part_id}</small>
                      </td>
                      <td className="spec">{specText(line.spec_values)}</td>
                      <td className="num">
                        <input
                          className="qty"
                          type="number"
                          min="0"
                          step="any"
                          value={quantities[line.bom_line_id] ?? ''}
                          onChange={(event) =>
                            setQuantities({ ...quantities, [line.bom_line_id]: event.target.value })
                          }
                          aria-label={`${line.part_name} 수량`}
                        />
                        <small className="muted">{line.quantity_unit}</small>
                      </td>
                      <td className="num">{price(line.unit_price)}</td>
                      <td className="num">
                        {line.line_cost === null ? <span className="chip chip--warn">산출 불가</span> : money(line.line_cost, line.currency)}
                      </td>
                      <td>
                        <span
                          className={`chip ${
                            line.price_basis === 'confirmed'
                              ? 'chip--ok'
                              : line.price_basis === 'contract_fixed'
                                ? 'chip--fixed'
                                : line.price_basis === 'needs_review'
                                  ? 'chip--warn'
                                  : 'chip--info'
                          }`}
                        >
                          {basisLabel[line.price_basis]}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
                <tfoot>
                  <tr>
                    <td colSpan={4}>총재료비</td>
                    <td className="num" colSpan={2}>
                      <strong>{money(cost.total_material_cost, cost.currency)}</strong>
                    </td>
                  </tr>
                </tfoot>
              </table>
            </div>
            <footer className="foot muted">
              계산 시각 {dayTime(cost.computed_at)} · 부품별 구성비는 이 모델의 재료비 합계를 분모로 합니다.
            </footer>
          </>
        )}
      </section>
    </div>
  );
}
