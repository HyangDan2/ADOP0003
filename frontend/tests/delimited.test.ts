import { describe, expect, it } from 'vitest';
import {
  escapeCsv,
  parseCsv,
  parseDelimited,
  parseNumericCell,
  parseTsv,
  toCsv,
  toTsv,
} from '../src/lib/delimited';
import { base64ToBytes, bytesToBase64 } from '../src/lib/files';

describe('delimited text', () => {
  it('escapes CSV fields that contain separators or quotes', () => {
    expect(escapeCsv('plain')).toBe('plain');
    expect(escapeCsv('a,b')).toBe('"a,b"');
    expect(escapeCsv('say "hi"')).toBe('"say ""hi"""');
    expect(escapeCsv(null)).toBe('');
    expect(toCsv(['a', 'b'], [[1, 'x,y']])).toBe('a,b\r\n1,"x,y"\r\n');
  });

  it('round-trips TSV including quoted newlines', () => {
    const rows = [
      ['cmb_1', '45', ''],
      ['cmb_2', '3.14', 'note'],
    ];
    expect(parseTsv(toTsv(rows))).toEqual(rows);

    const quoted = parseTsv('a\t"line1\nline2"\t"tab\there"');
    expect(quoted).toEqual([['a', 'line1\nline2', 'tab\there']]);
  });

  it('parses Excel-style CSV with escaped quotes', () => {
    expect(parseCsv('a,"b ""quoted""",c\n1,2,3')).toEqual([
      ['a', 'b "quoted"', 'c'],
      ['1', '2', '3'],
    ]);
  });

  it('drops trailing empty rows but keeps interior blanks', () => {
    expect(parseTsv('a\tb\n\n1\t\n')).toEqual([['a', 'b'], [''], ['1', '']]);
  });

  it('validates numeric cells and rejects junk with a reason', () => {
    expect(parseNumericCell('')).toEqual({ value: null, error: null });
    expect(parseNumericCell(' 1,234.5 ')).toEqual({ value: 1234.5, error: null });
    expect(parseNumericCell('abc').error).toContain('숫자가 아닙니다');
  });

  it('parses with an explicit delimiter', () => {
    expect(parseDelimited('a;b;c', ';')).toEqual([['a', 'b', 'c']]);
  });
});

describe('base64 helpers', () => {
  it('round-trips binary payloads', () => {
    const bytes = new Uint8Array([0, 1, 2, 250, 255]);
    const encoded = bytesToBase64(bytes);
    expect(base64ToBytes(encoded)).toEqual(bytes);
  });
});
