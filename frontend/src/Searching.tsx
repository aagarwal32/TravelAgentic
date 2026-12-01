import { motion } from 'motion/react'

// Each line ticks off when its agent step finishes (streamed by the backend).
const FLY = [
  { node: 'flight_trends', label: 'Reading five years of fares' },
  { node: 'flight_search', label: 'Searching live flights' },
  { node: 'hotel_search', label: 'Finding hotels near the center' },
  { node: 'planning', label: 'Putting your trip together' },
]
const DRIVE = [
  { node: 'extract', label: 'Mapping the drive' },
  { node: 'hotel_search', label: 'Finding hotels near the center' },
  { node: 'planning', label: 'Putting your trip together' },
]

export function Searching({ fly, city, done }: { fly: boolean; city?: string; done: string[] }) {
  const steps = fly ? FLY : DRIVE
  const at = steps.findIndex((s) => !done.includes(s.node))
  const current = at === -1 ? steps.length - 1 : at

  return (
    <div className="glass rounded-3xl p-6" role="status" aria-live="polite">
      <p className="text-[10px] font-semibold tracking-[0.25em] text-sky-200/70 uppercase">Working on it</p>
      <h2 className="mt-1 text-2xl font-semibold tracking-tight text-white">Exploring {city ?? 'your trip'}…</h2>
      <ol className="mt-5 grid gap-3">
        {steps.map((s, i) => (
          <li key={s.node} className="flex items-center gap-3 text-sm">
            <span className="relative flex size-5 items-center justify-center">
              {i < current && <span className="size-5 rounded-full bg-sky-300 text-center text-[11px] leading-5 font-bold text-slate-950">✓</span>}
              {i === current && <>
                <span className="absolute size-5 animate-ping rounded-full bg-sky-300/50" />
                <span className="size-2.5 rounded-full bg-sky-300" />
              </>}
              {i > current && <span className="size-2 rounded-full bg-white/20" />}
            </span>
            <span className={i <= current ? 'text-white' : 'text-slate-500'}>{s.label}</span>
          </li>
        ))}
      </ol>
      <div className="mt-6 h-1 overflow-hidden rounded-full bg-white/10">
        <motion.div className="h-full w-1/3 rounded-full bg-gradient-to-r from-transparent via-sky-300 to-transparent"
          animate={{ x: ['-100%', '300%'] }} transition={{ duration: 1.6, repeat: Infinity, ease: 'easeInOut' }} />
      </div>
    </div>
  )
}
