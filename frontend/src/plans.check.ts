// Self-check for saving finished plans and browsing them (plans.ts in mock mode) and the
// Explore labels (planFormat.ts). Run: node src/plans.check.ts
import assert from 'node:assert/strict'
import { resumeTrip, startTrip } from './mock.ts'
import { datesLabel, itineraryLabel, tripLabel } from './planFormat.ts'
import { getPlan, listPlans, savePlan } from './plans.ts'

// A mock trip planned to the end: Chicago to Greenville, SC, a March window, 4 nights
let trip = await startTrip('anything')
const answers: unknown[] = [
  { text: 'Chicago' }, { text: 'Greenville' }, { value: 'us-sc-greenville' }, { value: 'fly' }, { value: 'round_trip' },
  { value: 1500 }, { value: 2 }, { value: { start: '2027-03-01', end: '2027-03-31' } }, { value: 4 },
]
for (const answer of answers) {
  assert.equal(trip.generation, null) // nothing to save while a question is open
  trip = await resumeTrip(trip.id, answer)
}
assert.equal(trip.pause?.type, 'optional_cards')
assert.equal(trip.generation, null)
trip = await resumeTrip(trip.id, { answers: {} })
assert.equal(trip.pause, null)
assert.ok(trip.generation?.id)
assert.equal(trip.generation.saved_plan_id, null)

// Nothing saved yet
assert.deepEqual(await listPlans(), { items: [], total: 0, limit: 12, offset: 0 })

// Saving the finished plan, then retrying, gives one plan
const plan = await savePlan(trip)
assert.match(plan.id, /^[0-9a-f]{32}$/)
const again = await savePlan(trip)
assert.equal(again.id, plan.id)
assert.equal((await listPlans()).total, 1)
// The trip now says it's saved, so a reopened plan shows "Saved" instead of saving again
const reread = await resumeTrip(trip.id, {})
assert.equal(reread.generation?.id, trip.generation.id)
assert.equal(reread.generation?.saved_plan_id, plan.id)

// What was saved: the plan as planned, nothing filled in
assert.equal(plan.origin, 'Chicago') // the mock's typed cities have no state
assert.equal(plan.destination, 'Greenville, SC')
assert.deepEqual(plan.dates, { depart_date: null, flexible_start: '2027-03-01', flexible_end: '2027-03-31', return_date: null, nights: 4 })
assert.equal(plan.travelers, 2)
assert.equal(plan.budget_usd, 1500)
assert.equal(plan.flights?.options[0].recommended, true)
assert.equal(plan.flight_total_usd, 248.3)
assert.equal(plan.stay?.hotels.length, 2)
assert.equal(plan.hotel_from_usd, 312.4)
// The sample flight lands the day of check-in, so the flight comes first that day
assert.deepEqual(plan.itinerary.map((i) => [i.kind, i.date]),
  [['outbound_flight', '2027-03-12'], ['check_in', '2027-03-12'], ['check_out', '2027-03-15']])
// No provider ids, expiry times or account details in the public shape
const json = JSON.stringify(plan)
for (const secret of ['off_sample', 'lp1', 'lp2', 'expires_at', 'offer_id', 'hotel_id', 'demo', 'user', 'email', 'constraints'])
  assert.ok(!json.includes(secret), `public plan includes ${secret}`)

// The list holds summaries only; one plan opens with its details
const page = await listPlans()
assert.deepEqual(Object.keys(page.items[0]).sort(), ['budget_usd', 'dates', 'destination', 'flight_total_usd', 'hotel_count',
  'hotel_from_usd', 'id', 'mode', 'origin', 'saved_at', 'travelers', 'trip_type'])
assert.deepEqual(await getPlan(plan.id), plan)
assert.equal(await getPlan('0'.repeat(32)), null)

// Only a finished run the mock planned can be saved; a forged run id or an unfinished trip can't
await assert.rejects(savePlan({ ...trip, generation: { id: 'mock-run-999999', saved_plan_id: null } }))
await assert.rejects(savePlan({ ...trip, generation: null }), /isn’t finished/)
assert.equal((await listPlans()).total, 1)

// Labels
assert.equal(datesLabel({ depart_date: null, flexible_start: null, flexible_end: null, return_date: null, nights: null }), 'Dates not set')
assert.match(datesLabel(plan.dates), /^Leaves Mar 1–31(, 2027)? · 4 nights$/)
assert.match(datesLabel({ depart_date: '2027-03-10', flexible_start: null, flexible_end: null, return_date: '2027-03-14', nights: 4 }),
  /^Wed, Mar 10(, 2027)? → Sun, Mar 14(, 2027)? · 4 nights$/)
assert.equal(tripLabel({ mode: 'drive', trip_type: null, travelers: 1 }), 'Road trip · 1 traveler')
assert.equal(tripLabel({ mode: 'fly', trip_type: 'round_trip', travelers: 2 }), 'Round trip · 2 travelers')
assert.equal(tripLabel({ mode: 'fly', trip_type: 'one_way', travelers: 3 }), 'One-way flight · 3 travelers')
assert.equal(itineraryLabel({ date: '2027-03-12', kind: 'outbound_flight', time: '2027-03-12T08:05:00', origin: 'ORD', destination: 'FLL' }),
  'Fly ORD → FLL')
assert.equal(itineraryLabel({ date: '2027-03-15', kind: 'check_out', time: null, origin: null, destination: null }), 'Check out')

console.log('saved plans ok')
