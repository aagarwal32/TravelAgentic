import { expect, test } from '@playwright/test'

// The UI follows the map's day/night setting (Account): light by day, dark at night
const alice = { id: 1, username: 'alice', email: 'alice@example.org', first_name: null, last_name: null }

test('the Account setting switches the whole UI between light and dark', async ({ page }) => {
  await page.route(/mapbox\.com/, (route) => route.abort())
  await page.route('**/api/auth/me', (route) => route.fulfill({ json: alice }))
  await page.route('**/api/auth/config', (route) => route.fulfill({ json: { google_client_id: null } }))
  await page.route('**/api/trips', (route) => route.fulfill({ json: [] }))
  await page.goto('/account')
  const html = page.locator('html'), heading = page.getByRole('heading', { name: 'alice' })
  const color = () => heading.evaluate((el) => getComputedStyle(el).color)

  await page.getByRole('radio', { name: 'Light' }).or(page.getByRole('button', { name: 'Light', exact: true })).click()
  await expect(html).toHaveAttribute('data-theme', 'light')
  const byDay = await color()   // dark text on the light card

  await page.getByRole('radio', { name: 'Dark' }).or(page.getByRole('button', { name: 'Dark', exact: true })).click()
  await expect(html).toHaveAttribute('data-theme', 'dark')
  expect(await color()).toBe('rgb(255, 255, 255)')   // white text at night
  expect(byDay).not.toBe('rgb(255, 255, 255)')

  // The choice is kept: a reload stays dark
  await page.reload()
  await expect(html).toHaveAttribute('data-theme', 'dark')
})
