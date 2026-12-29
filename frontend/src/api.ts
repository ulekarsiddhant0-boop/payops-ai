export type Role = 'analyst' | 'approver' | 'admin'
export type Merchant = 'meridian' | 'northstar'
export type Session = {
  role: Role
  merchant: Merchant
  actor: string
  access_mode?: 'local' | 'hosted_readonly' | 'hosted_interactive'
  read_only?: boolean
  workspace_id?: string
}
export type RecordData = Record<string, unknown>
export type Page<T> = { items: T[]; total: number; limit: number; offset: number }

export type Payment = {
  id: string
  merchant_id: Merchant
  order_id: string
  customer_id: string
  amount_minor: number
  currency: string
  status: string
  method: string
  gateway: string
  created_at: string
  updated_at: string
  ledger_ref: string | null
  refunded_minor: number
}

export type PaymentDetail = Payment & {
  attempts: RecordData[]
  events: RecordData[]
  refunds: RecordData[]
  provider_records: RecordData[]
  settlements: Settlement[]
  ledger: RecordData | RecordData[] | null
}

export type Settlement = {
  id: string
  batch_id: string
  payment_id: string
  amount_minor: number
  currency: string
  expected_amount_minor: number | null
  expected_currency: string | null
  status: string
  due_at: string
  settled_at: string | null
  created_at: string
}

export type Discrepancy = {
  id: string
  payment_id: string | null
  settlement_id: string | null
  kind: string
  severity: string
  impact_minor: number
  currency: string
  expected: unknown
  actual: unknown
  summary: string
}

export type ReconciliationFilters = {
  start?: string
  end?: string
  batch_id?: string
  payment_id?: string
}

export type Reconciliation = {
  id: string
  created_at: string
  scanned: number
  matched: number
  discrepancy_count: number
  impact_by_currency: Record<string, number>
  filters: ReconciliationFilters
  discrepancies?: Discrepancy[]
}

export type AgentEvidence = {
  id: string
  tool: string
  title?: string
  record_id: string | null
  data: unknown
}

export type AgentTool = {
  tool: string
  status: string
  duration_ms: number
  error: string | null
  attempt: number
  evidence_ids: string[]
  arguments?: RecordData
}

export type InvestigationDecision = {
  step: number
  action: string
  tool?: string | null
  purpose: string
  evidence_ids: string[]
  source: string
}

export type InvestigationHypothesis = {
  code: string
  status: string
  supporting_evidence_ids: string[]
  contradicting_evidence_ids: string[]
  missing_information: string[]
}

type InvestigationExecution = {
  elapsed_ms: number
  steps: number
  remaining_steps: number
  provider_calls: number
  remaining_provider_calls: number
  input_tokens: number | null
  output_tokens: number | null
  remaining_provider_tokens?: number | null
  model: string | null
  fallback: boolean
}

export type ProviderTrace = {
  stage: string
  provider: string
  status: string
  error?: string | null
  input_tokens?: number | null
  output_tokens?: number | null
}

export type Investigation = {
  id: string
  status: string
  question: string
  payment_id: string | null
  confidence: 'confirmed' | 'probable' | 'insufficient_evidence' | null
  summary: string | null
  findings: { code: string; status: string; statement: string; evidence_ids: string[] }[]
  evidence: AgentEvidence[]
  tools: AgentTool[]
  approval_id: string | null
  objective: string | null
  settlement_id?: string | null
  scope_date?: string | null
  provider: string
  provider_trace?: ProviderTrace[]
  decisions?: InvestigationDecision[]
  hypotheses?: InvestigationHypothesis[]
  termination_reason?: string | null
  clarification_question?: string | null
  missing_information?: string[]
  affected_transactions?: string[]
  financial_exposure?: { by_currency: Record<string, number>; evidence_ids: string[] } | null
  execution?: InvestigationExecution | null
  recommendations?: string[]
  created_at: string
  completed_at: string | null
}

export type Approval = {
  id: string
  investigation_id: string
  payment_id: string
  target_id: string
  action: string
  status: string
  reason: string
  risks: string[]
  preconditions: string[]
  impact_minor: number
  currency: string
  evidence_ids: string[]
  created_at: string
  expires_at: string
  decided_at: string | null
  executed_at: string | null
}

export type AuditEvent = {
  id: string
  event: string
  entity_type: string
  entity_id: string
  actor: string
  details: RecordData
  created_at: string
}

export type Anomaly = RecordData & {
  id: string
  kind: string
  severity: string
  merchant_id: Merchant
  summary: string
  observed: number
  baseline: number
  threshold: number
  unit?: string
  series: { date: string; value: number }[]
  detected_at: string
  payment_id?: string | null
}

export type SettingsResponse = RecordData & {
  anomaly_thresholds?: {
    signal: string
    label: string
    unit: 'percent' | 'count'
    min_change: number
    description?: string | null
  }[]
}

export type TrendPoint = { date: string; count: number; volume_minor: number; success_rate: number }

export type Overview = {
  total_volume_minor: number
  currency: string
  success_rate: number
  failed_payments: number
  pending_settlements: number
  pending_settlement_count: number
  discrepancy_count: number
  payments_count: number
  chart: TrendPoint[]
  methods: { method: string; count: number; volume_minor: number }[]
  recent_payments: Payment[]
  anomalies: Anomaly[]
  reconciliation: Reconciliation | null
  active_investigations: number
  agent_activity: Investigation[]
}

export type EvaluationRun = {
  id: string
  generated_at: string
  mode: string
  model: string | null
  scenario_count: number
  root_correct: number
  citation_correct: number
  task_complete: number
  policy_compliance: number
  unsupported_claims: number
  median_ms: number
  p95_ms: number
  token_consumption: number | null
  baseline_correct: number | null
  multisource_correct: number | null
}

export type SystemReport = {
  evaluation_runs: EvaluationRun[]
  database: { ready: boolean }
  ledger: { ready: boolean; mode: string; coverage: RecordData }
  recent_agent_failures: number | null
}

type RequestOptions = { method?: 'GET' | 'POST'; data?: unknown; signal?: AbortSignal }

export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
    public code: string,
    public requestId?: string,
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

export async function api<T>(path: string, options: RequestOptions = {}): Promise<T> {
  let response: Response
  try {
    response = await fetch(`/api${path}`, {
      method: options.method ?? 'GET',
      credentials: 'same-origin',
      headers: options.data !== undefined ? { 'Content-Type': 'application/json' } : undefined,
      body: options.data !== undefined ? JSON.stringify(options.data) : undefined,
      signal: options.signal,
    })
  } catch (error) {
    if (options.signal?.aborted) throw error
    throw new ApiError('The application API could not be reached. Check that the backend is running and retry.', 0, 'network')
  }
  const contentType = response.headers.get('content-type') ?? ''
  const payload = contentType.includes('json') ? await response.json() : undefined
  if (!response.ok || payload === undefined) {
    const error = payload?.error
    throw new ApiError(
      error?.message ?? (typeof payload?.detail === 'string' ? payload.detail : 'The API returned an unexpected response.'),
      response.status,
      error?.code ?? 'http_error',
      error?.request_id ?? response.headers.get('x-request-id') ?? undefined,
    )
  }
  return payload as T
}

export function post<T>(path: string, data?: unknown): Promise<T> {
  return api<T>(path, { method: 'POST', data })
}

export function queryString(values: Record<string, string | number | undefined>) {
  const parameters = new URLSearchParams()
  for (const [key, value] of Object.entries(values)) {
    if (value !== undefined && value !== '') parameters.set(key, String(value))
  }
  const result = parameters.toString()
  return result ? `?${result}` : ''
}

export function startSession(role: Role, merchant: Merchant) {
  return post<Session>('/session', { role, merchant })
}

export function resetDemoSession() {
  return post<Session>('/session/reset')
}

export async function getSession() {
  try {
    return await api<Session>('/session')
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 401) throw error
    return startSession('analyst', 'meridian')
  }
}

export type InvestigationRequest = { question: string; payment_id?: string; prior_id?: string }
export type InvestigationProgress = {
  status?: string
  id?: string
  stage?: string
  objective?: string
  tool?: string | AgentTool
  decision?: InvestigationDecision
  termination_reason?: string
}

export async function streamInvestigation(data: InvestigationRequest, onProgress: (event: InvestigationProgress) => void) {
  let response: Response
  try {
    response = await fetch('/api/investigations/stream', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { Accept: 'text/event-stream', 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    })
  } catch {
    throw new ApiError('The investigation service could not be reached. Check the API and retry.', 0, 'network')
  }
  if (!response.ok || !response.body) {
    const json = response.headers.get('content-type')?.includes('json') ? await response.json() : undefined
    throw new ApiError(
      json?.error?.message ?? 'The investigation could not be started.',
      response.status,
      json?.error?.code ?? 'investigation_start_failed',
      json?.error?.request_id ?? undefined,
    )
  }
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  let report: Investigation | undefined
  try {
    while (true) {
      const chunk = await reader.read()
      if (chunk.done) break
      buffer += chunk.value
      const frames = buffer.split(/\r?\n\r?\n/)
      buffer = frames.pop() ?? ''
      for (const frame of frames) {
        const lines = frame.split(/\r?\n/)
        const event = lines.find(line => line.startsWith('event:'))?.slice(6).trim()
        const content = lines.filter(line => line.startsWith('data:')).map(line => line.slice(5).trimStart()).join('\n')
        if (!event || !content) continue
        const payload = JSON.parse(content)
        if (event === 'progress') onProgress(payload)
        if (event === 'report') report = payload
        if (event === 'error') throw new ApiError(payload.message, response.status, payload.code, payload.request_id)
      }
    }
  } finally {
    reader.releaseLock()
  }
  if (!report) throw new ApiError('The stream ended before a report arrived. Refresh the investigation history to check for a completed run.', response.status, 'missing_report')
  return report
}
