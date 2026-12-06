import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import type { Session } from './api'
import { SettingsPage } from './Operations'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('displays the name, minimum change, unit, and optional description for operational thresholds', async () => {
  const session: Session = { role: 'analyst', merchant: 'meridian', actor: 'local' }
  const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify({
    environment: 'synthetic',
    provider: 'simulated',
    provider_mode: 'simulated',
    provider_status: 'offline_ready',
    ledger_mode: 'simulated',
    merchant: 'meridian',
    merchants: { meridian: 'Meridian Commerce', northstar: 'Northstar Retail' },
    anomaly_thresholds: [
      { signal: 'failure_spike', label: 'Payment failure spike', unit: 'percent', min_change: 8 },
      { signal: 'refund_spike', label: 'Unusual refund frequency', unit: 'percent', min_change: 5 },
      { signal: 'settlement_delay', label: 'Settlement delay spike', unit: 'count', min_change: 1,
        description: 'Counts settlements past their expected arrival time.' },
      { signal: 'duplicate_spike', label: 'Duplicate webhook spike', unit: 'count', min_change: 1 },
      { signal: 'volume_spike', label: 'Unexpected payment volume', unit: 'count', min_change: 8 },
    ],
  }), { headers: { 'content-type': 'application/json' } }))
  vi.stubGlobal('fetch', fetch)
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(<QueryClientProvider client={queryClient}><MemoryRouter>
    <SettingsPage session={session} theme="dark" setTheme={vi.fn()} />
  </MemoryRouter></QueryClientProvider>)

  const panel = screen.getByRole('region', { name: 'Operational thresholds' })
  await within(panel).findByText('Payment failure spike', { selector: 'dt' })
  expect(within(panel).getAllByRole('term').map(term => term.textContent)).toEqual([
    'Payment failure spike', 'Unusual refund frequency', 'Settlement delay spike', 'Duplicate webhook spike', 'Unexpected payment volume',
  ])
  for (const [label, value] of [
    ['Payment failure spike', '8 percentage points'],
    ['Unusual refund frequency', '5 percentage points'],
    ['Settlement delay spike', '1 count'],
    ['Duplicate webhook spike', '1 count'],
    ['Unexpected payment volume', '8 counts'],
  ]) {
    const term = within(panel).getByText(label, { selector: 'dt' })
    expect(within(term.nextElementSibling as HTMLElement).getByText(value, { exact: true })).toBeVisible()
  }
  const settlement = within(panel).getByText('Settlement delay spike', { selector: 'dt' })
  expect(settlement.nextElementSibling).toHaveTextContent('Counts settlements past their expected arrival time.')
  expect(panel).not.toHaveTextContent('[object Object]')
  expect(fetch).toHaveBeenCalledWith('/api/settings', expect.objectContaining({ method: 'GET' }))
})
