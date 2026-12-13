import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import {
  Button,
  Empty,
  ErrorBox,
  Loading,
  ProvenanceBadge,
  Stat,
  Tabs,
} from '../src/components/ui';
import { BarChart, Heatmap, Histogram, ScatterPlot } from '../src/components/charts';

describe('provenance badge', () => {
  it('shows text and glyph for ACTUAL, PREDICTED and MISSING', () => {
    const { container, rerender } = render(<ProvenanceBadge state="ACTUAL" />);
    expect(screen.getByText('ACTUAL')).toBeTruthy();
    expect(container.textContent).toContain('●');

    rerender(<ProvenanceBadge state="PREDICTED" />);
    expect(screen.getByText('PREDICTED')).toBeTruthy();
    expect(container.textContent).toContain('◇');

    rerender(<ProvenanceBadge state="MISSING" />);
    expect(screen.getByText('MISSING')).toBeTruthy();
    expect(container.textContent).toContain('—');
  });

  it('distinguishes ACTUAL from PREDICTED by tone class, not colour alone', () => {
    const { container, rerender } = render(<ProvenanceBadge state="ACTUAL" />);
    expect(container.querySelector('.pill')?.className).toContain('ok');
    rerender(<ProvenanceBadge state="PREDICTED" />);
    expect(container.querySelector('.pill')?.className).toContain('info');
  });

  it('can render compactly for dense tables', () => {
    render(<ProvenanceBadge state="ACTUAL" compact />);
    expect(screen.queryByText('ACTUAL')).toBeNull();
  });
});

describe('stats and states', () => {
  it('renders a stat with its sub line', () => {
    render(<Stat label="실측 확보율" value="62.5%" sub="ACTUAL 120 / 192" tone="ok" />);
    expect(screen.getByText('실측 확보율')).toBeTruthy();
    expect(screen.getByText('62.5%')).toBeTruthy();
    expect(screen.getByText('ACTUAL 120 / 192')).toBeTruthy();
  });

  it('renders an empty state with guidance', () => {
    render(<Empty title="모델이 없습니다" description="학습을 실행하세요." />);
    expect(screen.getByText('모델이 없습니다')).toBeTruthy();
    expect(screen.getByText('학습을 실행하세요.')).toBeTruthy();
  });

  it('renders error details from the contract envelope', () => {
    render(
      <ErrorBox
        title="모델 학습에 실패했습니다"
        message="데이터가 부족합니다"
        details={[{ field: 'response_ids', reason: 'no actual rows' }]}
      />,
    );
    expect(screen.getByRole('alert')).toBeTruthy();
    expect(screen.getByText('no actual rows')).toBeTruthy();
  });

  it('announces loading with a status role', () => {
    render(<Loading label="불러오는 중" />);
    expect(screen.getByRole('status').textContent).toContain('불러오는 중');
  });
});

describe('buttons and tabs', () => {
  it('disables and marks busy buttons', () => {
    const onClick = vi.fn();
    render(
      <Button tone="primary" busy onClick={onClick}>
        저장
      </Button>,
    );
    const button = screen.getByRole('button');
    expect(button.getAttribute('aria-busy')).toBe('true');
    expect((button as HTMLButtonElement).disabled).toBe(true);
    expect(onClick).not.toHaveBeenCalled();
  });

  it('marks the active tab', () => {
    render(
      <Tabs
        value="models"
        onChange={() => undefined}
        items={[
          { key: 'snapshots', label: '스냅샷', count: 3 },
          { key: 'models', label: '모델', count: 2 },
        ]}
      />,
    );
    const tabs = screen.getAllByRole('tab');
    expect(tabs[0].getAttribute('aria-selected')).toBe('false');
    expect(tabs[1].getAttribute('aria-selected')).toBe('true');
    expect(tabs[1].textContent).toContain('2');
  });
});

describe('charts', () => {
  it('renders one marker per scatter point with an accessible title', () => {
    const { container } = render(
      <ScatterPlot
        points={[
          { x: 1, y: 1.1, label: 'cmb_1' },
          { x: 2, y: 2.2 },
          { x: 3, y: 2.9 },
        ]}
        xLabel="실측"
        yLabel="예측"
        diagonal
      />,
    );
    expect(container.querySelectorAll('circle.dot')).toHaveLength(3);
    expect(container.querySelector('title')?.textContent).toBe('cmb_1');
    expect(container.querySelector('svg')?.getAttribute('aria-label')).toContain('3개 점');
    expect(container.querySelector('.reference')).toBeTruthy();
  });

  it('explains empty chart data instead of drawing a blank axis', () => {
    render(<ScatterPlot points={[]} />);
    expect(screen.getByText('표시할 데이터가 없습니다.')).toBeTruthy();
  });

  it('draws bars for positive and negative values', () => {
    const { container } = render(
      <BarChart
        items={[
          { label: 'cure_temp', value: 1.2 },
          { label: 'resin_ratio', value: -0.8 },
        ]}
      />,
    );
    expect(container.querySelectorAll('rect.bar')).toHaveLength(2);
    expect(container.querySelectorAll('rect.bar.info')).toHaveLength(1);
  });

  it('bins residuals into a histogram', () => {
    const { container } = render(<Histogram values={[-2, -1, 0, 0.5, 1, 3]} binCount={4} />);
    expect(container.querySelectorAll('rect.bar')).toHaveLength(4);
  });

  it('renders heatmap cells and marks empty buckets', () => {
    const { container } = render(
      <Heatmap
        rows={['40', '45']}
        columns={['PET', 'PC']}
        cells={[
          { row: 0, column: 0, value: 4.2 },
          { row: 0, column: 1, value: null },
          { row: 1, column: 0, value: -1.1 },
          { row: 1, column: 1, value: 0.4 },
        ]}
        formatValue={(value) => value.toFixed(1)}
      />,
    );
    expect(container.querySelectorAll('rect')).toHaveLength(4);
    expect(screen.getByText('4.2')).toBeTruthy();
    expect(screen.getByText('—')).toBeTruthy();
  });
});
