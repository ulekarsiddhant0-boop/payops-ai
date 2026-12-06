import { Activity, CircleHelp, Clock3, Waypoints } from 'lucide-react'
import type { ReactNode } from 'react'
import type { AgentEvidence, AgentTool, Investigation, InvestigationDecision, InvestigationHypothesis, InvestigationProgress } from './api'
import { count, money, titleCase } from './format'
import { Empty, Fields, JsonRecord, Panel, Status, Table } from './ui'

const terminationLabels: Record<string, string> = {
  sufficient_evidence: 'Evidence supports a conclusion',
  insufficient_evidence: 'Evidence was insufficient',
  clarification_required: 'Operator clarification needed',
  step_budget_exhausted: 'Investigation step limit reached',
  provider_unavailable: 'AI provider unavailable',
  investigation_timeout: 'Investigation time limit reached',
  policy_violation: 'Stopped by an investigation policy',
}

export function terminationLabel(reason: string) {
  return terminationLabels[reason] ?? titleCase(reason)
}

export function ledgerProvenance(data: unknown): { label: string; status: string } | undefined {
  if (!data || typeof data !== 'object' || Array.isArray(data)) return undefined
  const result = data as Record<string, unknown>
  const row = Array.isArray(result.rows) ? result.rows[0] : result.record
  if (row) return ledgerProvenance(row)
  if (result.provenance === 'cached_upstream') return { label: 'Cached upstream reference', status: 'warning' }
  if (result.availability === 'unlinked') return { label: 'Awaiting upstream link', status: 'pending' }
  if (result.provenance === 'upstream_unavailable' || result.availability === 'unavailable') {
    return { label: 'Upstream ledger unavailable', status: 'warning' }
  }
  if (result.provenance === 'synthetic_fixture' || result.source === 'simulation') {
    return { label: 'Synthetic ledger fixture', status: 'fixture' }
  }
  if (result.provenance === 'actual_upstream' || (result.source === 'ledger_engine' && result.availability === 'verified')) {
    return { label: 'Verified upstream Go ledger', status: 'confirmed' }
  }
}

export function EvidenceReferences({ ids }: { ids: string[] }) {
  if (!ids.length) return null
  return <div className="inline-tags">{ids.map(id => (
    <a className="evidence-tag mono" href={`#evidence-${id}`} key={id} onClick={() => {
      const record = document.getElementById(`evidence-${id}`)
      if (record instanceof HTMLDetailsElement) record.open = true
    }}>{id}</a>
  ))}</div>
}

function decisionTitle(decision: InvestigationDecision) {
  return decision.tool ? titleCase(decision.tool) : titleCase(decision.action)
}

function TraceItem({ title, badge, children }: { title: string; badge?: ReactNode; children?: ReactNode }) {
  return <li>
    <div className="trace-heading"><strong>{title}</strong>{badge}</div>
    {children}
  </li>
}

export function LiveInvestigationTrace({ steps }: { steps: InvestigationProgress[] }) {
  const objective = steps.reduce<string | undefined>((latest, step) => step.objective ?? latest, undefined)
  return (
    <div className="live-activity" role="status" aria-live="polite">
      <strong><Activity size={16} /> Live execution</strong>
      {objective && <p>Objective · {titleCase(objective)}</p>}
      {steps.length ? <ol className="public-trace live-trace">{steps.map((step, index) => {
        const { decision, tool } = step
        if (decision) return (
          <TraceItem key={index} title={decisionTitle(decision)} badge={<Status value={decision.source} />}>
            <p>{decision.purpose}</p>
            {decision.evidence_ids.length > 0 && <small>Used evidence {decision.evidence_ids.join(', ')}</small>}
          </TraceItem>
        )
        if (tool && typeof tool === 'object') return (
          <TraceItem key={index} title={`${titleCase(tool.tool)} returned`} badge={<Status value={tool.status} />}>
            <small>{tool.duration_ms} ms{tool.evidence_ids.length > 0 ? ` · ${tool.evidence_ids.join(', ')}` : ''}</small>
          </TraceItem>
        )
        return <TraceItem key={index} title={step.termination_reason ? terminationLabel(step.termination_reason) : titleCase(tool ?? step.stage ?? step.status ?? 'Update')} />
      })}</ol> : <p>Waiting for the first run event.</p>}
    </div>
  )
}

export function InvestigationDecisions({ decisions }: { decisions: InvestigationDecision[] }) {
  if (!decisions.length) return null
  return (
    <Panel title="Decision timeline" description="See which evidence informed each tool selection or stopping decision." action={<Waypoints size={17} className="muted" />}>
      <ol className="public-trace">
        {decisions.map((decision, index) => <TraceItem key={`${decision.step}-${index}`} title={decisionTitle(decision)} badge={<Status value={decision.source} />}>
          <p>{decision.purpose}</p>
          {decision.evidence_ids.length > 0 && <div className="trace-citations"><small>Decision evidence</small><EvidenceReferences ids={decision.evidence_ids} /></div>}
        </TraceItem>)}
      </ol>
    </Panel>
  )
}

export function Hypotheses({ hypotheses }: { hypotheses: InvestigationHypothesis[] }) {
  if (!hypotheses.length) return null
  return (
    <Panel title="Hypotheses" description="See which explanations the available records support or contradict.">
      {hypotheses.map(hypothesis => <article className="finding hypothesis" key={hypothesis.code}>
        <div><strong>{titleCase(hypothesis.code)}</strong><Status value={hypothesis.status} /></div>
        {hypothesis.supporting_evidence_ids.length > 0 && <div className="trace-citations"><small>Supporting evidence</small><EvidenceReferences ids={hypothesis.supporting_evidence_ids} /></div>}
        {hypothesis.contradicting_evidence_ids.length > 0 && <div className="trace-citations"><small>Contradicting evidence</small><EvidenceReferences ids={hypothesis.contradicting_evidence_ids} /></div>}
        {hypothesis.missing_information.length > 0 && <ul className="bullet-list">{hypothesis.missing_information.map(value => <li key={value}>{value}</li>)}</ul>}
      </article>)}
    </Panel>
  )
}

export function InvestigationOutcome({ report }: { report: Investigation }) {
  const { termination_reason, clarification_question, missing_information, financial_exposure, recommendations } = report
  if (!termination_reason && !clarification_question && !missing_information?.length && !financial_exposure && !recommendations?.length) return null
  return (
    <div className="outcome-card">
      {termination_reason && <strong><CircleHelp size={16} /> {terminationLabel(termination_reason)}</strong>}
      {clarification_question && <p>{clarification_question}</p>}
      {(missing_information?.length ?? 0) > 0 && <div><h3>Missing information</h3>
        <ul className="bullet-list">{missing_information?.map(item => <li key={item}>{item}</li>)}</ul>
      </div>}
      {financial_exposure && <div className="trace-citations">
        <h3>Financial exposure</h3>
        <span className="amount">{Object.entries(financial_exposure.by_currency).map(([currency, amount]) => money(amount, currency)).join(' · ') || '—'}</span>
        <EvidenceReferences ids={financial_exposure.evidence_ids} />
      </div>}
      {(recommendations?.length ?? 0) > 0 && <div><h3>Recommended next steps</h3>
        <ul className="bullet-list">{recommendations?.map(item => <li key={item}>{item}</li>)}</ul>
      </div>}
    </div>
  )
}

export function ExecutionDetails({ report }: { report: Investigation }) {
  const execution = report.execution
  const providerTrace = report.provider_trace ?? []
  const fallback = execution?.fallback || providerTrace.some(item => item.status === 'fallback')
  const legacyElapsed = report.completed_at ? Date.parse(report.completed_at) - Date.parse(report.created_at) : undefined
  const elapsed = execution?.elapsed_ms ?? legacyElapsed
  const fields: [string, ReactNode][] = [
    ['Duration', elapsed != null && Number.isFinite(elapsed) ? `${count(Math.max(0, elapsed))} ms` : '—'],
    ['Tool calls', count((report.tools ?? []).length)],
  ]
  if (execution?.steps != null) fields.push(['Decisions', count(execution.steps)])
  if (execution?.provider_calls != null) fields.push(['Provider calls', count(execution.provider_calls)])
  if (execution?.model) fields.push(['Model', execution.model])
  if (execution?.input_tokens != null) fields.push(['Input tokens', count(execution.input_tokens)])
  if (execution?.output_tokens != null) fields.push(['Output tokens', count(execution.output_tokens)])
  return (
    <div className="execution-details">
      <div className="trace-heading"><h3><Clock3 size={15} /> Execution details</h3>{fallback && <Status value="fallback" label="Fallback used" />}</div>
      <Fields values={fields} />
      {providerTrace.length > 0 && <details><summary>Provider activity</summary><div className="provider-activity">
        {providerTrace.map((item, index) => <div className="trace-heading" key={`${item.stage}-${index}`}>
          <span>{titleCase(item.stage)} · {titleCase(item.provider)}{item.error ? ` · ${titleCase(item.error)}` : ''}</span>
          <Status value={item.status} />
        </div>)}
      </div></details>}
    </div>
  )
}

export function EvidencePanel({ evidence }: { evidence: AgentEvidence[] }) {
  return (
    <Panel title="Retrieved evidence" description={`${count(evidence.length)} cited source records`}>
      {evidence.length ? <div className="evidence-details">{evidence.map(item => {
        const source = item.tool === 'get_ledger_transaction' ? ledgerProvenance(item.data) : undefined
        return <details id={`evidence-${item.id}`} key={item.id}>
          <summary>
            <span className="mono">{item.id}</span> {item.title ?? titleCase(item.tool)} <span>{item.record_id ?? ''}</span>
            {source && <Status value={source.status} label={source.label} />}
          </summary>
          <JsonRecord data={item.data} />
        </details>
      })}</div> : <Empty title="No evidence retrieved" description="Sources appear here after a tool returns a scoped record." />}
    </Panel>
  )
}

export function ToolExecution({ tools, evidence }: { tools: AgentTool[]; evidence: AgentEvidence[] }) {
  const records = new Map(evidence.map(item => [item.id, item]))
  return (
    <Panel title="Tool execution" description="Review the inputs, recorded results and timing for each call.">
      {tools.length ? <Table headers={['Tool', 'Status', 'Attempt', 'Latency', 'Error']}>
        {tools.map((tool, index) => (
          <tr key={`${tool.tool}-${index}`}>
            <td>
              <details className="tool-result"><summary className="mono">{tool.tool}</summary>
                {tool.arguments && <div><h3>Arguments</h3><JsonRecord data={tool.arguments} /></div>}
                {tool.evidence_ids.map(id => {
                  const record = records.get(id)
                  return record ? <div key={id}><h3>{id} · {record.title ?? titleCase(record.tool)}</h3><JsonRecord data={record.data} /></div> : null
                })}
                {!tool.arguments && !tool.evidence_ids.length && <p className="muted">No result payload was recorded.</p>}
              </details>
            </td>
            <td><Status value={tool.status} /></td><td>{tool.attempt}</td><td>{tool.duration_ms} ms</td><td>{tool.error ?? '—'}</td>
          </tr>
        ))}
      </Table> : <Empty title="No tool calls recorded" description="The run trace appears when tools execute." />}
    </Panel>
  )
}
