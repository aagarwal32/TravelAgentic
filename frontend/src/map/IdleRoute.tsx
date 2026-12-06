import { motion } from 'motion/react'
import { useEffect, useMemo, useState } from 'react'
import { Layer, Marker, Source } from 'react-map-gl/mapbox'
import { greatCircle, prefersReducedMotion, type LngLat } from './geo.ts'
import { IDLE_TIMING, idleTimeline, type IdleRoute as Route } from './idleRoutes.ts'
import type { Preset } from './theme.ts'

// The idle globe's quiet hint of how the agent works, in step with the example trip typed in
// the query box: a circle pulses at the start, a thin line draws to the destination (pausing
// at a connection, where another circle pulses), a last circle pulses there, and the line
// fades out with the text. Dashed for a drive. No labels, no camera moves; nothing with
// reduced motion. Timing: idleTimeline.
const COLOR = { night: '#7dd3fc', day: '#2563eb' } satisfies Record<Preset, string>

export function IdleRoute({ route, preset }: { route: Route & { fading: boolean }; preset: Preset }) {
  const [still] = useState(prefersReducedMotion)
  const legs = useMemo(() => route.points.slice(1).map((to, k) => greatCircle(route.points[k], to, 64)), [route.points])
  const [elapsed, setElapsed] = useState(0)
  const { drawn, pulses, end } = idleTimeline(route, elapsed)
  // One clock from mount (each example mounts its own: keyed by its text), stopped at the end
  useEffect(() => {
    if (still) return
    const start = performance.now()
    let id = requestAnimationFrame(function tick(now) {
      setElapsed(now - start)
      if (now - start < end) id = requestAnimationFrame(tick)
    })
    return () => cancelAnimationFrame(id)
  }, [still, end])
  if (still) return null

  const shown: LngLat[] = legs.flatMap((leg, k) =>
    drawn[k] > 0 ? leg.slice(k ? 1 : 0, Math.max(2, Math.ceil(drawn[k] * leg.length))) : [])

  return <>
    {shown.length > 1 && (
      <Source id="idle-route" type="geojson" data={{ type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: shown } }}>
        <Layer id="idle-route-line" type="line" slot="top" layout={{ 'line-cap': 'round', 'line-join': 'round' }}
          paint={{ 'line-color': COLOR[preset], 'line-width': 1.75, 'line-opacity': route.fading ? 0 : 0.35,
            'line-opacity-transition': { duration: 450, delay: 0 }, 'line-emissive-strength': 1,
            ...(route.drive ? { 'line-dasharray': [2, 2] } : {}) }} />
      </Source>
    )}
    {pulses.map(([point, ms], k) => elapsed >= ms && (
      <Marker key={k} longitude={route.points[point][0]} latitude={route.points[point][1]}>
        <motion.span aria-hidden className="block size-3 rounded-full" style={{ boxShadow: `0 0 0 2px ${COLOR[preset]}` }}
          initial={{ scale: 0.4, opacity: 0.5 }} animate={{ scale: 2.6, opacity: 0 }}
          transition={{ duration: IDLE_TIMING.pulse / 1000, ease: 'easeOut' }} />
      </Marker>
    ))}
  </>
}
