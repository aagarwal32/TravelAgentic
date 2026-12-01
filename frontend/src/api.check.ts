// Self-check for reading the trip stream. Run: node src/api.check.ts
import assert from 'node:assert/strict'
import { readTripStream, type AgentEvent } from './api.ts'

const lines = (...objects: unknown[]) => objects.map((o) => JSON.stringify(o) + '\n').join('')
// Split mid-line on purpose: a chunk boundary can fall anywhere
function body(text: string) {
  const bytes = new TextEncoder().encode(text)
  return new ReadableStream<Uint8Array<ArrayBuffer>>({ start(c) { c.enqueue(bytes.slice(0, 37)); c.enqueue(bytes.slice(37)); c.close() } })
}

const steps: string[] = [], events: AgentEvent[] = []
const trip = await readTripStream(body(lines(
  { seq: 1, type: 'stage', node: 'flight_search', status: 'started' },   // has "node" but isn't a finished step
  { type: 'ping' },
  { seq: 2, type: 'flight_search', node: 'flight_search', id: 's1', status: 'started', from: 'IND', to: 'MCO' },
  { node: 'flight_search' },
  { trip: { id: 't1', pause: null, constraints: {}, results: {}, message: null } },
)), (n) => steps.push(n), (e) => events.push(e))
assert.equal(trip.id, 't1')
assert.deepEqual(steps, ['flight_search'])                       // only the finished step
assert.deepEqual(events.map((e) => e.seq), [1, 2])               // progress events, pings dropped

await assert.rejects(readTripStream(body(lines({ seq: 1, type: 'say', node: 'x', text: 'hi' }, { error: 'boom', status: 500 }))), /boom/)
await assert.rejects(readTripStream(body(lines({ node: 'flight_trends' }))), /closed before the trip was ready/)
console.log('trip stream ok')
