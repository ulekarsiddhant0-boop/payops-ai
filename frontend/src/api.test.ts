import { afterEach, expect, it, vi } from 'vitest'
import { ApiError, api, getSession, queryString, streamInvestigation } from './api'

afterEach(() => vi.unstubAllGlobals())

it('encodes URL state and skips unset or empty filters', () => {
  expect(queryString({ q: 'PAY / 42', page: 2, status: '', method: undefined })).toBe('?q=PAY+%2F+42&page=2')
})

it('creates the analyst demo session only after receiving 401', async () => {
  const identity = { role: 'analyst', merchant: 'meridian', actor: 'demo-analyst' }
  const fetch = vi.fn()
    .mockResolvedValueOnce(Response.json({ error: { message: 'Sign in' } }, { status: 401 }))
    .mockResolvedValueOnce(Response.json(identity))
  vi.stubGlobal('fetch', fetch)
  await expect(getSession()).resolves.toEqual(identity)
  expect(fetch).toHaveBeenNthCalledWith(2, '/api/session', expect.objectContaining({
    credentials: 'same-origin',
    method: 'POST',
    body: JSON.stringify({ role: 'analyst', merchant: 'meridian' }),
  }))
})

it('preserves structured API errors for accessible retry and support', async () => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json({
    error: { message: 'Payment not found', code: 'not_found', request_id: 'request-123' },
  }, { status: 404 })))
  await expect(api('/payments/obscured')).rejects.toMatchObject({
    name: 'ApiError', message: 'Payment not found', status: 404, code: 'not_found', requestId: 'request-123',
  })
})

it('reports network errors without presenting a fabricated API response', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('network')))
  await expect(api('/overview')).rejects.toBeInstanceOf(ApiError)
})

it('reads progress and report frames across arbitrary stream chunks', async () => {
  const progress = vi.fn()
  const encoder = new TextEncoder()
  const stream = new ReadableStream({
    start(controller) {
      controller.enqueue(encoder.encode('event: progress\ndata: {"status":"run'))
      controller.enqueue(encoder.encode('ning"}\r\n\r\n: wait\n\nevent: report\ndata: {"id":"run-1"}\n'))
      controller.enqueue(encoder.encode('\n'))
      controller.close()
    },
  })
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(stream)))
  await expect(streamInvestigation({ question: 'Investigate PAY-1042' }, progress)).resolves.toMatchObject({ id: 'run-1' })
  expect(progress).toHaveBeenCalledWith({ status: 'running' })
})

it('handles terminal streaming errors and interrupted runs', async () => {
  vi.stubGlobal('fetch', vi.fn()
    .mockResolvedValueOnce(new Response('event: error\ndata: {"code":"tool_failed","message":"Tool failed"}\n\n'))
    .mockResolvedValueOnce(new Response('event: progress\ndata: {"status":"running"}\n\n')))
  await expect(streamInvestigation({ question: 'Investigate PAY-1042' }, vi.fn())).rejects.toMatchObject({ code: 'tool_failed' })
  await expect(streamInvestigation({ question: 'Investigate PAY-1042' }, vi.fn())).rejects.toMatchObject({ code: 'missing_report' })
})
