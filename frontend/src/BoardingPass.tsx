import { AnimatePresence, motion } from 'motion/react'
import type { ReactNode } from 'react'
import { dayRange, day, money } from './format.ts'
import type { EditField } from './editTrip.ts'
import type { FlightOffer, Place } from './types.ts'

// The trip so far, as a boarding pass that fills in while the agent learns each detail.
// `flight` is the recommended offer, once results are in.
// With onEdit set, each field is a button that opens its editor; the plane/car toggles the mode.
export function BoardingPass({ c, flight, onEdit }: {
  c: Record<string, unknown>; flight?: FlightOffer; onEdit?: (field: EditField | 'mode') => void
}) {
  const from = c.origin_place as Place | undefined, to = c.destination_place as Place | undefined
  const fly = c.mode !== 'drive'
  const drive = c.mode === 'drive'
  // Real airports once a flight is found; before that a city code ("CHI"), since a
  // place's airport list is closest-first (Seattle's first is Boeing Field, not SEA).
  const code = (p: Place | undefined, airport?: string) =>
    airport ?? (p ? p.city.replace(/[^A-Za-z]/g, '').slice(0, 3).toUpperCase() : '···')
  const city = (p: Place | undefined, typed: unknown) => (p ? [p.city, p.state].filter(Boolean).join(', ') : typeof typed === 'string' ? typed : 'Somewhere')

  const depart = c.depart_date ? day(c.depart_date as string)
    : c.flexible_start ? dayRange(c.flexible_start as string, c.flexible_end as string) : null
  const nights = c.trip_nights ? `${c.trip_nights} night${c.trip_nights === 1 ? '' : 's'}` : null
  const oneWay = c.trip_type === 'one_way' && !drive
  // A drive shows its stay (nights): it's never asked one-way or round trip
  const byNights = oneWay || (drive && !!nights)
  const back = byNights ? nights : c.return_date ? day(c.return_date as string) : nights
  // "One-way" goes in the corner ("Flight · One-way"): beside "Stay" it wrapped the narrow column
  const stayLabel = byNights || (drive && !c.return_date) ? 'Stay' : 'Return'

  const edit = (field: EditField | 'mode') => (onEdit ? () => onEdit(field) : undefined)

  return (
    <div className="glass relative overflow-hidden rounded-3xl">
      <div className="flex items-center justify-between px-5 pt-4 text-[10px] font-semibold tracking-[0.25em] text-sky-200/70 uppercase">
        <span>Boarding pass</span>
        <span>{c.mode ? (fly ? (oneWay ? 'Flight · One-way' : 'Flight') : 'Road trip') : 'Planning'}</span>
      </div>
      <div className="grid grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] items-center gap-3 px-3 pt-1 pb-2">
        <Editable label="origin" onClick={edit('origin')}>
          <Field k={code(from, flight?.outbound.origin)} sub={city(from, c.origin)} />
        </Editable>
        <Editable label={`mode (switch to ${fly ? 'driving' : 'flying'})`} onClick={c.mode ? edit('mode') : undefined}>
          <div className="flex items-center gap-1 text-sky-300">
            <span className="h-px w-5 bg-gradient-to-r from-transparent to-sky-300" />
            <span aria-hidden className="text-lg">{fly ? '✈' : '➜'}</span>
            <span className="h-px w-5 bg-gradient-to-l from-transparent to-sky-300" />
          </div>
        </Editable>
        <Editable label="destination" onClick={edit('destination')} right>
          <Field k={code(to, flight?.outbound.destination)} sub={city(to, c.destination)} right />
        </Editable>
      </div>
      {/* perforation */}
      <div className="mx-4 border-t border-dashed border-white/15" />
      <div className="grid grid-cols-4 gap-1 px-3 py-2">
        <Editable label="departure" onClick={edit('depart_date')}><Stat label="Depart" value={depart} /></Editable>
        <Editable label={stayLabel === 'Return' ? 'return' : 'stay length'} onClick={edit('return')}>
          <Stat label={stayLabel} value={back} />
        </Editable>
        <Editable label="travelers" onClick={edit('travelers')}><Stat label="Travelers" value={c.travelers ? String(c.travelers) : null} /></Editable>
        <Editable label="budget" onClick={edit('budget')}><Stat label="Budget" value={c.budget ? money(c.budget as number) : null} /></Editable>
      </div>
    </div>
  )
}

function Editable({ label, onClick, right, children }: { label: string; onClick?: () => void; right?: boolean; children: ReactNode }) {
  if (!onClick) return <div className="min-w-0 p-2">{children}</div>
  return (
    <button type="button" onClick={onClick} aria-label={`Edit ${label}`}
      className={`group relative min-w-0 rounded-2xl p-2 text-left transition hover:bg-white/[0.07] focus-visible:bg-white/[0.07]
        focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300/50 ${right ? 'text-right' : ''}`}>
      {children}
      <span aria-hidden className={`absolute top-1.5 text-[11px] text-sky-200 opacity-0 transition group-hover:opacity-100 group-focus-visible:opacity-100
        ${right ? 'left-2' : 'right-2'}`}>✎</span>
    </button>
  )
}

function Field({ k, sub, right }: { k: string; sub: string; right?: boolean }) {
  return (
    <div className="min-w-0">
      <AnimatePresence mode="popLayout" initial={false}>
        <motion.div key={k} className={`font-mono text-4xl font-bold tracking-tight text-white ${right ? 'text-right' : ''}`}
          initial={{ opacity: 0, y: 12 }} animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -12 }} transition={{ duration: 0.45 }}>{k}</motion.div>
      </AnimatePresence>
      <div className={`truncate text-xs text-slate-300/80 ${right ? 'text-right' : ''}`}>{sub}</div>
    </div>
  )
}

function Stat({ label, value }: { label: string; value: string | null }) {
  return (
    <div className="min-w-0">
      <div className="text-[10px] font-semibold tracking-[0.2em] text-slate-400 uppercase">{label}</div>
      <AnimatePresence mode="popLayout" initial={false}>
        <motion.div key={value ?? '-'} className={`truncate text-sm font-medium ${value ? 'text-white' : 'text-slate-500'}`}
          initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }} transition={{ duration: 0.35 }}>
          {value ?? '—'}
        </motion.div>
      </AnimatePresence>
    </div>
  )
}
