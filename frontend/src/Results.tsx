import { motion } from 'motion/react'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { bookingUrl, googleFlightsUrl } from './bookingLinks.ts'
import { clock, day, duration, money, nextDay } from './format.ts'
import { recommendedOffer, type FlightOffer, type FlightSlice, type FlightTrends, type HotelPick, type Place, type TripResponse } from './types.ts'

const TAG: Record<string, string> = {
  cheapest: 'Cheapest', fastest: 'Fastest', best_balance: 'Best balance',
  alternative_airport: 'Other airport', home_airport: 'Your airport',
}
const ROLE: Record<HotelPick['role'], string> = { cheapest: 'Best price', better_value: 'Best value', upscale: 'Treat yourself' }

const rise = (i: number) => ({
  initial: { opacity: 0, y: 24 }, animate: { opacity: 1, y: 0 },
  transition: { delay: 0.15 + i * 0.12, duration: 0.6, ease: [0.22, 1, 0.36, 1] as const },
})

type Props = {
  trip: TripResponse
  activeHotel?: string | null
  onHotelHover?: (id: string | null) => void
  onHotelsInView?: (inView: boolean) => void // drives the map's hotel close-up
  onAddNights?: () => void // hotels were skipped for want of a stay length
}

export function Results({ trip, activeHotel, onHotelHover, onHotelsInView, onAddNights }: Props) {
  const { flight_trends: trends, flight_offers: offers, hotel_options: hotels } = trip.results
  const to = trip.constraints.destination_place as Place | undefined
  const budget = trip.constraints.budget as number | undefined
  const picks = hotels?.status === 'ok' ? hotels.picks ?? [] : []
  const travelers = (trip.constraints.travelers as number | undefined) ?? 1
  const where = to ? `${to.city}, ${to.state}` : ''
  // The recommended flight leads, then the rest cheapest first; the budget counts the
  // recommended one, as the hotel budget does
  const shortlist = offers?.status === 'ok' ? offers.shortlist ?? [] : []
  const recommended = recommendedOffer(shortlist)
  const flightCost = recommended?.total_amount
  const flights = recommended ? [recommended, ...shortlist.filter((o) => o !== recommended)].slice(0, 3) : []
  let i = 0

  // Tell the map when the hotel list scrolls into view (and back out)
  const hotelsRef = useRef<HTMLElement>(null)
  const inViewRef = useRef(onHotelsInView)
  useEffect(() => { inViewRef.current = onHotelsInView })
  useEffect(() => {
    const el = hotelsRef.current
    if (!el) return
    const io = new IntersectionObserver(([entry]) => inViewRef.current?.(entry.isIntersecting), { threshold: 0.35 })
    io.observe(el)
    return () => { io.disconnect(); inViewRef.current?.(false) }
  }, [])

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-4">
      <motion.header {...rise(i++)} className="px-1">
        <p className="text-[10px] font-semibold tracking-[0.25em] text-sky-200/70 uppercase">Your trip is ready</p>
        <h2 className="font-display text-4xl leading-tight text-white">
          {to ? <>Off to <em className="text-sky-200">{to.city}</em></> : 'Your trip'}
        </h2>
        {hotels?.checkin && <p className="text-sm text-slate-300">{day(hotels.checkin)} → {day(hotels.checkout)}</p>}
      </motion.header>

      {budget && <motion.div {...rise(i++)}><BudgetBar budget={budget} flight={flightCost} hotel={picks[0]?.total_price} /></motion.div>}

      {trends && trends.status === 'ok' && <motion.div {...rise(i++)}><FareInsight trends={trends} /></motion.div>}

      {offers && (
        <motion.section {...rise(i++)} aria-label="Flights" className="grid grid-cols-[minmax(0,1fr)] gap-3">
          <SectionTitle>Flights</SectionTitle>
          {flights.length ? flights.map((o) => <FlightCard key={o.offer_id} offer={o} travelers={travelers} drive={trends?.drive_minutes}
              from={(trip.constraints.origin_place as Place | undefined)?.city} to={to?.city} />)
            : <Empty>{offers.reason ?? 'No flights found for these dates.'}</Empty>}
        </motion.section>
      )}

      {hotels && (
        <motion.section ref={hotelsRef} {...rise(i++)} aria-label="Hotels" className="grid grid-cols-[minmax(0,1fr)] gap-3">
          <SectionTitle aside={hotels.sandbox ? 'Sandbox prices' : undefined}>Where to stay</SectionTitle>
          {picks.length ? picks.map((h) => (
            <HotelCard key={h.hotel_id} hotel={h} href={bookingUrl(h, where, hotels, travelers)}
              active={activeHotel === h.hotel_id} onHover={onHotelHover} />
          ))
            : !trip.constraints.trip_nights && trip.constraints.trip_type === 'one_way' && onAddNights ? (
              <div className="glass grid gap-3 rounded-2xl p-5">
                <p className="text-sm text-slate-300">How long are you staying? Add the number of nights and I’ll find hotels.</p>
                <button type="button" onClick={onAddNights}
                  className="justify-self-start rounded-full bg-amber-300 px-5 py-2 text-sm font-semibold text-slate-950 transition hover:bg-amber-200">
                  Add nights
                </button>
              </div>
            ) : <Empty>{hotels.reason ?? 'No hotels fit this budget.'}</Empty>}
        </motion.section>
      )}
    </div>
  )
}

function SectionTitle({ children, aside }: { children: ReactNode; aside?: string }) {
  return (
    <div className="flex items-baseline justify-between px-1 pt-2">
      <h3 className="text-[11px] font-semibold tracking-[0.25em] text-slate-300 uppercase">{children}</h3>
      {aside && <span className="text-[11px] text-slate-500">{aside}</span>}
    </div>
  )
}

const Empty = ({ children }: { children: ReactNode }) => <p className="glass rounded-2xl p-4 text-sm text-slate-300">{children}</p>

function BudgetBar({ budget, flight, hotel }: { budget: number; flight?: number; hotel?: number }) {
  const used = (flight ?? 0) + (hotel ?? 0)
  const left = budget - used
  const pct = (n: number) => `${Math.min(100, (n / Math.max(budget, used)) * 100)}%`
  return (
    <div className="glass rounded-3xl p-5">
      <div className="flex items-baseline justify-between">
        <span className="text-sm text-slate-300">Budget {money(budget)}</span>
        <span className={`font-mono text-sm ${left >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
          {left >= 0 ? `${money(left)} left over` : `${money(-left)} over`}
        </span>
      </div>
      <div className="mt-3 flex h-2.5 overflow-hidden rounded-full bg-white/10">
        {flight != null && <motion.div className="bg-sky-300" initial={{ width: 0 }} animate={{ width: pct(flight) }} transition={{ duration: 1, delay: 0.5 }} />}
        {hotel != null && <motion.div className="bg-amber-300" initial={{ width: 0 }} animate={{ width: pct(hotel) }} transition={{ duration: 1, delay: 0.8 }} />}
      </div>
      <div className="mt-3 flex gap-4 text-xs text-slate-400">
        {flight != null && <span><i className="mr-1.5 inline-block size-2 rounded-full bg-sky-300" />Flights {money(flight)}</span>}
        {hotel != null && <span><i className="mr-1.5 inline-block size-2 rounded-full bg-amber-300" />Hotel {money(hotel)}</span>}
      </div>
    </div>
  )
}

function FareInsight({ trends }: { trends: FlightTrends }) {
  const home = trends.chart?.series.find((s) => s.home)
  const values = home?.values ?? []
  const max = Math.max(1, ...values.map((v) => v ?? 0))
  const fits = trends.budget_check?.fits
  return (
    <div className="glass rounded-3xl p-5">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-sm text-slate-300">Typical fare on this route</p>
          <p className="font-mono text-2xl text-white">{money(trends.home?.avg_fare)}<span className="text-sm text-slate-400"> each way</span></p>
        </div>
        {fits != null && (
          <span className={`rounded-full px-3 py-1 text-xs font-medium ${fits ? 'bg-emerald-400/15 text-emerald-300' : 'bg-rose-400/15 text-rose-300'}`}>
            {fits ? 'Fits your budget' : 'Tight for your budget'}
          </span>
        )}
      </div>
      {home && (
        <div className="mt-4 grid grid-cols-4 items-end gap-3" aria-label={`Average fare by quarter, ${trends.chart?.years}`}>
          {trends.chart!.x.map((label, k) => (
            <div key={label} className="grid gap-1.5 text-center">
              <div className="flex h-20 items-end">
                <motion.div className="w-full rounded-t-lg bg-gradient-to-t from-sky-500/40 to-sky-300"
                  initial={{ height: 0 }} animate={{ height: `${((values[k] ?? 0) / max) * 100}%` }}
                  transition={{ duration: 0.9, delay: 0.4 + k * 0.08 }} />
              </div>
              <span className="font-mono text-[11px] text-slate-300">{money(values[k])}</span>
              <span className="text-[10px] text-slate-500">{label.split(' ')[0]}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

const cardLink = 'glass block rounded-3xl p-5 transition focus-visible:outline-none focus-visible:ring-4'
const external = { target: '_blank', rel: 'noopener noreferrer' }

// A drive this long is worth pointing out: the flight leaves from or lands somewhere
// noticeably far from the city (e.g. Fort Lauderdale for Miami)
const NOTABLE_DRIVE_MIN = 20

function FlightCard({ offer, travelers, drive, from, to }: {
  offer: FlightOffer; travelers: number; drive?: FlightTrends['drive_minutes']; from?: string; to?: string
}) {
  const [expired] = useState(() => Date.parse(offer.expires_at) < Date.now())
  const tags = offer.tags.filter((t) => TAG[t])
  const leave = drive?.origin?.[offer.outbound.origin], land = drive?.destination?.[offer.outbound.destination]
  const drives = [
    leave != null && leave >= NOTABLE_DRIVE_MIN && `Leaves from ${offer.outbound.origin} · ≈ ${Math.round(leave)} min from ${from ?? 'home'}`,
    land != null && land >= NOTABLE_DRIVE_MIN && `Lands at ${offer.outbound.destination} · ≈ ${Math.round(land)} min drive to ${to ?? 'the city'}`,
  ].filter(Boolean)
  return (
    <a href={googleFlightsUrl(offer, travelers)} {...external}
      aria-label={`Book ${offer.outbound.origin} to ${offer.outbound.destination}, ${money(offer.total_amount)}, on Google Flights (opens in a new tab)`}
      className={`${cardLink} group hover:-translate-y-0.5 hover:border-sky-300/50 focus-visible:ring-sky-300/40 ${expired ? 'opacity-50' : ''}`}>
      {(tags.length > 0 || expired) && (
        <div className="mb-3 flex flex-wrap gap-2">
          {tags.map((t) => <span key={t} className="rounded-full bg-sky-300/15 px-2.5 py-0.5 text-[11px] font-medium text-sky-200">{TAG[t]}</span>)}
          {expired && <span className="rounded-full bg-white/10 px-2.5 py-0.5 text-[11px] text-slate-300">Price expired</span>}
        </div>
      )}
      <div className="grid gap-3">
        <Leg slice={offer.outbound} />
        {offer.inbound && <Leg slice={offer.inbound} />}
      </div>
      {drives.map((d) => <p key={String(d)} className="mt-3 text-xs text-amber-200/90">{d}</p>)}
      <div className="mt-4 flex items-center justify-between border-t border-white/10 pt-3">
        <span className="text-sm text-sky-200 transition group-hover:text-white">Book on Google Flights <span aria-hidden>↗</span></span>
        <span className="font-mono text-xl font-semibold text-white">{money(offer.total_amount)}</span>
      </div>
    </a>
  )
}

function Leg({ slice }: { slice: FlightSlice }) {
  return (
    <div className="grid grid-cols-[auto_1fr_auto] items-center gap-3">
      <div>
        <div className="font-mono text-lg text-white">{clock(slice.depart_at)}</div>
        <div className="text-xs text-slate-400">{slice.origin} · {day(slice.depart_at)}</div>
      </div>
      <div className="text-center">
        <div className="text-[11px] text-slate-400">{duration(slice.duration_min)}</div>
        <div className="relative my-1 h-px bg-gradient-to-r from-sky-300/20 via-sky-300 to-sky-300/20">
          {Array.from({ length: slice.stops }, (_, k) => (
            <span key={k} className="absolute top-1/2 size-1.5 -translate-y-1/2 rounded-full bg-amber-300"
              style={{ left: `${((k + 1) / (slice.stops + 1)) * 100}%` }} />
          ))}
        </div>
        <div className="truncate text-[11px] text-slate-400">
          {slice.stops ? `${slice.stops} stop${slice.stops > 1 ? 's' : ''}` : 'Nonstop'} · {slice.carriers.join(', ')}
        </div>
      </div>
      <div className="text-right">
        <div className="font-mono text-lg text-white">
          {clock(slice.arrive_at)}{nextDay(slice.depart_at, slice.arrive_at) && <sup className="text-amber-300"> +1</sup>}
        </div>
        <div className="text-xs text-slate-400">{slice.destination}</div>
      </div>
    </div>
  )
}

function HotelCard({ hotel, href, active, onHover }: {
  hotel: HotelPick; href: string; active: boolean; onHover?: (id: string | null) => void
}) {
  return (
    <a id={`hotel-${hotel.hotel_id}`} href={href} {...external}
      aria-label={`Book ${hotel.name ?? 'this hotel'}, ${money(hotel.total_price)} total, on Booking.com (opens in a new tab)`}
      onMouseEnter={() => onHover?.(hotel.hotel_id)} onMouseLeave={() => onHover?.(null)}
      onFocus={() => onHover?.(hotel.hotel_id)} onBlur={() => onHover?.(null)}
      className={`${cardLink} group flex scroll-mt-24 gap-4 hover:-translate-y-0.5 hover:border-amber-300/50 focus-visible:ring-amber-300/40
        ${active ? 'outline-2 outline-amber-300/70' : ''}`}>
      <div className="grid size-14 shrink-0 place-items-center rounded-2xl bg-gradient-to-br from-amber-300/30 to-fuchsia-400/20 font-mono text-lg font-bold text-amber-200">
        {hotel.rating != null ? hotel.rating.toFixed(1) : '—'}
      </div>
      <div className="min-w-0 flex-1">
        <span className="text-[11px] font-semibold tracking-wider text-amber-200/80 uppercase">{ROLE[hotel.role]}</span>
        <h4 className="line-clamp-2 font-medium text-white">{hotel.name ?? 'Hotel'}</h4>
        <p className="text-xs text-slate-400">
          {hotel.address ? `${hotel.address} · ` : ''}{hotel.distance_km.toFixed(1)} km from center · {money(hotel.per_night)}/night
        </p>
        {hotel.preference_why && <p className="mt-1 text-xs text-sky-200/80">{hotel.preference_why}</p>}
        {!!hotel.matched_amenities?.length && (
          <div className="mt-2 flex flex-wrap gap-1">
            {hotel.matched_amenities.map((a) => <span key={a} className="rounded-full bg-white/10 px-2 py-0.5 text-[10px] text-slate-200">{a}</span>)}
          </div>
        )}
        <span className="mt-2 inline-block text-sm text-amber-200 transition group-hover:text-white">Book on Booking.com <span aria-hidden>↗</span></span>
      </div>
      <div className="text-right">
        <div className="font-mono text-lg font-semibold text-white">{money(hotel.total_price)}</div>
        <div className="text-[11px] text-slate-400">total stay</div>
      </div>
    </a>
  )
}
