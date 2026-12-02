import { expect, test } from '@playwright/test'

const alice = { id: 1, username: 'alice', email: 'alice@example.org', first_name: null, last_name: null }
const trip = { id: '1', pause: null, constraints: { destination: 'Austin' }, results: {}, message: null }
const says = Array.from({ length: 10 }, (_, i) => `Decision ${i + 1}: comparing the airports and fares near Austin for these dates.`)
// The saved chat after the plan: a long conversation before it, then the summary and more
const messages = [
  ...Array.from({ length: 12 }, (_, i) => ({ id: i + 1, role: i % 2 ? 'assistant' : 'user', kind: 'chat', created_at: null,
    content: `Earlier message ${i + 1}. A long enough line that the conversation fills more than the panel can show at once.` })),
  { id: 20, role: 'user', kind: 'plan', content: 'Plan this trip', created_at: null },
  { id: 21, role: 'assistant', kind: 'chat', content: 'Here is your Austin plan summary.', created_at: null },
  ...Array.from({ length: 8 }, (_, i) => ({ id: 30 + i, role: i % 2 ? 'assistant' : 'user', kind: 'chat', created_at: null,
    content: `Later message ${i + 1}. Enough of these that the bottom of the chat is far below the boarding pass.` })),
]

test.beforeEach(async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 640 })
  await page.route('**/api/auth/me', route => route.fulfill({ json: alice }))
  await page.route('**/api/auth/config', route => route.fulfill({ json: { google_client_id: null } }))
  await page.route('**/api/chats/1', route => route.fulfill({ json: { id: '1', title: 'Austin', messages, trip } }))
  await page.route(/\/api\/trips(\?.*)?$/, route => route.request().method() === 'GET'
    ? route.fulfill({ json: [] })
    : route.fulfill({ contentType: 'application/x-ndjson', body: [
      { seq: 1, type: 'stage', node: 'flight_trends', status: 'started' }, { node: 'flight_trends' },
      ...says.map((text, i) => ({ seq: i + 2, type: 'say', text })), { trip },
    ].map((line) => JSON.stringify(line)).join('\n') + '\n' }))
})

test('the agent’s comments stay in view, and a finished plan opens on its top', async ({ page }) => {
  test.setTimeout(30_000)
  await page.goto('/')
  await page.getByLabel('Describe your trip').fill('Chicago to Austin')
  await page.getByRole('button', { name: 'Plan trip' }).click()
  await page.getByRole('button', { name: '2× speed' }).click()

  // Each comment comes into view as it's said, the last one included
  await expect(page.getByText(says[4])).toBeInViewport({ timeout: 10_000 })
  await expect(page.getByText(says[9])).toBeInViewport({ timeout: 15_000 })

  // The results open at the boarding pass, not at the bottom with the summary
  await expect(page.getByText('Here is your Austin plan summary.')).toBeAttached({ timeout: 10_000 })
  await page.waitForTimeout(1200) // let the scroll settle
  await expect(page.getByText('Boarding pass', { exact: false }).first()).toBeInViewport()
  await expect(page.getByText('Earlier message 1.', { exact: false })).not.toBeInViewport()
  await expect(page.getByText('Later message 8.', { exact: false })).not.toBeInViewport()
})
