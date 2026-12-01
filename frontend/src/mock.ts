// In-browser stand-in for the trip API, used until the backend routes and .env exist.
// It follows the real graph's card order and answer rules (clarify.py, state.py
// compute_missing) but never reads the trip text: every required field is asked.
import type { Answer, Card, Pause, TripResponse } from './types.ts'

const QUESTIONS: Record<string, Omit<Card, 'field'>> = {
  origin: { text: 'Where are you leaving from?', input: 'text' },
  destination: { text: 'Where do you want to go?', input: 'text' },
  destination_place: { text: 'Which Greenville do you mean?', input: 'choice', allow_text: true, options: [
    { value: 'us-sc-greenville', label: 'Greenville, SC', latitude: 34.85, longitude: -82.39 },
    { value: 'us-nc-greenville', label: 'Greenville, NC', latitude: 35.61, longitude: -77.37 },
    { value: 'us-ms-greenville', label: 'Greenville, MS', latitude: 33.41, longitude: -91.06 },
  ] },
  mode: { text: 'Do you want to fly or drive?', input: 'choice', options: [
    { value: 'fly', label: 'Fly' }, { value: 'drive', label: 'Drive' }] },
  trip_type: { text: 'One-way or round trip?', input: 'choice', options: [
    { value: 'one_way', label: 'One-way' }, { value: 'round_trip', label: 'Round trip' }] },
  depart_date: { text: 'When do you want to leave?', input: 'date_or_range', allow_text: true },
  return_date: { text: 'When do you want to come back?', input: 'date' },
  trip_nights: { text: 'How many nights do you want to stay?', input: 'number', min: 1, max: 30 },
  travelers: { text: 'How many people are traveling?', input: 'number', min: 1, max: 9 },
  budget: { text: "What's your total budget for the whole trip (everyone), in USD?", input: 'number', min: 1 },
  max_connections: { text: "Most layovers you're okay with?", input: 'choice', options: [
    { value: 0, label: 'Nonstop only' }, { value: 1, label: 'Up to 1 stop' }, { value: 2, label: 'Up to 2 stops' }] },
  activities: { text: "Any activities you're interested in?", input: 'text' },
  hotel_preferences: { text: 'Anything you want in a hotel?', input: 'text' },
}

type Trip = { c: Record<string, unknown>; optionalAsked: boolean; error: string | null }
const trips = new Map<string, Trip>()

const card = (field: string, c: Record<string, unknown>): Card => {
  const built: Card = { field, ...QUESTIONS[field] }
  if (field === 'return_date' && c.depart_date) built.min = c.depart_date as string
  return built
}

function missing(c: Record<string, unknown>): string[] {
  const out: string[] = []
  for (const f of ['origin', 'destination', 'mode', 'trip_type', 'budget', 'travelers']) {
    if (c[f] == null) out.push(f)
    else if (f === 'destination' && c.destination_place == null) out.push('destination_place')
  }
  if (!c.depart_date && !(c.flexible_start && c.flexible_end)) out.push('depart_date')
  if (c.trip_type === 'round_trip' && c.return_date == null && c.trip_nights == null)
    out.push(c.depart_date ? 'return_date' : 'trip_nights')
  return out
}

// Same checks as clarify.to_pending: pickers take {value}, text cards take {text}.
function accepts(cd: Card, a: Answer): boolean {
  if ('text' in a) return cd.input === 'text' || !!cd.allow_text
  return cd.input !== 'text'
}

// A few real city centers so the mock map looks right; anything else lands on Greenville, SC
const CITIES: Record<string, [number, number]> = {
  chicago: [-87.63, 41.88], austin: [-97.74, 30.27], miami: [-80.19, 25.77], seattle: [-122.33, 47.61],
}

// shortcut: typed cities get no real state; the real backend resolves them from its places table
function place(text: string, id = `us--${text.toLowerCase().replace(/\W+/g, '-')}`) {
  const [longitude, latitude] = CITIES[text.trim().toLowerCase()] ?? [-82.4, 34.85]
  return { id, city: text, state: id.split('-')[1].toUpperCase(), latitude, longitude, airports: ['GSP'] }
}

function save(c: Record<string, unknown>, field: string, a: Answer) {
  const v = 'value' in a ? a.value : a.text
  if (field === 'origin') Object.assign(c, { origin: v, origin_place: place(String(v)) })
  // A typed city that could be several places ("Greenville") gets a "Which one?" card
  else if (field === 'destination') Object.assign(c, { destination: v,
    destination_place: /greenville/i.test(String(v)) ? null : place(String(v)) })
  else if (field === 'destination_place') Object.assign(c, 'value' in a
    ? { destination_place: place('Greenville', String(v)) }
    : { destination: v, destination_place: place(String(v)) })
  else if (field === 'depart_date' && typeof v === 'object' && v)
    Object.assign(c, { flexible_start: (v as { start: string }).start, flexible_end: (v as { end: string }).end })
  else c[field] = v
}

function respond(id: string): TripResponse {
  const t = trips.get(id)!
  const todo = missing(t.c)
  let pause: Pause | null = null
  if (todo.length) pause = { type: 'required_question', card: card(todo[0], t.c), error: t.error }
  // Like graph.ask_optional: a one-way trip without nights is also offered the nights card
  else if (!t.optionalAsked) pause = { type: 'optional_cards', cards: ['max_connections', 'activities', 'hotel_preferences', 'trip_nights']
    .filter((f) => t.c[f] == null && !(f === 'max_connections' && t.c.mode === 'drive')
      && !(f === 'trip_nights' && t.c.trip_type !== 'one_way')).map((f) => card(f, t.c)) }
  return { id, pause, constraints: { ...t.c }, results: pause ? {} : results(t.c),
    message: pause ? null : 'Your trip details are ready for planning.' }
}

const wait = () => new Promise((r) => setTimeout(r, 400))

export async function startTrip(_text: string): Promise<TripResponse> {
  await wait()
  const id = crypto.randomUUID()
  trips.set(id, { c: {}, optionalAsked: false, error: null })
  return respond(id)
}

export async function resumeTrip(id: string, resume: unknown, onStep?: (node: string) => void): Promise<TripResponse> {
  await wait()
  const t = trips.get(id)
  if (!t) throw new Error('Trip not found. Start over.')
  const before = respond(id).pause
  t.error = null
  if (before?.type === 'required_question') {
    const a = resume as Answer
    if (accepts(before.card, a)) save(t.c, before.card.field, a)
    else t.error = "Sorry, I couldn't understand that. Please try again."
  } else if (before?.type === 'optional_cards') {
    const answers = (resume as { answers?: Record<string, Answer> }).answers ?? {}
    for (const cd of before.cards) if (answers[cd.field] && accepts(cd, answers[cd.field])) save(t.c, cd.field, answers[cd.field])
    t.optionalAsked = true // unanswered optional cards count as skipped
    // The planning steps, in the order the real graph streams them
    const steps = t.c.mode === 'drive' ? ['extract', 'hotel_search', 'planning']
      : ['extract', 'flight_trends', 'flight_search', 'hotel_search', 'planning']
    for (const step of steps) { await wait(); onStep?.(step) }
  }
  return respond(id)
}

// Trimmed sample results in the shapes of state.py FlightTrends / FlightOffers / HotelOptions.
function results(c: Record<string, unknown>): TripResponse['results'] {
  const hotel_options = {
    status: 'ok', checkin: '2027-03-12', checkout: '2027-03-15', rooms: 1, hotel_budget: 900, over_budget: false,
    picks: [
      { role: 'cheapest' as const, hotel_id: 'lp1', name: 'Downtown Inn', total_price: 312.4, per_night: 104.13, rating: 7.9, distance_km: 1.2,
        latitude: 25.774, longitude: -80.193, address: '1 Main St' },
      { role: 'better_value' as const, hotel_id: 'lp2', name: 'Riverside Hotel', total_price: 389, per_night: 129.67, rating: 8.8, distance_km: 0.6,
        latitude: 25.781, longitude: -80.188, address: '2 River St' },
    ],
  }
  if (c.mode === 'drive') return { hotel_options }
  return {
    flight_trends: { status: 'ok', home: { route: 'Chicago, IL → Miami, FL', avg_fare: 182.5, has_data: true, limited_history: false },
      options: [{ route: 'Chicago, IL → Fort Lauderdale, FL', side: 'arrival' as const, airports: ['FLL'], distance_km: 34,
        avg_fare: 141.2, savings_each_way: 41.3, suggested: true, kind: 'alternative' as const }],
      budget_check: { typical_trip_total: 365, fits: true },
      drive_minutes: { origin: { ORD: 32 }, destination: { FLL: 34 } } },
    flight_offers: { status: 'ok', cheapest_total: 248.3, recommended_offer_id: 'off_sample',
      airports: { ORD: [-87.9, 41.98], FLL: [-80.15, 26.07] },
      searches: [
        { origin: 'ORD', destination: 'MIA', depart_date: '2027-03-12', return_date: null, kind: 'home' as const, offers: 0, cheapest_total: null, error: null },
        { origin: 'ORD', destination: 'FLL', depart_date: '2027-03-12', return_date: null, kind: 'alternative' as const, offers: 12, cheapest_total: 248.3, error: null },
      ],
      coverage: [{ route: 'Chicago, IL → Miami, FL', airports: 'ORD → MIA', airline: 'United Airlines', airline_code: 'UA',
        market_share: 0.41, offers_found: 0, airline_url: 'https://www.united.com',
        google_flights_url: 'https://www.google.com/travel/flights?q=Flights%20from%20ORD%20to%20MIA' }],
      shortlist: [{
      offer_id: 'off_sample', total_amount: 248.3, per_person: 248.3, currency: 'USD', expires_at: '2027-03-01T12:30:00Z',
      from_alternative_airport: false, tags: ['cheapest'],
      outbound: { origin: 'ORD', destination: 'FLL', depart_at: '2027-03-12T08:05:00', arrive_at: '2027-03-12T11:02:00',
        duration_min: 117, stops: 0, carriers: ['United Airlines'] },
      inbound: null }] },
    hotel_options,
  }
}
