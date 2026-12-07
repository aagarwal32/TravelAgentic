import { useState } from 'react'
import type { User } from './auth.ts'
import type { Page } from './router.ts'
import { Logo } from './Logo.tsx'

// The floating navigation bar: the logo and pages on the left, the account on the right
export function Nav({ page, go, user, onHome }: {
  page: Page; go: (page: Page) => void; user: User | null | undefined
  onHome?: () => void // the logo also starts over, like the sidebar's + New
}) {
  // Account toggles: clicking it while open goes back to the page it was opened from
  const [from, setFrom] = useState<Page>('agent')
  if (page !== 'account' && page !== 'login' && page !== from) setFrom(page)
  const tab = (target: Page, label: string) => (
    <button type="button" onClick={() => go(target)} aria-current={page === target ? 'page' : undefined}
      className="rounded-full px-3.5 py-1.5 text-sm font-medium text-slate-300 transition hover:bg-white/10 hover:text-white
        aria-[current=page]:bg-white/12 aria-[current=page]:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300/50">
      {label}
    </button>
  )
  return (
    <nav aria-label="Main" className="glass fixed inset-x-3 top-3 z-30 mx-auto flex max-w-5xl items-center justify-between gap-2 rounded-full py-2 pr-2 pl-3 sm:top-4">
      <div className="flex min-w-0 items-center gap-1 sm:gap-3">
        <button type="button" onClick={() => { go('agent'); onHome?.() }} aria-label="TravelAgentic home"
          className="flex shrink-0 items-center gap-2 rounded-full pr-2 text-[15px] font-semibold tracking-tight text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300/50">
          {/* The suitcase in a light green ring (the favicon has no ring) */}
          <span aria-hidden className="grid size-8 place-items-center rounded-full border-[1.5px] border-emerald-300/70">
            <Logo className="size-6 text-emerald-400" />
          </span>
          <span className="hidden sm:inline">TravelAgentic</span>
        </button>
        <div className="flex items-center gap-0.5">
          {tab('agent', 'Agent')}
          {tab('explore', 'Explore')}
        </div>
      </div>
      <div className="flex shrink-0 items-center gap-1.5">
        {user === undefined ? null : user ? (
          <button type="button" onClick={() => go(page === 'account' ? from : 'account')} aria-current={page === 'account' ? 'page' : undefined}
            className="flex items-center gap-2 rounded-full border border-white/15 py-1 pr-3.5 pl-1 text-sm font-medium text-slate-100 transition
              hover:border-white/30 hover:bg-white/10 aria-[current=page]:bg-white/12">
            <span aria-hidden className="grid size-7 place-items-center rounded-full bg-white/15 text-xs font-semibold uppercase">
              {(user.first_name || user.username)[0]}
            </span>
            Account
          </button>
        ) : (
          <button type="button" onClick={() => go('login')}
            className="rounded-full bg-emerald-400 px-4 py-1.5 text-sm font-semibold text-slate-950 transition hover:bg-emerald-300
              focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-emerald-300/40">
            Login
          </button>
        )}
      </div>
    </nav>
  )
}
