import { describe, expect, it } from 'vitest';
import { buildXlsx } from '../src/lib/xlsx';

function asText(bytes: Uint8Array): string {
  return new TextDecoder('utf-8', { fatal: false }).decode(bytes);
}

describe('dependency-free XLSX writer', () => {
  const workbook = buildXlsx([
    {
      name: 'Impact',
      rows: [
        ['combination_id', 'before', 'after', 'delta'],
        ['cmb_1', 100, 104.5, 4.5],
        ['cmb_2', 90, 88.25, -1.75],
      ],
    },
    { name: 'Run', rows: [['base_model', 'mdl_1']] },
  ]);

  it('produces a ZIP archive with the local file signature', () => {
    expect(workbook[0]).toBe(0x50);
    expect(workbook[1]).toBe(0x4b);
    expect(workbook[2]).toBe(0x03);
    expect(workbook[3]).toBe(0x04);
  });

  it('stores every OOXML part the minimal workbook needs', () => {
    const text = asText(workbook);
    for (const part of [
      '[Content_Types].xml',
      '_rels/.rels',
      'xl/workbook.xml',
      'xl/_rels/workbook.xml.rels',
      'xl/styles.xml',
      'xl/worksheets/sheet1.xml',
      'xl/worksheets/sheet2.xml',
    ]) {
      expect(text).toContain(part);
    }
  });

  it('writes numbers as numeric cells and text as inline strings', () => {
    const text = asText(workbook);
    expect(text).toContain('<c r="B2"><v>100</v></c>');
    expect(text).toContain('<c r="D3"><v>-1.75</v></c>');
    expect(text).toContain('t="inlineStr"');
    expect(text).toContain('cmb_1');
  });

  it('escapes XML-sensitive characters and truncates long sheet names', () => {
    const text = asText(
      buildXlsx([
        {
          name: 'a/b:c*d?e[f]g'.repeat(4),
          rows: [['<tag>', 'A & B', 'quote"d']],
        },
      ]),
    );
    expect(text).toContain('&lt;tag&gt;');
    expect(text).toContain('A &amp; B');
    expect(text).toContain('quote&quot;d');
    expect(text).not.toContain('a/b:c*d?e[f]g');
  });

  it('keeps an empty sheet valid', () => {
    const text = asText(buildXlsx([{ name: 'Empty', rows: [] }]));
    expect(text).toContain('<sheetData></sheetData>');
  });
});
