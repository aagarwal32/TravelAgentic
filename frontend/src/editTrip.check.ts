// Self-check for boarding-pass edits. Run: node src/editTrip.check.ts
import assert from 'node:assert/strict'
import { applyEdit, describeTrip } from './editTrip.ts'

const c = {
  origin: 'Seattle', destination: 'Greenville', mode: 'fly', trip_type: 'round_trip',
  origin_place: { id: 'us-wa-seattle', city: 'Seattle', state: 'WA' },
  destination_place: { id: 'us-sc-greenville', city: 'Greenville', state: 'SC' },
  depart_date: '2027-03-05', return_date: '2027-03-09', trip_nights: 4, travelers: 2, budget: 1500, max_connections: 0,
}
assert.equal(describeTrip(c), 'Fly from Seattle, WA to Greenville, SC, round trip, leaving 2027-03-05, '
  + 'returning 2027-03-09, 2 people, total budget $1500, nonstop flights only')

// A new destination drops the resolved place, so the agent resolves the typed text again
const moved = applyEdit(c, 'destination', { text: 'Austin' })
assert.equal(moved.destination_place, null)
assert.match(describeTrip(moved), /to Austin,/)

// A new departure clears the old return date (it could now be before departure) but keeps nights
const flex = applyEdit(c, 'depart_date', { value: { start: '2027-04-01', end: '2027-04-30' } })
assert.match(describeTrip(flex), /leaving any day from 2027-04-01 to 2027-04-30, for 4 nights/)
assert.match(describeTrip(applyEdit(c, 'depart_date', { text: 'sometime in May' })), /leaving sometime in May/)

assert.match(describeTrip(applyEdit(c, 'travelers', { value: 1 })), /, 1 person,/)
console.log('edit sentences ok')
