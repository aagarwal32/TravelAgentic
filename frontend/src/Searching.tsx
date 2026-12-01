import { motion } from 'motion/react'
import { useEffect, useState } from 'react'

// shortcut: the steps advance on a timer because the backend doesn't report progress yet
// (docs/backend-issues.md #3); switch to its events once it streams them.
const FLY = ['Reading five years of fares', 'Searching live flights', 'Finding hotels near the center', 'Putting your trip together']
const DRIVE = ['Mapping the drive', 'Finding hotels near the center', 'Putting your trip together']

export function Searching({ fly, city }: { fly: boolean; city?: string }) {
  const steps = fly ? FLY : DRIVE
  const [at, setAt] = useState(0)
  useEffect(() => {
    const id = setInterval(() => setAt((n) => Math.min(n + 1, steps.length - 1)), 3200)
    return () => clearInterval(id)
  }, [steps.length])

  return (
    <div className="glass rounded-3xl p-6" role="status" aria-live="polite">
      <p className="text-[10px] font-semibold tracking-[0.25em] text-sky-200/70 uppercase">Working on it</p>
      <h2 className="mt-1 font-display text-3xl text-white">Exploring {city ?? 'your trip'}…</h2>
      <ol className="mt-5 grid gap-3">
        {steps.map((s, i) => (
          <li key={s} className="flex items-center gap-3 text-sm">
            <span className="relative flex size-5 items-center justify-center">
              {i < at && <span className="size-5 rounded-full bg-sky-300 text-center text-[11px] leading-5 font-bold text-slate-950">✓</span>}
              {i === at && <>
                <span className="absolute size-5 animate-ping rounded-full bg-sky-300/50" />
                <span className="size-2.5 rounded-full bg-sky-300" />
              </>}
              {i > at && <span className="size-2 rounded-full bg-white/20" />}
            </span>
            <span className={i <= at ? 'text-white' : 'text-slate-500'}>{s}</span>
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
