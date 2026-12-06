import type { RefObject } from 'react'
import type { MapRef } from 'react-map-gl/mapbox'
import { prefersReducedMotion } from './geo.ts'

// Map buttons in the bottom-right corner, for anyone who doesn't use the keyboard shortcuts or
// a trackpad: zoom in and out, then a compass pad that turns the camera to face north, east,
// south or west. The middle shows which way the map faces (its needle turns with the map) and
// clicking it faces north again. onUse pauses the idle globe's drift so it doesn't undo a turn.
const DIRECTIONS = [
  { label: 'north', short: 'N', bearing: 0, cell: 'col-start-2 row-start-1' },
  { label: 'west', short: 'W', bearing: 270, cell: 'col-start-1 row-start-2' },
  { label: 'east', short: 'E', bearing: 90, cell: 'col-start-3 row-start-2' },
  { label: 'south', short: 'S', bearing: 180, cell: 'col-start-2 row-start-3' },
] as const

const shell = 'bg-slate-950/45 ring-1 ring-white/10 backdrop-blur-sm light:bg-paper/80 light:ring-ink/10'
const button = `grid place-items-center text-slate-200 transition hover:bg-white/10 hover:text-white
  focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300/60 light:hover:bg-ink/5`

export function MapControls({ map, bearing, onUse }: { map: RefObject<MapRef | null>; bearing: number; onUse: () => void }) {
  const duration = () => (prefersReducedMotion() ? 0 : 500)
  const zoom = (by: 1 | -1) => {
    onUse()
    const m = map.current
    if (m) m.easeTo({ zoom: m.getZoom() + by, duration: duration() })
  }
  const face = (to: number) => { onUse(); map.current?.easeTo({ bearing: to, duration: duration() }) }
  // Which way the map faces, as a compass word, for the middle button's label
  const facing = ['north', 'northeast', 'east', 'southeast', 'south', 'southwest', 'west', 'northwest'][
    Math.round((((bearing % 360) + 360) % 360) / 45) % 8]

  return (
    <div role="group" aria-label="Map controls" className="fixed right-6 bottom-6 z-20 hidden flex-col items-center gap-2 lg:flex">
      <div className={`${shell} flex flex-col overflow-hidden rounded-2xl`}>
        <button type="button" onClick={() => zoom(1)} aria-label="Zoom in" title="Zoom in" className={`${button} size-9`}>
          <svg aria-hidden viewBox="0 0 20 20" className="size-4" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M10 4.5v11M4.5 10h11" /></svg>
        </button>
        <span aria-hidden className="mx-2 h-px bg-white/10 light:bg-ink/10" />
        <button type="button" onClick={() => zoom(-1)} aria-label="Zoom out" title="Zoom out" className={`${button} size-9`}>
          <svg aria-hidden viewBox="0 0 20 20" className="size-4" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M4.5 10h11" /></svg>
        </button>
      </div>
      <div className={`${shell} grid grid-cols-3 grid-rows-3 rounded-full p-0.5`}>
        {DIRECTIONS.map((d) => (
          <button key={d.label} type="button" onClick={() => face(d.bearing)} aria-label={`Face ${d.label}`} title={`Face ${d.label}`}
            className={`${button} ${d.cell} size-7 rounded-full text-[10px] font-semibold tracking-wide`}>
            {d.short}
          </button>
        ))}
        <button type="button" onClick={() => face(0)} aria-label={`Facing ${facing}. Face north`} title="Face north"
          className={`${button} col-start-2 row-start-2 size-7 rounded-full`}>
          {/* The needle points to north on the map: red half north, light half south */}
          <svg aria-hidden viewBox="0 0 20 20" className="size-5" style={{ transform: `rotate(${-bearing}deg)` }}>
            <path d="M10 2.5 13 10H7Z" className="fill-rose-400" />
            <path d="M10 17.5 7 10h6Z" className="fill-slate-300 light:fill-slate-500" />
          </svg>
        </button>
      </div>
    </div>
  )
}
