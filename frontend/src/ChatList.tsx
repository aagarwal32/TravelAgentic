import { useMemo, useState } from 'react'
import type { TripSummary } from './api.ts'

type Filter = 'all' | 'planned' | 'chatting'
const FILTERS: { value: Filter; label: string }[] = [
  { value: 'all', label: 'All' }, { value: 'planned', label: 'Planned' }, { value: 'chatting', label: 'Chatting' },
]
const STATUS: Record<TripSummary['status'], { label: string; className: string }> = {
  chatting: { label: 'Chatting', className: 'bg-white/10 text-slate-300' },
  asking: { label: 'Needs answers', className: 'bg-amber-300/15 text-amber-200' },
  planning: { label: 'Planning', className: 'bg-sky-300/15 text-sky-200' },
  stopped: { label: 'Stopped', className: 'bg-white/10 text-slate-400' },
  done: { label: 'Planned', className: 'bg-emerald-400/15 text-emerald-200' },
}

// "just now", "5 min ago", "3 h ago", "Mon", "Nov 28"
function when(iso: string | null): string {
  if (!iso) return ''
  const then = new Date(/[zZ]|[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`), mins = (Date.now() - then.getTime()) / 60000
  if (mins < 1) return 'just now'
  if (mins < 60) return `${Math.floor(mins)} min ago`
  if (mins < 24 * 60) return `${Math.floor(mins / 60)} h ago`
  if (mins < 7 * 24 * 60) return then.toLocaleDateString('en-US', { weekday: 'short' })
  return then.toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
}

// The floating list of chats: search, filter, open, delete, and start a new one
// A sidebar: a rounded panel with a bar down its left side. The same icon collapses the
// chats (here) and opens them again (the round button in App.tsx).
export function SidebarIcon({ className }: { className?: string }) {
  return (
    <svg aria-hidden viewBox="0 0 24 24" className={className} fill="none" stroke="currentColor" strokeWidth="1.8"
      strokeLinecap="round" strokeLinejoin="round">
      <rect x="3.5" y="5" width="17" height="14" rx="3.5" />
      <path d="M8.5 9.5v5" />
    </svg>
  )
}

export function ChatList({ chats, activeId, signedIn, onOpen, onNew, onDelete, onLogin, onClose, onCollapse, bare }: {
  chats: TripSummary[]; activeId: string | null; signedIn: boolean
  onOpen: (id: string) => void; onNew: () => void; onDelete: (id: string) => void; onLogin: () => void
  onClose?: () => void // small screens: the list is a drawer
  onCollapse?: () => void // large screens: shrink the list into its round button
  bare?: boolean // the parent draws the glass panel (it animates the panel's shape)
}) {
  const [query, setQuery] = useState('')
  const [filter, setFilter] = useState<Filter>('all')
  const [confirming, setConfirming] = useState<string | null>(null) // the chat asking "Delete this chat?"
  const shown = useMemo(() => {
    const q = query.trim().toLowerCase()
    return chats.filter((c) => (filter === 'all' || (filter === 'chatting' ? c.status === 'chatting' : c.status !== 'chatting'))
      && (!q || `${c.title ?? ''} ${c.destination ?? ''}`.toLowerCase().includes(q)))
  }, [chats, query, filter])

  return (
    <aside aria-label="Chats" className={`flex h-full min-h-0 flex-col gap-3 p-3 ${bare ? '' : 'glass rounded-3xl'}`}>
      <div className="flex items-center justify-between gap-2 px-1">
        <h2 className="text-sm font-semibold text-white">Chats</h2>
        <div className="flex items-center gap-1">
          {onCollapse && (
            <button type="button" onClick={onCollapse} aria-label="Collapse chats" title="Collapse chats"
              className="grid size-7 place-items-center rounded-full text-slate-400 transition hover:bg-white/10 hover:text-white
                focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300/50">
              <SidebarIcon className="size-[18px]" />
            </button>
          )}
          <button type="button" onClick={onNew} aria-label="New chat"
            className="flex items-center gap-1 rounded-full bg-emerald-400 py-1 pr-3 pl-2 text-xs font-semibold text-slate-950 transition
              hover:bg-emerald-300 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-emerald-300/40">
            <svg aria-hidden viewBox="0 0 16 16" className="size-3.5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
              <path d="M8 3v10M3 8h10" />
            </svg>
            New
          </button>
          {onClose && (
            <button type="button" onClick={onClose} aria-label="Close chats"
              className="rounded-full px-2 py-1 text-sm text-slate-400 hover:bg-white/10 hover:text-white">✕</button>
          )}
        </div>
      </div>
      {signedIn ? <>
        <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search chats" aria-label="Search chats"
          className="w-full rounded-2xl border border-white/10 bg-white/5 px-3 py-2 text-sm text-white outline-none placeholder:text-slate-500
            focus:border-emerald-300/50 focus:ring-4 focus:ring-emerald-300/10" />
        <div role="radiogroup" aria-label="Show" className="flex gap-1 text-xs">
          {FILTERS.map((f) => (
            <button key={f.value} type="button" role="radio" aria-checked={filter === f.value} onClick={() => setFilter(f.value)}
              className="rounded-full px-2.5 py-1 text-slate-400 transition hover:text-white aria-checked:bg-white/12 aria-checked:text-white">
              {f.label}
            </button>
          ))}
        </div>
        {/* A small gap, so a hovered row never touches the selected one */}
        <ol className="-mx-1 grid min-h-0 flex-1 auto-rows-max gap-1 overflow-y-auto px-1 [scrollbar-width:thin]">
          {shown.map((c) => {
            const status = STATUS[c.status]
            if (confirming === c.id) {
              // Asked in place of the row, so it's clear which chat goes
              return (
                <li key={c.id} className="grid gap-2 rounded-2xl bg-rose-400/10 px-3 py-2.5 ring-1 ring-rose-300/25"
                  onKeyDown={(e) => { if (e.key === 'Escape') setConfirming(null) }}>
                  <p className="text-sm text-slate-100">Delete this chat and its plan?</p>
                  <div className="flex justify-end gap-2 text-xs font-semibold">
                    <button type="button" autoFocus onClick={() => setConfirming(null)}
                      className="rounded-full px-3 py-1 text-slate-300 transition hover:bg-white/10 hover:text-white
                        focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300/50">Cancel</button>
                    <button type="button" onClick={() => { setConfirming(null); onDelete(c.id) }}
                      className="rounded-full bg-rose-400 px-3 py-1 text-slate-950 transition hover:bg-rose-300
                        focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-300/60">Delete</button>
                  </div>
                </li>
              )
            }
            return (
              <li key={c.id} className="group relative">
                <button type="button" onClick={() => onOpen(c.id)} aria-current={c.id === activeId ? 'true' : undefined}
                  className="grid w-full grid-cols-[minmax(0,1fr)] gap-1 rounded-2xl px-3 py-2.5 text-left transition hover:bg-white/8 aria-[current=true]:bg-white/12">
                  <span className="truncate pr-6 text-sm text-slate-100">{c.title || 'New chat'}</span>
                  <span className="flex items-center gap-2 text-[11px] text-slate-400">
                    <span className={`shrink-0 rounded-full px-1.5 py-px whitespace-nowrap ${status.className}`}>{status.label}</span>
                    {c.destination && <span className="min-w-0 truncate">{c.destination}</span>}
                    <span className="ml-auto shrink-0">{when(c.updated_at)}</span>
                  </span>
                </button>
                <button type="button" aria-label={`Delete ${c.title || 'chat'}`} title="Delete chat" onClick={() => setConfirming(c.id)}
                  className="absolute top-2 right-2 grid size-6 place-items-center rounded-full text-slate-400 opacity-0 transition
                    hover:bg-rose-400/15 hover:text-rose-300 group-hover:opacity-100 focus-visible:opacity-100
                    focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-300/50">
                  <svg aria-hidden viewBox="0 0 20 20" className="size-3.5" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M4 6h12M8 6V4.5h4V6M5.5 6l.7 9.2a1.5 1.5 0 0 0 1.5 1.3h4.6a1.5 1.5 0 0 0 1.5-1.3L14.5 6M8.5 9v4.5M11.5 9v4.5" />
                  </svg>
                </button>
              </li>
            )
          })}
          {!shown.length && (
            <li className="px-3 py-6 text-center text-xs text-slate-500">
              {chats.length ? 'No chats match.' : 'Your chats will show up here.'}
            </li>
          )}
        </ol>
      </> : (
        <div className="grid gap-3 px-2 py-6 text-center text-sm text-slate-300">
          <p>Log in to chat with the agent and keep your trips.</p>
          <button type="button" onClick={onLogin}
            className="justify-self-center rounded-full border border-white/15 px-4 py-1.5 text-sm text-white transition hover:bg-white/10">
            Login
          </button>
        </div>
      )}
    </aside>
  )
}
