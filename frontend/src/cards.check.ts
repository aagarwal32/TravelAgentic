// Self-check for when the nights card is required. Run: node src/cards.check.ts
import assert from 'node:assert/strict'
import { nightsNeeded } from './cards.ts'
import type { Card } from './types.ts'

const nights: Card = { field: 'trip_nights', text: 'How many nights?', input: 'number' }
const hotel = (tags: string[] = [], text = ''): Card => ({ field: 'hotel_preferences', text: 'Hotel?', input: 'text', prefill: { tags, text } })

// No hotel wishes: nights stay optional
assert.equal(nightsNeeded([nights, hotel()], {}), false)
// Something typed or tagged on the hotel card: nights are needed, until they're given
assert.equal(nightsNeeded([nights, hotel()], { hotel_preferences: { text: 'Pool' } }), true)
assert.equal(nightsNeeded([nights, hotel()], { hotel_preferences: { text: 'Pool' }, trip_nights: { value: 3 } }), false)
// Prefilled from the request and left as it was (no answer sent): still needed
assert.equal(nightsNeeded([nights, hotel(['Pool'])], {}), true)
assert.equal(nightsNeeded([nights, hotel([], 'quiet room')], {}), true)
// Cleared: optional again
assert.equal(nightsNeeded([nights, hotel(['Pool'])], { hotel_preferences: { text: '' } }), false)
// Search hotels marks the nights required outright; no nights card, nothing to need
assert.equal(nightsNeeded([{ ...nights, required: true }, hotel()], {}), true)
assert.equal(nightsNeeded([hotel(['Pool'])], {}), false)
// Already filled in (a one-way trip's or a drive's nights on Edit hotel search): given
assert.equal(nightsNeeded([{ ...nights, required: true, prefill_value: 3 }, hotel(['Pool'])], {}), false)
console.log('nights rule ok')
