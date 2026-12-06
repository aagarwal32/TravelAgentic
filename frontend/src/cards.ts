import type { Answer, Card } from './types.ts'

// Hotel wishes on the optional or hotel cards need the nights (a one-way flight has no stay
// otherwise): the nights card is required when it's marked so, or when the hotel card asks for
// something (its answer, or what it started with when left as it was). Cleared, it doesn't.
// Like graph.ask_optional's check on the backend. Nights it starts with (prefill_value) count.
export function nightsNeeded(cards: Card[], answers: Record<string, Answer>): boolean {
  const nights = cards.find((card) => card.field === 'trip_nights')
  if (!nights || answers.trip_nights || nights.prefill_value != null) return false
  if (nights.required) return true
  const hotel = cards.find((card) => card.field === 'hotel_preferences')
  if (!hotel) return false
  const answer = answers.hotel_preferences
  if (answer && 'text' in answer) return !!answer.text.trim()
  return !!(hotel.prefill?.tags.length || hotel.prefill?.text.trim())
}
