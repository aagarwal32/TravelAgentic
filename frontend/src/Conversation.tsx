import { motion } from 'motion/react'
import { useEffect, useState, type FormEvent, type KeyboardEvent } from 'react'
import type { ChatMessage } from './chats.ts'
import { prefersReducedMotion } from './map/geo.ts'

// One message in the chat: the traveler's on the right, the agent's on the left. A planning
// request shows as a divider ("Planning: ..."), as does Search hotels ("Search hotels in
// Austin, TX"), and the agent's plan summary has a label.
export function MessageBubble({ message, pending }: { message: ChatMessage; pending?: boolean }) {
  if (message.kind === 'plan') {
    return (
      <div className="flex items-center gap-3 px-1 text-[11px] text-slate-400">
        <span className="h-px flex-1 bg-white/10" />
        <span className="max-w-[80%] truncate">{message.stopped ? 'Planning stopped' : 'Planning'}: {message.content}</span>
        <span className="h-px flex-1 bg-white/10" />
      </div>
    )
  }
  if (message.kind === 'hotels') {
    // Search hotels on the plan above: a step of its own (cancelled ones say so)
    return (
      <div className="flex items-center gap-3 px-1 text-[11px] text-slate-400">
        <span className="h-px flex-1 bg-white/10" />
        <span className="max-w-[80%] truncate">{message.stopped ? `Hotel search cancelled: ${message.content}` : message.content}</span>
        <span className="h-px flex-1 bg-white/10" />
      </div>
    )
  }
  const mine = message.role === 'user'
  return (
    <motion.div initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.25 }}
      className={`flex ${mine ? 'justify-end' : 'justify-start'}`}>
      <div className={`max-w-[85%] rounded-3xl px-4 py-2.5 text-sm leading-relaxed whitespace-pre-wrap ${mine
        ? 'rounded-br-lg bg-emerald-400/90 text-slate-950'
        : 'glass rounded-bl-lg text-slate-100'}`}>
        {message.kind === 'summary' && <p className="mb-1 text-[10px] font-semibold tracking-[0.2em] text-emerald-200/80 uppercase">Plan summary</p>}
        {message.content}
        {pending && <span aria-hidden className="ml-0.5 inline-block h-3.5 w-1.5 animate-pulse rounded-sm bg-slate-300 align-middle" />}
      </div>
    </motion.div>
  )
}

// Things the traveler can do next, offered as buttons under the agent's latest message, as
// if the agent asked: "Plan this trip", and "Search hotels" (amber, a magnifying glass) when a
// plan has none. Later, ones the agent suggests itself.
export type Suggestion = { label: string; onClick: () => void; tone?: 'amber'; icon?: 'search' }
export function Suggestions({ items, disabled }: { items: Suggestion[]; disabled?: boolean }) {
  if (!items.length) return null
  return (
    <motion.div initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.25, delay: 0.1 }}
      role="group" aria-label="Suggested next steps" className="-mt-2 flex flex-wrap gap-2 pl-1">
      {items.map((s) => (
        <button key={s.label} type="button" onClick={s.onClick} disabled={disabled}
          className={`flex items-center gap-1.5 rounded-full border py-1.5 pr-3.5 pl-3 text-sm font-medium transition focus-visible:outline-none focus-visible:ring-4
            disabled:cursor-not-allowed disabled:opacity-50 ${s.tone === 'amber'
              // amber-300 isn't mirrored in light mode, so dark text stays readable on it there too; hover
              // brightens it (amber-200 is mirrored to a dark orange in light mode)
              ? 'border-amber-300 bg-amber-300 font-semibold text-slate-950 hover:brightness-110 hover:shadow-[0_0_0_3px_rgb(252_211_77/0.25)] focus-visible:ring-amber-300/40 light:text-ink light:hover:brightness-105'
              : 'border-sky-300/40 bg-sky-300/10 text-sky-100 hover:border-sky-300/70 hover:bg-sky-300/20 hover:text-white focus-visible:ring-sky-300/30 light:bg-paper/80 light:hover:bg-paper'}`}>
          {s.icon === 'search' ? (
            <svg aria-hidden viewBox="0 0 20 20" className="size-4" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
              <circle cx="8.75" cy="8.75" r="5" /><path d="m12.5 12.5 4 4" />
            </svg>
          ) : (
            <svg aria-hidden viewBox="0 0 20 20" className="size-4" fill="currentColor">
              {/* A sparkle: the agent's suggestion */}
              <path d="M10 2.5c.4 3.6 1.9 5.1 5.5 5.5-3.6.4-5.1 1.9-5.5 5.5-.4-3.6-1.9-5.1-5.5-5.5 3.6-.4 5.1-1.9 5.5-5.5Z" />
              <path d="M15.5 12.5c.2 1.7.8 2.3 2.5 2.5-1.7.2-2.3.8-2.5 2.5-.2-1.7-.8-2.3-2.5-2.5 1.7-.2 2.3-.8 2.5-2.5Z" opacity=".7" />
            </svg>
          )}
          {s.label}
        </button>
      ))}
    </motion.div>
  )
}

// The message box. Planning is offered as a suggestion under the agent's message (above).
export function Composer({ onSend, busy, disabledReason, autoFocus }: {
  onSend: (text: string) => void; busy: boolean; disabledReason?: string | null; autoFocus?: boolean
}) {
  const [text, setText] = useState('')
  const off = busy || !!disabledReason
  function send(e?: FormEvent) {
    e?.preventDefault()
    if (off || !text.trim()) return
    onSend(text.trim())
    setText('')
  }
  return (
    <form onSubmit={send} className="glass rounded-3xl p-2">
      <div className="flex items-end gap-2 pl-3">
        <label className="sr-only" htmlFor="chat-input">Message the agent</label>
        <textarea id="chat-input" rows={1} value={text} autoFocus={autoFocus} maxLength={2000} disabled={!!disabledReason}
          placeholder={disabledReason ?? 'Message the agent'}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e: KeyboardEvent) => { if (e.key === 'Enter' && !e.shiftKey) send(e as unknown as FormEvent) }}
          className="max-h-32 min-h-10 flex-1 resize-none bg-transparent py-2 text-sm text-white outline-none placeholder:text-slate-500 [field-sizing:content]
            disabled:cursor-not-allowed" />
        <button type="submit" disabled={off || !text.trim()} aria-label="Send"
          className="grid size-9 shrink-0 place-items-center rounded-full bg-white/15 text-white transition hover:bg-white/25 disabled:opacity-40">↑</button>
      </div>
    </form>
  )
}

// Example trips typed into the empty query box, one character at a time: each letter lands
// green and fades to grey. Kept to one line; each stays a while before the next.
// onShow reports the example on screen, so Tab can fill it in.
const TYPE_MS = 45, HOLD_MS = 5200, FADE_MS = 450
// onFade: the text starts fading out (the idle globe's route fades with it)
export function TypedSuggestion({ texts, onShow, onFade }: { texts: string[]; onShow?: (text: string) => void; onFade?: () => void }) {
  const [index, setIndex] = useState(0)
  const [count, setCount] = useState(0)
  const [leaving, setLeaving] = useState(false)
  const text = texts[index % texts.length]
  const still = prefersReducedMotion()
  useEffect(() => { onShow?.(text) }, [text, onShow])
  useEffect(() => {
    if (still) {
      const timer = setTimeout(() => setIndex((i) => i + 1), HOLD_MS)
      return () => clearTimeout(timer)
    }
    if (count < text.length) {
      const timer = setTimeout(() => setCount((n) => n + 1), TYPE_MS)
      return () => clearTimeout(timer)
    }
    const hold = setTimeout(() => { setLeaving(true); onFade?.() }, HOLD_MS)
    const next = setTimeout(() => { setLeaving(false); setCount(0); setIndex((i) => i + 1) }, HOLD_MS + FADE_MS)
    return () => { clearTimeout(hold); clearTimeout(next) }
  }, [count, text, still, onFade])
  return (
    <span aria-hidden className={`block truncate whitespace-nowrap transition-opacity duration-500 ${leaving ? 'opacity-0' : 'opacity-100'}`}>
      {still ? <span className="text-slate-400">{text}</span>
        : Array.from(text.slice(0, count)).map((ch, i) => <span key={`${index}-${i}`} className="ink">{ch}</span>)}
    </span>
  )
}
