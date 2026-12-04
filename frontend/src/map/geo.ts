export type LngLat = [number, number]

export const MAPBOX_TOKEN: string = import.meta.env.VITE_MAPBOX_TOKEN ?? ''

const rad = (d: number) => (d * Math.PI) / 180
const deg = (r: number) => (r * 180) / Math.PI

// Points along the great circle from a to b, so flight arcs curve like real routes.
export function greatCircle(a: LngLat, b: LngLat, n = 128): LngLat[] {
  const toVec = ([lng, lat]: LngLat) => [
    Math.cos(rad(lat)) * Math.cos(rad(lng)), Math.cos(rad(lat)) * Math.sin(rad(lng)), Math.sin(rad(lat))]
  const p = toVec(a), q = toVec(b)
  const omega = Math.acos(Math.min(1, Math.max(-1, p[0] * q[0] + p[1] * q[1] + p[2] * q[2])))
  if (omega < 1e-9) return [a, b]
  return Array.from({ length: n + 1 }, (_, i) => {
    const t = i / n
    const s1 = Math.sin((1 - t) * omega) / Math.sin(omega), s2 = Math.sin(t * omega) / Math.sin(omega)
    const [x, y, z] = [0, 1, 2].map((k) => s1 * p[k] + s2 * q[k])
    return [deg(Math.atan2(y, x)), deg(Math.atan2(z, Math.hypot(x, y)))] as LngLat
  })
}

const cache = new Map<string, Promise<LngLat | null>>()

// Coordinates for a place label like "Greenville, SC" (Mapbox Geocoding v6). The agent's
// "Which Greenville?" options carry only an id and a label, so the map looks them up.
export function geocode(label: string): Promise<LngLat | null> {
  const q = label.split(' (')[0]
  if (!MAPBOX_TOKEN) return Promise.resolve(null)
  if (!cache.has(q)) {
    const url = `https://api.mapbox.com/search/geocode/v6/forward?q=${encodeURIComponent(q)}`
      + `&country=us&types=place&limit=1&access_token=${MAPBOX_TOKEN}`
    cache.set(q, fetch(url).then((r) => (r.ok ? r.json() : null))
      .then((d) => d?.features?.[0]?.geometry?.coordinates ?? null, () => null))
  }
  return cache.get(q)!
}

// Rough distance in km; enough to tell whether two points are worth a line between them
export const km = (a: LngLat, b: LngLat) =>
  Math.hypot((a[1] - b[1]) * 111, (a[0] - b[0]) * 111 * Math.cos(rad((a[1] + b[1]) / 2)))

export const prefersReducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches
