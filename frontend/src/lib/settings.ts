/** Client-local workspace settings (never business state — nothing here is a model fact). */

import type { UpdateStrategy, UpdateTriggerType } from '../api/types';

const PREFIX = 'adop0003.';

export type ThemeMode = 'system' | 'light' | 'dark';

export interface UiPreferences {
  theme: ThemeMode;
  density: 'compact' | 'comfortable';
  pageSize: number;
  decimals: number;
}

export interface AutoUpdatePolicy {
  enabled: boolean;
  trigger: UpdateTriggerType;
  strategy: UpdateStrategy;
  minNewActuals: number;
  autoPromote: boolean;
  note: string;
}

export interface ExclusionRule {
  rule_id: string;
  factor_id: string;
  operator: 'lt' | 'lte' | 'gt' | 'gte' | 'eq' | 'neq';
  value: number | string;
  reason: string;
  enabled: boolean;
}

export interface TutorialState {
  completed: string[];
  dismissed: boolean;
}

function read<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(`${PREFIX}${key}`);
    if (!raw) return fallback;
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

function write(key: string, value: unknown): void {
  try {
    localStorage.setItem(`${PREFIX}${key}`, JSON.stringify(value));
  } catch {
    // Storage can be unavailable in private windows; settings simply do not persist.
  }
}

export const UI_DEFAULTS: UiPreferences = {
  theme: 'system',
  density: 'compact',
  pageSize: 50,
  decimals: 3,
};

export const POLICY_DEFAULTS: AutoUpdatePolicy = {
  enabled: false,
  trigger: 'manual',
  strategy: 'full_retrain',
  minNewActuals: 5,
  autoPromote: false,
  note: '',
};

export const settings = {
  ui: () => read<UiPreferences>('ui', UI_DEFAULTS),
  saveUi: (value: UiPreferences) => write('ui', value),

  policy: (projectId: string) =>
    read<AutoUpdatePolicy>(`policy.${projectId}`, POLICY_DEFAULTS),
  savePolicy: (projectId: string, value: AutoUpdatePolicy) =>
    write(`policy.${projectId}`, value),

  rules: (projectId: string) => read<ExclusionRule[]>(`rules.${projectId}`, []),
  saveRules: (projectId: string, value: ExclusionRule[]) =>
    write(`rules.${projectId}`, value),

  tutorial: () => read<TutorialState>('tutorial', { completed: [], dismissed: false }),
  saveTutorial: (value: TutorialState) => write('tutorial', value),

  rememberProject: (projectId: string) => write('project', projectId),
  lastProject: () => read<string | null>('project', null),

  clear: () => {
    const keys: string[] = [];
    for (let index = 0; index < localStorage.length; index += 1) {
      const key = localStorage.key(index);
      if (key && key.startsWith(PREFIX)) keys.push(key);
    }
    keys.forEach((key) => localStorage.removeItem(key));
  },
};

export function applyTheme(mode: ThemeMode): void {
  const root = document.documentElement;
  if (mode === 'system') {
    root.removeAttribute('data-theme');
  } else {
    root.setAttribute('data-theme', mode);
  }
}

export function resolveTheme(mode: ThemeMode): 'light' | 'dark' {
  if (mode !== 'system') return mode;
  if (typeof window === 'undefined' && typeof matchMedia === 'undefined') return 'light';
  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}
