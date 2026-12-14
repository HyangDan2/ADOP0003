/**
 * Which model versions the engine still answers predictions for.
 *
 * R1.1 gives the engine one lifecycle authority (WO-R11-0003): a prediction request for a
 * version that is not CANDIDATE/VALIDATED/ACTIVE is refused with 409 MODEL_NOT_ACTIVE. The
 * Workbench may still *inspect* such a version (coefficients, diagnostics, history), but it
 * must not fire a prediction on the user's behalf: an automatic request would leave a failed
 * call — and a browser console error — for a record nobody asked to predict with.
 */

import type { ModelLifecycleStatus } from '../api/types';

export const PREDICTABLE_STATUSES: readonly ModelLifecycleStatus[] = [
  'CANDIDATE',
  'VALIDATED',
  'ACTIVE',
];

export function isPredictableStatus(
  status: ModelLifecycleStatus | null | undefined,
): boolean {
  return status !== null && status !== undefined && PREDICTABLE_STATUSES.includes(status);
}

export function predictableStatusNote(status: ModelLifecycleStatus | null | undefined): string {
  if (isPredictableStatus(status)) return '';
  return `${status ?? '알 수 없는'} 상태의 모델 버전으로는 예측할 수 없습니다. 운영·검증·후보 모델을 선택하세요.`;
}
