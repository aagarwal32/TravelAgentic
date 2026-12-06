// Editing a boarding-pass field. The agent only takes answers to the question it is
// asking (extract.py ANSWER_KEYS), so an edit restarts the trip from one sentence that
// restates every known detail with the change applied.
import type { Answer, Card, Place } from './types.ts'

type C = Record<string, unknown>

// A drive's stay is its nights (the planner never asks a drive one-way or round trip); a
// one-way flight's too. A round-trip flight with an exact departure has a return date.
export const staysByNights = (c: C) => c.mode === 'drive' || c.trip_type === 'one_way'

export type EditField = 'origin' | 'destination' | 'trip_type' | 'depart_date' | 'return' | 'travelers' | 'budget'

export function editCard(field: EditField, c: C): Card {
  switch (field) {
    case 'origin': return { field, text: 'Where are you leaving from?', input: 'text' }
    case 'destination': return { field, text: 'Where do you want to go?', input: 'text' }
    case 'trip_type': return { field, text: 'One-way or round trip?', input: 'choice',
      options: [{ value: 'one_way', label: 'One-way' }, { value: 'round_trip', label: 'Round trip' }] }
    // A drive leaves on one day (state.compute_missing): no range
    case 'depart_date': return c.mode === 'drive'
      ? { field, text: 'Which day do you want to leave?', input: 'date_or_range', allow_text: true, exact_only: true }
      : { field, text: 'When do you want to leave?', input: 'date_or_range', allow_text: true }
    // One-way trips (and flexible departures) measure the stay in nights
    case 'return': return c.depart_date && !staysByNights(c)
      ? { field, text: 'When do you want to come back?', input: 'date', min: c.depart_date as string }
      : { field, text: 'How many nights do you want to stay?', input: 'number', min: 1, max: 30 }
    case 'travelers': return { field, text: 'How many people are traveling?', input: 'number', min: 1, max: 9 }
    case 'budget': return { field, text: "What's your total budget, in USD?", input: 'number', min: 1 }
  }
}

// Edits that only change the hotels, once the plan has finished: a one-way flight's or a
// drive's nights (no new flights needed). Saved, they search hotels only; every other edit
// plans the trip again.
export const hotelOnlyEdit = (field: EditField, c: C) => field === 'return' && staysByNights(c)

// The hotel card from the boarding pass, like clarify.hotel_card_extras: it starts with the
// trip's hotel wishes (amenities and a place as tags, then what was typed) and offers the
// common amenities not chosen yet
const TAG_LABELS: Record<string, string> = { wifi: 'WiFi', 'ev charging': 'EV charging', '24-hour front desk': '24-hour front desk' }
const COMMON_TAGS = ['breakfast', 'pool', 'parking', 'wifi', 'gym']
const tagLabel = (t: string) => TAG_LABELS[t] ?? t.charAt(0).toUpperCase() + t.slice(1)
function chosenTags(c: C): string[] {
  const tags = (Array.isArray(c.hotel_amenities) ? c.hotel_amenities as string[] : []).map(tagLabel)
  if (typeof c.hotel_area === 'string' && c.hotel_area) tags.push(`Near ${c.hotel_area.split(',')[0].trim()}`)
  return tags
}
export function hotelCard(c: C): Card {
  const amenities = Array.isArray(c.hotel_amenities) ? c.hotel_amenities as string[] : []
  return { field: 'hotel_preferences', text: 'Anything you want in a hotel?', input: 'text',
    tags: COMMON_TAGS.filter((t) => !amenities.includes(t)).map(tagLabel),
    prefill: { tags: chosenTags(c), text: typeof c.hotel_preferences === 'string' ? c.hotel_preferences : '' } }
}
// The trip's hotel wishes as one line (the boarding pass's bed tooltip)
export function hotelWishes(c: C): string {
  const text = typeof c.hotel_preferences === 'string' ? c.hotel_preferences.trim() : ''
  return [...chosenTags(c), text].filter(Boolean).join(', ')
}

// The constraints with one edit applied (the backend validates the result again).
export function applyEdit(c: C, field: EditField, a: Answer): C {
  const v = 'value' in a ? a.value : a.text
  const next = { ...c }
  if (field === 'origin' || field === 'destination') {
    next[field] = v
    next[`${field}_place`] = null // typed text is resolved again
  } else if (field === 'depart_date') {
    Object.assign(next, { depart_date: null, flexible_start: null, flexible_end: null, depart_text: null, return_date: null })
    if ('text' in a) next.depart_text = a.text
    else if (typeof v === 'object' && v) Object.assign(next, { flexible_start: (v as { start: string }).start, flexible_end: (v as { end: string }).end })
    else next.depart_date = v
  } else if (field === 'trip_type') {
    next.trip_type = v
    // One-way: no return flight, so the stay is kept as nights (the return date's, if it had
    // one). Round trip: the nights set the return; without them the planner asks for it.
    if (v === 'one_way' && c.return_date) {
      const start = (c.depart_date ?? c.flexible_start) as string | undefined
      if (c.trip_nights == null && c.depart_date && start)
        next.trip_nights = Math.round((Date.parse(c.return_date as string) - Date.parse(start)) / 86_400_000)
      next.return_date = null
    }
  } else if (field === 'return') {
    Object.assign(next, c.depart_date && !staysByNights(c)
      ? { return_date: v, trip_nights: null } : { trip_nights: v, return_date: null })
  } else next[field] = v
  return next
}

const where = (c: C, key: 'origin' | 'destination') => {
  const p = c[`${key}_place`] as Place | null | undefined
  return p ? `${p.city}, ${p.state}` : String(c[key] ?? '')
}

export function describeTrip(c: C): string {
  const parts: string[] = []
  const verb = c.mode === 'drive' ? 'Drive' : c.mode === 'fly' ? 'Fly' : 'Travel'
  parts.push(`${verb} from ${where(c, 'origin') || 'somewhere'} to ${where(c, 'destination') || 'somewhere'}`)
  if (c.trip_type && c.mode !== 'drive') parts.push(c.trip_type === 'round_trip' ? 'round trip' : 'one-way')
  if (c.depart_date) parts.push(`leaving ${c.depart_date}`)
  else if (c.flexible_start && c.flexible_end) parts.push(`leaving any day from ${c.flexible_start} to ${c.flexible_end}`)
  else if (c.depart_text) parts.push(`leaving ${c.depart_text}`)
  // A one-way trip's or a drive's return_date is derived from its nights, so restate the nights
  const nightsFirst = c.trip_type === 'one_way' || (c.mode === 'drive' && !!c.trip_nights)
  if (c.return_date && !nightsFirst) parts.push(`returning ${c.return_date}`)
  else if (c.trip_nights) parts.push(`for ${c.trip_nights} nights`)
  if (c.travelers) parts.push(`${c.travelers} ${c.travelers === 1 ? 'person' : 'people'}`)
  if (c.budget) parts.push(`total budget $${c.budget}`)
  if (c.max_connections != null) parts.push(c.max_connections === 0 ? 'nonstop flights only' : `at most ${c.max_connections} stops`)
  if (Array.isArray(c.activities) && c.activities.length) parts.push(`interested in ${c.activities.join(', ')}`)
  if (c.hotel_preferences) parts.push(`hotel wishes: ${c.hotel_preferences}`)
  if (Array.isArray(c.hotel_amenities) && c.hotel_amenities.length) parts.push(`hotel with ${c.hotel_amenities.join(', ')}`)
  if (c.hotel_area) parts.push(`stay near ${c.hotel_area}`)
  return parts.join(', ')
}
