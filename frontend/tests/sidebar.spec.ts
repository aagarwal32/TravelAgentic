import { expect, test } from '@playwright/test'

const alice = { id: 1, username: 'alice', email: 'alice@example.org', first_name: null, last_name: null }
const card = { field: 'mode', text: 'Fly or drive?', input: 'choice', options: [{ value: 'fly', label: 'Fly' }] }
const trip = { id: '1', pause: { type: 'required_question', card, error: null }, constraints: {}, results: {}, message: null }

test.beforeEach(async ({ page }) => {
  await page.route('**/api/auth/me', route => route.fulfill({ json: alice }))
  await page.route('**/api/auth/config', route => route.fulfill({ json: { google_client_id: null } }))
  await page.route('**/api/chats/1', route => route.fulfill({ json: { id: '1', title: 'Chicago to Austin', messages: [], trip } }))
  await page.route(/\/api\/trips(\?.*)?$/, route => route.request().method() === 'GET'
    // The saved chats, then the planning stream: a step starting, then the paused trip
    ? route.fulfill({ json: [{ id: '9', title: 'An older trip', destination: null, status: 'done', updated_at: null }] })
    : route.fulfill({ contentType: 'application/x-ndjson', body: [
      { seq: 1, type: 'stage', node: 'flight_trends', status: 'started' }, { node: 'flight_trends' }, { trip },
    ].map((line) => JSON.stringify(line)).join('\n') + '\n' }))
})

test('the chats sidebar collapses while planning and opens again from its button', async ({ page }) => {
  await page.goto('/')
  const sidebar = page.getByRole('complementary', { name: 'Chats' })
  const showChats = page.getByRole('button', { name: 'Show chats' })
  await expect(sidebar.getByText('An older trip')).toBeVisible()
  await expect(showChats).toHaveCount(0)

  // Planning starts: the sidebar shrinks into the round button
  await page.getByLabel('Describe your trip').fill('Chicago to Austin')
  await page.getByRole('button', { name: 'Plan trip' }).click()
  await expect(showChats).toBeVisible()
  await expect(sidebar).toHaveCount(0)

  // The button opens it again, and the sidebar's own button collapses it
  await showChats.click()
  await expect(sidebar.getByText('An older trip')).toBeVisible()
  await expect(showChats).toHaveCount(0)
  await sidebar.getByRole('button', { name: 'Collapse chats' }).click()
  await expect(showChats).toBeVisible()
})
