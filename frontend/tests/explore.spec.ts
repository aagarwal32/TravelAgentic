import { expect, test, type Page } from '@playwright/test'

// Explore: saved plans anyone can browse without signing in (GET /api/plans, /api/plans/{id})
const id = (n: number) => n.toString(16).padStart(32, '0')
const summary = (n: number, from: string, to: string) => ({
  id: id(n), saved_at: '2026-12-01T15:00:00Z', origin: from, destination: to, mode: 'drive', trip_type: null,
  dates: { depart_date: '2027-03-12', flexible_start: null, flexible_end: null, return_date: null, nights: 2 },
  travelers: 1, budget_usd: 800, flight_total_usd: null, hotel_from_usd: 220, hotel_count: 2,
})
const plan = {
  ...summary(1, 'Tampa, FL', 'Orlando, FL'),
  flights: null,
  stay: { status: 'ok', checkin: '2027-03-12', checkout: '2027-03-14', rooms: 1, hotel_budget_usd: 600, over_budget: false,
    sandbox_prices: true, prices_fetched_at: '2026-12-01T14:58:00Z', distances_from: 'city_center', hotels: [
      { role: 'cheapest', name: 'Lakeside Inn', total_usd: 220, per_night_usd: 110, rating: 8.1, distance_km: 2.4,
        latitude: 28.38, longitude: -81.55, address: '1 Lake Ave' },
      { role: 'better_value', name: 'Park Hotel', total_usd: 254, per_night_usd: 127, rating: 8.9, distance_km: 1.1,
        latitude: 28.36, longitude: -81.53, address: null }] },
  itinerary: [
    { date: '2027-03-12', kind: 'check_in', time: null, origin: null, destination: null },
    { date: '2027-03-14', kind: 'check_out', time: null, origin: null, destination: null }],
}
const LIST = /\/api\/plans(\?.*)?$/
const ONE = /\/api\/plans\/[0-9a-f]{32}$/

async function asGuest(page: Page) {
  await page.route(/mapbox\.com/, (route) => route.abort())
  await page.route('**/api/auth/me', (route) => route.fulfill({ status: 401, json: { detail: 'Not signed in' } }))
  await page.route('**/api/auth/config', (route) => route.fulfill({ json: { google_client_id: null } }))
}

test('a guest browses saved plans a page at a time and opens one', async ({ page }) => {
  await asGuest(page)
  const offsets: string[] = []
  await page.route(LIST, (route) => {
    const offset = new URL(route.request().url()).searchParams.get('offset') ?? '0'
    offsets.push(offset)
    return route.fulfill({ json: offset === '0'
      ? { items: [summary(1, 'Tampa, FL', 'Orlando, FL'), summary(2, 'Austin, TX', 'Dallas, TX')], total: 3, limit: 12, offset: 0 }
      : { items: [summary(3, 'Denver, CO', 'Aspen, CO')], total: 3, limit: 12, offset: 2 } })
  })
  await page.route(ONE, (route) => route.request().url().endsWith(id(1))
    ? route.fulfill({ json: plan }) : route.fulfill({ status: 404, json: { detail: 'Plan not found.' } }))

  await page.goto('/explore')
  await expect(page.getByRole('heading', { name: 'Trips travelers planned' })).toBeVisible()
  await expect(page.getByRole('button', { name: /Tampa, FL\s+to\s+Orlando, FL/ })).toBeVisible()
  await expect(page.getByRole('button', { name: /Austin, TX\s+to\s+Dallas, TX/ })).toBeVisible()
  await expect(page.getByRole('button', { name: /Denver, CO/ })).toHaveCount(0)

  await page.getByRole('button', { name: 'Show more plans' }).click()
  await expect(page.getByRole('button', { name: /Denver, CO\s+to\s+Aspen, CO/ })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Show more plans' })).toHaveCount(0) // all 3 shown
  expect(offsets).toContain('2')

  await page.getByRole('button', { name: /Tampa, FL\s+to\s+Orlando, FL/ }).click()
  await expect(page).toHaveURL(new RegExp(`/explore/${id(1)}$`))
  await expect(page.getByRole('heading', { level: 1, name: /Tampa, FL\s+to\s+Orlando, FL/ })).toBeVisible()
  const itinerary = page.getByRole('region', { name: 'Itinerary' })
  await expect(itinerary.getByText('Check in to your hotel')).toBeVisible()
  await expect(itinerary.getByText('Check out')).toBeVisible()
  const stay = page.getByRole('region', { name: 'Where to stay' })
  await expect(stay.getByText('Lakeside Inn')).toBeVisible()
  await expect(stay.getByText('Park Hotel')).toBeVisible()
  await expect(stay.getByText('Sandbox prices')).toBeVisible()

  // Back to the list, by the button and by the browser
  await page.getByRole('button', { name: 'All plans' }).click()
  await expect(page).toHaveURL(/\/explore$/)
  await expect(page.getByRole('heading', { name: 'Trips travelers planned' })).toBeVisible()
  await page.goBack()
  await expect(page.getByRole('heading', { level: 1, name: /Tampa, FL\s+to\s+Orlando, FL/ })).toBeVisible()
})

test('no saved plans yet', async ({ page }) => {
  await asGuest(page)
  await page.route(LIST, (route) => route.fulfill({ json: { items: [], total: 0, limit: 12, offset: 0 } }))
  await page.goto('/explore')
  await expect(page.getByRole('heading', { name: 'No saved plans yet' })).toBeVisible()
  await page.getByRole('button', { name: 'Plan a trip' }).click()
  await expect(page).toHaveURL(/\/$/)
})

test('pagination finishes when new plans shift already shown plans into later pages', async ({ page }) => {
  await asGuest(page)
  const offsets: number[] = []
  const row = (n: number) => summary(n, `City ${n}`, 'Orlando, FL')
  await page.route(LIST, (route) => {
    const offset = Number(new URL(route.request().url()).searchParams.get('offset'))
    offsets.push(offset)
    // Two new rows arrive ahead of the first page. Offset 2 now contains duplicates.
    const items = offset === 0 || offset === 2 ? [row(1), row(2)] : [row(3)]
    return route.fulfill({ json: { items, total: offset === 0 ? 3 : 5, limit: 2, offset } })
  })
  await page.goto('/explore')
  const more = page.getByRole('button', { name: 'Show more plans' })
  await expect(more).toBeVisible()
  // Strict Mode replays the initial loading effect; even its aborted request can reach
  // the route handler. Establish the loaded list before measuring pagination clicks.
  expect(offsets.length).toBeGreaterThan(0)
  expect(offsets.every((offset) => offset === 0)).toBe(true)
  await expect(page.getByRole('button', { name: /City [12]/ })).toHaveCount(2)
  offsets.length = 0

  await more.click()
  await expect.poll(() => [...offsets]).toEqual([2])
  await expect(page.getByRole('button', { name: /City [12]/ })).toHaveCount(2)
  await more.click()
  await expect(page.getByRole('button', { name: /City 3/ })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Show more plans' })).toHaveCount(0)
  expect(offsets).toEqual([2, 4])
  await expect(page.getByRole('button', { name: /City 1/ })).toHaveCount(1)
})

test('a list that fails to load can be retried', async ({ page }) => {
  await asGuest(page)
  let fail = true
  await page.route(LIST, (route) => fail
    ? route.fulfill({ status: 500, json: { detail: 'Internal Server Error' } })
    : route.fulfill({ json: { items: [summary(1, 'Tampa, FL', 'Orlando, FL')], total: 1, limit: 12, offset: 0 } }))
  await page.goto('/explore')
  await expect(page.getByRole('alert')).toContainText('Internal Server Error')
  fail = false
  await page.getByRole('button', { name: 'Try again' }).click()
  await expect(page.getByRole('button', { name: /Tampa, FL\s+to\s+Orlando, FL/ })).toBeVisible()
})

test('a link to a plan that does not exist says so', async ({ page }) => {
  await asGuest(page)
  await page.route(ONE, (route) => route.fulfill({ status: 404, json: { detail: 'Plan not found.' } }))
  await page.goto(`/explore/${id(99)}`)
  await expect(page.getByRole('heading', { name: 'Plan not found' })).toBeVisible()
})
