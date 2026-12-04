// Self-check for the map's day/night rule. Run: node src/map/theme.check.ts
import assert from 'node:assert/strict'
import { presetFor, usPreset } from './theme.ts'

// By US Central time, wherever the viewer is (CST is UTC-6 in December, CDT UTC-5 in July)
assert.equal(usPreset(new Date('2026-12-01T12:59:00Z')), 'night')   // 6:59 am Chicago
assert.equal(usPreset(new Date('2026-12-01T13:00:00Z')), 'day')     // 7:00 am
assert.equal(usPreset(new Date('2026-12-02T00:59:00Z')), 'day')     // 6:59 pm
assert.equal(usPreset(new Date('2026-12-02T01:00:00Z')), 'night')   // 7:00 pm
assert.equal(usPreset(new Date('2026-07-01T12:00:00Z')), 'day')     // 7:00 am CDT
// A manual choice wins over the clock
const midnight = new Date('2026-12-01T06:00:00Z')
assert.equal(presetFor('light', midnight), 'day')
assert.equal(presetFor('dark', new Date('2026-12-01T18:00:00Z')), 'night')
assert.equal(presetFor('auto', midnight), 'night')
console.log('map theme ok')
