import { expect, test } from '@playwright/test'

// Planning is offered as a suggestion under the agent's latest message, not a button under
// the message box (map requests are blocked: no Mapbox token used)
const alice = { id: 1, username: 'alice', email: 'alice@example.org', first_name: null, last_name: null }
const messages = [{ id: 1, role: 'user', content: 'Somewhere warm in March, from Chicago', kind: 'chat', created_at: null },
  { id: 2, role: 'assistant', content: 'Austin is lovely in March.', kind: 'chat', created_at: null }]
const paused = { id: '1', can_go_back: false, constraints: {}, results: {}, message: null,
  pause: { type: 'required_question', error: null, card: { field: 'mode', text: 'Do you want to fly or drive?', input: 'choice',
    options: [{ value: 'fly', label: 'Fly' }, { value: 'drive', label: 'Drive' }] } } }

test('Plan this trip is a suggestion under the agent\'s message', async ({ page }) => {
  await page.route(/mapbox\.com/, (route) => route.abort())
  await page.route('**/api/auth/me', (route) => route.fulfill({ json: alice }))
  await page.route('**/api/auth/config', (route) => route.fulfill({ json: { google_client_id: null } }))
  await page.route('**/api/trips', (route) => route.fulfill({ json: [{ id: '1', title: 'Somewhere warm', destination: null, status: 'chatting', updated_at: null }] }))
  await page.route('**/api/chats/1', (route) => route.fulfill({ json: { id: '1', title: 'x', messages, trip: null } }))
  let planned = 0
  await page.route('**/api/chats/1/plan?*', (route) => {
    planned++
    return route.fulfill({ contentType: 'application/x-ndjson', body: JSON.stringify({ trip: paused }) + '\n' })
  })
  await page.goto('/')
  await page.getByText('Somewhere warm', { exact: true }).click()

  const suggestions = page.getByRole('group', { name: 'Suggested next steps' })
  const plan = suggestions.getByRole('button', { name: 'Plan this trip' })
  await expect(plan).toBeVisible()
  // Right under the agent's message, above the message box, which has no plan button
  const reply = (await page.getByText('Austin is lovely in March.').boundingBox())!
  const chip = (await plan.boundingBox())!, box = (await page.getByLabel('Message the agent').boundingBox())!
  expect(chip.y).toBeGreaterThan(reply.y + reply.height - 1)
  expect(chip.y + chip.height).toBeLessThan(box.y)
  await expect(page.locator('form').filter({ has: page.getByLabel('Message the agent') }).getByRole('button', { name: /Plan/ })).toHaveCount(0)

  await plan.click()
  await expect(page.getByText('Do you want to fly or drive?')).toBeVisible()
  expect(planned).toBe(1)
  await expect(suggestions).toHaveCount(0)   // not while the planner asks
})

test('the message box stays at the panel\'s bottom, short chat or scrolled up', async ({ page }) => {
  const many = Array.from({ length: 16 }, (_, i) => ({ id: i + 1, role: i % 2 ? 'assistant' : 'user',
    content: i % 2 ? `Reply ${i}: Austin is lovely in March, with warm days and live music.` : `Question ${i}`, kind: 'chat', created_at: null }))
  let shown = many.slice(0, 2)
  await page.route(/mapbox\.com/, (route) => route.abort())
  await page.route('**/api/auth/me', (route) => route.fulfill({ json: alice }))
  await page.route('**/api/auth/config', (route) => route.fulfill({ json: { google_client_id: null } }))
  await page.route('**/api/trips', (route) => route.fulfill({ json: [{ id: '1', title: 'Austin', destination: null, status: 'chatting', updated_at: null }] }))
  await page.route('**/api/chats/1', (route) => route.fulfill({ json: { id: '1', title: 'x', messages: shown, trip: null } }))
  await page.goto('/')
  const box = page.getByLabel('Message the agent'), panel = page.locator('main').last()
  const gap = async () => {
    const [b, p] = [(await box.boundingBox())!, (await panel.boundingBox())!]
    return p.y + p.height - (b.y + b.height)
  }

  // A short chat: the box is at the panel's bottom, not under the messages
  await page.getByText('Austin', { exact: true }).click()
  await expect(box).toBeVisible()
  await expect.poll(gap).toBeLessThan(40)

  // A long chat scrolled to its top: the box is still there
  shown = many
  await page.getByText('Austin', { exact: true }).click()
  await expect(page.getByText('Reply 15:')).toBeVisible()
  await page.getByText('Question 0', { exact: true }).scrollIntoViewIfNeeded()
  await expect(page.getByText('Question 0', { exact: true })).toBeInViewport()
  await expect(box).toBeInViewport()
  expect(await gap()).toBeLessThan(40)
})
