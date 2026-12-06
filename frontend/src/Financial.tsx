import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowDownToLine, ArrowUpRight, Filter, GitCompareArrows, Search } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api, post, queryString } from './api'
import type { Discrepancy, Page, Payment, PaymentDetail, Reconciliation, ReconciliationFilters, RecordData, Settlement } from './api'
import { count, dateTime, merchantNames, money, shortId, textField, titleCase } from './format'
import { ledgerProvenance } from './InvestigationTrace'
import { InvestigateLink } from './Overview'
import { Busy, Drawer, Empty, ErrorState, Fields, JsonRecord, Loading, PageTitle, Pagination, Panel, RecordLink, Status, Table, useToast } from './ui'

function changeParameter(current: URLSearchParams, values: Record<string, string | undefined>) {
  const updated = new URLSearchParams(current)
  for (const [key, value] of Object.entries(values)) {
    if (value) updated.set(key, value)
    else updated.delete(key)
  }
  return updated
}

function requestedPage(value: string | null) {
  const page = Number(value ?? 1)
  return Number.isSafeInteger(page) && page > 0 ? page : 1
}

export function PaymentsPage({ readOnly }: { readOnly: boolean }) {
  const [params, setParams] = useSearchParams()
  const limit = 15
  const page = requestedPage(params.get('page'))
  const id = params.get('payment')
  const search = params.get('q') ?? ''
  const status = params.get('status') ?? ''
  const method = params.get('method') ?? ''
  const sort = params.get('sort') ?? 'newest'
  const filters = queryString({ q: search, status, method, sort, page, limit })
  const payments = useQuery({ queryKey: ['payments', filters], queryFn: ({ signal }) => api<Page<Payment>>(`/payments${filters}`, { signal }) })
  const update = (values: Record<string, string | undefined>) => setParams(current => changeParameter(current, values), { replace: true })

  return (
    <>
      <PageTitle title="Payments" description="Explore merchant transactions, event history and ledger references." />
      <Panel title="Payment explorer" description={payments.data ? `${count(payments.data.total)} matching transactions` : 'Merchant-scoped transaction records'}>
        <div className="filter-bar">
          <label className="search-field"><Search size={17} /><input aria-label="Search payments" placeholder="Search payment, order or customer ID" value={search} onChange={event => update({ q: event.target.value, page: undefined })} /></label>
          <label className="select-filter"><span className="sr-only">Payment status</span><select value={status} onChange={event => update({ status: event.target.value, page: undefined })}>
            <option value="">All statuses</option>
            {['created', 'authorized', 'captured', 'failed', 'refunded', 'partially_refunded'].map(item => <option key={item} value={item}>{titleCase(item)}</option>)}
          </select></label>
          <label className="select-filter"><span className="sr-only">Payment method</span><select value={method} onChange={event => update({ method: event.target.value, page: undefined })}>
            <option value="">All methods</option>
            {['UPI', 'Card', 'Net banking', 'Wallet'].map(item => <option key={item}>{item}</option>)}
          </select></label>
          <label className="select-filter"><span className="sr-only">Sort payments</span><select value={sort} onChange={event => update({ sort: event.target.value, page: undefined })}>
            <option value="newest">Newest first</option><option value="oldest">Oldest first</option><option value="amount_desc">Highest amount</option><option value="amount_asc">Lowest amount</option>
          </select></label>
        </div>
        {payments.isPending && <Loading />}
        {payments.isError && <ErrorState error={payments.error} retry={() => void payments.refetch()} />}
        {payments.data && (
          <>
            {payments.data.items.length ? (
              <Table headers={['Payment ID', 'Merchant', 'Method', 'Amount', 'Status', 'Created (UTC)', <span className="sr-only">Open details</span>]}>
                {payments.data.items.map(payment => (
                  <tr key={payment.id}>
                    <td><button className="record-link mono" onClick={() => update({ payment: payment.id })}>{payment.id}</button><small className="table-secondary">{payment.order_id}</small></td>
                    <td>{merchantNames[payment.merchant_id] ?? payment.merchant_id}</td><td>{payment.method}</td>
                    <td className="amount">{money(payment.amount_minor, payment.currency)}</td><td><Status value={payment.status} /></td>
                    <td>{dateTime(payment.created_at)}</td>
                    <td><button className="icon-button" aria-label={`Open payment ${payment.id}`} onClick={() => update({ payment: payment.id })}><ArrowUpRight size={16} /></button></td>
                  </tr>
                ))}
              </Table>
            ) : <Empty title="No matching payments" description="Try another payment ID or clear the filters." action={search || status || method ? <button className="button secondary small" onClick={() => update({ q: undefined, status: undefined, method: undefined, page: undefined })}>Clear filters</button> : undefined} />}
            <Pagination page={page} limit={payments.data.limit} total={payments.data.total} setPage={value => update({ page: String(value) })} />
          </>
        )}
      </Panel>
      {id && <PaymentDrawer key={id} id={id} close={() => update({ payment: undefined })} readOnly={readOnly} />}
    </>
  )
}

function EventTimeline({ records }: { records: RecordData[] }) {
  if (!records.length) return <p className="muted">No webhook events are attached to this payment.</p>
  return (
    <ol className="timeline">
      {records.map((event, index) => (
        <li key={textField(event.id, String(index))}>
          <strong>{titleCase(textField(event.event_type ?? event.type ?? event.event, 'Payment event'))}</strong>
          <small>{dateTime(textField(event.received_at ?? event.created_at ?? event.occurred_at))} UTC</small>
          <details><summary>Inspect event</summary><JsonRecord data={event} /></details>
        </li>
      ))}
    </ol>
  )
}

function PaymentDrawer({ id, close, readOnly }: { id: string; close: () => void; readOnly: boolean }) {
  const payment = useQuery({
    queryKey: ['payment', id],
    queryFn: ({ signal }) => api<PaymentDetail>(`/payments/${encodeURIComponent(id)}`, { signal }),
  })
  const data = payment.data
  const ledgerSource = ledgerProvenance(data?.ledger)
  return (
    <Drawer title={id} label="Payment details" close={close}>
      {payment.isPending && <Loading compact />}
      {payment.isError && <ErrorState error={payment.error} retry={() => void payment.refetch()} />}
      {data && (
        <>
          <div className="drawer-summary"><strong>{money(data.amount_minor, data.currency)}</strong><Status value={data.status} /></div>
          <Fields values={[
            ['Order', data.order_id], ['Customer', data.customer_id], ['Method', data.method], ['Gateway', data.gateway],
            ['Created', `${dateTime(data.created_at)} UTC`], ['Ledger reference', data.ledger_ref ?? 'Unavailable'],
            ['Refunded', money(data.refunded_minor, data.currency)],
          ]} />
          {!readOnly && <InvestigateLink primary payment={id} question={`Investigate payment ${id}`}>Investigate with AI</InvestigateLink>}
          <div className="detail-section"><h3>Webhook timeline</h3><EventTimeline records={data.events} /></div>
          {data.settlements.length > 0 && <div className="detail-section"><h3>Settlement records</h3><div className="inline-tags">{data.settlements.map(settlement => <RecordLink key={settlement.id} to={`/settlements?settlement=${settlement.id}`} id={settlement.id} />)}</div></div>}
          <div className="detail-section evidence-details">
            <details><summary>Payment attempts <span>{data.attempts.length}</span></summary><JsonRecord data={data.attempts} /></details>
            <details><summary>Provider records <span>{data.provider_records.length}</span></summary><JsonRecord data={data.provider_records} /></details>
            <details><summary>Refund history <span>{data.refunds.length}</span></summary><JsonRecord data={data.refunds} /></details>
            <details><summary>Ledger evidence {ledgerSource && <Status value={ledgerSource.status} label={ledgerSource.label} />}</summary><JsonRecord data={data.ledger} /></details>
          </div>
        </>
      )}
    </Drawer>
  )
}

export function SettlementsPage({ readOnly }: { readOnly: boolean }) {
  const [params, setParams] = useSearchParams()
  const id = params.get('settlement')
  const page = requestedPage(params.get('page'))
  const status = params.get('status') ?? ''
  const batch = params.get('batch') ?? ''
  const limit = 15
  const filters = queryString({ page, limit, status, batch_id: batch })
  const settlements = useQuery({
    queryKey: ['settlements', filters],
    queryFn: ({ signal }) => api<Page<Settlement>>(`/settlements${filters}`, { signal }),
  })
  const update = (values: Record<string, string | undefined>) => setParams(current => changeParameter(current, values), { replace: true })
  return (
    <>
      <PageTitle title="Settlements" description="Track settlement batches, expected amounts and payment-level delays." />
      <Panel title="Settlement records" description={settlements.data ? `${count(settlements.data.total)} matching records` : 'Review provider settlement records by batch or status'}>
        <div className="filter-bar">
          <label className="search-field"><Search size={17} /><input aria-label="Filter settlement batch" placeholder="Filter by exact batch ID" value={batch} onChange={event => update({ batch: event.target.value, page: undefined })} /></label>
          <label className="select-filter"><span className="sr-only">Settlement status</span><select value={status} onChange={event => update({ status: event.target.value, page: undefined })}>
            <option value="">All statuses</option>
            {['pending', 'processing', 'settled', 'delayed', 'failed'].map(item => <option key={item} value={item}>{titleCase(item)}</option>)}
          </select></label>
        </div>
        {settlements.isPending && <Loading />}
        {settlements.isError && <ErrorState error={settlements.error} retry={() => void settlements.refetch()} />}
        {settlements.data && <>
          {settlements.data.items.length ? <Table headers={['Settlement ID', 'Batch', 'Payment', 'Amount', 'Status', 'Due (UTC)', 'Settled (UTC)']}>
            {settlements.data.items.map(record => (
              <tr key={record.id}>
                <td><button className="record-link mono" onClick={() => update({ settlement: record.id })}>{record.id}</button></td>
                <td className="mono">{record.batch_id}</td><td><RecordLink to={`/payments?payment=${record.payment_id}`} id={record.payment_id} /></td>
                <td className="amount">{money(record.amount_minor, record.currency)}</td><td><Status value={record.status} /></td>
                <td>{dateTime(record.due_at)}</td><td>{dateTime(record.settled_at)}</td>
              </tr>
            ))}
          </Table> : <Empty title="No matching settlements" description="Clear the filters or seed more transactions in the Simulation Lab." />}
          <Pagination page={page} limit={settlements.data.limit} total={settlements.data.total} setPage={value => update({ page: String(value) })} />
        </>}
      </Panel>
      {id && <SettlementDrawer key={id} id={id} close={() => update({ settlement: undefined })} readOnly={readOnly} />}
    </>
  )
}

function SettlementDrawer({ id, close, readOnly }: { id: string; close: () => void; readOnly: boolean }) {
  const settlement = useQuery({ queryKey: ['settlement', id], queryFn: ({ signal }) => api<Settlement>(`/settlements/${encodeURIComponent(id)}`, { signal }) })
  const record = settlement.data
  return (
    <Drawer title={id} label="Settlement details" close={close}>
      {settlement.isPending && <Loading compact />}
      {settlement.isError && <ErrorState error={settlement.error} retry={() => void settlement.refetch()} />}
      {record && (
        <>
          <div className="drawer-summary"><strong>{money(record.amount_minor, record.currency)}</strong><Status value={record.status} /></div>
          <Fields values={[
            ['Batch', record.batch_id],
            ['Payment', <RecordLink to={`/payments?payment=${record.payment_id}`} id={record.payment_id} />],
            ['Provider record amount', money(record.amount_minor, record.currency)],
            ['Expected amount', record.expected_amount_minor != null && record.expected_currency ? money(record.expected_amount_minor, record.expected_currency) : '—'],
            ['Due', `${dateTime(record.due_at)} UTC`],
            ['Settled', record.settled_at ? `${dateTime(record.settled_at)} UTC` : '—'],
          ]} />
          {!readOnly && <InvestigateLink primary payment={record.payment_id} question={`Why is settlement ${id} for ${record.payment_id} delayed or unmatched?`}>Investigate settlement</InvestigateLink>}
          <div className="detail-section"><h3>Settlement timeline</h3><ol className="timeline">
            <li><strong>Record created</strong><small>{dateTime(record.created_at)} UTC</small></li>
            <li><strong>Expected settlement</strong><small>{dateTime(record.due_at)} UTC</small></li>
            {record.settled_at && <li><strong>Provider marked settled</strong><small>{dateTime(record.settled_at)} UTC</small></li>}
          </ol></div>
        </>
      )}
    </Drawer>
  )
}

export function ReconciliationPage({ readOnly }: { readOnly: boolean }) {
  const [params, setParams] = useSearchParams()
  const [filters, setFilters] = useState<ReconciliationFilters>({})
  const [filterError, setFilterError] = useState('')
  const [selected, setSelected] = useState<Discrepancy | null>(null)
  const toast = useToast()
  const queryClient = useQueryClient()
  const history = useQuery({ queryKey: ['reconciliation'], queryFn: ({ signal }) => api<Reconciliation[]>('/reconciliation/runs', { signal }) })
  const runId = params.get('run') ?? history.data?.[0]?.id
  const run = useQuery({
    queryKey: ['reconciliation', runId],
    queryFn: ({ signal }) => api<Reconciliation>(`/reconciliation/runs/${encodeURIComponent(runId!)}`, { signal }),
    enabled: Boolean(runId),
  })
  const execute = useMutation({
    mutationFn: (values: ReconciliationFilters) => post<Reconciliation>('/reconciliation/runs', values),
    onSuccess: async data => {
      queryClient.setQueryData(['reconciliation', data.id], data)
      setParams({ run: data.id })
      setSelected(null)
      await Promise.all([queryClient.invalidateQueries({ queryKey: ['reconciliation'] }), queryClient.invalidateQueries({ queryKey: ['overview'] })])
      toast({ title: 'Reconciliation completed', detail: `${count(data.scanned)} payments scanned · ${count(data.discrepancy_count)} discrepancies` })
    },
  })
  function start(event: FormEvent) {
    event.preventDefault()
    if (filters.start && filters.end && filters.start > filters.end) {
      setFilterError('End date must be on or after the start date.')
      return
    }
    setFilterError('')
    execute.mutate({
      start: filters.start || undefined,
      end: filters.end || undefined,
      batch_id: filters.batch_id?.trim() || undefined,
      payment_id: filters.payment_id?.trim() || undefined,
    })
  }
  const data = run.data
  return (
    <>
      <PageTitle title="Reconciliation" description="Compare payment, provider, settlement and ledger records using deterministic rules.">
        {runId && <a className="button secondary" href={`/api/reconciliation/runs/${encodeURIComponent(runId)}/export`} download><ArrowDownToLine size={16} /> Export CSV</a>}
      </PageTitle>
      {!readOnly && <Panel className="stack-panel" title="Run reconciliation" description="Leave filters blank to scan the current merchant dataset.">
        <form className="recon-form" onSubmit={start}>
          <label>Start date<input type="date" value={filters.start ?? ''} onChange={event => setFilters({ ...filters, start: event.target.value })} /></label>
          <label>End date<input type="date" value={filters.end ?? ''} onChange={event => setFilters({ ...filters, end: event.target.value })} /></label>
          <label>Batch ID<input placeholder="Optional" value={filters.batch_id ?? ''} maxLength={80} onChange={event => setFilters({ ...filters, batch_id: event.target.value })} /></label>
          <label>Payment ID<input placeholder="Optional" value={filters.payment_id ?? ''} maxLength={80} onChange={event => setFilters({ ...filters, payment_id: event.target.value })} /></label>
          <button className="button primary" type="submit" disabled={execute.isPending}>{execute.isPending ? <Busy label="Reconciling…" /> : <><GitCompareArrows size={16} /> Start run</>}</button>
        </form>
        {filterError && <ErrorState inline error={new Error(filterError)} />}
        {execute.isError && <ErrorState error={execute.error} inline />}
      </Panel>}
      {history.isPending && <Loading compact />}
      {history.isError && <ErrorState error={history.error} retry={() => void history.refetch()} />}
      {!history.isPending && !history.isError && !runId && <Panel title="Reconciliation history"><Empty title="No reconciliation runs" description={readOnly ? 'Saved runs will appear here.' : 'Start a run to see match rates and discrepancies.'} /></Panel>}
      {runId && run.isPending && <Loading />}
      {run.isError && <ErrorState error={run.error} retry={() => void run.refetch()} />}
      {data && <>
        <div className="summary-strip">
          <Summary label="Scanned payments">{count(data.scanned)}</Summary><Summary label="Matched">{count(data.matched)}</Summary>
          <Summary label="Discrepancies">{count(data.discrepancy_count)}</Summary><Summary label="Discrepancy impact">{Object.entries(data.impact_by_currency).map(([currency, value]) => money(value, currency, true)).join(' · ') || '—'}</Summary>
        </div>
        <Panel title="Discrepancies" description={`Run ${shortId(data.id)} · ${dateTime(data.created_at)} UTC`} action={
          <label className="select-filter history-select"><Filter size={15} /><span className="sr-only">Reconciliation history</span><select aria-label="Reconciliation history" value={runId} onChange={event => { setParams({ run: event.target.value }); setSelected(null) }}>
            {!history.data?.some(item => item.id === data.id) && <option value={data.id}>{dateTime(data.created_at)} UTC</option>}
            {history.data?.map(item => <option value={item.id} key={item.id}>{dateTime(item.created_at)} UTC · {count(item.discrepancy_count)} {item.discrepancy_count === 1 ? 'issue' : 'issues'}</option>)}
          </select></label>
        }>
          {data.discrepancies?.length ? (
            <Table headers={['Discrepancy', 'Payment', 'Severity', 'Financial impact', <span className="sr-only">Open evidence</span>]}>
              {data.discrepancies.map(item => (
                <tr key={item.id}>
                  <td><button className="record-link" onClick={() => setSelected(item)}>{titleCase(item.kind)}</button><small className="table-secondary">{item.summary}</small></td>
                  <td>{item.payment_id ? <RecordLink to={`/payments?payment=${item.payment_id}`} id={item.payment_id} /> : '—'}</td>
                  <td><Status value={item.severity} /></td><td className="amount">{money(item.impact_minor, item.currency)}</td>
                  <td><button className="icon-button" aria-label={`View evidence for ${titleCase(item.kind)} ${item.payment_id ?? ''}`} onClick={() => setSelected(item)}><ArrowUpRight size={16} /></button></td>
                </tr>
              ))}
            </Table>
          ) : <Empty title="No discrepancies in this run" description="The scanned records matched the reconciliation rules." />}
        </Panel>
      </>}
      {selected && <Drawer title={titleCase(selected.kind)} label="Reconciliation discrepancy" close={() => setSelected(null)}>
        <div className="drawer-summary"><strong>{money(selected.impact_minor, selected.currency)}</strong><Status value={selected.severity} /></div>
        <p>{selected.summary}</p>
        <Fields values={[
          ['Discrepancy', selected.id],
          ['Payment', selected.payment_id ? <RecordLink to={`/payments?payment=${selected.payment_id}`} id={selected.payment_id} /> : '—'],
          ['Settlement', selected.settlement_id ? <RecordLink to={`/settlements?settlement=${selected.settlement_id}`} id={selected.settlement_id} /> : '—'],
        ]} />
        <div className="comparison"><section><h3>Expected record</h3><JsonRecord data={selected.expected} /></section><section><h3>Actual record</h3><JsonRecord data={selected.actual} /></section></div>
        {!readOnly && <InvestigateLink primary payment={selected.payment_id} question={`Investigate the ${titleCase(selected.kind).toLowerCase()} reconciliation discrepancy${selected.payment_id ? ` for ${selected.payment_id}` : ''}`}>Investigate discrepancy</InvestigateLink>}
      </Drawer>}
    </>
  )
}

function Summary({ label, children }: { label: string; children: ReactNode }) {
  return <div><span>{label}</span><strong>{children}</strong></div>
}

export function PaymentReference({ id }: { id: string | null }) {
  return id ? <Link className="record-link mono" to={`/payments?payment=${encodeURIComponent(id)}`}>{id}</Link> : <span className="muted">—</span>
}
