import { motion } from 'motion/react'
import { useEffect, useState, type FormEvent, type KeyboardEvent } from 'react'
import type { ChatMessage } from './chats.ts'
import { prefersReducedMotion } from './map/geo.ts'

// One message in the chat: the traveler's on the right, the agent's on the left. A planning
// request shows as a divider ("Planning: ..."), the agent's plan summary with a label.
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

// The message box with the always-there "Plan this trip" button
export function Composer({ onSend, onPlan, busy, planLabel, canPlan, disabledReason, autoFocus }: {
  onSend: (text: string) => void; onPlan: () => void; busy: boolean; planLabel: string; canPlan: boolean
  disabledReason?: string | null; autoFocus?: boolean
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
    <form onSubmit={send} className="glass grid gap-2 rounded-3xl p-2">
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
      <button type="button" onClick={onPlan} disabled={busy || !canPlan}
        className="rounded-full bg-sky-300 px-4 py-2 text-sm font-semibold text-slate-950 transition hover:bg-sky-200
          focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-sky-300/40 disabled:cursor-not-allowed disabled:bg-white/10 disabled:text-slate-500">
        {planLabel}
      </button>
    </form>
  )
}

// Example trips typed into the empty query box, one character at a time: each letter lands
// green and fades to grey. Kept to one line; each stays a while before the next.
// onShow reports the example on screen, so Tab can fill it in.
const TYPE_MS = 45, HOLD_MS = 5200, FADE_MS = 450
export function TypedSuggestion({ texts, onShow }: { texts: string[]; onShow?: (text: string) => void }) {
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
    const hold = setTimeout(() => setLeaving(true), HOLD_MS)
    const next = setTimeout(() => { setLeaving(false); setCount(0); setIndex((i) => i + 1) }, HOLD_MS + FADE_MS)
    return () => { clearTimeout(hold); clearTimeout(next) }
  }, [count, text, still])
  return (
    <span aria-hidden className={`block truncate whitespace-nowrap transition-opacity duration-500 ${leaving ? 'opacity-0' : 'opacity-100'}`}>
      {still ? <span className="text-slate-400">{text}</span>
        : Array.from(text.slice(0, count)).map((ch, i) => <span key={`${index}-${i}`} className="ink">{ch}</span>)}
    </span>
  )
}
