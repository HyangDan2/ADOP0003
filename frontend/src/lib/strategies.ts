/**
 * Adaptive Update 2.0 strategy vocabulary.
 *
 * The contract accepts six `UpdateStrategy` values (R1.1 added `rls` and `forgetting_sgd`).
 * Accepting a value on the wire and executing it are separate things (Gate A §4 f): a build
 * that cannot run a strategy has to refuse it explicitly. This module therefore keeps, per
 * strategy, what the request must carry and what the UI may claim, and summarises the real
 * `UpdateJob` records so a comparison table is built from server state — not from a mock.
 */

import type { UpdateStrategy } from '../api/types';
import type { UpdateJobFull } from '../api/wire';

export type StrategyParam = 'idempotency_key' | 'forgetting_factor' | 'window_size' | 'learning_rate';

export interface StrategySpec {
  value: UpdateStrategy;
  label: string;
  summary: string;
  params: StrategyParam[];
  /** Minimum contract revision that names this value. */
  since: 'R1.0' | 'R1.1';
  note: string;
}

export const STRATEGY_SPECS: StrategySpec[] = [
  {
    value: 'full_retrain',
    label: '전체 재학습',
    summary: '전체 실측으로 다시 학습합니다. 기준선이며 항상 가능한 폴백입니다.',
    params: ['idempotency_key'],
    since: 'R1.0',
    note: 'Gate A §6.2-10: 전략이 실패해도 이 경로는 남습니다.',
  },
  {
    value: 'rls',
    label: 'RLS (재귀 최소자승)',
    summary: '동결 기저에서 OLS와 같은 해로 수렴하는 순차 추정입니다.',
    params: ['idempotency_key'],
    since: 'R1.1',
    note: 'Gate A §6.2-8: OLS와 1e-9 이내 일치·순서 의존성 재현이 인수 조건입니다.',
  },
  {
    value: 'forgetting_sgd',
    label: '망각 SGD',
    summary: '지수 망각 가중으로 최근 관측에 더 큰 비중을 둡니다.',
    params: ['idempotency_key', 'forgetting_factor', 'learning_rate'],
    since: 'R1.1',
    note: 'forgetting_factor 1.0은 망각 없음입니다. 학습률이 없으면 실행할 수 없습니다.',
  },
  {
    value: 'windowed',
    label: '슬라이딩 윈도우',
    summary: '최근 window_size개 관측만 유지해 학습합니다.',
    params: ['idempotency_key', 'window_size'],
    since: 'R1.0',
    note: 'window_size는 1 이상이어야 합니다.',
  },
  {
    value: 'incremental',
    label: '증분 학습',
    summary: '기존 모델 파라미터를 이어서 갱신합니다.',
    params: ['idempotency_key'],
    since: 'R1.0',
    note: 'R1.0 빌드는 이 값을 명시적으로 거절했습니다. 실행 가능 여부는 작업 결과로만 판정합니다.',
  },
  {
    value: 'challenger',
    label: '챌린저 비교',
    summary: '후보 모델을 만들어 운영 모델과 비교한 뒤 승격 여부를 판단합니다.',
    params: ['idempotency_key'],
    since: 'R1.0',
    note: '비교 게이트를 통과하지 못하면 승격하지 않습니다.',
  },
];

export function strategySpec(strategy: string | null | undefined): StrategySpec | null {
  return STRATEGY_SPECS.find((spec) => spec.value === strategy) ?? null;
}

export function strategyLabel(strategy: string | null | undefined): string {
  return strategySpec(strategy)?.label ?? strategy ?? '—';
}

export function strategyParams(strategy: UpdateStrategy): StrategyParam[] {
  return strategySpec(strategy)?.params ?? ['idempotency_key'];
}

export function requiresParam(strategy: UpdateStrategy, param: StrategyParam): boolean {
  return strategyParams(strategy).includes(param);
}

export interface StrategyRunSummary {
  strategy: UpdateStrategy;
  label: string;
  attempts: number;
  succeeded: number;
  failed: number;
  inFlight: number;
  lastStatus: string | null;
  lastRequestedAt: string | null;
  lastDurationSeconds: number | null;
  lastCandidateModelId: string | null;
  /** Why the last run stopped, straight from the job record. */
  lastReason: string | null;
  /** Whether this project has ever completed a run of this strategy. */
  proven: boolean;
}

function durationSeconds(job: UpdateJobFull): number | null {
  if (!job.started_at || !job.finished_at) return null;
  const start = Date.parse(job.started_at);
  const end = Date.parse(job.finished_at);
  if (!Number.isFinite(start) || !Number.isFinite(end)) return null;
  return Math.max(0, (end - start) / 1000);
}

function failureReason(job: UpdateJobFull): string | null {
  if (job.error?.message) return job.error.message;
  const failedStep = [...job.steps].reverse().find((step) => step.status === 'FAILED');
  if (failedStep?.message) return failedStep.message;
  if (job.notes && job.status === 'FAILED') return job.notes;
  return null;
}

/** One row per contract strategy, in contract order, built from real job records only. */
export function summarizeStrategyRuns(jobs: UpdateJobFull[]): StrategyRunSummary[] {
  return STRATEGY_SPECS.map((spec) => {
    const runs = jobs
      .filter((job) => job.strategy === spec.value)
      .sort((left, right) => right.requested_at.localeCompare(left.requested_at));
    const succeeded = runs.filter((job) => job.status === 'SUCCEEDED').length;
    const failed = runs.filter((job) => job.status === 'FAILED').length;
    const inFlight = runs.filter((job) => job.status === 'QUEUED' || job.status === 'RUNNING').length;
    const last = runs[0] ?? null;
    return {
      strategy: spec.value,
      label: spec.label,
      attempts: runs.length,
      succeeded,
      failed,
      inFlight,
      lastStatus: last?.status ?? null,
      lastRequestedAt: last?.requested_at ?? null,
      lastDurationSeconds: last ? durationSeconds(last) : null,
      lastCandidateModelId: last?.candidate_model_id ?? null,
      lastReason: last ? failureReason(last) : null,
      proven: succeeded > 0,
    };
  });
}

/**
 * Gate A §6.2-10 forbids silent fallback: a strategy that cannot run must say so. This turns
 * the job record into the sentence the operator reads, without guessing at engine support.
 */
export function strategyOutcomeNote(summary: StrategyRunSummary): string {
  if (summary.inFlight > 0) return '실행 중입니다. 진행률은 작업 상태에서 확인하세요.';
  if (summary.proven) {
    return `성공 ${summary.succeeded}회 · 실패 ${summary.failed}회. 이 프로젝트에서 검증된 전략입니다.`;
  }
  if (summary.failed > 0) {
    return `아직 성공 기록이 없습니다. 마지막 실패: ${summary.lastReason ?? '사유 미기록'}`;
  }
  if (summary.attempts > 0) {
    return '완료된 실행 기록이 없습니다.';
  }
  return '이 프로젝트에서 실행한 적이 없습니다. 실행 전에는 지원 여부를 알 수 없습니다.';
}

/**
 * Idempotency key for an update request (contract: 1 key → 1 job, ≤120 chars).
 * `crypto.randomUUID` is available in the app and in the test environment; the fallback keeps
 * the helper total without weakening the uniqueness the contract expects.
 */
export function makeIdempotencyKey(prefix = 'wo-r11'): string {
  const cryptoApi = typeof globalThis !== 'undefined' ? (globalThis.crypto as Crypto | undefined) : undefined;
  const random =
    cryptoApi && typeof cryptoApi.randomUUID === 'function'
      ? cryptoApi.randomUUID()
      : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  return `${prefix}-${random}`.slice(0, 120);
}
