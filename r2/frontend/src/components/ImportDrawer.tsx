/** Excel/CSV 가져오기 — upload, check, see the error rows, then apply. */

import { useState } from 'react';
import { api } from '../api';
import type { BulkPriceResponse, Part, SpecValue } from '../api';
import { csvCell, downloadText, fileToBase64 } from '../lib/file';
import Drawer from './Drawer';

interface Props {
  part: Part | null;
  sampleSpec: Record<string, SpecValue> | null;
  onClose: () => void;
  onApplied: (result: BulkPriceResponse) => void;
}

type Format = 'csv' | 'xlsx';

export default function ImportDrawer({ part, sampleSpec, onClose, onApplied }: Props) {
  const [file, setFile] = useState<File | null>(null);
  const [format, setFormat] = useState<Format>('csv');
  const [preview, setPreview] = useState<BulkPriceResponse | null>(null);
  const [result, setResult] = useState<BulkPriceResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const headers = part
    ? [
        '부품코드',
        ...part.spec_definitions.map((definition) => definition.label),
        '단가',
        '통화',
        '단위',
        '적용일',
        '출처',
      ]
    : [];

  function pick(next: File | null) {
    setPreview(null);
    setResult(null);
    setError(null);
    if (!next) {
      setFile(null);
      return;
    }
    const extension = next.name.split('.').pop()?.toLowerCase() ?? '';
    if (extension !== 'csv' && extension !== 'xlsx') {
      setFile(null);
      setError('CSV(.csv) 또는 Excel(.xlsx) 파일만 가져올 수 있습니다. .xls는 Excel에서 .xlsx로 저장하세요.');
      return;
    }
    setFormat(extension);
    setFile(next);
  }

  async function upload(dryRun: boolean) {
    if (!file) {
      setError('파일을 선택하세요.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const payload = await fileToBase64(file);
      const response = await api.importPrices(format, payload, dryRun);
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

  function downloadTemplate() {
    if (!part) return;
    const example = part.spec_definitions.map((definition) => csvCell(sampleSpec?.[definition.key] ?? '')).join(',');
    const line = [csvCell(part.code), example, '0', part.default_currency, part.default_price_unit, new Date().toISOString().slice(0, 10), '거래처 견적'].join(',');
    downloadText(`adop0003-${part.code}-단가서식.csv`, `${headers.map(csvCell).join(',')}\n${line}\n`);
  }

  function downloadErrors(errors: BulkPriceResponse['errors']) {
    const lines = ['행,열,사유'];
    for (const item of errors) {
      lines.push([item.row, csvCell(item.column ?? ''), csvCell(item.message)].join(','));
    }
    downloadText('adop0003-가져오기-오류행.csv', `${lines.join('\n')}\n`);
  }

  const shown = result ?? preview;
  const errorRows = shown?.errors ?? [];

  return (
    <Drawer
      title="Excel · CSV 가져오기"
      subtitle="열 이름은 자동으로 알아봅니다. 읽을 수 없는 행은 파일 그대로의 행 번호로 알려드립니다."
      onClose={onClose}
      testId="import-drawer"
      footer={
        <div className="row row--end">
          <button type="button" className="btn" onClick={onClose}>
            닫기
          </button>
          <button type="button" className="btn" onClick={() => upload(true)} disabled={busy || !file}>
            검증 (반영 안 함)
          </button>
          <button
            type="button"
            className="btn btn--primary"
            onClick={() => upload(false)}
            disabled={busy || !file}
            data-testid="import-apply"
          >
            검증한 행 반영
          </button>
        </div>
      }
    >
      {error && <p className="error">{error}</p>}

      <div className="dropzone">
        <input
          type="file"
          accept=".csv,.xlsx"
          onChange={(event) => pick(event.target.files?.[0] ?? null)}
          aria-label="가져올 파일"
          data-testid="import-file"
        />
        <span className="muted">
          {file ? `${file.name} · ${Math.max(1, Math.round(file.size / 1024)).toLocaleString('ko-KR')} KB` : 'CSV · Excel 파일을 선택하세요.'}
        </span>
        {part && (
          <button type="button" className="btn btn--ghost" onClick={downloadTemplate}>
            {part.code} 서식 내려받기
          </button>
        )}
      </div>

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
            <span className={errorRows.length > 0 ? 'chip chip--warn' : 'chip chip--muted'}>
              오류 {errorRows.length}건
            </span>
          </div>

          {!shown.dry_run && shown.update && (
            <p className="notice">
              {shown.update.message} · 영향 제품 {shown.affected.length}개 — 갱신 이력에서 확인할 수 있습니다.
            </p>
          )}

          {errorRows.length > 0 && (
            <>
              <div className="row row--end">
                <button type="button" className="btn btn--ghost" onClick={() => downloadErrors(errorRows)}>
                  오류 행 내려받기
                </button>
              </div>
              <div className="scroll scroll--short">
                <table className="table table--compact" data-testid="import-errors">
                  <thead>
                    <tr>
                      <th className="num">행</th>
                      <th>열</th>
                      <th>사유</th>
                    </tr>
                  </thead>
                  <tbody>
                    {errorRows.map((item, index) => (
                      <tr key={`${item.row}-${index}`}>
                        <td className="num">{item.row}</td>
                        <td>{item.column ?? '—'}</td>
                        <td>{item.message}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <p className="muted small">
                오류 행은 반영되지 않습니다. 파일에서 그 행만 고쳐 다시 가져오면 됩니다(나머지 행은 이미 반영됨).
              </p>
            </>
          )}
        </div>
      )}

      <details className="hint">
        <summary>어떤 열 이름을 알아보나요?</summary>
        <p className="muted small">
          부품코드(품번·부품명도 가능) · 사양 이름(부품의 사양 이름과 같으면 됨) · 단가(가격·최신단가) · 통화 · 단위 ·
          적용일 · 출처 · 메모. 통화나 단위가 부품 기준과 다르면 환산하지 않고 그 행을 오류로 돌려보냅니다.
        </p>
      </details>
    </Drawer>
  );
}
