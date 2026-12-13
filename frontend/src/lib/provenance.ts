/** Provenance vocabulary: ACTUAL / PREDICTED / MISSING always carry text and a glyph. */

import type { DataValueType } from '../api/types';

export interface ProvenanceMeta {
  label: string;
  glyph: string;
  tone: 'ok' | 'info' | 'muted';
  description: string;
}

export const PROVENANCE: Record<DataValueType, ProvenanceMeta> = {
  ACTUAL: {
    label: 'ACTUAL',
    glyph: '●',
    tone: 'ok',
    description: '실측값 · 학습 입력으로 사용됩니다.',
  },
  PREDICTED: {
    label: 'PREDICTED',
    glyph: '◇',
    tone: 'info',
    description: '모델 예측값 · 학습 입력이 될 수 없고 ACTUAL로 승격되지 않습니다.',
  },
  MISSING: {
    label: 'MISSING',
    glyph: '—',
    tone: 'muted',
    description: '값 없음 · 실측도 예측도 등록되지 않았습니다.',
  },
};

export type RowProvenance = DataValueType | 'PARTIAL';

export function rowProvenance(actual: number, predicted: number, total: number): RowProvenance {
  if (total === 0) return 'MISSING';
  if (actual === total) return 'ACTUAL';
  if (actual === 0 && predicted === 0) return 'MISSING';
  if (actual === 0 && predicted === total) return 'PREDICTED';
  return 'PARTIAL';
}

export function provenanceLabel(state: RowProvenance): string {
  return state === 'PARTIAL' ? 'PARTIAL' : PROVENANCE[state].label;
}
