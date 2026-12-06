import { expect, test, type Page, type Route } from '@playwright/test'

// Search hotels on a finished plan (a one-way flight without nights): it's offered under the
// summary, opens its own step with the nights (required) and the hotel card, searches hotels
// only, and shows them apart from the flights. Nights also become required on the optional
// cards once the hotel card asks for something. (Map requests are blocked: no Mapbox token used.)
const alice = { id: 1, username: 'alice', email: 'alice@example.org', first_name: null, last_name: null }
const place = (city: string, state: string, latitude: number, longitude: number) => ({ id: city, city, state, latitude, longitude, airports: [] })
const constraints = { origin: 'Chicago', destination: 'San Diego', mode: 'fly', trip_type: 'one_way', travelers: 1, budget: 1500,
  depart_date: '2027-03-12', origin_place: place('Chicago', 'IL', 41.88, -87.63), destination_place: place('San Diego', 'CA', 32.72, -117.16) }
const flight = { offer_id: 'off1', total_amount: 248, per_person: 248, currency: 'USD', expires_at: '2027-03-01T12:00:00Z',
  from_alternative_airport: false, tags: ['cheapest'], inbound: null,
  outbound: { origin: 'ORD', destination: 'SAN', depart_at: '2027-03-12T08:00:00', arrive_at: '2027-03-12T10:30:00', duration_min: 270, stops: 0, carriers: ['United Airlines'] } }
const flights = { status: 'ok', cheapest_total: 248, recommended_offer_id: 'off1', shortlist: [flight], searches: [] }
const planned = { id: '1', pause: null, can_go_back: false, message: null, constraints,
  results: { flight_offers: flights, hotel_options: { status: 'skipped', reason: 'no stay length (one-way trip without nights)' } } }
const hotelCard = { field: 'hotel_preferences', text: 'Anything you want in a hotel?', input: 'text', tags: ['Pool', 'Near Balboa Park'], prefill: { tags: [], text: '' } }
const nightsCard = { field: 'trip_nights', text: 'How many nights do you want to stay?', input: 'number', min: 1, max: 30 }
const asking = { ...planned, pause: { type: 'hotel_cards', error: null, cards: [{ ...nightsCard, required: true }, hotelCard] } }
const withHotels = { ...planned, constraints: { ...constraints, trip_nights: 3 },
  results: { flight_offers: flights, hotel_options: { status: 'ok', checkin: '2027-03-12', checkout: '2027-03-15', rooms: 1, hotel_budget: 1252,
    picks: [{ role: 'cheapest', hotel_id: 'h1', name: 'Harbor Inn', total_price: 300, per_night: 100, rating: 8, distance_km: 1, latitude: 32.72, longitude: -117.17 }] } } }

const msg = (id: number, role: string, kind: string, content: string, stopped = false) => ({ id, role, kind, content, stopped, created_at: null })
const plan = msg(1, 'user', 'plan', 'Fly from Chicago to San Diego on March 12, one way')
const firstSummary = msg(2, 'assistant', 'summary', 'Your flight is ORD to SAN. Hotels weren’t searched without the nights.')
const search = msg(3, 'user', 'hotels', 'Search hotels in San Diego, CA')
const secondSummary = msg(4, 'assistant', 'summary', 'Your flight is ORD to SAN, and Harbor Inn is $300 for 3 nights.')
const stream = (route: Route, trip: object) => route.fulfill({ contentType: 'application/x-ndjson', body: JSON.stringify({ trip }) + '\n' })

async function open(page: Page, chat: { messages: object[]; trip: object }) {
  await page.route(/mapbox\.com/, (route) => route.abort())
  await page.route('**/api/auth/me', (route) => route.fulfill({ json: alice }))
  await page.route('**/api/auth/config', (route) => route.fulfill({ json: { google_client_id: null } }))
  await page.route('**/api/trips', (route) => route.fulfill({ json: [{ id: '1', title: 'San Diego', destination: null, status: 'done', updated_at: null }] }))
  await page.route('**/api/chats/1', (route) => route.fulfill({ json: { id: '1', title: 'San Diego', ...chat } }))
  await page.goto('/')
  await page.getByText('San Diego', { exact: true }).first().click()
}

test('Search hotels adds hotels to the plan without searching flights, under its own step', async ({ page }) => {
  const chat = { messages: [plan, firstSummary], trip: planned }
  const resumed: unknown[] = []
  let searches = 0
  await page.route('**/api/chats/1/plan/hotels?*', (route) => {
    searches++
    chat.messages = [plan, firstSummary, search]; chat.trip = asking
    return stream(route, asking)
  })
  await page.route('**/api/trips/1/resume?*', (route) => {
    resumed.push(route.request().postDataJSON().resume)
    chat.messages = [plan, firstSummary, search, secondSummary]; chat.trip = withHotels
    return stream(route, { ...withHotels, message: secondSummary.content })
  })
  await open(page, chat)
  await expect(page.getByText('Hotels weren’t searched: the trip has no number of nights.')).toBeVisible()
  await page.getByRole('button', { name: 'Search hotels' }).click()

  // Its own step: the nights are required, the button says so until they're given
  await expect(page.getByText('Search hotels in San Diego, CA')).toBeVisible()
  await expect(page.getByText('Needed to search hotels')).toBeVisible()
  const find = page.getByRole('button', { name: 'Add the nights to search hotels' })
  await expect(find).toBeDisabled()
  await expect(page.getByRole('button', { name: /Back|Stop planning/ })).toHaveCount(0)
  await page.getByPlaceholder('1–30').fill('3')
  await page.getByRole('button', { name: 'Find hotels' }).click()
  await expect.poll(() => resumed).toEqual([{ answers: { trip_nights: { value: 3 } } }])
  expect(searches).toBe(1)

  // The flights stay where they were, with the first summary under them; the hotels come
  // under the Search hotels step, then the new summary
  const top = async (text: string | RegExp) => (await page.getByText(text).first().boundingBox())!.y
  await expect(page.getByRole('region', { name: 'Hotels' }).getByText('Harbor Inn', { exact: true })).toBeVisible()
  const flightsAt = await top('United Airlines'), firstAt = await top(firstSummary.content), stepAt = await top(search.content)
  const hotelsAt = (await page.getByRole('region', { name: 'Hotels' }).getByText('Harbor Inn', { exact: true }).boundingBox())!.y, secondAt = await top(secondSummary.content)
  expect(flightsAt).toBeLessThan(firstAt)
  expect(firstAt).toBeLessThan(stepAt)
  expect(stepAt).toBeLessThan(hotelsAt)
  expect(hotelsAt).toBeLessThan(secondAt)
  await expect(page.getByRole('region', { name: 'Flights' })).toHaveCount(1)   // not shown twice
  await expect(page.getByRole('region', { name: 'Hotels' })).toHaveCount(1)
  // Hotels found: offered as "Edit hotel search" instead
  await expect(page.getByRole('button', { name: 'Search hotels', exact: true })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Edit hotel search' })).toBeVisible()
})

test('Cancel leaves the plan as it was', async ({ page }) => {
  const chat = { messages: [plan, firstSummary, search], trip: asking }
  let stops = 0
  await page.route('**/api/chats/1/plan/hotels/stop', (route) => {
    stops++
    return route.fulfill({ json: { id: '1', title: 'San Diego', messages: [plan, firstSummary, { ...search, stopped: true }], trip: planned } })
  })
  await open(page, chat)
  await expect(page.getByText('Where do you want to stay?')).toBeVisible()
  await page.getByRole('button', { name: 'Cancel' }).click()
  await expect(page.getByText('Hotel search cancelled: Search hotels in San Diego, CA')).toBeVisible()
  await expect(page.getByText('Where do you want to stay?')).toHaveCount(0)
  await expect(page.getByRole('region', { name: 'Flights' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Search hotels' })).toBeVisible()   // offered again
  expect(stops).toBe(1)
})

test('on the optional cards, hotel wishes make the nights required until cleared', async ({ page }) => {
  const prefilled = { ...hotelCard, prefill: { tags: ['Pool'], text: '' } }
  const optional = { ...planned, results: {}, pause: { type: 'optional_cards', error: null, cards: [prefilled, nightsCard] } }
  await open(page, { messages: [plan], trip: optional })
  // Filled in from the request: the nights are needed
  await expect(page.getByText('Needed to search hotels')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Add the nights to search hotels' })).toBeDisabled()
  // Cleared: optional again
  await page.getByRole('button', { name: 'Remove Pool' }).click()
  await expect(page.getByText('Needed to search hotels')).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Plan my trip' })).toBeEnabled()
  // Typed wishes need them again; giving the nights is enough
  await page.getByLabel('Anything else you want in a hotel').fill('quiet room')
  await expect(page.getByRole('button', { name: 'Add the nights to search hotels' })).toBeDisabled()
  await page.getByPlaceholder('1–30').fill('2')
  await expect(page.getByRole('button', { name: 'Plan my trip' })).toBeEnabled()
})
