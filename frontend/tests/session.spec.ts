import { expect, test } from '@playwright/test'

const alice = { id: 1, username: 'alice', email: 'alice@example.org', first_name: null, last_name: null }
const bob = { ...alice, id: 2, username: 'bob', email: 'bob@example.org' }
const summary = { id: '1', title: 'Alice itinerary', status: 'done', updated_at: null }
const archivedChat = {
  id: '1', messages: [{ id: 1, role: 'user', kind: 'chat', content: 'Alice private message' }],
  trip: { id: '1', constraints: { destination: 'Alice destination' }, results: {}, pause: null },
}

test.beforeEach(async ({ page }) => {
  await page.route('**/api/auth/me', route => route.fulfill({ json: alice }))
  await page.route('**/api/auth/config', route => route.fulfill({ json: { google_client_id: null } }))
  await page.route('**/api/auth/session', route => route.fulfill({ json: bob }))
})

test('expiry removes the previous trip and messages from the next account', async ({ page }) => {
  await page.route('**/api/trips', route => route.fulfill({ json: [summary] }))
  await page.route('**/api/chats/1', route => route.fulfill({ json: archivedChat }))
  await page.route('**/api/chats/1/messages', route => route.fulfill({ status: 401 }))
  await page.goto('/')
  await page.getByText(summary.title).click()
  await expect(page.getByText('Alice destination', { exact: true })).toBeVisible()
  await page.getByLabel('Message the agent').fill('My next question')
  await page.getByRole('button', { name: 'Send', exact: true }).click()
  await page.route('**/api/trips', route => route.fulfill({ json: [] }))
  await page.getByLabel('Username or email').fill('bob')
  await page.getByLabel('Password', { exact: true }).fill('test-only')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await expect(page.getByRole('navigation').getByText('Account')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Where to next?' })).toBeVisible()
  await expect(page.getByText('Alice private message')).toHaveCount(0)
  await expect(page.getByText('Alice destination', { exact: true })).toHaveCount(0)
})

test('an old chat-list response cannot replace the new account’s list', async ({ page }) => {
  const pending = Promise.withResolvers<void>()
  const started = Promise.withResolvers<void>()
  let oldSession = true
  await page.route('**/api/trips', async route => {
    if (oldSession) {
      started.resolve()
      await pending.promise
      await route.fulfill({ json: [summary] })
    } else {
      await route.fulfill({ json: [{ ...summary, id: '2', title: 'Bob itinerary' }] })
    }
  })
  await page.route('**/api/auth/logout', route => route.fulfill({ status: 204 }))
  await page.goto('/')
  await started.promise
  await page.getByRole('navigation').getByText('Account').click()
  await page.getByRole('button', { name: 'Sign out' }).click()
  oldSession = false
  await page.getByRole('navigation').getByText('Login').click()
  await page.getByLabel('Username or email').fill('bob')
  await page.getByLabel('Password', { exact: true }).fill('test-only')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await expect(page.getByText('Bob itinerary')).toBeVisible()
  const delivered = page.waitForResponse(async r => r.url().endsWith('/api/trips') && (await r.text()).includes(summary.title))
  pending.resolve()
  await delivered
  await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))))
  await expect(page.getByText('Bob itinerary')).toBeVisible()
  await expect(page.getByText(summary.title)).toHaveCount(0)
})

test('a failed logout stays on Account and can be retried', async ({ page }) => {
  await page.route('**/api/trips', route => route.fulfill({ json: [] }))
  let attempts = 0
  await page.route('**/api/auth/logout', route => route.fulfill({ status: ++attempts === 1 ? 503 : 204 }))
  await page.goto('/account')
  await page.getByRole('button', { name: 'Sign out' }).click()
  await expect(page.getByRole('alert')).toContainText(/sign out/i)
  await expect(page.getByRole('heading', { name: 'alice' })).toBeVisible()
  await page.getByRole('button', { name: 'Sign out' }).click()
  await expect(page.getByRole('navigation').getByText('Login')).toBeVisible()
  expect(attempts).toBe(2)
})

test('an idle tab clears private data at the server session deadline', async ({ page }) => {
  const now = new Date('2026-12-01T12:00:00Z')
  await page.clock.install({ time: now })
  await page.route('**/api/auth/me', route => route.fulfill({
    json: alice, headers: { Date: now.toUTCString(), 'X-Session-Expires': String(now.getTime() / 1000 + 60) },
  }))
  await page.route('**/api/trips', route => route.fulfill({ json: [summary] }))
  await page.goto('/')
  await expect(page.getByText(summary.title)).toBeVisible()
  await page.clock.fastForward(61_000)
  await expect(page.getByRole('heading', { name: 'Welcome back' })).toBeVisible()
  await expect(page.getByText(summary.title)).toHaveCount(0)
})
