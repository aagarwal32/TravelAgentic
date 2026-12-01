// Self-check for date labels. Run: node src/format.check.ts
import assert from 'node:assert/strict'
import { day, dayRange } from './format.ts'

const now = new Date().getFullYear(), next = now + 1
// This year: no year shown
assert.equal(dayRange(`${now}-03-01`, `${now}-03-31`), 'Mar 1–31')
assert.doesNotMatch(day(`${now}-03-02`), /\d{4}/)
// Another year: the year is shown, so a trip a year out is visible
assert.equal(dayRange(`${next}-12-01`, `${next}-12-31`), `Dec 1–31, ${next}`)
assert.equal(dayRange(`${next}-03-28`, `${next}-04-03`), `Mar 28 – Apr 3, ${next}`)
assert.equal(dayRange(`${now}-12-28`, `${next}-01-03`), `Dec 28, ${now} – Jan 3, ${next}`)
assert.match(day(`${next}-12-01`), new RegExp(`Dec 1, ${next}`))
console.log('date labels ok')
