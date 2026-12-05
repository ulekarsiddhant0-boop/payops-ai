import type { Merchant } from './api'

const numbers = new Intl.NumberFormat('en-IN')

export const merchantNames: Record<Merchant, string> = {
  meridian: 'Meridian Commerce',
  northstar: 'Northstar Retail',
}

export const roleNames = { analyst: 'Operations analyst', approver: 'Approver', admin: 'Administrator' }

export function titleCase(value: string): string {
  return value.replace(/[_-]+/g, ' ').replace(/\b\w/g, character => character.toUpperCase())
}

export function count(value: number): string {
  return numbers.format(value)
}

export function money(minor: number, currency = 'INR', compact = false): string {
  const formatter = new Intl.NumberFormat('en-IN', {
    style: 'currency',
    currency,
    notation: compact ? 'compact' : 'standard',
    maximumFractionDigits: compact ? 2 : undefined,
  })
  const digits = new Intl.NumberFormat('en-IN', { style: 'currency', currency }).resolvedOptions().maximumFractionDigits ?? 2
  return formatter.format(minor / 10 ** digits)
}

export function rate(value: number): string {
  return `${value.toFixed(1)}%`
}

export function dateTime(value: string | null | undefined): string {
  if (!value) return '—'
  const date = new Date(value)
  if (!Number.isFinite(date.getTime())) return value
  return new Intl.DateTimeFormat('en-GB', {
    day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: 'UTC',
  }).format(date)
}

export function dateLabel(value: string): string {
  const date = new Date(value)
  return Number.isFinite(date.getTime())
    ? new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', timeZone: 'UTC' }).format(date)
    : value
}

export function shortId(value: string): string {
  return value.length > 21 ? `${value.slice(0, 13)}…${value.slice(-5)}` : value
}

export function textField(value: unknown, fallback = '—'): string {
  return typeof value === 'string' && value ? value : fallback
}

export function numberField(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isFinite(value) ? value : undefined
}
