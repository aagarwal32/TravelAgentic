// Self-check for boarding-pass edits. Run: node src/editTrip.check.ts
import assert from 'node:assert/strict'
import { applyEdit, describeTrip, editCard, hotelCard, hotelOnlyEdit, hotelWishes } from './editTrip.ts'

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
// One-way: the stay is measured in nights, and the derived return date isn't restated
const oneWay = { ...c, trip_type: 'one_way', return_date: null, trip_nights: null }
assert.equal(editCard('return', oneWay).input, 'number')
const staying = applyEdit(oneWay, 'return', { value: 3 })
assert.equal(staying.trip_nights, 3)
assert.match(describeTrip({ ...staying, return_date: '2027-03-08' }), /one-way, leaving 2027-03-05, for 3 nights,/)
// A drive is never one-way or round trip: its stay is nights, whatever trip_type it carries
const drive = { ...c, mode: 'drive', trip_type: null, max_connections: null, return_date: '2027-03-07', trip_nights: 2 }
assert.equal(editCard('return', drive).input, 'number')
assert.equal(applyEdit(drive, 'return', { value: 5 }).trip_nights, 5)
assert.equal(describeTrip({ ...drive, trip_type: 'one_way' }),
  'Drive from Seattle, WA to Greenville, SC, leaving 2027-03-05, for 2 nights, 2 people, total budget $1500')
// Hotel-only edits: a one-way flight's or a drive's nights; everything else plans again
assert.equal(hotelOnlyEdit('return', oneWay), true)
assert.equal(hotelOnlyEdit('return', drive), true)
assert.equal(hotelOnlyEdit('return', c), false) // a round trip's return is a flight
assert.equal(hotelOnlyEdit('budget', oneWay), false)
// The bed's hotel card starts with the trip's wishes
const wishes = { ...c, hotel_amenities: ['pool', 'wifi'], hotel_area: 'Balboa Park, San Diego, CA', hotel_preferences: 'quiet room' }
assert.deepEqual(hotelCard(wishes).prefill, { tags: ['Pool', 'WiFi', 'Near Balboa Park'], text: 'quiet room' })
assert.deepEqual(hotelCard(wishes).tags, ['Breakfast', 'Parking', 'Gym'])
assert.equal(hotelWishes(wishes), 'Pool, WiFi, Near Balboa Park, quiet room')
assert.equal(hotelWishes(c), '')
// One-way <-> round trip: a round trip's return becomes nights; a one-way's nights set the return
const roundTrip = { ...c, trip_type: 'round_trip', return_date: '2027-03-08', trip_nights: null }
const oneWayNow = applyEdit(roundTrip, 'trip_type', { value: 'one_way' })
assert.deepEqual([oneWayNow.trip_type, oneWayNow.return_date, oneWayNow.trip_nights], ['one_way', null, 3])
assert.match(describeTrip(oneWayNow), /one-way, leaving 2027-03-05, for 3 nights,/)
const backAgain = applyEdit({ ...oneWayNow }, 'trip_type', { value: 'round_trip' })
assert.match(describeTrip(backAgain), /round trip, leaving 2027-03-05, for 3 nights,/)
assert.equal(editCard('trip_type', c).options?.length, 2)
console.log('edit sentences ok')
