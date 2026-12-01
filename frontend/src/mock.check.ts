// Self-check for the mock backend's card flow. Run: node src/mock.check.ts
import assert from 'node:assert/strict'
import { resumeTrip, startTrip } from './mock.ts'

const field = (r: Awaited<ReturnType<typeof startTrip>>) =>
  r.pause?.type === 'required_question' ? r.pause.card.field : r.pause?.type ?? 'done'

let r = await startTrip('anything')
assert.equal(field(r), 'origin')
// A picked value on a text card is rejected and the same card comes back with an error
r = await resumeTrip(r.id, { value: 'Chicago' })
assert.equal(field(r), 'origin')
assert.ok(r.pause?.type === 'required_question' && r.pause.error)

const steps: [string, unknown][] = [
  ['origin', { text: 'Chicago' }],
  ['destination', { text: 'Greenville' }],
  ['destination_place', { value: 'us-sc-greenville' }],
  ['mode', { value: 'fly' }],
  ['trip_type', { value: 'round_trip' }],
  ['budget', { value: 1500 }],
  ['travelers', { value: 2 }],
  ['depart_date', { value: { start: '2027-03-01', end: '2027-03-31' } }],
  ['trip_nights', { value: 4 }], // a date window asks for nights, not a return date
]
for (const [f, answer] of steps) {
  assert.equal(field(r), f)
  r = await resumeTrip(r.id, answer)
}
assert.equal(field(r), 'optional_cards')
assert.ok(r.pause?.type === 'optional_cards')
assert.deepEqual(r.pause.cards.map((c) => c.field), ['max_connections', 'activities', 'hotel_preferences'])

r = await resumeTrip(r.id, { answers: { max_connections: { value: 0 } } })
assert.equal(field(r), 'done')
assert.equal(r.constraints.max_connections, 0)
assert.equal((r.constraints.destination_place as { state: string }).state, 'SC')
assert.ok(r.results.flight_offers && r.results.hotel_options)
console.log('mock flow ok')
