import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { applyTheme, resolveTheme, settings, type ThemeMode, type UiPreferences } from '../lib/settings';

interface UiValue {
  prefs: UiPreferences;
  theme: 'light' | 'dark';
  setTheme: (mode: ThemeMode) => void;
  setDensity: (density: UiPreferences['density']) => void;
  reset: () => void;
}

const UiContext = createContext<UiValue | null>(null);

export function UiProvider({ children }: { children: ReactNode }) {
  const [prefs, setPrefs] = useState<UiPreferences>(() => settings.ui());

  useEffect(() => {
    applyTheme(prefs.theme);
    document.documentElement.setAttribute('data-density', prefs.density);
    settings.saveUi(prefs);
  }, [prefs]);

  useEffect(() => {
    if (prefs.theme !== 'system') return undefined;
    const media = window.matchMedia('(prefers-color-scheme: dark)');
    const handler = () => applyTheme('system');
    media.addEventListener('change', handler);
    return () => media.removeEventListener('change', handler);
  }, [prefs.theme]);

  const setTheme = useCallback((theme: ThemeMode) => {
    setPrefs((current) => ({ ...current, theme }));
  }, []);

  const setDensity = useCallback((density: UiPreferences['density']) => {
    setPrefs((current) => ({ ...current, density }));
  }, []);

  const reset = useCallback(() => {
    settings.clear();
    const next = settings.ui();
    setPrefs(next);
  }, []);

  const value = useMemo<UiValue>(
    () => ({
      prefs,
      theme: resolveTheme(prefs.theme),
      setTheme,
      setDensity,
      reset,
    }),
    [prefs, setTheme, setDensity, reset],
  );

  return <UiContext.Provider value={value}>{children}</UiContext.Provider>;
}

export function useUi(): UiValue {
  const value = useContext(UiContext);
  if (!value) throw new Error('useUi must be used inside UiProvider');
  return value;
}
