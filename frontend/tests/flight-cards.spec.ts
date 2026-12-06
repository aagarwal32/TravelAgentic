import { expect, test, type Page } from '@playwright/test'

// The flight card: each flight leads with its airline's logo (initials without one), shows its
// connections, and its route line shows that flight on the map. Hotel cards show their key
// photo, still there once opened. (Map requests are blocked: no Mapbox token used.)
const alice = { id: 1, username: 'alice', email: 'alice@example.org', first_name: null, last_name: null }
const place = (city: string, state: string, latitude: number, longitude: number) => ({ id: city, city, state, latitude, longitude, airports: [] })
// A 1x1 png, so no image is fetched from anywhere
const PNG = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==', 'base64')
const slice = (origin: string, destination: string, day: string, extra: object = {}) => ({ origin, destination,
  depart_at: `${day}T08:00:00`, arrive_at: `${day}T13:30:00`, duration_min: 330, stops: 0, carriers: ['Delta Air Lines'], ...extra })
const offer = { offer_id: 'o1', total_amount: 420, per_person: 420, currency: 'USD', expires_at: '2099-03-01T12:00:00Z',
  from_alternative_airport: false, tags: ['cheapest'],
  outbound: slice('ORD', 'SAN', '2027-03-12', { stops: 1, carriers: ['Delta Air Lines', 'Delta Air Lines'],
    connections: [{ airport: 'DFW', city: 'Dallas', layover_min: 130 }], logos: { 'Delta Air Lines': 'https://logos.test/DL.png' } }),
  inbound: slice('SAN', 'ORD', '2027-03-15', { carriers: ['Alaska Airlines'] }) }
const trip = { id: '1', pause: null, can_go_back: false, message: null,
  constraints: { origin: 'Chicago', destination: 'San Diego', mode: 'fly', trip_type: 'round_trip', travelers: 1, budget: 1500,
    depart_date: '2027-03-12', return_date: '2027-03-15', origin_place: place('Chicago', 'IL', 41.88, -87.63), destination_place: place('San Diego', 'CA', 32.72, -117.16) },
  results: { flight_offers: { status: 'ok', cheapest_total: 420, recommended_offer_id: 'o1', shortlist: [offer], searches: [] },
    hotel_options: { status: 'ok', checkin: '2027-03-12', checkout: '2027-03-15', rooms: 1, hotel_budget: 1080,
      picks: [{ role: 'cheapest', hotel_id: 'h1', name: 'Harbor Inn', total_price: 300, per_night: 100, rating: 8.2, distance_km: 1,
        latitude: 32.72, longitude: -117.17, photo: 'https://photos.test/h1.png' }] } } }

async function open(page: Page) {
  await page.route(/mapbox\.com/, (route) => route.abort())
  await page.route(/logos\.test|photos\.test/, (route) => route.fulfill({ contentType: 'image/png', body: PNG }))
  await page.route('**/api/auth/me', (route) => route.fulfill({ json: alice }))
  await page.route('**/api/auth/config', (route) => route.fulfill({ json: { google_client_id: null } }))
  await page.route('**/api/trips', (route) => route.fulfill({ json: [{ id: '1', title: 'San Diego', destination: null, status: 'done', updated_at: null }] }))
  await page.route('**/api/chats/1', (route) => route.fulfill({ json: { id: '1', title: 'San Diego', messages: [], trip } }))
  await page.route('**/api/hotels/h1*', (route) => route.fulfill({ json: { hotel_id: 'h1', name: 'Harbor Inn', stars: 3, rating: 8.2,
    address: null, important_information: null, description: null, images: [], amenities: [], check_in: null, check_out: null,
    room_offers: [], room_offers_error: null, rooms: [] } }))
  await page.goto('/')
  await page.getByText('San Diego', { exact: true }).first().click()
}

test('each flight shows its airline, connections and its own route button', async ({ page }) => {
  await open(page)
  const flights = page.getByRole('region', { name: 'Flights' })
  await expect(flights.getByRole('img', { name: 'Delta Air Lines' })).toHaveAttribute('src', 'https://logos.test/DL.png')
  await expect(flights.getByRole('img', { name: 'Alaska Airlines' })).toHaveText('AA')   // no logo: initials
  await expect(flights.getByText('1 stop (DFW) · Delta Air Lines')).toBeVisible()
  const departure = flights.getByRole('button', { name: 'Show the departure route on the map' })
  const back = flights.getByRole('button', { name: 'Show the return route on the map' })
  await expect(departure).toHaveAttribute('aria-pressed', 'true')   // the departure is shown first
  await back.click()
  await expect(back).toHaveAttribute('aria-pressed', 'true')
  await expect(departure).toHaveAttribute('aria-pressed', 'false')
  await expect(page.getByRole('button', { name: 'Show the hotels' })).toBeVisible()   // the map is on the route
})

test('a hotel card shows its key photo, still there when opened', async ({ page }) => {
  await open(page)
  const hotels = page.getByRole('region', { name: 'Hotels' })
  const photo = hotels.locator('img[src="https://photos.test/h1.png"]')
  await expect(photo).toBeVisible()
  await hotels.getByText('Harbor Inn', { exact: true }).click()
  await expect(photo).toBeVisible()
})
