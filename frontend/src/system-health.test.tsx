import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import type { SystemReport } from './api'
import { SystemHealthPage } from './SystemHealth'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('shows measured run comparisons and keeps offline and hosted results distinct', async () => {
  const data: SystemReport = {
    evaluation_runs: [
      { id: 'fixture-offline', generated_at: '2026-06-01T10:00:00Z', mode: 'offline_simulated', model: null,
        scenario_count: 12, root_correct: 9, citation_correct: 12, task_complete: 11, policy_compliance: 11,
        unsupported_claims: 2, median_ms: 24, p95_ms: 45, token_consumption: null,
        baseline_correct: 4, multisource_correct: 7 },
      { id: 'fixture-hosted', generated_at: '2026-05-30T10:00:00Z', mode: 'hosted', model: 'test-provider-model',
        scenario_count: 5, root_correct: 3, citation_correct: 4, task_complete: 4, policy_compliance: 5,
        unsupported_claims: 1, median_ms: 140, p95_ms: 205, token_consumption: 413,
        baseline_correct: null, multisource_correct: null },
    ],
    database: { ready: false },
    ledger: { ready: false, mode: 'ledger_engine', coverage: { linked_upstream: 16, synthetic_count: 25, pending_count: 2 } },
    recent_agent_failures: null,
  }
  const fetch = vi.fn().mockResolvedValue({
    ok: true, headers: new Headers({ 'content-type': 'application/json' }), json: async () => data,
  })
  vi.stubGlobal('fetch', fetch)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  await act(async () => {
    render(<QueryClientProvider client={queryClient}><MemoryRouter><SystemHealthPage /></MemoryRouter></QueryClientProvider>)
  })

  const evaluations = await screen.findByRole('region', { name: 'Evaluation run history' })
  expect(within(evaluations).getByText('Offline Simulated')).toBeVisible()
  expect(within(evaluations).getByText('Hosted')).toBeVisible()
  expect(screen.getByRole('meter', { name: 'Investigation workflow' })).toHaveAttribute('aria-valuenow', '9')
  expect(screen.getByRole('meter', { name: 'Multi-source rules baseline' })).toHaveAttribute('aria-valuenow', '7')
  expect(screen.getByText('Not measured')).toBeVisible()
  expect(within(screen.getByRole('region', { name: 'Ledger service' })).getByText('Unavailable')).toBeVisible()
  expect(within(screen.getByRole('region', { name: 'Recent agent failures' })).getByText('Unavailable')).toBeVisible()
  expect(screen.getByText('Linked upstream records').nextElementSibling).toHaveTextContent('16')

  fireEvent.click(within(evaluations).getByRole('button', { name: 'View evaluation fixture-hosted' }))
  expect(screen.getByRole('meter', { name: 'Investigation workflow' })).toHaveAttribute('aria-valuenow', '3')
  expect(screen.queryByRole('meter', { name: 'Multi-source rules baseline' })).not.toBeInTheDocument()
  expect(screen.getByText('413')).toBeVisible()
  expect(fetch).toHaveBeenCalledWith('/api/system', expect.objectContaining({ method: 'GET' }))
})
