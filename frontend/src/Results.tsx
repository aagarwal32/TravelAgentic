import { AnimatePresence, motion, useReducedMotion } from 'motion/react'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { AirlineLogo } from './AirlineLogo.tsx'
import { bookingUrl, googleFlightsUrl } from './bookingLinks.ts'
import { FareChart } from './FareChart.tsx'
import { fareFacts } from './fareFacts.ts'
import { staysByNights } from './editTrip.ts'
import { hotelDetails, type HotelDetails, type HotelRoom, type Stay } from './hotels.ts'
import { ArrowButton, Modal } from './Modal.tsx'
import { clock, day, duration, money, nextDay } from './format.ts'
import { recommendedOffer, type FlightOffer, type FlightOffers, type FlightSlice, type FlightTrends, type HotelOptions, type HotelPick, type Place, type TripResponse } from './types.ts'

const TAG: Record<string, string> = {
  cheapest: 'Cheapest', fastest: 'Fastest', best_balance: 'Best balance',
  alternative_airport: 'Other airport', home_airport: 'Your airport',
}
const ROLE: Record<HotelPick['role'], string> = { cheapest: 'Best price', better_value: 'Best value', upscale: 'Treat yourself',
  other: 'Another option', more: 'Another option', over_budget: 'Over budget' }
// Hotels shown before "Show all" (the backend sends up to 10: its picks first, then more).
// The map greys the pins of the rest (App.tsx).
export const HOTELS_SHOWN = 5

const rise = (i: number) => ({
  initial: { opacity: 0, y: 24 }, animate: { opacity: 1, y: 0 },
  transition: { delay: 0.15 + i * 0.12, duration: 0.6, ease: [0.22, 1, 0.36, 1] as const },
})

type Props = {
  trip: TripResponse
  activeHotel?: string | null
  selectedHotel?: string | null // clicked: outlined, and the map is close up on it
  openHotel?: string | null // its card is expanded with details (stays open after a click elsewhere)
  onHotelHover?: (id: string | null) => void
  onHotelSelect?: (id: string) => void // select and expand it (closing any other)
  onHotelDeselect?: () => void // a click outside: back to the overview, the card stays open
  onHotelClose?: () => void // Minimize
  shownFlight?: string // offer_id of the route on the map (the recommended one by default)
  shownLeg?: 'outbound' | 'inbound' // which of its flights the map shows
  onShowFlight?: (offerId: string, leg?: 'outbound' | 'inbound') => void
  // After Search hotels the plan shows in two parts: its flights where they were ('plan'), and
  // the hotels under the Search hotels step ('hotels'). Otherwise, everything together.
  part?: 'plan' | 'hotels'
}

export function Results({ trip, activeHotel, selectedHotel, openHotel, onHotelHover, onHotelSelect, onHotelDeselect, onHotelClose, shownFlight, shownLeg, onShowFlight, part }: Props) {
  const { flight_trends: trends, flight_offers: offers, hotel_options: hotels } = trip.results
  const to = trip.constraints.destination_place as Place | undefined
  const budget = trip.constraints.budget as number | undefined
  const picks = hotels?.status === 'ok' ? hotels.picks ?? [] : []
  const travelers = (trip.constraints.travelers as number | undefined) ?? 1
  const where = to ? `${to.city}, ${to.state}` : ''
  // The recommended flight leads, then the rest cheapest first; the budget counts the
  // recommended one, as the hotel budget does
  const shortlist = offers?.status === 'ok' ? offers.shortlist ?? [] : []
  const recommended = recommendedOffer(offers)
  const flightCost = recommended?.total_amount
  const ordered = recommended ? [recommended, ...shortlist.filter((o) => o !== recommended)] : []
  const [allFlights, setAllFlights] = useState(false)
  const flights = allFlights ? ordered : ordered.slice(0, FLIGHTS_SHOWN)
  const [allHotels, setAllHotels] = useState(false)
  // A hotel opened from the map stays in the list even when it's past the first few
  const shownHotels = allHotels ? picks : picks.filter((h, k) => k < HOTELS_SHOWN || h.hotel_id === openHotel)
  let i = 0
  const plan = part !== 'hotels', hotelPart = part !== 'plan'

  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-4">
      {plan && <>
      <motion.header {...rise(i++)} className="px-1">
        <p className="text-[10px] font-semibold tracking-[0.25em] text-sky-200/70 uppercase">Your trip is ready</p>
        <h2 className="text-3xl font-semibold leading-tight tracking-tight text-white">
          {to ? <>Off to <span className="text-sky-200">{to.city}</span></> : 'Your trip'}
        </h2>
        {hotels?.checkin && <p className="text-sm text-slate-300">{day(hotels.checkin)} → {day(hotels.checkout)}</p>}
      </motion.header>

      {budget && <motion.div {...rise(i++)}><BudgetBar budget={budget} flight={flightCost} hotel={picks[0]?.total_price} /></motion.div>}

      {trends && trends.status === 'ok' && <motion.div {...rise(i++)}><FareInsight trends={trends} offers={offers} travelers={travelers} chartKey={trip.id} homeCode={trends.search_airports?.origin[0]} /></motion.div>}

      {offers && (
        <motion.section {...rise(i++)} aria-label="Flights" className="grid grid-cols-[minmax(0,1fr)] gap-3">
          <SectionTitle>Flights</SectionTitle>
          <FlightNotices offers={offers} />
          {flights.length ? flights.map((o) => <FlightCard key={o.offer_id} offer={o} travelers={travelers} drive={trends?.drive_minutes}
              from={(trip.constraints.origin_place as Place | undefined)?.city} to={to?.city} recommended={o === recommended}
              shown={o.offer_id === (shownFlight ?? recommended?.offer_id)} shownLeg={shownLeg}
              onShow={(leg) => onShowFlight?.(o.offer_id, leg)} />)
            : <Empty>{offers.reason ?? 'No flights found for these dates.'}</Empty>}
          {ordered.length > FLIGHTS_SHOWN && (
            <button type="button" onClick={() => setAllFlights((all) => !all)}
              className="justify-self-start rounded-full px-4 py-2 text-sm text-sky-200 transition hover:bg-white/10 hover:text-white">
              {allFlights ? 'Show fewer flights' : `Show all ${ordered.length} flights`}
            </button>
          )}
          <WhyTheseFlights trends={trends} offers={offers} />
        </motion.section>
      )}
      </>}

      {hotelPart && hotels && (
        <motion.section {...rise(i++)} aria-label="Hotels" className="grid grid-cols-[minmax(0,1fr)] gap-3">
          <SectionTitle aside={hotels.sandbox ? 'Sandbox prices' : undefined}>Where to stay</SectionTitle>
          <HotelNotices hotels={hotels} />
          {picks.length ? shownHotels.map((h) => (
            <HotelCard key={h.hotel_id} hotel={h} href={bookingUrl(h, where, hotels, travelers)}
              active={activeHotel === h.hotel_id} open={openHotel === h.hotel_id} selected={selectedHotel === h.hotel_id}
              onHover={onHotelHover} onOpen={() => onHotelSelect?.(h.hotel_id)} onDeselect={() => onHotelDeselect?.()}
              onClose={() => onHotelClose?.()}
              stay={{ checkin: hotels.checkin, checkout: hotels.checkout, adults: travelers, rooms: hotels.rooms ?? 1 }}
              wanted={(trip.constraints.hotel_amenities as string[] | undefined) ?? []} />
          ))
            : <Empty>{hotels.status === 'skipped' && !trip.constraints.trip_nights && staysByNights(trip.constraints)
              ? 'Hotels weren’t searched: the trip has no number of nights. Use Search hotels below to add them.'
              : hotels.reason ?? 'No hotels fit this budget.'}</Empty>}
          {picks.length > HOTELS_SHOWN && (
            <button type="button" onClick={() => setAllHotels((all) => !all)}
              className="justify-self-start rounded-full px-4 py-2 text-sm text-sky-200 transition hover:bg-white/10 hover:text-white">
              {allHotels ? 'Show fewer hotels' : `Show all ${picks.length} hotels`}
            </button>
          )}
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

// Charts that have drawn in once this page load (by trip): opening one again just shows it.
// In memory only, so a reload draws it again.
const drawnCharts = new Set<string>()

// The fare card: what the fares mean for this trip in a sentence or two, with the fare
// history behind a button (UI feedback 6: the quarterly averages aren't prices for these
// dates, so they're there for whoever wants them, not in the way)
function FareInsight({ trends, offers, travelers, chartKey, homeCode }: {
  trends: FlightTrends; offers?: FlightOffers; travelers: number; chartKey: string; homeCode?: string
}) {
  const fits = trends.budget_check?.fits
  const facts = fareFacts(trends, offers, travelers)
  const reduce = useReducedMotion()
  const [open, setOpen] = useState(false)
  const [draw, setDraw] = useState(false) // decided when it opens: only the first time
  const hasChart = !!trends.chart?.series.some((s) => s.values.some((v) => v != null))
  const toggle = () => {
    if (!open) { setDraw(!reduce && !drawnCharts.has(chartKey)); drawnCharts.add(chartKey) }
    setOpen(!open)
  }
  return (
    <div className="glass grid gap-4 rounded-3xl p-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        {hasChart ? (
          <button type="button" onClick={toggle} aria-expanded={open} aria-controls="fare-chart"
            className="flex items-center gap-2 rounded-full border border-white/15 py-1.5 pr-4 pl-3 text-sm font-medium text-slate-100 transition
              hover:border-white/30 hover:bg-white/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300/50
              aria-expanded:bg-white/10">
            {/* A line graph: axes and a rising line */}
            <svg aria-hidden viewBox="0 0 20 20" className="size-4 text-sky-300" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
              <path d="M3 3v14h14" />
              <path d="m6 12.5 3.2-3.5 2.6 2.4L16 6.5" />
            </svg>
            {open ? 'Hide fare chart' : 'Display fare chart'}
          </button>
        ) : <p className="text-sm text-slate-300">Fares on this route</p>}
        {fits != null && (
          <span className={`rounded-full px-3 py-1 text-xs font-medium ${fits ? 'bg-emerald-400/15 text-emerald-300' : 'bg-rose-400/15 text-rose-300'}`}>
            {fits ? 'Fits your budget' : 'Tight for your budget'}
          </span>
        )}
      </div>
      {/* Opening grows the card, then the chart draws in; hiding is quick */}
      <AnimatePresence initial={false}>
        {open && (
          <motion.div id="fare-chart" key="chart" className="-my-2 overflow-hidden py-2"
            initial={{ height: 0, opacity: 0 }} animate={{ height: 'auto', opacity: 1, transition: { duration: 0.3, ease: [0.22, 1, 0.36, 1] } }}
            exit={{ height: 0, opacity: 0, transition: { duration: 0.12, ease: 'easeIn' } }}>
            <FareChart trends={trends} homeCode={homeCode} draw={draw} />
            {trends.chart && <p className="mt-2 text-[10px] text-slate-500">Average each-way fare by quarter, {trends.chart.years} (DOT)</p>}
          </motion.div>
        )}
      </AnimatePresence>
      {facts.length > 0 && (
        <ul className="grid gap-2 text-sm">
          {facts.map((f) => (
            <li key={f.text} className="flex gap-2.5 text-slate-200">
              <span aria-hidden className={`mt-[7px] size-1.5 shrink-0 rounded-full ${
                f.tone === 'good' ? 'bg-emerald-300' : f.tone === 'bad' ? 'bg-amber-300' : 'bg-slate-400'}`} />
              {f.text}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

const FLIGHTS_SHOWN = 3
const KIND: Record<string, string> = { home: 'Your airports', alternative: 'Cheaper airport', near_miss: 'Near miss', hub: 'Nearby hub' }

const Notice = ({ children, tone = 'amber' }: { children: ReactNode; tone?: 'amber' | 'slate' }) => (
  <div className={`rounded-2xl border px-4 py-3 text-sm ${tone === 'amber'
    ? 'border-amber-300/25 bg-amber-300/10 text-amber-100' : 'border-white/10 bg-white/5 text-slate-300'}`}>{children}</div>
)

// What the flight search couldn't do as asked: the stop limit, airlines it can't see
function FlightNotices({ offers }: { offers: FlightOffers }) {
  return <>
    {offers.stops_relaxed && <Notice>No flights fit your stop limit, so these have the fewest stops found.</Notice>}
    {offers.coverage?.map((note) => (
      <Notice key={note.route + note.airline_code}>
        {note.airline} carries {Math.round(note.market_share * 100)}% of passengers on {note.airports}, but none of
        its flights came back; our flight provider may not sell it. Check{' '}
        {note.airline_url && <><a href={note.airline_url} {...external} className="underline hover:text-white">{note.airline}</a> or </>}
        <a href={note.google_flights_url} {...external} className="underline hover:text-white">Google Flights</a>.
      </Notice>
    ))}
  </>
}

// The airports trends weighed and every search the agent ran, so the user sees what was tried
function WhyTheseFlights({ trends, offers }: { trends?: FlightTrends; offers: FlightOffers }) {
  const options = trends?.status === 'ok' ? trends.options ?? [] : []
  const searches = offers.searches ?? []
  if (!options.length && !searches.length) return null
  return (
    <details className="glass rounded-2xl p-4 text-sm text-slate-300 [&_summary]:cursor-pointer">
      <summary className="text-slate-200">How I searched ({searches.length} searches)</summary>
      {options.length > 0 && (
        <ul className="mt-3 grid gap-1.5">
          {options.map((o) => (
            <li key={o.side + (o.kind ?? '') + o.airports.join()}>
              <span className="text-slate-100">{KIND[o.kind ?? (o.suggested ? 'alternative' : 'near_miss')]}:</span>{' '}
              {o.airports[0]} ({o.route}), {Math.round(o.distance_km)} km away
              {o.avg_fare != null ? `, usually ${money(o.avg_fare)} each way` : ', no recent fare history'}
              {o.savings_each_way != null && o.savings_each_way > 0 ? ` (${money(o.savings_each_way)} less)` : ''}
            </li>
          ))}
        </ul>
      )}
      {searches.length > 0 && (
        <ol className="mt-3 grid gap-1 font-mono text-xs">
          {searches.map((q, k) => (
            <li key={k} className={q.offers ? 'text-slate-300' : 'text-slate-500'}>
              {q.origin}→{q.destination} {day(q.depart_date)}{q.return_date ? `–${day(q.return_date)}` : ''} · {KIND[q.kind] ?? q.kind} ·{' '}
              {q.error ? 'failed' : q.offers ? `${q.offers} offers from ${money(q.cheapest_total)}` : 'no flights'}
            </li>
          ))}
        </ol>
      )}
    </details>
  )
}

const AREA: Record<string, (name: string) => string> = {
  used: (name) => `Hotels near ${name}; distances are from there.`,
  not_found: (name) => `Couldn’t find ${name}, so these are near the city center.`,
  too_far: (name) => `${name} is too far from the destination, so these are near the city center.`,
  lookup_failed: (name) => `Couldn’t look up ${name} right now, so these are near the city center.`,
  over_budget: (name) => `Nothing near ${name} fits the budget, so these are near the city center.`,
  no_hotels: (name) => `No hotels found near ${name}, so these are near the city center.`,
}

// Where the hotel search looked and what it couldn't match
// A hotel's review score (LiteAPI's 0–10), colored by how good it is, with a word so the
// color isn't the only signal: 8+ Great (green), 6–7.9 Okay (yellow), below 6 Poor (red)
const RATING_TONES = {
  great: { word: 'Great', cls: 'bg-emerald-400/15 text-emerald-200 ring-emerald-300/30 light:bg-[#dcfce7] light:text-[#166534] light:ring-[#86efac]' },
  okay: { word: 'Okay', cls: 'bg-amber-300/15 text-amber-200 ring-amber-300/30 light:bg-[#fef3c7] light:text-[#92400e] light:ring-[#fcd34d]' },
  poor: { word: 'Poor', cls: 'bg-rose-400/15 text-rose-200 ring-rose-300/30 light:bg-[#ffe4e6] light:text-[#9f1239] light:ring-[#fda4af]' },
}
// The hotel's key photo down the card's left side; gone if it fails to load
function Thumbnail({ url, className }: { url: string; className: string }) {
  const [failed, setFailed] = useState(false)
  if (failed) return null
  return <img src={url} alt="" loading="lazy" onError={() => setFailed(true)}
    className={`min-h-24 shrink-0 object-cover ${className}`} />
}

function RatingPill({ rating }: { rating: number | null }) {
  if (rating == null) return null
  const tone = RATING_TONES[rating >= 8 ? 'great' : rating >= 6 ? 'okay' : 'poor']
  return (
    <span title={`Review score ${rating.toFixed(1)} of 10: ${tone.word.toLowerCase()}`}
      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold ring-1 ${tone.cls}`}>
      <span className="font-mono">{rating.toFixed(1)}</span><span>{tone.word}</span>
    </span>
  )
}

function HotelNotices({ hotels }: { hotels: HotelOptions }) {
  const area = hotels.area
  const picks = hotels.picks ?? []
  const fits = picks.filter((p) => p.preference_fit).length
  const left = hotels.hotel_budget ?? 0
  return <>
    {hotels.over_budget && picks.length > 0 && (
      <Notice>{hotels.budget_set ? `No hotel fits your ${money(left)} hotel budget`
        : left > 0 ? `No hotel fits the ${money(left)} left for hotels` : 'Nothing is left in the budget for hotels'}, so
        these are the cheapest found. Check their exact room prices, or raise the hotel budget with Edit hotel search.</Notice>
    )}
    {area && <Notice tone={area.status === 'used' ? 'slate' : 'amber'}>{AREA[area.status]?.(area.name ?? area.query)}</Notice>}
    {hotels.preferences_used && picks.length > 0 && (
      <Notice tone="slate">{fits ? `${fits} of these fit your hotel wishes (noted on each).` : 'None of these clearly fit your hotel wishes.'}</Notice>
    )}
    {hotels.preferences_error && <Notice>Couldn’t check your hotel wishes this time, so these are ranked on price and rating.</Notice>}
    {!!hotels.unmet_hard?.length && <Notice>No hotel nearby lists {hotels.unmet_hard.join(', ')}.</Notice>}
    {!!hotels.unknown_amenities?.length && <Notice tone="slate">Couldn’t search for {hotels.unknown_amenities.join(', ')}.</Notice>}
    {hotels.rating_floor_applied && <Notice tone="slate">Hotels rated below 5 were left out.</Notice>}
  </>
}
const external = { target: '_blank', rel: 'noopener noreferrer' }

// A drive this long is worth pointing out: the flight leaves from or lands somewhere
// noticeably far from the city (e.g. Fort Lauderdale for Miami)
const NOTABLE_DRIVE_MIN = 20

// A card selects (shows on the map) when clicked anywhere; only the "Book on" text is a link.
// The recommended card is tinted light blue, the cheapest green.
// Each flight (going, and coming back) leads with its airline's logo. Hovering a flight's route
// line and clicking it shows that flight on the map: the departure blue, the return red.
function FlightCard({ offer, travelers, drive, from, to, recommended, shown, shownLeg, onShow }: {
  offer: FlightOffer; travelers: number; drive?: FlightTrends['drive_minutes']; from?: string; to?: string
  recommended?: boolean; shown?: boolean; shownLeg?: 'outbound' | 'inbound'; onShow?: (leg?: 'outbound' | 'inbound') => void
}) {
  const [expired] = useState(() => Date.parse(offer.expires_at) < Date.now())
  const tags = offer.tags.filter((t) => TAG[t])
  const leave = drive?.origin?.[offer.outbound.origin], land = drive?.destination?.[offer.outbound.destination]
  const drives = [
    leave != null && leave >= NOTABLE_DRIVE_MIN && `Leaves from ${offer.outbound.origin} · ≈ ${Math.round(leave)} min from ${from ?? 'home'}`,
    land != null && land >= NOTABLE_DRIVE_MIN && `Lands at ${offer.outbound.destination} · ≈ ${Math.round(land)} min drive to ${to ?? 'the city'}`,
  ].filter(Boolean)
  const tint = recommended ? 'bg-sky-300/12 ring-1 ring-inset ring-sky-300/45'
    : offer.tags.includes('cheapest') ? 'bg-emerald-400/10 ring-1 ring-inset ring-emerald-300/40' : ''
  return (
    <div onClick={() => onShow?.()} className={`glass block rounded-3xl px-4 py-3.5 transition relative cursor-pointer hover:-translate-y-0.5 ${expired ? 'opacity-50' : ''}
      ${shown ? 'outline-2 outline-white/70 light:outline-sky-300' : ''}`}>
      {tint && <span aria-hidden className={`pointer-events-none absolute inset-0 rounded-3xl ${tint}`} />}
      <div className="relative">
        {(tags.length > 0 || expired || recommended) && (
          <div className="mb-2.5 flex flex-wrap gap-2">
            {recommended && <span className="rounded-full bg-sky-300 px-2.5 py-0.5 text-[11px] font-semibold text-slate-950">Recommended</span>}
            {tags.map((t) => (
              <span key={t} className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ${t === 'cheapest'
                ? 'bg-emerald-400/20 text-emerald-200' : 'bg-sky-300/15 text-sky-200'}`}>{TAG[t]}</span>
            ))}
            {expired && <span className="rounded-full bg-white/10 px-2.5 py-0.5 text-[11px] text-slate-300">Price expired</span>}
          </div>
        )}
        <div className="grid gap-2.5">
          <Leg slice={offer.outbound} onShow={() => onShow?.('outbound')}
            active={shown && (shownLeg !== 'inbound' || !offer.inbound)} label="departure" />
          {offer.inbound && <Leg slice={offer.inbound} returning onShow={() => onShow?.('inbound')}
            active={shown && shownLeg === 'inbound'} label="return" />}
        </div>
        {drives.map((d) => <p key={String(d)} className="mt-2.5 text-xs text-amber-200/90 light:text-[#475569]">{d}</p>)}
        <div className="mt-3 flex items-center justify-between gap-3 border-t border-white/10 pt-2.5">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <a href={googleFlightsUrl(offer, travelers)} {...external} onClick={(e) => e.stopPropagation()}
              aria-label={`Book ${offer.outbound.origin} to ${offer.outbound.destination}, ${money(offer.total_amount)}, on Google Flights (opens in a new tab)`}
              className="text-sm text-sky-200 underline-offset-4 transition hover:text-white hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300/50">
              Book on Google Flights <span aria-hidden>↗</span>
            </a>
            <button type="button" aria-pressed={shown} onClick={(e) => { e.stopPropagation(); onShow?.() }}
              className="text-xs text-slate-400 transition hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300/50">
              {shown ? 'On the map' : 'Show on map'}
            </button>
          </div>
          <span className="font-mono text-xl font-semibold text-white">{money(offer.total_amount)}</span>
        </div>
      </div>
    </div>
  )
}

function Leg({ slice, returning, active, label, onShow }: {
  slice: FlightSlice; returning?: boolean; active?: boolean; label: string; onShow: () => void
}) {
  const via = slice.connections?.map((v) => v.airport).join(', ')
  const tone = returning ? 'from-rose-300/20 via-rose-300 to-rose-300/20' : 'from-sky-300/20 via-sky-300 to-sky-300/20'
  return (
    // Fixed columns, so a round trip's two route lines line up
    <div className="grid grid-cols-[auto_8.25rem_minmax(0,1fr)_3.75rem] items-center gap-2.5">
      <AirlineLogo name={slice.carriers[0]} url={slice.logos?.[slice.carriers[0]]} />
      <div className="min-w-0">
        <div className="font-mono text-base leading-tight text-white">{clock(slice.depart_at)}</div>
        <div className="truncate text-[11px] text-slate-400">{slice.origin} · {day(slice.depart_at)}</div>
      </div>
      <button type="button" onClick={(e) => { e.stopPropagation(); onShow() }} aria-pressed={active}
        aria-label={`Show the ${label} route on the map`} title={`Show the ${label} route on the map`}
        className={`group/route min-w-0 rounded-xl px-1.5 py-1 text-center transition hover:bg-white/[0.07]
          focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300/50 ${active ? 'bg-white/[0.06]' : ''}`}>
        <div className="text-[10px] text-slate-400">{duration(slice.duration_min)}</div>
        {/* One height always (2px), drawn at half thickness until hovered or shown, so hovering
            doesn't move anything on the card */}
        <div className={`relative my-1 h-0.5 bg-gradient-to-r transition-transform ${tone} ${active ? '' : 'scale-y-50 group-hover/route:scale-y-100'}`}>
          {Array.from({ length: slice.stops }, (_, k) => (
            <span key={k} className="absolute top-1/2 size-1.5 -translate-y-1/2 rounded-full bg-amber-300"
              style={{ left: `${((k + 1) / (slice.stops + 1)) * 100}%` }} />
          ))}
        </div>
        <div className="truncate text-[10px] text-slate-400">
          {slice.stops ? `${slice.stops} stop${slice.stops > 1 ? 's' : ''}${via ? ` (${via})` : ''}` : 'Nonstop'} · {[...new Set(slice.carriers)].join(', ')}
        </div>
      </button>
      <div className="text-right">
        <div className="font-mono text-base leading-tight text-white">
          {clock(slice.arrive_at)}{nextDay(slice.depart_at, slice.arrive_at) && <sup className="text-amber-300"> +1</sup>}
        </div>
        <div className="text-[11px] text-slate-400">{slice.destination}</div>
      </div>
    </div>
  )
}


// Hovering highlights the hotel's pin. Clicking selects it (outline, map close up) and opens
// its card in place with the details, closing any other open card. A click outside or Esc
// only deselects (the map goes back to the hotels; the card stays open); clicking the card
// again selects it again; Minimize closes it. Only "Book on" is a link.
function HotelCard({ hotel, href, active, open, selected, onHover, onOpen, onDeselect, onClose, stay, wanted }: {
  hotel: HotelPick; href: string; active: boolean; open: boolean; selected: boolean
  onHover?: (id: string | null) => void; onOpen: () => void; onDeselect: () => void; onClose: () => void
  stay: Stay; wanted: string[]
}) {
  const card = useRef<HTMLDivElement>(null)
  const deselect = useRef(onDeselect)
  useEffect(() => { deselect.current = onDeselect })
  useEffect(() => {
    if (!selected) return
    // Another hotel card selects that one instead, so only clicks outside every card deselect
    // A photo or room dialog opened from the card isn't "outside": closing it keeps the hotel
    const outside = (e: PointerEvent) => {
      if (!(e.target as Element).closest?.('[data-hotel-card], [data-modal]')) deselect.current()
    }
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape' && !document.querySelector('[data-modal]')) deselect.current() }
    document.addEventListener('pointerdown', outside)
    document.addEventListener('keydown', esc)
    return () => { document.removeEventListener('pointerdown', outside); document.removeEventListener('keydown', esc) }
  }, [selected])
  useEffect(() => {
    if (open) card.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
  }, [open])
  return (
    <motion.div ref={card} id={`hotel-${hotel.hotel_id}`} data-hotel-card layout transition={{ layout: { duration: 0.35, ease: [0.22, 1, 0.36, 1] } }}
      onClick={() => { if (!selected) onOpen() }}
      onMouseEnter={() => onHover?.(hotel.hotel_id)} onMouseLeave={() => onHover?.(null)}
      className={`glass relative block scroll-mt-24 rounded-3xl p-5 transition-shadow ${open ? 'z-10 shadow-[0_24px_60px_rgba(0,0,0,0.55)]' : 'hover:-translate-y-0.5'}
        ${selected ? 'outline-2 outline-amber-300/70 light:outline-amber-300' : `cursor-pointer ${active ? 'outline-2 outline-amber-300/40 light:outline-amber-300/70' : ''}`}`}>
      <div className="flex gap-4">
        {/* The key photo fills the card's left side (to its edges; open, down to the details) */}
        {hotel.photo && <Thumbnail url={hotel.photo}
          className={`-mt-5 -ml-5 w-28 self-stretch ${open ? 'rounded-tl-3xl rounded-br-2xl' : '-mb-5 rounded-l-3xl'}`} />}
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <RatingPill rating={hotel.rating} />
            <span className="text-[11px] font-semibold tracking-wider text-amber-200/80 uppercase light:text-[#64748b]">{ROLE[hotel.role]}</span>
          </div>
          <h4 className="line-clamp-2 font-medium text-white">{hotel.name ?? 'Hotel'}</h4>
          <p className="text-xs text-slate-400">
            {hotel.address ? `${hotel.address} · ` : ''}{hotel.distance_km.toFixed(1)} km from center · {money(hotel.per_night)}/night
          </p>
          {hotel.preference_why && <p className="mt-1 text-xs text-sky-200/80">{hotel.preference_why}</p>}
          {!open && !!(hotel.matched_amenities?.length || hotel.missing_amenities?.length) && (
            <div className="mt-2 flex flex-wrap gap-1">
              {hotel.matched_amenities?.map((a) => <span key={a} className="rounded-full bg-white/10 px-2 py-0.5 text-[10px] text-slate-200">{a}</span>)}
              {hotel.missing_amenities?.map((a) => (
                <span key={a} className="rounded-full border border-white/10 px-2 py-0.5 text-[10px] text-slate-500 line-through" title={`Doesn't list ${a}`}>{a}</span>
              ))}
            </div>
          )}
          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1">
            <a href={href} {...external} onClick={(e) => e.stopPropagation()}
              aria-label={`Book ${hotel.name ?? 'this hotel'}, ${money(hotel.total_price)} total, on Booking.com (opens in a new tab)`}
              className="text-sm text-amber-200 underline-offset-4 transition hover:text-white hover:underline light:text-[#0369a1] light:hover:text-[#075985] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-300/50">
              Book on Booking.com <span aria-hidden>↗</span>
            </a>
            <button type="button" aria-expanded={open} onClick={(e) => { e.stopPropagation(); if (open) onClose(); else onOpen() }}
              className="text-xs text-slate-400 transition hover:text-white focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-300/50">
              {open ? 'Minimize' : 'Details & map'}
            </button>
          </div>
        </div>
        <div className="text-right">
          <div className="font-mono text-lg font-semibold text-white">{money(hotel.total_price)}</div>
          <div className="text-[11px] text-slate-400">total stay</div>
        </div>
      </div>
      {open && (
        <button type="button" onClick={(e) => { e.stopPropagation(); onClose() }} aria-label="Minimize hotel details"
          className="absolute -top-2 -right-2 grid size-7 place-items-center rounded-full bg-slate-900 text-sm text-slate-200 ring-1 ring-white/20 transition hover:text-white">
          –
        </button>
      )}
      <AnimatePresence initial={false}>
        {open && (
          <motion.div key="details" initial={{ opacity: 0, height: 0 }} animate={{ opacity: 1, height: 'auto' }} exit={{ opacity: 0, height: 0 }}
            transition={{ duration: 0.3 }} className="overflow-hidden">
            <HotelMore hotel={hotel} stay={stay} wanted={wanted} />
          </motion.div>
        )}
      </AnimatePresence>
    </motion.div>
  )
}

// The expanded part of a hotel card: photos, description, amenities, times, rooms
function HotelMore({ hotel, stay, wanted }: { hotel: HotelPick; stay: Stay; wanted: string[] }) {
  const [details, setDetails] = useState<HotelDetails | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [more, setMore] = useState(false)
  const [allAmenities, setAllAmenities] = useState(false)
  useEffect(() => {
    let live = true
    hotelDetails(hotel.hotel_id, stay).then((d) => { if (live) setDetails(d) },
      (e) => { if (live) setError(e instanceof Error ? e.message : 'Couldn’t load the hotel.') })
    return () => { live = false }
  // eslint-disable-next-line react-hooks/exhaustive-deps -- one load per opened hotel and stay
  }, [hotel.hotel_id, stay.checkin, stay.checkout, stay.adults, stay.rooms])
  if (error) return <p className="mt-4 text-sm text-rose-200">{error}</p>
  if (!details) return (
    <div className="mt-4 grid gap-2" aria-busy="true" aria-label="Loading hotel details">
      {[90, 75, 60].map((w) => <div key={w} className="h-3 animate-pulse rounded-full bg-white/10" style={{ width: `${w}%` }} />)}
    </div>
  )
  const want = new Set(wanted.map((a) => a.toLowerCase()))
  const isWanted = (a: string) => [...want].some((w) => a.toLowerCase().includes(w))
  const amenities = [...details.amenities].sort((a, b) => Number(isWanted(b)) - Number(isWanted(a)))
  const shownAmenities = allAmenities ? amenities : amenities.slice(0, 14)
  return (
    // minmax(0, 1fr): without it the column grows to the photo strip's full width, and the
    // card (overflow hidden while it opens) cut everything from the photos down at its edge
    <div className="mt-4 grid grid-cols-[minmax(0,1fr)] gap-4 border-t border-white/10 pt-4 text-sm">
      {details.images.length > 0 && <Photos images={details.images} name={hotel.name ?? 'the hotel'} />}
      {details.description && (
        <div>
          <p className={`whitespace-pre-line text-slate-300 ${more ? '' : 'line-clamp-4'}`}>{details.description}</p>
          {details.description.length > 280 && (
            <button type="button" onClick={() => setMore((m) => !m)} className="mt-1 text-xs text-amber-200 hover:text-white light:text-[#0369a1] light:hover:text-[#075985]">
              {more ? 'Less' : 'More'}
            </button>
          )}
        </div>
      )}
      {(details.check_in || details.check_out) && (
        <p className="text-xs text-slate-400">
          {details.check_in && <>Check-in from <b className="text-slate-200">{details.check_in}</b></>}
          {details.check_in && details.check_out && ' · '}
          {details.check_out && <>check-out by <b className="text-slate-200">{details.check_out}</b></>}
        </p>
      )}
      {amenities.length > 0 && (
        <section>
          <h5 className="mb-2 text-[11px] font-semibold tracking-wider text-slate-300 uppercase">Amenities</h5>
          <div className="flex flex-wrap gap-1">
            {shownAmenities.map((a) => (
              <span key={a} className={`rounded-full px-2 py-0.5 text-[11px] ${isWanted(a) ? 'bg-emerald-400/20 text-emerald-100' : 'bg-white/10 text-slate-200'}`}>{a}</span>
            ))}
            {amenities.length > 14 && (
              <button type="button" onClick={() => setAllAmenities((v) => !v)} className="px-2 py-0.5 text-[11px] text-amber-200 hover:text-white light:text-[#0369a1] light:hover:text-[#075985]">
                {allAmenities ? 'Fewer' : `+${amenities.length - 14} more`}
              </button>
            )}
          </div>
        </section>
      )}
      {(details.room_offers.length > 0 || details.room_offers_error) && (
        <section>
          <h5 className="mb-2 text-[11px] font-semibold tracking-wider text-slate-300 uppercase">Rooms for your dates</h5>
          {details.room_offers_error && <p className="text-xs text-slate-400">{details.room_offers_error}</p>}
          {/* One column no wider than the card: a plain grid column grows to the longest room
              name (on one line, before it's cut short), pushing the prices out of the card */}
          <ul className="grid grid-cols-[minmax(0,1fr)] gap-1.5">
            {details.room_offers.map((o, k) => (
              <li key={k} className="flex items-baseline justify-between gap-3 rounded-2xl bg-white/5 px-3 py-2">
                <span className="min-w-0">
                  <span className="line-clamp-2 break-words text-slate-100" title={o.room_name}>{o.room_name || 'Room'}</span>
                  <span className="text-[11px] text-slate-400">
                    {[o.board_type, o.refundable === true ? 'Free cancellation' : o.refundable === false ? 'Non-refundable' : null].filter(Boolean).join(' · ')}
                  </span>
                </span>
                <span className="shrink-0 text-right font-mono text-slate-100">{money(o.total_price)}
                  <span className="block text-[10px] text-slate-400">{money(o.per_night)}/night</span></span>
              </li>
            ))}
          </ul>
          {details.room_offers.some((o) => o.sandbox) && <p className="mt-1 text-[10px] text-slate-500">Sandbox prices: test prices, not bookable.</p>}
        </section>
      )}
      {details.rooms.length > 0 && <RoomTypes rooms={details.rooms} />}
    </div>
  )
}

const MAX_PHOTOS = 30
// The hotel's photos in a strip that scrolls sideways (or with ‹ ›); clicking one opens it
// larger, where ‹ › (or the arrow keys) step through them all
function Photos({ images, name }: { images: string[]; name: string }) {
  const photos = images.slice(0, MAX_PHOTOS)
  const strip = useRef<HTMLDivElement>(null)
  const [ends, setEnds] = useState({ start: true, end: photos.length <= 2 })
  const [shown, setShown] = useState<number | null>(null)
  const measure = () => {
    const el = strip.current
    if (el) setEnds({ start: el.scrollLeft < 4, end: el.scrollLeft + el.clientWidth > el.scrollWidth - 4 })
  }
  useEffect(measure, [photos.length])
  const slide = (dir: number) => strip.current?.scrollBy({ left: dir * strip.current.clientWidth * 0.8, behavior: 'smooth' })
  const step = (dir: number) => setShown((i) => i == null ? i : (i + dir + photos.length) % photos.length)
  return (
    <div className="relative">
      <div ref={strip} onScroll={measure} className="-mx-1 flex snap-x gap-2 overflow-x-auto px-1 pb-1 [scrollbar-width:thin]">
        {photos.map((src, i) => (
          <button key={src} type="button" onClick={() => setShown(i)} aria-label={`Photo ${i + 1} of ${photos.length}: view larger`}
            className="shrink-0 snap-start rounded-2xl focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-300/60">
            <img src={src} alt="" loading="lazy" className="h-24 w-36 rounded-2xl object-cover ring-1 ring-white/10 transition hover:brightness-110" />
          </button>
        ))}
      </div>
      {!ends.start && <ArrowButton dir="prev" label="Earlier photos" onClick={() => slide(-1)} className="absolute top-8 left-1" />}
      {!ends.end && <ArrowButton dir="next" label="More photos" onClick={() => slide(1)} className="absolute top-8 right-1" />}
      {shown != null && (
        <Modal label={`Photos of ${name}`} wide onClose={() => setShown(null)}
          onKeyDown={(e) => { if (e.key === 'ArrowLeft') step(-1); else if (e.key === 'ArrowRight') step(1) }}>
          <div className="relative">
            <img src={photos[shown]} alt={`${name}, photo ${shown + 1} of ${photos.length}`}
              className="mx-auto max-h-[72dvh] w-full rounded-2xl object-contain" />
            {photos.length > 1 && <>
              <ArrowButton dir="prev" label="Previous photo" onClick={() => step(-1)} className="absolute top-1/2 left-2 size-11 -translate-y-1/2" />
              <ArrowButton dir="next" label="Next photo" onClick={() => step(1)} className="absolute top-1/2 right-2 size-11 -translate-y-1/2" />
            </>}
          </div>
          <p className="mt-3 text-center font-mono text-xs text-slate-400" aria-live="polite">{shown + 1} / {photos.length}</p>
        </Modal>
      )}
    </div>
  )
}

const ROOMS_SHOWN = 4
// Room types, one short line each; clicking one opens all its details
function RoomTypes({ rooms }: { rooms: HotelRoom[] }) {
  const [all, setAll] = useState(false)
  const [open, setOpen] = useState<HotelRoom | null>(null)
  const brief = (r: HotelRoom) => [r.size, r.sleeps ? `sleeps ${r.sleeps}` : null, r.beds[0]].filter(Boolean).join(' · ')
  return (
    <section>
      <h5 className="mb-2 text-[11px] font-semibold tracking-wider text-slate-300 uppercase">Room types</h5>
      <ul className="grid grid-cols-[minmax(0,1fr)] gap-1.5">
        {(all ? rooms : rooms.slice(0, ROOMS_SHOWN)).map((r) => (
          <li key={r.name}>
            <button type="button" onClick={() => setOpen(r)}
              className="flex w-full items-center gap-3 rounded-2xl bg-white/5 p-2 pr-3 text-left transition hover:bg-white/10
                focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-amber-300/50">
              {r.photo
                ? <img src={r.photo} alt="" loading="lazy" className="size-11 shrink-0 rounded-xl object-cover ring-1 ring-white/10" />
                : <span aria-hidden className="size-11 shrink-0 rounded-xl bg-white/5" />}
              <span className="min-w-0 flex-1">
                <span className="block truncate text-slate-100">{r.name}</span>
                {brief(r) && <span className="block truncate text-[11px] text-slate-400">{brief(r)}</span>}
              </span>
              <span aria-hidden className="text-slate-500">›</span>
            </button>
          </li>
        ))}
      </ul>
      {rooms.length > ROOMS_SHOWN && (
        <button type="button" onClick={() => setAll((v) => !v)} className="mt-1.5 text-xs text-amber-200 hover:text-white light:text-[#0369a1] light:hover:text-[#075985]">
          {all ? 'Fewer room types' : `All ${rooms.length} room types`}
        </button>
      )}
      {open && (
        <Modal label={open.name} onClose={() => setOpen(null)}>
          {open.photo && <img src={open.photo} alt="" className="mb-4 max-h-64 w-full rounded-2xl object-cover" />}
          <h3 className="pr-10 text-lg font-semibold text-white">{open.name}</h3>
          {brief(open) && <p className="mt-1 text-xs text-slate-400">{[open.size, open.sleeps ? `sleeps ${open.sleeps}` : null, ...open.beds].filter(Boolean).join(' · ')}</p>}
          {open.description && <p className="mt-3 text-sm whitespace-pre-line text-slate-300">{open.description}</p>}
          {open.amenities.length > 0 && (
            <section className="mt-4">
              <h4 className="mb-2 text-[11px] font-semibold tracking-wider text-slate-300 uppercase">In the room</h4>
              <ul className="flex flex-wrap gap-1">
                {open.amenities.map((a) => <li key={a} className="rounded-full bg-white/10 px-2 py-0.5 text-[11px] text-slate-200">{a}</li>)}
              </ul>
            </section>
          )}
        </Modal>
      )}
    </section>
  )
}
