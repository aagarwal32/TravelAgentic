import { expect, test } from '@playwright/test'

const alice = { id: 1, username: 'alice', email: 'alice@example.org', first_name: null, last_name: null }
const which = { field: 'destination', text: 'Which Springfield?', input: 'choice',
  options: [{ value: 'us-il-springfield', label: 'Springfield, IL' }, { value: 'us-mo-springfield', label: 'Springfield, MO' }] }
const where = { field: 'destination', text: 'Where are you headed?', input: 'text' }
const paused = (card: object, canGoBack: boolean) =>
  ({ id: '1', pause: { type: 'required_question', card, error: null }, can_go_back: canGoBack, constraints: {}, results: {}, message: null })

test('Back returns to the previous question', async ({ page }) => {
  await page.route('**/api/auth/me', route => route.fulfill({ json: alice }))
  await page.route('**/api/auth/config', route => route.fulfill({ json: { google_client_id: null } }))
  await page.route('**/api/chats/1', route => route.fulfill({ json: { id: '1', title: 'Springfield', messages: [], trip: paused(which, true) } }))
  await page.route(/\/api\/trips(\?.*)?$/, route => route.request().method() === 'GET'
    ? route.fulfill({ json: [] })
    : route.fulfill({ contentType: 'application/x-ndjson', body: JSON.stringify({ trip: paused(which, true) }) + '\n' }))
  let backs = 0
  await page.route('**/api/trips/1/back', route => { backs++; return route.fulfill({ json: paused(where, false) }) })

  await page.goto('/')
  await page.getByLabel('Describe your trip').fill('Chicago to Springfield')
  await page.getByRole('button', { name: 'Plan trip' }).click()
  await expect(page.getByText('Which Springfield?')).toBeVisible()
  await page.screenshot({ path: '/private/tmp/claude-501/-Users-arjuna-Documents-VScode-sigaida-project-travel-agentic/87f43c3c-f6af-495a-bb0b-496d1c194bcb/scratchpad/back-1.png', clip: { x: 0, y: 80, width: 640, height: 480 } })

  await page.getByRole('button', { name: 'Back', exact: true }).click()
  await expect(page.getByText('Where are you headed?')).toBeVisible()
  expect(backs).toBe(1)
  // The first question has nothing before it
  await expect(page.getByRole('button', { name: 'Back', exact: true })).toHaveCount(0)
})
