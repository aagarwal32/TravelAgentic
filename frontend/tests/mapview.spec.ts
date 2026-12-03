import { expect, test } from '@playwright/test'

// A finished driving trip with hotels: the map button switches between the hotels and the
// route, and scrolling the results doesn't (map requests are blocked: no Mapbox token used)
const alice = { id: 1, username: 'alice', email: 'alice@example.org', first_name: null, last_name: null }
const place = (city: string, state: string, latitude: number, longitude: number) => ({ id: city, city, state, latitude, longitude })
const pick = (id: string, total: number, latitude: number, longitude: number) => ({ role: 'other', hotel_id: id, name: `Hotel ${id}`,
  total_price: total, per_night: total / 2, rating: 8, distance_km: 1, latitude, longitude })
const trip = {
  id: '1', pause: null, can_go_back: false, message: null,
  constraints: { origin: 'Tampa', destination: 'Orlando', mode: 'drive', travelers: 1, trip_nights: 2,
    origin_place: place('Tampa', 'FL', 27.95, -82.46), destination_place: place('Orlando', 'FL', 28.54, -81.38) },
  results: { hotel_options: { status: 'ok', checkin: '2027-03-12', checkout: '2027-03-14', rooms: 1,
    picks: [pick('a', 220, 28.38, -81.55), pick('b', 254, 28.36, -81.53)] } },
}

test('the map button switches between the hotels and the route; scrolling does not', async ({ page }) => {
  await page.route(/mapbox\.com/, (route) => route.abort())
  await page.route('**/api/auth/me', (route) => route.fulfill({ json: alice }))
  await page.route('**/api/auth/config', (route) => route.fulfill({ json: { google_client_id: null } }))
  await page.route('**/api/trips', (route) => route.fulfill({ json: [{ id: '1', title: 'Orlando', destination: null, status: 'done', updated_at: null }] }))
  await page.route('**/api/chats/1', (route) => route.fulfill({ json: { id: '1', title: 'Orlando', messages: [], trip } }))
  await page.goto('/')
  await page.getByText('Orlando', { exact: true }).first().click()

  // A finished plan opens on the hotels, so the button offers the route
  const showRoute = page.getByRole('button', { name: 'Show the route' })
  await expect(showRoute).toBeVisible()
  // Scrolling the results to the hotels and back leaves the view alone
  await page.getByRole('region', { name: 'Hotels' }).scrollIntoViewIfNeeded()
  await page.getByText('Your trip is ready').scrollIntoViewIfNeeded()
  await expect(showRoute).toBeVisible()

  await showRoute.click()
  const showHotels = page.getByRole('button', { name: 'Show the hotels' })
  await expect(showHotels).toBeVisible()
  await showHotels.click()
  await expect(showRoute).toBeVisible()
})
