// Mirrors the agent's pause payloads (backend/services/agent/nodes/clarify.py, graph.py).

// Place choices ("Which Greenville?") also carry the place's coordinates, for the map
export type Option = { value: string | number; label: string; latitude?: number; longitude?: number }

export type Card = {
  field: string
  text: string
  input: 'text' | 'choice' | 'date' | 'date_or_range' | 'number'
  allow_text?: boolean
  options?: Option[]
  min?: number | string // number cards: a number; return_date: an ISO date
  max?: number
  // The hotel card: tags to click into the answer (common amenities, the AI's "Near ..."
  // place), and what it starts with (the request's hotel wishes)
  tags?: string[]
  prefill?: { tags: string[]; text: string }
  required?: boolean // on the hotel cards: the nights
  // Number cards on the hotel cards: what they start with (the nights; the hotel budget: what's
  // left after the flight, or the traveler's own), and a note saying where it came from
  prefill_value?: number
  note?: string
  exact_only?: boolean // the departure card of a drive: one day, no range
  hint?: string // a short note under the question (why it's asked again)
}

// What resuming the graph takes: a picked value or typed text, never both.
export type Answer = { value: unknown } | { text: string }

export type Pause =
  | { type: 'required_question'; card: Card; error: string | null }
  | { type: 'optional_cards'; cards: Card[]; error?: string | null }
  // Search hotels on a finished plan (graph.ask_hotels): the nights when missing, and the hotel card
  | { type: 'hotel_cards'; cards: Card[]; error?: string | null }

// Response of POST /api/trips and POST /api/trips/{id}/resume.
export type TripResponse = {
  id: string
  pause: Pause | null // null once planning is done
  can_go_back?: boolean // paused on a question with an earlier one to return to (POST /trips/{id}/back)
  constraints: Record<string, unknown>
  results: {
    flight_trends?: FlightTrends
    flight_offers?: FlightOffers
    hotel_options?: HotelOptions
  }
  message: string | null
}

// Result shapes (subset of backend/services/agent/state.py) the results view reads
export type Place = { id: string; city: string; state: string; latitude: number; longitude: number; airports: string[] }

export type FlightSlice = {
  origin: string; destination: string; depart_at: string; arrive_at: string
  duration_min: number; stops: number; carriers: string[]
  // Each only when the flight provider gave it (flight_service._slice_extras)
  connections?: { airport: string; city?: string; layover_min: number | null }[]
  airports?: Record<string, [number, number]> // IATA -> [lon, lat]
  logos?: Record<string, string> // airline name -> its symbol (tail logo) URL
}
export type FlightOffer = {
  offer_id: string; total_amount: number; per_person: number; currency: string; expires_at: string
  from_alternative_airport: boolean; tags: string[]; outbound: FlightSlice; inbound: FlightSlice | null
}
// The flight the trip would book, named by the backend (flight_search recommended_offer_id);
// hotel dates and budget follow the same offer. Older results without the id fall back to
// the backend's rule: "best_balance", else the cheapest.
export function recommendedOffer(offers?: FlightOffers): FlightOffer | undefined {
  const shortlist = offers?.status === 'ok' ? offers.shortlist ?? [] : []
  return shortlist.find((o) => o.offer_id === offers?.recommended_offer_id)
    ?? shortlist.find((o) => o.tags.includes('best_balance'))
    ?? shortlist.reduce<FlightOffer | undefined>((best, o) => (!best || o.total_amount < best.total_amount ? o : best), undefined)
}

export type FlightSearchLog = {
  origin: string; destination: string; depart_date: string; return_date: string | null
  kind: 'home' | 'alternative' | 'near_miss' | 'hub'; offers: number; cheapest_total: number | null; error: string | null
}
// A route's largest airline missing from the results (our flight provider doesn't sell it)
export type CoverageNote = {
  route: string; airports: string; airline: string; airline_code: string; market_share: number
  offers_found: number; airline_url: string | null; google_flights_url: string
}
export type FlightOffers = {
  status: string; reason?: string; cheapest_total?: number | null; shortlist?: FlightOffer[]
  recommended_offer_id?: string
  airports?: Record<string, [number, number]> // IATA -> [lon, lat]
  searches?: FlightSearchLog[]; searches_made?: number
  stops_relaxed?: boolean // nothing fit the stop limit, so the fewest stops found are shown
  coverage?: CoverageNote[]
}

export type FlightTrends = {
  status: string; reason?: string
  home?: { route: string; avg_fare: number | null; has_data: boolean; limited_history?: boolean }
  // Other airports trends weighed: the alternative (suggested), a near miss and the busiest nearby hub
  options?: { route: string; side: 'departure' | 'arrival'; airports: string[]; distance_km: number
    avg_fare: number | null; savings_each_way: number | null; suggested: boolean; kind?: 'alternative' | 'near_miss' | 'hub' }[]
  chart?: { x: string[]; series: { label: string; values: (number | null)[]; home: boolean; kind?: 'home' | 'alternative' | 'near_miss' | 'hub' }[]; years: string; note: string }
  budget_check?: { typical_trip_total: number | null; fits: boolean | null }
  search_airports?: { origin: string[]; destination: string[] } // home market's main airport first
  // Estimated minutes from each city to each searched airport: { destination: { FLL: 34 } }
  drive_minutes?: { origin: Record<string, number>; destination: Record<string, number> }
}

export type HotelPick = {
  // more: after the 5 picks, shown with "Show all"; over_budget: none fits, the cheapest few
  role: 'cheapest' | 'better_value' | 'upscale' | 'other' | 'more' | 'over_budget'; hotel_id: string; name: string | null
  total_price: number; per_night: number; rating: number | null; distance_km: number
  matched_amenities?: string[]; missing_amenities?: string[]; preference_fit?: 'good' | 'partial'; preference_why?: string
  latitude?: number; longitude?: number; address?: string
  photo?: string // the hotel's key photo: the card's thumbnail (left out of its gallery)
}
export type HotelArea = {
  query: string; name: string | null; km_from_city_center: number | null
  latitude?: number; longitude?: number // where the place is, when found
  status: 'used' | 'not_found' | 'too_far' | 'lookup_failed' | 'over_budget' | 'no_hotels'
}
export type HotelOptions = {
  status: string; reason?: string; checkin?: string; checkout?: string; rooms?: number
  hotel_budget?: number; budget_set?: boolean; over_budget?: boolean; sandbox?: boolean; picks?: HotelPick[]
  radius_m?: number; area?: HotelArea
  unknown_amenities?: string[]; unmet_hard?: string[]; rating_floor_applied?: boolean
  preferences_used?: boolean; preferences_error?: string
}
