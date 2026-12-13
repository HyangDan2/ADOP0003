/**
 * Offline SVG charts.
 *
 * Plotly is not in the frozen bundle and a 3 MB chart runtime is wrong for a closed-network
 * desktop workbench, so WO-0004 renders scatter / bar / histogram / heatmap / line charts as
 * plain SVG with the same data it got from the API. No external asset, no canvas, no CDN.
 */

import type { ReactNode } from 'react';

const WIDTH = 720;

export interface Point {
  x: number;
  y: number;
  label?: string;
  tone?: 'accent' | 'info' | 'warn' | 'danger';
}

function niceTicks(min: number, max: number, count = 5): number[] {
  if (!Number.isFinite(min) || !Number.isFinite(max)) return [];
  if (min === max) {
    const delta = Math.abs(min) || 1;
    min -= delta / 2;
    max += delta / 2;
  }
  const span = max - min;
  const step = Math.pow(10, Math.floor(Math.log10(span / count)));
  const error = (span / count) / step;
  const factor = error >= 7.5 ? 10 : error >= 3.5 ? 5 : error >= 1.5 ? 2 : 1;
  const niceStep = factor * step;
  const start = Math.ceil(min / niceStep) * niceStep;
  const ticks: number[] = [];
  for (let value = start; value <= max + niceStep * 0.001; value += niceStep) {
    ticks.push(Number(value.toFixed(10)));
  }
  return ticks;
}

function formatTick(value: number): string {
  if (value === 0) return '0';
  const magnitude = Math.abs(value);
  if (magnitude >= 10000 || magnitude < 0.01) return value.toExponential(1);
  if (magnitude >= 100) return String(Math.round(value));
  return String(Number(value.toFixed(2)));
}

function Axes({
  x,
  y,
  w,
  h,
  xDomain,
  yDomain,
  xLabel,
  yLabel,
  xTicks = 5,
  yTicks = 5,
}: {
  x: number;
  y: number;
  w: number;
  h: number;
  xDomain: [number, number];
  yDomain: [number, number];
  xLabel?: string;
  yLabel?: string;
  xTicks?: number;
  yTicks?: number;
}) {
  const yTickValues = niceTicks(yDomain[0], yDomain[1], yTicks);
  const xTickValues = niceTicks(xDomain[0], xDomain[1], xTicks);
  const scaleY = (value: number) => y + h - ((value - yDomain[0]) / (yDomain[1] - yDomain[0] || 1)) * h;
  const scaleX = (value: number) => x + ((value - xDomain[0]) / (xDomain[1] - xDomain[0] || 1)) * w;
  return (
    <g className="chart-axes">
      {yTickValues.map((value) => (
        <g key={`y-${value}`}>
          <line x1={x} x2={x + w} y1={scaleY(value)} y2={scaleY(value)} className="grid" />
          <text x={x - 8} y={scaleY(value) + 4} textAnchor="end" className="tick">
            {formatTick(value)}
          </text>
        </g>
      ))}
      {xTickValues.map((value) => (
        <g key={`x-${value}`}>
          <line x1={scaleX(value)} x2={scaleX(value)} y1={y} y2={y + h} className="grid" />
          <text x={scaleX(value)} y={y + h + 18} textAnchor="middle" className="tick">
            {formatTick(value)}
          </text>
        </g>
      ))}
      <line x1={x} x2={x} y1={y} y2={y + h} className="axis" />
      <line x1={x} x2={x + w} y1={y + h} y2={y + h} className="axis" />
      {xLabel ? (
        <text x={x + w / 2} y={y + h + 40} textAnchor="middle" className="axis-label">
          {xLabel}
        </text>
      ) : null}
      {yLabel ? (
        <text x={x - 46} y={y + h / 2} textAnchor="middle" transform={`rotate(-90 ${x - 46} ${y + h / 2})`} className="axis-label">
          {yLabel}
        </text>
      ) : null}
    </g>
  );
}

export function ChartEmpty({ height = 240, message = '표시할 데이터가 없습니다.' }: { height?: number; message?: string }) {
  return (
    <div className="chart-empty" style={{ minHeight: height }}>
      {message}
    </div>
  );
}

export function ScatterPlot({
  points,
  xLabel,
  yLabel,
  diagonal = false,
  height = 320,
  xDomainOverride,
  yDomainOverride,
}: {
  points: Point[];
  xLabel?: string;
  yLabel?: string;
  diagonal?: boolean;
  height?: number;
  xDomainOverride?: [number, number];
  yDomainOverride?: [number, number];
}) {
  if (points.length === 0) {
    return <ChartEmpty height={height} />;
  }
  const margin = { top: 14, right: 18, bottom: 46, left: 62 };
  const width = WIDTH;
  const innerW = width - margin.left - margin.right;
  const innerH = height - margin.top - margin.bottom;
  const xs = points.map((point) => point.x);
  const ys = points.map((point) => point.y);
  const xDomain = xDomainOverride ?? [Math.min(...xs, ...ys), Math.max(...xs, ...ys)];
  const yDomain = yDomainOverride ?? xDomain;
  const paddedX: [number, number] = [xDomain[0], xDomain[1]];
  const paddedY: [number, number] = [yDomain[0], yDomain[1]];
  const scaleX = (value: number) =>
    margin.left + ((value - paddedX[0]) / (paddedX[1] - paddedX[0] || 1)) * innerW;
  const scaleY = (value: number) =>
    margin.top + innerH - ((value - paddedY[0]) / (paddedY[1] - paddedY[0] || 1)) * innerH;

  return (
    <svg
      className="chart"
      viewBox={`0 0 ${width} ${height}`}
      role="img"
      aria-label={`${xLabel ?? 'X'} 대 ${yLabel ?? 'Y'} 산점도, ${points.length}개 점`}
    >
      <Axes
        x={margin.left}
        y={margin.top}
        w={innerW}
        h={innerH}
        xDomain={paddedX}
        yDomain={paddedY}
        xLabel={xLabel}
        yLabel={yLabel}
      />
      {diagonal ? (
        <line
          x1={scaleX(paddedX[0])}
          y1={scaleY(paddedY[0])}
          x2={scaleX(paddedX[1])}
          y2={scaleY(paddedY[1])}
          className="reference"
        />
      ) : null}
      {points.map((point, index) => (
        <circle
          key={`${point.x}-${point.y}-${index}`}
          cx={scaleX(point.x)}
          cy={scaleY(point.y)}
          r={4}
          className={`dot ${point.tone ?? 'accent'}`}
        >
          <title>{point.label ?? `${formatTick(point.x)} → ${formatTick(point.y)}`}</title>
        </circle>
      ))}
    </svg>
  );
}

export interface BarItem {
  label: string;
  value: number;
  tone?: 'accent' | 'info' | 'warn' | 'danger';
  hint?: string;
}

export function BarChart({
  items,
  valueLabel,
  height,
  formatValue = (value: number) => formatTick(value),
}: {
  items: BarItem[];
  valueLabel?: string;
  height?: number;
  formatValue?: (value: number) => string;
}) {
  if (items.length === 0) {
    return <ChartEmpty height={height ?? 240} />;
  }
  const rowHeight = 26;
  const chartHeight = height ?? Math.max(120, items.length * rowHeight + 36);
  const margin = { top: 8, right: 96, bottom: 28, left: 150 };
  const innerW = WIDTH - margin.left - margin.right;
  const innerH = chartHeight - margin.top - margin.bottom;
  const maxAbs = Math.max(...items.map((item) => Math.abs(item.value)), 0.000001);
  const hasNegative = items.some((item) => item.value < 0);
  const scale = (value: number) => (Math.abs(value) / maxAbs) * innerW;
  const zeroX = hasNegative ? margin.left + innerW / 2 : margin.left;
  const barSpan = hasNegative ? innerW / 2 : innerW;
  const scaleValue = (value: number) =>
    hasNegative
      ? margin.left + innerW / 2 + (value / maxAbs) * (barSpan - 4)
      : margin.left + (value / maxAbs) * (barSpan - 4);

  return (
    <svg
      className="chart"
      viewBox={`0 0 ${WIDTH} ${chartHeight}`}
      role="img"
      aria-label={valueLabel ?? '막대 차트'}
    >
      <line x1={zeroX} x2={zeroX} y1={margin.top} y2={margin.top + innerH} className="axis" />
      {items.map((item, index) => {
        const y = margin.top + index * rowHeight + 4;
        const width = Math.max(1, scale(item.value));
        const x = item.value < 0 ? scaleValue(item.value) : zeroX;
        const labelX = item.value < 0 ? x - 6 : x + width + 6;
        return (
          <g key={`${item.label}-${index}`}>
            <text x={margin.left - 10} y={y + 13} textAnchor="end" className="bar-label">
              {item.label}
            </text>
            <rect
              x={x}
              y={y}
              width={width}
              height={rowHeight - 10}
              className={`bar ${item.tone ?? (item.value < 0 ? 'info' : 'accent')}`}
              rx={2}
            >
              <title>{item.hint ?? `${item.label}: ${formatValue(item.value)}`}</title>
            </rect>
            <text
              x={labelX}
              y={y + 13}
              textAnchor={item.value < 0 ? 'end' : 'start'}
              className="bar-value"
            >
              {formatValue(item.value)}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

export function Histogram({
  values,
  binCount = 12,
  xLabel,
  height = 240,
  formatValue = (value: number) => formatTick(value),
}: {
  values: number[];
  binCount?: number;
  xLabel?: string;
  height?: number;
  formatValue?: (value: number) => string;
}) {
  if (values.length === 0) {
    return <ChartEmpty height={height} />;
  }
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || Math.abs(max) || 1;
  const binWidth = span / binCount;
  const bins = new Array(binCount).fill(0) as number[];
  for (const value of values) {
    const index = Math.min(binCount - 1, Math.max(0, Math.floor((value - min) / binWidth)));
    bins[index] += 1;
  }
  const maxCount = Math.max(...bins, 1);
  const margin = { top: 12, right: 18, bottom: 46, left: 56 };
  const innerW = WIDTH - margin.left - margin.right;
  const innerH = height - margin.top - margin.bottom;
  const barWidth = innerW / binCount;
  const yTicks = niceTicks(0, maxCount, 4);

  return (
    <svg className="chart" viewBox={`0 0 ${WIDTH} ${height}`} role="img" aria-label="히스토그램">
      {yTicks.map((tick) => (
        <g key={tick}>
          <line
            x1={margin.left}
            x2={margin.left + innerW}
            y1={margin.top + innerH - (tick / maxCount) * innerH}
            y2={margin.top + innerH - (tick / maxCount) * innerH}
            className="grid"
          />
          <text
            x={margin.left - 8}
            y={margin.top + innerH - (tick / maxCount) * innerH + 4}
            textAnchor="end"
            className="tick"
          >
            {formatTick(tick)}
          </text>
        </g>
      ))}
      {bins.map((count, index) => {
        const barHeight = (count / maxCount) * innerH;
        const start = min + index * binWidth;
        const end = start + binWidth;
        return (
          <g key={index}>
            <rect
              x={margin.left + index * barWidth + 1}
              y={margin.top + innerH - barHeight}
              width={Math.max(1, barWidth - 2)}
              height={barHeight}
              className="bar accent"
              rx={2}
            >
              <title>{`${formatValue(start)} ~ ${formatValue(end)}: ${count}개`}</title>
            </rect>
            {index % Math.ceil(binCount / 6) === 0 ? (
              <text
                x={margin.left + index * barWidth}
                y={margin.top + innerH + 18}
                textAnchor="middle"
                className="tick"
              >
                {formatValue(start)}
              </text>
            ) : null}
          </g>
        );
      })}
      <line
        x1={margin.left}
        x2={margin.left + innerW}
        y1={margin.top + innerH}
        y2={margin.top + innerH}
        className="axis"
      />
      {xLabel ? (
        <text x={margin.left + innerW / 2} y={height - 6} textAnchor="middle" className="axis-label">
          {xLabel}
        </text>
      ) : null}
    </svg>
  );
}

export interface HeatmapCell {
  row: number;
  column: number;
  value: number | null;
  label?: string;
}

export function Heatmap({
  rows,
  columns,
  cells,
  formatValue = (value: number) => formatTick(value),
  diverging = false,
  rowLabel,
  columnLabel,
}: {
  rows: string[];
  columns: string[];
  cells: HeatmapCell[];
  formatValue?: (value: number) => string;
  diverging?: boolean;
  rowLabel?: string;
  columnLabel?: string;
}) {
  if (rows.length === 0 || columns.length === 0) {
    return <ChartEmpty height={200} message="축을 선택하면 Heatmap이 표시됩니다." />;
  }
  const cellW = Math.max(46, Math.min(110, 520 / columns.length));
  const cellH = 34;
  const margin = { top: 26, right: 16, bottom: 18, left: 130 };
  const width = margin.left + cellW * columns.length + margin.right;
  const height = margin.top + cellH * rows.length + margin.bottom;
  const values = cells.map((cell) => cell.value).filter((value): value is number => value !== null);
  const maxAbs = Math.max(...values.map((value) => Math.abs(value)), 0.000001);

  return (
    <svg className="chart" viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Heatmap">
      {columns.map((column, index) => (
        <text
          key={column}
          x={margin.left + index * cellW + cellW / 2}
          y={16}
          textAnchor="middle"
          className="bar-label"
        >
          {column}
        </text>
      ))}
      {rows.map((row, rowIndex) => (
        <g key={row}>
          <text
            x={margin.left - 8}
            y={margin.top + rowIndex * cellH + cellH / 2 + 4}
            textAnchor="end"
            className="bar-label"
          >
            {row}
          </text>
          {columns.map((column, columnIndex) => {
            const cell = cells.find(
              (item) => item.row === rowIndex && item.column === columnIndex,
            );
            const value = cell?.value ?? null;
            const intensity = value === null ? 0 : Math.min(1, Math.abs(value) / maxAbs);
            const tone = diverging ? (value !== null && value < 0 ? 'var(--info)' : 'var(--danger)') : 'var(--accent)';
            return (
              <g key={`${row}-${column}`}>
                <rect
                  x={margin.left + columnIndex * cellW}
                  y={margin.top + rowIndex * cellH}
                  width={cellW - 2}
                  height={cellH - 2}
                  rx={3}
                  fill={value === null ? 'var(--bg-soft)' : tone}
                  fillOpacity={value === null ? 1 : 0.12 + intensity * 0.82}
                  stroke="var(--line)"
                >
                  <title>
                    {`${row} × ${column}: ${value === null ? '데이터 없음' : formatValue(value)}`}
                  </title>
                </rect>
                <text
                  x={margin.left + columnIndex * cellW + cellW / 2 - 1}
                  y={margin.top + rowIndex * cellH + cellH / 2 + 4}
                  textAnchor="middle"
                  className={intensity > 0.55 ? 'heat-value strong' : 'heat-value'}
                >
                  {value === null ? '—' : formatValue(value)}
                </text>
              </g>
            );
          })}
        </g>
      ))}
      {rowLabel || columnLabel ? (
        <text x={8} y={height - 4} className="axis-label">
          {[rowLabel, columnLabel].filter(Boolean).join(' / ')}
        </text>
      ) : null}
    </svg>
  );
}

export interface SeriesPoint {
  x: number;
  y: number;
  label?: string;
}

export function LineChart({
  series,
  xLabel,
  yLabel,
  height = 280,
  xTickLabels,
}: {
  series: Array<{ name: string; points: SeriesPoint[]; tone?: 'accent' | 'info' | 'warn' | 'danger' }>;
  xLabel?: string;
  yLabel?: string;
  height?: number;
  xTickLabels?: string[];
}) {
  const points = series.flatMap((item) => item.points);
  if (points.length === 0) {
    return <ChartEmpty height={height} />;
  }
  const margin = { top: 16, right: 20, bottom: 52, left: 66 };
  const innerW = WIDTH - margin.left - margin.right;
  const innerH = height - margin.top - margin.bottom;
  const xs = points.map((point) => point.x);
  const ys = points.map((point) => point.y);
  const xDomain: [number, number] = [Math.min(...xs), Math.max(...xs)];
  if (xDomain[0] === xDomain[1]) {
    xDomain[0] -= 0.5;
    xDomain[1] += 0.5;
  }
  const yMin = Math.min(...ys, 0);
  const yMax = Math.max(...ys, 0);
  const padding = (yMax - yMin) * 0.12 || 0.5;
  const scaleX = (value: number) =>
    margin.left + ((value - xDomain[0]) / (xDomain[1] - xDomain[0])) * innerW;
  const scaleY = (value: number) =>
    margin.top + innerH - ((value - (yMin - padding)) / (yMax + padding - (yMin - padding))) * innerH;

  return (
    <svg className="chart" viewBox={`0 0 ${WIDTH} ${height}`} role="img" aria-label="추세 차트">
      <Axes
        x={margin.left}
        y={margin.top}
        w={innerW}
        h={innerH}
        xDomain={xDomain}
        yDomain={[yMin - padding, yMax + padding]}
        xLabel={xLabel}
        yLabel={yLabel}
        xTicks={Math.min(6, Math.max(2, points.length))}
      />
      {series.map((item, seriesIndex) => {
        const path = item.points
          .slice()
          .sort((a, b) => a.x - b.x)
          .map((point, index) => `${index === 0 ? 'M' : 'L'}${scaleX(point.x)},${scaleY(point.y)}`)
          .join(' ');
        return (
          <g key={item.name}>
            <path d={path} className={`line ${item.tone ?? 'accent'}`} fill="none" />
            {item.points.map((point, index) => (
              <circle
                key={`${seriesIndex}-${index}`}
                cx={scaleX(point.x)}
                cy={scaleY(point.y)}
                r={3.5}
                className={`dot ${item.tone ?? 'accent'}`}
              >
                <title>{point.label ?? `${xTickLabels?.[point.x] ?? point.x}: ${formatTick(point.y)}`}</title>
              </circle>
            ))}
          </g>
        );
      })}
      {xTickLabels
        ? xTickLabels.map((label, index) =>
            index < xTickLabels.length ? (
              <text
                key={`${label}-${index}`}
                x={scaleX(index)}
                y={margin.top + innerH + 34}
                textAnchor="middle"
                className="tick"
              >
                {label}
              </text>
            ) : null,
          )
        : null}
      <g className="legend">
        {series.map((item, index) => (
          <g key={item.name} transform={`translate(${margin.left + index * 110}, ${height - 10})`}>
            <rect width={10} height={10} className={`bar ${item.tone ?? 'accent'}`} rx={2} />
            <text x={14} y={9} className="tick">
              {item.name}
            </text>
          </g>
        ))}
      </g>
    </svg>
  );
}

export function ChartLegend({ children }: { children: ReactNode }) {
  return <div className="chart-legend-inline">{children}</div>;
}
