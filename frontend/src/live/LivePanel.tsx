import { AnimatePresence, motion } from 'motion/react'
import { AirlineLogo } from '../AirlineLogo.tsx'
import { useElement, useFollowBottom } from '../follow.ts'
import type { Playback } from './usePlayback.ts'

const STEPS = [
  { node: 'flight_trends', label: 'Weighing airports and past fares', fly: true },
  { node: 'flight_search', label: 'Searching live flights', fly: true },
  { node: 'hotel_search', label: 'Finding a place to stay', fly: false },
]

// What the agent is doing, as it plays on the map: its steps, one status line for what it's
// looking at right now (the map shows the details), and its main points as it decides.
export function LivePanel({ playback, fly, city }: { playback: Playback; fly: boolean; city?: string }) {
  const { state, finished, waiting, speed } = playback
  const steps = STEPS.filter((s) => fly || !s.fly)
  const at = steps.findIndex((s) => s.node === state.node)
  // The comments box follows the newest comment (and the "Still working" line)
  const [log, setLog] = useElement<HTMLDivElement>(), [lines, setLines] = useElement<HTMLOListElement>()
  useFollowBottom(log, lines, true)

  return (
    <div className="glass grid gap-4 rounded-3xl p-6" role="status" aria-live="polite">
      <div>
        <p className="text-[10px] font-semibold tracking-[0.25em] text-sky-200/70 uppercase">Working on it</p>
        <h2 className="mt-1 text-2xl font-semibold tracking-tight text-white">Exploring {city ?? 'your trip'}…</h2>
      </div>
      <ol className="grid gap-2">
        {steps.map((s, i) => {
          const done = finished || (at >= 0 && i < at), now = !finished && i === at
          return (
            <li key={s.node} className="flex items-center gap-3 text-sm">
              <span className="relative flex size-5 items-center justify-center">
                {done && <span className="size-5 rounded-full bg-sky-300 text-center text-[11px] leading-5 font-bold text-slate-950">✓</span>}
                {now && <><span className="absolute size-5 animate-ping rounded-full bg-sky-300/50" /><span className="size-2.5 rounded-full bg-sky-300" /></>}
                {!done && !now && <span className="size-2 rounded-full bg-white/20" />}
              </span>
              <span className={done || now ? 'text-white' : 'text-slate-500'}>{s.label}</span>
            </li>
          )
        })}
      </ol>
      <AnimatePresence mode="popLayout" initial={false}>
        {state.status && (
          <motion.p key={state.status} initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }}
            transition={{ duration: 0.3 }} className="min-h-10 rounded-2xl bg-white/5 px-4 py-2.5 text-sm text-slate-200">
            {state.status}
          </motion.p>
        )}
      </AnimatePresence>
      {/* While flights are searched: the airlines found so far, like a list of sources */}
      {state.node === 'flight_search' && state.airlines.length > 0 && (
        <div className="grid gap-2">
          <p className="text-[10px] font-semibold tracking-[0.25em] text-slate-400 uppercase">Airlines found</p>
          <ul aria-label="Airlines found" className="flex flex-wrap gap-1.5">
            <AnimatePresence initial={false}>
              {state.airlines.map((a) => (
                <motion.li key={a.name} layout initial={{ opacity: 0, scale: 0.6 }} animate={{ opacity: 1, scale: 1 }}
                  transition={{ duration: 0.3 }} className="flex items-center gap-1.5 rounded-full bg-white/5 py-0.5 pr-2.5 pl-0.5 text-xs text-slate-200">
                  <AirlineLogo name={a.name} url={a.logo} size="size-6" />
                  {a.name}
                </motion.li>
              ))}
            </AnimatePresence>
          </ul>
        </div>
      )}
      {(state.comments.length > 0 || waiting) && (
        <div className="grid gap-2 border-t border-white/10 pt-4">
          <p className="text-[10px] font-semibold tracking-[0.25em] text-slate-400 uppercase">What I decided</p>
          <div ref={setLog} className="max-h-56 overflow-y-auto [scrollbar-width:thin]">
          <ol ref={setLines} className="grid gap-2 text-sm">
            <AnimatePresence initial={false}>
              {state.comments.map((c, i) => (
                <motion.li key={c.id} layout initial={{ opacity: 0, y: 8 }}
                  animate={{ opacity: i === state.comments.length - 1 ? 1 : 0.7, y: 0 }} transition={{ duration: 0.35 }}
                  className="flex gap-2 font-medium text-sky-100">
                  <span aria-hidden className="w-3 shrink-0 text-center">✦</span>
                  <span>{c.text}</span>
                </motion.li>
              ))}
            </AnimatePresence>
            {waiting && <li className="flex gap-2 text-slate-500"><span className="w-3 animate-pulse text-center">…</span>Still working</li>}
          </ol>
          </div>
        </div>
      )}
      <div className="flex items-center gap-2">
        <button type="button" onClick={playback.toggleSpeed}
          className="rounded-full border border-white/15 px-3 py-1.5 text-xs text-slate-200 transition hover:bg-white/10">
          {speed === 1 ? '2× speed' : 'Normal speed'}
        </button>
      </div>
    </div>
  )
}
