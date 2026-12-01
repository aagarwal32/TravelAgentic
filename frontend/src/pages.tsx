import { motion } from 'motion/react'
import { useEffect, useState, type ReactNode } from 'react'
import { listTrips } from './api.ts'
import type { User } from './auth.ts'

const page = { initial: { opacity: 0, y: 16 }, animate: { opacity: 1, y: 0 }, exit: { opacity: 0, y: -12 }, transition: { duration: 0.35 } }

function Shell({ children }: { children: ReactNode }) {
  return <motion.main {...page} className="relative z-10 flex min-h-dvh items-center justify-center px-4 pt-24 pb-12">{children}</motion.main>
}

// Placeholder until Explore is built: it stays on this page
export function Explore() {
  return (
    <Shell>
      <div className="glass grid w-full max-w-lg gap-3 rounded-[28px] p-8 text-center">
        <p className="text-[11px] font-semibold tracking-[0.3em] text-emerald-200/80 uppercase">Coming soon</p>
        <h1 className="text-4xl font-semibold tracking-tight text-white">Explore</h1>
        <p className="text-slate-300">Browse destinations and ideas for your next trip. This page is on its way.</p>
      </div>
    </Shell>
  )
}

// The signed-in user's details; more can be added here later
export function Account({ user, onSignOut }: { user: User; onSignOut: () => void }) {
  const [trips, setTrips] = useState<number | null>(null)
  useEffect(() => {
    let live = true
    listTrips().then((list) => { if (live) setTrips(list.length) }, () => {})
    return () => { live = false }
  }, [])
  const name = [user.first_name, user.last_name].filter(Boolean).join(' ')
  const rows: [string, string][] = [
    ['Name', name || '—'], ['Username', user.username], ['Email', user.email],
    ['Saved trips', trips == null ? '…' : String(trips)],
  ]
  return (
    <Shell>
      <div className="glass grid w-full max-w-lg gap-6 rounded-[28px] p-8">
        <div className="flex items-center gap-4">
          <span aria-hidden className="grid size-14 place-items-center rounded-full bg-emerald-400 text-xl font-semibold text-slate-950 uppercase">
            {(user.first_name || user.username)[0]}
          </span>
          <div className="min-w-0">
            <p className="text-[11px] font-semibold tracking-[0.3em] text-emerald-200/80 uppercase">Account</p>
            <h1 className="truncate text-3xl font-semibold tracking-tight text-white">{name || user.username}</h1>
          </div>
        </div>
        <dl className="grid divide-y divide-white/10 rounded-2xl border border-white/10 bg-white/5">
          {rows.map(([label, value]) => (
            <div key={label} className="flex items-center justify-between gap-4 px-4 py-3 text-sm">
              <dt className="text-slate-400">{label}</dt>
              <dd className="truncate text-right text-slate-100 tabular-nums">{value}</dd>
            </div>
          ))}
        </dl>
        <button type="button" onClick={onSignOut}
          className="justify-self-start rounded-full border border-white/15 px-5 py-2 text-sm text-slate-200 transition hover:border-rose-300/50 hover:text-white">
          Sign out
        </button>
      </div>
    </Shell>
  )
}
