import { useId, useState } from 'react'
import type { Answer, Card, Option } from './types.ts'

type Props = {
  card: Card
  onChange: (answer: Answer | null) => void
  onPick?: (answer: Answer) => void // set on required cards: a picked option submits at once
  onHighlight?: (option: Option | null) => void // hovering an option (map pins)
  compact?: boolean
}

const input = 'w-full rounded-2xl border border-white/10 bg-white/5 px-4 py-3 text-white placeholder:text-slate-400 light:border-white/15 light:bg-paper light:focus:bg-paper '
  + 'outline-none transition focus:border-sky-300/60 focus:bg-white/10 focus:ring-4 focus:ring-sky-400/15 [color-scheme:dark] light:[color-scheme:light]'

// One agent card. Reports {value} for pickers and {text} for typed answers, the only
// two shapes the backend accepts (clarify.to_pending); null means "not answered".
export function QuestionCard({ card, onChange, onPick, onHighlight, compact }: Props) {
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
      body = typed('Type your answer')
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
      body = <input type="number" inputMode="numeric" aria-labelledby={id} min={card.min} max={card.max}
        placeholder={card.field === 'budget' ? 'e.g. 1500' : card.min != null && card.max != null ? `${card.min}–${card.max}` : ''}
        className={input}
        onChange={(e) => e.target.value === '' ? (setPicked(undefined), onChange(null)) : pick(Number(e.target.value))} />
      break
    case 'date':
      body = <input type="date" aria-labelledby={id} className={input}
        min={typeof card.min === 'string' ? card.min : undefined}
        onChange={(e) => e.target.value ? pick(e.target.value) : onChange(null)} />
      break
    case 'date_or_range':
      body = <>
        <div role="radiogroup" aria-label="Date type" className="inline-flex rounded-full border border-white/10 bg-white/5 p-1 text-sm">
          {[false, true].map((r) => (
            <button key={String(r)} type="button" role="radio" aria-checked={range === r} onClick={() => dates(r, start, '')}
              className="rounded-full px-4 py-1.5 text-slate-300 transition aria-checked:bg-white/15 aria-checked:text-white">
              {r ? 'Flexible range' : 'Exact date'}
            </button>
          ))}
        </div>
        <div className="grid grid-cols-2 gap-2">
          <input type="date" aria-label={range ? 'Earliest departure' : 'Departure date'} value={start} className={input}
            onChange={(e) => dates(range, e.target.value, end)} />
          {range && <input type="date" aria-label="Latest departure" value={end} min={start} className={input}
            onChange={(e) => dates(range, start, e.target.value)} />}
        </div>
        {card.allow_text && typed('Or describe it, like "sometime in March"')}
      </>
      break
  }

  return (
    <fieldset className="grid gap-3">
      <legend id={id} className={compact ? 'mb-3 text-sm font-medium text-slate-200' : 'mb-4 text-2xl font-semibold leading-snug tracking-tight text-white'}>
        {card.text}
      </legend>
      {body}
    </fieldset>
  )
}
