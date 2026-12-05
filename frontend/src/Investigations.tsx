import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Activity, ArrowRight, ArrowUpRight, Check, CircleHelp, ClipboardList, Clock3, FlaskConical, MessageSquare, Play, Sparkles, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useLocation, useSearchParams } from 'react-router-dom'
import { api, post, queryString, streamInvestigation } from './api'
import type { AgentTool, Approval, AuditEvent, Investigation, InvestigationProgress, InvestigationRequest, Session } from './api'
import { count, dateTime, money, shortId, textField, titleCase } from './format'
import { PaymentReference } from './Financial'
import { Busy, Confirm, Drawer, Empty, ErrorState, Fields, JsonRecord, Loading, PageTitle, Panel, RecordLink, Status, Table, TextLink, useToast } from './ui'

const suggestions = [
  { label: 'Explain delayed settlement', question: 'Why is the settlement delayed for PAY-1043?', payment: 'PAY-1043' },
  { label: 'Investigate a failed payment', question: 'Why did payment PAY-1042 fail?', payment: 'PAY-1042' },
  { label: 'Review unresolved impact', question: 'What is the financial impact of unresolved discrepancies?' },
]

export function InvestigationsPage({ session }: { session: Session }) {
  const [params, setParams] = useSearchParams()
  const runId = params.get('run')
  const payment = params.get('payment') ?? ''
  const question = params.get('question') ?? ''
  const [mode, setMode] = useState<'create' | 'follow-up'>('create')
  const list = useQuery({ queryKey: ['investigations'], queryFn: ({ signal }) => api<Investigation[]>('/investigations', { signal }) })
  const report = useQuery({
    queryKey: ['investigation', runId],
    queryFn: ({ signal }) => api<Investigation>(`/investigations/${encodeURIComponent(runId!)}`, { signal }),
    enabled: Boolean(runId),
    refetchInterval: query => ['queued', 'running'].includes(query.state.data?.status ?? '') ? 1200 : false,
  })
  function open(id: string) {
    setMode('create')
    setParams({ run: id })
  }
  return (
    <>
      <PageTitle title="Investigations" description="Investigate payment incidents with traceable evidence and reviewable recommendations.">
        {runId && <Link className="button secondary" to="/investigations" onClick={() => setMode('create')}><Sparkles size={16} /> New investigation</Link>}
      </PageTitle>
      <div className="workspace-grid">
        <div className="workspace-stack">
          {(!runId || mode === 'follow-up') && <InvestigationForm
            key={`${payment}:${question}:${mode}:${runId}`}
            initialPayment={payment || report.data?.payment_id || ''}
            initialQuestion={question}
            priorId={mode === 'follow-up' ? runId ?? undefined : undefined}
            demoPayments={session.merchant === 'meridian'}
            onComplete={open}
          />}
          {runId && report.isPending && <Loading label="Loading investigation report" />}
          {report.isError && <ErrorState error={report.error} retry={() => void report.refetch()} />}
          {report.data && <InvestigationReport report={report.data} followUp={() => { setMode('follow-up'); window.scrollTo({ top: 0, behavior: 'smooth' }) }} />}
        </div>
        <Panel title="Investigation history" description="Merchant-scoped run history">
          {list.isPending && <Loading compact />}
          {list.isError && <ErrorState error={list.error} retry={() => void list.refetch()} />}
          {list.data?.length ? <div className="history-list">{list.data.map(item => (
            <button className={`history-row${runId === item.id ? ' current' : ''}`} key={item.id} onClick={() => open(item.id)}>
              <span><strong>{item.payment_id ?? shortId(item.id)}</strong><small>{item.question}</small><small>{dateTime(item.created_at)} UTC</small></span><Status value={item.status} />
            </button>
          ))}</div> : list.data && <Empty title="No investigations yet" description="Start with a known sandbox incident or ask about reconciliation." />}
        </Panel>
      </div>
    </>
  )
}

function InvestigationForm({ initialQuestion, initialPayment, priorId, demoPayments, onComplete }: {
  initialQuestion: string; initialPayment: string; priorId?: string; demoPayments: boolean; onComplete: (id: string) => void
}) {
  const [question, setQuestion] = useState(initialQuestion)
  const [payment, setPayment] = useState(initialPayment)
  const [steps, setSteps] = useState<InvestigationProgress[]>([])
  const queryClient = useQueryClient()
  const toast = useToast()
  const run = useMutation({
    mutationFn: (data: InvestigationRequest) => streamInvestigation(data, step => setSteps(previous => [...previous, step])),
    onSuccess: async report => {
      queryClient.setQueryData(['investigation', report.id], report)
      onComplete(report.id)
      await Promise.all(['investigations', 'overview', 'approvals', 'audit'].map(key => queryClient.invalidateQueries({ queryKey: [key] })))
      toast({ title: 'Investigation report available', detail: report.payment_id ?? shortId(report.id) })
    },
    onError: () => void queryClient.invalidateQueries({ queryKey: ['investigations'] }),
  })
  const stepLabels = steps.map(step => {
    const tool = typeof step.tool === 'string' ? step.tool : step.tool?.tool ?? step.tool?.name
    const action = typeof tool === 'string' ? tool : textField(step.stage ?? step.status, 'Processing evidence')
    return titleCase(action)
  })
  function start(event: FormEvent) {
    event.preventDefault()
    if (!question.trim()) return
    setSteps([])
    run.mutate({ question: question.trim(), payment_id: payment.trim() || undefined, prior_id: priorId })
  }
  return (
    <Panel title={priorId ? 'Ask a follow-up' : 'New investigation'} description="The agent reads scoped financial records and cites evidence in its report.">
      <form className="investigation-form" onSubmit={start}>
        <label>Investigation objective<textarea placeholder="Ask a question about a payment, settlement or anomaly…" value={question} maxLength={1000} minLength={5} rows={3} required onChange={event => setQuestion(event.target.value)} /></label>
        <label>Payment ID <span className="muted">(optional)</span><input value={payment} placeholder="e.g. PAY-1043" maxLength={80} onChange={event => setPayment(event.target.value)} /></label>
        {!priorId && <div className="suggestions" aria-label="Sample investigation objectives">
          {suggestions.filter(item => demoPayments || !item.payment).map(item => (
            <button type="button" key={item.label} onClick={() => { setQuestion(item.question); setPayment(item.payment ?? '') }}>
              <ArrowUpRight size={14} />{item.label}
            </button>
          ))}
        </div>}
        {run.isError && <ErrorState inline error={run.error} />}
        <button className="button primary align-start" type="submit" disabled={run.isPending || question.trim().length < 5}>{run.isPending ? <Busy label="Investigating…" /> : <><Sparkles size={16} /> Start investigation</>}</button>
        {run.isPending && <div className="live-activity" role="status" aria-live="polite">
          <strong><Activity size={16} /> Live execution</strong>
          {stepLabels.length ? <ol>{stepLabels.map((step, index) => <li key={index}>{step}</li>)}</ol> : <p>Starting a scoped investigation…</p>}
        </div>}
      </form>
    </Panel>
  )
}

function InvestigationReport({ report, followUp }: { report: Investigation; followUp: () => void }) {
  const { hash } = useLocation()
  const findings = report.findings ?? []
  const evidence = report.evidence ?? []
  const tools = report.tools ?? []
  useEffect(() => {
    const record = document.getElementById(hash.slice(1))
    if (record instanceof HTMLDetailsElement) {
      record.open = true
      record.scrollIntoView({ block: 'nearest' })
    }
  }, [hash, report.id])
  return (
    <>
      <Panel title="Investigation report" description={report.question} action={<Status value={report.status} />}>
        <div className="report-body">
          <div className="report-meta">
            {report.confidence && <Status value={report.confidence} />}
            <span className="environment-badge"><FlaskConical size={13} /> {titleCase(report.provider ?? 'Unknown provider')}</span>
            {report.payment_id && <PaymentReference id={report.payment_id} />}
          </div>
          {report.summary ? <p className="report-summary">{report.summary}</p> : <p className="muted">The report has no summary yet.</p>}
          <Fields values={[
            ['Run', <span className="mono">{report.id}</span>],
            ['Objective', report.objective ? titleCase(report.objective) : '—'],
            ['Started', `${dateTime(report.created_at)} UTC`],
            ['Completed', report.completed_at ? `${dateTime(report.completed_at)} UTC` : '—'],
          ]} />
          <div className="row-actions">
            <button className="button secondary" onClick={followUp}><MessageSquare size={16} /> Ask a follow-up</button>
            {report.approval_id && <Link className="button primary" to={`/approvals?approval=${encodeURIComponent(report.approval_id)}`}>Review proposed action <ArrowRight size={16} /></Link>}
          </div>
        </div>
      </Panel>
      <Panel title="Findings" description="Verified and uncertain conclusions with record citations.">
        {findings.length ? <div className="finding-list">{findings.map((finding, index) => (
          <article className="finding" key={`${finding.code}-${index}`}>
            <div><strong>{titleCase(finding.code)}</strong><Status value={finding.status} /></div>
            <p>{finding.statement}</p>
            <div className="inline-tags">{finding.evidence_ids.map(id => <a className="evidence-tag mono" href={`#evidence-${id}`} key={id} onClick={() => {
              const record = document.getElementById(`evidence-${id}`)
              if (record instanceof HTMLDetailsElement) record.open = true
            }}>{id}</a>)}</div>
          </article>
        ))}</div> : <Empty title="No verified findings" description="Review the retrieved records and execution activity below." />}
      </Panel>
      <Panel title="Retrieved evidence" description={`${count(evidence.length)} cited source records`}>
        {evidence.length ? <div className="evidence-details">{evidence.map(item => (
          <details id={`evidence-${item.id}`} key={item.id}>
            <summary><span className="mono">{item.id}</span> {titleCase(item.tool)} <span>{item.record_id ?? ''}</span></summary>
            <JsonRecord data={item.data} />
          </details>
        ))}</div> : <Empty title="No evidence retrieved" description="Sources appear here after a tool returns a scoped record." />}
      </Panel>
      <Panel title="Tool execution" description="A trace of recorded steps, outcomes and latency."><ToolTable tools={tools} /></Panel>
    </>
  )
}

function ToolTable({ tools }: { tools: AgentTool[] }) {
  return tools.length ? (
    <Table headers={['Tool', 'Status', 'Attempt', 'Latency', 'Error']}>
      {tools.map((tool, index) => (
        <tr key={`${tool.tool}-${index}`}><td className="mono">{tool.tool}</td><td><Status value={tool.status} /></td>
          <td>{tool.attempt}</td><td>{tool.duration_ms} ms</td><td>{tool.error ?? '—'}</td></tr>
      ))}
    </Table>
  ) : <Empty title="No tool calls recorded" description="The run trace appears when tools execute." />
}

export function ApprovalsPage({ session }: { session: Session }) {
  const [params, setParams] = useSearchParams()
  const id = params.get('approval')
  const [status, setStatus] = useState('')
  const [confirmation, setConfirmation] = useState<'approve' | 'reject' | 'execute' | null>(null)
  const queryClient = useQueryClient()
  const toast = useToast()
  const list = useQuery({ queryKey: ['approvals'], queryFn: ({ signal }) => api<Approval[]>('/approvals', { signal }) })
  const detail = useQuery({
    queryKey: ['approvals', id],
    queryFn: ({ signal }) => api<Approval>(`/approvals/${encodeURIComponent(id!)}`, { signal }),
    enabled: Boolean(id),
  })
  const approval = detail.data
  const pending = list.data?.filter(item => item.status === 'pending').length ?? 0
  const records = list.data?.filter(item => !status || (status === 'history' ? item.status !== 'pending' : item.status === status))
  const canDecide = session.role === 'approver' || session.role === 'admin'
  const act = useMutation({
    mutationFn: ({ id, operation }: { id: string; operation: 'approve' | 'reject' | 'execute' }) => operation === 'execute'
      ? post<Approval>(`/approvals/${encodeURIComponent(id)}/execute`)
      : post<Approval>(`/approvals/${encodeURIComponent(id)}/decision`, { decision: operation }),
    onSuccess: async (_, { operation }) => {
      setConfirmation(null)
      await Promise.all(['approvals', 'audit', 'overview', 'settlements', 'settlement', 'reconciliation', 'payment'].map(key => queryClient.invalidateQueries({ queryKey: [key] })))
      toast({
        title: { approve: 'Proposal approved', reject: 'Proposal rejected', execute: 'Execution response recorded' }[operation],
        detail: operation === 'execute' ? 'Review the updated status and audit events.' : undefined,
      })
    },
    onError: () => void list.refetch(),
  })
  function close() {
    setConfirmation(null)
    setParams({})
  }
  return (
    <>
      <PageTitle title="Approvals" description="Review proposed corrective actions before execution in the synthetic environment." />
      <Panel title="Resolution requests" description={list.data ? `${count(pending)} pending · ${count(list.data.length)} total proposals` : 'Review pending proposals and execution history'} action={
        <label className="select-filter"><span className="sr-only">Approval status</span><select value={status} onChange={event => setStatus(event.target.value)}>
          <option value="">All proposals</option><option value="pending">Pending review</option><option value="approved">Ready to execute</option><option value="history">Decision history</option>
        </select></label>
      }>
        {list.isPending && <Loading />}
        {list.isError && <ErrorState error={list.error} retry={() => void list.refetch()} />}
        {records?.length ? <Table headers={['Action', 'Payment', 'Impact', 'Status', 'Created (UTC)', <span className="sr-only">Review</span>]}>
          {records.map(item => (
            <tr key={item.id}>
              <td><button className="record-link" onClick={() => setParams({ approval: item.id })}>{titleCase(item.action)}</button><small className="table-secondary mono">{shortId(item.id)}</small></td>
              <td><PaymentReference id={item.payment_id} /></td><td className="amount">{money(item.impact_minor, item.currency)}</td>
              <td><Status value={item.status} /></td><td>{dateTime(item.created_at)}</td>
              <td><button className="icon-button" aria-label={`Review ${titleCase(item.action)}`} onClick={() => setParams({ approval: item.id })}><ArrowUpRight size={16} /></button></td>
            </tr>
          ))}
        </Table> : records && <Empty title="No matching proposals" description="Recommendations that need approval appear after an evidence-led investigation." action={<TextLink to="/investigations">Open investigations</TextLink>} />}
      </Panel>
      {id && <Drawer title={approval ? titleCase(approval.action) : 'Proposal details'} label="Resolution approval" close={close}>
        {detail.isPending && <Loading compact />}
        {detail.isError && <ErrorState error={detail.error} retry={() => void detail.refetch()} />}
        {approval ? <>
          <div className="drawer-summary"><strong>{money(approval.impact_minor, approval.currency)}</strong><Status value={approval.status} /></div>
          <p>{approval.reason}</p>
          <Fields values={[
            ['Proposal', <span className="mono">{approval.id}</span>], ['Payment', <PaymentReference id={approval.payment_id} />], ['Action target', approval.target_id],
            ['Expires', `${dateTime(approval.expires_at)} UTC`], ['Decided', dateTime(approval.decided_at)], ['Executed', dateTime(approval.executed_at)],
          ]} />
          <div className="detail-section"><h3>Preconditions</h3><ul className="bullet-list">{approval.preconditions.map(value => <li key={value}>{value}</li>)}</ul></div>
          <div className="detail-section"><h3>Risks</h3><ul className="bullet-list">{approval.risks.map(value => <li key={value}>{value}</li>)}</ul></div>
          <div className="detail-section"><h3>Supporting evidence</h3>
            <div className="inline-tags">{approval.evidence_ids.map(value => <Link className="evidence-tag mono" to={`/investigations?run=${approval.investigation_id}#evidence-${value}`} key={value}>{value}</Link>)}</div>
            <div className="row-actions">
              <TextLink to={`/investigations?run=${approval.investigation_id}`}>Investigation report</TextLink>
              <TextLink to={`/audit?entity=${approval.id}`}>Audit events</TextLink>
            </div>
          </div>
          {!canDecide && ['pending', 'approved'].includes(approval.status) && <div className="info-note"><CircleHelp size={17} /> Close these details and switch to Approver from the demo access menu to review this proposal.</div>}
          {canDecide && approval.status === 'pending' && <div className="row-actions">
            <button className="button secondary" onClick={() => { act.reset(); setConfirmation('reject') }}><X size={16} /> Reject</button>
            <button className="button primary" onClick={() => { act.reset(); setConfirmation('approve') }}><Check size={16} /> Approve</button>
          </div>}
          {canDecide && approval.status === 'approved' && <button className="button primary" onClick={() => { act.reset(); setConfirmation('execute') }}><Play size={16} /> Execute approved action</button>}
        </> : null}
      </Drawer>}
      {confirmation && approval && <Confirm
        title={`${titleCase(confirmation)} proposal?`}
        description={{
          approve: 'Approval authorizes the proposed sandbox action. Execution is a separate step and rechecks the recorded preconditions.',
          reject: 'The resolution request will be closed and this proposal can no longer be executed.',
          execute: 'Run this previously approved action on the synthetic records. The backend will validate the latest state and record the result.',
        }[confirmation]}
        label={confirmation === 'execute' ? 'Execute action' : titleCase(confirmation)}
        busy={act.isPending} error={act.error} cancel={() => setConfirmation(null)}
        confirm={() => act.mutate({ id: approval.id, operation: confirmation })}
      />}
    </>
  )
}

export function AuditPage() {
  const [params, setParams] = useSearchParams()
  const [selected, setSelected] = useState<AuditEvent | null>(null)
  const tab = params.get('view') ?? 'events'
  const entity = params.get('entity') ?? ''
  const events = useQuery({
    queryKey: ['audit'],
    queryFn: ({ signal }) => api<AuditEvent[]>('/audit', { signal }),
    enabled: tab === 'events',
  })
  const runs = useQuery({
    queryKey: ['investigations'],
    queryFn: ({ signal }) => api<Investigation[]>('/investigations', { signal }),
    enabled: tab === 'runs',
  })
  const filtered = events.data?.filter(item => !entity || item.entity_id.toLowerCase().includes(entity.toLowerCase()) || item.event.toLowerCase().includes(entity.toLowerCase()))
  return (
    <>
      <PageTitle title="Audit log" description="Trace operational events, approval decisions and agent runs across this merchant." />
      <Panel title={tab === 'events' ? 'Audit events' : 'Agent runs'} description={tab === 'events' ? 'Recorded events and actions within this workspace' : 'Investigation status, provider and execution latency'} action={
        <div className="segmented" aria-label="Audit view">
          <button type="button" className={tab === 'events' ? 'selected' : ''} aria-pressed={tab === 'events'} onClick={() => setParams(entity ? { entity } : {})}><ClipboardList size={15} /> Events</button>
          <button type="button" className={tab === 'runs' ? 'selected' : ''} aria-pressed={tab === 'runs'} onClick={() => setParams({ view: 'runs' })}><Sparkles size={15} /> Agent runs</button>
        </div>
      }>
        {tab === 'events' ? <>
          <div className="filter-bar"><label className="search-field"><ClipboardList size={16} /><input aria-label="Filter audit events" placeholder="Filter by entity ID or event" value={entity} onChange={event => setParams(event.target.value ? { entity: event.target.value } : {}, { replace: true })} /></label></div>
          {events.isPending && <Loading />}
          {events.isError && <ErrorState error={events.error} retry={() => void events.refetch()} />}
          {filtered?.length ? <Table headers={['Event', 'Entity', 'Actor', 'Time (UTC)']}>
            {filtered.map(event => (
              <tr key={event.id}><td><button className="record-link" onClick={() => setSelected(event)}>{titleCase(event.event)}</button></td>
                <td><span className="mono" title={event.entity_id}>{shortId(event.entity_id)}</span><small className="table-secondary">{titleCase(event.entity_type)}</small></td>
                <td>{event.actor}</td><td>{dateTime(event.created_at)}</td></tr>
            ))}
          </Table> : filtered && <Empty title="No matching audit events" description="Try removing the filter or perform an action to produce an audit entry." />}
        </> : <>
          {runs.isPending && <Loading />}
          {runs.isError && <ErrorState error={runs.error} retry={() => void runs.refetch()} />}
          {runs.data?.length ? <Table headers={['Run', 'Payment', 'Provider', 'Status', 'Latency', 'Started (UTC)']}>
            {runs.data.map(run => (
              <tr key={run.id}><td><RecordLink to={`/investigations${queryString({ run: run.id })}`} id={run.id} /></td><td><PaymentReference id={run.payment_id} /></td>
                <td>{titleCase(run.provider ?? 'unknown')}</td><td><Status value={run.status} /></td>
                <td>{run.completed_at ? <span className="duration"><Clock3 size={14} />{Math.max(0, Date.parse(run.completed_at) - Date.parse(run.created_at))} ms</span> : '—'}</td><td>{dateTime(run.created_at)}</td></tr>
            ))}
          </Table> : runs.data && <Empty title="No agent runs" description="Start an investigation to record agent execution and tool activity." />}
        </>}
      </Panel>
      {selected && <Drawer title={titleCase(selected.event)} label="Audit event" close={() => setSelected(null)}>
        <Fields values={[[ 'Event ID', selected.id ], ['Entity', selected.entity_id], ['Actor', selected.actor], ['Recorded', `${dateTime(selected.created_at)} UTC`]]} />
        <div className="detail-section"><h3>Event details</h3><JsonRecord data={selected.details} /></div>
      </Drawer>}
    </>
  )
}
