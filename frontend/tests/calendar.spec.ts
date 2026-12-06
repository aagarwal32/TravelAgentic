import { expect, test, type Page } from '@playwright/test'

// The date cards' calendar: two months, past days disabled, an exact date or a range from
// two clicks, and keyboard moves. The clock is fixed to Wed, March 10, 2027 so the days are
// known. (Map requests are blocked: no Mapbox token used.)
const alice = { id: 1, username: 'alice', email: 'alice@example.org', first_name: null, last_name: null }
const request = { id: 7, role: 'user', content: 'Fly from Chicago to Austin', kind: 'plan', created_at: null }
const list = [{ id: '1', title: 'Austin', destination: null, status: 'asking', updated_at: null }]
const depart = { field: 'depart_date', text: 'When do you want to leave?', input: 'date_or_range', allow_text: true }
const back = { field: 'return_date', text: 'When do you want to come back?', input: 'date', min: '2027-03-15' }

async function stub(page: Page, card: object) {
  await page.clock.setFixedTime(new Date(2027, 2, 10, 10))
  await page.route(/mapbox\.com/, (route) => route.abort())
  await page.route('**/api/auth/me', (route) => route.fulfill({ json: alice }))
  await page.route('**/api/auth/config', (route) => route.fulfill({ json: { google_client_id: null } }))
  await page.route('**/api/trips', (route) => route.fulfill({ json: list }))
  const trip = { id: '1', can_go_back: false, constraints: { origin: 'Chicago', destination: 'Austin' }, results: {}, message: null,
    pause: { type: 'required_question', card, error: null } }
  await page.route('**/api/chats/1', (route) => route.fulfill({ json: { id: '1', title: 'Austin', messages: [request], trip } }))
  const sent: unknown[] = []
  await page.route('**/api/trips/1/resume*', (route) => { sent.push(route.request().postDataJSON().resume); return route.abort() })
  await page.goto('/')
  await page.getByText('Austin', { exact: true }).first().click()
  return sent
}

const day = (page: Page, name: string) => page.getByRole('button', { name, exact: true })

test('an exact date: two months shown, past days disabled', async ({ page }) => {
  const sent = await stub(page, depart)
  await expect(page.getByText('March 2027')).toBeVisible()
  await expect(page.getByText('April 2027')).toBeVisible()
  await expect(day(page, 'Tuesday, March 9, 2027')).toBeDisabled()
  await expect(day(page, 'Wednesday, March 10, 2027')).toBeEnabled()
  await expect(page.getByRole('button', { name: 'Previous month' })).toBeDisabled()
  await day(page, 'Friday, March 12, 2027').click()
  await expect(page.getByText('Leaving Fri, Mar 12')).toBeVisible()
  await page.getByRole('button', { name: 'Continue' }).click()
  await expect.poll(() => sent).toEqual([{ value: '2027-03-12' }])
})

test('a flexible range: two clicks, and a click before the start starts again', async ({ page }) => {
  const sent = await stub(page, depart)
  await page.getByRole('radio', { name: 'Flexible range' }).click()
  await day(page, 'Saturday, March 20, 2027').click()
  await expect(page.getByText('now pick the latest day')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Continue' })).toBeDisabled()
  await day(page, 'Monday, March 15, 2027').click() // before the start: a new start
  await page.getByRole('button', { name: 'Next month' }).click()
  await day(page, 'Friday, April 2, 2027').click()
  await expect(page.getByText('Any day from Mon, Mar 15 to Fri, Apr 2')).toBeVisible()
  await expect(day(page, 'Friday, April 2, 2027')).toHaveAttribute('aria-pressed', 'true')
  await page.getByRole('button', { name: 'Continue' }).click()
  await expect.poll(() => sent).toEqual([{ value: { start: '2027-03-15', end: '2027-04-02' } }])
})

test('arrow keys and Page Down move between days', async ({ page }) => {
  await stub(page, depart)
  await day(page, 'Friday, March 12, 2027').click()
  await page.keyboard.press('ArrowRight')
  await expect(day(page, 'Saturday, March 13, 2027')).toBeFocused()
  await page.keyboard.press('ArrowDown')
  await expect(day(page, 'Saturday, March 20, 2027')).toBeFocused()
  await page.keyboard.press('PageDown')
  await page.keyboard.press('PageDown') // past April: the months move along
  await expect(day(page, 'Thursday, May 20, 2027')).toBeFocused()
  await expect(page.getByText('March 2027')).toHaveCount(0)
  await page.keyboard.press('Enter')
  await expect(page.getByText('Leaving Thu, May 20')).toBeVisible()
})

test('a return date starts at the earliest departure', async ({ page }) => {
  const sent = await stub(page, back)
  await expect(day(page, 'Sunday, March 14, 2027')).toBeDisabled()
  await day(page, 'Tuesday, March 16, 2027').click()
  await expect(page.getByText('Coming back Tue, Mar 16')).toBeVisible()
  await page.getByRole('button', { name: 'Continue' }).click()
  await expect.poll(() => sent).toEqual([{ value: '2027-03-16' }])
})

test('a drive leaves on one day: no range, with why when a window was given', async ({ page }) => {
  const sent = await stub(page, { ...depart, text: 'Which day do you want to leave?', exact_only: true,
    hint: 'A road trip needs one departure day. You said between Mar 1 and Mar 31.' })
  await expect(page.getByText('A road trip needs one departure day.')).toBeVisible()
  await expect(page.getByRole('radiogroup', { name: 'Date type' })).toHaveCount(0)
  await day(page, 'Friday, March 12, 2027').click()
  await page.getByRole('button', { name: 'Continue' }).click()
  await expect.poll(() => sent).toEqual([{ value: '2027-03-12' }])
})
