import { expect, test, type Page } from '@playwright/test'

// An open hotel card fits its width, its photos open larger and step through, and room types
// open their details (map requests are blocked: no Mapbox token used)
const alice = { id: 1, username: 'alice', email: 'alice@example.org', first_name: null, last_name: null }
const place = (city: string, state: string, latitude: number, longitude: number) => ({ id: city, city, state, latitude, longitude })
const pick = (id: string, total: number) => ({ role: 'other', hotel_id: id, name: `Hotel ${id}`, address: '1 Main St',
  total_price: total, per_night: total / 2, rating: 8, distance_km: 1, latitude: 28.4, longitude: -81.5 })
const trip = {
  id: '1', pause: null, can_go_back: false, message: null,
  constraints: { origin: 'Tampa', destination: 'Orlando', mode: 'drive', travelers: 1, trip_nights: 2,
    origin_place: place('Tampa', 'FL', 27.95, -82.46), destination_place: place('Orlando', 'FL', 28.54, -81.38) },
  results: { hotel_options: { status: 'ok', checkin: '2027-03-12', checkout: '2027-03-14', rooms: 1, picks: [pick('a', 220)] } },
}
// Plain colored photos, so nothing is fetched
const photo = (color: string) => `data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" width="600" height="400"><rect width="600" height="400" fill="${color}"/></svg>`)}`
const amenities = ['Shower', 'Flat-screen TV', 'Mini-fridge', 'Coffee maker', 'Hairdryer', 'Iron', 'Safe', 'Desk', 'Telephone', 'Air conditioning']
const details = {
  hotel_id: 'a', name: 'Hotel a', stars: 3, rating: 8, address: '1 Main St', important_information: null,
  description: 'A long description that goes on and on about the lobby, the pool, the views and the breakfast. '.repeat(4),
  images: ['#f87171', '#fb923c', '#facc15', '#4ade80', '#38bdf8', '#818cf8', '#e879f9', '#94a3b8'].map(photo),
  amenities: ['Free WiFi', 'Pool', 'Fitness center', 'Parking', 'Restaurant', 'Bar', 'Spa', 'Business center'],
  check_in: '3:00 PM', check_out: '11:00 AM', room_offers_error: null,
  // Supplier rate names run long, in capitals
  room_offers: [{ room_name: '2 QUEEN BEDS NON SMOKING ROOM,50 INCH LCD TV-CABLE-CLOCK RADIO-COFFEE MAKER-HAIRDRYER-IRON',
    board_type: 'Room Only', refundable: false, total_price: 312.4, per_night: 156.2, sandbox: true }],
  rooms: [
    { name: 'Deluxe King Room with City View and Balcony', description: 'A bright room on a high floor.', size: '32 m2', sleeps: 2, beds: ['1 King bed'], amenities, photo: photo('#0ea5e9') },
    { name: 'Queen Room with Two Queen Beds and City View - Non-Smoking - High Floor', description: null, size: '36 sqm', sleeps: 4,
      beds: ['1 Extra-large double bed (Super-king size) (181-210 cm wide)'], amenities, photo: null },
  ],
}

async function openHotel(page: Page) {
  await page.route(/mapbox\.com/, (route) => route.abort())
  await page.route('**/api/auth/me', (route) => route.fulfill({ json: alice }))
  await page.route('**/api/auth/config', (route) => route.fulfill({ json: { google_client_id: null } }))
  await page.route('**/api/trips', (route) => route.fulfill({ json: [{ id: '1', title: 'Orlando', destination: null, status: 'done', updated_at: null }] }))
  await page.route('**/api/chats/1', (route) => route.fulfill({ json: { id: '1', title: 'Orlando', messages: [], trip } }))
  await page.route('**/api/hotels/a?*', (route) => route.fulfill({ json: details }))
  await page.goto('/')
  await page.getByText('Orlando', { exact: true }).first().click()
  await page.getByRole('button', { name: 'Details & map' }).click()
  await expect(page.getByText('Room types')).toBeVisible()
}

test('an open hotel card fits its width', async ({ page }) => {
  await openHotel(page)
  const card = page.locator('#hotel-a')
  const right = async () => { const b = (await card.boundingBox())!; return b.x + b.width }
  // The description, amenities and rooms all end inside the card
  for (const part of [page.getByText('A long description').first(), page.getByText('Business center'),
    page.getByRole('button', { name: /Deluxe King Room/ }), page.getByRole('button', { name: /Two Queen Beds and City View/ }),
    page.locator('li', { hasText: '2 QUEEN BEDS' })]) {
    await expect.poll(async () => { const b = (await part.boundingBox())!; return b.x + b.width <= await right() }).toBe(true)
  }
})

test('photos open larger and step through, with buttons and arrow keys', async ({ page }) => {
  await openHotel(page)
  // The strip has a › button for more photos
  await page.getByRole('button', { name: 'More photos' }).click()
  await expect(page.getByRole('button', { name: 'Earlier photos' })).toBeVisible()

  await page.getByRole('button', { name: 'Photo 2 of 8: view larger' }).click()
  const viewer = page.getByRole('dialog', { name: 'Photos of Hotel a' })
  await expect(viewer.getByText('2 / 8')).toBeVisible()
  await viewer.getByRole('button', { name: 'Next photo' }).click()
  await expect(viewer.getByText('3 / 8')).toBeVisible()
  await page.keyboard.press('ArrowLeft')
  await page.keyboard.press('ArrowLeft')
  await page.keyboard.press('ArrowLeft')
  await expect(viewer.getByText('8 / 8')).toBeVisible()   // wraps around
  await page.keyboard.press('Escape')
  await expect(viewer).toHaveCount(0)
  // Closing the viewer leaves the hotel open and selected
  await expect(page.getByText('Room types')).toBeVisible()
  await expect(page.locator('#hotel-a')).toHaveClass(/outline-amber-300\/70/)
})

test('a room type opens all its details', async ({ page }) => {
  await openHotel(page)
  await page.getByRole('button', { name: /Deluxe King Room/ }).click()
  const room = page.getByRole('dialog', { name: 'Deluxe King Room with City View and Balcony' })
  await expect(room.getByText('A bright room on a high floor.')).toBeVisible()
  for (const a of amenities) await expect(room.getByText(a, { exact: true })).toBeVisible()
  await room.getByRole('button', { name: 'Close' }).click()
  await expect(room).toHaveCount(0)
  await expect(page.getByText('Room types')).toBeVisible()
})
