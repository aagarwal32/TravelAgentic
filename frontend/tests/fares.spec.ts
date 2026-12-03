import { expect, test } from '@playwright/test'

const alice = { id: 1, username: 'alice', email: 'alice@example.org', first_name: null, last_name: null }
const slice = (origin: string, destination: string) => ({ origin, destination, depart_at: '2027-03-12T08:00:00', arrive_at: '2027-03-12T11:00:00',
  duration_minutes: 180, stops: 0, carriers: ['AA'], segments: [] })
const trip = {
  id: '1', pause: null, can_go_back: false, message: null,
  constraints: { origin: 'Chicago', destination: 'Austin', mode: 'fly', travelers: 2 },
  results: {
    flight_trends: { status: 'ok', home: { route: 'ORD-AUS', avg_fare: 210, has_data: true },
      options: [{ route: 'MDW-AUS', side: 'departure', airports: ['MDW'], distance_km: 20, avg_fare: 185, savings_each_way: 25, suggested: true, kind: 'alternative' }],
      chart: { x: ['Q1 2025', 'Q2 2025', 'Q3 2025', 'Q4 2025'], years: '2025', note: '', series: [
        { label: 'Your route', values: [220, 205, 230, 210], home: true },
        { label: 'From Chicago Midway, IL (MDW)', values: [190, 180, 200, 185], home: false, kind: 'alternative' }] } },
    flight_offers: { status: 'ok', recommended_offer_id: 'o1', shortlist: [{ offer_id: 'o1', total_amount: 680, per_person: 340, currency: 'USD',
      expires_at: '', from_alternative_airport: false, tags: ['best_balance'], outbound: slice('ORD', 'AUS'), inbound: slice('AUS', 'ORD') }],
      searches: [
        { origin: 'ORD', destination: 'AUS', depart_date: '2027-03-12', return_date: '2027-03-16', kind: 'home', offers: 4, cheapest_total: 680, error: null },
        { origin: 'MDW', destination: 'AUS', depart_date: '2027-03-12', return_date: '2027-03-16', kind: 'alternative', offers: 3, cheapest_total: 600, error: null }] },
  },
}

test('the fare card leads with facts and shows the chart on request', async ({ page }) => {
  await page.route('**/api/auth/me', route => route.fulfill({ json: alice }))
  await page.route('**/api/auth/config', route => route.fulfill({ json: { google_client_id: null } }))
  await page.route('**/api/trips', route => route.fulfill({ json: [{ id: '1', title: 'Austin', destination: null, status: 'done', updated_at: null }] }))
  await page.route('**/api/chats/1', route => route.fulfill({ json: { id: '1', title: 'Austin', messages: [], trip } }))
  await page.goto('/')
  await page.getByText('Austin', { exact: true }).first().click()

  const button = page.getByRole('button', { name: 'Display fare chart' })
  await expect(button).toBeVisible()
  await expect(page.getByText('Your fare is $40 below typical for this route')).toBeVisible()
  await expect(page.getByText('Flying from MDW instead saves about $20 each way per person for your dates.')).toBeVisible()
  await expect(page.getByRole('img', { name: /Average fare by quarter/ })).toHaveCount(0)

  await button.click()
  await page.waitForTimeout(450) // axes in, lines not yet
  await page.locator('#fare-chart').screenshot({ path: '/private/tmp/claude-501/-Users-arjuna-Documents-VScode-sigaida-project-travel-agentic/87f43c3c-f6af-495a-bb0b-496d1c194bcb/scratchpad/fare-1-axes.png' })
  const chart = page.getByRole('img', { name: /Average fare by quarter/ })
  await expect(chart).toBeVisible()
  await page.waitForTimeout(1600)
  await page.locator('#fare-chart').evaluate((el) => el.closest('.glass')!.scrollIntoView())
  await page.locator('#fare-chart').evaluate((el) => el.closest('.glass')!.setAttribute('data-shot', '1'))
  await page.locator('[data-shot]').screenshot({ path: '/private/tmp/claude-501/-Users-arjuna-Documents-VScode-sigaida-project-travel-agentic/87f43c3c-f6af-495a-bb0b-496d1c194bcb/scratchpad/fare-2-card.png' })
  // The facts stay below the chart
  const chartBox = (await chart.boundingBox())!, factBox = (await page.getByText('Your fare is $40 below').boundingBox())!
  expect(factBox.y).toBeGreaterThan(chartBox.y + chartBox.height)

  await page.getByRole('button', { name: 'Hide fare chart' }).click()
  await expect(chart).toHaveCount(0, { timeout: 500 }) // hiding is quick
  await expect(page.getByText('Your fare is $40 below typical for this route')).toBeVisible()
})
