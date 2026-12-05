import { useEffect, useRef, useState, type KeyboardEvent } from 'react'

import { addDays, addMonths, isoDate, longName, monthName, monthStart, MONTHS_AHEAD, pad, parse, sameDayInMonth, WEEKDAYS } from './dates.ts'

type Props = {
  range: boolean // pick a start and an end, instead of one day
  start: string; end: string // '' when not picked
  min?: string // the earliest day that can be picked (today when not given)
  onChange: (start: string, end: string) => void
  label: string
}

// Two months side by side (one when the card is narrow), past days and days before `min`
// disabled. A range is picked with two clicks: the first is the start, the second the end
// (clicking a day before the start begins again from that day). Arrow keys move between
// days, Page Up / Page Down between months, and only one day is in the Tab order.
export function Calendar({ range, start, end, min, onChange, label }: Props) {
  const [today] = useState(() => isoDate(new Date())) // read once: the calendar doesn't roll over at midnight
  const first = min && min > today ? min : today
  const last = addDays(addMonths(monthStart(today), MONTHS_AHEAD), -1)
  const [shown, setShown] = useState(monthStart(start || first)) // the left month
  const [focus, setFocus] = useState(start || first)
  const [hover, setHover] = useState<string | null>(null)
  const grid = useRef<HTMLDivElement>(null)
  const moved = useRef(false) // focus the day button after a key moves it, not on every render

  useEffect(() => {
    if (!moved.current) return
    moved.current = false
    grid.current?.querySelector<HTMLButtonElement>(`[data-day="${focus}"]`)?.focus()
  }, [focus, shown])

  const canPick = (d: string) => d >= first && d <= last
  const pick = (d: string) => {
    if (!canPick(d)) return
    setFocus(d)
    if (!range) onChange(d, '')
    else if (!start || end || d < start) onChange(d, '') // a new range starts here
    else onChange(start, d)
  }

  // Keep the focused day on screen: the left month, or the right one when it's shown
  const show = (d: string) => {
    const m = monthStart(d)
    if (m < shown) setShown(m)
    else if (m > addMonths(shown, 1)) setShown(addMonths(m, -1))
  }
  const onKey = (e: KeyboardEvent) => {
    const from = tabDay
    const step = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 }[e.key]
    let next: string | null = null
    if (step) next = addDays(from, step)
    else if (e.key === 'PageUp' || e.key === 'PageDown') next = sameDayInMonth(from, e.key === 'PageUp' ? -1 : 1)
    else if (e.key === 'Home' || e.key === 'End') next = addDays(from, e.key === 'Home' ? -parse(from).getDay() : 6 - parse(from).getDay())
    if (!next) return
    e.preventDefault()
    next = next < first ? first : next > last ? last : next
    moved.current = true
    setFocus(next); show(next)
  }

  // A range still being picked previews up to the hovered day
  const rangeEnd = range && start && !end && hover && hover > start ? hover : end
  const inRange = (d: string) => range && !!start && !!rangeEnd && d > start && d < rangeEnd
  // The one day in the Tab order: the focused day while it's on screen, else the first
  // day that can be picked in the shown months (after the ‹ › buttons move them)
  const onScreen = (d: string) => d >= shown && d < addMonths(shown, 2)
  const tabDay = onScreen(focus) ? focus : shown > first ? shown : first
  const canBack = shown > monthStart(first)
  const canNext = addMonths(shown, 1) < monthStart(last)

  const month = (m: string, right: boolean) => {
    const lead = parse(m).getDay()
    const days = new Date(parse(m).getFullYear(), parse(m).getMonth() + 1, 0).getDate()
    return (
      <div key={m} className={right ? 'hidden @[22rem]:block' : ''}>
        <p className="mb-2 text-center text-sm font-semibold text-white">{monthName(m)}</p>
        <div className="grid grid-cols-7 text-center text-[11px] font-medium text-slate-400" aria-hidden>
          {WEEKDAYS.map((w) => <span key={w} className="pb-1">{w}</span>)}
        </div>
        <div className="grid grid-cols-7 gap-y-0.5">
          {Array.from({ length: lead }, (_, k) => <span key={`x${k}`} />)}
          {Array.from({ length: days }, (_, k) => {
            const d = m.slice(0, 8) + pad(k + 1)
            const ok = canPick(d)
            const isStart = d === start
            const isEnd = range && d === rangeEnd
            const chosen = isStart || (isEnd && !!end)
            const between = inRange(d)
            // The range band runs behind the days; it's cut in half at the start and end
            const band = range && start && rangeEnd && rangeEnd > start
              ? isStart ? 'bg-gradient-to-r from-transparent from-50% to-sky-300/20 to-50%'
                : isEnd ? 'bg-gradient-to-l from-transparent from-50% to-sky-300/20 to-50%'
                  : between ? 'bg-sky-300/20' : ''
              : ''
            return (
              <div key={d} className={`flex justify-center ${band}`}>
                <button type="button" data-day={d} disabled={!ok} tabIndex={d === tabDay ? 0 : -1}
                  aria-label={longName(d)} aria-pressed={chosen}
                  onClick={() => pick(d)} onMouseEnter={() => setHover(d)} onFocus={() => setFocus(d)}
                  className={`grid aspect-square w-full max-w-9 place-items-center rounded-full text-sm tabular-nums transition
                    focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300/70
                    disabled:cursor-default disabled:text-slate-400/40
                    ${chosen ? 'bg-sky-300 font-semibold text-slate-950 shadow-[0_0_16px_rgba(56,189,248,0.45)]'
                      : isEnd ? 'ring-1 ring-sky-300/70 text-white'
                        : between ? 'text-white hover:bg-sky-300/25'
                          : 'text-slate-200 enabled:hover:bg-white/10 enabled:hover:text-white'}
                    ${d === today && !chosen ? 'underline decoration-sky-300 decoration-2 underline-offset-4' : ''}`}>
                  {k + 1}
                </button>
              </div>
            )
          })}
        </div>
      </div>
    )
  }

  return (
    <div role="group" aria-label={label} className="@container rounded-2xl border border-white/10 bg-white/5 p-3 light:border-white/15 light:bg-paper">
      <div className="relative">
        <div className="absolute inset-x-0 top-0 flex justify-between">
          <NavButton dir="prev" disabled={!canBack} onClick={() => setShown(addMonths(shown, -1))} />
          <NavButton dir="next" disabled={!canNext} onClick={() => setShown(addMonths(shown, 1))} />
        </div>
        <div ref={grid} onKeyDown={onKey} onMouseLeave={() => setHover(null)} className="grid gap-5 @[22rem]:grid-cols-2">
          {month(shown, false)}
          {month(addMonths(shown, 1), true)}
        </div>
      </div>
    </div>
  )
}

function NavButton({ dir, disabled, onClick }: { dir: 'prev' | 'next'; disabled: boolean; onClick: () => void }) {
  return (
    <button type="button" onClick={onClick} disabled={disabled} aria-label={dir === 'prev' ? 'Previous month' : 'Next month'}
      className="z-10 grid size-7 place-items-center rounded-full text-slate-300 transition hover:bg-white/10 hover:text-white
        focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300/60 disabled:pointer-events-none disabled:opacity-25">
      <svg aria-hidden viewBox="0 0 20 20" className="size-4" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <path d={dir === 'prev' ? 'M12.5 5 7.5 10l5 5' : 'M7.5 5l5 5-5 5'} />
      </svg>
    </button>
  )
}
