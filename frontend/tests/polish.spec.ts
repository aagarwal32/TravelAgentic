import { expect, test, type Page } from '@playwright/test'

// Small UI fixes: the query box lines up with Plan trip, Tab fills in the example, the chat
// status stays on one line, and Account closes when clicked again
const alice = { id: 1, username: 'alice', email: 'alice@example.org', first_name: null, last_name: null }
async function stub(page: Page) {
  await page.route(/mapbox\.com/, (route) => route.abort())
  await page.route('**/api/auth/me', (route) => route.fulfill({ json: alice }))
  await page.route('**/api/auth/config', (route) => route.fulfill({ json: { google_client_id: null } }))
  await page.route('**/api/trips', (route) => route.fulfill({ json: [{ id: '1', title: 'I want to fly to breckenridge and ski',
    destination: 'Breckenridge, Colorado, United States', status: 'asking', updated_at: new Date().toISOString() }] }))
}

test('the query box lines up with Plan trip, and Tab fills in the example', async ({ page }) => {
  await stub(page)
  await page.goto('/')
  const box = page.locator('#trip'), button = page.getByRole('button', { name: 'Plan trip' })
  await expect(button).toBeVisible()
  // Measured once the page has finished coming in
  await expect.poll(async () => {
    const [b, t] = [(await button.boundingBox())!, (await box.boundingBox())!]
    return Math.abs((t.y + t.height / 2) - (b.y + b.height / 2))
  }).toBeLessThan(0.5)

  await box.focus()
  await page.keyboard.press('Tab')
  await expect(box).toHaveValue(/\w{3,}/) // a whole example, not the letters typed so far
  await expect(box).toBeFocused()
  // Once there's text, Tab moves focus as usual
  await page.keyboard.press('Tab')
  await expect(box).not.toBeFocused()
})

test('the chat status stays on one line, and a long destination is cut short', async ({ page }) => {
  await stub(page)
  await page.goto('/')
  const pill = page.getByText('Needs answers')
  await expect(pill).toBeVisible()
  expect((await pill.boundingBox())!.height).toBeLessThan(24)
  // The time still fits inside the panel
  const panel = (await page.getByRole('complementary', { name: 'Chats' }).boundingBox())!
  const time = (await page.getByText('just now').boundingBox())!
  expect(time.x + time.width).toBeLessThan(panel.x + panel.width)
})

test('clicking Account again goes back to the page it was opened from', async ({ page }) => {
  await stub(page)
  await page.goto('/explore')
  const account = page.getByRole('button', { name: 'Account' })
  await account.click()
  await expect(page).toHaveURL(/\/account$/)
  await account.click()
  await expect(page).toHaveURL(/\/explore$/)
})
