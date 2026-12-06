import { expect, test, type Page, type Request } from '@playwright/test'

// Saving a finished plan to Explore (POST /api/plans). A plan that finishes in this tab is
// saved right away; a failed save keeps the plan on screen and retries without planning again.
// A driving trip, all /api calls stubbed: no flight search, no Mapbox (map requests blocked).
const alice = { id: 1, username: 'alice', email: 'alice@example.org', first_name: 'Alice', last_name: 'Liddell' }
const RUN = '1f0c0ffee-0000-6000-8000-000000000001'
const PLAN_ID = 'a'.repeat(32)
const place = (city: string, state: string, latitude: number, longitude: number) => ({ id: city, city, state, latitude, longitude })
const pick = (id: string, total: number, latitude: number, longitude: number) => ({ role: 'other', hotel_id: id, name: `Hotel ${id}`,
  total_price: total, per_night: total / 2, rating: 8, distance_km: 1, latitude, longitude })
const trip = (savedPlanId: string | null = null) => ({
  id: '1', pause: null, can_go_back: false, message: null,
  constraints: { origin: 'Tampa', destination: 'Orlando', mode: 'drive', travelers: 1, trip_nights: 2, budget: 800, depart_date: '2027-03-12',
    origin_place: place('Tampa', 'FL', 27.95, -82.46), destination_place: place('Orlando', 'FL', 28.54, -81.38) },
  results: { hotel_options: { status: 'ok', checkin: '2027-03-12', checkout: '2027-03-14', rooms: 1,
    picks: [pick('a', 220, 28.38, -81.55), pick('b', 254, 28.36, -81.53)] } },
  generation: { id: RUN, saved_plan_id: savedPlanId },
})
const saved = {
  id: PLAN_ID, saved_at: '2026-12-05T15:00:00Z', origin: 'Tampa, FL', destination: 'Orlando, FL', mode: 'drive', trip_type: null,
  dates: { depart_date: '2027-03-12', flexible_start: null, flexible_end: null, return_date: null, nights: 2 },
  travelers: 1, budget_usd: 800, flight_total_usd: null, hotel_from_usd: 220, hotel_count: 2, flights: null,
  stay: { status: 'ok', checkin: '2027-03-12', checkout: '2027-03-14', rooms: 1, hotel_budget_usd: null, over_budget: null,
    sandbox_prices: false, prices_fetched_at: null, distances_from: 'city_center', hotels: [
      { role: 'other', name: 'Hotel a', total_usd: 220, per_night_usd: 110, rating: 8, distance_km: 1, latitude: 28.38, longitude: -81.55, address: null },
      { role: 'other', name: 'Hotel b', total_usd: 254, per_night_usd: 127, rating: 8, distance_km: 1, latitude: 28.36, longitude: -81.53, address: null }] },
  itinerary: [
    { date: '2027-03-12', kind: 'check_in', time: null, origin: null, destination: null },
    { date: '2027-03-14', kind: 'check_out', time: null, origin: null, destination: null }],
}

// Signed in as alice; planning (POST /api/trips) streams back the finished trip.
// Returns the planning and saving requests made, to count them.
async function stubApp(page: Page, saveReplies: { status: number; json: unknown }[], opened = trip()) {
  const planned: Request[] = [], saves: Request[] = []
  await page.route(/mapbox\.com/, (route) => route.abort())
  await page.route('**/api/auth/me', (route) => route.fulfill({ json: alice }))
  await page.route('**/api/auth/config', (route) => route.fulfill({ json: { google_client_id: null } }))
  await page.route(/\/api\/trips(\?.*)?$/, (route) => {
    if (route.request().method() === 'GET')
      return route.fulfill({ json: [{ id: '1', title: 'Orlando', destination: null, status: 'done', updated_at: null }] })
    planned.push(route.request())
    return route.fulfill({ contentType: 'application/x-ndjson', body: JSON.stringify({ trip: trip() }) + '\n' })
  })
  await page.route('**/api/chats/1', (route) => route.fulfill({ json: { id: '1', title: 'Orlando', messages: [], trip: opened } }))
  await page.route(/\/api\/plans(\?.*)?$/, (route) => {
    if (route.request().method() !== 'POST') return route.fulfill({ json: { items: [], total: 0, limit: 12, offset: 0 } })
    saves.push(route.request())
    const reply = saveReplies[Math.min(saves.length, saveReplies.length) - 1]
    return route.fulfill(reply)
  })
  await page.route(/\/api\/plans\/[0-9a-f]{32}$/, (route) => route.fulfill({ json: saved }))
  return { planned, saves }
}

async function plan(page: Page) {
  await page.goto('/')
  await page.getByLabel('Describe your trip').fill('Tampa to Orlando, March 12, 2 nights, $800')
  await page.getByRole('button', { name: 'Plan trip' }).click()
}

test('a finished plan is saved once, right away, with only its ids', async ({ page }) => {
  const { planned, saves } = await stubApp(page, [{ status: 201, json: saved }])
  await plan(page)
  await expect(page.getByText('Saved to Explore.')).toBeVisible()
  expect(planned).toHaveLength(1)
  expect(saves).toHaveLength(1)
  // The server reads the plan from its own record of the run: the page sends ids, no plan, no owner
  expect(saves[0].postDataJSON()).toEqual({ trip_id: 1, generation_id: RUN })

  await page.getByRole('button', { name: 'View on Explore' }).click()
  await expect(page).toHaveURL(new RegExp(`/explore/${PLAN_ID}$`))
  await expect(page.getByRole('heading', { level: 1, name: /Tampa, FL\s+to\s+Orlando, FL/ })).toBeVisible()
})

test('a failed save keeps the plan and retries without planning again', async ({ page }) => {
  const { planned, saves } = await stubApp(page, [
    { status: 500, json: { detail: 'Couldn\'t save your plan. Try again.' } },
    { status: 201, json: saved },
  ])
  await plan(page)
  const alert = page.getByRole('alert').filter({ hasText: 'Your plan is still here.' })
  await expect(alert).toContainText('Couldn\'t save your plan. Try again.')
  // The plan is still on screen
  await expect(page.getByRole('region', { name: 'Hotels' })).toBeVisible()
  await expect(page.getByText('Hotel a').first()).toBeVisible()

  await page.getByRole('button', { name: 'Retry save' }).click()
  await expect(page.getByText('Saved to Explore.')).toBeVisible()
  await expect(alert).toHaveCount(0)
  expect(saves).toHaveLength(2)
  expect(saves[1].postDataJSON()).toEqual({ trip_id: 1, generation_id: RUN })
  expect(planned).toHaveLength(1) // the retry only saved: no second planning run, no new searches
  await expect(page.getByRole('region', { name: 'Hotels' })).toBeVisible()
})

test('a reopened plan shows whether it was saved and can be saved from there', async ({ page }) => {
  const { planned, saves } = await stubApp(page, [{ status: 200, json: saved }])
  await page.goto('/')
  await page.getByText('Orlando', { exact: true }).first().click()
  // Reopening never saves by itself: a plan saved before shows as saved, an unsaved one offers it
  await expect(page.getByText('This plan isn’t on Explore yet.')).toBeVisible()
  expect(saves).toHaveLength(0)
  await page.getByRole('button', { name: 'Save plan' }).click()
  await expect(page.getByText('Saved to Explore.')).toBeVisible()
  expect(saves).toHaveLength(1)
  expect(planned).toHaveLength(0)
})

test('a reopened plan that was already saved needs nothing more', async ({ page }) => {
  const { saves } = await stubApp(page, [{ status: 200, json: saved }], trip(PLAN_ID))
  await page.goto('/')
  await page.getByText('Orlando', { exact: true }).first().click()
  await expect(page.getByText('Saved to Explore.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'View on Explore' })).toBeVisible()
  expect(saves).toHaveLength(0)
})
