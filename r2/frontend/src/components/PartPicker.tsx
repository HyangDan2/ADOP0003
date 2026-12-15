/** BOM 라인에 넣을 부품 고르기 — 코드를 몰라도 이름으로 찾는다. */

import { useEffect, useState } from 'react';
import { api } from '../api';
import type { PartListItem } from '../api';
import { price } from '../lib/format';
import Drawer from './Drawer';

interface Props {
  onPick: (partId: string) => void;
  onClose: () => void;
}

export default function PartPicker({ onPick, onClose }: Props) {
  const [query, setQuery] = useState('');
  const [search, setSearch] = useState('');
  const [items, setItems] = useState<PartListItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .parts({ q: search, limit: 20 })
      .then((response) => setItems(response.items))
      .catch((cause: Error) => setError(cause.message));
  }, [search]);

  return (
    <Drawer title="부품 찾기" subtitle="BOM에 넣을 부품을 선택하세요." onClose={onClose} testId="part-picker">
      {error && <p className="error">{error}</p>}
      <div className="row">
        <input
          type="search"
          value={query}
          placeholder="부품명 · 코드"
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter') setSearch(query);
          }}
          aria-label="부품 검색어"
        />
        <button type="button" className="btn" onClick={() => setSearch(query)}>
          검색
        </button>
      </div>
      <table className="table table--list table--compact">
        <thead>
          <tr>
            <th>부품</th>
            <th>분류</th>
            <th className="num">최신 단가</th>
          </tr>
        </thead>
        <tbody>
          {(items ?? []).map((item) => (
            <tr key={item.part_id} onClick={() => onPick(item.part_id)} className="is-clickable">
              <td>
                <strong>{item.name}</strong>
                <small className="muted">{item.code}</small>
              </td>
              <td>{item.category}</td>
              <td className="num">{price(item.latest_price)}</td>
            </tr>
          ))}
          {items && items.length === 0 && (
            <tr>
              <td colSpan={3} className="empty">
                검색 결과가 없습니다.
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </Drawer>
  );
}
