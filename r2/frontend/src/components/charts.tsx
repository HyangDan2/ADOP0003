/** Small SVG charts (no external chart dependency — the product must run offline). */

import { compact, money, percent } from '../lib/format';
import type { CompositionSlice, ProductCostBar, TrendPoint } from '../api';

const PALETTE = ['#4c6fff', '#22b8a6', '#f2a33c', '#e0596b', '#8a6cf6', '#3d9bea', '#7f8c99'];

export function CostBars({ bars }: { bars: ProductCostBar[] }) {
  const max = Math.max(...bars.map((bar) => bar.total_material_cost ?? 0), 1);
  return (
    <ul className="bars" aria-label="제품별 총재료비">
      {bars.map((bar, index) => {
        const width = bar.total_material_cost === null ? 100 : (bar.total_material_cost / max) * 100;
        const incomplete = bar.total_material_cost === null;
        return (
          <li key={bar.product_model_id} className={incomplete ? 'bars__row is-incomplete' : 'bars__row'}>
            <span className="bars__label" title={bar.name}>
              {bar.name}
            </span>
            <span className="bars__track">
              <span
                className="bars__fill"
                style={{
                  width: `${Math.max(width, 2)}%`,
                  background: incomplete ? undefined : PALETTE[index % PALETTE.length],
                }}
              />
            </span>
            <span className="bars__value">
              {incomplete ? '산출 불가' : money(bar.total_material_cost)}
              {bar.delta_pct !== null && (
                <em className={bar.delta_pct >= 0 ? 'delta up' : 'delta down'}>{percent(bar.delta_pct)}</em>
              )}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

export function CostDonut({ slices, total }: { slices: CompositionSlice[]; total: number }) {
  const radius = 62;
  const circumference = 2 * Math.PI * radius;
  let offset = 0;
  return (
    <div className="donut">
      <svg viewBox="0 0 160 160" role="img" aria-label="부품 비용 구성">
        <circle cx="80" cy="80" r={radius} fill="none" stroke="#eef1f6" strokeWidth="18" />
        {slices.map((slice, index) => {
          const length = slice.share * circumference;
          const circle = (
            <circle
              key={slice.part_name + index}
              cx="80"
              cy="80"
              r={radius}
              fill="none"
              stroke={PALETTE[index % PALETTE.length]}
              strokeWidth="18"
              strokeDasharray={`${length} ${circumference - length}`}
              strokeDashoffset={-offset}
              transform="rotate(-90 80 80)"
            />
          );
          offset += length;
          return circle;
        })}
        <text x="80" y="76" textAnchor="middle" className="donut__total">
          {compact(total)}
        </text>
        <text x="80" y="94" textAnchor="middle" className="donut__unit">
          원
        </text>
      </svg>
      <ul className="donut__legend">
        {slices.slice(0, 6).map((slice, index) => (
          <li key={slice.part_name + index}>
            <span className="swatch" style={{ background: PALETTE[index % PALETTE.length] }} />
            <span className="donut__name">{slice.part_name}</span>
            <span className="donut__share">{Math.round(slice.share * 100)}%</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function TrendChart({ points }: { points: TrendPoint[] }) {
  const width = 420;
  const height = 110;
  const max = Math.max(...points.map((point) => point.observations), 1);
  const step = points.length > 1 ? width / (points.length - 1) : width;
  const line = points
    .map((point, index) => `${index === 0 ? 'M' : 'L'} ${index * step} ${height - (point.observations / max) * (height - 16) - 4}`)
    .join(' ');
  const area = `${line} L ${width} ${height} L 0 ${height} Z`;
  const total = points.reduce((sum, point) => sum + point.observations, 0);
  return (
    <div className="trend">
      <svg viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" role="img" aria-label="신규 가격 실적 추이">
        <path d={area} fill="rgba(76,111,255,0.10)" />
        <path d={line} fill="none" stroke="#4c6fff" strokeWidth="2" />
      </svg>
      <div className="trend__foot">
        <span>{points.length}일</span>
        <strong>{total}건</strong>
      </div>
    </div>
  );
}

export function Sparkline({ values }: { values: number[] }) {
  if (values.length < 2) return <span className="muted">추이 없음</span>;
  const width = 180;
  const height = 46;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const step = width / (values.length - 1);
  const line = values
    .map((value, index) => `${index === 0 ? 'M' : 'L'} ${index * step} ${height - ((value - min) / span) * (height - 6) - 3}`)
    .join(' ');
  return (
    <svg viewBox={`0 0 ${width} ${height}`} className="spark" role="img" aria-label="가격 추이">
      <path d={line} fill="none" stroke="#22b8a6" strokeWidth="2" />
    </svg>
  );
}
