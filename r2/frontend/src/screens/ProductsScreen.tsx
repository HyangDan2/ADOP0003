import { useEffect, useState } from 'react';
import { api } from '../api';
import type {
  BomLineCost,
  BomLineInput,
  MaterialCost,
  Part,
  PartDetailResponse,
  ProductDetailResponse,
  ProductListResponse,
  ProductModel,
  UpdateEvent,
} from '../api';
import Drawer from '../components/Drawer';
import PartPicker from '../components/PartPicker';
import SpecFields from '../components/SpecFields';
import { basisLabel, dayTime, issueLabel, money, percent, price, specText } from '../lib/format';
import { initialSpec, missingRequired, specPayload, type SpecDraft } from '../lib/spec';

interface Props {
  productId: string | null;
  onSelectProduct: (productId: string) => void;
  onChanged: () => void;
  onOpenUpdates: () => void;
  version: number;
}

interface DraftLine {
  key: string;
  bom_line_id: string | null;
  part_id: string;
  part_code: string;
  part_name: string;
  spec: SpecDraft;
  quantity: string;
  quantity_unit: string;
  price_mode: 'auto' | 'fixed';
  fixed_unit_price: string;
  fixed_currency: string;
  note: string;
  cost: BomLineCost | null;
}

let sequence = 0;
function nextKey(): string {
  sequence += 1;
  return `line-${sequence}`;
}

function draftsFromCost(cost: MaterialCost, parts: Record<string, Part>): DraftLine[] {
  return cost.lines.map((line) => {
    const part = parts[line.part_id];
    return {
      key: nextKey(),
      bom_line_id: line.bom_line_id,
      part_id: line.part_id,
      part_code: part?.code ?? line.part_id,
      part_name: line.part_name,
      spec: initialSpec(part?.spec_definitions ?? [], line.spec_values),
      quantity: String(line.quantity),
      quantity_unit: line.quantity_unit,
      price_mode: line.price_basis === 'contract_fixed' ? 'fixed' : 'auto',
      fixed_unit_price:
        line.price_basis === 'contract_fixed' && line.unit_price !== null ? String(line.unit_price) : '',
      fixed_currency: line.price_basis === 'contract_fixed' ? line.currency : part?.default_currency ?? 'KRW',
      note: '',
      cost: line,
    };
  });
}

function labelsOf(part: Part | undefined): Record<string, string> {
  const labels: Record<string, string> = {};
  part?.spec_definitions.forEach((definition) => {
    labels[definition.key] = definition.label;
  });
  return labels;
}

export default function ProductsScreen({ productId, onSelectProduct, onChanged, onOpenUpdates, version }: Props) {
  const [list, setList] = useState<ProductListResponse | null>(null);
  const [detail, setDetail] = useState<ProductDetailResponse | null>(null);
  const [parts, setParts] = useState<Record<string, Part>>({});
  const [drafts, setDrafts] = useState<DraftLine[]>([]);
  const [dirty, setDirty] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [restorable, setRestorable] = useState<UpdateEvent | null>(null);
  const [busy, setBusy] = useState(false);
  const [picker, setPicker] = useState(false);
  const [editing, setEditing] = useState<DraftLine | null>(null);
  const [creating, setCreating] = useState(false);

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
    setRestorable(null);
    setDirty(false);
  }, [productId]);

  useEffect(() => {
    if (!productId) return;
    let alive = true;
    api
      .productDetail(productId)
      .then(async (response) => {
        if (!alive) return;
        const known = { ...parts };
        const missing = Array.from(new Set(response.cost.lines.map((line) => line.part_id))).filter(
          (id) => !known[id],
        );
        const fetched = await Promise.all(
          missing.map((id) => api.partDetail(id).then((item: PartDetailResponse) => item.part)),
        );
        if (!alive) return;
        for (const part of fetched) known[part.part_id] = part;
        setParts(known);
        setDetail(response);
        setDrafts(draftsFromCost(response.cost, known));
      })
      .catch((cause: Error) => alive && setError(cause.message));
    return () => {
      alive = false;
    };
    // `parts` is a cache filled by this effect; it is deliberately not a dependency.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [productId, version]);

  function mutate(key: string, patch: Partial<DraftLine>) {
    setDrafts((current) => current.map((line) => (line.key === key ? { ...line, ...patch } : line)));
    setDirty(true);
  }

  async function startNewLine(partId: string) {
    setPicker(false);
    setError(null);
    try {
      const [partDetail, table] = await Promise.all([api.partDetail(partId), api.priceTable(partId)]);
      const part = partDetail.part;
      setParts((current) => ({ ...current, [part.part_id]: part }));
      setEditing({
        key: nextKey(),
        bom_line_id: null,
        part_id: part.part_id,
        part_code: part.code,
        part_name: part.name,
        spec: initialSpec(part.spec_definitions, table.rows[0]?.spec_values ?? null),
        quantity: '1',
        quantity_unit: part.default_price_unit,
        price_mode: 'auto',
        fixed_unit_price: '',
        fixed_currency: part.default_currency,
        note: '',
        cost: null,
      });
    } catch (cause) {
      setError((cause as Error).message);
    }
  }

  function applyLine(applied: DraftLine) {
    setDrafts((current) =>
      current.some((line) => line.key === applied.key)
        ? current.map((line) => (line.key === applied.key ? applied : line))
        : [...current, applied],
    );
    setEditing(null);
    setDirty(true);
  }

  function removeLine(key: string) {
    setDrafts((current) => current.filter((line) => line.key !== key));
    setDirty(true);
  }

  function toPayload(line: DraftLine): BomLineInput | string {
    const part = parts[line.part_id];
    const definitions = part?.spec_definitions ?? [];
    const missing = missingRequired(definitions, line.spec);
    if (missing.length > 0) return `${line.part_name}: 사양을 입력하세요 — ${missing.join(', ')}`;
    const values = specPayload(definitions, line.spec);
    if (Object.keys(values).length === 0) return `${line.part_name}: 사양 값을 입력하세요.`;
    const quantity = Number(line.quantity);
    if (!Number.isFinite(quantity) || quantity <= 0) return `${line.part_name}: 수량은 0보다 커야 합니다.`;
    if (line.price_mode === 'fixed') {
      const fixed = Number(line.fixed_unit_price);
      if (!Number.isFinite(fixed) || fixed <= 0) return `${line.part_name}: 고정 단가를 입력하세요.`;
      if (!line.note.trim()) return `${line.part_name}: 고정 단가는 출처(계약·견적)를 적어야 합니다.`;
      return {
        part_id: line.part_id,
        spec_values: values,
        quantity,
        quantity_unit: line.quantity_unit,
        price_mode: 'fixed',
        fixed_unit_price: fixed,
        fixed_currency: line.fixed_currency,
        note: line.note.trim(),
      };
    }
    return {
      part_id: line.part_id,
      spec_values: values,
      quantity,
      quantity_unit: line.quantity_unit,
      price_mode: 'auto',
      fixed_unit_price: null,
      fixed_currency: null,
      note: line.note.trim(),
    };
  }

  async function save() {
    if (!detail) return;
    setError(null);
    setNotice(null);
    const payload: BomLineInput[] = [];
    for (const line of drafts) {
      const built = toPayload(line);
      if (typeof built === 'string') {
        setError(built);
        return;
      }
      payload.push(built);
    }
    setBusy(true);
    try {
      const response = await api.saveBom(detail.product.product_model_id, detail.product.revision, payload);
      const next: ProductDetailResponse = {
        ...detail,
        product: response.product,
        cost: response.cost,
        previous_cost: response.previous_cost,
      };
      setDetail(next);
      setDrafts(draftsFromCost(response.cost, parts));
      setDirty(false);
      setRestorable(response.update);
      setNotice(
        `BOM을 저장했습니다. 총재료비 ${money(response.previous_cost?.total_material_cost ?? null)} → ${money(
          response.cost.total_material_cost,
        )}`,
      );
      onChanged();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function undo() {
    if (!restorable) return;
    setBusy(true);
    setError(null);
    try {
      const response = await api.restore(restorable.update_id, '제품 모델에서 BOM 변경 취소');
      setNotice(`BOM 변경을 취소했습니다. ${response.affected.length}개 모델이 이전 구성으로 돌아갔습니다.`);
      setRestorable(null);
      setDirty(false);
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
        <div className="panel__actions">
          <button
            type="button"
            className="btn btn--ghost"
            onClick={() => setCreating(true)}
            data-testid="open-model-create"
          >
            + 새 모델
          </button>
        </div>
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
        {creating && (
          <CreateModelPanel
            onClose={() => setCreating(false)}
            onCreated={(product) => {
              setCreating(false);
              setNotice(`${product.name}(${product.code}) 모델을 만들었습니다. 부품을 추가하세요.`);
              onChanged();
              onSelectProduct(product.product_model_id);
            }}
          />
        )}
        {!detail || !cost ? (
          <p className="placeholder">제품 모델을 선택하세요.</p>
        ) : (
          <>
            <header className="detail__head">
              <div>
                <h2>{detail.product.name}</h2>
                <span className="muted">
                  {detail.product.code} · {detail.product.description} · rev {detail.product.revision}
                  {dirty && <em className="dirty"> 저장하지 않은 변경</em>}
                </span>
              </div>
              <div className="detail__price">
                <span className="muted">총재료비 (저장된 계산)</span>
                <strong data-testid="product-total">{money(cost.total_material_cost, cost.currency)}</strong>
                {detail.previous_cost?.total_material_cost != null && cost.total_material_cost != null && (
                  <small className="muted">이전 {money(detail.previous_cost.total_material_cost, cost.currency)}</small>
                )}
              </div>
            </header>

            {error && <p className="error">{error}</p>}
            {notice && (
              <div className="notice notice--row">
                <span>
                  {notice}{' '}
                  <button type="button" className="link" onClick={onOpenUpdates}>
                    이력 보기
                  </button>
                </span>
                {restorable && (
                  <button type="button" className="btn btn--ghost btn--tiny" onClick={undo} disabled={busy}>
                    변경 취소(복원)
                  </button>
                )}
              </div>
            )}

            {cost.completeness === 'incomplete' && (
              <div className="banner banner--warn" data-testid="incomplete-banner">
                <strong>총재료비를 확정할 수 없습니다</strong>
                <span>
                  {blocked.length}개 라인의 가격 근거가 없습니다:{' '}
                  {blocked
                    .map(
                      (line) =>
                        `${line.part_name}(${line.issues.map((issue) => issueLabel[issue] ?? issue).join(', ')})`,
                    )
                    .join(' / ')}
                </span>
              </div>
            )}

            <div className="row row--end">
              <button type="button" className="btn" onClick={() => setPicker(true)} data-testid="add-line">
                + 부품 추가
              </button>
              <button
                type="button"
                className="btn btn--primary"
                onClick={save}
                disabled={busy}
                data-testid="save-bom"
              >
                BOM 저장 · 재계산
              </button>
              <a className="btn" href={api.productExportUrl(detail.product.product_model_id)}>
                Excel 내보내기
              </a>
            </div>

            <div className="scroll">
              <table className="table table--bom" data-testid="bom-table">
                <thead>
                  <tr>
                    <th>부품</th>
                    <th>사양</th>
                    <th className="num">수량</th>
                    <th>단가 근거</th>
                    <th className="num">단가</th>
                    <th className="num">재료비</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {drafts.map((line) => {
                    const part = parts[line.part_id];
                    const specs = specPayload(part?.spec_definitions ?? [], line.spec);
                    return (
                      <tr
                        key={line.key}
                        className={line.cost && line.cost.line_cost === null ? 'is-blocked' : undefined}
                      >
                        <td>
                          <strong>{line.part_name}</strong>
                          <small className="muted">{line.part_code}</small>
                        </td>
                        <td className="spec">
                          <button type="button" className="link spec__edit" onClick={() => setEditing(line)}>
                            {Object.keys(specs).length > 0
                              ? specText(specs, labelsOf(part))
                              : '사양 입력 필요 — 눌러서 수정'}
                          </button>
                        </td>
                        <td className="num">
                          <input
                            className="qty"
                            type="number"
                            min="0"
                            step="any"
                            value={line.quantity}
                            onChange={(event) => mutate(line.key, { quantity: event.target.value })}
                            aria-label={`${line.part_name} 수량`}
                          />
                          <small className="muted">{line.quantity_unit}</small>
                        </td>
                        <td>
                          <span
                            className={`chip ${
                              (line.price_mode === 'fixed' ? 'contract_fixed' : line.cost?.price_basis) === 'confirmed'
                                ? 'chip--ok'
                                : (line.price_mode === 'fixed' ? 'contract_fixed' : line.cost?.price_basis) ===
                                    'contract_fixed'
                                  ? 'chip--fixed'
                                  : (line.price_mode === 'fixed' ? 'contract_fixed' : line.cost?.price_basis) ===
                                      'needs_review'
                                    ? 'chip--warn'
                                    : 'chip--info'
                            }`}
                          >
                            {line.price_mode === 'fixed'
                              ? '고정 단가'
                              : line.cost
                                ? basisLabel[line.cost.price_basis]
                                : '저장 후 판정'}
                          </span>
                          {line.price_mode === 'fixed' && (
                            <small className="muted">{line.note || '출처 미입력'}</small>
                          )}
                        </td>
                        <td className="num">{price(line.cost?.unit_price ?? null)}</td>
                        <td className="num">
                          {line.cost === null ? (
                            <span className="muted">저장 후 계산</span>
                          ) : line.cost.line_cost === null ? (
                            <span className="chip chip--warn">산출 불가</span>
                          ) : (
                            money(line.cost.line_cost, line.cost.currency)
                          )}
                        </td>
                        <td className="nowrap">
                          <button
                            type="button"
                            className="btn btn--ghost btn--tiny"
                            onClick={() => setEditing(line)}
                            aria-label={`${line.part_name} 라인 수정`}
                          >
                            수정
                          </button>
                          <button
                            type="button"
                            className="btn btn--ghost btn--tiny"
                            onClick={() => removeLine(line.key)}
                            aria-label={`${line.part_name} 라인 삭제`}
                          >
                            ×
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                  {drafts.length === 0 && (
                    <tr>
                      <td colSpan={7} className="empty">
                        부품이 없습니다. `+ 부품 추가`로 BOM을 구성하세요.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
            <div className="bomtotal">
              <span>총재료비</span>
              <strong data-testid="bom-total">{money(cost.total_material_cost, cost.currency)}</strong>
            </div>
            <footer className="foot muted">
              계산 시각 {dayTime(cost.computed_at)} · 부품별 구성비는 이 모델의 재료비 합계를 분모로 합니다. 수량·사양을
              고친 뒤 저장하면 서버가 다시 계산한 값을 그대로 표시합니다.
            </footer>
          </>
        )}
      </section>

      {picker && <PartPicker onPick={startNewLine} onClose={() => setPicker(false)} />}
      {editing && (
        <LineEditor
          line={editing}
          part={parts[editing.part_id]}
          onApply={applyLine}
          onClose={() => setEditing(null)}
        />
      )}
    </div>
  );
}

function LineEditor({
  line,
  part,
  onApply,
  onClose,
}: {
  line: DraftLine;
  part: Part | undefined;
  onApply: (line: DraftLine) => void;
  onClose: () => void;
}) {
  const [draft, setDraft] = useState<DraftLine>(line);
  const [error, setError] = useState<string | null>(null);
  const definitions = part?.spec_definitions ?? [];

  function apply() {
    const missing = missingRequired(definitions, draft.spec);
    if (missing.length > 0) {
      setError(`필수 사양을 입력하세요: ${missing.join(', ')}`);
      return;
    }
    if (Object.keys(specPayload(definitions, draft.spec)).length === 0) {
      setError('사양 값을 입력하세요.');
      return;
    }
    const quantity = Number(draft.quantity);
    if (!Number.isFinite(quantity) || quantity <= 0) {
      setError('수량은 0보다 커야 합니다.');
      return;
    }
    if (draft.price_mode === 'fixed') {
      const fixed = Number(draft.fixed_unit_price);
      if (!Number.isFinite(fixed) || fixed <= 0) {
        setError('고정 단가를 입력하세요.');
        return;
      }
      if (!draft.note.trim()) {
        setError('고정 단가는 출처(계약·견적)를 적어야 합니다.');
        return;
      }
    }
    onApply(draft);
  }

  return (
    <Drawer
      title={`${part?.name ?? line.part_name} 구성`}
      subtitle={part ? `${part.code} · 기준 ${part.default_currency}/${part.default_price_unit}` : undefined}
      onClose={onClose}
      testId="line-editor"
      footer={
        <div className="row row--end">
          <button type="button" className="btn" onClick={onClose}>
            취소
          </button>
          <button type="button" className="btn btn--primary" onClick={apply} data-testid="line-apply">
            이 구성 적용
          </button>
        </div>
      }
    >
      {error && <p className="error">{error}</p>}
      <h3>사양</h3>
      <SpecFields
        definitions={definitions}
        values={draft.spec}
        onChange={(key, value) => setDraft({ ...draft, spec: { ...draft.spec, [key]: value } })}
        idPrefix="line"
      />
      <div className="formgrid">
        <label>
          <span>수량 ({draft.quantity_unit})</span>
          <input
            type="number"
            min="0"
            step="any"
            value={draft.quantity}
            onChange={(event) => setDraft({ ...draft, quantity: event.target.value })}
          />
        </label>
        <label>
          <span>단가 방식</span>
          <select
            value={draft.price_mode}
            onChange={(event) =>
              setDraft({ ...draft, price_mode: event.target.value as 'auto' | 'fixed' })
            }
          >
            <option value="auto">자동 (확정 실적 → 학습 추정)</option>
            <option value="fixed">고정 단가 (이 구성에만)</option>
          </select>
        </label>
      </div>
      {draft.price_mode === 'fixed' && (
        <div className="formgrid">
          <label>
            <span>고정 단가</span>
            <input
              type="number"
              step="any"
              value={draft.fixed_unit_price}
              onChange={(event) => setDraft({ ...draft, fixed_unit_price: event.target.value })}
            />
          </label>
          <label>
            <span>통화</span>
            <input
              value={draft.fixed_currency}
              onChange={(event) => setDraft({ ...draft, fixed_currency: event.target.value.toUpperCase() })}
            />
          </label>
          <label>
            <span>출처 (필수)</span>
            <input
              value={draft.note}
              onChange={(event) => setDraft({ ...draft, note: event.target.value })}
              placeholder="예: 2026년 계약 단가"
            />
          </label>
        </div>
      )}
      {draft.price_mode === 'fixed' && (
        <p className="muted small">
          고정 단가는 이 BOM 라인에서만 확정 실적보다 우선합니다. 확정 실적·학습 데이터에는 섞이지 않습니다.
        </p>
      )}
      {line.cost?.issues.length ? (
        <p className="muted small">
          현재 계산 사유: {line.cost.issues.map((issue) => issueLabel[issue] ?? issue).join(' · ')}
        </p>
      ) : null}
    </Drawer>
  );
}

function CreateModelPanel({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: (product: ProductModel) => void;
}) {
  const [code, setCode] = useState('');
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [currency, setCurrency] = useState('KRW');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit() {
    setError(null);
    if (!/^[A-Z]{1,4}-\d{3,5}$/.test(code.trim())) {
      setError('모델 코드는 M-101 형식(영문 1~4자-숫자 3~5자)으로 입력하세요.');
      return;
    }
    if (!name.trim()) {
      setError('모델명을 입력하세요.');
      return;
    }
    setBusy(true);
    try {
      const response = await api.createProduct({
        code: code.trim(),
        name: name.trim(),
        description: description.trim(),
        currency,
        lines: [],
      });
      onCreated(response.product);
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="inlineform" data-testid="model-create">
      <header className="card__head">
        <h3>새 제품 모델</h3>
        <span className="muted">만든 뒤 부품을 추가하세요.</span>
      </header>
      {error && <p className="error">{error}</p>}
      <div className="formgrid">
        <label>
          <span>모델 코드</span>
          <input value={code} onChange={(event) => setCode(event.target.value.toUpperCase())} placeholder="예: M-101" />
        </label>
        <label>
          <span>모델명</span>
          <input
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="예: 75형 디스플레이 모듈"
          />
        </label>
        <label>
          <span>설명</span>
          <input value={description} onChange={(event) => setDescription(event.target.value)} />
        </label>
        <label>
          <span>통화</span>
          <select value={currency} onChange={(event) => setCurrency(event.target.value)}>
            {['KRW', 'USD', 'EUR', 'CNY', 'JPY'].map((item) => (
              <option key={item} value={item}>
                {item}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="row row--end">
        <button type="button" className="btn" onClick={onClose}>
          취소
        </button>
        <button type="button" className="btn btn--primary" onClick={submit} disabled={busy}>
          모델 만들기
        </button>
      </div>
    </div>
  );
}
