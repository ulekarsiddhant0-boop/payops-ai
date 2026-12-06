import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import { App } from './App'
import type { Overview, Session } from './api'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('keeps role switching and financial mutation controls out of hosted review mode', async () => {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const session: Session = { role: 'analyst', merchant: 'meridian', actor: 'public', access_mode: 'hosted_readonly', read_only: true }
  const fetch = vi.fn().mockImplementation(async (path: string) => ({
    ok: true, headers: new Headers({ 'content-type': 'application/json' }),
    json: async () => path === '/api/session' ? session : [],
  }))
  vi.stubGlobal('fetch', fetch)
  render(<QueryClientProvider client={queryClient}><MemoryRouter initialEntries={['/simulation']}><App /></MemoryRouter></QueryClientProvider>)

  expect(screen.getByRole('status', { name: 'Connecting to workspace' })).toBeVisible()
  expect(screen.queryByRole('button', { name: /demo access/i })).not.toBeInTheDocument()
  expect(await screen.findByText('Read-only demo', { exact: true })).toBeVisible()
  expect(screen.getByText('Read-only workspace', { exact: true })).toBeVisible()
  expect(screen.queryByRole('button', { name: /demo access/i })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Inject incident' })).not.toBeInTheDocument()
  const navigation = within(screen.getByRole('navigation', { name: 'Main navigation' }))
  fireEvent.click(navigation.getByRole('link', { name: 'Investigations' }))
  expect(await screen.findByText('No investigations yet')).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Start investigation' })).not.toBeInTheDocument()
  fireEvent.click(navigation.getByRole('link', { name: 'Reconciliation' }))
  expect(await screen.findByText('No reconciliation runs')).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Start run' })).not.toBeInTheDocument()
  expect(fetch.mock.calls.every(([, request]) => request.method === 'GET')).toBe(true)
})

it('opens an interactive workspace, offers only public roles and clears cached activity on restart', async () => {
  if (typeof HTMLDialogElement.prototype.showModal !== 'function') {
    Object.defineProperty(HTMLDialogElement.prototype, 'showModal', {
      configurable: true,
      value(this: HTMLDialogElement) { this.open = true },
    })
  }
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  let session: Session | undefined
  const overview: Overview = {
    total_volume_minor: 0, currency: 'INR', success_rate: 0, failed_payments: 0, pending_settlements: 0,
    pending_settlement_count: 0, discrepancy_count: 0, payments_count: 0, chart: [], methods: [], recent_payments: [],
    anomalies: [], reconciliation: null, active_investigations: 0, agent_activity: [],
  }
  const fetch = vi.fn(async (path: string, request: RequestInit) => {
    if (path === '/api/session' && request.method === 'GET') {
      return session ? Response.json(session) : Response.json({}, { status: 401 })
    }
    if (path === '/api/session' && request.method === 'POST') {
      const { role, merchant } = JSON.parse(String(request.body)) as Pick<Session, 'role' | 'merchant'>
      session = { role, merchant, actor: 'demo', access_mode: 'hosted_interactive', workspace_id: 'original' }
      return Response.json(session)
    }
    if (path === '/api/session/reset' && request.method === 'POST') {
      session = { ...session!, role: 'analyst', workspace_id: 'fresh' }
      return Response.json(session)
    }
    if (path === '/api/overview') return Response.json(overview)
    if (path === '/api/audit') return Response.json(session?.workspace_id === 'original' ? [{
      id: 'event-1', event: 'approval_executed', entity_type: 'approval', entity_id: 'approval-1',
      actor: 'demo-approver', details: {}, created_at: '2026-01-01T00:00:00Z',
    }] : [])
    return Response.json([], { status: 404 })
  })
  vi.stubGlobal('fetch', fetch)
  render(<QueryClientProvider client={queryClient}><MemoryRouter initialEntries={['/audit']}><App /></MemoryRouter></QueryClientProvider>)

  expect(await screen.findByText('Interactive Demo', { exact: true })).toBeVisible()
  expect(await screen.findByRole('button', { name: 'Approval Executed' })).toBeVisible()
  fireEvent.click(screen.getByRole('button', { name: 'Operations analyst demo access' }))
  const role = screen.getByRole('combobox', { name: 'Demo role' })
  expect(within(role).getAllByRole('option').map(option => option.textContent)).toEqual(['Operations analyst', 'Approver'])
  expect(screen.queryByLabelText('Demo merchant')).toBeNull()
  fireEvent.change(role, { target: { value: 'approver' } })
  const access = await screen.findByRole('button', { name: 'Approver demo access' })
  await waitFor(() => expect(access).toHaveAttribute('aria-expanded', 'false'))
  fireEvent.click(access)
  fireEvent.click(await screen.findByRole('button', { name: 'Restart demo' }))
  const confirmation = screen.getByRole('dialog', { name: 'Restart the interactive demo?' })
  fireEvent.click(within(confirmation).getByRole('button', { name: 'Restart demo' }))

  expect(await screen.findByRole('heading', { name: 'Try the PAY-1043 settlement retry' })).toBeVisible()
  expect(screen.getByRole('button', { name: 'Operations analyst demo access' })).toBeVisible()
  const navigation = within(screen.getByRole('navigation', { name: 'Main navigation' }))
  fireEvent.click(navigation.getByRole('link', { name: 'Audit log' }))
  expect(await screen.findByText('No matching audit events')).toBeVisible()
  expect(screen.queryByRole('button', { name: 'Approval Executed' })).toBeNull()
})
