/** A right-hand drawer that keeps the screen (and its numbers) visible behind it. */

import { useEffect, type ReactNode } from 'react';

interface Props {
  title: string;
  subtitle?: string;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  testId?: string;
}

export default function Drawer({ title, subtitle, onClose, children, footer, testId }: Props) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  return (
    <div className="drawer" role="dialog" aria-modal="true" aria-label={title} data-testid={testId}>
      <button type="button" className="drawer__scrim" aria-label="닫기" onClick={onClose} />
      <section className="drawer__panel">
        <header className="drawer__head">
          <div>
            <h2>{title}</h2>
            {subtitle && <span className="muted">{subtitle}</span>}
          </div>
          <button type="button" className="btn btn--ghost" onClick={onClose}>
            닫기
          </button>
        </header>
        <div className="drawer__body">{children}</div>
        {footer && <footer className="drawer__foot">{footer}</footer>}
      </section>
    </div>
  );
}
