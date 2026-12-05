import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'
import { mkdir } from 'node:fs/promises'
import { resolve } from 'node:path'

async function setRole(page: Page, role: 'admin' | 'approver' | 'analyst') {
  const names = { admin: 'Administrator', approver: 'Approver', analyst: 'Operations analyst' }
  await page.getByRole('button', { name: /demo access/i }).click()
  await page.getByLabel('Demo role').selectOption(role)
  await expect(page.getByRole('button', { name: /demo access/i })).toContainText(names[role])
}

async function capture(page: Page, file: string, fullPage = true) {
  const destination = process.env.PAYOPS_SCREENSHOT_DIR
  if (!destination) return
  const dismiss = page.getByRole('button', { name: 'Dismiss notification' })
  if (await page.getByRole('dialog').count() === 0 && await dismiss.isVisible()) await dismiss.click()
  await mkdir(destination, { recursive: true })
  await page.screenshot({ path: resolve(destination, `${file}.png`), animations: 'disabled', fullPage })
}

test('investigate a failed payment, reject its proposal and trace the decision', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Operations overview' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Payment trends' })).toBeVisible()
  await expect(page.getByText('Total payment volume')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Volume', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await page.getByRole('button', { name: 'Success rate', exact: true }).click()
  await expect(page.getByRole('button', { name: 'Success rate', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await page.getByRole('button', { name: 'Volume', exact: true }).click()
  await capture(page, 'overview')

  await page.getByRole('navigation').getByRole('link', { name: 'Payments', exact: true }).click()
  await page.getByLabel('Search payments').fill('PAY-1042')
  await page.getByRole('button', { name: 'PAY-1042', exact: true }).click()
  await expect(page.getByRole('dialog')).toContainText('Failed')
  await expect(page.getByRole('heading', { name: 'Webhook timeline' })).toBeVisible()
  await page.getByRole('dialog').getByRole('link', { name: 'Investigate with AI' }).click()
  await page.getByRole('button', { name: 'Start investigation' }).click()
  await expect(page.getByRole('heading', { name: 'Investigation report' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Retrieved evidence' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Tool execution' })).toBeVisible()
  await expect(page.getByRole('cell', { name: 'get_payment', exact: true })).toBeVisible()
  await expect(page.getByText(/gateway timeout/i).first()).toBeVisible()
  await capture(page, 'investigation')

  await page.getByRole('link', { name: 'Review proposed action' }).click()
  const proposalUrl = page.url()
  const flag = page.getByRole('dialog', { name: 'Flag Payment', exact: true })
  await expect(flag).toContainText('Pending')
  await expect(flag.getByRole('button', { name: 'Reject', exact: true })).toHaveCount(0)
  await page.getByRole('button', { name: 'Close details' }).click()
  await setRole(page, 'approver')
  await page.goto(proposalUrl)
  await flag.getByRole('button', { name: 'Reject', exact: true }).click()
  const reject = page.getByRole('dialog', { name: 'Reject proposal?' })
  await reject.getByRole('button', { name: 'Reject', exact: true }).click()
  await expect(reject).toBeHidden()
  await expect(flag).toContainText('Rejected')
  await flag.getByRole('link', { name: 'Audit events' }).click()
  await expect(page.getByRole('button', { name: 'Approval Rejected', exact: true })).toBeVisible()
})

test('inject a delayed settlement, reconcile it and execute the approved retry', async ({ page }) => {
  await page.goto('/simulation')
  await expect(page.getByRole('button', { name: 'Inject incident', exact: true })).toBeDisabled()
  await setRole(page, 'admin')
  await page.getByLabel('Scenario').selectOption('delayed_settlement')
  await page.getByRole('button', { name: 'Inject incident', exact: true }).click()
  const paymentLink = page.locator('a[href^="/payments?payment="]').first()
  await expect(paymentLink).toBeVisible()
  const payment = await paymentLink.innerText()
  await expect(page.getByText('Incident generated')).toBeVisible()

  await page.getByRole('navigation').getByRole('link', { name: 'Reconciliation', exact: true }).click()
  await page.getByLabel('Payment ID', { exact: true }).fill(payment)
  await page.getByRole('button', { name: 'Start run' }).click()
  await expect(page.getByText('Reconciliation completed', { exact: true })).toBeVisible()
  const delayed = page.getByRole('row').filter({ has: page.getByRole('link', { name: payment, exact: true }) })
    .getByRole('button', { name: 'Delayed Settlement', exact: true })
  await expect(delayed).toBeVisible()
  await capture(page, 'reconciliation')
  await delayed.click()
  await expect(page.getByRole('heading', { name: 'Expected record' })).toBeVisible()
  await page.getByRole('link', { name: 'Investigate discrepancy' }).click()
  await page.getByRole('button', { name: 'Start investigation' }).click()
  await page.getByRole('link', { name: 'Review proposed action' }).click()
  const proposalUrl = page.url()
  const retry = page.getByRole('dialog', { name: 'Retry Settlement', exact: true })
  await expect(retry).toContainText('Pending')
  await retry.getByRole('button', { name: 'Close details' }).click()
  await setRole(page, 'approver')
  await page.goto(proposalUrl)
  await expect(retry).toContainText('Pending')
  await capture(page, 'approval')
  await retry.getByRole('button', { name: 'Approve', exact: true }).click()
  await page.getByRole('dialog', { name: 'Approve proposal?' }).getByRole('button', { name: 'Approve', exact: true }).click()
  await retry.getByRole('button', { name: 'Execute approved action' }).click()
  const execute = page.getByRole('dialog', { name: 'Execute proposal?' })
  await execute.getByRole('button', { name: 'Execute action' }).click()
  await expect(execute).toBeHidden()
  await expect(retry).toContainText('Executed')
  await retry.getByRole('link', { name: 'Audit events' }).click()
  await expect(page.getByRole('button', { name: 'Approval Executed', exact: true })).toBeVisible()
  await page.getByRole('navigation').getByRole('link', { name: 'Reconciliation', exact: true }).click()
  await page.getByLabel('Payment ID', { exact: true }).fill(payment)
  await page.getByRole('button', { name: 'Start run' }).click()
  await expect(page.getByText('No discrepancies in this run')).toBeVisible()
})

test('keep another merchant from opening a direct investigation link', async ({ page }) => {
  await page.goto('/investigations?payment=PAY-1042&question=Why%20did%20PAY-1042%20fail%3F')
  await page.getByRole('button', { name: 'Start investigation' }).click()
  await expect(page.getByRole('heading', { name: 'Investigation report' })).toBeVisible()
  const reportUrl = page.url()
  await page.getByRole('button', { name: /demo access/i }).click()
  await page.getByLabel('Demo merchant').selectOption('northstar')
  await expect(page.getByRole('complementary', { name: 'Sidebar' }).getByText('Northstar Retail', { exact: true })).toBeVisible()
  await page.goto(reportUrl)
  await expect(page.getByRole('alert')).toContainText(/not found/i)
  await expect(page.getByRole('heading', { name: 'Investigation report' })).toHaveCount(0)
})

test('investigate the seeded failure spike using anomaly evidence', async ({ page }) => {
  await page.goto('/anomalies')
  const spike = page.getByRole('region', { name: 'Failure Spike', exact: true })
  await expect(spike.getByText('Baseline', { exact: true })).toBeVisible()
  await expect(spike.getByText('Threshold', { exact: true })).toBeVisible()
  await spike.getByRole('link', { name: 'Investigate anomaly' }).click()
  await page.getByRole('button', { name: 'Start investigation' }).click()
  await expect(page.getByRole('heading', { name: 'Investigation report' })).toBeVisible()
  await expect(page.getByRole('cell', { name: 'identify_anomaly', exact: true })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Findings', exact: true })
    .getByText('Failure Spike', { exact: true })).toBeVisible()
})

test('recover from a dashboard API failure', async ({ page }) => {
  await page.route('**/api/overview', async route => {
    await route.fulfill({
      status: 503,
      json: { error: { code: 'temporarily_unavailable', message: 'Overview API is unavailable.', request_id: 'test-request' } },
    })
  }, { times: 1 })
  await page.goto('/')
  await expect(page.getByRole('alert')).toContainText('Overview API is unavailable.')
  await page.getByRole('button', { name: 'Retry' }).click()
  await expect(page.getByRole('heading', { name: 'Payment trends' })).toBeVisible()
})

test('navigate the mobile drawer and persist the light theme', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await page.getByRole('button', { name: 'Open navigation' }).click()
  await page.getByRole('navigation').getByRole('link', { name: 'Settings' }).click()
  await expect(page.getByRole('heading', { name: 'Settings', exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Light', exact: true }).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
  await page.reload()
  await expect(page.getByRole('button', { name: 'Light', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Payment trends' })).toBeVisible()
  await capture(page, 'mobile-light', false)
})
