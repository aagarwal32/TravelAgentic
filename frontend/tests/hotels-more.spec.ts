import { expect, test, type Page } from '@playwright/test'

// Up to 10 hotels (5, then "Show all"), the cheapest shown when over budget, and the hotel
// card's tags (map requests are blocked: no Mapbox token used)
const alice = { id: 1, username: 'alice', email: 'alice@example.org', first_name: null, last_name: null }
const place = (city: string, state: string, latitude: number, longitude: number) => ({ id: city, city, state, latitude, longitude })
const pick = (k: number, role: string) => ({ role, hotel_id: `h${k}`, name: `Hotel ${k}`, total_price: 200 + k * 20, per_night: 100 + k * 10,
  rating: 8, distance_km: 1, latitude: 28.4, longitude: -81.5 })
const trip = (hotels: object) => ({
  id: '1', pause: null, can_go_back: false, message: null,
  constraints: { origin: 'Tampa', destination: 'Orlando', mode: 'drive', travelers: 1, trip_nights: 2, budget: 400,
    origin_place: place('Tampa', 'FL', 27.95, -82.46), destination_place: place('Orlando', 'FL', 28.54, -81.38) },
  results: { hotel_options: { status: 'ok', checkin: '2027-03-12', checkout: '2027-03-14', rooms: 1, ...hotels } },
})

async function open(page: Page, t: object) {
  await page.route(/mapbox\.com/, (route) => route.abort())
  await page.route('**/api/auth/me', (route) => route.fulfill({ json: alice }))
  await page.route('**/api/auth/config', (route) => route.fulfill({ json: { google_client_id: null } }))
  await page.route('**/api/trips', (route) => route.fulfill({ json: [{ id: '1', title: 'Orlando', destination: null, status: 'done', updated_at: null }] }))
  await page.route('**/api/chats/1', (route) => route.fulfill({ json: { id: '1', title: 'Orlando', messages: [], trip: t } }))
  await page.goto('/')
  await page.getByText('Orlando', { exact: true }).first().click()
}

test('five hotels show, and Show all lists the rest', async ({ page }) => {
  const picks = [...[0, 1, 2, 3, 4].map((k) => pick(k, k ? 'upscale' : 'cheapest')), ...[5, 6, 7, 8, 9].map((k) => pick(k, 'more'))]
  await open(page, trip({ picks, hotel_budget: 400 }))
  const hotels = page.getByRole('region', { name: 'Hotels' })
  await expect(hotels.getByText('Hotel 4', { exact: true })).toBeVisible()
  await expect(hotels.getByText('Hotel 5', { exact: true })).toHaveCount(0)
  await hotels.getByRole('button', { name: 'Show all 10 hotels' }).click()
  await expect(hotels.getByText('Hotel 9', { exact: true })).toBeVisible()
  await hotels.getByRole('button', { name: 'Show fewer hotels' }).click()
  await expect(hotels.getByText('Hotel 9', { exact: true })).toHaveCount(0)
})

test('review scores are colored and named: Great, Okay, Poor', async ({ page }) => {
  const picks = [8.6, 7.2, 5.4].map((rating, k) => ({ ...pick(k, k ? 'upscale' : 'cheapest'), rating }))
  await open(page, trip({ picks, hotel_budget: 400 }))
  const hotels = page.getByRole('region', { name: 'Hotels' })
  for (const [score, word] of [['8.6', 'great'], ['7.2', 'okay'], ['5.4', 'poor']]) {
    await expect(hotels.getByTitle(`Review score ${score} of 10: ${word}`)).toBeVisible()
  }
  await expect(hotels.getByText('Great', { exact: true })).toHaveCount(1)
  await expect(hotels.getByText('Poor', { exact: true })).toHaveCount(1)
})

test('over budget: the cheapest hotels still show, with a note', async ({ page }) => {
  const picks = [0, 1, 2].map((k) => ({ ...pick(k, 'over_budget'), total_price: 600 + k * 30 }))
  await open(page, trip({ picks, hotel_budget: 400, over_budget: true }))
  const hotels = page.getByRole('region', { name: 'Hotels' })
  await expect(hotels.getByText('No hotel fits the $400 left for hotels')).toBeVisible()
  await expect(hotels.getByText('Over budget', { exact: true })).toHaveCount(3)
  await expect(hotels.getByText('Hotel 2', { exact: true })).toBeVisible()
})

test('the hotel card starts with what was asked, and tags add and remove', async ({ page }) => {
  const card = { field: 'hotel_preferences', text: 'Anything you want in a hotel?', input: 'text',
    tags: ['Breakfast', 'Pool', 'Parking', 'Gym', 'Near Times Square'], prefill: { tags: ['WiFi'], text: 'quiet room' } }
  const asking = { id: '1', can_go_back: false, constraints: {}, results: {}, message: null, pause: { type: 'optional_cards', cards: [card] } }
  const sent: unknown[] = []
  await page.route('**/api/trips/1/resume?*', (route) => {
    sent.push(route.request().postDataJSON().resume)
    return route.fulfill({ contentType: 'application/x-ndjson', body: JSON.stringify({ trip: asking }) + '\n' })
  })
  await open(page, asking)
  const box = page.getByLabel('Anything else you want in a hotel')
  await expect(box).toHaveValue('quiet room')
  await expect(page.getByRole('button', { name: 'Remove WiFi' })).toBeVisible()

  // Left as it was: nothing sent for it, so the request's wishes are kept
  await page.getByRole('button', { name: 'Skip and plan my trip' }).click()
  await expect.poll(() => sent.length).toBe(1)
  expect(sent[0]).toEqual({ answers: {} })

  // Add Pool and the AI's place, remove WiFi: the answer is the tags and text as one line
  await page.getByRole('button', { name: 'Pool' }).click()
  await page.getByRole('button', { name: 'Near Times Square' }).click()
  await page.getByRole('button', { name: 'Remove WiFi' }).click()
  await expect(page.getByRole('group', { name: 'Add a tag' }).getByRole('button', { name: 'Pool' })).toHaveCount(0)   // added, so no longer offered
  await page.getByRole('button', { name: 'Plan my trip', exact: true }).click()
  await expect.poll(() => sent.length).toBe(2)
  expect(sent[1]).toEqual({ answers: { hotel_preferences: { text: 'Pool, Near Times Square, quiet room' } } })
})
