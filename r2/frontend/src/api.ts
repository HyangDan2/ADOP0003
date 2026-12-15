/**
 * Wire types and fetch helpers for the R2 B0.1 reference API.
 *
 * These mirror `r2/backend/core/contracts` (Gate A, contract v1). The UI never
 * computes a price, a line cost or a total: it only formats numbers the API
 * returned.
 */

export type PriceBasis =
  | 'confirmed'
  | 'contract_fixed'
  | 'estimated_model'
  | 'estimated_similar'
  | 'needs_review';

export type Completeness = 'complete' | 'incomplete';
export type SpecValueType = 'number' | 'integer' | 'text' | 'category';
export type SpecValue = string | number;

export interface SpecDefinition {
  key: string;
  label: string;
  value_type: SpecValueType;
  unit?: string | null;
  required: boolean;
  options: string[];
  min_value?: number | null;
  max_value?: number | null;
  sort_order: number;
}

export interface Part {
  part_id: string;
  code: string;
  name: string;
  category: string;
  spec_definitions: SpecDefinition[];
  default_currency: string;
  default_price_unit: string;
  status: string;
  origin: string;
  revision: number;
}

export interface KpiSet {
  managed_parts: number;
  product_models: number;
  price_observations: number;
  new_price_observations_7d: number;
  recent_cost_change_pct: number | null;
  incomplete_models: number;
  attention_parts: number;
}

export interface ProductCostBar {
  product_model_id: string;
  name: string;
  currency: string;
  total_material_cost: number | null;
  previous_total: number | null;
  delta_pct: number | null;
  completeness: Completeness;
}

export interface CompositionSlice {
  part_name: string;
  category: string;
  line_cost: number;
  share: number;
}

export interface CostComposition {
  product_model_id: string;
  product_name: string;
  total_material_cost: number;
  denominator: string;
  slices: CompositionSlice[];
}

export interface PartChangeRow {
  part_id: string;
  name: string;
  previous_price: number;
  latest_price: number;
  change_pct: number;
  currency: string;
  effective_from: string;
}

export interface AttentionRow {
  part_id: string;
  name: string;
  reason: string;
  detail: string;
}

export interface TrendPoint {
  date: string;
  observations: number;
}

export interface DashboardResponse {
  summary: KpiSet;
  product_costs: ProductCostBar[];
  cost_composition: CostComposition | null;
  price_change_top_parts: PartChangeRow[];
  attention_parts: AttentionRow[];
  observation_trend: TrendPoint[];
  generated_at: string;
}

export interface PartListItem {
  part_id: string;
  code: string;
  name: string;
  category: string;
  spec_count: number;
  observation_count: number;
  latest_price: number | null;
  currency: string | null;
  latest_effective_from: string | null;
  model_status: string;
  last_known_issue: string | null;
  updated_at: string;
}

export interface PartListResponse {
  items: PartListItem[];
  page: { total: number; limit: number; offset: number };
  categories: string[];
}

export interface SpecPriceRow {
  observation_id: string;
  spec_values: Record<string, SpecValue>;
  unit_price: number;
  currency: string;
  price_unit: string;
  effective_from: string;
  recorded_at: string;
  revision_no: number;
  source: string;
  state: string;
}

export interface SpecPriceTable {
  part_id: string;
  currency: string;
  price_unit: string;
  spec_definitions: SpecDefinition[];
  rows: SpecPriceRow[];
  distinct_spec_count: number;
}

export interface PriceTrendSeries {
  part_id: string;
  currency: string;
  price_unit: string;
  points: { effective_from: string; unit_price: number; observation_id: string }[];
  model_status: string;
  model_rmse: number | null;
  model_observation_count: number;
}

export interface PriceQuote {
  part_id: string;
  spec_values: Record<string, SpecValue>;
  basis: PriceBasis;
  unit_price: number | null;
  currency: string;
  price_unit: string;
  source_observation_id: string | null;
  model_id: string | null;
  sample_count: number;
  confidence: number | null;
  issues: string[];
  notes: string[];
  computed_at: string;
}

export interface PartDetailResponse {
  part: Part;
  observation_count: number;
  latest_price: number | null;
  latest_effective_from: string | null;
  latest_quote: PriceQuote | null;
}

export interface BomLineCost {
  bom_line_id: string;
  part_id: string;
  part_name: string;
  category: string;
  spec_values: Record<string, SpecValue>;
  quantity: number;
  quantity_unit: string;
  unit_price: number | null;
  price_basis: PriceBasis;
  currency: string;
  line_cost: number | null;
  issues: string[];
}

export interface MaterialCost {
  product_model_id: string;
  product_name: string;
  currency: string;
  completeness: Completeness;
  lines: BomLineCost[];
  total_material_cost: number | null;
  shares: { bom_line_id: string; part_name: string; category: string; line_cost: number; share: number }[];
  basis_counts: Record<string, number>;
  computed_at: string;
}

export interface ProductModel {
  product_model_id: string;
  code: string;
  name: string;
  description: string;
  currency: string;
  status: string;
  revision: number;
}

export interface ProductListItem {
  product_model_id: string;
  code: string;
  name: string;
  line_count: number;
  completeness: Completeness;
  total_material_cost: number | null;
  currency: string;
  delta_pct: number | null;
  updated_at: string;
}

export interface ProductListResponse {
  items: ProductListItem[];
  page: { total: number; limit: number; offset: number };
}

export interface ProductCostDelta {
  product_model_id: string;
  product_name: string;
  before_total: number | null;
  after_total: number | null;
  delta_amount: number | null;
  delta_pct: number | null;
  completeness: Completeness;
  currency: string;
}

export interface ProductDetailResponse {
  product: ProductModel;
  cost: MaterialCost;
  previous_cost: MaterialCost | null;
  recent_deltas: ProductCostDelta[];
}

export interface UpdateEvent {
  update_id: string;
  at: string;
  kind: string;
  status: string;
  message: string;
  part_ids: string[];
  affected: ProductCostDelta[];
  restored_from: string | null;
}

export interface UpdateListItem {
  update_id: string;
  at: string;
  kind: string;
  status: string;
  part_count: number;
  affected_count: number;
  net_delta_amount: number | null;
  message: string;
  restorable: boolean;
}

export interface UpdateListResponse {
  items: UpdateListItem[];
  page: { total: number; limit: number; offset: number };
}

export interface CostSnapshot {
  snapshot_id: string;
  product_model_id: string;
  computed_at: string;
  completeness: Completeness;
  total_material_cost: number | null;
  currency: string;
  lines: BomLineCost[];
}

export interface UpdateDetailResponse {
  event: UpdateEvent;
  before: CostSnapshot[];
  after: CostSnapshot[];
  restorable: boolean;
}

export interface Scenario {
  scenario_id: string;
  name: string;
  description: string;
  rows: number;
}

export interface ScenarioListResponse {
  items: Scenario[];
  pending: { pending: boolean; label: string | null; rows: number };
}

export interface StageResult {
  scenario_id: string;
  name: string;
  description: string;
  staged: number;
  skipped_duplicates: number;
  rejected: number;
  errors: { row: number; message: string }[];
  pending: boolean;
}

export interface RefreshResult {
  event: UpdateEvent;
  affected: ProductCostDelta[];
  unchanged: string[];
}

export interface BomLineInput {
  part_id: string;
  spec_values: Record<string, SpecValue>;
  quantity: number;
  quantity_unit: string;
  price_mode: 'auto' | 'fixed';
  fixed_unit_price?: number | null;
  fixed_currency?: string | null;
  note?: string;
}

export interface PartCreatePayload {
  code: string;
  name: string;
  category: string;
  spec_definitions: {
    key: string;
    label: string;
    value_type: SpecValueType;
    unit?: string | null;
    required: boolean;
    options: string[];
    min_value?: number | null;
    max_value?: number | null;
    sort_order: number;
  }[];
  default_currency: string;
  default_price_unit: string;
}

export interface ImportRowError {
  row: number;
  column: string | null;
  code: string;
  message: string;
}

export interface PriceInputRowPayload {
  part_code: string;
  spec_values: Record<string, SpecValue>;
  unit_price: number;
  currency?: string | null;
  price_unit?: string | null;
  effective_from: string;
  source?: string;
  note?: string;
}

export interface BulkPriceResponse {
  batch_id: string;
  dry_run: boolean;
  rows_read: number;
  applied: number;
  revised: number;
  skipped_duplicates: number;
  rejected: number;
  errors: ImportRowError[];
  affected: ProductCostDelta[];
  update: UpdateEvent | null;
}

export interface RegisterPriceResult {
  observation: SpecPriceRow;
  superseded: SpecPriceRow | null;
  quote_after: PriceQuote | null;
  affected: ProductCostDelta[];
  update: UpdateEvent;
}

export interface RestoreResult {
  event: UpdateEvent;
  restored_event: UpdateEvent;
  affected: ProductCostDelta[];
  skipped: string[];
}

const API = '/api/v2';

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API}${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...init,
  });
  if (!response.ok) {
    let detail = `HTTP ${response.status}`;
    try {
      const body = (await response.json()) as { detail?: string; error?: string };
      detail = body.detail || body.error || detail;
    } catch {
      /* keep the status text */
    }
    throw new Error(detail);
  }
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

export const api = {
  dashboard: (modelId?: string) =>
    request<DashboardResponse>(`/dashboard${modelId ? `?model_id=${encodeURIComponent(modelId)}` : ''}`),  parts: (params: { q?: string; category?: string; limit?: number; offset?: number; sort?: string }) => {
    const search = new URLSearchParams();
    if (params.q) search.set('q', params.q);
    if (params.category) search.set('category', params.category);
    search.set('limit', String(params.limit ?? 50));
    search.set('offset', String(params.offset ?? 0));
    if (params.sort) search.set('sort', params.sort);
    return request<PartListResponse>(`/parts?${search.toString()}`);
  },
  partDetail: (partId: string) => request<PartDetailResponse>(`/parts/${encodeURIComponent(partId)}`),
  priceTable: (partId: string) => request<SpecPriceTable>(`/parts/${encodeURIComponent(partId)}/price-table`),
  priceTrend: (partId: string) => request<PriceTrendSeries>(`/parts/${encodeURIComponent(partId)}/price-trend`),
  estimate: (partId: string, spec: Record<string, SpecValue>) =>
    request<{ quote: PriceQuote; part_id: string; part_name: string }>(
      `/parts/${encodeURIComponent(partId)}/estimate`,
      { method: 'POST', body: JSON.stringify({ spec_values: spec }) },
    ),
  registerPrice: (
    partId: string,
    payload: {
      spec_values: Record<string, SpecValue>;
      unit_price: number;
      effective_from: string;
      currency?: string;
      price_unit?: string;
      note?: string;
    },
  ) =>
    request<RegisterPriceResult>(`/parts/${encodeURIComponent(partId)}/prices`, {
      method: 'POST',
      body: JSON.stringify({ ...payload, source: 'manual' }),
    }),
  createPart: (payload: PartCreatePayload) =>
    request<Part>('/parts', { method: 'POST', body: JSON.stringify(payload) }),
  bulkPrices: (rows: PriceInputRowPayload[], dryRun: boolean, source = 'manual') =>
    request<BulkPriceResponse>('/prices/bulk', {
      method: 'POST',
      body: JSON.stringify({ rows, dry_run: dryRun, source }),
    }),
  importPrices: (format: 'csv' | 'xlsx', dataBase64: string, dryRun: boolean) =>
    request<BulkPriceResponse>('/prices/import', {
      method: 'POST',
      body: JSON.stringify({ format, data_base64: dataBase64, dry_run: dryRun }),
    }),
  pricesExportUrl: () => `${API}/prices/export`,
  products: () => request<ProductListResponse>('/products?limit=50'),
  createProduct: (payload: {
    code: string;
    name: string;
    description: string;
    currency: string;
    lines: BomLineInput[];
  }) => request<ProductDetailResponse>('/products', { method: 'POST', body: JSON.stringify(payload) }),
  productDetail: (productId: string) =>
    request<ProductDetailResponse>(`/products/${encodeURIComponent(productId)}`),
  saveBom: (productId: string, revision: number, lines: BomLineInput[]) =>
    request<{ product: ProductModel; cost: MaterialCost; previous_cost: MaterialCost | null; update: UpdateEvent }>(
      `/products/${encodeURIComponent(productId)}/bom`,
      { method: 'PUT', body: JSON.stringify({ revision, lines }) },
    ),
  productExportUrl: (productId: string) => `${API}/products/${encodeURIComponent(productId)}/export`,
  updates: () => request<UpdateListResponse>('/updates?limit=50'),
  updateDetail: (updateId: string) =>
    request<UpdateDetailResponse>(`/updates/${encodeURIComponent(updateId)}`),
  restore: (updateId: string, reason: string) =>
    request<RestoreResult>(`/updates/${encodeURIComponent(updateId)}/restore`, {
      method: 'POST',
      body: JSON.stringify({ reason }),
    }),
  scenarios: () => request<ScenarioListResponse>('/scenarios'),
  stageScenario: (scenarioId: string) =>
    request<StageResult>(`/scenarios/${encodeURIComponent(scenarioId)}/stage`, { method: 'POST' }),
  clearPending: () => request<void>('/scenarios/pending', { method: 'DELETE' }),
  refresh: () => request<RefreshResult>('/pricing/refresh', { method: 'POST', body: '{}' }),
};
