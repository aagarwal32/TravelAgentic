// Self-check for the idle globe's route animation. Run: node src/map/idleRoutes.check.ts
import assert from 'node:assert/strict'
import { EXAMPLES, IDLE_TIMING, idleTimeline } from './idleRoutes.ts'

const { start, draw, stop } = IDLE_TIMING
const nonstop = EXAMPLES[0], connecting = EXAMPLES[3], lone = EXAMPLES[2]
// Nothing drawn before the first pulse; all of it after the draw
assert.deepEqual(idleTimeline(nonstop, 0).drawn, [0])
assert.deepEqual(idleTimeline(nonstop, start + draw).drawn, [1])
assert.deepEqual(idleTimeline(nonstop, 0).pulses, [[0, 0], [1, start + draw]])
// A connection: the second leg waits STOP_MS after the first, and the stop pulses on arrival
const half = draw / 2
const t = idleTimeline(connecting, start + half + stop / 2)
assert.deepEqual(t.drawn, [1, 0])
assert.deepEqual(t.pulses, [[0, 0], [1, start + half], [2, start + 2 * half + stop]])
// A lone city (no starting point) only pulses, twice
assert.deepEqual(idleTimeline(lone, 5000).drawn, [])
assert.deepEqual(idleTimeline(lone, 0).pulses.map(([p]) => p), [0, 0])
// Each example's route ends before its text fades (typing then the 5.2 s hold)
for (const e of EXAMPLES) assert.ok(idleTimeline(e, 0).end < e.text.length * 45 + 5200, e.text)
console.log('idle routes ok')
