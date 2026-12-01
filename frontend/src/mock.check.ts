// Self-check for the mock backend's card flow. Run: node src/mock.check.ts
import assert from 'node:assert/strict'
import { resumeTrip, startTrip } from './mock.ts'
import { recommendedOffer } from './types.ts'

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
// The backend names the recommended offer; its id wins over tags and price
assert.equal(recommendedOffer(r.results.flight_offers)?.offer_id, 'off_sample')
const offers = r.results.flight_offers!
const pricier = { ...offers.shortlist![0], offer_id: 'off_pricier', total_amount: 999, tags: [] }
assert.equal(recommendedOffer({ ...offers, shortlist: [offers.shortlist![0], pricier], recommended_offer_id: 'off_pricier' })?.offer_id, 'off_pricier')
assert.equal(recommendedOffer({ ...offers, shortlist: [pricier, offers.shortlist![0]], recommended_offer_id: undefined })?.offer_id, 'off_sample')
assert.equal(recommendedOffer({ status: 'empty' }), undefined)

// A one-way trip without nights is offered the nights card with the optional ones
let one = await startTrip('anything')
for (const [, answer] of [...steps.slice(0, 4), ['trip_type', { value: 'one_way' }], ...steps.slice(5, 8)] as [string, unknown][])
  one = await resumeTrip(one.id, answer)
assert.ok(one.pause?.type === 'optional_cards')
assert.ok(one.pause.cards.some((c) => c.field === 'trip_nights'))
console.log('mock flow ok')
