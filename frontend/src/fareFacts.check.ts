// Self-check for the fare facts under the fare chart button. Run: node src/fareFacts.check.ts
import assert from 'node:assert/strict'
import { fareFacts } from './fareFacts.ts'
import type { FlightOffer, FlightOffers, FlightSearchLog, FlightTrends } from './types.ts'

const slice = (origin: string, destination: string) =>
  ({ origin, destination, depart_at: '2027-03-12T08:00', arrive_at: '2027-03-12T11:00' }) as FlightOffer['outbound']
const offer = (perPerson: number, roundTrip = true, from = 'ORD', alt = false): FlightOffer => ({
  offer_id: 'o1', total_amount: perPerson * 2, per_person: perPerson, currency: 'USD', expires_at: '', tags: [],
  from_alternative_airport: alt, outbound: slice(from, 'AUS'), inbound: roundTrip ? slice('AUS', from) : null })
const search = (kind: FlightSearchLog['kind'], origin: string, cheapest: number | null, roundTrip = true): FlightSearchLog => ({
  origin, destination: 'AUS', depart_date: '2027-03-12', return_date: roundTrip ? '2027-03-16' : null,
  kind, offers: cheapest == null ? 0 : 5, cheapest_total: cheapest, error: null })
const trends: FlightTrends = { status: 'ok', home: { route: 'ORD-AUS', avg_fare: 210, has_data: true },
  options: [{ route: 'MDW-AUS', side: 'departure', airports: ['MDW'], distance_km: 20, avg_fare: 185, savings_each_way: 25, suggested: true }] }
const offers = (o: FlightOffer, searches: FlightSearchLog[] = []): FlightOffers =>
  ({ status: 'ok', shortlist: [o], recommended_offer_id: o.offer_id, searches })
const texts = (t: FlightTrends, o: FlightOffers | undefined, travelers = 2) => fareFacts(t, o, travelers).map((f) => f.text)

// A $340 round trip per person is $170 each way: $40 under the typical $210
assert.equal(texts(trends, offers(offer(340)))[0], 'Your fare is $40 below typical for this route: about $170 each way, against a typical $210.')
assert.equal(fareFacts(trends, offers(offer(340)), 2)[0].tone, 'good')
// One way isn't halved; within $10 (or 5%) is "about typical"
assert.equal(texts(trends, offers(offer(250, false)))[0], 'Your fare is $40 above typical for this route: about $250 each way, against a typical $210.')
assert.match(texts(trends, offers(offer(424)))[0], /^Your fare is about typical/)
// A flight from the alternative airport compares with that airport's typical fare
assert.match(texts(trends, offers(offer(370, true, 'MDW', true)))[0], /\$185\.$/)
// No flights: just the typical fare
assert.equal(texts(trends, undefined)[0], 'The typical fare on this route is $210 each way.')

// For these dates: totals are for both travelers and the round trip, so $800 is $200 each way per person
const dated = (s: FlightSearchLog[]) => texts(trends, offers(offer(400), s))[1]
assert.equal(dated([search('home', 'ORD', 800), search('alternative', 'MDW', 680), search('hub', 'MKE', 900)]),
  'Flying from MDW instead saves about $30 each way per person for your dates.')
assert.equal(dated([search('home', 'ORD', 800), search('alternative', 'MDW', 790)]), 'No nearby airport was cheaper for your dates.')
assert.equal(dated([search('home', 'ORD', null), search('alternative', 'MDW', 680)]),
  'Only nearby airports had flights for your dates: the cheapest flies from MDW.')
// Without searches at other airports, the fare history's savings, said as "typically"
assert.equal(dated([search('home', 'ORD', 800)]), 'Flying from MDW typically saves about $25 each way.')
assert.equal(texts({ ...trends, options: [{ ...trends.options![0], savings_each_way: 4 }] }, undefined)[1],
  'Nearby airports aren’t usually cheaper on this route.')
// Thin history is said so
assert.equal(texts({ ...trends, home: { ...trends.home!, limited_history: true } }, undefined).at(-1),
  'Few recent fares on this route, so “typical” is a rough guide.')
console.log('fare facts ok')
