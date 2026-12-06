// Explore: saved plans anyone can browse, no sign-in needed (plans.ts, backend routes/plans.py).
// /explore lists them newest first, a page at a time; /explore/<id> shows one.
import { motion } from 'motion/react'
import { useEffect, useState, type ReactNode } from 'react'
import { clock, day, duration, money } from './format.ts'
import { datesLabel, itineraryLabel, savedLabel, tripLabel } from './planFormat.ts'
import { getPlan, listPlans, PAGE_SIZE, type Plan, type PlanFlight, type PlanFlightLeg, type PlanHotel, type PlanSummary } from './plans.ts'
import type { Page } from './router.ts'

const enter = { initial: { opacity: 0, y: 16 }, animate: { opacity: 1, y: 0 }, exit: { opacity: 0, y: -12 }, transition: { duration: 0.35 } }

const TAG: Record<string, string> = {
  cheapest: 'Cheapest', fastest: 'Fastest', best_balance: 'Best balance',
  alternative_airport: 'Other airport', home_airport: 'Your airport',
}
const ROLE: Record<PlanHotel['role'], string> = { cheapest: 'Best price', better_value: 'Best value', upscale: 'Treat yourself', other: 'Another option' }

const problem = (e: unknown) => (e instanceof Error ? e.message : 'Something went wrong. Try again.')

export function Explore({ planId, go }: { planId: string | null; go: (page: Page, plan?: string | null) => void }) {
  return planId
    ? <PlanDetail key={planId} id={planId} onBack={() => go('explore')} onPlan={() => go('agent')} />
    : <PlanList onOpen={(id) => go('explore', id)} onPlan={() => go('agent')} />
}

function Shell({ children, busy, label }: { children: ReactNode; busy: boolean; label: string }) {
  return (
    <motion.main {...enter} aria-busy={busy} aria-label={label}
      className="relative z-10 mx-auto grid min-h-dvh w-full max-w-5xl grid-cols-[minmax(0,1fr)] content-start gap-6 px-4 pt-24 pb-16">
      {children}
    </motion.main>
  )
}

function PlanList({ onOpen, onPlan }: { onOpen: (id: string) => void; onPlan: () => void }) {
  const [items, setItems] = useState<PlanSummary[]>([])
  const [total, setTotal] = useState(0)
  const [nextOffset, setNextOffset] = useState(0)
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading')
  const [more, setMore] = useState<'idle' | 'loading' | 'error'>('idle')
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const abort = new AbortController()
    listPlans(0, PAGE_SIZE, abort.signal).then((page) => {
      if (abort.signal.aborted) return
      setItems(page.items)
      setTotal(page.total)
      setNextOffset(page.offset + page.items.length)
      setStatus('ready')
    }, (e) => {
      if (abort.signal.aborted) return
      setError(problem(e))
      setStatus('error')
    })
    return () => abort.abort()
  }, [attempt])

  const retry = () => { setStatus('loading'); setAttempt((n) => n + 1) }
  async function loadMore() {
    setMore('loading')
    try {
      const page = await listPlans(nextOffset, PAGE_SIZE)
      // Plans saved since the first page shift the offsets: skip any already shown
      setItems((shown) => [...shown, ...page.items.filter((p) => !shown.some((s) => s.id === p.id))])
      setTotal(page.total)
      setNextOffset(page.offset + page.items.length)
      setMore('idle')
    } catch (e) {
      setError(problem(e))
      setMore('error')
    }
  }

  return (
    <Shell busy={status === 'loading' || more === 'loading'} label="Saved plans">
      <header className="glass grid gap-2 rounded-[28px] p-6 sm:p-8">
        <p className="text-[11px] font-semibold tracking-[0.3em] text-emerald-200/80 uppercase">Explore</p>
        <h1 className="text-3xl font-semibold tracking-tight text-white sm:text-4xl">Trips travelers planned</h1>
        <p className="max-w-2xl text-sm text-slate-300">
          Plans made with the agent: the flights, hotels and prices it found. Travelers’ names and accounts are never shown.
        </p>
      </header>
      {status === 'loading' ? <Skeletons label="Loading saved plans…" />
        : status === 'error' ? <Problem message={error} onRetry={retry} />
        : !items.length ? (
          <div className="glass grid justify-items-start gap-3 rounded-3xl p-6">
            <h2 className="text-lg font-semibold text-white">No saved plans yet</h2>
            <p className="text-sm text-slate-300">Plans show up here once someone finishes planning a trip with the agent.</p>
            <PrimaryButton onClick={onPlan}>Plan a trip</PrimaryButton>
          </div>
        ) : <>
          <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {items.map((plan) => <li key={plan.id}><PlanCard plan={plan} onOpen={() => onOpen(plan.id)} /></li>)}
          </ul>
          {nextOffset < total && (
            <div className="grid justify-items-center gap-2">
              {more === 'error' && <p role="alert" className="text-sm text-rose-200">{error}</p>}
              <button type="button" onClick={loadMore} disabled={more === 'loading'}
                className="rounded-full border border-white/15 bg-white/5 px-5 py-2 text-sm text-slate-200 backdrop-blur transition
                  hover:border-emerald-300/50 hover:text-white disabled:opacity-60">
                {more === 'loading' ? 'Loading…' : more === 'error' ? 'Try again' : 'Show more plans'}
              </button>
            </div>
          )}
        </>}
    </Shell>
  )
}

// The whole card is one button, so its contents are spans (a button holds phrasing content only)
function PlanCard({ plan, onOpen }: { plan: PlanSummary; onOpen: () => void }) {
  const fact = (label: string, value: string) => (
    <span className="grid min-w-0">
      <span className="text-slate-400">{label}</span>
      <span className="truncate font-mono text-slate-100">{value}</span>
    </span>
  )
  return (
    <button type="button" onClick={onOpen}
      className="glass grid h-full w-full content-start gap-4 rounded-3xl p-5 text-left transition hover:bg-white/10
        focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300/50">
      <span className="grid gap-1">
        <span className="text-[10px] font-semibold tracking-[0.25em] text-sky-200/70 uppercase">{tripLabel(plan)}</span>
        <span className="text-lg font-semibold leading-snug text-white"><Route from={plan.origin} to={plan.destination} /></span>
        <span className="text-sm text-slate-300">{datesLabel(plan.dates)}</span>
      </span>
      <span className="grid grid-cols-2 gap-x-3 gap-y-2 text-xs">
        {fact('Flight', plan.flight_total_usd != null ? money(plan.flight_total_usd) : plan.mode === 'drive' ? 'Driving' : 'None found')}
        {fact('Hotels from', plan.hotel_from_usd != null ? money(plan.hotel_from_usd) : 'None found')}
        {fact('Budget', money(plan.budget_usd))}
        {fact('Saved', savedLabel(plan.saved_at))}
      </span>
    </button>
  )
}

function PlanDetail({ id, onBack, onPlan }: { id: string; onBack: () => void; onPlan: () => void }) {
  const [plan, setPlan] = useState<Plan | null | undefined>(undefined) // undefined: loading; null: not found
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const abort = new AbortController()
    getPlan(id, abort.signal).then((p) => { if (!abort.signal.aborted) setPlan(p) },
      (e) => { if (!abort.signal.aborted) setError(problem(e)) })
    return () => abort.abort()
  }, [id, attempt])

  const retry = () => { setError(''); setPlan(undefined); setAttempt((n) => n + 1) }
  const back = (
    <button type="button" onClick={onBack}
      className="flex items-center gap-1 justify-self-start rounded-full py-1 pr-3 pl-2 text-sm font-medium text-slate-200 transition
        hover:bg-white/10 hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300/50">
      <svg aria-hidden viewBox="0 0 20 20" className="size-4" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
        <path d="M12.5 5 7.5 10l5 5" />
      </svg>
      All plans
    </button>
  )

  if (error) return <Shell busy={false} label="Saved plan">{back}<Problem message={error} onRetry={retry} /></Shell>
  if (plan === undefined) return <Shell busy label="Saved plan">{back}<Skeletons label="Loading the plan…" count={2} /></Shell>
  if (plan === null) {
    return (
      <Shell busy={false} label="Saved plan">
        {back}
        <div className="glass grid justify-items-start gap-3 rounded-3xl p-6">
          <h1 className="text-lg font-semibold text-white">Plan not found</h1>
          <p className="text-sm text-slate-300">This link doesn’t match a saved plan.</p>
        </div>
      </Shell>
    )
  }

  const fetched = plan.flights?.prices_fetched_at ?? plan.stay?.prices_fetched_at
  return (
    <Shell busy={false} label="Saved plan">
      {back}
      <header className="glass grid gap-4 rounded-[28px] p-6 sm:p-8">
        <div className="grid gap-1">
          <p className="text-[11px] font-semibold tracking-[0.3em] text-emerald-200/80 uppercase">{tripLabel(plan)}</p>
          <h1 className="text-3xl font-semibold tracking-tight text-white sm:text-4xl"><Route from={plan.origin} to={plan.destination} /></h1>
          <p className="text-slate-300">{datesLabel(plan.dates)}</p>
        </div>
        <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
          <Fact label="Budget" value={money(plan.budget_usd)} />
          <Fact label="Recommended flight" value={plan.flight_total_usd != null ? money(plan.flight_total_usd) : plan.mode === 'drive' ? 'Driving' : 'None found'} />
          <Fact label="Hotels from" value={plan.hotel_from_usd != null ? money(plan.hotel_from_usd) : 'None found'} />
          <Fact label="Saved" value={savedLabel(plan.saved_at)} />
        </dl>
      </header>

      {plan.itinerary.length > 0 && (
        <Section title="Itinerary">
          <ol className="glass grid divide-y divide-white/10 rounded-3xl px-5">
            {plan.itinerary.map((item, i) => (
              <li key={i} className="flex items-baseline justify-between gap-4 py-3 text-sm">
                <span className="text-slate-100">{itineraryLabel(item)}</span>
                <span className="shrink-0 text-right text-slate-400 tabular-nums">{day(item.date)}{item.time ? ` · ${clock(item.time)}` : ''}</span>
              </li>
            ))}
          </ol>
        </Section>
      )}

      {plan.flights && (
        <Section title="Flights" aside={plan.flights.stops_relaxed ? 'Nothing fit the stop limit: fewest stops shown' : undefined}>
          {plan.flights.options.length
            ? <ul className="grid gap-3">{plan.flights.options.map((f, i) => <FlightRow key={i} flight={f} />)}</ul>
            : <Note>No flights were found for this trip.</Note>}
        </Section>
      )}

      {plan.stay && (
        <Section title="Where to stay" aside={plan.stay.sandbox_prices ? 'Sandbox prices' : undefined}>
          {plan.stay.hotels.length ? <>
            {plan.stay.checkin && (
              <p className="px-1 text-sm text-slate-300">
                {day(plan.stay.checkin)} → {day(plan.stay.checkout)}{plan.stay.rooms ? ` · ${plan.stay.rooms} room${plan.stay.rooms === 1 ? '' : 's'}` : ''}
                {plan.stay.distances_from === 'city_center' && ' · distances from the city center'}
              </p>
            )}
            <ul className="grid gap-3 sm:grid-cols-2">{plan.stay.hotels.map((h, i) => <HotelRow key={i} hotel={h} />)}</ul>
          </> : <Note>{plan.stay.status === 'skipped' ? 'No hotels: this plan had no stay length.' : 'No hotels fit this plan’s budget.'}</Note>}
        </Section>
      )}

      <footer className="glass grid justify-items-start gap-3 rounded-3xl p-5 text-sm text-slate-300">
        <p>
          Prices were found {fetched ? `on ${savedLabel(fetched)}` : 'when the plan was made'} and may have changed since.
          TravelAgentic compares options; it doesn’t book them.
        </p>
        <PrimaryButton onClick={onPlan}>Plan your own trip</PrimaryButton>
      </footer>
    </Shell>
  )
}

function FlightRow({ flight }: { flight: PlanFlight }) {
  const legs = [flight.outbound, flight.inbound].filter((leg): leg is PlanFlightLeg => !!leg)
  const notes = [flight.red_eye && 'Red-eye', flight.overnight_layover && 'Overnight layover', flight.airport_change && 'Changes airports',
    flight.carry_on_included === true && 'Carry-on included', flight.carry_on_included === false && 'No carry-on'].filter(Boolean)
  return (
    <li className={`glass grid gap-3 rounded-2xl p-4 ${flight.recommended ? 'outline outline-1 outline-emerald-300/40' : ''}`}>
      <div className="flex items-start justify-between gap-3">
        <div className="flex flex-wrap gap-1.5">
          {flight.recommended && <Badge strong>Recommended</Badge>}
          {flight.tags.filter((t) => TAG[t]).map((t) => <Badge key={t}>{TAG[t]}</Badge>)}
        </div>
        <div className="text-right">
          <p className="font-mono text-lg font-semibold text-white">{money(flight.total_usd)}</p>
          <p className="text-xs text-slate-400">{money(flight.per_person_usd)} per person</p>
        </div>
      </div>
      {legs.map((leg, i) => (
        <div key={i} className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-3 text-sm">
          <div><p className="font-mono text-white">{clock(leg.depart_at)}</p><p className="text-xs text-slate-400">{leg.origin}</p></div>
          <div className="text-center text-xs text-slate-400">
            <p>{day(leg.depart_at)} · {duration(leg.duration_min)} · {leg.stops ? `${leg.stops} stop${leg.stops > 1 ? 's' : ''}` : 'Nonstop'}</p>
            <p className="truncate">{leg.carriers.join(', ')}</p>
          </div>
          <div className="text-right"><p className="font-mono text-white">{clock(leg.arrive_at)}</p><p className="text-xs text-slate-400">{leg.destination}</p></div>
        </div>
      ))}
      {notes.length > 0 && <p className="text-xs text-slate-400">{notes.join(' · ')}</p>}
    </li>
  )
}

function HotelRow({ hotel }: { hotel: PlanHotel }) {
  return (
    <li className="glass grid content-start gap-2 rounded-2xl p-4">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-[10px] font-semibold tracking-[0.2em] text-amber-200/80 uppercase">{ROLE[hotel.role]}</p>
          <p className="font-semibold text-white">{hotel.name ?? 'Unnamed hotel'}</p>
          {hotel.address && <p className="truncate text-xs text-slate-400">{hotel.address}</p>}
        </div>
        <div className="shrink-0 text-right">
          <p className="font-mono text-lg font-semibold text-white">{money(hotel.total_usd)}</p>
          <p className="text-xs text-slate-400">{money(hotel.per_night_usd)} a night</p>
        </div>
      </div>
      <p className="text-xs text-slate-400">
        {[hotel.rating != null && `Rated ${hotel.rating.toFixed(1)}/10`, hotel.distance_km != null && `${hotel.distance_km.toFixed(1)} km away`]
          .filter(Boolean).join(' · ') || 'No rating yet'}
      </p>
    </li>
  )
}

function Route({ from, to }: { from: string; to: string }) {
  return <>{from} <span aria-hidden className="text-slate-400">→</span><span className="sr-only">to</span> {to}</>
}

function Section({ title, aside, children }: { title: string; aside?: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="grid grid-cols-[minmax(0,1fr)] gap-3">
      <div className="flex items-baseline justify-between gap-3 px-1">
        <h2 className="text-[11px] font-semibold tracking-[0.25em] text-slate-300 uppercase">{title}</h2>
        {aside && <span className="text-right text-[11px] text-slate-400">{aside}</span>}
      </div>
      {children}
    </section>
  )
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-slate-400">{label}</dt>
      <dd className="truncate font-mono text-slate-100">{value}</dd>
    </div>
  )
}

function Badge({ children, strong }: { children: ReactNode; strong?: boolean }) {
  return (
    <span className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ${strong ? 'bg-emerald-400/20 text-emerald-100' : 'bg-white/10 text-slate-200'}`}>
      {children}
    </span>
  )
}

const Note = ({ children }: { children: ReactNode }) => <p className="glass rounded-2xl p-4 text-sm text-slate-300">{children}</p>

function Problem({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div role="alert" className="grid justify-items-start gap-3 rounded-2xl border border-rose-400/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-200">
      <p>{message}</p>
      <button type="button" onClick={onRetry}
        className="rounded-full border border-rose-200/30 px-4 py-1.5 text-xs font-semibold text-rose-100 transition hover:bg-rose-500/20">
        Try again
      </button>
    </div>
  )
}

function Skeletons({ label, count = 6 }: { label: string; count?: number }) {
  return (
    <div>
      <p role="status" className="sr-only">{label}</p>
      <div aria-hidden className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {Array.from({ length: count }, (_, i) => (
          <div key={i} className="glass grid gap-3 rounded-3xl p-5">
            <div className="h-2.5 w-24 animate-pulse rounded-full bg-white/15" />
            <div className="h-5 w-3/4 animate-pulse rounded-full bg-white/15" />
            <div className="h-3 w-1/2 animate-pulse rounded-full bg-white/10" />
            <div className="mt-2 h-8 animate-pulse rounded-2xl bg-white/10" />
          </div>
        ))}
      </div>
    </div>
  )
}

function PrimaryButton({ children, onClick }: { children: ReactNode; onClick: () => void }) {
  return (
    <button type="button" onClick={onClick}
      className="rounded-full bg-sky-300 px-5 py-2 text-sm font-semibold text-slate-950 shadow-[0_0_30px_rgba(56,189,248,0.45)] transition
        hover:bg-sky-200 focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-sky-300/40">
      {children}
    </button>
  )
}
