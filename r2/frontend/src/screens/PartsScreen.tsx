import { useEffect, useMemo, useState } from 'react';
import { api } from '../api';
import type {
  PartDetailResponse,
  PartListResponse,
  PriceQuote,
  PriceTrendSeries,
  SpecPriceTable,
  SpecValue,
} from '../api';
import { Sparkline } from '../components/charts';
import { basisLabel, day, issueLabel, money, price, specText, todayIso } from '../lib/format';

interface Props {
  partId: string | null;
  onSelectPart: (partId: string) => void;
  onChanged: () => void;
  version: number;
}

const PAGE = 20;

export default function PartsScreen({ partId, onSelectPart, onChanged, version }: Props) {
  const [list, setList] = useState<PartListResponse | null>(null);
  const [query, setQuery] = useState('');
  const [search, setSearch] = useState('');
  const [category, setCategory] = useState('');
  const [offset, setOffset] = useState(0);
  const [detail, setDetail] = useState<PartDetailResponse | null>(null);
  const [table, setTable] = useState<SpecPriceTable | null>(null);
  const [trend, setTrend] = useState<PriceTrendSeries | null>(null);
  const [spec, setSpec] = useState<Record<string, string>>({});
  const [quote, setQuote] = useState<PriceQuote | null>(null);
  const [unitPrice, setUnitPrice] = useState('');
  const [effectiveFrom, setEffectiveFrom] = useState(todayIso());
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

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

  useEffect(() => {
    setQuote(null);
    setNotice(null);
    setUnitPrice('');
  }, [partId]);

  useEffect(() => {
    if (!partId) return;
    Promise.all([api.partDetail(partId), api.priceTable(partId), api.priceTrend(partId)])
      .then(([partDetail, priceTable, priceTrend]) => {
        setDetail(partDetail);
        setTable(priceTable);
        setTrend(priceTrend);
        const initial: Record<string, string> = {};
        for (const definition of partDetail.part.spec_definitions) {
          const latest = priceTable.rows[0]?.spec_values[definition.key];
          initial[definition.key] = latest === undefined ? '' : String(latest);
        }
        setSpec(initial);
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

  function specPayload(): Record<string, SpecValue> | null {
    if (!detail) return null;
    const payload: Record<string, SpecValue> = {};
    for (const definition of detail.part.spec_definitions) {
      const raw = spec[definition.key];
      if (raw === undefined || raw === '') continue;
      payload[definition.key] =
        definition.value_type === 'number' || definition.value_type === 'integer'
          ? Number(raw)
          : raw;
    }
    return payload;
  }

  async function estimate() {
    if (!partId) return;
    const payload = specPayload();
    if (!payload) return;
    setError(null);
    setNotice(null);
    try {
      const result = await api.estimate(partId, payload);
      setQuote(result.quote);
    } catch (cause) {
      setError((cause as Error).message);
    }
  }

  async function register() {
    if (!partId) return;
    const payload = specPayload();
    const value = Number(unitPrice);
    if (!payload || !Number.isFinite(value) || value <= 0) {
      setError('등록할 단가와 사양 값을 입력하세요.');
      return;
    }
    setError(null);
    try {
      const result = await api.registerPrice(partId, {
        spec_values: payload,
        unit_price: value,
        effective_from: effectiveFrom,
      });
      setNotice(
        result.affected.length > 0
          ? `가격을 등록했습니다. ${result.affected.length}개 제품 모델을 다시 계산했습니다.`
          : '가격을 등록했습니다. 이 사양을 쓰는 제품 모델은 없습니다.',
      );
      setQuote(null);
      onChanged();
    } catch (cause) {
      setError((cause as Error).message);
    }
  }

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
                onClick={() => onSelectPart(item.part_id)}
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
                  {price(detail.latest_price)} <small>{detail.part.default_currency}/{detail.part.default_price_unit}</small>
                </strong>
                {detail.latest_effective_from && <small className="muted">{detail.latest_effective_from} 적용</small>}
              </div>
            </header>

            {error && <p className="error">{error}</p>}
            {notice && <p className="notice">{notice}</p>}

            <div className="grid grid--2">
              <div className="card card--flat">
                <header className="card__head">
                  <h3>사양별 확정 단가</h3>
                  <span className="muted">사양 {table?.distinct_spec_count ?? 0}종</span>
                </header>
                <div className="scroll">
                  <table className="table">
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
                      </tr>
                    </thead>
                    <tbody>
                      {(table?.rows ?? []).slice(0, 12).map((row) => (
                        <tr key={row.observation_id} onClick={() => setSpec(Object.fromEntries(Object.entries(row.spec_values).map(([key, value]) => [key, String(value)])))}>
                          {detail.part.spec_definitions.map((definition) => (
                            <td key={definition.key}>{String(row.spec_values[definition.key] ?? '')}</td>
                          ))}
                          <td className="num">{price(row.unit_price)}</td>
                          <td>{day(row.effective_from)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              <div className="card card--flat">
                <header className="card__head">
                  <h3>가격 추이</h3>
                  <span className="muted">
                    {trend?.model_status === 'active'
                      ? '학습된 가격 관계 있음'
                      : '확정 단가만 사용'}
                  </span>
                </header>
                <Sparkline values={(trend?.points ?? []).map((point) => point.unit_price)} />
                <p className="muted small">
                  {(trend?.points ?? []).length}건 · 최근 {trend?.points.length ? day(trend.points[trend.points.length - 1].effective_from) : '—'}
                </p>

                <header className="card__head">
                  <h3>사양별 가격 조회 · 등록</h3>
                </header>
                <div className="specform">
                  {detail.part.spec_definitions.map((definition) => (
                    <label key={definition.key}>
                      <span>
                        {definition.label}
                        {definition.unit ? ` (${definition.unit})` : ''}
                      </span>
                      {definition.value_type === 'category' ? (
                        <select
                          value={spec[definition.key] ?? ''}
                          onChange={(event) =>
                            setSpec({ ...spec, [definition.key]: event.target.value })
                          }
                        >
                          <option value="">선택</option>
                          {definition.options.map((option) => (
                            <option key={option} value={option}>
                              {option}
                            </option>
                          ))}
                        </select>
                      ) : (
                        <input
                          type="number"
                          step="any"
                          value={spec[definition.key] ?? ''}
                          onChange={(event) =>
                            setSpec({ ...spec, [definition.key]: event.target.value })
                          }
                        />
                      )}
                    </label>
                  ))}
                  <div className="row">
                    <button type="button" className="btn" onClick={estimate}>
                      예상 가격 조회
                    </button>
                    <button type="button" className="btn btn--ghost" onClick={() => setSpec({})}>
                      비우기
                    </button>
                  </div>
                  {quote && (
                    <div className="quote">
                      <span className={`chip ${quote.basis === 'confirmed' ? 'chip--ok' : quote.basis === 'needs_review' ? 'chip--warn' : 'chip--info'}`}>
                        {basisLabel[quote.basis]}
                      </span>
                      <strong>
                        {quote.unit_price === null ? '가격 산출 불가' : `${price(quote.unit_price)} ${quote.currency}/${quote.price_unit}`}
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
                          />
                        </label>
                        <label>
                          <span>적용일</span>
                          <input
                            type="date"
                            value={effectiveFrom}
                            onChange={(event) => setEffectiveFrom(event.target.value)}
                          />
                        </label>
                        <button type="button" className="btn btn--primary" onClick={register}>
                          이 사양으로 가격 등록
                        </button>
                      </div>
                    </div>
                  )}
                  {table && table.rows.length > 0 && (
                    <small className="muted">
                      예: {specText(table.rows[0].spec_values, labels)} → {money(table.rows[0].unit_price, table.currency)} / {table.price_unit}
                    </small>
                  )}
                </div>
              </div>
            </div>
          </>
        )}
      </section>
    </div>
  );
}
