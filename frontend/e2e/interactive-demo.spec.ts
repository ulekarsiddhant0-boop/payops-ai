import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

test.skip(process.env.PAYOPS_E2E_ACCESS_MODE !== 'hosted_interactive', 'Requires an interactive demo deployment at PAYOPS_BASE_URL.')

async function reconcileDemoPayment(page: Page) {
  await page.getByRole('navigation').getByRole('link', { name: 'Reconciliation', exact: true }).click()
  await page.getByLabel('Payment ID', { exact: true }).fill('PAY-1043')
  await page.getByRole('button', { name: 'Start run' }).click()
  await expect(page).toHaveURL(/\/reconciliation\?run=/)
}

test('a new reviewer can resolve PAY-1043 in an isolated synthetic workspace', async ({ page, browser, baseURL, ignoreHTTPSErrors }) => {
  test.setTimeout(150_000)

  const home = await page.goto('/', { timeout: 90_000 })
  expect(home?.ok()).toBe(true)
  await expect(page.getByText('Interactive Demo', { exact: true })).toBeVisible({ timeout: 30_000 })
  await expect(page.getByRole('heading', { name: 'Operations overview' })).toBeVisible()
  const guide = page.getByRole('region', { name: 'Try the PAY-1043 settlement retry' })
  await expect(guide).toContainText('synthetic financial data, a simulated investigation provider and ledger evidence from fixtures')
  const health = await page.request.get('/health')
  expect(health.ok()).toBe(true)
  expect(await health.json()).toMatchObject({ status: 'ok' })
  expect((await page.request.get('/ready')).ok()).toBe(true)

  const navigation = page.getByRole('navigation')
  await navigation.getByRole('link', { name: 'Payments', exact: true }).click()
  await page.getByLabel('Search payments').fill('PAY-1043')
  await expect(page.getByRole('button', { name: 'PAY-1043', exact: true })).toBeVisible()
  await navigation.getByRole('link', { name: 'Settlements', exact: true }).click()
  await expect(page.getByRole('table')).toBeVisible()

  await reconcileDemoPayment(page)
  await page.getByRole('button', { name: 'Delayed Settlement', exact: true }).click()
  await page.getByRole('link', { name: 'Investigate discrepancy' }).click()
  await page.getByRole('button', { name: 'Start investigation' }).click()
  await expect(page.getByRole('region', { name: 'Decision timeline' })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Retrieved evidence' })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Hypotheses' })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Investigation report' })).toContainText('Simulated')
  await page.getByRole('link', { name: 'Review proposed action' }).click()
  const proposalUrl = page.url()
  const proposal = page.getByRole('dialog', { name: 'Retry Settlement', exact: true })
  await expect(proposal).toContainText('Pending')
  await expect(proposal.getByRole('button', { name: 'Approve', exact: true })).toHaveCount(0)
  await proposal.getByRole('button', { name: 'Close details' }).click()

  await page.getByRole('button', { name: 'Operations analyst demo access' }).click()
  const role = page.getByRole('combobox', { name: 'Demo role' })
  await expect(role.getByRole('option')).toHaveText(['Operations analyst', 'Approver'])
  await expect(page.getByLabel('Demo merchant')).toHaveCount(0)
  await role.selectOption('approver')
  await expect(page.getByRole('button', { name: 'Approver demo access' })).toHaveAttribute('aria-expanded', 'false')
  await page.getByRole('button', { name: 'Retry Settlement', exact: true }).click()
  await proposal.getByRole('button', { name: 'Approve', exact: true }).click()
  await page.getByRole('dialog', { name: 'Approve proposal?' }).getByRole('button', { name: 'Approve', exact: true }).click()
  await proposal.getByRole('button', { name: 'Execute approved action' }).click()
  await page.getByRole('dialog', { name: 'Execute proposal?' }).getByRole('button', { name: 'Execute action' }).click()
  await expect(proposal).toContainText('Executed')
  await proposal.getByRole('link', { name: 'Audit events' }).click()
  await expect(page.getByRole('button', { name: 'Approval Executed', exact: true })).toBeVisible()
  await reconcileDemoPayment(page)
  await expect(page.getByText('No discrepancies in this run')).toBeVisible()
  await navigation.getByRole('link', { name: 'Evaluation & health' }).click()
  await expect(page.getByRole('region', { name: 'Evaluation run history' })).toBeVisible()

  const independent = await browser.newContext({ baseURL, ignoreHTTPSErrors })
  try {
    const visitor = await independent.newPage()
    await visitor.goto(proposalUrl)
    await expect(visitor.getByRole('alert')).toContainText(/not found/i)
    await visitor.getByRole('button', { name: 'Close details' }).click()
    await reconcileDemoPayment(visitor)
    await expect(visitor.getByRole('button', { name: 'Delayed Settlement', exact: true })).toBeVisible()
  } finally {
    await independent.close()
  }

  await page.getByRole('button', { name: 'Approver demo access' }).click()
  await page.getByRole('button', { name: 'Restart demo' }).click()
  await page.getByRole('dialog', { name: 'Restart the interactive demo?' }).getByRole('button', { name: 'Restart demo' }).click()
  await expect(page.getByRole('button', { name: 'Operations analyst demo access' })).toBeVisible()
  await expect(guide).toBeVisible()
  await reconcileDemoPayment(page)
  await expect(page.getByRole('button', { name: 'Delayed Settlement', exact: true })).toBeVisible()
})
