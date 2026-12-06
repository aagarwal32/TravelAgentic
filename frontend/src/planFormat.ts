// Labels for saved plans on Explore (checked by plans.check.ts)
import { day, dayRange } from './format.ts'
import type { ItineraryItem, PlanDates, PlanSummary } from './plans.ts'

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`

// The dates as planned, never filled in: "Tue, Mar 10 → Sat, Mar 14 · 4 nights",
// "Leaves Mar 1–31 · 3 nights", or for a one-way flight just the day it leaves
export function datesLabel(d: PlanDates): string {
  const nights = d.nights ? plural(d.nights, 'night') : null
  let when: string | null = null
  if (d.depart_date) when = d.return_date ? `${day(d.depart_date)} → ${day(d.return_date)}` : day(d.depart_date)
  else if (d.flexible_start && d.flexible_end) {
    when = `Leaves ${dayRange(d.flexible_start, d.flexible_end)}${d.return_date ? `, back ${day(d.return_date)}` : ''}`
  }
  return [when, nights].filter(Boolean).join(' · ') || 'Dates not set'
}

// "Round trip · 2 travelers", "Road trip · 1 traveler"
export function tripLabel(p: Pick<PlanSummary, 'mode' | 'trip_type' | 'travelers'>): string {
  const kind = p.mode === 'drive' ? 'Road trip' : p.trip_type === 'one_way' ? 'One-way flight'
    : p.trip_type === 'round_trip' ? 'Round trip' : 'Flight'
  return `${kind} · ${plural(p.travelers, 'traveler')}`
}

const STEP: Record<ItineraryItem['kind'], (item: ItineraryItem) => string> = {
  outbound_flight: (item) => `Fly ${item.origin} → ${item.destination}`,
  check_in: () => 'Check in to your hotel',
  check_out: () => 'Check out',
  return_flight: (item) => `Fly back ${item.origin} → ${item.destination}`,
}
export const itineraryLabel = (item: ItineraryItem) => STEP[item.kind](item)

// "Dec 5, 2026": when the plan was saved
export const savedLabel = (iso: string) =>
  new Date(iso).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })
