import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Activity, Database, FlaskConical, Moon, Play, Shield, Sun, TriangleAlert } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { api, post, queryString } from './api'
import type { Anomaly, RecordData, Session, SettingsResponse } from './api'
import type { Theme } from './App'
import { count, dateLabel, dateTime, merchantNames, roleNames, textField, titleCase } from './format'
import { InvestigateLink } from './Overview'
import { Busy, Confirm, Empty, ErrorState, Fields, JsonRecord, Loading, PageTitle, Panel, Status, TextLink, useToast } from './ui'

export function AnomaliesPage({ readOnly }: { readOnly: boolean }) {
  const [severity, setSeverity] = useState('')
  const anomalies = useQuery({ queryKey: ['anomalies'], queryFn: ({ signal }) => api<Anomaly[]>('/anomalies', { signal }) })
  const data = anomalies.data?.filter(item => !severity || item.severity === severity)
  return (
    <>
      <PageTitle title="Anomaly center" description="Explore unusual activity and the thresholds that triggered each signal.">
        <label className="select-filter"><span className="sr-only">Filter anomaly severity</span><select value={severity} onChange={event => setSeverity(event.target.value)}>
          <option value="">All severities</option>
          {[...new Set(anomalies.data?.map(item => item.severity))].sort().map(item => <option value={item} key={item}>{titleCase(item)}</option>)}
        </select></label>
      </PageTitle>
      {anomalies.isPending && <Loading />}
      {anomalies.isError && <ErrorState error={anomalies.error} retry={() => void anomalies.refetch()} />}
      {data?.length ? (
        <div className="anomaly-grid">{data.map(item => <AnomalyPanel key={item.id} anomaly={item} readOnly={readOnly} />)}</div>
      ) : data && <Panel title="Detected signals"><Empty title="No matching anomalies" description="Signals appear once merchant activity exceeds a detection threshold." action={<TextLink to="/simulation">Open Simulation Lab</TextLink>} /></Panel>}
    </>
  )
}

function AnomalyPanel({ anomaly, readOnly }: { anomaly: Anomaly; readOnly: boolean }) {
  return (
    <Panel title={titleCase(anomaly.kind)} description={merchantNames[anomaly.merchant_id] ?? anomaly.merchant_id} action={<Status value={anomaly.severity} />}>
      <div className="anomaly-content">
        <p>{anomaly.summary}</p>
        <Fields values={[
          ['Observed', displaySignal(anomaly.observed, anomaly.unit)],
          ['Baseline', displaySignal(anomaly.baseline, anomaly.unit)],
          ['Threshold', displaySignal(anomaly.threshold, anomaly.unit)],
          ['Detected', `${dateTime(anomaly.detected_at)} UTC`],
        ]} />
        {anomaly.series?.length > 0 && <div className="anomaly-chart" aria-label={`Time series for ${titleCase(anomaly.kind)}`}>
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={anomaly.series} margin={{ top: 15, left: 0, right: 12, bottom: 5 }}>
              <CartesianGrid vertical={false} stroke="var(--border)" strokeDasharray="3 4" />
              <XAxis dataKey="date" tickFormatter={dateLabel} stroke="var(--muted)" axisLine={false} tickLine={false} tick={{ fontSize: 11 }} />
              <YAxis stroke="var(--muted)" tickLine={false} axisLine={false} tick={{ fontSize: 11 }} width={42} />
              <ReferenceLine y={anomaly.threshold} stroke="var(--warning)" strokeDasharray="4 4" ifOverflow="extendDomain" />
              <Tooltip labelFormatter={value => dateLabel(String(value))} contentStyle={{ background: 'var(--surface-raised)', border: '1px solid var(--border-strong)', borderRadius: 8 }} />
              <Line type="monotone" dataKey="value" stroke="var(--chart-accent)" strokeWidth={2} dot={false} isAnimationActive={false} />
            </LineChart>
          </ResponsiveContainer>
        </div>}
        {!readOnly && <InvestigateLink payment={anomaly.payment_id} question={`Investigate the ${titleCase(anomaly.kind).toLowerCase()} anomaly${anomaly.payment_id ? ` for ${anomaly.payment_id}` : ''}`}>Investigate anomaly</InvestigateLink>}
      </div>
    </Panel>
  )
}

function displaySignal(value: number, unit?: string) {
  if (!Number.isFinite(value)) return '—'
  const suffix = unit === 'percent' ? '%' : ''
  return `${new Intl.NumberFormat('en-IN', { maximumFractionDigits: 3 }).format(value)}${suffix}`
}

const scenarios = [
  ['delayed_settlement', 'Produce a capture with a settlement past its expected arrival time.'],
  ['failed_settlement', 'Generate a failed provider settlement for approval-gated retry.'],
  ['failure_spike', 'Generate a cluster of failed attempts for the anomaly detector.'],
  ['missing_settlement', 'Omit the settlement record for a captured payment.'],
  ['incorrect_settlement_amount', 'Generate a settlement whose amount differs from the expected amount.'],
  ['gateway_failure', 'Record a gateway outage in the simulated provider.'],
  ['duplicate_webhook', 'Deliver repeated provider event identifiers to exercise deduplication.'],
  ['ledger_mismatch', 'Associate the synthetic payment with inconsistent ledger evidence.'],
  ['failed_payment', 'Generate a single failed payment attempt.'],
  ['successful_payment', 'Generate a captured payment and matching records.'],
  ['authorization_without_capture', 'Leave a payment in the authorized state.'],
  ['partial_refund', 'Record a partial refund against a captured payment.'],
  ['duplicate_refund', 'Send a repeated synthetic refund request.'],
  ['out_of_order_events', 'Deliver provider events out of chronological order.'],
  ['volume_spike', 'Generate concentrated transaction volume.'],
  ['refund_spike', 'Generate concentrated refund activity.'],
  ['currency_mismatch', 'Generate a provider record in a different currency.'],
  ['provider_duplicate', 'Generate an extra provider record for a payment.'],
  ['unmatched_provider', 'Generate a provider record without an internal match.'],
  ['missing_provider', 'Leave a payment without its matching provider record.'],
  ['unknown_failure', 'Generate a failed payment without a known gateway reason.'],
] as const

type SimulationResult = RecordData & { scenario?: string; payment_id?: string | null; settlement_id?: string | null; inserted?: number }

export function SimulationPage({ session }: { session: Session }) {
  const [scenario, setScenario] = useState<string>(scenarios[0][0])
  const [seed, setSeed] = useState('42')
  const [size, setSize] = useState('250')
  const [result, setResult] = useState<SimulationResult | null>(null)
  const [confirmReset, setConfirmReset] = useState(false)
  const admin = !session.read_only && session.role === 'admin'
  const queryClient = useQueryClient()
  const toast = useToast()
  async function refresh() {
    await queryClient.invalidateQueries({ predicate: query => query.queryKey[0] !== 'session' })
  }
  const inject = useMutation({
    mutationFn: () => post<SimulationResult>('/simulation/incidents', { scenario }),
    onSuccess: async outcome => {
      setResult(outcome)
      await refresh()
      toast({ title: 'Incident generated', detail: titleCase(scenario) })
    },
  })
  const generate = useMutation({
    mutationFn: (reset: boolean) => post<SimulationResult>('/simulation/seed', { count: Number(size), seed: Number(seed), reset }),
    onSuccess: async (outcome, reset) => {
      setResult(outcome)
      setConfirmReset(false)
      await refresh()
      toast({ title: reset ? 'Sandbox reset and seeded' : 'Synthetic dataset generated' })
    },
  })
  const busy = generate.isPending || inject.isPending
  function seedData(event: FormEvent) {
    event.preventDefault()
    generate.mutate(false)
  }
  if (session.access_mode === 'hosted_interactive') return (
    <>
      <PageTitle title="Simulation Lab" description="The public workspace starts with pre-seeded synthetic scenarios." />
      <Panel title="Demo scenarios">
        <Empty title="Try the delayed settlement" description="Reconcile PAY-1043 to reproduce the incident. To restore the original records, select Restart demo in the demo access menu." action={<TextLink to="/reconciliation">Open Reconciliation</TextLink>} />
      </Panel>
    </>
  )
  if (session.read_only) return (
    <>
      <PageTitle title="Simulation Lab" description="The sandbox runs on synthetic merchant records." />
      <Panel title="Hosted demo access">
        <Empty title="Read-only workspace" description="Inspect the existing synthetic data from Payments or Reconciliation." action={<TextLink to="/payments">Open payments</TextLink>} />
      </Panel>
    </>
  )
  return (
    <>
      <PageTitle title="Simulation Lab" description="Generate reproducible financial records and inject controlled incidents into the sandbox." />
      {!admin && <div className="info-note standalone-note"><Shield size={18} /> Choose Administrator in the demo access menu{' '}to generate or reset merchant data.</div>}
      <div className="workspace-grid simulation-grid">
        <Panel title="Incident injection" description="Select a scenario and generate the affected records.">
          <form className="operations-form" onSubmit={event => { event.preventDefault(); inject.mutate() }}>
            <label>Scenario<select value={scenario} onChange={event => setScenario(event.target.value)}>
              {scenarios.map(([value]) => <option key={value} value={value}>{titleCase(value)}</option>)}
            </select></label>
            <p className="muted">{scenarios.find(([value]) => value === scenario)?.[1]}</p>
            {inject.isError && <ErrorState error={inject.error} inline />}
            <button className="button primary align-start" disabled={!admin || busy} type="submit">{inject.isPending ? <Busy label="Generating incident…" /> : <><Play size={16} /> Inject incident</>}</button>
          </form>
        </Panel>
        <Panel title="Seed dataset" description="A fixed seed produces reproducible scenario data.">
          <form className="operations-form" onSubmit={seedData}>
            <label>Number of transactions<input required type="number" min={1} max={10_000} value={size} onChange={event => setSize(event.target.value)} /></label>
            <label>Random seed<input required type="number" min={0} max={2_147_483_647} value={seed} onChange={event => setSeed(event.target.value)} /></label>
            {generate.isError && !confirmReset && <ErrorState error={generate.error} inline />}
            <div className="row-actions">
              <button className="button primary" disabled={!admin || busy} type="submit">{generate.isPending && !confirmReset ? <Busy label="Seeding…" /> : <><Database size={16} /> Seed data</>}</button>
              <button className="button secondary danger-text" disabled={!admin || busy || !size || !seed || Number(size) < 1 || Number(size) > 10_000 || Number(seed) < 0 || Number(seed) > 2_147_483_647} type="button" onClick={() => { generate.reset(); setConfirmReset(true) }}>Reset and seed</button>
            </div>
          </form>
        </Panel>
      </div>
      <Panel className="spaced-panel" title="Latest simulation result" description="Inspect IDs and follow the generated records into the workspace.">
        {result ? <div className="operations-form">
          <Fields values={[
            ['Scenario', result.scenario ? titleCase(result.scenario) : 'Dataset seed'],
            ['Inserted records', result.inserted === undefined ? '—' : count(result.inserted)],
            ['Payment', result.payment_id ? <Link className="record-link mono" to={`/payments${queryString({ payment: result.payment_id })}`}>{result.payment_id}</Link> : '—'],
            ['Settlement', result.settlement_id ? <Link className="record-link mono" to={`/settlements${queryString({ settlement: result.settlement_id })}`}>{result.settlement_id}</Link> : '—'],
          ]} />
          <details><summary>Inspect response</summary><JsonRecord data={result} /></details>
        </div> : <Empty title="No simulation run in this view" description="Inject an incident or seed transactions to inspect generated IDs." />}
      </Panel>
      {confirmReset && <Confirm
        title="Reset this merchant’s synthetic records?"
        description={`Reset the simulation dataset for ${merchantNames[session.merchant]} and generate ${count(Number(size))} transactions with seed ${seed}.`}
        label="Reset and seed" busy={generate.isPending} error={generate.error} cancel={() => setConfirmReset(false)} confirm={() => generate.mutate(true)}
      />}
    </>
  )
}

export function SettingsPage({ session, theme, setTheme }: { session: Session; theme: Theme; setTheme: (theme: Theme) => void }) {
  const settings = useQuery({ queryKey: ['settings'], queryFn: ({ signal }) => api<SettingsResponse>('/settings', { signal }) })
  const data = settings.data
  const provider = data?.provider
  const configuration = provider && typeof provider === 'object' ? provider as RecordData : {}
  const providerName = textField(configuration.name ?? configuration.type ?? provider ?? data?.ai_provider)
  const mode = textField(data?.environment ?? data?.mode, 'Synthetic sandbox')
  const thresholds = data?.anomaly_thresholds
  return (
    <>
      <PageTitle title="Settings" description="View the demo configuration and manage your display preference." />
      <div className="workspace-grid simulation-grid">
        <Panel title="Workspace access" description={session.read_only ? 'Hosted visitors can inspect saved sandbox data.' : 'Local role switching applies to the synthetic reviewer workspace.'}>
          <div className="operations-form">
            <Fields values={[
              ['Merchant', merchantNames[session.merchant]], ['Access', session.read_only ? 'Hosted read-only' : roleNames[session.role]], ['Actor', session.actor], ['Environment', titleCase(mode)],
            ]} />
          </div>
        </Panel>
        <Panel title="Appearance" description="Choose a theme for this browser.">
          <div className="operations-form">
            <div className="theme-options" aria-label="Color theme">
              <button className={`theme-option ${theme === 'dark' ? 'chosen' : ''}`} onClick={() => setTheme('dark')} aria-pressed={theme === 'dark'}><Moon size={18} /> Dark</button>
              <button className={`theme-option ${theme === 'light' ? 'chosen' : ''}`} onClick={() => setTheme('light')} aria-pressed={theme === 'light'}><Sun size={18} /> Light</button>
            </div>
          </div>
        </Panel>
        <Panel title="AI provider" description="Provider configuration is managed by the application environment.">
          {settings.isPending && <Loading compact />}
          {settings.isError && <ErrorState error={settings.error} retry={() => void settings.refetch()} />}
          {data && <div className="operations-form">
            <div className="report-meta"><FlaskConical size={18} /><strong>{titleCase(providerName)}</strong></div>
            <Fields values={[
              ['Model', textField(configuration.model ?? data.model)],
              ['Mode', titleCase(textField(data.provider_mode ?? configuration.status ?? data.provider_status))],
              ['Availability', titleCase(textField(data.provider_status ?? configuration.status))],
              ['Ledger mode', titleCase(textField(data.ledger_mode))],
              ['Ledger coverage', <TextLink to="/system">View coverage</TextLink>],
            ]} />
            {providerName.toLowerCase().includes('simulat') && <p className="muted">Reports come from the deterministic simulator.</p>}
          </div>}
        </Panel>
        <Panel title="Operational thresholds" description="Read-only minimum changes from the baseline for anomaly detection.">
          {settings.isPending && <Loading compact />}
          {settings.isError && <ErrorState error={settings.error} retry={() => void settings.refetch()} />}
          {data && <div className="operations-form">
            {thresholds?.length
              ? <Fields values={thresholds.map(({ signal, label, min_change, unit, description }) => {
                const unitName = unit === 'percent' ? 'percentage point' : unit
                return [label || titleCase(signal), <>
                  <span>{count(min_change)} {unitName}{min_change === 1 ? '' : 's'}</span>
                  {description && <div className="muted">{description}</div>}
                </>]
              })} />
              : <div className="info-note"><Activity size={17} /> The server did not expose threshold overrides. Detected signals include their thresholds.</div>}
            <TextLink to="/anomalies"><TriangleAlert size={14} /> View anomaly center</TextLink>
          </div>}
        </Panel>
      </div>
    </>
  )
}
