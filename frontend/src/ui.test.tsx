import { render, screen, fireEvent, cleanup } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from './api'
import { dateTime, money, rate } from './format'
import { ErrorState, Pagination, Status } from './ui'

afterEach(cleanup)

describe('payment presentation', () => {
  it('formats currency using its minor-unit exponent', () => {
    expect(money(123456)).toBe('₹1,234.56')
    expect(money(123456, 'JPY')).toBe('JP¥1,23,456')
    expect(money(-1250, 'USD').replace(/\s/g, '')).toBe('-$12.50')
  })

  it('formats dates consistently in UTC and handles absent timestamps', () => {
    expect(dateTime('2026-05-01T11:00:00+05:30')).toContain('05:30')
    expect(dateTime(null)).toBe('—')
    expect(rate(97.54)).toBe('97.5%')
  })

  it('gives statuses a text label as well as a visual tone', () => {
    render(<Status value="partially_refunded" />)
    expect(screen.getByText('Partially Refunded')).toHaveClass('status', 'info')
  })
})

describe('operation controls', () => {
  it('prevents pagination past the first and last page', () => {
    const setPage = vi.fn()
    const view = render(<Pagination page={1} limit={15} total={16} setPage={setPage} />)
    expect(screen.getByRole('button', { name: 'Previous page' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Next page' }))
    expect(setPage).toHaveBeenCalledWith(2)
    view.rerender(<Pagination page={2} limit={15} total={16} setPage={setPage} />)
    expect(screen.getByText('16–16 of 16')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Next page' })).toBeDisabled()
  })

  it('exposes a retry and the backend correlation ID for an error', () => {
    const retry = vi.fn()
    render(<ErrorState error={new ApiError('Try again shortly.', 503, 'unavailable', 'request-123')} retry={retry} />)
    expect(screen.getByRole('alert')).toHaveTextContent('request-123')
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(retry).toHaveBeenCalledOnce()
  })
})
