import type { ChangeEvent, ReactNode } from 'react';
import { useEffect } from 'react';
import { PROVENANCE, provenanceLabel, type RowProvenance } from '../lib/provenance';

// ---------------------------------------------------------------------------
// Buttons and toolbars
// ---------------------------------------------------------------------------

type ButtonTone = 'default' | 'primary' | 'danger' | 'ghost';

export function Button({
  children,
  onClick,
  tone = 'default',
  size = 'md',
  type = 'button',
  disabled = false,
  title,
  busy = false,
}: {
  children: ReactNode;
  onClick?: () => void;
  tone?: ButtonTone;
  size?: 'sm' | 'md';
  type?: 'button' | 'submit';
  disabled?: boolean;
  title?: string;
  busy?: boolean;
}) {
  return (
    <button
      type={type}
      className={`btn ${tone} ${size}`}
      onClick={onClick}
      disabled={disabled || busy}
      title={title}
      aria-busy={busy || undefined}
    >
      {busy ? <span className="spinner" aria-hidden="true" /> : null}
      {children}
    </button>
  );
}

export function Toolbar({ children, label }: { children: ReactNode; label?: string }) {
  return (
    <div className="toolbar" role="toolbar" aria-label={label ?? '작업 도구'}>
      {children}
    </div>
  );
}

export function ToolGroup({ children, title }: { children: ReactNode; title?: string }) {
  return (
    <div className="tool-group" title={title}>
      {children}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Panels
// ---------------------------------------------------------------------------

export function Panel({
  title,
  subtitle,
  actions,
  children,
  tone,
  flush = false,
  className = '',
}: {
  title?: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  tone?: 'default' | 'error' | 'warn';
  flush?: boolean;
  className?: string;
}) {
  return (
    <section className={`panel ${tone ?? ''} ${className}`}>
      {(title || actions) && (
        <header className="panel-head">
          <div>
            {title ? <h2>{title}</h2> : null}
            {subtitle ? <p className="panel-sub">{subtitle}</p> : null}
          </div>
          {actions ? <div className="panel-actions">{actions}</div> : null}
        </header>
      )}
      <div className={flush ? 'panel-body flush' : 'panel-body'}>{children}</div>
    </section>
  );
}

export function PageHead({
  eyebrow,
  title,
  description,
  actions,
}: {
  eyebrow: string;
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <header className="page-head">
      <div>
        <p className="eyebrow">{eyebrow}</p>
        <h1>{title}</h1>
        {description ? <p className="page-desc">{description}</p> : null}
      </div>
      {actions ? <div className="page-actions">{actions}</div> : null}
    </header>
  );
}

// ---------------------------------------------------------------------------
// Form fields
// ---------------------------------------------------------------------------

export function Field({
  label,
  children,
  hint,
  error,
  inline = false,
  htmlFor,
}: {
  label: string;
  children: ReactNode;
  hint?: ReactNode;
  error?: string | null;
  inline?: boolean;
  htmlFor?: string;
}) {
  return (
    <label className={inline ? 'field inline' : 'field'} htmlFor={htmlFor}>
      <span className="field-label">{label}</span>
      {children}
      {error ? <span className="field-error">{error}</span> : null}
      {hint && !error ? <span className="field-hint">{hint}</span> : null}
    </label>
  );
}

export function TextInput({
  value,
  onChange,
  placeholder,
  id,
  type = 'text',
  disabled = false,
  onKeyDown,
  min,
  max,
  step,
  spellCheck,
}: {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  id?: string;
  type?: 'text' | 'number' | 'search';
  disabled?: boolean;
  onKeyDown?: (event: React.KeyboardEvent<HTMLInputElement>) => void;
  min?: number;
  max?: number;
  step?: number;
  spellCheck?: boolean;
}) {
  return (
    <input
      id={id}
      className="input"
      type={type}
      value={value}
      placeholder={placeholder}
      disabled={disabled}
      onKeyDown={onKeyDown}
      min={min}
      max={max}
      step={step}
      spellCheck={spellCheck}
      onChange={(event: ChangeEvent<HTMLInputElement>) => onChange(event.target.value)}
    />
  );
}

export interface SelectOption {
  value: string;
  label: string;
  disabled?: boolean;
}

export function Select({
  value,
  onChange,
  options,
  id,
  disabled = false,
  ariaLabel,
  title,
}: {
  value: string;
  onChange: (value: string) => void;
  options: SelectOption[];
  id?: string;
  disabled?: boolean;
  ariaLabel?: string;
  title?: string;
}) {
  return (
    <select
      id={id}
      className="select"
      value={value}
      disabled={disabled}
      aria-label={ariaLabel}
      title={title}
      onChange={(event) => onChange(event.target.value)}
    >
      {options.map((option) => (
        <option key={option.value} value={option.value} disabled={option.disabled}>
          {option.label}
        </option>
      ))}
    </select>
  );
}

export function Checkbox({
  checked,
  onChange,
  label,
  disabled = false,
  ariaLabel,
}: {
  checked: boolean;
  onChange: (checked: boolean) => void;
  label?: ReactNode;
  disabled?: boolean;
  ariaLabel?: string;
}) {
  return (
    <label className="check">
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        aria-label={ariaLabel}
        onChange={(event) => onChange(event.target.checked)}
      />
      {label ? <span>{label}</span> : null}
    </label>
  );
}

export function Segmented<T extends string>({
  value,
  onChange,
  options,
  ariaLabel,
}: {
  value: T;
  onChange: (value: T) => void;
  options: Array<{ value: T; label: string; title?: string }>;
  ariaLabel?: string;
}) {
  return (
    <div className="segmented" role="group" aria-label={ariaLabel}>
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          title={option.title}
          className={option.value === value ? 'active' : ''}
          onClick={() => onChange(option.value)}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Status vocabulary
// ---------------------------------------------------------------------------

export function Pill({
  children,
  tone = 'muted',
  title,
}: {
  children: ReactNode;
  tone?: 'ok' | 'warn' | 'danger' | 'info' | 'muted' | 'accent';
  title?: string;
}) {
  return (
    <span className={`pill ${tone}`} title={title}>
      {children}
    </span>
  );
}

export function ProvenanceBadge({
  state,
  compact = false,
}: {
  state: RowProvenance;
  compact?: boolean;
}) {
  if (state === 'PARTIAL') {
    return (
      <span className="pill warn prov" title="일부 응답만 값이 있습니다.">
        <span aria-hidden="true">◐</span>
        {compact ? null : ' PARTIAL'}
      </span>
    );
  }
  const meta = PROVENANCE[state];
  return (
    <span className={`pill ${meta.tone} prov`} title={meta.description}>
      <span aria-hidden="true">{meta.glyph}</span>
      {compact ? null : <span>{meta.label}</span>}
    </span>
  );
}

export function provenanceText(state: RowProvenance): string {
  return provenanceLabel(state);
}

export function Stat({
  label,
  value,
  sub,
  tone = 'default',
  hint,
}: {
  label: string;
  value: ReactNode;
  sub?: ReactNode;
  tone?: 'default' | 'ok' | 'info' | 'warn' | 'danger';
  hint?: string;
}) {
  return (
    <div className={`stat ${tone}`} title={hint}>
      <p className="stat-label">{label}</p>
      <p className="stat-value">{value}</p>
      {sub ? <p className="stat-sub">{sub}</p> : null}
    </div>
  );
}

export function KeyValue({ items }: { items: Array<{ key: string; value: ReactNode }> }) {
  return (
    <dl className="kv">
      {items.map((item) => (
        <div key={item.key}>
          <dt>{item.key}</dt>
          <dd>{item.value}</dd>
        </div>
      ))}
    </dl>
  );
}

// ---------------------------------------------------------------------------
// Page states
// ---------------------------------------------------------------------------

export function Loading({ label = '불러오는 중입니다…' }: { label?: string }) {
  return (
    <div className="state loading" role="status">
      <span className="spinner" aria-hidden="true" />
      <span>{label}</span>
    </div>
  );
}

export function Empty({
  title,
  description,
  action,
}: {
  title: string;
  description?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="state empty">
      <p className="state-title">{title}</p>
      {description ? <p className="state-desc">{description}</p> : null}
      {action}
    </div>
  );
}

export function ErrorBox({
  title = '요청을 처리하지 못했습니다',
  message,
  details,
  action,
}: {
  title?: string;
  message: string;
  details?: Array<{ field: string | null; reason: string }>;
  action?: ReactNode;
}) {
  return (
    <div className="state error" role="alert">
      <p className="state-title">{title}</p>
      <p className="state-desc">{message}</p>
      {details && details.length > 0 ? (
        <ul className="state-details">
          {details.map((detail) => (
            <li key={`${detail.field}-${detail.reason}`}>
              {detail.field ? <code>{detail.field}</code> : null} {detail.reason}
            </li>
          ))}
        </ul>
      ) : null}
      {action}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Modal
// ---------------------------------------------------------------------------

export function Modal({
  title,
  open,
  onClose,
  children,
  footer,
  width = 640,
}: {
  title: string;
  open: boolean;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  width?: number;
}) {
  useEffect(() => {
    if (!open) return undefined;
    const handler = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [open, onClose]);

  if (!open) return null;
  return (
    <div className="overlay" role="presentation" onMouseDown={(event) => {
      if (event.target === event.currentTarget) onClose();
    }}>
      <div
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-label={title}
        style={{ maxWidth: width }}
      >
        <header className="modal-head">
          <h2>{title}</h2>
          <button type="button" className="icon-btn" onClick={onClose} aria-label="닫기">
            ✕
          </button>
        </header>
        <div className="modal-body">{children}</div>
        {footer ? <footer className="modal-foot">{footer}</footer> : null}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Tabs
// ---------------------------------------------------------------------------

export function Tabs<T extends string>({
  value,
  onChange,
  items,
}: {
  value: T;
  onChange: (value: T) => void;
  items: Array<{ key: T; label: string; count?: number }>;
}) {
  return (
    <div className="tabs" role="tablist">
      {items.map((item) => (
        <button
          key={item.key}
          type="button"
          role="tab"
          aria-selected={item.key === value}
          className={item.key === value ? 'tab active' : 'tab'}
          onClick={() => onChange(item.key)}
        >
          {item.label}
          {typeof item.count === 'number' ? <span className="tab-count">{item.count}</span> : null}
        </button>
      ))}
    </div>
  );
}
