// The live map's model: the backend's progress events (backend/services/agent/events.py)
// become playback items, and each item updates the map state, the status line, the
// agent's comments and the camera. Pure functions, so src/live/live.check.ts can replay a
// recorded stream.
import type { AgentEvent } from '../api.ts'
import type { LngLat } from '../map/geo.ts'

export type Role = 'home' | 'alternative' | 'near_miss' | 'hub'
export type Side = 'origin' | 'destination'
export type Verdict = Role | 'skipped'
export type LiveAirport = {
  code: string; name: string | null; coords: LngLat; role: Role; side: Side
  drive_min: number | null; avg_fare: number | null; saves_each_way: number | null
}
// A nearby airport trends weighed, and what it decided: kept (its role) or skipped, and why
export type LiveCandidate = {
  code: string; name: string | null; coords: LngLat; side: Side; verdict: Verdict; reason: string
  distance_km: number | null; avg_fare: number | null
}
export type LiveScan = { side: Side; name: string; center: LngLat; radius_km: number }
export type LiveSearch = {
  id: string; from: string; to: string; kind: Role; depart_date: string; return_date: string | null
  status: 'started' | 'done' | 'empty' | 'failed'; offers?: number; cheapest?: number | null
}
export type LiveAirline = { name: string; logo?: string }
export type LiveCenter = { name: string; coords: LngLat; source: 'area' | 'city'; because?: string }
export type LiveRing = { center: number; radius_km: number; status: 'searching' | 'done'; listed?: number; fit?: number }
export type LiveHotel = { hotel_id: string; name: string | null; coords: LngLat; role: string; total_price: number }
// The agent's main points: only the backend's sentences go in the log
export type Comment = { id: number; text: string }

// One camera move: frame these points (fit) or fly to a point (fly); ms overrides how long it takes
export type Focus =
  | { key: number; kind: 'fit'; points: LngLat[]; maxZoom: number; pitch: number; bearing?: number; ms?: number }
  | { key: number; kind: 'fly'; center: LngLat; zoom: number; pitch: number; bearing?: number; ms?: number }

export type LiveState = {
  node: string | null // the planning step being shown
  places?: { origin: { name: string; coords: LngLat }; destination: { name: string; coords: LngLat } }
  scans: LiveScan[] // the radius each side's nearby airports were looked for in
  candidates: LiveCandidate[]
  latest?: string // "side:code" of the candidate just weighed: its reason shows on the map
  airports: LiveAirport[] // the airports flight search will use
  searches: LiveSearch[]
  airlines: LiveAirline[] // the airlines the flight searches found, in the order first seen
  pick?: { offer_id: string; from: string; to: string; total: number; stops: number }
  centers: LiveCenter[] // the hotel search centers in order; the last one is current
  rings: LiveRing[]
  hotels: LiveHotel[]
  status: string | null // what's happening right now, one line that changes in place
  comments: Comment[]
  focus?: Focus
}

export const emptyLive = (): LiveState => ({ node: null, scans: [], candidates: [], airports: [], searches: [], airlines: [],
  centers: [], rings: [], hotels: [], status: null, comments: [] })

// What the queue plays: an event, or one piece of an event that lists several, so each
// pin drops on its own. `seen`: an airport already shown as a candidate (no new time).
export type Item =
  | { kind: 'event'; event: AgentEvent }
  | { kind: 'scan'; scan: LiveScan }
  | { kind: 'candidate'; candidate: LiveCandidate }
  | { kind: 'airport'; airport: LiveAirport; seen: boolean }
  | { kind: 'hotel'; hotel: LiveHotel; first: boolean; extra: boolean } // extra: past the first 5 (played 4x faster)

const ll = (lat: unknown, lon: unknown): LngLat | null =>
  typeof lat === 'number' && typeof lon === 'number' ? [lon, lat] : null
const num = (v: unknown) => (typeof v === 'number' ? v : null)

// The "side:code" keys of the candidates among these items, so airports already on the map
// as candidates aren't dropped (and timed) a second time
export const candidateKeys = (items: Item[]) =>
  new Set(items.flatMap((i) => (i.kind === 'candidate' ? [`${i.candidate.side}:${i.candidate.code}`] : [])))

export function expand(event: AgentEvent, seen: Set<string> = new Set()): Item[] {
  if (event.type === 'candidates' && Array.isArray(event.candidates)) {
    const side = event.side as Side
    const c = event.center as { name: string; lat: number; lon: number } | undefined
    const scan: Item[] = c ? [{ kind: 'scan', scan: { side, name: c.name, center: [c.lon, c.lat], radius_km: Number(event.radius_km) } }] : []
    return [...scan, ...(event.candidates as Record<string, unknown>[]).flatMap((a) => {
      const coords = ll(a.lat, a.lon)
      return coords ? [{ kind: 'candidate' as const, candidate: { code: String(a.code), name: (a.name as string | null) ?? null,
        coords, side, verdict: a.verdict as Verdict, reason: String(a.reason ?? ''),
        distance_km: num(a.distance_km), avg_fare: num(a.avg_fare) } }] : []
    })]
  }
  if (event.type === 'airports' && Array.isArray(event.airports)) {
    const side = event.side as Side
    return (event.airports as Record<string, unknown>[]).flatMap((a) => {
      const coords = ll(a.lat, a.lon)
      return coords ? [{ kind: 'airport' as const, seen: seen.has(`${side}:${a.code}`), airport: {
        code: String(a.code), name: (a.name as string | null) ?? null, coords, side, role: (a.role as Role) ?? 'home',
        drive_min: num(a.drive_min), avg_fare: num(a.avg_fare), saves_each_way: num(a.saves_each_way) } }] : []
    })
  }
  if (event.type === 'hotels' && Array.isArray(event.picks)) {
    return (event.picks as Record<string, unknown>[]).flatMap((p, i) => {
      const coords = ll(p.lat, p.lon)
      return coords ? [{ kind: 'hotel' as const, first: i === 0, extra: i >= MAIN_HOTELS, hotel: {
        hotel_id: String(p.hotel_id), name: (p.name as string | null) ?? null, coords,
        role: String(p.role), total_price: Number(p.total_price) } }] : []
    })
  }
  return [{ kind: 'event', event }]
}

// Hotels after these drop in quickly: they're the extras behind "Show all" (HOTELS_SHOWN)
const MAIN_HOTELS = 5
const usd = (n: number) => n.toLocaleString('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 0 })
const shortDay = (iso: string) => new Date(`${iso.slice(0, 10)}T12:00:00`).toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
export const ROLE_LABEL: Record<Role, string> = { home: 'your airport', alternative: 'cheaper airport', near_miss: 'near miss', hub: 'nearby hub' }
export const VERDICT_LABEL: Record<Verdict, string> = { ...ROLE_LABEL, skipped: 'skipped' }

// The status line for a candidate as it's weighed: where it is, its usual fare, the verdict and why
export function candidateCaption(c: LiveCandidate): string {
  const where = [c.name ? `${c.code} (${c.name})` : c.code, c.distance_km != null ? `${c.distance_km} km away` : null,
    c.verdict !== 'home' && c.avg_fare != null ? `usually ${usd(c.avg_fare)} each way` : null].filter(Boolean).join(', ')
  return c.verdict === 'skipped' ? `${where}: skipped, ${c.reason}.` : c.verdict === 'home'
    ? `${where}: your airport, ${c.reason}.` : `${where}: keeping it as a ${VERDICT_LABEL[c.verdict]}, ${c.reason}.`
}

// The ring's radius as a closed polygon around the center, for the map
export function circle([lon, lat]: LngLat, km: number, n = 64): LngLat[] {
  const dLat = km / 111, dLon = km / (111 * Math.cos((lat * Math.PI) / 180))
  return Array.from({ length: n + 1 }, (_, i) => {
    const t = (i / n) * 2 * Math.PI
    return [lon + dLon * Math.cos(t), lat + dLat * Math.sin(t)] as LngLat
  })
}

// Apply one item. `key` numbers items, so comments and camera moves are stable on replay.
// The whole route, origin to destination: the live map's first move (the "places" event),
// which the map also holds while planning starts, so that first move doesn't jump
export const ROUTE_VIEW = { maxZoom: 6, pitch: 30 }

export function step(s: LiveState, item: Item, key: number): LiveState {
  if (item.kind === 'scan') {
    const { scan } = item
    const where = scan.side === 'origin' ? 'leaving from' : 'flying into'
    return { ...s, scans: [...s.scans, scan], status: `Looking for airports within ${scan.radius_km} km of ${scan.name} to consider ${where}…`,
      // Close in on this side: the search radius fills the view
      focus: { key, kind: 'fit', points: circle(scan.center, scan.radius_km, 8), maxZoom: 7.5, pitch: 35 } }
  }
  if (item.kind === 'candidate') {
    const c = item.candidate
    return { ...s, candidates: [...s.candidates, c], latest: `${c.side}:${c.code}`, status: candidateCaption(c) }
  }
  if (item.kind === 'airport') {
    const a = item.airport
    const airports = [...s.airports.filter((o) => !(o.code === a.code && o.side === a.side)), a]
    if (item.seen) return { ...s, airports } // already on the map as a candidate
    const city = s.places?.[a.side].coords
    return { ...s, airports, status: `${a.code}: ${ROLE_LABEL[a.role]}`,
      focus: { key, kind: 'fit', points: [...airports.filter((o) => o.side === a.side).map((o) => o.coords), ...(city ? [city] : [])], maxZoom: 8.5, pitch: 40 } }
  }
  if (item.kind === 'hotel') {
    const h = item.hotel
    const hotels = [...s.hotels, h]
    // The first pin: fly in close to see it among the 3D buildings. Each next one eases the
    // camera out a little to frame them all.
    const focus: Focus = item.first
      ? { key, kind: 'fly', center: h.coords, zoom: 16.8, pitch: 62, bearing: -30, ms: 2600 }
      : { key, kind: 'fit', points: hotels.map((x) => x.coords), maxZoom: Math.max(13.5, 16.6 - 0.8 * hotels.length),
          pitch: 58, bearing: -30, ms: item.extra ? 550 : 2200 }
    return { ...s, hotels, status: `${h.name ?? 'A hotel'}: ${usd(h.total_price)} for the stay`, focus }
  }
  const e = item.event
  switch (e.type) {
    case 'stage':
      return e.status === 'started' && e.node ? { ...s, node: e.node } : s
    case 'say':
      return { ...s, comments: [...s.comments, { id: key, text: String(e.text) }] }
    case 'places': {
      const o = e.origin as { name: string; lat: number; lon: number }, d = e.destination as typeof o
      const places = { origin: { name: o.name, coords: [o.lon, o.lat] as LngLat }, destination: { name: d.name, coords: [d.lon, d.lat] as LngLat } }
      return { ...s, places, status: `Planning ${o.name} → ${d.name}`,
        focus: { key, kind: 'fit', points: [places.origin.coords, places.destination.coords], ...ROUTE_VIEW } }
    }
    case 'flight_search': {
      if (e.status === 'started') {
        const search: LiveSearch = { id: String(e.id), from: String(e.from), to: String(e.to), kind: (e.kind as Role) ?? 'home',
          depart_date: String(e.depart_date), return_date: (e.return_date as string | null) ?? null, status: 'started' }
        const dates = search.return_date ? `${shortDay(search.depart_date)}–${shortDay(search.return_date)}` : shortDay(search.depart_date)
        const first = !s.searches.length
        return { ...s, searches: [...s.searches, search], status: `Searching ${search.from} → ${search.to}, ${dates}…`,
          // Pull back once to frame every airport kept; later searches draw in that view
          focus: first && s.airports.length ? { key, kind: 'fit', points: s.airports.map((a) => a.coords), maxZoom: 6.5, pitch: 35 } : s.focus }
      }
      const before = s.searches.find((q) => q.id === e.id)
      if (!before) return s
      const after: LiveSearch = { ...before, status: e.status as LiveSearch['status'],
        offers: (e.offers as number | undefined) ?? 0, cheapest: (e.cheapest as number | null | undefined) ?? null }
      const status = after.status === 'done' ? `${after.from} → ${after.to}: ${after.offers} flight${after.offers === 1 ? '' : 's'} from ${usd(after.cheapest ?? 0)}`
        : after.status === 'empty' ? `${after.from} → ${after.to}: no flights on those dates` : `${after.from} → ${after.to}: the search failed`
      // The airlines it found join the panel's sources (each once)
      const found = (Array.isArray(e.airlines) ? e.airlines as LiveAirline[] : [])
        .filter((a) => a && typeof a.name === 'string' && !s.airlines.some((b) => b.name === a.name))
      return { ...s, searches: s.searches.map((q) => (q.id === after.id ? after : q)), status,
        airlines: found.length ? [...s.airlines, ...found] : s.airlines }
    }
    case 'flight_pick': {
      const pick = { offer_id: String(e.offer_id), from: String(e.from), to: String(e.to), total: Number(e.total), stops: Number(e.stops) }
      const ends = s.airports.filter((a) => a.code === pick.from || a.code === pick.to).map((a) => a.coords)
      return { ...s, pick, focus: ends.length === 2 ? { key, kind: 'fit', points: ends, maxZoom: 6.5, pitch: 45 } : s.focus }
    }
    case 'hotel_center': {
      const coords = ll(e.lat, e.lon)
      if (!coords) return s
      const center: LiveCenter = { name: String(e.name), coords, source: e.source === 'area' ? 'area' : 'city',
        ...(e.because ? { because: String(e.because) } : {}) }
      return { ...s, centers: [...s.centers, center], status: `Hotels around ${center.name}`,
        focus: { key, kind: 'fly', center: coords, zoom: center.source === 'area' ? 12.5 : 11.5, pitch: 55, bearing: -20 } }
    }
    case 'hotel_ring': {
      const center = s.centers.length - 1
      if (center < 0) return s
      const radius = Number(e.radius_km)
      const ring: LiveRing = { center, radius_km: radius, status: e.status === 'done' ? 'done' : 'searching',
        listed: e.listed as number | undefined, fit: e.fit as number | undefined }
      const rings = [...s.rings.filter((r) => !(r.center === center && r.radius_km === radius)), ring]
      if (ring.status === 'searching') {
        return { ...s, rings, status: `Looking for hotels within ${radius} km…`,
          focus: { key, kind: 'fit', points: circle(s.centers[center].coords, radius, 4), maxZoom: 14, pitch: 50 } }
      }
      return { ...s, rings, status: `${radius} km: ${ring.listed ?? 0} hotels listed, ${ring.fit ?? 0} fit the budget so far` }
    }
    default:
      return s // unknown types are ignored
  }
}

// How long an item stays on screen before the next one plays (ms). Long enough to read the
// status line or sentence it brings; airports already on the map as candidates take none.
export function dwell(item: Item): number {
  switch (item.kind) {
    case 'scan': return 2400
    case 'candidate': return item.candidate.verdict === 'skipped' ? 1500 : 2400
    case 'airport': return item.seen ? 0 : 1400
    // The first 5 hotels at reading pace, the rest (behind "Show all") 4x faster
    case 'hotel': return item.first ? 3200 : item.extra ? 500 : 2000
  }
  const e = item.event
  switch (e.type) {
    case 'say': return Math.min(3000, Math.max(1500, 800 + 26 * String(e.text).length))
    case 'places': return 1800
    case 'flight_search': return e.status === 'started' ? 800 : 800
    case 'flight_pick': return 1800
    case 'hotel_center': return 2400
    case 'hotel_ring': return e.status === 'searching' ? 1000 : 900
    case 'stage': return 250
    default: return 0
  }
}

// Every item at once: the state playback ends in (Skip, reduced motion)
export const replayAll = (items: Item[]) => items.reduce((s, item, i) => step(s, item, i + 1), emptyLive())
