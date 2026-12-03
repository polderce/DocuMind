import { useEffect, useId, useRef } from 'react'
import type { ReactNode } from 'react'
import type { ProcessingStatus, Scope } from './contracts'
import { describeError } from './transport'

export function Brand() {
  return <div className="brand"><span className="brand-mark" aria-hidden="true">D</span>DocuMind</div>
}

export function ErrorNote({ error, children }: { error?: unknown; children?: ReactNode }) {
  return <div className="notice error" role="alert">{children ?? describeError(error)}</div>
}

export function Loading({ children }: { children: ReactNode }) {
  return <p className="loading" role="status"><span className="spinner" aria-hidden="true" />{children}</p>
}

export function Empty({ title, text, children }: { title: string; text: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <span className="empty-icon" aria-hidden="true">◇</span>
      <h2>{title}</h2><p>{text}</p>{children}
    </div>
  )
}

export function Modal({ title, onClose, busy, children }: {
  title: string
  onClose: () => void
  busy?: boolean
  children: ReactNode
}) {
  const ref = useRef<HTMLDialogElement>(null)
  const id = useId()
  useEffect(() => {
    const dialog = ref.current
    dialog?.showModal()
    return () => { dialog?.close() }
  }, [])

  return (
    <dialog
      className="dialog"
      ref={ref}
      aria-labelledby={id}
      onCancel={(event) => {
        event.preventDefault()
        if (!busy) onClose()
      }}
    >
      <div className="dialog-heading">
        <h2 id={id}>{title}</h2>
        <button type="button" className="icon-btn" aria-label="Close dialog" disabled={busy} onClick={onClose}>×</button>
      </div>
      {children}
    </dialog>
  )
}

const stateNames: Record<ProcessingStatus, string> = {
  pending: 'Queued',
  processing: 'Processing',
  completed: 'Ready',
  failed: 'Failed',
}

export function Status({ status }: { status: ProcessingStatus | 'deleting' }) {
  return <span className={'status ' + status}><span aria-hidden="true" />{status === 'deleting' ? 'Deleting' : stateNames[status]}</span>
}

const dates = new Intl.DateTimeFormat('en', { month: 'short', day: 'numeric', year: 'numeric' })
export const formatDate = (date: string) => dates.format(new Date(date))

export const scopeLabel: Record<Scope['type'], string> = {
  collection: 'My collection',
  knowledge_base: 'Knowledge base',
  document: 'Single document',
}
