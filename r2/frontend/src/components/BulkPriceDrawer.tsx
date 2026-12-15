/** 일괄 가격 입력 — paste a block of numbers for the selected part, check, apply. */

import { useMemo, useState } from 'react';
import { api } from '../api';
import type { BulkPriceResponse, Part, SpecValue } from '../api';
import { csvCell, downloadText } from '../lib/file';
import Drawer from './Drawer';

interface Props {
  part: Part;
  latestSpec: Record<string, SpecValue> | null;
  onClose: () => void;
  onApplied: (result: BulkPriceResponse) => void;
}

interface ParsedRow {
  values: string[];
  unitPrice: string;
  effectiveFrom: string;
}

function splitLine(line: string): string[] {
  const delimiter = line.includes('\t') ? '\t' : ',';
  return line.split(delimiter).map((cell) => cell.trim());
}

export default function BulkPriceDrawer({ part, latestSpec, onClose, onApplied }: Props) {
  const [text, setText] = useState('');
  const [preview, setPreview] = useState<BulkPriceResponse | null>(null);
  const [result, setResult] = useState<BulkPriceResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const labels = part.spec_definitions.map((definition) => definition.label);
  const today = new Date().toISOString().slice(0, 10);

  const parsed = useMemo(() => {
    const lines = text
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter((line) => line !== '');
    const rows: ParsedRow[] = [];
    lines.forEach((line, index) => {
      const cells = splitLine(line);
      const isHeader =
        index === 0 &&
        cells.some((cell) => /단가|가격|price|적용일|부품/.test(cell) || labels.includes(cell));
      if (isHeader) return;
      const values = cells.slice(0, labels.length);
      const unitPrice = cells[labels.length] ?? '';
      const effectiveFrom = cells[labels.length + 1] ?? '';
      rows.push({ values, unitPrice, effectiveFrom: /^\d{4}-\d{2}-\d{2}$/.test(effectiveFrom) ? effectiveFrom : '' });
    });
    return rows;
  }, [text, labels]);

  function payloadRows() {
    const rows = [];
    for (const row of parsed) {
      if (row.values.length < labels.length) {
        throw new Error(`행마다 사양 ${labels.length}개와 단가가 필요합니다: ${labels.join(', ')}, 단가`);
      }
      const spec_values: Record<string, SpecValue> = {};
      part.spec_definitions.forEach((definition, index) => {
        const raw = row.values[index] ?? '';
        if (raw === '') return;
        spec_values[definition.key] =
          definition.value_type === 'number' || definition.value_type === 'integer' ? Number(raw) : raw;
      });
      const price = Number(row.unitPrice.replace(/,/g, ''));
      if (!Number.isFinite(price) || price <= 0) {
        throw new Error(`단가를 읽을 수 없습니다: ${row.unitPrice || '(비어 있음)'}`);
      }
      rows.push({
        part_code: part.code,
        spec_values,
        unit_price: price,
        effective_from: row.effectiveFrom || today,
        source: 'manual',
      });
    }
    return rows;
  }

  async function submit(dryRun: boolean) {
    setError(null);
    try {
      const rows = payloadRows();
      if (rows.length === 0) {
        setError('붙여넣은 값이 없습니다.');
        return;
      }
      setBusy(true);
      const response = await api.bulkPrices(rows, dryRun);
      if (dryRun) {
        setPreview(response);
      } else {
        setResult(response);
        setPreview(null);
        onApplied(response);
      }
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  function example() {
    if (!latestSpec) return;
    const values = part.spec_definitions.map((definition) => latestSpec[definition.key] ?? '');
    setText(`${values.join('\t')}\t`);
  }

  const shown = result ?? preview;

  return (
    <Drawer
      title={`${part.name} 일괄 가격 입력`}
      subtitle="엑셀이나 메모장에서 복사한 값을 그대로 붙여넣으세요. 탭·쉼표 모두 읽습니다."
      onClose={onClose}
      testId="bulk-drawer"
      footer={
        <div className="row row--end">
          <button type="button" className="btn" onClick={onClose}>
            닫기
          </button>
          <button type="button" className="btn" onClick={() => submit(true)} disabled={busy || parsed.length === 0}>
            검증 (반영 안 함)
          </button>
          <button
            type="button"
            className="btn btn--primary"
            onClick={() => submit(false)}
            disabled={busy || parsed.length === 0}
            data-testid="bulk-apply"
          >
            붙여넣은 행 반영
          </button>
        </div>
      }
    >
      {error && <p className="error">{error}</p>}
      <p className="muted small">
        열 순서: {labels.join(' · ')} · 단가 · 적용일(선택)
        {latestSpec && (
          <>
            {' '}
            <button type="button" className="link" onClick={example}>
              현재 사양 값 넣기
            </button>
          </>
        )}
      </p>
      <textarea
        className="pastebox"
        value={text}
        onChange={(event) => {
          setText(event.target.value);
          setPreview(null);
          setResult(null);
        }}
        rows={8}
        placeholder={`${labels.join('\t')}\t단가\t적용일\n${part.spec_definitions
          .map(() => '0')
          .join('\t')}\t0\t${today}`}
        aria-label="붙여넣기"
        data-testid="bulk-textarea"
      />
      <p className="muted small">인식한 데이터 행 {parsed.length}건</p>

      {shown && (
        <div className="importresult">
          <div className="chips">
            <span className="chip chip--info">읽은 행 {shown.rows_read}건</span>
            <span className="chip chip--ok">
              {shown.dry_run ? '반영 가능' : '반영'} {shown.dry_run ? shown.rows_read : shown.applied}건
            </span>
            {shown.revised > 0 && <span className="chip chip--info">갱신 {shown.revised}건</span>}
            {shown.skipped_duplicates > 0 && (
              <span className="chip chip--muted">중복 {shown.skipped_duplicates}건</span>
            )}
            <span className={shown.errors.length > 0 ? 'chip chip--warn' : 'chip chip--muted'}>
              오류 {shown.errors.length}건
            </span>
          </div>
          {!shown.dry_run && shown.update && (
            <p className="notice">
              {shown.update.message} · 영향 제품 {shown.affected.length}개
            </p>
          )}
          {shown.errors.length > 0 && (
            <div className="scroll scroll--short">
              <table className="table table--compact">
                <thead>
                  <tr>
                    <th className="num">행</th>
                    <th>사유</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.errors.map((item, index) => (
                    <tr key={`${item.row}-${index}`}>
                      <td className="num">{item.row}</td>
                      <td>{item.message}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {shown.errors.length > 0 && (
            <button
              type="button"
              className="btn btn--ghost"
              onClick={() =>
                downloadText(
                  'adop0003-일괄입력-오류행.csv',
                  ['행,사유', ...shown.errors.map((item) => `${item.row},${csvCell(item.message)}`)].join('\n'),
                )
              }
            >
              오류 행 내려받기
            </button>
          )}
        </div>
      )}
    </Drawer>
  );
}
