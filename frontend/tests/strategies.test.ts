import { describe, expect, it } from 'vitest';
import {
  STRATEGY_SPECS,
  makeIdempotencyKey,
  requiresParam,
  strategyLabel,
  strategyOutcomeNote,
  strategySpec,
  summarizeStrategyRuns,
} from '../src/lib/strategies';
import { ALGORITHM_OPTIONS } from '../src/lib/algorithms';
import { AlgorithmName, UpdateStrategy } from '../src/api/types';
import type { UpdateJobFull } from '../src/api/wire';

function job(overrides: Partial<UpdateJobFull> = {}): UpdateJobFull {
  return {
    job_id: 'job_1',
    project_id: 'prj_1',
    trigger_type: 'manual',
    strategy: 'full_retrain',
    status: 'SUCCEEDED',
    requested_by: 'workbench',
    requested_at: '2026-12-15T00:00:00Z',
    started_at: '2026-12-15T00:00:01Z',
    finished_at: '2026-12-15T00:00:07Z',
    base_model_version_id: 'mdl_0',
    snapshot_id: 'snp_1',
    candidate_model_id: 'mdl_1',
    auto_promote: false,
    progress: 100,
    steps: [],
    notes: '',
    ...overrides,
  };
}

describe('strategy vocabulary', () => {
  it('offers exactly the contract strategies, in contract order', () => {
    expect(STRATEGY_SPECS.map((spec) => spec.value)).toEqual([
      UpdateStrategy.FULL_RETRAIN,
      UpdateStrategy.RLS,
      UpdateStrategy.FORGETTING_SGD,
      UpdateStrategy.WINDOWED,
      UpdateStrategy.INCREMENTAL,
      UpdateStrategy.CHALLENGER,
    ]);
    expect(new Set(STRATEGY_SPECS.map((spec) => spec.value))).toEqual(new Set(Object.values(UpdateStrategy)));
  });

  it('knows which parameters each strategy needs', () => {
    expect(requiresParam('full_retrain', 'learning_rate')).toBe(false);
    expect(requiresParam('forgetting_sgd', 'forgetting_factor')).toBe(true);
    expect(requiresParam('forgetting_sgd', 'learning_rate')).toBe(true);
    expect(requiresParam('windowed', 'window_size')).toBe(true);
    expect(strategyLabel('rls')).toContain('RLS');
    expect(strategySpec('incremental')?.since).toBe('R1.0');
    expect(strategySpec('huber')).toBeNull();
  });

  it('marks R1.1 strategies with their acceptance criteria', () => {
    expect(strategySpec('rls')).toMatchObject({ since: 'R1.1' });
    expect(strategySpec('rls')?.note).toContain('1e-9');
    expect(strategySpec('forgetting_sgd')?.note).toContain('학습률');
  });

  it('makes an idempotency key inside the contract length bound', () => {
    const key = makeIdempotencyKey();
    expect(key.startsWith('wo-r11-')).toBe(true);
    expect(key.length).toBeLessThanOrEqual(120);
    expect(makeIdempotencyKey()).not.toBe(key);
  });
});

describe('algorithm options', () => {
  it('offers every contract algorithm including huber', () => {
    expect(ALGORITHM_OPTIONS.map((option) => option.value)).toEqual(Object.values(AlgorithmName));
    const huber = ALGORITHM_OPTIONS.find((option) => option.value === 'huber');
    expect(huber?.since).toBe('R1.1');
    expect(huber?.note).toContain('1%');
    expect(huber?.note).toContain('10%');
  });

  it('keeps the tree models out of scope', () => {
    const values = ALGORITHM_OPTIONS.map((option) => String(option.value));
    expect(values).not.toContain('random_forest');
    expect(values).not.toContain('gradient_boosting');
  });
});

describe('strategy run summary', () => {
  it('builds one row per contract strategy from real job records', () => {
    const runs = summarizeStrategyRuns([
      job({ job_id: 'job_1', strategy: 'full_retrain', status: 'SUCCEEDED' }),
      job({
        job_id: 'job_2',
        strategy: 'rls',
        status: 'FAILED',
        started_at: '2026-12-15T00:01:00Z',
        finished_at: '2026-12-15T00:01:02Z',
        candidate_model_id: null,
        error: { code: 'VALIDATION_ERROR', message: 'strategy rls is not supported by this build', detail: {} },
      }),
      job({
        job_id: 'job_3',
        strategy: 'forgetting_sgd',
        status: 'RUNNING',
        progress: 40,
        started_at: '2026-12-15T00:02:00Z',
        finished_at: null,
        candidate_model_id: null,
      }),
    ]);

    expect(runs).toHaveLength(6);
    const full = runs.find((run) => run.strategy === 'full_retrain');
    expect(full).toMatchObject({ attempts: 1, succeeded: 1, failed: 0, proven: true, lastStatus: 'SUCCEEDED' });
    expect(full?.lastDurationSeconds).toBeCloseTo(6, 5);

    const rls = runs.find((run) => run.strategy === 'rls');
    expect(rls).toMatchObject({ attempts: 1, succeeded: 0, failed: 1, proven: false, lastStatus: 'FAILED' });
    expect(rls?.lastReason).toContain('not supported');
    expect(strategyOutcomeNote(rls!)).toContain('not supported');

    const sgd = runs.find((run) => run.strategy === 'forgetting_sgd');
    expect(sgd?.inFlight).toBe(1);
    expect(strategyOutcomeNote(sgd!)).toContain('실행 중');

    const untouched = runs.find((run) => run.strategy === 'challenger');
    expect(untouched).toMatchObject({ attempts: 0, lastStatus: null, proven: false });
    expect(strategyOutcomeNote(untouched!)).toContain('실행한 적이 없습니다');
  });

  it('counts only the latest job for the last-run columns', () => {
    const runs = summarizeStrategyRuns([
      job({ job_id: 'job_old', strategy: 'windowed', status: 'FAILED', requested_at: '2026-12-15T00:00:00Z' }),
      job({ job_id: 'job_new', strategy: 'windowed', status: 'SUCCEEDED', requested_at: '2026-12-15T03:00:00Z' }),
    ]);
    const windowed = runs.find((run) => run.strategy === 'windowed');
    expect(windowed).toMatchObject({ attempts: 2, succeeded: 1, failed: 1, lastStatus: 'SUCCEEDED' });
    expect(windowed?.lastReason).toBeNull();
  });
});
