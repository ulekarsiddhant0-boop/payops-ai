import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import type { Investigation, InvestigationDecision } from './api'
import { EvidencePanel, ExecutionDetails, Hypotheses, InvestigationDecisions, InvestigationOutcome, LiveInvestigationTrace, ledgerProvenance } from './InvestigationTrace'

afterEach(cleanup)

const gatewayDecision: InvestigationDecision = {
  step: 3,
  action: 'execute_tool',
  tool: 'get_gateway_health',
  purpose: 'Check whether the recorded timeout affected other payments.',
  evidence_ids: ['E-01', 'E-02'],
  source: 'simulated',
}

const report: Investigation = {
  id: 'INV-1', status: 'completed', question: 'Why is settlement delayed?', payment_id: 'PAY-1043',
  confidence: 'insufficient_evidence', summary: 'The recorded evidence is incomplete.',
  findings: [], evidence: [], tools: [], approval_id: null, objective: 'settlement_investigation', provider: 'openai',
  created_at: '2026-06-01T10:00:00Z', completed_at: '2026-06-01T10:00:01Z',
}

it('shows the objective and evidence behind each live decision', () => {
  render(<LiveInvestigationTrace steps={[
    { stage: 'started', objective: 'general_investigation' },
    { stage: 'decision', objective: 'payment_investigation', decision: gatewayDecision },
    { stage: 'tool_completed', tool: { tool: 'get_gateway_health', status: 'ok', duration_ms: 7, error: null, attempt: 1, evidence_ids: ['E-03'] } },
  ]} />)
  const live = within(screen.getByRole('status'))
  expect(live.getByText('Objective · Payment Investigation')).toBeVisible()
  expect(live.getByText(gatewayDecision.purpose)).toBeVisible()
  expect(live.getByText('Used evidence E-01, E-02')).toBeVisible()
  expect(live.getByText('7 ms · E-03')).toBeVisible()
})

it('opens a decision citation and preserves verified ledger provenance', () => {
  render(<>
    <InvestigationDecisions decisions={[gatewayDecision]} />
    <EvidencePanel evidence={[{
      id: 'E-02', tool: 'get_ledger_transaction', title: 'Ledger observations', record_id: 'PAY-1043',
      data: { rows: [{ source: 'ledger_engine', provenance: 'actual_upstream' }] },
    }]} />
  </>)
  const source = screen.getByText('Verified upstream Go ledger').closest('details')
  expect(source).not.toHaveAttribute('open')
  fireEvent.click(screen.getByRole('link', { name: 'E-02' }))
  expect(source).toHaveAttribute('open')
  expect(ledgerProvenance({ source: 'ledger_engine', provenance: 'cached_upstream', availability: 'verified' })?.label).toBe('Cached upstream reference')
  expect(ledgerProvenance({ source: 'ledger_engine', provenance: 'upstream_unavailable', availability: 'unlinked' })?.label).toBe('Awaiting upstream link')
  expect(ledgerProvenance({ source: 'ledger_engine', availability: 'unavailable' })?.label).toBe('Upstream ledger unavailable')
  expect(ledgerProvenance({ source: 'simulation' })?.label).toBe('Synthetic ledger fixture')
})

it('reports fallback and measured usage independently of the configured provider', () => {
  render(<ExecutionDetails report={{
    ...report, execution: { elapsed_ms: 42, steps: 3, remaining_steps: 9, provider_calls: 2, remaining_provider_calls: 2,
      input_tokens: 900, output_tokens: 0, model: 'test-model', fallback: true },
  }} />)
  expect(screen.getByText('Fallback used')).toBeVisible()
  expect(screen.getByText('42 ms')).toBeVisible()
  expect(screen.getByText('900')).toBeVisible()
  expect(screen.getByText('test-model')).toBeVisible()
  expect(screen.getByText('Output tokens').nextElementSibling).toHaveTextContent('0')
})

it('distinguishes contradictory evidence and explains a limited conclusion', () => {
  render(<>
    <Hypotheses hypotheses={[{
      code: 'ledger_mismatch', status: 'contradicted', supporting_evidence_ids: [],
      contradicting_evidence_ids: ['E-05'], missing_information: ['Missing settlement record'],
    }]} />
    <InvestigationOutcome report={{ ...report, termination_reason: 'insufficient_evidence', missing_information: ['Provider attempt outcome'] }} />
  </>)
  expect(screen.getByText('Contradicted')).toBeVisible()
  expect(screen.getByText('Contradicting evidence')).toBeVisible()
  expect(screen.getByRole('link', { name: 'E-05' })).toHaveAttribute('href', '#evidence-E-05')
  expect(screen.getByText('Evidence was insufficient')).toBeVisible()
  expect(screen.getByText('Provider attempt outcome')).toBeVisible()
})
