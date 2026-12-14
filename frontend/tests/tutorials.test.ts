import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { R11_STEPS, R11_TUTORIAL_REVISION } from '../src/lib/tutorials';
import { SECTIONS, type SectionKey } from '../src/app/nav';

const root = resolve(process.cwd(), '..');
const sample = JSON.parse(
  readFileSync(resolve(root, 'samples/tutorials/r11_tutorial.json'), 'utf8'),
) as {
  id: string;
  revision: string;
  title: string;
  synthetic_only: boolean;
  steps: Array<{ key: string; title: string; section: string; action: string; detail: string }>;
};

describe('R1.1 tutorial', () => {
  it('uses synthetic data only and declares the revision it teaches', () => {
    expect(sample.synthetic_only).toBe(true);
    expect(sample.revision).toBe('R1.1');
    expect(R11_TUTORIAL_REVISION).toBe('R1.1');
  });

  it('keeps the shipped sample definition and the in-app steps identical', () => {
    expect(R11_STEPS).toHaveLength(sample.steps.length);
    sample.steps.forEach((step, index) => {
      const local = R11_STEPS[index];
      expect(local.key).toBe(step.key);
      expect(local.title).toBe(step.title);
      expect(local.section).toBe(step.section as SectionKey);
      expect(local.action).toBe(step.action);
      expect(local.detail).toBe(step.detail);
    });
  });

  it('teaches every R1.1 workbench feature the order asks for', () => {
    const keys = R11_STEPS.map((step) => step.key);
    expect(keys).toEqual(
      expect.arrayContaining([
        'r11-constraints',
        'r11-huber',
        'r11-intervals',
        'r11-diagnostics',
        'r11-strategy',
        'r11-idempotent',
        'r11-report',
        'r11-rollback',
      ]),
    );
  });

  it('navigates only to real workspace sections', () => {
    const sections = SECTIONS.map((section) => section.key) as string[];
    for (const step of R11_STEPS) {
      expect(sections).toContain(step.section);
    }
  });

  it('states the honest outcome when an engine capability is missing', () => {
    const huber = R11_STEPS.find((step) => step.key === 'r11-huber');
    expect(huber?.detail).toContain('422');
    const intervals = R11_STEPS.find((step) => step.key === 'r11-intervals');
    expect(intervals?.detail).toContain('미산출');
  });
});
