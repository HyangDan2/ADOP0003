import { useEffect, useMemo, useState } from 'react';
import { api } from '../api';
import type {
  Part,
  PartDetailResponse,
  PartListResponse,
  PriceQuote,
  PriceTrendSeries,
  SpecPriceTable,
  UpdateEvent,
} from '../api';
import BulkPriceDrawer from '../components/BulkPriceDrawer';
import ImportDrawer from '../components/ImportDrawer';
import PartCreateDrawer from '../components/PartCreateDrawer';
import SpecFields from '../components/SpecFields';
import { Sparkline } from '../components/charts';
import { basisLabel, day, issueLabel, money, price, specText, todayIso } from '../lib/format';
import { initialSpec, missingRequired, specPayload, type SpecDraft } from '../lib/spec';

interface Props {
  partId: string | null;
  onSelectPart: (partId: string) => void;
  onChanged: () => void;
  onOpenUpdates: () => void;
  version: number;
}

const PAGE = 20;
const HISTORY_STEP = 12;

type DrawerKind = 'create' | 'import' | 'bulk' | null;

export default function PartsScreen({ partId, onSelectPart, onChanged, onOpenUpdates, version }: Props) {
  const [list, setList] = useState<PartListResponse | null>(null);
  const [query, setQuery] = useState('');
  const [search, setSearch] = useState('');
  const [category, setCategory] = useState('');
  const [offset, setOffset] = useState(0);
  const [detail, setDetail] = useState<PartDetailResponse | null>(null);
  const [table, setTable] = useState<SpecPriceTable | null>(null);
  const [trend, setTrend] = useState<PriceTrendSeries | null>(null);
  const [spec, setSpec] = useState<SpecDraft>({});
  const [quote, setQuote] = useState<PriceQuote | null>(null);
  const [unitPrice, setUnitPrice] = useState('');
  const [effectiveFrom, setEffectiveFrom] = useState(todayIso());
  const [priceNote, setPriceNote] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [restorable, setRestorable] = useState<UpdateEvent | null>(null);
  const [drawer, setDrawer] = useState<DrawerKind>(null);
  const [historyRows, setHistoryRows] = useState(HISTORY_STEP);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api
      .parts({ q: search, category: category || undefined, limit: PAGE, offset })
      .then(setList)
      .catch((cause: Error) => setError(cause.message));
  }, [search, category, offset, version]);

  useEffect(() => {
    if (!partId && list && list.items.length > 0) {
      onSelectPart(list.items[0].part_id);
    }
  }, [list, partId, onSelectPart]);

  function selectPart(nextPartId: string) {
    if (nextPartId !== partId) {
      setNotice(null);
      setRestorable(null);
    }
    onSelectPart(nextPartId);
  }

  useEffect(() => {
    setQuote(null);
    setUnitPrice('');
    setPriceNote('');
    setHistoryRows(HISTORY_STEP);
  }, [partId]);

  useEffect(() => {
    if (!partId) return;
    Promise.all([api.partDetail(partId), api.priceTable(partId), api.priceTrend(partId)])
      .then(([partDetail, priceTable, priceTrend]) => {
        setDetail(partDetail);
        setTable(priceTable);
        setTrend(priceTrend);
        setSpec(initialSpec(partDetail.part.spec_definitions, priceTable.rows[0]?.spec_values ?? null));
      })
      .catch((cause: Error) => setError(cause.message));
  }, [partId, version]);

  const labels = useMemo(() => {
    const map: Record<string, string> = {};
    detail?.part.spec_definitions.forEach((definition) => {
      map[definition.key] = definition.label;
    });
    return map;
  }, [detail]);

  function payload(): Record<string, string | number> | null {
    if (!detail) return null;
    const missing = missingRequired(detail.part.spec_definitions, spec);
    if (missing.length > 0) {
      setError(`필수 사양을 입력하세요: ${missing.join(', ')}`);
      return null;
    }
    const values = specPayload(detail.part.spec_definitions, spec);
    if (Object.keys(values).length === 0) {
      setError('사양 값을 입력하세요.');
      return null;
    }
    return values;
  }

  async function estimate() {
    if (!partId) return;
    setError(null);
    setNotice(null);
    const values = payload();
    if (!values) return;
    try {
      const result = await api.estimate(partId, values);
      setQuote(result.quote);
    } catch (cause) {
      setError((cause as Error).message);
    }
  }

  async function register() {
    if (!partId) return;
    setError(null);
    const values = payload();
    if (!values) return;
    const value = Number(unitPrice);
    if (!Number.isFinite(value) || value <= 0) {
      setError('등록할 단가를 입력하세요(0보다 큰 숫자).');
      return;
    }
    setBusy(true);
    try {
      const result = await api.registerPrice(partId, {
        spec_values: values,
        unit_price: value,
        effective_from: effectiveFrom,
        note: priceNote,
      });
      setNotice(
        result.affected.length > 0
          ? `가격을 등록했습니다. ${result.affected.length}개 제품 모델을 다시 계산했습니다.`
          : '가격을 등록했습니다. 이 사양을 쓰는 제품 모델은 없습니다.',
      );
      setRestorable(result.update);
      setQuote(null);
      setUnitPrice('');
      setPriceNote('');
      onChanged();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function undoRegister() {
    if (!restorable) return;
    setBusy(true);
    setError(null);
    try {
      const result = await api.restore(restorable.update_id, '부품 DB에서 방금 등록 취소');
      setNotice(`등록을 취소했습니다. ${result.affected.length}개 모델이 이전 금액으로 돌아갔습니다.`);
      setRestorable(null);
      onChanged();
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const selectedPart: Part | null = detail?.part ?? null;
  const latestSpec = table?.rows[0]?.spec_values ?? null;
  const rows = (table?.rows ?? []).slice(0, historyRows);

  return (
    <div className="screen screen--split">
      <section className="panel panel--list">
        <div className="panel__tools">
          <input
            type="search"
            placeholder="부품명 · 코드 검색"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter') {
                setOffset(0);
                setSearch(query);
              }
            }}
            aria-label="부품 검색"
          />
          <button
            type="button"
            className="btn"
            onClick={() => {
              setOffset(0);
              setSearch(query);
            }}
          >
            검색
          </button>
          <select
            value={category}
            onChange={(event) => {
              setCategory(event.target.value);
              setOffset(0);
            }}
            aria-label="부품 분류"
          >
            <option value="">전체 분류</option>
            {(list?.categories ?? []).map((item) => (
              <option key={item} value={item}>
                {item}
              </option>
            ))}
          </select>
        </div>
        <div className="panel__actions">
          <button
            type="button"
            className="btn btn--ghost"
            onClick={() => setDrawer('create')}
            data-testid="open-part-create"
          >
            + 부품 추가
          </button>
          <button type="button" className="btn btn--ghost" onClick={() => setDrawer('import')} data-testid="open-import">
            가져오기
          </button>
          <button
            type="button"
            className="btn btn--ghost"
            onClick={() => setDrawer('bulk')}
            disabled={!selectedPart}
            data-testid="open-bulk"
          >
            일괄 입력
          </button>
          <a className="btn btn--ghost" href={api.pricesExportUrl()}>
            단가 내보내기
          </a>
        </div>
        <table className="table table--list">
          <thead>
            <tr>
              <th>부품</th>
              <th>분류</th>
              <th className="num">최신 단가</th>
              <th className="num">사양</th>
            </tr>
          </thead>
          <tbody>
            {(list?.items ?? []).map((item) => (
              <tr
                key={item.part_id}
                className={item.part_id === partId ? 'is-selected' : undefined}
                onClick={() => selectPart(item.part_id)}
              >
                <td>
                  <strong>{item.name}</strong>
                  <small className="muted">{item.code}</small>
                </td>
                <td>{item.category}</td>
                <td className="num">
                  {price(item.latest_price)}
                  {item.last_known_issue && <span className="chip chip--warn">{issueLabel[item.last_known_issue]}</span>}
                </td>
                <td className="num">{item.spec_count}</td>
              </tr>
            ))}
            {list && list.items.length === 0 && (
              <tr>
                <td colSpan={4} className="empty">
                  검색 결과가 없습니다.
                </td>
              </tr>
            )}
          </tbody>
        </table>
        <div className="pager">
          <button
            type="button"
            className="btn btn--ghost"
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - PAGE))}
          >
            이전
          </button>
          <span className="muted">
            {list ? `${offset + 1}–${Math.min(offset + PAGE, list.page.total)} / ${list.page.total}` : '—'}
          </span>
          <button
            type="button"
            className="btn btn--ghost"
            disabled={!list || offset + PAGE >= list.page.total}
            onClick={() => setOffset(offset + PAGE)}
          >
            다음
          </button>
        </div>
      </section>

      <section className="panel panel--detail">
        {!detail && <p className="placeholder">부품을 선택하세요.</p>}
        {detail && (
          <>
            <header className="detail__head">
              <div>
                <h2>{detail.part.name}</h2>
                <span className="muted">
                  {detail.part.code} · {detail.part.category} · 관측 {detail.observation_count}건
                </span>
              </div>
              <div className="detail__price">
                <span className="muted">최신 확정 단가</span>
                <strong>
                  {price(detail.latest_price)}{' '}
                  <small>
                    {detail.part.default_currency}/{detail.part.default_price_unit}
                  </small>
                </strong>
                {detail.latest_effective_from && <small className="muted">{detail.latest_effective_from} 적용</small>}
              </div>
            </header>

            {error && <p className="error">{error}</p>}
            {notice && (
              <div className="notice notice--row">
                <span>{notice}</span>
                {restorable && (
                  <button type="button" className="btn btn--ghost btn--tiny" onClick={undoRegister} disabled={busy}>
                    방금 등록 취소
                  </button>
                )}
              </div>
            )}

            <div className="card card--flat">
              <header className="card__head">
                <h3>사양별 확정 단가</h3>
                <span className="muted">
                  사양 {table?.distinct_spec_count ?? 0}종 · 이력 {table?.rows.length ?? 0}건
                </span>
              </header>
              <div className="scroll scroll--short">
                <table className="table" data-testid="price-table">
                  <thead>
                    <tr>
                      {detail.part.spec_definitions.map((definition) => (
                        <th key={definition.key}>
                          {definition.label}
                          {definition.unit ? ` (${definition.unit})` : ''}
                        </th>
                      ))}
                      <th className="num">단가</th>
                      <th>적용일</th>
                      <th className="num">개정</th>
                      <th>출처</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row) => (
                      <tr
                        key={row.observation_id}
                        onClick={() =>
                          setSpec(
                            Object.fromEntries(
                              Object.entries(row.spec_values).map(([key, value]) => [key, String(value)]),
                            ),
                          )
                        }
                      >
                        {detail.part.spec_definitions.map((definition) => (
                          <td key={definition.key}>{String(row.spec_values[definition.key] ?? '')}</td>
                        ))}
                        <td className="num">{price(row.unit_price)}</td>
                        <td>{day(row.effective_from)}</td>
                        <td className="num">
                          {row.revision_no}
                          {row.state === 'void' && <span className="chip chip--muted">취소</span>}
                        </td>
                        <td className="muted small">{row.source}</td>
                      </tr>
                    ))}
                    {rows.length === 0 && (
                      <tr>
                        <td colSpan={detail.part.spec_definitions.length + 4} className="empty">
                          확정 단가가 아직 없습니다. 오른쪽에서 조회·등록하세요.
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
              {(table?.rows.length ?? 0) > historyRows && (
                <button
                  type="button"
                  className="btn btn--ghost btn--tiny"
                  onClick={() => setHistoryRows((current) => current + HISTORY_STEP)}
                >
                  이력 더 보기 ({(table?.rows.length ?? 0) - historyRows}건)
                </button>
              )}
            </div>

            <div className="grid grid--2">
              <div className="card card--flat">
                <header className="card__head">
                  <h3>가격 추이</h3>
                  <span className="muted">
                    {trend?.model_status === 'active' ? '학습된 가격 관계 있음' : '확정 단가만 사용'}
                  </span>
                </header>
                <Sparkline values={(trend?.points ?? []).map((point) => point.unit_price)} />
                <p className="muted small">
                  {(trend?.points ?? []).length}건 · 최근{' '}
                  {trend?.points.length ? day(trend.points[trend.points.length - 1].effective_from) : '—'}
                </p>
                {table && table.rows.length > 0 && (
                  <small className="muted">
                    예: {specText(table.rows[0].spec_values, labels)} →{' '}
                    {money(table.rows[0].unit_price, table.currency)} / {table.price_unit}
                  </small>
                )}
              </div>

              <div className="card card--flat">
                <header className="card__head">
                  <h3>사양별 가격 조회 · 등록</h3>
                </header>
                <SpecFields
                  definitions={detail.part.spec_definitions}
                  values={spec}
                  onChange={(key, value) => setSpec({ ...spec, [key]: value })}
                  idPrefix="quote"
                />
                <div className="row">
                  <button type="button" className="btn" onClick={estimate}>
                    예상 가격 조회
                  </button>
                  <button type="button" className="btn btn--ghost" onClick={() => setSpec({})}>
                    비우기
                  </button>
                </div>
                {quote && (
                  <div className="quote" data-testid="quote">
                    <span
                      className={`chip ${
                        quote.basis === 'confirmed'
                          ? 'chip--ok'
                          : quote.basis === 'needs_review'
                            ? 'chip--warn'
                            : 'chip--info'
                      }`}
                    >
                      {basisLabel[quote.basis]}
                    </span>
                    <strong>
                      {quote.unit_price === null
                        ? '가격 산출 불가'
                        : `${price(quote.unit_price)} ${quote.currency}/${quote.price_unit}`}
                    </strong>
                    {quote.issues.length > 0 && (
                      <small className="muted">
                        {quote.issues.map((issue) => issueLabel[issue] ?? issue).join(' · ')}
                      </small>
                    )}
                    {quote.notes.length > 0 && <small className="muted">{quote.notes[0]}</small>}
                    <div className="quote__register">
                      <label>
                        <span>등록 단가</span>
                        <input
                          type="number"
                          step="any"
                          value={unitPrice}
                          onChange={(event) => setUnitPrice(event.target.value)}
                          placeholder={quote.unit_price === null ? '' : String(quote.unit_price)}
                          aria-label="등록 단가"
                        />
                      </label>
                      <label>
                        <span>적용일</span>
                        <input
                          type="date"
                          value={effectiveFrom}
                          onChange={(event) => setEffectiveFrom(event.target.value)}
                          aria-label="적용일"
                        />
                      </label>
                      <label className="grow">
                        <span>출처 · 메모 (선택)</span>
                        <input
                          value={priceNote}
                          onChange={(event) => setPriceNote(event.target.value)}
                          placeholder="예: 거래처 견적 2026-12"
                          aria-label="출처 메모"
                        />
                      </label>
                      <button type="button" className="btn btn--primary" onClick={register} disabled={busy}>
                        이 사양으로 가격 등록
                      </button>
                    </div>
                  </div>
                )}
              </div>
            </div>

            <footer className="foot muted">
              확정 단가는 삭제하지 않고 개정으로 남깁니다. 등록을 잘못했으면 방금 등록 취소(또는 갱신 이력의 복원)로
              되돌립니다.{' '}
              <button type="button" className="link" onClick={onOpenUpdates}>
                이력 보기
              </button>
            </footer>
          </>
        )}
      </section>

      {drawer === 'create' && (
        <PartCreateDrawer
          categories={list?.categories ?? []}
          onClose={() => setDrawer(null)}
          onCreated={(part) => {
            setDrawer(null);
            setError(null);
            setSearch(part.code);
            setQuery(part.code);
            setOffset(0);
            selectPart(part.part_id);
            setNotice(`${part.name}(${part.code}) 부품을 등록했습니다. 사양을 채우고 첫 단가를 입력하세요.`);
            onChanged();
          }}
        />
      )}
      {drawer === 'import' && (
        <ImportDrawer
          part={selectedPart}
          sampleSpec={latestSpec}
          onClose={() => setDrawer(null)}
          onApplied={(result) => {
            setNotice(
              result.update
                ? `${result.update.message} · 영향 제품 ${result.affected.length}개`
                : '반영된 행이 없습니다. 오류 행을 확인하세요.',
            );
            setRestorable(result.update);
            onChanged();
          }}
        />
      )}
      {drawer === 'bulk' && selectedPart && (
        <BulkPriceDrawer
          part={selectedPart}
          latestSpec={latestSpec}
          onClose={() => setDrawer(null)}
          onApplied={(result) => {
            setNotice(
              result.update
                ? `${result.update.message} · 영향 제품 ${result.affected.length}개`
                : '반영된 행이 없습니다. 오류 행을 확인하세요.',
            );
            setRestorable(result.update);
            onChanged();
          }}
        />
      )}
    </div>
  );
}
