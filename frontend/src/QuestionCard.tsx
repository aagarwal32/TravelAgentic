import { useId, useState } from 'react'
import { Calendar } from './Calendar.tsx'
import { shortName } from './dates.ts'
import type { Answer, Card, Option } from './types.ts'

type Props = {
  card: Card
  onChange: (answer: Answer | null) => void
  onPick?: (answer: Answer) => void // set on required cards: a picked option submits at once
  onHighlight?: (option: Option | null) => void // hovering an option (map pins)
  compact?: boolean
  hint?: string // a short note under the question, e.g. "Needed to search hotels"
}

const input = 'w-full rounded-2xl border border-white/10 bg-white/5 px-4 py-3 text-white placeholder:text-slate-400 light:border-white/15 light:bg-paper light:focus:bg-paper '
  + 'outline-none transition focus:border-sky-300/60 focus:bg-white/10 focus:ring-4 focus:ring-sky-400/15 [color-scheme:dark] light:[color-scheme:light]'

// One agent card. Reports {value} for pickers and {text} for typed answers, the only
// two shapes the backend accepts (clarify.to_pending); null means "not answered".
export function QuestionCard({ card, onChange, onPick, onHighlight, compact, hint }: Props) {
  const id = useId()
  const [picked, setPicked] = useState<unknown>(undefined)
  const [text, setText] = useState('')
  const [range, setRange] = useState(false)
  const [start, setStart] = useState('')
  const [end, setEnd] = useState('')

  const pick = (value: unknown) => { setPicked(value); setText(''); onChange({ value }) }
  const type = (t: string) => { setText(t); setPicked(undefined); setStart(''); setEnd(''); onChange(t.trim() ? { text: t.trim() } : null) }
  const dates = (r: boolean, s: string, e: string) => {
    setRange(r); setStart(s); setEnd(e); setText('')
    if (!r) onChange(s ? { value: s } : null)
    else onChange(s && e ? { value: { start: s, end: e } } : null)
  }

  const typed = (label: string) => (
    <input aria-label={label} value={text} placeholder={label} className={input} onChange={(e) => type(e.target.value)} />
  )

  let body
  switch (card.input) {
    case 'text':
      body = card.tags || card.prefill ? <TagField card={card} onChange={onChange} /> : typed('Type your answer')
      break
    case 'choice':
      body = <>
        <div role="group" aria-labelledby={id} className="flex flex-wrap gap-2">
          {card.options?.map((o) => (
            <button key={String(o.value)} type="button" aria-pressed={picked === o.value}
              onMouseEnter={() => onHighlight?.(o)} onMouseLeave={() => onHighlight?.(null)}
              onFocus={() => onHighlight?.(o)} onBlur={() => onHighlight?.(null)}
              onClick={() => {
                // On an optional card, clicking the chosen option again clears it (a required
                // card submits on the first click, so there's nothing to clear)
                if (!onPick && picked === o.value) { setPicked(undefined); onChange(null); return }
                pick(o.value); onPick?.({ value: o.value })
              }}
              className="rounded-full border border-white/15 bg-white/5 px-4 py-2 text-sm font-medium text-slate-100 transition
                hover:border-sky-300/60 hover:bg-sky-300/10 hover:text-white focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-sky-400/30
                aria-pressed:border-sky-300 aria-pressed:bg-sky-300 aria-pressed:text-slate-950 aria-pressed:shadow-[0_0_24px_rgba(56,189,248,0.5)]">
              {o.label}
            </button>
          ))}
        </div>
        {card.allow_text && typed('Or type a city with its state')}
      </>
      break
    case 'number':
      // A prefilled number (the hotel cards) is left out of the answer until it's changed
      body = <>
        <input type="number" inputMode="numeric" aria-labelledby={id} min={card.min} max={card.max}
          defaultValue={card.prefill_value}
          placeholder={card.field === 'budget' || card.field === 'hotel_budget' ? 'e.g. 1500'
            : card.min != null && card.max != null ? `${card.min}–${card.max}` : ''}
          className={input}
          onChange={(e) => e.target.value === '' || Number(e.target.value) === card.prefill_value
            ? (setPicked(undefined), onChange(null)) : pick(Number(e.target.value))} />
        {card.note && <p className="-mt-1 px-1 text-xs text-slate-400">{card.note}</p>}
      </>
      break
    case 'date':
      body = <>
        <Calendar label="Return date" range={false} start={start} end="" min={typeof card.min === 'string' ? card.min : undefined}
          onChange={(d) => { setStart(d); pick(d) }} />
        <DateSummary text={start ? `Coming back ${shortName(start)}` : 'Pick a day'} />
      </>
      break
    case 'date_or_range':
      body = <>
        {!card.exact_only && <div role="radiogroup" aria-label="Date type" className="inline-flex justify-self-start rounded-full border border-white/10 bg-white/5 p-1 text-sm">
          {[false, true].map((r) => (
            <button key={String(r)} type="button" role="radio" aria-checked={range === r} onClick={() => dates(r, start, '')}
              className="rounded-full px-4 py-1.5 text-slate-300 transition aria-checked:bg-white/15 aria-checked:text-white">
              {r ? 'Flexible range' : 'Exact date'}
            </button>
          ))}
        </div>}
        <Calendar label={range ? 'Departure window' : 'Departure date'} range={range} start={start} end={end}
          onChange={(s, e) => dates(range, s, e)} />
        <DateSummary text={!start ? (range ? 'Pick the earliest day you could leave' : 'Pick a day')
          : !range ? `Leaving ${shortName(start)}`
            : !end ? `From ${shortName(start)}: now pick the latest day`
              : `Any day from ${shortName(start)} to ${shortName(end)}`} />
        {card.allow_text && typed(card.exact_only ? 'Or type it, like "next Friday"' : 'Or describe it, like "sometime in March"')}
      </>
      break
  }

  return (
    <fieldset className="grid gap-3">
      <legend id={id} className={compact ? 'mb-3 text-sm font-medium text-slate-200' : 'mb-4 text-2xl font-semibold leading-snug tracking-tight text-white'}>
        {card.text}
        {(hint ?? card.hint) && <span className="mt-0.5 block text-xs font-medium text-amber-200">{hint ?? card.hint}</span>}
      </legend>
      {body}
    </fieldset>
  )
}

// One line under a calendar saying what's picked, or what to pick next
function DateSummary({ text }: { text: string }) {
  return <p aria-live="polite" className="-mt-1 px-1 text-sm text-slate-300">{text}</p>
}

const sameList = (a: string[], b: string[]) => a.length === b.length && a.every((x, k) => x === b[k])

// The hotel card's answer box: chosen tags inside it (click one to remove it), then what's
// typed; offered tags below it (click to add): common amenities and the AI's "Near ..." place.
// It starts with the request's hotel wishes; left as it was, nothing is sent (they're kept).
// Changed, the answer is the tags and text as one line, which replaces the earlier wishes.
function TagField({ card, onChange }: { card: Card; onChange: (answer: Answer | null) => void }) {
  const start = card.prefill ?? { tags: [], text: '' }
  const [chosen, setChosen] = useState<string[]>(start.tags)
  const [text, setText] = useState(start.text)
  const offered = (card.tags ?? []).filter((t) => !chosen.includes(t))
  const report = (tags: string[], typed: string) => {
    setChosen(tags); setText(typed)
    if (sameList(tags, start.tags) && typed.trim() === start.text.trim()) onChange(null)
    else onChange({ text: [...tags, typed.trim()].filter(Boolean).join(', ') })
  }
  const near = (t: string) => t.startsWith('Near ')
  return (
    <div className="grid gap-2">
      <div className="flex min-h-12 flex-wrap items-center gap-1.5 rounded-2xl border border-white/10 bg-white/5 px-2.5 py-2 transition
        focus-within:border-sky-300/60 focus-within:bg-white/10 focus-within:ring-4 focus-within:ring-sky-400/15
        light:border-white/15 light:bg-paper light:focus-within:bg-paper">
        {chosen.map((t) => (
          <button key={t} type="button" onClick={() => report(chosen.filter((x) => x !== t), text)} aria-label={`Remove ${t}`}
            className="flex items-center gap-1 rounded-full bg-sky-300/20 py-1 pr-2 pl-2.5 text-sm text-sky-100 transition hover:bg-rose-400/20 hover:text-rose-100
              focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300/50">
            {t}<span aria-hidden className="text-xs opacity-70">✕</span>
          </button>
        ))}
        <input aria-label="Anything else you want in a hotel" value={text} onChange={(e) => report(chosen, e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Backspace' && !text && chosen.length) report(chosen.slice(0, -1), text) }}
          placeholder={chosen.length ? 'Anything else?' : 'Type what you want, or add a tag below'}
          className="min-w-32 flex-1 bg-transparent px-1.5 py-1 text-white outline-none placeholder:text-slate-400" />
      </div>
      {offered.length > 0 && (
        <div role="group" aria-label="Add a tag" className="flex flex-wrap gap-1.5">
          {offered.map((t) => (
            <button key={t} type="button" onClick={() => report([...chosen, t], text)}
              className={`flex items-center gap-1 rounded-full border py-1 pr-3 pl-2 text-sm transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300/50
                ${near(t) ? 'border-amber-300/40 bg-amber-300/10 text-amber-100 hover:bg-amber-300/20 light:text-ink'
                  : 'border-white/15 text-slate-200 hover:border-sky-300/50 hover:bg-sky-300/10 hover:text-white'}`}>
              {near(t)
                ? <svg aria-hidden viewBox="0 0 20 20" className="size-3.5" fill="currentColor"><path d="M10 2.5c.4 3.6 1.9 5.1 5.5 5.5-3.6.4-5.1 1.9-5.5 5.5-.4-3.6-1.9-5.1-5.5-5.5 3.6-.4 5.1-1.9 5.5-5.5Z" /></svg>
                : <span aria-hidden className="w-3.5 text-center">+</span>}
              {t}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
