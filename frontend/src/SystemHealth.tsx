import { useQuery } from '@tanstack/react-query'
import { Activity, Database, RefreshCw, ServerCog } from 'lucide-react'
import { useSearchParams } from 'react-router-dom'
import { api } from './api'
import type { EvaluationRun, RecordData, SystemReport } from './api'
import { count, dateTime, numberField, rate, textField, titleCase } from './format'
import { Busy, Empty, ErrorState, Fields, Loading, PageTitle, Panel, Status, Table } from './ui'

export function SystemHealthPage() {
  const system = useQuery({
    queryKey: ['system'],
    queryFn: ({ signal }) => api<SystemReport>('/system', { signal }),
  })
  const [params, setParams] = useSearchParams()
  const data = system.data
  const current = data?.evaluation_runs.find(run => run.id === params.get('run')) ?? data?.evaluation_runs[0]

  return (
    <>
      <PageTitle title="Evaluation and system health" description="Review recorded evaluation runs, ledger coverage and service readiness.">
        <button className="button secondary" onClick={() => void system.refetch()} disabled={system.isFetching}>
          {system.isFetching ? <Busy label="Refreshing" /> : <><RefreshCw size={15} /> Refresh</>}
        </button>
      </PageTitle>
      {system.isPending && <Loading label="Loading measured results and system health" />}
      {system.isError && <ErrorState error={system.error} retry={() => void system.refetch()} />}
      {data && <>
        <div className="system-health-grid">
          <Panel title="Application database" action={<Database size={17} className="muted" />}>
            <div className="service-state"><Status value={data.database.ready ? 'ready' : 'unavailable'} /></div>
          </Panel>
          <Panel title="Ledger service" description={titleCase(data.ledger.mode)} action={<ServerCog size={17} className="muted" />}>
            <div className="service-state"><Status value={data.ledger.ready ? 'ready' : 'unavailable'} /></div>
          </Panel>
          <Panel title="Recent agent failures" description="Latest 25 investigations" action={<Activity size={17} className="muted" />}>
            <div className="service-state">
              {data.recent_agent_failures == null ? <Status value="unavailable" /> : <strong>{count(data.recent_agent_failures)}</strong>}
            </div>
          </Panel>
        </div>
        <Panel className="spaced-panel" title="Ledger coverage" description="Actual upstream journals and synthetic observations for this merchant.">
          <div className="operations-form"><LedgerCoverage coverage={data.ledger.coverage} /></div>
        </Panel>
        <Panel className="spaced-panel" title="Evaluation run history" description="Results from persisted offline and hosted evaluation reports.">
          {data.evaluation_runs.length ? (
            <Table headers={['Recorded (UTC)', 'Mode', 'Model', 'Scenarios', 'Root cause', 'P95 latency']}>
              {data.evaluation_runs.map(run => (
                <tr key={run.id}>
                  <td><button className="record-link" aria-pressed={run.id === current?.id} aria-label={`View evaluation ${run.id}`} onClick={() => setParams({ run: run.id })}>
                    {dateTime(run.generated_at)}
                  </button></td>
                  <td><ModeBadge mode={run.mode} /></td>
                  <td>{run.model ?? '—'}</td>
                  <td>{count(run.scenario_count)}</td>
                  <td>{score(run.root_correct, run.scenario_count)}</td>
                  <td>{count(run.p95_ms)} ms</td>
                </tr>
              ))}
            </Table>
          ) : <Empty title="No recorded evaluation runs" description="The workspace shows results once a report is available." />}
        </Panel>
        {current && <EvaluationDetails run={current} />}
      </>}
    </>
  )
}

function ModeBadge({ mode }: { mode: string }) {
  return <Status value={mode.includes('hosted') ? 'info' : 'offline'} label={titleCase(mode)} />
}

function score(value: number, total: number) {
  return `${count(value)} / ${count(total)}`
}

function EvaluationDetails({ run }: { run: EvaluationRun }) {
  const compares: [string, number | null][] = [
    ['Investigation workflow', run.root_correct],
    ['Multi-source rules baseline', run.multisource_correct],
    ['Deterministic baseline', run.baseline_correct],
  ]
  return (
    <div className="workspace-grid simulation-grid spaced-panel">
      <Panel title="Root cause comparison" description="Correct root causes across the selected run’s scenarios." action={<ModeBadge mode={run.mode} />}>
        <div className="operations-form comparison-metrics">
          {compares.map(([label, value]) => (
            <div key={label}>
              <div className="trace-heading"><strong>{label}</strong><span>{value == null ? 'Unavailable' : score(value, run.scenario_count)}</span></div>
              {value != null && run.scenario_count > 0 && <div className="evaluation-meter" role="meter" aria-label={label}
                aria-valuemin={0} aria-valuemax={run.scenario_count} aria-valuenow={value}>
                <i style={{ width: rate(Math.max(0, Math.min(100, 100 * value / run.scenario_count))) }} />
              </div>}
            </div>
          ))}
        </div>
      </Panel>
      <Panel title="Selected run metrics" description={run.model ?? titleCase(run.mode)}>
        <div className="operations-form">
          <Fields values={[
            ['Evidence validity', score(run.citation_correct, run.scenario_count)],
            ['Task completion', score(run.task_complete, run.scenario_count)],
            ['Scenarios with violations', count(Math.max(0, run.scenario_count - run.policy_compliance))],
            ['Unsupported claims', count(run.unsupported_claims)],
            ['Median latency', `${count(run.median_ms)} ms`],
            ['P95 latency', `${count(run.p95_ms)} ms`],
            ['Provider tokens', run.token_consumption == null ? 'Not measured' : count(run.token_consumption)],
          ]} />
        </div>
      </Panel>
    </div>
  )
}

export function LedgerCoverage({ coverage }: { coverage: RecordData }) {
  const target = numberField(coverage.target_count)
  const linked = numberField(coverage.linked_upstream)
  const fixture = numberField(coverage.synthetic_count)
  const pending = numberField(coverage.pending_count)
  const counts: [string, string][] = []
  if (target != null) counts.push(['Target upstream records', count(target)])
  if (linked != null) counts.push(['Linked upstream records', count(linked)])
  if (fixture != null) counts.push(['Synthetic ledger fixtures', count(fixture)])
  if (pending != null) counts.push(['Pending upstream links', count(pending)])
  if (typeof coverage.last_attempt_at === 'string') counts.push(['Last link attempt', `${dateTime(coverage.last_attempt_at)} UTC`])
  if (typeof coverage.recent_status === 'string') counts.push(['Latest recovery status', titleCase(coverage.recent_status)])
  if (coverage.sample_payment_id || coverage.sample_status) {
    counts.push(['Sample payment', textField(coverage.sample_payment_id)])
    counts.push(['Sample status', titleCase(textField(coverage.sample_status))])
    if (coverage.sample_source) counts.push(['Sample source', titleCase(textField(coverage.sample_source))])
  }
  return counts.length ? <Fields values={counts} /> : <p className="muted">No ledger coverage values were recorded.</p>
}
