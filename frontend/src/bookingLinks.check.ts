// Self-check for booking links. Run: node src/bookingLinks.check.ts
import assert from 'node:assert/strict'
import { bookingUrl, googleFlightsUrl } from './bookingLinks.ts'

const slice = (o: string, d: string, at: string) => ({ origin: o, destination: d, depart_at: at, arrive_at: at, duration_min: 0, stops: 0, carriers: [] })
const offer = { offer_id: 'x', total_amount: 1, per_person: 1, currency: 'USD', expires_at: '', from_alternative_airport: false, tags: [],
  outbound: slice('ORD', 'AUS', '2027-02-12T22:18:00'), inbound: slice('AUS', 'ORD', '2027-02-16T06:04:00') }
assert.equal(decodeURIComponent(googleFlightsUrl(offer, 2).split('q=')[1]),
  'Flights from ORD to AUS on 2027-02-12 through 2027-02-16 for 2 adults')
assert.match(decodeURIComponent(googleFlightsUrl({ ...offer, inbound: null })), /on 2027-02-12 one way for 1 adult$/)

const url = new URL(bookingUrl({ name: 'Austin Marriott Downtown' }, 'Austin, TX', { checkin: '2027-02-12', checkout: '2027-02-16', rooms: 1 }, 2))
assert.equal(url.searchParams.get('ss'), 'Austin Marriott Downtown')
assert.equal(new URL(bookingUrl({ name: null }, 'Austin, TX', {})).searchParams.get('ss'), 'Austin, TX')
assert.equal(url.searchParams.get('checkin'), '2027-02-12')
assert.equal(url.searchParams.get('group_adults'), '2')
console.log('booking links ok')
