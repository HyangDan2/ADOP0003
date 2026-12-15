/** Helpers for building spec payloads. No pricing arithmetic lives here. */

import type { SpecDefinition, SpecValue } from '../api';

export type SpecDraft = Record<string, string>;

/** Empty draft with the latest known value for each spec (if any). */
export function initialSpec(
  definitions: SpecDefinition[],
  values?: Record<string, SpecValue> | null,
): SpecDraft {
  const draft: SpecDraft = {};
  for (const definition of definitions) {
    const value = values?.[definition.key];
    draft[definition.key] = value === undefined || value === null ? '' : String(value);
  }
  return draft;
}

/** Convert what the user typed into the wire shape; empty fields stay omitted. */
export function specPayload(definitions: SpecDefinition[], draft: SpecDraft): Record<string, SpecValue> {
  const payload: Record<string, SpecValue> = {};
  for (const definition of definitions) {
    const raw = draft[definition.key];
    if (raw === undefined || raw === '') continue;
    payload[definition.key] =
      definition.value_type === 'number' || definition.value_type === 'integer' ? Number(raw) : raw;
  }
  return payload;
}

/** Labels of required specs the user has not filled in yet. */
export function missingRequired(definitions: SpecDefinition[], draft: SpecDraft): string[] {
  return definitions
    .filter((definition) => definition.required && (draft[definition.key] ?? '') === '')
    .map((definition) => definition.label);
}

export function specLabel(definitions: SpecDefinition[], key: string): string {
  return definitions.find((definition) => definition.key === key)?.label ?? key;
}
