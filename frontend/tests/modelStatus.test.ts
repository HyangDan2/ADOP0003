import { describe, expect, it } from 'vitest';

import { PREDICTABLE_STATUSES, isPredictableStatus, predictableStatusNote } from '../src/lib/modelStatus';

describe('model lifecycle → prediction capability', () => {
  it('accepts exactly the statuses the engine predicts with', () => {
    expect([...PREDICTABLE_STATUSES]).toEqual(['CANDIDATE', 'VALIDATED', 'ACTIVE']);
    expect(isPredictableStatus('CANDIDATE')).toBe(true);
    expect(isPredictableStatus('VALIDATED')).toBe(true);
    expect(isPredictableStatus('ACTIVE')).toBe(true);
  });

  it('refuses REJECTED and ARCHIVED versions (the engine answers 409 for them)', () => {
    expect(isPredictableStatus('REJECTED')).toBe(false);
    expect(isPredictableStatus('ARCHIVED')).toBe(false);
    expect(predictableStatusNote('ARCHIVED')).toContain('ARCHIVED');
    expect(predictableStatusNote('REJECTED')).toContain('REJECTED');
  });

  it('treats a missing status or version as not predictable, with a note', () => {
    expect(isPredictableStatus(null)).toBe(false);
    expect(isPredictableStatus(undefined)).toBe(false);
    expect(predictableStatusNote(null)).not.toBe('');
    expect(predictableStatusNote('ACTIVE')).toBe('');
  });
});
