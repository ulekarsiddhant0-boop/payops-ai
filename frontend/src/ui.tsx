import { AlertCircle, ArrowRight, ChevronLeft, ChevronRight, CircleCheck, CircleHelp, Inbox, LoaderCircle, X } from 'lucide-react'
import { createContext, useContext, useEffect, useId, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { ApiError } from './api'
import { count, shortId, titleCase } from './format'

type Notice = { title: string; detail?: string }
const ToastContext = createContext<(notice: Notice) => void>(() => undefined)

export function ToastProvider({ children }: { children: ReactNode }) {
  const [notice, setNotice] = useState<Notice | null>(null)
  useEffect(() => {
    if (!notice) return
    const timer = window.setTimeout(() => setNotice(null), 6500)
    return () => window.clearTimeout(timer)
  }, [notice])
  return (
    <ToastContext.Provider value={setNotice}>
      {children}
      {notice && (
        <div className="toast" role="status">
          <CircleCheck size={20} />
          <div><strong>{notice.title}</strong>{notice.detail && <p>{notice.detail}</p>}</div>
          <button className="icon-button" aria-label="Dismiss notification" onClick={() => setNotice(null)}><X size={16} /></button>
        </div>
      )}
    </ToastContext.Provider>
  )
}

export function useToast() {
  return useContext(ToastContext)
}

export function PageTitle({ title, description, children }: { title: string; description: string; children?: ReactNode }) {
  return (
    <div className="page-title">
      <div><h1>{title}</h1><p>{description}</p></div>
      {children && <div className="page-actions">{children}</div>}
    </div>
  )
}

export function Panel({ title, description, action, className = '', children }: {
  title: string; description?: string; action?: ReactNode; className?: string; children: ReactNode
}) {
  const id = useId()
  return (
    <section className={`panel ${className}`} aria-labelledby={id}>
      <div className="panel-heading">
        <div><h2 id={id}>{title}</h2>{description && <p>{description}</p>}</div>
        {action}
      </div>
      {children}
    </section>
  )
}

const statusTones: Record<string, string> = {
  captured: 'positive', settled: 'positive', completed: 'positive', succeeded: 'positive', success: 'positive',
  executed: 'positive', approved: 'positive', confirmed: 'positive', matched: 'positive', ok: 'positive',
  ready: 'positive',
  failed: 'danger', rejected: 'danger', critical: 'danger', high: 'danger', error: 'danger',
  contradicted: 'danger', unavailable: 'danger', timeout: 'danger',
  delayed: 'warning', pending: 'warning', medium: 'warning', probable: 'warning', partial: 'warning',
  warning: 'warning', fallback: 'warning',
  authorized: 'info', processing: 'info', refunded: 'info', partially_refunded: 'info', running: 'info',
  info: 'info', provider: 'info',
}

export function Status({ value, label }: { value: string; label?: string }) {
  return <span className={`status ${statusTones[value.toLowerCase()] ?? 'neutral'}`}><i />{label ?? titleCase(value)}</span>
}

export function Empty({ title, description, action }: { title: string; description: string; action?: ReactNode }) {
  return (
    <div className="state-box">
      <span className="state-icon"><Inbox size={19} /></span>
      <strong>{title}</strong><p>{description}</p>{action}
    </div>
  )
}

export function ErrorState({ error, retry, inline = false }: { error: unknown; retry?: () => void; inline?: boolean }) {
  return (
    <div className={inline ? 'inline-error' : 'state-box error-state'} role="alert">
      <AlertCircle size={20} />
      <div>
        {!inline && <strong>Couldn’t load this view</strong>}
        <p>{error instanceof Error ? error.message : 'An unexpected error occurred.'}</p>
        {error instanceof ApiError && error.requestId && <span className="mono muted">Request {error.requestId}</span>}
      </div>
      {retry && <button className="button secondary small" onClick={retry}>Retry</button>}
    </div>
  )
}

export function Loading({ compact = false, label = 'Loading records' }: { compact?: boolean; label?: string }) {
  return (
    <div className={compact ? 'skeleton-list compact' : 'skeleton-list'} role="status" aria-label={label}>
      {Array.from({ length: compact ? 3 : 5 }, (_, index) => <div className="skeleton" key={index} />)}
    </div>
  )
}

export function Busy({ label }: { label: string }) {
  return <><LoaderCircle className="spinning" size={16} />{label}</>
}

export function Table({ headers, children }: { headers: ReactNode[]; children: ReactNode }) {
  return (
    <div className="table-scroll">
      <table>
        <thead><tr>{headers.map((header, index) => <th key={index} scope="col">{header}</th>)}</tr></thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  )
}

export function Pagination({ page, limit, total, setPage }: {
  page: number; limit: number; total: number; setPage: (value: number) => void
}) {
  const first = (page - 1) * limit + 1
  const last = Math.min(page * limit, total)
  return (
    <div className="pagination">
      <span>{total ? `${count(first)}–${count(last)} of ${count(total)}` : '0 results'}</span>
      <div>
        <button className="icon-button" aria-label="Previous page" disabled={page <= 1} onClick={() => setPage(page - 1)}><ChevronLeft size={16} /></button>
        <button className="icon-button" aria-label="Next page" disabled={last >= total} onClick={() => setPage(page + 1)}><ChevronRight size={16} /></button>
      </div>
    </div>
  )
}

export function Drawer({ title, label, close, children }: { title: string; label: string; close: () => void; children: ReactNode }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const headingId = useId()
  useEffect(() => {
    const element = dialog.current
    if (element && !element.open) element.showModal()
  }, [])
  return (
    <dialog ref={dialog} className="drawer" aria-labelledby={headingId} onCancel={event => { event.preventDefault(); close() }}>
      <div className="drawer-heading">
        <div><span className="muted">{label}</span><h2 id={headingId}>{title}</h2></div>
        <button className="icon-button" aria-label="Close details" autoFocus onClick={close}><X size={18} /></button>
      </div>
      <div className="drawer-body">{children}</div>
    </dialog>
  )
}

export function Confirm({ title, description, label, busy, error, cancel, confirm }: {
  title: string; description: string; label: string; busy: boolean; error?: unknown; cancel: () => void; confirm: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const id = useId()
  useEffect(() => {
    const element = dialog.current
    if (element && !element.open) element.showModal()
  }, [])
  return (
    <dialog ref={dialog} className="confirm-dialog" aria-labelledby={id} onCancel={event => { event.preventDefault(); if (!busy) cancel() }}>
      <CircleHelp size={22} /><h2 id={id}>{title}</h2><p>{description}</p>
      {error != null && <ErrorState error={error} inline />}
      <div className="row-actions">
        <button className="button secondary" autoFocus disabled={busy} onClick={cancel}>Cancel</button>
        <button className="button primary" disabled={busy} onClick={confirm}>{busy ? <Busy label="Working…" /> : label}</button>
      </div>
    </dialog>
  )
}

export function TextLink({ to, children }: { to: string; children: ReactNode }) {
  return <Link className="text-link" to={to}>{children}<ArrowRight size={14} /></Link>
}

export function RecordLink({ to, id }: { to: string; id: string }) {
  return <Link className="record-link mono" to={to} title={id}>{shortId(id)}</Link>
}

export function Fields({ values }: { values: readonly (readonly [string, ReactNode])[] }) {
  return <dl className="fields">{values.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
}

export function JsonRecord({ data }: { data: unknown }) {
  return data == null ? <p className="muted">No record available.</p> : <pre className="record-json">{JSON.stringify(data, null, 2)}</pre>
}
