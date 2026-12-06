import { expect, test, type Page, type Route } from '@playwright/test'

// Boarding-pass edits on a finished plan: the nights of a one-way flight and the hotel wishes
// (the bed) search hotels only; every other edit asks before planning again. Edit hotel search
// starts with the hotel budget the flight leaves. (Map requests are blocked: no Mapbox token used.)
const alice = { id: 1, username: 'alice', email: 'alice@example.org', first_name: null, last_name: null }
const place = (city: string, state: string, latitude: number, longitude: number) => ({ id: city, city, state, latitude, longitude, airports: [] })
const constraints = { origin: 'Chicago', destination: 'San Diego', mode: 'fly', trip_type: 'one_way', travelers: 2, budget: 1500, trip_nights: 3,
  depart_date: '2027-03-12', hotel_amenities: ['pool'], origin_place: place('Chicago', 'IL', 41.88, -87.63), destination_place: place('San Diego', 'CA', 32.72, -117.16) }
const flight = { offer_id: 'off1', total_amount: 248, per_person: 124, currency: 'USD', expires_at: '2027-03-01T12:00:00Z',
  from_alternative_airport: false, tags: ['cheapest'], inbound: null,
  outbound: { origin: 'ORD', destination: 'SAN', depart_at: '2027-03-12T08:00:00', arrive_at: '2027-03-12T10:30:00', duration_min: 270, stops: 0, carriers: ['United Airlines'] } }
const hotels = { status: 'ok', checkin: '2027-03-12', checkout: '2027-03-15', rooms: 1, hotel_budget: 1252,
  picks: [{ role: 'cheapest', hotel_id: 'h1', name: 'Harbor Inn', total_price: 300, per_night: 100, rating: 8, distance_km: 1, latitude: 32.72, longitude: -117.17 }] }
const planned = { id: '1', pause: null, can_go_back: false, message: null, constraints,
  results: { flight_offers: { status: 'ok', cheapest_total: 248, recommended_offer_id: 'off1', shortlist: [flight], searches: [] }, hotel_options: hotels } }
const msg = (id: number, role: string, kind: string, content: string, stopped = false) => ({ id, role, kind, content, stopped, created_at: null })
const plan = msg(1, 'user', 'plan', 'Fly from Chicago to San Diego on March 12, one way, 3 nights')
const summary = msg(2, 'assistant', 'summary', 'Your flight is ORD to SAN, and Harbor Inn is $300.')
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

// Each POST /chats/1/plan/hotels: its body, answered with the plan (searched at once)
async function hotelSearches(page: Page, chat: { messages: object[] }) {
  const sent: unknown[] = []
  await page.route('**/api/chats/1/plan/hotels?*', (route) => {
    sent.push(route.request().postDataJSON())
    chat.messages = [...chat.messages, msg(10 + sent.length, 'user', 'hotels', 'Search hotels in San Diego, CA')]
    return stream(route, planned)
  })
  return sent
}

test('the bed opens the hotel card and searches hotels only', async ({ page }) => {
  const chat = { messages: [plan, summary], trip: planned }
  const sent = await hotelSearches(page, chat)
  let plans = 0
  await page.route('**/api/chats/1/plan?*', (route) => { plans++; return stream(route, planned) })
  await open(page, chat)
  // Travelers and budget are icons with their values; the bed says what's wished for
  await expect(page.getByRole('button', { name: 'Edit travelers' })).toHaveText('2')
  await expect(page.getByRole('button', { name: 'Edit budget' })).toHaveText('$1,500')
  const bed = page.getByRole('button', { name: 'Edit hotel wishes' })
  await expect(bed).toHaveAttribute('title', 'Hotel wishes: Pool')
  await bed.click()
  await expect(page.getByRole('button', { name: 'Remove Pool' })).toBeVisible()   // starts with the trip's wishes
  await page.getByLabel('Anything else you want in a hotel').fill('quiet room')
  await page.getByRole('button', { name: 'Search hotels', exact: true }).click()
  await expect.poll(() => sent).toEqual([{ answers: { hotel_preferences: { text: 'Pool, quiet room' } } }])
  expect(plans).toBe(0)
  await expect(page.getByRole('region', { name: 'Flights' })).toBeVisible()
})

test('a one-way trip’s nights search hotels only, with no question', async ({ page }) => {
  const chat = { messages: [plan, summary], trip: planned }
  const sent = await hotelSearches(page, chat)
  await open(page, chat)
  await page.getByRole('button', { name: 'Edit stay length' }).click()
  await expect(page.getByText('I’ll search hotels only for the new stay')).toBeVisible()
  await page.getByPlaceholder('1–30').fill('4')
  await page.getByRole('button', { name: 'Search hotels', exact: true }).click()
  await expect.poll(() => sent).toEqual([{ answers: { trip_nights: { value: 4 } } }])
  await expect(page.getByText('This plans the trip again')).toHaveCount(0)
})

test('other edits ask before planning again; Cancel keeps the change in the editor', async ({ page }) => {
  const requests: string[] = []
  await page.route('**/api/chats/1/plan?*', (route) => { requests.push(route.request().postDataJSON().request); return stream(route, planned) })
  await open(page, { messages: [plan, summary], trip: planned })
  await page.getByRole('button', { name: 'Edit budget' }).click()
  const box = page.getByPlaceholder('e.g. 1500')
  await box.fill('2000')
  await page.getByRole('button', { name: 'Update trip' }).click()
  await expect(page.getByText('This plans the trip again: new flight and hotel searches.')).toBeVisible()
  await page.getByRole('button', { name: 'Cancel' }).click()
  await expect(page.getByText('This plans the trip again')).toHaveCount(0)
  await expect(box).toHaveValue('2000')   // still there, to change or save
  await page.getByRole('button', { name: 'Update trip' }).click()
  await page.getByRole('button', { name: 'Continue' }).click()
  await expect.poll(() => requests.length).toBe(1)
  expect(requests[0]).toContain('total budget $2000')

  // Switching to driving asks too
  await page.getByRole('button', { name: /Edit mode/ }).click()
  await expect(page.getByText('Switch to driving?')).toBeVisible()
  await expect(page.getByText('This plans the trip again: new route and hotel searches.')).toBeVisible()
})

test('Edit hotel search starts with the hotel budget the flight leaves', async ({ page }) => {
  const budgetCard = { field: 'hotel_budget', text: 'What’s your hotel budget for the whole stay, in USD?', input: 'number', min: 1,
    prefill_value: 1252, note: 'Prefilled with the $1,252 left of your $1,500 budget after the $248 flight. Change it if you like.' }
  const nights = { field: 'trip_nights', text: 'How many nights do you want to stay?', input: 'number', min: 1, max: 30, required: true, prefill_value: 3 }
  const hotelCard = { field: 'hotel_preferences', text: 'Anything you want in a hotel?', input: 'text', tags: ['Gym'], prefill: { tags: ['Pool'], text: '' } }
  const asking = { ...planned, pause: { type: 'hotel_cards', error: null, cards: [nights, hotelCard, budgetCard] } }
  const chat = { messages: [plan, summary], trip: planned }
  const resumed: unknown[] = []
  await page.route('**/api/chats/1/plan/hotels?*', (route) => {
    chat.messages = [plan, summary, msg(3, 'user', 'hotels', 'Search hotels in San Diego, CA')]; chat.trip = asking
    return stream(route, asking)
  })
  await page.route('**/api/trips/1/resume?*', (route) => { resumed.push(route.request().postDataJSON().resume); return stream(route, planned) })
  await open(page, chat)
  await page.getByRole('button', { name: 'Edit hotel search' }).click()
  await expect(page.getByText(budgetCard.note)).toBeVisible()
  const budget = page.getByRole('spinbutton', { name: budgetCard.text })
  await expect(budget).toHaveValue('1252')
  await expect(page.getByRole('spinbutton', { name: nights.text })).toHaveValue('3')
  await expect(page.getByRole('button', { name: 'Find hotels' })).toBeEnabled()   // the nights it starts with count
  await budget.fill('1600')
  await page.getByRole('button', { name: 'Find hotels' }).click()
  await expect.poll(() => resumed).toEqual([{ answers: { hotel_budget: { value: 1600 } } }])
})

test('after ten hotel searches the chat says so instead of offering more', async ({ page }) => {
  const searched = Array.from({ length: 10 }, (_, k) => msg(3 + k, 'user', 'hotels', 'Search hotels in San Diego, CA'))
  await open(page, { messages: [plan, summary, ...searched, msg(20, 'assistant', 'summary', 'Your latest plan.')], trip: planned })
  await expect(page.getByText('This chat has searched hotels 10 times, the limit.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Edit hotel search' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Edit hotel wishes' })).toHaveCount(0)   // the bed isn't a button then
})

test('the corner switches a flight between one-way and round trip, after a confirm', async ({ page }) => {
  const requests: string[] = []
  await page.route('**/api/chats/1/plan?*', (route) => { requests.push(route.request().postDataJSON().request); return stream(route, planned) })
  await open(page, { messages: [plan, summary], trip: planned })
  await page.getByRole('button', { name: 'Edit one-way or round trip' }).click()
  await page.getByRole('button', { name: 'Round trip', exact: true }).click()
  await page.getByRole('button', { name: 'Update trip' }).click()
  await expect(page.getByText('This plans the trip again: new flight and hotel searches.')).toBeVisible()
  await page.getByRole('button', { name: 'Continue' }).click()
  await expect.poll(() => requests.length).toBe(1)
  expect(requests[0]).toContain('round trip, leaving 2027-03-12, for 3 nights')
})
