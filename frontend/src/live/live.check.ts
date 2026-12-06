// Self-check for the live map's playback model. Run: node src/live/live.check.ts
// Replays a recorded stream (Urbana → Orlando near Walt Disney World: real fare and airport
// data, stand-in flight and hotel results) through the same functions the map uses.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import type { AgentEvent } from '../api.ts'
import { candidateKeys, dwell, emptyLive, expand, replayAll, step, type Item } from './reduce.ts'

const lines = readFileSync(new URL('./fixtures/urbana-orlando.jsonl', import.meta.url), 'utf8').trim().split('\n').map((l) => JSON.parse(l))
const events: AgentEvent[] = lines.filter((l) => l.type)   // {"node"} lines are step ends, not events
// As App.tsx builds them: airports already shown as candidates are marked seen
const items = events.reduce<Item[]>((all, e) => [...all, ...expand(e, candidateKeys(all))], [])
const end = replayAll(items)

// Each side zooms into its search radius, then each airport weighed drops on its own: yours
// first, then every nearby one with a verdict and the reason
assert.deepEqual(end.scans.map((x) => `${x.side}:${x.radius_km}`), ['origin:400', 'destination:400'])
assert.deepEqual(end.candidates.filter((c) => c.side === 'origin').map((c) => `${c.code}:${c.verdict}`),
  ['CMI:home', 'PIA:near_miss', 'IND:alternative', 'ORD:hub', 'STL:skipped', 'MLI:skipped', 'FWA:skipped', 'SDF:skipped', 'MKE:skipped'])
assert.equal(end.candidates.find((c) => c.code === 'SDF')?.reason, '39% cheaper, but IND is closer at a similar fare')
// The search airports were already on the map as candidates: no second drop, no extra time
const airportItems = items.filter((i) => i.kind === 'airport')
assert.ok(airportItems.length === 5 && airportItems.every((i) => i.kind === 'airport' && i.seen && dwell(i) === 0))
assert.deepEqual(end.airports.map((a) => `${a.side}:${a.code}:${a.role}`),
  ['origin:CMI:home', 'origin:IND:alternative', 'origin:PIA:near_miss', 'origin:ORD:hub', 'destination:MCO:home'])
// Every search ends, and the pick is the recommended one
assert.deepEqual(end.searches.map((q) => `${q.from}-${q.to}:${q.status}`), ['CMI-MCO:empty', 'IND-MCO:done', 'ORD-MCO:done', 'PIA-MCO:done'])
assert.equal(end.pick?.from, 'IND')
// The hotel search starts at the area, widens, then moves to the city
assert.deepEqual(end.centers.map((c) => `${c.source}:${c.because ?? ''}`), ['area:', 'city:over_budget'])
assert.deepEqual(end.rings.map((r) => `${r.center}:${r.radius_km}:${r.status}`), ['0:3:done', '0:8:done', '0:15:done', '1:10:done'])
assert.equal(end.hotels.length, 3)
// The log holds only the agent's main points (the backend's sentences); captions go to the status line
const said = events.filter((e) => e.type === 'say').map((e) => e.text)
assert.deepEqual(end.comments.map((c) => c.text), said)
assert.ok(said.some((t) => String(t).startsWith('Skipped near Urbana, IL: ')))
let s = emptyLive(), statuses: string[] = [], zoomed = 0
for (const [i, item] of items.entries()) {
  s = step(s, item, i + 1)
  if (s.status) statuses.push(s.status)
  if (item.kind === 'scan' && s.focus?.kind === 'fit' && s.focus.maxZoom >= 7) zoomed++
}
assert.ok(statuses.includes('IND (Indianapolis), 169 km away, usually $201 each way: keeping it as a cheaper airport, at least 20% cheaper.'), statuses.join('\n'))
assert.ok(statuses.some((t) => t.startsWith('STL (St Louis), 240 km away, usually $220 each way: skipped, 32% cheaper, but IND is cheaper')))
assert.equal(zoomed, 2)   // each side's region fills the view
assert.ok(items.map((item, i) => step(emptyLive(), item, i).focus?.kind).filter((f) => f === 'fly').length >= 2)
// Long enough to follow (~40 s), not a minute and a half
const seconds = items.reduce((t, item) => t + dwell(item), 0) / 1000
assert.ok(seconds > 40 && seconds < 100, `playback takes ${seconds} s`)
// Unknown event types change nothing
assert.deepEqual(step(end, { kind: 'event', event: { seq: 99, type: 'something_new', node: null } }, 99), end)
console.log(`live playback ok (${items.length} items, ${seconds.toFixed(0)} s)`)

// Ten hotels: the first 5 drop at reading pace, the rest (behind "Show all") 4x faster
{
  const picks = Array.from({ length: 10 }, (_, k) => ({ hotel_id: `h${k}`, name: `H${k}`, lat: 28.4, lon: -81.5 + k / 100, role: 'other', total_price: 200 }))
  const items = expand({ seq: 1, type: 'hotels', node: 'hotel_search', picks } as AgentEvent, new Set())
  assert.deepEqual(items.map(dwell), [3200, 2000, 2000, 2000, 2000, 500, 500, 500, 500, 500])
}

// The airlines each flight search found join the panel's sources, each once, in order
{
  const ev = (seq: number, e: Record<string, unknown>): Item => ({ kind: 'event', event: { seq, type: 'flight_search', node: 'flight_search', ...e } as AgentEvent })
  let s = emptyLive()
  s = step(s, ev(1, { id: 's1', status: 'started', from: 'ORD', to: 'MIA', depart_date: '2027-03-12' }), 1)
  s = step(s, ev(2, { id: 's1', status: 'done', offers: 4, cheapest: 210, airlines: [{ name: 'Delta', logo: 'https://x/DL.svg' }, { name: 'United' }] }), 2)
  s = step(s, ev(3, { id: 's2', status: 'started', from: 'MDW', to: 'MIA', depart_date: '2027-03-12' }), 3)
  s = step(s, ev(4, { id: 's2', status: 'done', offers: 2, cheapest: 199, airlines: [{ name: 'United' }, { name: 'Spirit' }] }), 4)
  assert.deepEqual(s.airlines, [{ name: 'Delta', logo: 'https://x/DL.svg' }, { name: 'United' }, { name: 'Spirit' }])
  console.log('airlines found ok')
}
