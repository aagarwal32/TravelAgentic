import { expect, test, type Page } from '@playwright/test'

// Question cards: an optional choice can be cleared, and Stop planning goes back to the
// chat. The chat list's delete asks in place. (Map requests are blocked: no Mapbox token used.)
const alice = { id: 1, username: 'alice', email: 'alice@example.org', first_name: null, last_name: null }
const optional = { id: '1', can_go_back: true, constraints: { origin: 'Chicago', destination: 'Austin' }, results: {}, message: null,
  pause: { type: 'optional_cards', cards: [{ field: 'max_connections', text: 'Most layovers you\'re okay with?', input: 'choice',
    options: [{ value: 0, label: 'Nonstop only' }, { value: 1, label: 'Up to 1 stop' }] }] } }
const request = { id: 7, role: 'user', content: 'Fly from Chicago to Austin', kind: 'plan', created_at: null }
const list = [{ id: '1', title: 'Austin', destination: null, status: 'asking', updated_at: null }]

async function stub(page: Page) {
  await page.route(/mapbox\.com/, (route) => route.abort())
  await page.route('**/api/auth/me', (route) => route.fulfill({ json: alice }))
  await page.route('**/api/auth/config', (route) => route.fulfill({ json: { google_client_id: null } }))
  await page.route('**/api/trips', (route) => route.fulfill({ json: list }))
  await page.route('**/api/chats/1', (route) => route.fulfill({ json: { id: '1', title: 'Austin', messages: [request], trip: optional } }))
}

test('an optional choice can be cleared by clicking it again', async ({ page }) => {
  await stub(page)
  await page.goto('/')
  await page.getByText('Austin', { exact: true }).first().click()
  const nonstop = page.getByRole('button', { name: 'Nonstop only' })
  await nonstop.click()
  await expect(nonstop).toHaveAttribute('aria-pressed', 'true')
  await expect(page.getByRole('button', { name: 'Plan my trip', exact: true })).toBeVisible()
  await nonstop.click()
  await expect(nonstop).toHaveAttribute('aria-pressed', 'false')
  await expect(page.getByRole('button', { name: 'Skip and plan my trip' })).toBeVisible()
})

test('Stop planning leaves the questions for the chat', async ({ page }) => {
  await stub(page)
  let stops = 0
  await page.route('**/api/chats/1/plan/stop', (route) => {
    stops++
    return route.fulfill({ json: { id: '1', title: 'Austin', messages: [{ ...request, stopped: true }], trip: null } })
  })
  await page.goto('/')
  await page.getByText('Austin', { exact: true }).first().click()
  await page.getByRole('button', { name: 'Stop planning' }).click()
  await expect(page.getByText('Planning stopped: Fly from Chicago to Austin')).toBeVisible()
  await expect(page.getByText('Anything else?')).toHaveCount(0)
  await expect(page.getByLabel('Message the agent')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Plan this trip' })).toBeVisible()
  expect(stops).toBe(1)
})

test('deleting a chat asks in its row', async ({ page }) => {
  await stub(page)
  const deleted: string[] = []
  await page.route('**/api/trips/1', (route) => {
    if (route.request().method() === 'DELETE') { deleted.push('1'); return route.fulfill({ status: 204 }) }
    return route.fallback()
  })
  await page.goto('/')
  const chats = page.getByRole('complementary', { name: 'Chats' })
  await chats.getByText('Austin', { exact: true }).hover()
  await chats.getByRole('button', { name: 'Delete Austin' }).click()
  await expect(chats.getByText('and its plan?')).toBeVisible()
  await chats.getByRole('button', { name: 'Cancel' }).click()   // nothing deleted
  await expect(chats.getByText('and its plan?')).toHaveCount(0)
  expect(deleted).toEqual([])

  await chats.getByText('Austin', { exact: true }).hover()
  await chats.getByRole('button', { name: 'Delete Austin' }).click()
  await chats.getByRole('button', { name: 'Delete', exact: true }).click()
  await expect.poll(() => deleted).toEqual(['1'])
})
