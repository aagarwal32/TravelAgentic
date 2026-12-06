// In-browser stand-in for the trip API, used until the backend routes and .env exist.
// It follows the real graph's card order and answer rules (clarify.py, state.py
// compute_missing) but never reads the trip text: every required field is asked.
import type { AgentEvent } from './api.ts'
import type { ItineraryItem, Plan, PlanFlight, PlanFlightLeg, PlanPage, PlanSummary } from './plans.ts'
import { recommendedOffer, type Answer, type Card, type FlightSlice, type Pause, type Place, type TripResponse } from './types.ts'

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

// `history`: the trip before each answer, and which question it was asking then (for Back)
type Snapshot = { c: Record<string, unknown>; optionalAsked: boolean; error: string | null; asked: string | null }
// `run`: the finished plan's run id, a new one whenever the trip changes, like the backend's
// checkpoint id (routes/trips.py _generation)
type Trip = { c: Record<string, unknown>; optionalAsked: boolean; error: string | null; history: Snapshot[]; run?: { id: string; key: string } }
let runs = 0

// Which question a pause asks, as the backend tells them apart (routes/trips.py _question):
// the same card re-asked after a bad answer is the same question
const asking = (p: Pause | null) => !p ? null : p.type === 'optional_cards' ? 'optional' : `${p.card.field}|${p.card.text}`
const trips = new Map<string, Trip>()

const card = (field: string, c: Record<string, unknown>): Card => {
  const built: Card = { field, ...QUESTIONS[field] }
  if (field === 'return_date' && c.depart_date) built.min = c.depart_date as string
  return built
}

function missing(c: Record<string, unknown>): string[] {
  const out: string[] = []
  const drive = c.mode === 'drive'
  for (const f of ['origin', 'destination', 'mode', 'trip_type', 'budget', 'travelers']) {
    if (f === 'trip_type' && drive) continue   // like state.compute_missing: a drive is asked its nights
    if (c[f] == null) out.push(f)
    else if (f === 'destination' && c.destination_place == null) out.push('destination_place')
  }
  if (!c.depart_date && !(c.flexible_start && c.flexible_end)) out.push('depart_date')
  if (drive) {
    if (c.return_date == null && c.trip_nights == null) out.push('trip_nights')
  } else if (c.trip_type === 'round_trip' && c.return_date == null && c.trip_nights == null)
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
  const now = asking(pause)
  if (!pause && t.run?.key !== JSON.stringify(t.c)) t.run = { id: `mock-run-${++runs}`, key: JSON.stringify(t.c) }
  return { id, pause, can_go_back: !!now && t.history.some((h) => h.asked !== now), constraints: { ...t.c }, results: pause ? {} : results(t.c),
    message: pause ? null : 'Your trip details are ready for planning.',
    // The finished run: what saving the plan sends (plans.ts), and its saved plan once saved
    generation: pause || !t.run ? null : { id: t.run.id, saved_plan_id: savedRuns.get(t.run.id) ?? null } }
}

// Saved plans (plans.ts in mock mode), like the backend's travel_plans table: one per finished
// run, so saving the same run again returns the same plan
const savedPlans = new Map<string, Plan>() // public id -> plan, oldest first
const savedRuns = new Map<string, string>() // run id -> public id
const shortWait = (ms: number) => new Promise((r) => setTimeout(r, ms))

export async function mockSavePlan(trip: TripResponse): Promise<Plan> {
  await shortWait(300)
  const run = trip.generation?.id
  const stored = [...trips.entries()].find(([, t]) => t.run?.id === run)
  if (!run || !stored) throw new Error('This plan isn’t finished, so it can’t be saved yet.')
  const known = savedRuns.get(run)
  if (known) return savedPlans.get(known)!
  // Built from the mock's own record of the run, like the server, not from what the page sent
  const plan = mockPlan(respond(stored[0]), crypto.randomUUID().replaceAll('-', ''), new Date().toISOString())
  savedPlans.set(plan.id, plan)
  savedRuns.set(run, plan.id)
  return plan
}

export async function mockListPlans(offset: number, limit: number): Promise<PlanPage> {
  await shortWait(200)
  const all = [...savedPlans.values()].reverse() // newest first
  return { items: all.slice(offset, offset + limit).map(summaryOf), total: all.length, limit, offset }
}

export async function mockGetPlan(id: string): Promise<Plan | null> {
  await shortWait(200)
  return savedPlans.get(id) ?? null
}

const summaryOf = (p: Plan): PlanSummary => ({
  id: p.id, saved_at: p.saved_at, origin: p.origin, destination: p.destination, mode: p.mode, trip_type: p.trip_type,
  dates: p.dates, travelers: p.travelers, budget_usd: p.budget_usd, flight_total_usd: p.flight_total_usd,
  hotel_from_usd: p.hotel_from_usd, hotel_count: p.hotel_count,
})

// A finished mock trip as a saved plan, in the public shape backend routes/plans.py returns
// (the same allowlist: no ids, free text or account details)
function mockPlan(trip: TripResponse, id: string, savedAt: string): Plan {
  const c = trip.constraints
  // The mock's typed cities have no state ("us--chicago"), so just the city
  const where = (p: unknown) => { const place = p as Place | null | undefined; return place ? [place.city, place.state].filter(Boolean).join(', ') : '—' }
  const leg = ({ origin, destination, depart_at, arrive_at, duration_min, stops, carriers }: FlightSlice): PlanFlightLeg =>
    ({ origin, destination, depart_at, arrive_at, duration_min, stops, carriers })
  const offers = trip.results.flight_offers
  const best = recommendedOffer(offers)
  const shortlist = offers?.status === 'ok' ? offers.shortlist ?? [] : []
  const options: PlanFlight[] = best ? [best, ...shortlist.filter((o) => o !== best)].slice(0, 5).map((o) => ({
    recommended: o === best, total_usd: o.total_amount, per_person_usd: o.per_person, tags: o.tags,
    from_alternative_airport: o.from_alternative_airport, outbound: leg(o.outbound), inbound: o.inbound ? leg(o.inbound) : null,
    red_eye: null, overnight_layover: null, airport_change: null, carry_on_included: null })) : []
  const hotels = trip.results.hotel_options
  const picks = hotels?.status === 'ok' ? hotels.picks ?? [] : []
  const itinerary: ItineraryItem[] = []
  if (best) itinerary.push({ date: best.outbound.depart_at.slice(0, 10), kind: 'outbound_flight', time: best.outbound.depart_at,
    origin: best.outbound.origin, destination: best.outbound.destination })
  if (picks.length && hotels?.checkin) itinerary.push({ date: hotels.checkin, kind: 'check_in', time: null, origin: null, destination: null })
  if (picks.length && hotels?.checkout) itinerary.push({ date: hotels.checkout, kind: 'check_out', time: null, origin: null, destination: null })
  if (best?.inbound) itinerary.push({ date: best.inbound.depart_at.slice(0, 10), kind: 'return_flight', time: best.inbound.depart_at,
    origin: best.inbound.origin, destination: best.inbound.destination })
  const order = { outbound_flight: 0, check_in: 1, check_out: 2, return_flight: 3 }
  itinerary.sort((a, b) => a.date.localeCompare(b.date) || order[a.kind] - order[b.kind])
  const str = (v: unknown) => (typeof v === 'string' ? v : null)
  return {
    id, saved_at: savedAt, origin: where(c.origin_place), destination: where(c.destination_place),
    mode: c.mode === 'drive' ? 'drive' : 'fly',
    trip_type: c.trip_type === 'one_way' || c.trip_type === 'round_trip' ? c.trip_type as 'one_way' | 'round_trip' : null,
    dates: { depart_date: str(c.depart_date), flexible_start: str(c.flexible_start), flexible_end: str(c.flexible_end),
      return_date: str(c.return_date), nights: typeof c.trip_nights === 'number' ? c.trip_nights : null },
    travelers: typeof c.travelers === 'number' ? c.travelers : 1, budget_usd: typeof c.budget === 'number' ? c.budget : null,
    flight_total_usd: best?.total_amount ?? null,
    hotel_from_usd: picks.length ? Math.min(...picks.map((h) => h.total_price)) : null, hotel_count: picks.length,
    flights: offers ? { status: offers.status, prices_fetched_at: null, stops_relaxed: !!offers.stops_relaxed, options } : null,
    stay: hotels ? {
      status: hotels.status, checkin: hotels.checkin ?? null, checkout: hotels.checkout ?? null, rooms: hotels.rooms ?? null,
      hotel_budget_usd: hotels.hotel_budget ?? null, over_budget: hotels.over_budget ?? null, sandbox_prices: !!hotels.sandbox,
      prices_fetched_at: null, distances_from: hotels.area?.status === 'used' ? 'requested_area' : 'city_center',
      hotels: picks.map((h) => ({ role: h.role, name: h.name, total_usd: h.total_price, per_night_usd: h.per_night, rating: h.rating,
        distance_km: hotels.area?.status === 'used' ? null : h.distance_km,
        latitude: h.latitude ?? null, longitude: h.longitude ?? null, address: h.address ?? null })),
    } : null,
    itinerary,
  }
}

const wait = () => new Promise((r) => setTimeout(r, 400))

export async function startTrip(_text: string): Promise<TripResponse> {
  await wait()
  const id = crypto.randomUUID()
  trips.set(id, { c: {}, optionalAsked: false, error: null, history: [] })
  return respond(id)
}

export async function resumeTrip(id: string, resume: unknown, onStep?: (node: string) => void,
  onEvent?: (event: AgentEvent) => void): Promise<TripResponse> {
  await wait()
  const t = trips.get(id)
  if (!t) throw new Error('Trip not found. Start over.')
  const before = respond(id).pause
  t.history.push({ c: structuredClone(t.c), optionalAsked: t.optionalAsked, error: t.error, asked: asking(before) })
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
    // Each step's progress events (a scripted run, see mockEvents), then the step's end
    let seq = 0
    for (const step of steps) {
      for (const event of mockEvents(t.c, step)) onEvent?.({ seq: ++seq, node: step, ...event })
      await wait()
      onStep?.(step)
    }
  }
  return respond(id)
}

// Like POST /trips/{id}/back: the trip as it was when the previous question was first asked
export async function backTrip(id: string): Promise<TripResponse> {
  await wait()
  const t = trips.get(id)
  if (!t) throw new Error('Trip not found. Start over.')
  const now = asking(respond(id).pause)
  let i = t.history.length - 1
  while (i >= 0 && t.history[i].asked === now) i--
  if (!now || i < 0) throw new Error("There's no earlier question to go back to.")
  while (i > 0 && t.history[i - 1].asked === t.history[i].asked) i--
  const { c, optionalAsked, error } = t.history[i]
  Object.assign(t, { c, optionalAsked, error, history: t.history.slice(0, i) })
  return respond(id)
}

// A scripted planning run for the live map, matching the sample results below (Chicago →
// Miami, landing at FLL): airports weighed, each search, the pick, then a South Beach hotel
// area that falls back to downtown. The real events come from backend/services/agent/events.py.
type MockEvent = { type: string; [field: string]: unknown }
function mockEvents(c: Record<string, unknown>, step: string): MockEvent[] {
  const airport = (code: string, lon: number, lat: number, role: string, drive_min: number, saves_each_way: number | null = null) =>
    ({ code, name: null, lat, lon, role, drive_min, avg_fare: null, saves_each_way })
  const candidate = (code: string, name: string, lon: number, lat: number, distance_km: number | null, avg_fare: number | null,
    verdict: string, reason: string) => ({ code, name, lat, lon, distance_km, avg_fare, verdict, reason })
  const search = (id: string, from: string, to: string, kind: string, result: Record<string, unknown>): MockEvent[] => [
    { type: 'flight_search', id, status: 'started', from, to, kind, depart_date: '2027-03-12', return_date: null },
    { type: 'flight_search', id, ...result }]
  const origin = c.origin_place as { city: string; state: string; latitude: number; longitude: number } | undefined
  if (step === 'flight_trends') return [
    { type: 'stage', status: 'started' },
    { type: 'places', origin: { name: origin ? `${origin.city}, ${origin.state}` : 'Chicago, IL', lat: origin?.latitude ?? 41.88, lon: origin?.longitude ?? -87.63 },
      destination: { name: 'Miami, FL', lat: 25.77, lon: -80.19 } },
    { type: 'candidates', side: 'origin', radius_km: 400, center: { name: 'Chicago, IL', lat: 41.88, lon: -87.63 }, home_fare: 182.5, candidates: [
      candidate('ORD', 'Chicago', -87.9, 41.98, null, 182.5, 'home', '32 min drive'),
      candidate('MDW', 'Chicago', -87.75, 41.79, null, 182.5, 'home', '20 min drive'),
      candidate('MKE', 'Milwaukee', -87.9, 42.95, 120, 191.0, 'skipped', 'not cheaper ($191 vs $183)'),
      candidate('RFD', 'Rockford', -89.1, 42.2, 120, null, 'skipped', 'no recent fare history')] },
    { type: 'airports', side: 'origin', airports: [airport('ORD', -87.9, 41.98, 'home', 32), airport('MDW', -87.75, 41.79, 'home', 20)] },
    { type: 'candidates', side: 'destination', radius_km: 400, center: { name: 'Miami, FL', lat: 25.77, lon: -80.19 }, home_fare: 182.5, candidates: [
      candidate('MIA', 'Miami', -80.29, 25.79, null, 182.5, 'home', '15 min drive'),
      candidate('FLL', 'Fort Lauderdale', -80.15, 26.07, 34, 141.2, 'alternative', 'at least 20% cheaper'),
      candidate('PBI', 'West Palm Beach', -80.1, 26.68, 105, 168.0, 'skipped', 'only 8% cheaper')] },
    { type: 'airports', side: 'destination', airports: [airport('MIA', -80.29, 25.79, 'home', 15), airport('FLL', -80.15, 26.07, 'alternative', 34, 41.3)] },
    { type: 'say', text: 'Fort Lauderdale (FLL) averages $41 less each way. Checking it too.' },
    { type: 'say', text: 'Skipped near Chicago, IL: Milwaukee (not cheaper ($191 vs $183)), Rockford (no recent fare history).' },
    { type: 'say', text: 'Skipped near Miami, FL: West Palm Beach (only 8% cheaper).' },
  ]
  if (step === 'flight_search') return [
    { type: 'stage', status: 'started' },
    ...search('s1', 'ORD', 'MIA', 'home', { status: 'empty' }),
    ...search('s2', 'MDW', 'MIA', 'home', { status: 'empty' }),
    ...search('s3', 'ORD', 'FLL', 'alternative', { status: 'done', offers: 12, cheapest: 248.3 }),
    { type: 'flight_pick', offer_id: 'off_sample', from: 'ORD', to: 'FLL', total: 248.3, stops: 0, tags: ['cheapest'], depart_date: '2027-03-12', return_date: null },
    { type: 'say', text: 'Recommended: $248 from ORD to FLL, nonstop.' },
  ]
  if (step === 'hotel_search') {
    const hotels = results(c).hotel_options!.picks!
    return [
      { type: 'stage', status: 'started' },
      { type: 'say', text: 'Looking for hotels near South Beach.' },
      { type: 'hotel_center', name: 'South Beach', lat: 25.78, lon: -80.13, source: 'area' },
      { type: 'hotel_ring', radius_km: 3, status: 'searching' },
      { type: 'hotel_ring', radius_km: 3, status: 'done', listed: 60, priced: 50, fit: 0 },
      { type: 'say', text: 'Few hotels fit within 3 km; widening to 8 km.' },
      { type: 'hotel_ring', radius_km: 8, status: 'searching' },
      { type: 'hotel_ring', radius_km: 8, status: 'done', listed: 140, priced: 100, fit: 0 },
      { type: 'say', text: 'Nothing near South Beach fits the budget, so looking near the city center.' },
      { type: 'hotel_center', name: 'Miami, FL', lat: 25.77, lon: -80.19, source: 'city', because: 'over_budget' },
      { type: 'hotel_ring', radius_km: 10, status: 'searching' },
      { type: 'hotel_ring', radius_km: 10, status: 'done', listed: 200, priced: 50, fit: hotels.length },
      { type: 'say', text: `Found ${hotels.length} hotels for the stay.` },
      { type: 'hotels', sandbox: true, picks: hotels.map((h) => ({ hotel_id: h.hotel_id, name: h.name, lat: h.latitude, lon: h.longitude,
        role: h.role, total_price: h.total_price })) },
    ]
  }
  return []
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
