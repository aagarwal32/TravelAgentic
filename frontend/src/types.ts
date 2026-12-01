// Mirrors the agent's pause payloads (backend/services/agent/nodes/clarify.py, graph.py).

export type Option = { value: string | number; label: string }

export type Card = {
  field: string
  text: string
  input: 'text' | 'choice' | 'date' | 'date_or_range' | 'number'
  allow_text?: boolean
  options?: Option[]
  min?: number | string // number cards: a number; return_date: an ISO date
  max?: number
}

// What resuming the graph takes: a picked value or typed text, never both.
export type Answer = { value: unknown } | { text: string }

export type Pause =
  | { type: 'required_question'; card: Card; error: string | null }
  | { type: 'optional_cards'; cards: Card[] }

// Response of POST /api/trips and POST /api/trips/{id}/resume.
export type TripResponse = {
  id: string
  pause: Pause | null // null once planning is done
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
}
export type FlightOffer = {
  offer_id: string; total_amount: number; per_person: number; currency: string; expires_at: string
  from_alternative_airport: boolean; tags: string[]; outbound: FlightSlice; inbound: FlightSlice | null
}
// The flight the trip would book: the backend's door-to-door "best_balance" pick, else the
// cheapest. Matches hotel_search.recommended_offer, which sets the hotel dates and budget.
export const recommendedOffer = (shortlist?: FlightOffer[]) =>
  shortlist?.find((o) => o.tags.includes('best_balance'))
  ?? shortlist?.reduce<FlightOffer | undefined>((best, o) => (!best || o.total_amount < best.total_amount ? o : best), undefined)

export type FlightOffers = {
  status: string; reason?: string; cheapest_total?: number | null; shortlist?: FlightOffer[]
  airports?: Record<string, [number, number]> // IATA -> [lon, lat]
}

export type FlightTrends = {
  status: string; reason?: string
  home?: { route: string; avg_fare: number | null; has_data: boolean }
  chart?: { x: string[]; series: { label: string; values: (number | null)[]; home: boolean }[]; years: string; note: string }
  budget_check?: { typical_trip_total: number | null; fits: boolean | null }
  // Estimated minutes from each city to each searched airport: { destination: { FLL: 34 } }
  drive_minutes?: { origin: Record<string, number>; destination: Record<string, number> }
}

export type HotelPick = {
  role: 'cheapest' | 'better_value' | 'upscale'; hotel_id: string; name: string | null
  total_price: number; per_night: number; rating: number | null; distance_km: number
  matched_amenities?: string[]; preference_fit?: 'good' | 'partial'; preference_why?: string
  latitude?: number; longitude?: number; address?: string
}
export type HotelOptions = {
  status: string; reason?: string; checkin?: string; checkout?: string; rooms?: number
  hotel_budget?: number; over_budget?: boolean; sandbox?: boolean; picks?: HotelPick[]
}
