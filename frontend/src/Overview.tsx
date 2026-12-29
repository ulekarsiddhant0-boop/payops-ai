import { useQuery } from '@tanstack/react-query'
import {
  Activity, ArrowDownRight, ArrowRight, ArrowUpRight, CheckCircle2, ChevronDown, CircleDollarSign,
  CreditCard, GitCompareArrows, Hourglass, Sparkles, TriangleAlert,
} from 'lucide-react'
import { useId, useState } from 'react'
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { api, queryString } from './api'
import type { Overview, Session, TrendPoint } from './api'
import { count, dateLabel, dateTime, merchantNames, money, rate, shortId, titleCase } from './format'
import { Empty, ErrorState, Loading, PageTitle, Panel, RecordLink, Status, Table, TextLink } from './ui'

export function OverviewPage({ session }: { session: Session }) {
  const overview = useQuery({
    queryKey: ['overview'],
    queryFn: ({ signal }) => api<Overview>('/overview', { signal }),
  })
  return (
    <>
      <PageTitle title="Operations overview" description={`Monitor payments, settlements and operational risk for ${merchantNames[session.merchant]}.`}>
        <Link to="/reconciliation" className="button secondary"><GitCompareArrows size={16} />{session.read_only ? 'Reconciliation history' : 'Reconcile'}</Link>
        <Link to="/investigations" className="button primary"><Sparkles size={16} />{session.read_only ? 'Saved investigations' : 'New investigation'}</Link>
      </PageTitle>
      {session.access_mode === 'hosted_interactive' && <Panel className="stack-panel" title="Try the PAY-1043 settlement retry" description="This demo uses synthetic financial data, a simulated investigation provider and ledger evidence from fixtures.">
        <ol className="demo-steps">
          <li>Open <Link className="record-link" to="/reconciliation">Reconciliation</Link>, enter <strong className="mono">PAY-1043</strong> in <strong>Payment ID</strong> and select <strong>Start run</strong>.</li>
          <li>Open <strong>Delayed Settlement</strong> and select <strong>Investigate discrepancy</strong>. Start the investigation and review its evidence and proposed action.</li>
          <li>Switch to <strong>Approver</strong> in the top-right menu, approve and execute the simulated retry.</li>
          <li>Reconcile <strong className="mono">PAY-1043</strong> again and check the <Link className="record-link" to="/audit">Audit log</Link> for the execution.</li>
        </ol>
      </Panel>}
      {overview.isPending && <Loading />}
      {overview.isError && <ErrorState error={overview.error} retry={() => void overview.refetch()} />}
      {overview.data && <OverviewContent data={overview.data} />}
    </>
  )
}

function OverviewContent({ data }: { data: Overview }) {
  const failureRate = data.payments_count ? 100 * data.failed_payments / data.payments_count : 0
  const anomalies = data.anomalies.slice(0, 3)
  return (
    <>
      <div className="section-bar">
        <h2>Payment performance</h2>
        <span><i /> Merchant dataset</span>
      </div>
      <div className="metric-grid">
        <Metric icon={<CircleDollarSign size={17} />} label="Total payment volume" value={money(data.total_volume_minor, data.currency, true)} note={<><CreditCard size={13} />{count(data.payments_count)} payments</>} />
        <Metric icon={<CheckCircle2 size={17} />} label="Payment success rate" value={rate(data.success_rate)} note={<><span className="positive-text"><ArrowDownRight size={13} />{rate(failureRate)} failed</span><span>· {count(data.failed_payments)} payments</span></>} tone="positive" />
        <Metric icon={<Hourglass size={17} />} label="Pending settlement value" value={money(data.pending_settlements, data.currency, true)} note={<>{count(data.pending_settlement_count)} unsettled records</>} tone="warning" />
        <Metric icon={<GitCompareArrows size={17} />} label="Open discrepancies" value={count(data.discrepancy_count)} note={<><span className="warning-text"><Sparkles size={13} />{count(data.active_investigations)} active</span><span>investigations</span></>} tone="warning" />
      </div>
      <div className="overview-grid">
        <VolumeChart chart={data.chart} currency={data.currency} />
        <Panel title="Settlement health" description="Latest reconciliation and payment mix">
          <div className="health-panel">
            {data.reconciliation ? (
              <>
                <div className="health-value">
                  <strong>{rate(data.reconciliation.scanned ? 100 * data.reconciliation.matched / data.reconciliation.scanned : 0)}</strong>
                  <span>match rate</span>
                </div>
                <div className="health-bar" role="meter" aria-label="Settlement match rate" aria-valuemin={0} aria-valuemax={data.reconciliation.scanned || 1} aria-valuenow={data.reconciliation.matched}>
                  <i style={{ width: `${data.reconciliation.scanned ? 100 * data.reconciliation.matched / data.reconciliation.scanned : 0}%` }} />
                </div>
                <div className="health-legend"><span><i />{count(data.reconciliation.matched)} matched</span><span><i />{count(data.reconciliation.scanned - data.reconciliation.matched)} unmatched</span></div>
              </>
            ) : <p className="muted">Run a reconciliation to calculate the match rate.</p>}
            <div className="health-methods">
              {data.methods.slice(0, 4).map(method => <div key={method.method}><span>{method.method}</span><strong>{count(method.count)}</strong></div>)}
            </div>
            <TextLink to={data.reconciliation ? `/reconciliation?run=${data.reconciliation.id}` : '/reconciliation'}>Open reconciliation</TextLink>
          </div>
        </Panel>
        <Panel title="Recent payments" description="Latest payment records for this merchant" action={<TextLink to="/payments">View payments</TextLink>}>
          {data.recent_payments.length ? (
            <Table headers={['Payment', 'Method', 'Amount', 'Status']}>
              {data.recent_payments.slice(0, 5).map(payment => (
                <tr key={payment.id}>
                  <td><RecordLink to={`/payments?payment=${payment.id}`} id={payment.id} /><small className="table-secondary">{dateTime(payment.created_at)} UTC</small></td>
                  <td>{payment.method}</td><td className="amount">{money(payment.amount_minor, payment.currency)}</td>
                  <td><Status value={payment.status} /></td>
                </tr>
              ))}
            </Table>
          ) : <Empty title="No payments yet" description="Seed this merchant’s sandbox from the Simulation Lab." action={<TextLink to="/simulation">Open Simulation Lab</TextLink>} />}
        </Panel>
        <Panel title="Operations queue" description="Recent alerts and investigation activity" action={<TextLink to="/anomalies">View alerts</TextLink>}>
          <div className="queue-list">
            {data.reconciliation?.discrepancy_count ? (
              <Link className="queue-item" to={`/reconciliation?run=${data.reconciliation.id}`}>
                <span className="queue-icon warning-text"><GitCompareArrows size={16} /></span>
                <span><strong>{count(data.reconciliation.discrepancy_count)} reconciliation discrepancies</strong><small>Latest reconciliation run</small></span>
                <ArrowUpRight size={15} />
              </Link>
            ) : null}
            {anomalies.map(anomaly => (
              <Link className="queue-item" key={anomaly.id} to="/anomalies">
                <span className="queue-icon warning-text"><TriangleAlert size={16} /></span>
                <span><strong>{titleCase(anomaly.kind)}</strong><small>{titleCase(anomaly.severity)} severity</small></span>
                <ArrowUpRight size={15} />
              </Link>
            ))}
            {data.agent_activity.slice(0, 3).map(run => (
              <Link className="queue-item" key={run.id} to={`/investigations${queryString({ run: run.id })}`}>
                <span className="queue-icon positive-text"><Sparkles size={16} /></span>
                <span><strong>{run.payment_id ?? shortId(run.id)}</strong><small>Investigation · {titleCase(run.status)}</small></span>
                <ArrowUpRight size={15} />
              </Link>
            ))}
            {!data.reconciliation?.discrepancy_count && !anomalies.length && !data.agent_activity.length &&
              <Empty title="No recent incidents" description="Alerts and investigation activity will appear here." />}
          </div>
        </Panel>
      </div>
    </>
  )
}

function Metric({ icon, label, value, note, tone = '' }: { icon: ReactNode; label: string; value: string; note: ReactNode; tone?: string }) {
  return (
    <div className="metric">
      <div className="metric-label"><span>{label}</span><span className={`metric-icon ${tone}-text`}>{icon}</span></div>
      <strong>{value}</strong><div className="metric-note">{note}</div>
    </div>
  )
}

function VolumeChart({ chart, currency }: { chart: TrendPoint[]; currency: string }) {
  const [windowSize, setWindowSize] = useState(chart.length)
  const [metric, setMetric] = useState<'volume_minor' | 'success_rate'>('volume_minor')
  const chartId = useId().replace(/:/g, '')
  const values = chart.slice(-windowSize)
  const formatValue = (value: number) => metric === 'volume_minor' ? money(value, currency, true) : rate(value)
  return (
    <Panel title="Payment trends" description="Daily activity from recorded merchant payments" action={
      <div className="select-wrap"><select aria-label="Trend window" value={windowSize} onChange={event => setWindowSize(Number(event.target.value))}>
        {[...new Set([7, 14, 30].filter(days => days < chart.length).concat(chart.length))].map(days => (
          <option value={days} key={days}>{days ? `Last ${days} days` : 'No dates'}</option>
        ))}
      </select><ChevronDown size={14} /></div>
    }>
      <div className="chart-body">
        <div className="segmented" aria-label="Trend metric">
          <button className={metric === 'volume_minor' ? 'selected' : ''} aria-pressed={metric === 'volume_minor'} onClick={() => setMetric('volume_minor')}>Volume</button>
          <button className={metric === 'success_rate' ? 'selected' : ''} aria-pressed={metric === 'success_rate'} onClick={() => setMetric('success_rate')}>Success rate</button>
        </div>
        {values.length ? (
          <>
            <div className="chart-frame" aria-label={metric === 'volume_minor' ? 'Daily payment volume chart' : 'Daily success rate chart'}>
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={values} margin={{ top: 12, right: 12, left: 0, bottom: 3 }}>
                  <defs><linearGradient id={chartId} x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="var(--chart-accent)" stopOpacity={0.26} /><stop offset="100%" stopColor="var(--chart-accent)" stopOpacity={0.015} /></linearGradient></defs>
                  <CartesianGrid vertical={false} stroke="var(--border)" strokeDasharray="3 4" />
                  <XAxis dataKey="date" tickFormatter={dateLabel} stroke="var(--muted)" tickLine={false} axisLine={false} tickMargin={11} minTickGap={21} tick={{ fontSize: 11 }} />
                  <YAxis domain={metric === 'success_rate' ? [0, 100] : [0, 'auto']} tickFormatter={formatValue} stroke="var(--muted)" tickLine={false} axisLine={false} width={71} tick={{ fontSize: 11 }} />
                  <Tooltip
                    labelFormatter={value => dateLabel(String(value))}
                    formatter={value => typeof value === 'number' ? formatValue(value) : '—'}
                    contentStyle={{ background: 'var(--surface-raised)', border: '1px solid var(--border-strong)', borderRadius: 8 }}
                    itemStyle={{ color: 'var(--text)' }} labelStyle={{ color: 'var(--muted)' }}
                  />
                  <Area dataKey={metric} type="monotone" name={metric === 'volume_minor' ? 'Payment volume' : 'Success rate'} stroke="var(--chart-accent)" strokeWidth={2.1} fill={`url(#${chartId})`} activeDot={{ r: 4 }} isAnimationActive={false} />
                </AreaChart>
              </ResponsiveContainer>
            </div>
            <div className="chart-footer"><span><i />{metric === 'volume_minor' ? 'Payment volume' : 'Payment success rate'}</span><span><Activity size={13} />{count(values.reduce((sum, point) => sum + point.count, 0))} payments in range</span></div>
          </>
        ) : <Empty title="No trend data" description="Daily metrics appear after payments have been generated." />}
      </div>
    </Panel>
  )
}

export function InvestigateLink({ payment, question, children = 'Investigate', primary = false }: {
  payment?: string | null; question?: string; children?: ReactNode; primary?: boolean
}) {
  const destination = queryString({ payment: payment ?? undefined, question })
  return primary
    ? <Link className="button primary" to={`/investigations${destination}`}><Sparkles size={16} />{children}</Link>
    : <Link className="text-link" to={`/investigations${destination}`}>{children}<ArrowRight size={14} /></Link>
}
