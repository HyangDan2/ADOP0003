import { createContext, useCallback, useContext, useMemo, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { Button, Modal } from './ui';

// ---------------------------------------------------------------------------
// Toasts
// ---------------------------------------------------------------------------

export type ToastTone = 'info' | 'ok' | 'warn' | 'danger';

interface ToastItem {
  id: number;
  tone: ToastTone;
  message: string;
}

interface ToastHandle {
  push: (message: string, tone?: ToastTone) => void;
}

const ToastContext = createContext<ToastHandle>({ push: () => undefined });

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const counter = useRef(0);

  const dismiss = useCallback((id: number) => {
    setItems((current) => current.filter((item) => item.id !== id));
  }, []);

  const push = useCallback(
    (message: string, tone: ToastTone = 'info') => {
      counter.current += 1;
      const id = counter.current;
      setItems((current) => [...current.slice(-3), { id, tone, message }]);
      window.setTimeout(() => dismiss(id), tone === 'danger' ? 9000 : 5000);
    },
    [dismiss],
  );

  const value = useMemo(() => ({ push }), [push]);

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div className="toasts" aria-live="polite" aria-atomic="false">
        {items.map((item) => (
          <div key={item.id} className={`toast ${item.tone}`} role="status">
            <span>{item.message}</span>
            <button type="button" className="icon-btn" onClick={() => dismiss(item.id)} aria-label="알림 닫기">
              ✕
            </button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast(): ToastHandle {
  return useContext(ToastContext);
}

// ---------------------------------------------------------------------------
// Confirmation (used before destructive or promoting actions)
// ---------------------------------------------------------------------------

export interface ConfirmRequest {
  title: string;
  message: ReactNode;
  confirmLabel?: string;
  cancelLabel?: string;
  tone?: 'primary' | 'danger';
}

interface ConfirmState extends ConfirmRequest {
  resolve: (value: boolean) => void;
}

const ConfirmContext = createContext<(request: ConfirmRequest) => Promise<boolean>>(
  async () => false,
);

export function ConfirmProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<ConfirmState | null>(null);
  const request = useCallback(
    (next: ConfirmRequest) =>
      new Promise<boolean>((resolve) => {
        setState({ ...next, resolve });
      }),
    [],
  );

  const close = (value: boolean) => {
    state?.resolve(value);
    setState(null);
  };

  return (
    <ConfirmContext.Provider value={request}>
      {children}
      <Modal
        title={state?.title ?? ''}
        open={state !== null}
        onClose={() => close(false)}
        width={520}
        footer={
          <>
            <Button onClick={() => close(false)}>{state?.cancelLabel ?? '취소'}</Button>
            <Button tone={state?.tone ?? 'primary'} onClick={() => close(true)}>
              {state?.confirmLabel ?? '확인'}
            </Button>
          </>
        }
      >
        <div className="confirm-body">{state?.message}</div>
      </Modal>
    </ConfirmContext.Provider>
  );
}

export function useConfirm(): (request: ConfirmRequest) => Promise<boolean> {
  return useContext(ConfirmContext);
}
