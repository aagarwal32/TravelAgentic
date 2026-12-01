import 'mapbox-gl/dist/mapbox-gl.css'
import { useEffect, useMemo, useRef, useState } from 'react'
import MapGL, { Layer, Marker, Source, type MapRef } from 'react-map-gl/mapbox'
import { greatCircle, MAPBOX_TOKEN, prefersReducedMotion, type LngLat } from './geo.ts'

export type Scene = {
  phase: 'idle' | 'intake' | 'searching' | 'results'
  origin?: LngLat
  destination?: LngLat
  choices?: { label: string; coords: LngLat }[]
  highlight?: string | null // label of the hovered choice
  panelWidth: number // width of the left panel, kept clear of the camera's focus
  onChoose?: (label: string) => void // a choice pin was clicked
  hotels?: { id: string; label: string; coords: LngLat }[] // result hotels with a known position
  hotelFocus?: boolean // the hotel list is in view: fly in close to the hotels
  activeHotel?: string | null // hovered hotel, highlighted on the map
  onHotelHover?: (id: string | null) => void
  onHotelClick?: (id: string) => void
  // The drive between an airport and the city (or its hotels), drawn dashed
  groundLegs?: { from: LngLat; to: LngLat; label: string; arrive: boolean }[]
}

const FOG = {
  color: 'rgb(12, 14, 34)', 'high-color': 'rgb(38, 64, 160)', 'horizon-blend': 0.04,
  'space-color': 'rgb(3, 4, 12)', 'star-intensity': 0.75,
}

// Runs fn(dt) every frame while active; used for the idle spin and the search orbit.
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

export function TripMap({ scene }: { scene: Scene }) {
  const ref = useRef<MapRef>(null)
  const [loaded, setLoaded] = useState(false)
  const [held, setHeld] = useState(false) // the user is dragging: pause automatic motion
  const [drawn, setDrawn] = useState(0)

  const { phase, origin, destination, choices, highlight, panelWidth, onChoose,
    hotels, hotelFocus, activeHotel, onHotelHover, onHotelClick, groundLegs } = scene
  const arc = useMemo(() => (origin && destination ? greatCircle(origin, destination) : null), [origin, destination])
  const padding = useMemo(() => {
    const side = window.innerWidth >= 1024 ? panelWidth + 64 : 40
    return { left: side, right: 64, top: 96, bottom: window.innerWidth >= 1024 ? 96 : window.innerHeight * 0.64 }
  }, [panelWidth])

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

  // Camera: one move per scene change
  useEffect(() => {
    const map = ref.current
    if (!map || !loaded) return
    const duration = prefersReducedMotion() ? 0 : 2600
    const fit = (points: LngLat[], pitch: number, maxZoom: number) => {
      const lngs = points.map((p) => p[0]), lats = points.map((p) => p[1])
      map.fitBounds([[Math.min(...lngs), Math.min(...lats)], [Math.max(...lngs), Math.max(...lats)]],
        { padding, pitch, maxZoom, duration, essential: true })
    }
    // Idle: lift the globe above the hero text
    if (phase === 'idle') map.flyTo({ center: [-96, 28], zoom: 1.7, pitch: 0, bearing: 0,
      padding: { top: 0, left: 0, right: 0, bottom: window.innerHeight * 0.4 }, duration, essential: true })
    else if (phase === 'searching' && destination)
      map.flyTo({ center: destination, zoom: 13.2, pitch: 62, bearing: -20, padding, duration: duration * 1.4, essential: true })
    else if (choices?.length) fit(choices.map((c) => c.coords), 20, 6)
    else if (phase === 'results' && hotelFocus && hotels?.length) {
      // Close-up of the hotels in 3D; one hotel alone gets a little city around it. When
      // the flight lands away from them (FLL for Miami), the airport joins the frame so
      // the drive from landing to the hotels is visible.
      const airport = groundLegs?.find((g) => g.arrive)?.from
      const points = [...hotels.map((h) => h.coords), ...(airport ? [airport] : [])]
      const lngs = points.map((p) => p[0]), lats = points.map((p) => p[1])
      map.fitBounds([[Math.min(...lngs) - 0.004, Math.min(...lats) - 0.004], [Math.max(...lngs) + 0.004, Math.max(...lats) + 0.004]],
        { padding, pitch: 58, bearing: -18, maxZoom: 15.5, duration, essential: true })
    }
    else if (origin && destination)
      // Results also frame the drives at each end, so landing and the hotels show together
      fit([origin, destination, ...(phase === 'results' ? groundLegs ?? [] : []).flatMap((g) => [g.from, g.to])],
        phase === 'results' ? 45 : 30, 8)
    else if (origin || destination) map.flyTo({ center: (origin ?? destination)!, zoom: 4.2, pitch: 25, padding, duration, essential: true })
  }, [loaded, phase, origin, destination, choices, padding, hotelFocus, hotels, groundLegs])

  // Idle: the globe turns slowly. Searching: orbit the destination city.
  useFrames(loaded && !held && phase === 'idle', (dt) => {
    const map = ref.current?.getMap()
    if (!map || map.isEasing()) return
    const c = map.getCenter()
    map.setCenter([c.lng + dt * 0.004, c.lat])
  })
  useFrames(loaded && !held && phase === 'searching', (dt) => {
    const map = ref.current?.getMap()
    if (map && !map.isEasing()) map.setBearing(map.getBearing() + dt * 0.008)
  })

  if (!MAPBOX_TOKEN) {
    // No token: keep the night-sky look without a map
    return <div aria-hidden className="fixed inset-0 bg-[radial-gradient(ellipse_at_50%_120%,#1e2a78_0%,#070818_55%,#03040c_100%)]" />
  }

  const shown = !arc ? 0 : prefersReducedMotion() ? arc.length : drawn
  const line = arc && shown > 1 ? { type: 'Feature' as const, properties: {},
    geometry: { type: 'LineString' as const, coordinates: arc.slice(0, shown) } } : null

  return (
    <div className={`fixed inset-0 transition-opacity duration-1000 ${loaded ? 'opacity-100' : 'opacity-0'}`}>
      <MapGL
        ref={ref}
        mapboxAccessToken={MAPBOX_TOKEN}
        mapStyle="mapbox://styles/mapbox/standard"
        projection="globe"
        fog={FOG}
        initialViewState={{ longitude: -96, latitude: 28, zoom: 1.7, padding: { top: 0, left: 0, right: 0, bottom: window.innerHeight * 0.4 } }}
        style={{ width: '100%', height: '100%' }}
        attributionControl={false}
        // Night preset from the first frame (no daylight flash); shown once the style is in
        config={{ basemap: { lightPreset: 'night', showPointOfInterestLabels: false, showPlaceLabels: false } }}
        onStyleData={() => setLoaded(true)}
        onDragStart={() => setHeld(true)}
        onDragEnd={() => setTimeout(() => setHeld(false), 2500)}
      >
        {line && (
          <Source id="route" type="geojson" data={line}>
            <Layer id="route-glow" type="line" slot="top"
              paint={{ 'line-color': '#38bdf8', 'line-width': 18, 'line-blur': 14, 'line-opacity': 0.7, 'line-emissive-strength': 1 }}
              layout={{ 'line-cap': 'round', 'line-join': 'round' }} />
            <Layer id="route-mid" type="line" slot="top"
              paint={{ 'line-color': '#7dd3fc', 'line-width': 4.5, 'line-blur': 1.5, 'line-opacity': 0.9, 'line-emissive-strength': 1 }}
              layout={{ 'line-cap': 'round', 'line-join': 'round' }} />
            <Layer id="route-core" type="line" slot="top"
              paint={{ 'line-color': '#f0f9ff', 'line-width': 1.6, 'line-emissive-strength': 1 }}
              layout={{ 'line-cap': 'round', 'line-join': 'round' }} />
          </Source>
        )}
        {phase === 'results' && !!groundLegs?.length && (
          <Source id="ground" type="geojson" data={{ type: 'FeatureCollection', features: groundLegs.map((g) => ({
            type: 'Feature' as const, properties: {}, geometry: { type: 'LineString' as const, coordinates: [g.from, g.to] } })) }}>
            <Layer id="ground-line" type="line" slot="top"
              paint={{ 'line-color': '#fcd34d', 'line-width': 2.5, 'line-dasharray': [1.5, 1.5], 'line-opacity': 0.9, 'line-emissive-strength': 1 }}
              layout={{ 'line-cap': 'round' }} />
          </Source>
        )}
        {/* Drive labels only in the hotel close-up: at country zoom they crowd the pins */}
        {phase === 'results' && hotelFocus && groundLegs?.filter((g) => g.arrive).map((g) => (
          <Marker key={g.label + g.from.join()} longitude={(g.from[0] + g.to[0]) / 2} latitude={(g.from[1] + g.to[1]) / 2}>
            <span className="rounded-full bg-slate-950/80 px-2.5 py-1 text-[11px] font-medium whitespace-nowrap text-amber-200 ring-1 ring-amber-300/40 backdrop-blur">
              {g.label}
            </span>
          </Marker>
        ))}
        {origin && <Marker longitude={origin[0]} latitude={origin[1]}><Pin tone="origin" /></Marker>}
        {destination && <Marker longitude={destination[0]} latitude={destination[1]}><Pin tone="destination" /></Marker>}
        {choices?.map((c) => (
          <Marker key={c.label} longitude={c.coords[0]} latitude={c.coords[1]} anchor="bottom"
            onClick={(e) => { e.originalEvent.stopPropagation(); onChoose?.(c.label) }}>
            <div title={`Choose ${c.label}`}
              className={`flex cursor-pointer flex-col items-center transition-transform duration-300 hover:scale-125 ${highlight === c.label ? 'scale-125' : ''}`}>
              <span className={`mb-1 rounded-full px-2 py-0.5 text-[11px] font-medium whitespace-nowrap backdrop-blur
                ${highlight === c.label ? 'bg-sky-300 text-slate-950' : 'bg-slate-950/70 text-sky-100'}`}>{c.label}</span>
              <Pin tone={highlight === c.label ? 'destination' : 'choice'} />
            </div>
          </Marker>
        ))}
        {phase === 'results' && hotels?.map((h, i) => {
          const active = activeHotel === h.id
          return (
            // Hotels come cheapest first: when pins overlap, the cheaper one stays on top
            <Marker key={h.id} longitude={h.coords[0]} latitude={h.coords[1]} anchor="bottom"
              style={{ zIndex: active ? hotels.length + 1 : hotels.length - i }}
              onClick={(e) => { e.originalEvent.stopPropagation(); onHotelClick?.(h.id) }}>
              <div title={h.label} onMouseEnter={() => onHotelHover?.(h.id)} onMouseLeave={() => onHotelHover?.(null)}
                className={`flex cursor-pointer flex-col items-center transition duration-300
                  ${active ? 'scale-125' : activeHotel ? 'opacity-50' : ''}`}>
                <span className={`rounded-full px-2.5 py-1 font-mono text-xs font-semibold whitespace-nowrap shadow-lg transition
                  ${active ? 'bg-amber-300 text-slate-950 shadow-amber-300/50' : 'bg-slate-950/80 text-amber-200 ring-1 ring-amber-300/40 backdrop-blur'}`}>
                  {h.label}
                </span>
                <span className={`h-2 w-px ${active ? 'bg-amber-300' : 'bg-amber-300/60'}`} />
                <span className={`size-2 rounded-full ${active ? 'bg-amber-300 shadow-[0_0_12px_4px_rgba(252,211,77,0.6)]' : 'bg-amber-300/80'}`} />
              </div>
            </Marker>
          )
        })}
      </MapGL>
    </div>
  )
}

function Pin({ tone }: { tone: 'origin' | 'destination' | 'choice' }) {
  const color = tone === 'origin' ? 'bg-sky-300' : tone === 'destination' ? 'bg-amber-300' : 'bg-sky-200/70'
  return (
    <span className="relative flex size-3.5">
      {tone !== 'choice' && <span className={`absolute inline-flex size-full animate-ping rounded-full opacity-60 ${color}`} />}
      <span className={`relative inline-flex size-3.5 rounded-full ring-2 ring-white/80 ${color}`} />
    </span>
  )
}
