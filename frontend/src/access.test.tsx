import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import { App } from './App'
import type { Session } from './api'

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
