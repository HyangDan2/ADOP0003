/** Display helpers. No arithmetic on costs happens here — only formatting. */

const moneyFormatters = new Map<string, Intl.NumberFormat>();

function moneyFormatter(currency: string): Intl.NumberFormat {
  const cached = moneyFormatters.get(currency);
  if (cached) return cached;
  const formatter = new Intl.NumberFormat('ko-KR', {
    maximumFractionDigits: 0,
    minimumFractionDigits: 0,
  });
  moneyFormatters.set(currency, formatter);
  return formatter;
}

export function money(value: number | null | undefined, currency = 'KRW'): string {
  if (value === null || value === undefined) return '산출 불가';
  const unit = currency === 'KRW' ? '원' : currency === 'USD' ? ' USD' : ` ${currency}`;
  return `${moneyFormatter(currency).format(value)}${unit}`;
}

export function price(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—';
  const decimals = Math.abs(value) >= 1000 ? 0 : 2;
  return new Intl.NumberFormat('ko-KR', {
    maximumFractionDigits: decimals,
    minimumFractionDigits: 0,
  }).format(value);
}

export function percent(value: number | null | undefined, digits = 1): string {
  if (value === null || value === undefined) return '—';
  const sign = value > 0 ? '+' : '';
  return `${sign}${value.toFixed(digits)}%`;
}

export function compact(value: number): string {
  if (value >= 100_000_000) return `${(value / 100_000_000).toFixed(1)}억`;
  if (value >= 10_000) return `${(value / 10_000).toFixed(1)}만`;
  if (value >= 1_000) return `${(value / 1_000).toFixed(1)}천`;
  return String(value);
}

export function day(iso: string): string {
  return iso.slice(5, 10).replace('-', '.');
}

export function dayTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString('ko-KR', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function specText(spec: Record<string, string | number>, labels?: Record<string, string>): string {
  return Object.keys(spec)
    .sort()
    .map((key) => {
      const label = labels?.[key] ?? key;
      const value = spec[key];
      return typeof value === 'number' ? `${label} ${price(value)}` : `${label} ${value}`;
    })
    .join(' · ');
}

export const basisLabel: Record<string, string> = {
  confirmed: '확정 단가',
  contract_fixed: '고정 단가',
  estimated_model: '학습 추정',
  estimated_similar: '유사 사양 참고',
  needs_review: '확인 필요',
};

export const issueLabel: Record<string, string> = {
  no_confirmed_price: '확정 가격 없음',
  insufficient_data: '가격 근거 부족',
  out_of_domain: '관측 범위 밖 사양',
  unknown_part: '부품 없음',
  unknown_spec_key: '사양 항목 불일치',
  spec_mismatch: '사양 불일치',
  unit_mismatch: '단위 불일치',
  currency_mismatch: '통화 불일치',
  invalid_quantity: '수량 오류',
  model_unavailable: '가격 모델 없음',
  fixed_source_required: '고정 단가 출처 필요',
  similar_needs_approval: '유사 사양 확인 필요',
};

export const kindLabel: Record<string, string> = {
  price_register: '가격 등록',
  price_revise: '가격 갱신',
  price_bulk: '가격 일괄 반영',
  price_import: '가격 가져오기',
  price_void: '가격 취소',
  pricing_refresh: '가격 갱신 실행',
  bom_change: 'BOM 변경',
  restore: '이전 상태 복원',
  sample_load: '샘플 불러오기',
};

export const reasonLabel: Record<string, string> = {
  needs_review: '가격 근거 부족',
  stale_price: '오래된 가격',
  no_model: '학습 부족',
  unpriced_specs: '미등록 사양',
};

export const statusLabel: Record<string, string> = {
  succeeded: '완료',
  failed: '실패',
  rolled_back: '복원됨',
};

export function todayIso(): string {
  const now = new Date();
  const offset = now.getTimezoneOffset();
  return new Date(now.getTime() - offset * 60_000).toISOString().slice(0, 10);
}
