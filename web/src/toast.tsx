import { createContext, useCallback, useContext, useRef, useState } from 'react'
import type { ReactNode } from 'react'

type Toast = {
  id: number
  text: string
  kind: 'ok' | 'error'
  action?: { label: string; run: () => void }
}
type Show = (text: string, opts?: { kind?: 'ok' | 'error'; action?: Toast['action'] }) => void

const ToastContext = createContext<Show>(() => {})

/** Short-lived messages in the corner of the screen, with an optional action such as Undo. */
export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([])
  const next = useRef(1)

  const dismiss = useCallback((id: number) => setToasts((ts) => ts.filter((t) => t.id !== id)), [])

  const show = useCallback<Show>(
    (text, opts = {}) => {
      const id = next.current++
      // Keep at most three on screen; the newest is at the bottom.
      setToasts((ts) => [...ts.slice(-2), { id, text, kind: opts.kind ?? 'ok', action: opts.action }])
      setTimeout(() => dismiss(id), opts.action ? 7000 : opts.kind === 'error' ? 8000 : 3500)
    },
    [dismiss],
  )

  return (
    <ToastContext.Provider value={show}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className={`toast toast-${t.kind}`}>
            <span>{t.text}</span>
            {t.action && (
              <button
                className="link"
                onClick={() => {
                  t.action!.run()
                  dismiss(t.id)
                }}
              >
                {t.action.label}
              </button>
            )}
            <button className="toast-close" aria-label="Dismiss" onClick={() => dismiss(t.id)}>
              ×
            </button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  )
}

// oxlint-disable-next-line react/only-export-components
export function useToast(): Show {
  return useContext(ToastContext)
}
