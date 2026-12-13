/** Delimited text helpers: CSV export and Excel-style TSV clipboard for the Worksheet. */

export type CellValue = string | number | null | undefined;

export function escapeCsv(value: CellValue): string {
  if (value === null || value === undefined) return '';
  const text = String(value);
  if (/[",\r\n]/.test(text)) {
    return `"${text.replace(/"/g, '""')}"`;
  }
  return text;
}

export function toCsv(headers: string[], rows: CellValue[][], newline = '\r\n'): string {
  const lines = [headers.map(escapeCsv).join(','), ...rows.map((row) => row.map(escapeCsv).join(','))];
  return `${lines.join(newline)}${newline}`;
}

export function toTsv(rows: CellValue[][]): string {
  return rows
    .map((row) =>
      row
        .map((cell) => (cell === null || cell === undefined ? '' : String(cell)))
        .join('\t'),
    )
    .join('\n');
}

/**
 * Parses delimited text with quote support (Excel copy leaves quotes around cells that
 * contain tabs, newlines or quotes). Trailing empty line is dropped.
 */
export function parseDelimited(text: string, delimiter: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = '';
  let inQuotes = false;
  let index = 0;
  const normalized = text.replace(/\r\n/g, '\n').replace(/\r/g, '\n');

  const endField = () => {
    row.push(field);
    field = '';
  };
  const endRow = () => {
    endField();
    rows.push(row);
    row = [];
  };

  while (index < normalized.length) {
    const char = normalized[index];
    if (inQuotes) {
      if (char === '"') {
        if (normalized[index + 1] === '"') {
          field += '"';
          index += 2;
          continue;
        }
        inQuotes = false;
        index += 1;
        continue;
      }
      field += char;
      index += 1;
      continue;
    }
    if (char === '"' && field === '') {
      inQuotes = true;
      index += 1;
      continue;
    }
    if (char === delimiter) {
      endField();
      index += 1;
      continue;
    }
    if (char === '\n') {
      endRow();
      index += 1;
      continue;
    }
    field += char;
    index += 1;
  }
  if (field !== '' || row.length > 0) {
    endRow();
  }
  while (rows.length > 0 && rows[rows.length - 1].every((cell) => cell === '')) {
    rows.pop();
  }
  return rows;
}

export const parseTsv = (text: string): string[][] => parseDelimited(text, '\t');
export const parseCsv = (text: string): string[][] => parseDelimited(text, ',');

/** Parses a numeric cell value, returning null for blanks and rejects for junk. */
export function parseNumericCell(text: string): { value: number | null; error: string | null } {
  const trimmed = text.trim();
  if (trimmed === '') return { value: null, error: null };
  const normalized = trimmed.replace(/,/g, '');
  const parsed = Number(normalized);
  if (!Number.isFinite(parsed)) {
    return { value: null, error: `숫자가 아닙니다: "${trimmed}"` };
  }
  return { value: parsed, error: null };
}
