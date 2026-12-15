/** 부품 추가 — the spec schema is data, so the screen asks for labels, not keys. */

import { useMemo, useState } from 'react';
import { api } from '../api';
import type { Part, SpecValueType } from '../api';
import Drawer from './Drawer';

interface Props {
  categories: string[];
  onClose: () => void;
  onCreated: (part: Part) => void;
}

interface SpecRow {
  label: string;
  value_type: SpecValueType;
  unit: string;
  required: boolean;
  options: string;
  min_value: string;
  max_value: string;
}

const TYPE_LABEL: Record<SpecValueType, string> = {
  number: '숫자',
  integer: '정수',
  text: '문자',
  category: '선택지',
};

const CURRENCIES = ['KRW', 'USD', 'EUR', 'CNY', 'JPY'];
const UNITS = ['EA', 'M', 'M2', 'KG', 'SET', 'ROLL'];

function emptyRow(): SpecRow {
  return { label: '', value_type: 'number', unit: '', required: true, options: '', min_value: '', max_value: '' };
}

export default function PartCreateDrawer({ categories, onClose, onCreated }: Props) {
  const [code, setCode] = useState('');
  const [name, setName] = useState('');
  const [category, setCategory] = useState('');
  const [currency, setCurrency] = useState('KRW');
  const [unit, setUnit] = useState('EA');
  const [rows, setRows] = useState<SpecRow[]>([emptyRow()]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const suggestions = useMemo(() => Array.from(new Set(categories)), [categories]);

  function update(index: number, patch: Partial<SpecRow>) {
    setRows((current) => current.map((row, position) => (position === index ? { ...row, ...patch } : row)));
  }

  async function submit() {
    setError(null);
    const labels = rows.map((row) => row.label.trim());
    if (!/^[A-Z]{2,4}-\d{3,5}$/.test(code.trim())) {
      setError('부품 코드는 LED-0101 형식(영문 2~4자-숫자 3~5자)으로 입력하세요.');
      return;
    }
    if (!name.trim()) {
      setError('부품명을 입력하세요.');
      return;
    }
    if (!category.trim()) {
      setError('분류를 입력하세요.');
      return;
    }
    if (labels.some((label) => !label)) {
      setError('모든 사양의 이름을 입력하세요.');
      return;
    }
    if (new Set(labels).size !== labels.length) {
      setError('사양 이름이 중복됩니다.');
      return;
    }
    setBusy(true);
    try {
      const part = await api.createPart({
        code: code.trim(),
        name: name.trim(),
        category: category.trim(),
        default_currency: currency,
        default_price_unit: unit,
        spec_definitions: rows.map((row, index) => ({
          key: `spec_${index + 1}`,
          label: row.label.trim(),
          value_type: row.value_type,
          unit: row.unit.trim() || null,
          required: row.required,
          options:
            row.value_type === 'category'
              ? row.options
                  .split(',')
                  .map((option) => option.trim())
                  .filter(Boolean)
              : [],
          min_value: row.value_type === 'number' || row.value_type === 'integer' ? Number(row.min_value) || null : null,
          max_value: row.value_type === 'number' || row.value_type === 'integer' ? Number(row.max_value) || null : null,
          sort_order: index,
        })),
      });
      onCreated(part);
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Drawer
      title="부품 추가"
      subtitle="사양 이름·형식만 정하면 사양 열이 그대로 만들어집니다."
      onClose={onClose}
      testId="part-create-drawer"
      footer={
        <div className="row row--end">
          <button type="button" className="btn" onClick={onClose}>
            취소
          </button>
          <button type="button" className="btn btn--primary" onClick={submit} disabled={busy}>
            부품 등록
          </button>
        </div>
      }
    >
      {error && <p className="error">{error}</p>}
      <div className="formgrid">
        <label>
          <span>부품 코드</span>
          <input value={code} onChange={(event) => setCode(event.target.value.toUpperCase())} placeholder="예: LED-0101" />
        </label>
        <label>
          <span>부품명</span>
          <input value={name} onChange={(event) => setName(event.target.value)} placeholder="예: LED C14" />
        </label>
        <label>
          <span>분류</span>
          <input
            value={category}
            onChange={(event) => setCategory(event.target.value)}
            list="part-categories"
            placeholder="예: LED"
          />
          <datalist id="part-categories">
            {suggestions.map((item) => (
              <option key={item} value={item} />
            ))}
          </datalist>
        </label>
        <label>
          <span>기준 통화</span>
          <select value={currency} onChange={(event) => setCurrency(event.target.value)}>
            {CURRENCIES.map((item) => (
              <option key={item} value={item}>
                {item}
              </option>
            ))}
          </select>
        </label>
        <label>
          <span>단가 단위</span>
          <select value={unit} onChange={(event) => setUnit(event.target.value)}>
            {UNITS.map((item) => (
              <option key={item} value={item}>
                {item}
              </option>
            ))}
          </select>
        </label>
      </div>

      <h3>사양 구성</h3>
      <table className="table table--compact">
        <thead>
          <tr>
            <th>사양 이름</th>
            <th>형식</th>
            <th>단위</th>
            <th>선택지 (선택지 형식일 때)</th>
            <th>최소</th>
            <th>최대</th>
            <th>필수</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr key={index}>
              <td>
                <input
                  value={row.label}
                  onChange={(event) => update(index, { label: event.target.value })}
                  placeholder="예: 크기"
                  aria-label={`사양 ${index + 1} 이름`}
                />
              </td>
              <td>
                <select
                  value={row.value_type}
                  onChange={(event) => {
                    const value_type = event.target.value as SpecValueType;
                    update(index, value_type === 'integer' ? { value_type, unit: '' } : { value_type });
                  }}
                  aria-label={`사양 ${index + 1} 형식`}
                >
                  {(Object.keys(TYPE_LABEL) as SpecValueType[]).map((type) => (
                    <option key={type} value={type}>
                      {TYPE_LABEL[type]}
                    </option>
                  ))}
                </select>
              </td>
              <td>
                <input
                  value={row.unit}
                  onChange={(event) => update(index, { unit: event.target.value })}
                  placeholder="mm"
                  className="narrow"
                  disabled={row.value_type === 'integer'}
                  aria-label={`사양 ${index + 1} 단위`}
                />
              </td>
              <td>
                <input
                  value={row.options}
                  onChange={(event) => update(index, { options: event.target.value })}
                  placeholder="A, B, C"
                  disabled={row.value_type !== 'category'}
                  aria-label={`사양 ${index + 1} 선택지`}
                />
              </td>
              <td>
                <input
                  value={row.min_value}
                  onChange={(event) => update(index, { min_value: event.target.value })}
                  className="narrow"
                  disabled={row.value_type === 'text' || row.value_type === 'category'}
                  aria-label={`사양 ${index + 1} 최소`}
                />
              </td>
              <td>
                <input
                  value={row.max_value}
                  onChange={(event) => update(index, { max_value: event.target.value })}
                  className="narrow"
                  disabled={row.value_type === 'text' || row.value_type === 'category'}
                  aria-label={`사양 ${index + 1} 최대`}
                />
              </td>
              <td>
                <input
                  type="checkbox"
                  checked={row.required}
                  onChange={(event) => update(index, { required: event.target.checked })}
                  aria-label={`사양 ${index + 1} 필수`}
                />
              </td>
              <td>
                <button
                  type="button"
                  className="btn btn--ghost btn--tiny"
                  onClick={() => setRows((current) => current.filter((_, position) => position !== index))}
                  disabled={rows.length === 1}
                  aria-label={`사양 ${index + 1} 삭제`}
                >
                  ×
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <button type="button" className="btn btn--ghost" onClick={() => setRows((current) => [...current, emptyRow()])}>
        + 사양 추가
      </button>
    </Drawer>
  );
}
