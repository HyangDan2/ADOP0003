/** Inputs for one part's dynamic spec columns (labels only — keys stay internal). */

import type { SpecDefinition } from '../api';
import type { SpecDraft } from '../lib/spec';

interface Props {
  definitions: SpecDefinition[];
  values: SpecDraft;
  onChange: (key: string, value: string) => void;
  idPrefix?: string;
  compact?: boolean;
}

export default function SpecFields({ definitions, values, onChange, idPrefix = 'spec', compact }: Props) {
  return (
    <div className={compact ? 'specform specform--compact' : 'specform'}>
      {definitions.map((definition) => {
        const id = `${idPrefix}-${definition.key}`;
        const label = `${definition.label}${definition.unit ? ` (${definition.unit})` : ''}`;
        return (
          <label key={definition.key} htmlFor={id}>
            <span>
              {label}
              {definition.required && <em className="req">*</em>}
            </span>
            {definition.value_type === 'category' ? (
              <select
                id={id}
                value={values[definition.key] ?? ''}
                onChange={(event) => onChange(definition.key, event.target.value)}
              >
                <option value="">선택</option>
                {definition.options.map((option) => (
                  <option key={option} value={option}>
                    {option}
                  </option>
                ))}
              </select>
            ) : (
              <input
                id={id}
                type={definition.value_type === 'text' ? 'text' : 'number'}
                step={definition.value_type === 'integer' ? '1' : 'any'}
                min={definition.min_value ?? undefined}
                max={definition.max_value ?? undefined}
                value={values[definition.key] ?? ''}
                placeholder={
                  definition.min_value !== null && definition.min_value !== undefined
                    ? `${definition.min_value} ~ ${definition.max_value ?? '—'}`
                    : undefined
                }
                onChange={(event) => onChange(definition.key, event.target.value)}
              />
            )}
          </label>
        );
      })}
    </div>
  );
}
