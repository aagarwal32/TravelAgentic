import 'mapbox-gl/dist/mapbox-gl.css'
import { motion } from 'motion/react'
import { useEffect, useMemo, useRef, useState } from 'react'
import MapGL, { Layer, Marker, Source, type MapRef } from 'react-map-gl/mapbox'
import { circle, ROLE_LABEL, ROUTE_VIEW, VERDICT_LABEL, type LiveState, type Verdict } from '../live/reduce.ts'
import { greatCircle, MAPBOX_TOKEN, prefersReducedMotion, type LngLat } from './geo.ts'
import type { Preset } from './theme.ts'
import { MapControls } from './MapControls.tsx'
import { IdleRoute } from './IdleRoute.tsx'
import type { IdleRoute as IdleRouteData } from './idleRoutes.ts'

export type Scene = {
  phase: 'idle' | 'intake' | 'searching' | 'results'
  origin?: LngLat
  destination?: LngLat
  choices?: { label: string; coords: LngLat }[]
  highlight?: string | null // label of the hovered choice
  panelWidth: number // width of the left panel, kept clear of the camera's focus
  onChoose?: (label: string) => void // a choice pin was clicked
  hotels?: { id: string; label: string; coords: LngLat; minor?: boolean }[] // result hotels with a known position; minor: past the first few (greyed)
  hotelFocus?: boolean // the hotel list is in view: fly in close to the hotels
  // Where the hotel search was centered (a named area, or the city). Shown with the hotels;
  // in the route view it stands in for them ("Miami · 4 offers") and clicking it goes back.
  hotelCenter?: { name: string; coords: LngLat; offers: number; area: boolean }
  onCenterClick?: () => void
  activeHotel?: string | null // hovered hotel, highlighted on the map
  onHotelHover?: (id: string | null) => void
  onHotelClick?: (id: string) => void
  // A hotel whose card is open: the camera flies in close to it in 3D
  focusHotel?: LngLat
  // The drive between an airport and the city (or its hotels), drawn dashed
  groundLegs?: { from: LngLat; to: LngLat; label: string; arrive: boolean }[]
  // While the agent plans: what it has looked at so far (src/live), played back step by step
  live?: LiveState
  controls?: boolean // the zoom and direction buttons (the agent page)
  // The shown flight's connections, in order: the route runs through them, each marked with
  // its layover ("DFW · 2h 10m layover")
  via?: { code: string; coords: LngLat; layover_min: number | null }[]
  returning?: boolean // the route shown is the return flight: drawn red, not blue
  // Home only: the example trip typed in the query box, drawn faintly on the idle globe
  idleRoute?: IdleRouteData & { fading: boolean }
}

// Lines drawn on the map, by light preset: by day darker shades, so they show on the light map
const LINES = {
  night: { glow: '#38bdf8', glowOpacity: 0.7, mid: '#7dd3fc', core: '#f0f9ff', pending: '#7dd3fc', miss: '#94a3b8', done: '#6ee7b7',
    pickGlow: '#38bdf8', pick: '#f0f9ff', scan: '#38bdf8', scanLine: '#7dd3fc', ring: '#fcd34d', ground: '#fcd34d' },
  day: { glow: '#3b82f6', glowOpacity: 0.35, mid: '#1d4ed8', core: '#1e3a8a', pending: '#0369a1', miss: '#64748b', done: '#047857',
    pickGlow: '#3b82f6', pick: '#1e3a8a', scan: '#0284c7', scanLine: '#0369a1', ring: '#d97706', ground: '#b45309' },
} satisfies Record<Preset, Record<string, string | number>>
// The return flight's route: red (a common color for the way back), by day darker
const RETURN_LINES = {
  night: { glow: '#fb7185', mid: '#fda4af', core: '#fff1f2' },
  day: { glow: '#f43f5e', mid: '#be123c', core: '#881337' },
} satisfies Record<Preset, Record<string, string>>
// Pins and labels on the map: by day a white fill with dark text, so they stand off the light map
// (white price pills with dark text, as on booking sites; the selected one turns dark)
const PIN = 'bg-slate-950/80 text-amber-200 ring-1 ring-amber-300/40 backdrop-blur light:bg-paper light:text-ink light:ring-[#0f172a]/15 light:shadow-md'
// A hotel past the first few in the list (behind "Show all"): greyed, still clickable
const PIN_MINOR = 'bg-slate-950/60 text-slate-400 ring-1 ring-white/10 backdrop-blur light:bg-[#e2e8f0] light:text-[#475569] light:ring-[#0f172a]/10 light:shadow-sm'
const PIN_ACTIVE = 'bg-amber-300 text-slate-950 shadow-amber-300/50 light:bg-ink light:text-paper light:shadow-ink/30'
const LABEL = 'bg-slate-950/75 text-slate-100 backdrop-blur light:bg-paper/90 light:text-ink light:shadow-sm'
// The amber search-center pin keeps its light amber by day too, with dark text
const CENTER = 'bg-amber-300 text-slate-950 light:bg-[#fcd34d] light:text-ink'

const ZOOMED_OUT = 1.5 // zoom levels out from the hotel close-up (about 3x wider) that count as zoomed out

const ROLE_COLOR: Record<Verdict, string> = { home: 'bg-sky-300', alternative: 'bg-emerald-300', near_miss: 'bg-fuchsia-300', hub: 'bg-orange-300', skipped: 'bg-slate-500' }
const drop = { initial: { opacity: 0, y: -28, scale: 0.6 }, animate: { opacity: 1, y: 0, scale: 1 },
  transition: { type: 'spring' as const, stiffness: 260, damping: 18 } }

// The sky around the globe for each light preset: night has stars, day a blue horizon
const FOG: Record<Preset, Record<string, string | number>> = {
  night: { color: 'rgb(12, 14, 34)', 'high-color': 'rgb(38, 64, 160)', 'horizon-blend': 0.04,
    'space-color': 'rgb(3, 4, 12)', 'star-intensity': 0.75 },
  // Day: a light sky all the way out, so there's no dark ring around the globe
  day: { color: 'rgb(226, 236, 250)', 'high-color': 'rgb(150, 190, 245)', 'horizon-blend': 0.12,
    'space-color': 'rgb(169, 198, 234)', 'star-intensity': 0 },
}

// The app plans US trips only, so the idle globe rests on the lower 48 (fitted between the
// nav and the prompt, so the country fills the view rather than the oceans) and drifts a
// few degrees back and forth instead of spinning the world
const US_BOUNDS: [LngLat, LngLat] = [[-124.8, 24.4], [-66.9, 49.4]]
const idlePadding = () => ({ top: 84, left: 16, right: 16, bottom: Math.round(window.innerHeight * 0.36) })
const DRIFT = { lng: 2.5, lat: 0.6, lngPeriod: 140_000, latPeriod: 200_000 } // degrees and ms
const drift = (t: number): LngLat => [DRIFT.lng * Math.sin((2 * Math.PI * t) / DRIFT.lngPeriod),
  DRIFT.lat * Math.sin((2 * Math.PI * t) / DRIFT.latPeriod)]

// Runs fn(dt) every frame while active; used for the idle drift.
function useFrames(active: boolean, fn: (dt: number) => void) {
  const fnRef = useRef(fn)
  useEffect(() => { fnRef.current = fn })
  useEffect(() => {
    if (!active || prefersReducedMotion()) return
    let last = performance.now(), id = 0
    const tick = (now: number) => { fnRef.current(Math.min(now - last, 50)); last = now; id = requestAnimationFrame(tick) }
    id = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(id)
  }, [active])
}

export function TripMap({ scene, preset = 'night' }: { scene: Scene; preset?: Preset }) {
  const ref = useRef<MapRef>(null)
  const [loaded, setLoaded] = useState(false)
  const [held, setHeld] = useState(false) // the user is dragging: pause automatic motion
  const [bearing, setBearing] = useState(0) // which way the map faces, for the compass
  const release = useRef<ReturnType<typeof setTimeout>>(undefined)
  // The map buttons count as handling the map: the idle drift waits, as after a drag
  const holdBriefly = () => { setHeld(true); clearTimeout(release.current); release.current = setTimeout(() => setHeld(false), 2500) }
  const [drawn, setDrawn] = useState(0)
  // Zoomed well out from the hotels (by hand, or by any camera move): their pins give way to
  // the one "Name · N offers" pin. Measured against the zoom the hotel close-up settled at.
  const [zoomedOut, setZoomedOut] = useState(false)
  const hotelZoom = useRef<number | null>(null)
  const fittingHotels = useRef(false)
  const watchZoom = (zoom: number, settled: boolean) => {
    if (settled && fittingHotels.current) { hotelZoom.current = zoom; fittingHotels.current = false }
    setZoomedOut(hotelZoom.current != null && zoom < hotelZoom.current - ZOOMED_OUT)
  }

  const { phase, origin, destination, choices, highlight, panelWidth, onChoose,
    hotels, hotelFocus, activeHotel, onHotelHover, onHotelClick, groundLegs, focusHotel, hotelCenter, onCenterClick } = scene
  const focusHotelKey = focusHotel?.join()
  const live = phase === 'searching' ? scene.live : undefined
  const focus = live?.focus
  const via = scene.via
  const viaKey = via?.map((v) => v.coords.join()).join('|') ?? ''
  // The route: a great circle between each airport in turn (through the connections)
  const arc = useMemo(() => {
    if (!origin || !destination) return null
    const points = [origin, ...(via ?? []).map((v) => v.coords), destination]
    return points.slice(1).flatMap((to, k) => greatCircle(points[k], to, via?.length ? 64 : 128).slice(k ? 1 : 0))
  // eslint-disable-next-line react-hooks/exhaustive-deps -- via compared by value
  }, [origin, destination, viaKey])
  const padding = useMemo(() => {
    const side = window.innerWidth >= 1024 ? panelWidth + 64 : 40
    return { left: side, right: 64, top: 96, bottom: window.innerWidth >= 1024 ? 96 : window.innerHeight * 0.64 }
  }, [panelWidth])

  // Day or night: switch the preset on the loaded style (US time of day, or the Account setting)
  useEffect(() => {
    const map = ref.current?.getMap()
    if (loaded && map?.setConfigProperty) map.setConfigProperty('basemap', 'lightPreset', preset)
  }, [loaded, preset])

  // Draw the arc from origin to destination whenever the route changes
  useEffect(() => {
    if (!arc || prefersReducedMotion()) return
    let id = 0
    const start = performance.now()
    const tick = (now: number) => {
      const t = Math.min(1, (now - start) / 1800)
      setDrawn(Math.ceil((1 - (1 - t) ** 3) * arc.length))
      if (t < 1) id = requestAnimationFrame(tick)
    }
    id = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(id)
  }, [arc])

  // Close-up of the hotels in 3D; one hotel alone gets a little city around it. When the
  // flight lands away from them (FLL for Miami), the airport joins the frame so the drive
  // from landing to the hotels is visible.
  function fitHotels(duration: number) {
    const map = ref.current
    if (!map || !hotels?.length) return
    const airport = groundLegs?.find((g) => g.arrive)?.from
    const points = [...hotels.map((h) => h.coords), ...(airport ? [airport] : [])]
    const lngs = points.map((p) => p[0]), lats = points.map((p) => p[1])
    fittingHotels.current = true // its zoom is what "zoomed out" is measured from
    map.fitBounds([[Math.min(...lngs) - 0.004, Math.min(...lats) - 0.004], [Math.max(...lngs) + 0.004, Math.max(...lats) + 0.004]],
      { padding, pitch: 58, bearing: -18, maxZoom: 15.5, duration, essential: true })
  }
  // The "N offers" pin: back to the hotels. Already on them (zoomed out by hand), fly back here.
  const backToHotels = () => {
    if (hotelFocus) fitHotels(prefersReducedMotion() ? 0 : 2000)
    onCenterClick?.()
  }

  // Camera: one move per scene change
  useEffect(() => {
    const map = ref.current
    if (!map || !loaded) return
    const duration = prefersReducedMotion() ? 0 : 2600
    const fit = (points: LngLat[], pitch: number, maxZoom: number, ms = duration) => {
      const lngs = points.map((p) => p[0]), lats = points.map((p) => p[1])
      map.fitBounds([[Math.min(...lngs), Math.min(...lats)], [Math.max(...lngs), Math.max(...lats)]],
        { padding, pitch, maxZoom, duration: ms, essential: true })
    }
    // Live playback: each step moves the camera to what the agent is looking at
    if (focus) {
      const ms = prefersReducedMotion() ? 0 : focus.ms ?? (focus.kind === 'fly' ? 2240 : 1400)
      if (focus.kind === 'fit') {
        const lngs = focus.points.map((p) => p[0]), lats = focus.points.map((p) => p[1])
        map.fitBounds([[Math.min(...lngs), Math.min(...lats)], [Math.max(...lngs), Math.max(...lats)]],
          { padding, pitch: focus.pitch, maxZoom: focus.maxZoom, duration: ms, essential: true,
            ...(focus.bearing != null ? { bearing: focus.bearing } : {}) })
      } else map.flyTo({ center: focus.center, zoom: focus.zoom, pitch: focus.pitch, bearing: focus.bearing ?? 0,
        padding, duration: ms, essential: true })
      return
    }
    // Idle: lift the globe above the hero text
    if (phase === 'idle') map.fitBounds(US_BOUNDS, { padding: idlePadding(), pitch: 0, bearing: 0, duration, essential: true })
    else if (phase === 'searching' && origin && destination)
      // Planning has started but its first live step hasn't played: frame the route the
      // way that step will ("places"), so nothing jumps when it does. (This used to dive
      // to the destination and orbit it, then jump back out for the live steps.)
      fit([origin, destination], ROUTE_VIEW.pitch, ROUTE_VIEW.maxZoom)
    else if (choices?.length) fit(choices.map((c) => c.coords), 20, 6)
    else if (phase === 'results' && focusHotel)
      // An open hotel card: close enough to see the building in 3D
      map.flyTo({ center: focusHotel, zoom: 17.2, pitch: 65, bearing: -35, padding, duration: duration * 0.9, essential: true })
    else if (phase === 'results' && hotelFocus && hotels?.length) fitHotels(duration)
    else if (origin && destination)
      // Results also frame the drives at each end, so landing and the hotels show together
      fit([origin, destination, ...(phase === 'results' ? (via ?? []).map((v) => v.coords) : []),
        ...(phase === 'results' ? groundLegs ?? [] : []).flatMap((g) => [g.from, g.to])],
        phase === 'results' ? 45 : 30, 8)
    else if (origin || destination) map.flyTo({ center: (origin ?? destination)!, zoom: 4.2, pitch: 25, padding, duration, essential: true })
  // eslint-disable-next-line react-hooks/exhaustive-deps -- a live focus runs once per key
  }, [loaded, phase, origin, destination, choices, padding, hotelFocus, hotels, groundLegs, focus?.key, focusHotelKey, viaKey])

  // Idle: drift slowly over the US. Moved by the change in drift each frame, so it carries on
  // from wherever a drag left it.
  const idleTime = useRef(0)
  useFrames(loaded && !held && phase === 'idle', (dt) => {
    const map = ref.current?.getMap()
    if (!map || map.isEasing()) return
    const before = drift(idleTime.current)
    idleTime.current += dt
    const after = drift(idleTime.current), c = map.getCenter()
    map.setCenter([c.lng + after[0] - before[0], c.lat + after[1] - before[1]])
  })

  if (!MAPBOX_TOKEN) {
    // No token: keep the sky's look without a map (night, or a light day sky)
    return <div aria-hidden className={`fixed inset-0 ${preset === 'day'
      ? 'bg-[radial-gradient(ellipse_at_50%_120%,#f1f5f9_0%,#dbe7f6_50%,#a9c6ea_100%)]'
      : 'bg-[radial-gradient(ellipse_at_50%_120%,#1e2a78_0%,#070818_55%,#03040c_100%)]'}`} />
  }

  // Live layers: every search as an arc between its airports, and each hotel search ring
  const where = new Map((live?.airports ?? []).map((a) => [a.code, a.coords]))
  const searchArcs = live && {
    type: 'FeatureCollection' as const,
    features: live.searches.flatMap((q) => {
      const a = where.get(q.from), b = where.get(q.to)
      const picked = live.pick && live.pick.from === q.from && live.pick.to === q.to
      return a && b ? [{ type: 'Feature' as const, properties: { status: picked ? 'pick' : q.status },
        geometry: { type: 'LineString' as const, coordinates: greatCircle(a, b, 64) } }] : []
    }),
  }
  const scanShapes = live && {
    type: 'FeatureCollection' as const,
    features: live.scans.map((scan) => ({ type: 'Feature' as const, properties: {},
      geometry: { type: 'Polygon' as const, coordinates: [circle(scan.center, scan.radius_km, 96)] } })),
  }
  const asCandidate = new Set((live?.candidates ?? []).map((c) => `${c.side}:${c.code}`))
  const ringShapes = live && {
    type: 'FeatureCollection' as const,
    features: live.rings.map((r) => ({ type: 'Feature' as const,
      properties: { status: r.status, current: r.center === live.centers.length - 1 },
      geometry: { type: 'Polygon' as const, coordinates: [circle(live.centers[r.center].coords, r.radius_km)] } })),
  }
  const lines = scene.returning ? { ...LINES[preset], ...RETURN_LINES[preset] } : LINES[preset]
  // The hotels' own pins, or (route view, or zoomed well out) the one "N offers" pin
  const closeUp = !!hotelFocus && !zoomedOut
  const shown = !arc ? 0 : prefersReducedMotion() ? arc.length : drawn
  const line = arc && shown > 1 ? { type: 'Feature' as const, properties: {},
    geometry: { type: 'LineString' as const, coordinates: arc.slice(0, shown) } } : null

  return (<>
    <div className={`fixed inset-0 transition-opacity duration-1000 ${loaded ? 'opacity-100' : 'opacity-0'}`}>
      <MapGL
        ref={ref}
        mapboxAccessToken={MAPBOX_TOKEN}
        mapStyle="mapbox://styles/mapbox/standard"
        projection="globe"
        fog={FOG[preset]}
        initialViewState={{ bounds: US_BOUNDS, fitBoundsOptions: { padding: idlePadding() } }}
        style={{ width: '100%', height: '100%' }}
        attributionControl={false}
        // The light preset from the first frame (no flash of the other one); later changes go
        // through setConfigProperty below. Shown once the style is in.
        config={{ basemap: { lightPreset: preset, showPointOfInterestLabels: false, showPlaceLabels: false } }}
        onStyleData={() => setLoaded(true)}
        onZoom={(e) => watchZoom(e.viewState.zoom, false)}
        onMoveEnd={(e) => watchZoom(e.viewState.zoom, true)}
        onRotate={(e) => setBearing(e.viewState.bearing)}
        onDragStart={() => setHeld(true)}
        onDragEnd={() => setTimeout(() => setHeld(false), 2500)}
      >
        {phase === 'idle' && scene.idleRoute && <IdleRoute key={scene.idleRoute.text} route={scene.idleRoute} preset={preset} />}
        {line && !live && (
          <Source id="route" type="geojson" data={line}>
            <Layer id="route-glow" type="line" slot="top"
              paint={{ 'line-color': lines.glow, 'line-width': 18, 'line-blur': 14, 'line-opacity': lines.glowOpacity, 'line-emissive-strength': 1 }}
              layout={{ 'line-cap': 'round', 'line-join': 'round' }} />
            <Layer id="route-mid" type="line" slot="top"
              paint={{ 'line-color': lines.mid, 'line-width': 4.5, 'line-blur': 1.5, 'line-opacity': 0.9, 'line-emissive-strength': 1 }}
              layout={{ 'line-cap': 'round', 'line-join': 'round' }} />
            <Layer id="route-core" type="line" slot="top"
              paint={{ 'line-color': lines.core, 'line-width': 1.6, 'line-emissive-strength': 1 }}
              layout={{ 'line-cap': 'round', 'line-join': 'round' }} />
          </Source>
        )}
        {/* Where the shown flight changes planes, with the layover */}
        {phase === 'results' && line && via?.map((v) => (
          <Marker key={`via-${v.code}`} longitude={v.coords[0]} latitude={v.coords[1]} anchor="bottom">
            <div className="flex flex-col items-center">
              <span className={`mb-1 flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] whitespace-nowrap ring-1 ring-white/15 ${LABEL}`}>
                <TransferIcon /><b className="font-mono">{v.code}</b>
                {v.layover_min != null && <span>· {layover(v.layover_min)} layover</span>}
              </span>
              <span className={`size-2.5 rounded-full ring-2 ring-white/80 ${scene.returning ? 'bg-rose-400' : 'bg-sky-300'}`} />
            </div>
          </Marker>
        ))}
        {phase === 'results' && !!groundLegs?.length && (
          <Source id="ground" type="geojson" data={{ type: 'FeatureCollection', features: groundLegs.map((g) => ({
            type: 'Feature' as const, properties: {}, geometry: { type: 'LineString' as const, coordinates: [g.from, g.to] } })) }}>
            <Layer id="ground-line" type="line" slot="top"
              paint={{ 'line-color': lines.ground, 'line-width': 2.5, 'line-dasharray': [1.5, 1.5], 'line-opacity': 0.9, 'line-emissive-strength': 1 }}
              layout={{ 'line-cap': 'round' }} />
          </Source>
        )}
        {/* Drive labels only in the hotel close-up: at country zoom they crowd the pins */}
        {phase === 'results' && closeUp && groundLegs?.filter((g) => g.arrive).map((g) => (
          <Marker key={g.label + g.from.join()} longitude={(g.from[0] + g.to[0]) / 2} latitude={(g.from[1] + g.to[1]) / 2}>
            <span className={`rounded-full px-2.5 py-1 text-[11px] font-medium whitespace-nowrap ${PIN}`}>
              {g.label}
            </span>
          </Marker>
        ))}
        {searchArcs && (
          <Source id="live-searches" type="geojson" data={searchArcs}>
            <Layer id="live-search-pending" type="line" slot="top" filter={['==', ['get', 'status'], 'started']}
              paint={{ 'line-color': lines.pending, 'line-width': 2.5, 'line-dasharray': [1.2, 1.4], 'line-opacity': 0.85, 'line-emissive-strength': 1 }} />
            <Layer id="live-search-miss" type="line" slot="top" filter={['in', ['get', 'status'], ['literal', ['empty', 'failed']]]}
              paint={{ 'line-color': lines.miss, 'line-width': 1.5, 'line-dasharray': [1, 2], 'line-opacity': 0.55, 'line-emissive-strength': 1 }} />
            <Layer id="live-search-done" type="line" slot="top" filter={['==', ['get', 'status'], 'done']}
              paint={{ 'line-color': lines.done, 'line-width': 2.5, 'line-opacity': live?.pick ? 0.35 : 0.9, 'line-emissive-strength': 1 }} />
            <Layer id="live-search-pick-glow" type="line" slot="top" filter={['==', ['get', 'status'], 'pick']}
              paint={{ 'line-color': lines.pickGlow, 'line-width': 16, 'line-blur': 12, 'line-opacity': lines.glowOpacity, 'line-emissive-strength': 1 }} />
            <Layer id="live-search-pick" type="line" slot="top" filter={['==', ['get', 'status'], 'pick']}
              paint={{ 'line-color': lines.pick, 'line-width': 3, 'line-emissive-strength': 1 }} />
          </Source>
        )}
        {scanShapes && (
          <Source id="live-scans" type="geojson" data={scanShapes}>
            <Layer id="live-scan-fill" type="fill" slot="top" paint={{ 'fill-color': lines.scan, 'fill-opacity': 0.05, 'fill-emissive-strength': 1 }} />
            <Layer id="live-scan-line" type="line" slot="top"
              paint={{ 'line-color': lines.scanLine, 'line-width': 1.5, 'line-dasharray': [2, 2], 'line-opacity': 0.7, 'line-emissive-strength': 1 }} />
          </Source>
        )}
        {live?.scans.map((scan) => (
          <Marker key={`scan-${scan.side}`} longitude={scan.center[0]} latitude={scan.center[1] + scan.radius_km / 111} anchor="bottom">
            <span className={`rounded-full px-2.5 py-0.5 text-[11px] whitespace-nowrap ${LABEL}`}>
              Airports within {scan.radius_km} km
            </span>
          </Marker>
        ))}
        {live?.candidates.map((c) => {
          const key = `${c.side}:${c.code}`, latest = live.latest === key, skipped = c.verdict === 'skipped'
          return (
            <Marker key={`candidate-${key}`} longitude={c.coords[0]} latitude={c.coords[1]} anchor="bottom" style={{ zIndex: latest ? 3 : skipped ? 1 : 2 }}>
              <motion.div {...drop} className={`flex flex-col items-center transition duration-500 ${latest ? 'scale-110' : skipped ? 'opacity-50' : ''}`}>
                <span className={`mb-1 max-w-56 rounded-2xl px-2 py-0.5 text-center text-[11px] text-slate-100 ring-1 backdrop-blur
                  ${latest ? 'bg-slate-950/90 ring-sky-300/60' : 'bg-slate-950/75 ring-white/15'} light:bg-paper/95 light:shadow-sm`}>
                  <b className="font-mono">{c.code}</b>{skipped ? ' ✕' : ` · ${c.verdict === 'home' ? ROLE_LABEL.home : VERDICT_LABEL[c.verdict]}`}
                  {latest && <span className="block text-[10px] text-slate-300">{c.reason}</span>}
                </span>
                <span className={`size-3.5 rounded-full ring-2 ${skipped ? 'ring-white/40' : 'ring-white/80'} ${ROLE_COLOR[c.verdict]}`} />
              </motion.div>
            </Marker>
          )
        })}
        {ringShapes && (
          <Source id="live-rings" type="geojson" data={ringShapes}>
            <Layer id="live-ring-fill" type="fill" slot="top" filter={['==', ['get', 'current'], true]}
              paint={{ 'fill-color': lines.ring, 'fill-opacity': 0.06, 'fill-emissive-strength': 1 }} />
            <Layer id="live-ring-searching" type="line" slot="top" filter={['==', ['get', 'status'], 'searching']}
              paint={{ 'line-color': lines.ring, 'line-width': 2.5, 'line-dasharray': [2, 1.5], 'line-emissive-strength': 1 }} />
            <Layer id="live-ring-done" type="line" slot="top" filter={['==', ['get', 'status'], 'done']}
              paint={{ 'line-color': lines.ring, 'line-width': 1.5, 'line-opacity': 0.6, 'line-emissive-strength': 1 }} />
          </Source>
        )}
        {live?.searches.map((q) => {
          const a = where.get(q.from), b = where.get(q.to)
          // Only searches that found flights get a price; one that found none (or failed) is just
          // its greyed route (live-search-miss), so no label covers the fares around it
          if (!a || !b || q.status !== 'done') return null
          const mid = greatCircle(a, b, 2)[1]
          return (
            <Marker key={`price-${q.id}`} longitude={mid[0]} latitude={mid[1]}>
              <motion.span {...drop} className={`rounded-full px-2 py-0.5 font-mono text-[11px] font-semibold whitespace-nowrap shadow-lg
                bg-slate-950/85 text-emerald-200 ring-1 ring-emerald-300/40 light:bg-paper/95`}>
                {`$${Math.round(q.cheapest ?? 0)}`}
              </motion.span>
            </Marker>
          )
        })}
        {live?.airports.filter((a) => !asCandidate.has(`${a.side}:${a.code}`)).map((a) => (
          <Marker key={`airport-${a.side}-${a.code}`} longitude={a.coords[0]} latitude={a.coords[1]} anchor="bottom">
            <motion.div {...drop} className="flex flex-col items-center">
              <span className={`mb-1 rounded-full px-2 py-0.5 text-[11px] whitespace-nowrap ring-1 ring-white/15 ${LABEL}`}>
                <b className="font-mono">{a.code}</b> · {a.side === 'destination' && a.role === 'home' ? 'arrival' : ROLE_LABEL[a.role]}
                {a.drive_min != null && a.drive_min >= 20 ? ` · ${Math.round(a.drive_min)} min` : ''}
              </span>
              <span className={`size-3.5 rounded-full ring-2 ring-white/80 ${ROLE_COLOR[a.role]}`} />
            </motion.div>
          </Marker>
        ))}
        {live?.centers.map((c, i) => {
          const current = i === live.centers.length - 1
          return (
            <Marker key={`center-${i}`} longitude={c.coords[0]} latitude={c.coords[1]} anchor="bottom" style={{ zIndex: current ? 2 : 1 }}>
              <motion.div {...drop} className={`flex flex-col items-center transition-opacity duration-700 ${current ? '' : 'opacity-40'}`}>
                <span className={`mb-1 rounded-full px-2.5 py-0.5 text-[11px] font-semibold whitespace-nowrap shadow-lg ${CENTER}`}>
                  {c.source === 'area' ? '★ ' : ''}{c.name}
                </span>
                <span className="size-3 rotate-45 bg-amber-300 ring-2 ring-white/80" />
              </motion.div>
            </Marker>
          )
        })}
        {live?.rings.filter((r) => r.center === live.centers.length - 1).map((r) => {
          const [lon, lat] = live.centers[r.center].coords
          return (
            <Marker key={`ring-${r.center}-${r.radius_km}`} longitude={lon} latitude={lat + r.radius_km / 111} anchor="bottom">
              <span className={`rounded-full px-2 py-0.5 text-[10px] whitespace-nowrap ${LABEL}`}>
                {r.radius_km} km{r.status === 'done' ? ` · ${r.fit ?? 0} fit` : '…'}
              </span>
            </Marker>
          )
        })}
        {live?.hotels.map((h) => (
          <Marker key={`live-hotel-${h.hotel_id}`} longitude={h.coords[0]} latitude={h.coords[1]} anchor="bottom">
            <motion.div {...drop} className="flex flex-col items-center">
              <span className={`rounded-full px-2.5 py-1 font-mono text-xs font-semibold whitespace-nowrap shadow-lg ${PIN}`}>
                ${Math.round(h.total_price)}
              </span>
              <span className="h-2 w-px bg-amber-300/60" />
              <span className="size-2 rounded-full bg-amber-300/80" />
            </motion.div>
          </Marker>
        ))}
        {origin && <Marker longitude={origin[0]} latitude={origin[1]}><Pin tone="origin" /></Marker>}
        {/* The city's own pin gives way to the search center when that's the city */}
        {destination && !(phase === 'results' && hotelCenter && !hotelCenter.area) && (
          <Marker longitude={destination[0]} latitude={destination[1]}><Pin tone="destination" /></Marker>
        )}
        {choices?.map((c) => (
          <Marker key={c.label} longitude={c.coords[0]} latitude={c.coords[1]} anchor="bottom"
            onClick={(e) => { e.originalEvent.stopPropagation(); onChoose?.(c.label) }}>
            <div title={`Choose ${c.label}`}
              className={`flex cursor-pointer flex-col items-center transition-transform duration-300 hover:scale-125 ${highlight === c.label ? 'scale-125' : ''}`}>
              <span className={`mb-1 rounded-full px-2 py-0.5 text-[11px] font-medium whitespace-nowrap backdrop-blur
                ${highlight === c.label ? 'bg-sky-300 text-slate-950' : 'bg-slate-950/70 text-sky-100 light:bg-paper/95 light:shadow-sm'}`}>{c.label}</span>
              <Pin tone={highlight === c.label ? 'destination' : 'choice'} />
            </div>
          </Marker>
        ))}
        {phase === 'results' && hotelCenter && (
          // Below the hotels' pins when zoomed in; alone (and clickable) in the route view
          <Marker longitude={hotelCenter.coords[0]} latitude={hotelCenter.coords[1]} anchor="bottom" style={{ zIndex: 0 }}
            onClick={(e) => { if (!closeUp) { e.originalEvent.stopPropagation(); backToHotels() } }}>
            {closeUp ? (
              <div className="flex flex-col items-center opacity-90">
                <span className={`mb-1 rounded-full px-2.5 py-0.5 text-[11px] font-semibold whitespace-nowrap shadow-lg ${CENTER}`}>
                  {hotelCenter.area ? '★ ' : ''}{hotelCenter.name}
                </span>
                <span className="size-3 rotate-45 bg-amber-300 ring-2 ring-white/80" />
              </div>
            ) : (
              <button type="button" title="Show the hotels" aria-label={`${hotelCenter.name}, ${hotelCenter.offers} hotel offers: show the hotels`}
                className="flex cursor-pointer flex-col items-center transition-transform duration-300 hover:scale-110 focus-visible:outline-none">
                <span className={`mb-1 rounded-full px-3 py-1 text-xs font-semibold whitespace-nowrap shadow-lg shadow-amber-300/30 ${CENTER}`}>
                  {hotelCenter.area ? '★ ' : ''}{hotelCenter.name} · {hotelCenter.offers} {hotelCenter.offers === 1 ? 'offer' : 'offers'}
                </span>
                <span className="size-3 rotate-45 bg-amber-300 ring-2 ring-white/80" />
              </button>
            )}
          </Marker>
        )}
        {phase === 'results' && closeUp && hotels?.map((h, i) => {
          const active = activeHotel === h.id
          return (
            // Hotels come in list order (the picks cheapest first, then the greyed rest): when
            // pins overlap, the earlier one stays on top
            <Marker key={h.id} longitude={h.coords[0]} latitude={h.coords[1]} anchor="bottom"
              style={{ zIndex: active ? hotels.length + 1 : hotels.length - i }}
              onClick={(e) => { e.originalEvent.stopPropagation(); onHotelClick?.(h.id) }}>
              <div title={h.label} onMouseEnter={() => onHotelHover?.(h.id)} onMouseLeave={() => onHotelHover?.(null)}
                className={`flex cursor-pointer flex-col items-center transition duration-300
                  ${active ? 'scale-125' : activeHotel ? 'opacity-50' : ''}`}>
                <span className={`rounded-full px-2.5 py-1 font-mono text-xs font-semibold whitespace-nowrap shadow-lg transition
                  ${active ? PIN_ACTIVE : h.minor ? PIN_MINOR : PIN}`}>
                  {h.label}
                </span>
                <span className={`h-2 w-px ${active ? 'bg-amber-300' : h.minor ? 'bg-slate-400/50' : 'bg-amber-300/60'}`} />
                <span className={`size-2 rounded-full ${active ? 'bg-amber-300 shadow-[0_0_12px_4px_rgba(252,211,77,0.6)]' : h.minor ? 'bg-slate-400/70' : 'bg-amber-300/80'}`} />
              </div>
            </Marker>
          )
        })}
      </MapGL>
    </div>
    {scene.controls && <MapControls map={ref} bearing={bearing} onUse={holdBriefly} />}
  </>)
}

// A change of planes: two arrows passing each other
function TransferIcon() {
  return (
    <svg aria-hidden viewBox="0 0 16 16" className="size-3" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round">
      <path d="M2.5 5h10m0 0-2.5-2.5M12.5 5 10 7.5M13.5 11h-10m0 0L6 8.5M3.5 11 6 13.5" />
    </svg>
  )
}
const layover = (minutes: number) => {
  const h = Math.floor(minutes / 60), m = minutes % 60
  return h ? `${h}h${m ? ` ${m}m` : ''}` : `${m}m`
}

function Pin({ tone }: { tone: 'origin' | 'destination' | 'choice' }) {
  // By day the destination is a red pin, the usual map color for where you're going
  const color = tone === 'origin' ? 'bg-sky-300' : tone === 'destination' ? 'bg-amber-300 light:bg-[#e11d48]' : 'bg-sky-200/70'
  return (
    <span className="relative flex size-3.5">
      {tone !== 'choice' && <span className={`absolute inline-flex size-full animate-ping rounded-full opacity-60 ${color}`} />}
      <span className={`relative inline-flex size-3.5 rounded-full ring-2 ring-white/80 ${color}`} />
    </span>
  )
}
