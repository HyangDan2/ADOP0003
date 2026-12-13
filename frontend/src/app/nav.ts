export const SECTIONS = [
  { key: 'overview', label: '개요', hint: 'Overview', icon: '▤' },
  { key: 'factors', label: '인자·응답', hint: 'Factor Manager', icon: '⊞' },
  { key: 'worksheet', label: '배합 워크시트', hint: 'Combination Worksheet', icon: '▦' },
  { key: 'model', label: '모델 스튜디오', hint: 'Model Studio', icon: '⌁' },
  { key: 'adaptive', label: '적응 갱신', hint: 'Adaptive Update', icon: '↻' },
  { key: 'impact', label: '영향 분석', hint: 'Impact Analysis', icon: '◫' },
  { key: 'history', label: '이력·설정', hint: 'History & Settings', icon: '≡' },
] as const;

export type SectionKey = (typeof SECTIONS)[number]['key'];

export function sectionLabel(key: SectionKey): string {
  return SECTIONS.find((section) => section.key === key)?.label ?? key;
}
