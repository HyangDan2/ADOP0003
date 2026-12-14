/**
 * Model algorithms offered by the training UI.
 *
 * R1.1 adds `huber` to the contract (a robust linear estimator, WO-R11-0002). The contract
 * accepting the value and this build executing it are different things: if the engine cannot
 * run it, the API answers 422 with an explicit reason, and the UI shows that answer. Nothing
 * here silently swaps in OLS.
 */

import type { AlgorithmName } from '../api/types';

export interface AlgorithmOption {
  value: AlgorithmName;
  label: string;
  note: string;
  since: 'R1.0' | 'R1.1';
  /** True when an R1.1 engine is expected to implement it (not an R1.0 baseline). */
  r11Candidate: boolean;
}

export const ALGORITHM_OPTIONS: AlgorithmOption[] = [
  {
    value: 'ols',
    label: 'OLS',
    note: '기준선 최소자승. 계수는 외부 독립 산식과 1e-9 이내로 일치해야 합니다(Gate A §6.1-1).',
    since: 'R1.0',
    r11Candidate: false,
  },
  {
    value: 'ridge',
    label: 'Ridge',
    note: 'L2 정규화. 독립 구현 대조 1e-8 이내(Gate A §6.1-2).',
    since: 'R1.0',
    r11Candidate: false,
  },
  {
    value: 'lasso',
    label: 'Lasso',
    note: 'L1 정규화. 독립 구현 대조 1e-8 이내(Gate A §6.1-2).',
    since: 'R1.0',
    r11Candidate: false,
  },
  {
    value: 'huber',
    label: 'Huber',
    note:
      '강건 회귀 후보. 정상 구간 holdout RMSE 악화 ≤1% 와 5% 오염 구간 RMSE ≥10% 개선을 동시에 만족할 때만 후보로 인정합니다(Gate A §6.1-3).',
    since: 'R1.1',
    r11Candidate: true,
  },
];

export function algorithmOption(name: string | null | undefined): AlgorithmOption | null {
  return ALGORITHM_OPTIONS.find((option) => option.value === name) ?? null;
}
