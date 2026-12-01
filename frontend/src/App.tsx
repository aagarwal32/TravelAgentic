import { AnimatePresence, motion } from 'motion/react'
import { useEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from 'react'
import { getTrip, resumeTrip, SignedOut, startTrip, type OnEvent, type OnStep } from './api.ts'
import { me, signOut, type User } from './auth.ts'
import { SignIn } from './SignIn.tsx'
import { Nav } from './Nav.tsx'
import { Account, Explore } from './pages.tsx'
import { usePage } from './router.ts'
import { useMapTheme } from './map/theme.ts'
import { BoardingPass } from './BoardingPass.tsx'
import { applyEdit, describeTrip, editCard, type EditField } from './editTrip.ts'
import { geocode, km, type LngLat } from './map/geo.ts'
import { TripMap, type Scene } from './map/TripMap.tsx'
import { QuestionCard } from './QuestionCard.tsx'
import { Results } from './Results.tsx'
import { Searching } from './Searching.tsx'
import { LivePanel } from './live/LivePanel.tsx'
import { candidateKeys, expand, type Item } from './live/reduce.ts'
import { usePlayback } from './live/usePlayback.ts'
import { money } from './format.ts'
import { recommendedOffer, type Answer, type Option, type Place, type TripResponse } from './types.ts'

const EXAMPLES = [
  'Fly from Chicago to Austin, Feb 12–16 2027, 1 person, $1500',
  'Round-trip drive from Atlanta to Nashville, Jan 15–18 2027, 2 people, $1200',
  'Seattle to Greenville sometime in March',
]

// No CSS filter here: a filter on a parent turns off the glass cards' backdrop blur
// Agent steps after intake; seeing one means the trip is being planned
const PLANNING = new Set(['flight_trends', 'flight_search', 'hotel_search'])

const swap = { initial: { opacity: 0, y: 16 }, animate: { opacity: 1, y: 0 },
  exit: { opacity: 0, y: -12 }, transition: { duration: 0.35 } }

const coords = (p: unknown): LngLat | undefined => {
  const place = p as Place | null | undefined
  return place ? [place.longitude, place.latitude] : undefined
}

export default function App() {
  const [trip, setTrip] = useState<TripResponse | null>(null)
  // undefined while checking the session; null = signed out (the sign-in screen shows)
  const [user, setUser] = useState<User | null | undefined>(undefined)
  const [authNotice, setAuthNotice] = useState<string | null>(null)
  const [page, go] = usePage()
  const [mapTheme, setMapTheme, mapPreset] = useMapTheme() // day/night by US time, or the Account choice
  const day = mapPreset === 'day'
  const onAgent = page === 'agent' || (page === 'login' && !!user)
  const [request, setRequest] = useState('')
  const [answers, setAnswers] = useState<Record<string, Answer>>({})
  const [loading, setLoading] = useState(false)
  const [searching, setSearching] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [step, setStep] = useState(0) // remounts cards on every response, even a repeated card
  const [example, setExample] = useState(0)
  const [found, setFound] = useState<{ card: unknown; list: NonNullable<Scene['choices']> }>()
  const [highlight, setHighlight] = useState<string | null>(null)
  const [editing, setEditing] = useState<EditField | null>(null)
  const [editAnswer, setEditAnswer] = useState<Answer | null>(null)
  const [steps, setSteps] = useState<string[]>([]) // agent steps finished during the current request
  // The agent's progress events for the current request, played back on the map at a
  // readable pace (src/live); the results wait until playback ends
  const [liveItems, setLiveItems] = useState<Item[]>([])
  const playback = usePlayback(liveItems, !loading)
  const [hotelFocus, setHotelFocus] = useState(false)
  const [activeHotel, setActiveHotel] = useState<string | null>(null) // hovered
  const [pinnedHotel, setPinnedHotel] = useState<string | null>(null) // clicked: stays highlighted
  const [shownFlight, setShownFlight] = useState<string | null>(null) // the route on the map; null = recommended

  const pause = trip?.pause ?? null
  const c = trip?.constraints ?? {}
  // The request in flight: reset() aborts it, and a reply from an older run is ignored
  const current = useRef<{ id: number; abort: AbortController | null }>({ id: 0, abort: null })

  // isSearch: this answer is known to start planning; otherwise the first planning step
  // streamed back (e.g. after an edit restates a complete trip) switches to the search view
  async function run(call: (onStep: OnStep, signal: AbortSignal, onEvent: OnEvent) => Promise<TripResponse>, isSearch = false) {
    current.current.abort?.abort()
    const abort = new AbortController()
    const id = current.current.id + 1
    current.current = { id, abort }
    const live = () => current.current.id === id
    setLoading(true)
    setSearching(isSearch)
    setSteps([])
    setLiveItems([])
    setShownFlight(null)
    setPinnedHotel(null)
    setError(null)
    const onEvent: OnEvent = (event) => {
      if (!live()) return
      setLiveItems((items) => [...items, ...expand(event, candidateKeys(items))])
      setSearching(true)
    }
    const onStep: OnStep = (node) => {
      if (!live()) return
      setSteps((done) => [...done, node])
      if (PLANNING.has(node)) setSearching(true)
    }
    try {
      const next = await call(onStep, abort.signal, onEvent)
      if (!live()) return
      setTrip(next)
      remember(next.id)
      setAnswers({})
      setEditing(null)
      setStep((n) => n + 1)
    } catch (e) {
      if (e instanceof SignedOut) { setUser(null); setAuthNotice(e.message); go('login'); return }
      if (live() && !abort.signal.aborted) setError(e instanceof Error ? e.message : 'Something went wrong.')
    } finally {
      if (live()) {
        setLoading(false)
        setSearching(false)
        current.current.abort = null
      }
    }
  }

  const setAnswer = (field: string, a: Answer | null) =>
    setAnswers((prev) => {
      const next = { ...prev }
      if (a) next[field] = a
      else delete next[field]
      return next
    })

  function submit(e?: FormEvent) {
    e?.preventDefault()
    if (loading) return
    if (!user) {
      // Guests can look around; planning needs an account. The typed trip stays in the prompt.
      setAuthNotice('Log in or create an account to plan a trip with the agent.')
      go('login')
      return
    }
    if (!trip) {
      if (request.trim()) run((onStep, signal, onEvent) => startTrip(request.trim(), onStep, signal, onEvent))
    } else if (pause?.type === 'required_question') {
      const a = answers[pause.card.field]
      if (a) run((onStep, signal, onEvent) => resumeTrip(trip.id, a, onStep, signal, onEvent))
    } else if (pause?.type === 'optional_cards') {
      run((onStep, signal, onEvent) => resumeTrip(trip.id, { answers }, onStep, signal, onEvent), true)
    }
  }

  // Also cancels a request in flight (the backend stops after its current step), so the
  // old trip can't come back when its reply arrives
  // The open trip is remembered per user in this browser, so a refresh reopens it (the server
  // keeps it; GET /api/trips/{id}). Storage can be unavailable (private mode): then it's skipped.
  const tripKey = (u: User) => `travelagentic.trip.${u.id}`
  function remember(id: string | null) {
    if (!user) return
    try { if (id) localStorage.setItem(tripKey(user), id); else localStorage.removeItem(tripKey(user)) } catch { /* not saved */ }
  }
  async function reopen(u: User) {
    let id: string | null = null
    try { id = localStorage.getItem(tripKey(u)) } catch { /* nothing saved */ }
    if (!id) return
    const saved = await getTrip(id).catch(() => null)
    if (saved) { setTrip(saved); setStep((n) => n + 1) }
  }
  function signedIn(u: User, fromLogin = false) {
    setUser(u)
    setAuthNotice(null)
    if (fromLogin) go('agent')
    // A trip typed before logging in is kept in the prompt; otherwise reopen the last one
    if (!request.trim()) reopen(u)
  }
  async function leave() {
    reset()
    await signOut().catch(() => {})
    setUser(null)
    go('agent')
  }
  useEffect(() => {
    me().then((u) => (u ? signedIn(u) : setUser(null)), () => setUser(null))
  // eslint-disable-next-line react-hooks/exhaustive-deps -- once, on load
  }, [])

  function reset() {
    current.current.abort?.abort()
    current.current = { id: current.current.id + 1, abort: null }
    setLoading(false); setSearching(false); setSteps([]); setLiveItems([]); setShownFlight(null); setPinnedHotel(null)
    setTrip(null); setRequest(''); setError(null); setAnswers({}); setEditing(null); setActiveHotel(null)
    remember(null)
  }

  // Cycle the hero's example trips
  useEffect(() => {
    if (trip) return
    const id = setInterval(() => setExample((n) => (n + 1) % EXAMPLES.length), 3500)
    return () => clearInterval(id)
  }, [trip])

  // "Which Greenville?": pin each option on the map. The backend sends each place's
  // coordinates; geocoding by name is only a fallback for options without them.
  const placeCard = pause?.type === 'required_question' && pause.card.field.endsWith('_place') ? pause.card : null
  useEffect(() => {
    if (!placeCard?.options?.length) return
    let live = true
    Promise.all(placeCard.options.map((o) => (o.latitude != null && o.longitude != null
      ? Promise.resolve<LngLat>([o.longitude, o.latitude]) : geocode(o.label))
      .then((p) => (p ? { label: o.label, coords: p } : null))))
      .then((list) => { if (live) setFound({ card: placeCard, list: list.filter((f) => f !== null) }) })
    return () => { live = false }
  }, [placeCard])
  const choices = placeCard && found?.card === placeCard ? found.list : undefined

  const originKey = (c.origin_place as Place | null)?.id, destKey = (c.destination_place as Place | null)?.id
  // eslint-disable-next-line react-hooks/exhaustive-deps -- recompute only when the place changes
  const origin = useMemo(() => coords(c.origin_place), [originKey])
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const destination = useMemo(() => coords(c.destination_place), [destKey])
  // Planning is shown until the playback ends, even once the results are in
  const replaying = playback.playing
  const done = !!trip && !pause && !replaying
  // Only once playback ends: the boarding pass and map shouldn't give the answer away early
  const flight = done ? recommendedOffer(trip?.results.flight_offers) : undefined
  // The route on the map: the recommended flight, or the card the user clicked
  const routeFlight = (shownFlight && trip?.results.flight_offers?.shortlist?.find((o) => o.offer_id === shownFlight)) || flight
  // Once flights are found, the arc runs between the real airports
  const airports = trip?.results.flight_offers?.airports
  const fromAirport = routeFlight && airports?.[routeFlight.outbound.origin]
  const toAirport = routeFlight && airports?.[routeFlight.outbound.destination]
  const fromKey = fromAirport?.join(), toKey = toAirport?.join()
  // eslint-disable-next-line react-hooks/exhaustive-deps -- recompute only when the airports change
  const routeStart = useMemo(() => (done && fromAirport) || origin, [done, fromKey, origin])
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const routeEnd = useMemo(() => (done && toAirport) || destination, [done, toKey, destination])
  const picks = trip?.results.hotel_options?.picks
  const hotels = useMemo(() => (picks ?? []).flatMap((h) => h.latitude != null && h.longitude != null
    ? [{ id: h.hotel_id, label: money(h.total_price), coords: [h.longitude, h.latitude] as LngLat }] : []), [picks])
  // The drives at each end of the flight: home to the departure airport, and the arrival
  // airport to the hotels (or the city when no hotel has a position). Shown when the
  // airport is more than a few km away, labelled with the backend's drive estimate.
  const drive = trip?.results.flight_trends?.drive_minutes
  const groundLegs = useMemo(() => {
    if (!done || !routeFlight) return []
    const stay: LngLat | undefined = hotels.length
      ? [hotels.reduce((sum, h) => sum + h.coords[0], 0) / hotels.length, hotels.reduce((sum, h) => sum + h.coords[1], 0) / hotels.length]
      : destination
    const legs: NonNullable<Scene['groundLegs']> = []
    const add = (from: LngLat | undefined, to: LngLat | undefined, minutes: number | undefined, arrive: boolean) => {
      if (from && to && km(from, to) > 3)
        legs.push({ from, to, arrive, label: minutes != null ? `≈ ${Math.round(minutes)} min drive` : 'Drive' })
    }
    add(origin, fromAirport, drive?.origin?.[routeFlight.outbound.origin], false)
    add(toAirport, stay, drive?.destination?.[routeFlight.outbound.destination], true)
    return legs
  // eslint-disable-next-line react-hooks/exhaustive-deps -- airports compared by value
  }, [done, routeFlight?.offer_id, hotels, origin, destination, fromKey, toKey, drive])
  function onHotelClick(id: string) {
    setPinnedHotel(id)
    document.getElementById(`hotel-${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }
  const agentScene: Scene = {
    phase: !trip ? 'idle' : searching || replaying ? 'searching' : done ? 'results' : 'intake', live: playback.active ? playback.state : undefined,
    origin: routeStart, destination: routeEnd, choices, highlight, panelWidth: done ? 500 : 440, onChoose,
    hotels, hotelFocus, activeHotel: activeHotel ?? pinnedHotel, onHotelHover: setActiveHotel, onHotelClick, groundLegs,
  }
  // Other pages leave the trip as it is and let the globe idle behind them
  const scene: Scene = onAgent ? agentScene : { phase: 'idle', panelWidth: 440 }
  const tripShown = !!trip && onAgent

  // An edit restarts the trip from a sentence restating it (see editTrip.ts)
  const restart = (next: Record<string, unknown>) => run((onStep, signal, onEvent) => startTrip(describeTrip(next), onStep, signal, onEvent))
  function onEdit(field: EditField | 'mode') {
    if (loading) return
    if (field === 'mode') restart({ ...c, mode: c.mode === 'drive' ? 'fly' : 'drive' })
    else { setEditing(field); setEditAnswer(null) }
  }
  function saveEdit(e: FormEvent) {
    e.preventDefault()
    if (editing && editAnswer) restart(applyEdit(c, editing, editAnswer))
  }
  // Clicking a "Which Greenville?" pin picks it, like its button
  function onChoose(label: string) {
    const option = placeCard?.options?.find((o) => o.label === label)
    if (option && trip && !loading) run((onStep, signal, onEvent) => resumeTrip(trip.id, { value: option.value }, onStep, signal, onEvent))
  }
  const onHighlight = (o: Option | null) => setHighlight(o?.label ?? null)
  const fly = c.mode !== 'drive'

  return (
    <div className={`min-h-dvh overflow-hidden font-sans text-slate-100 antialiased ${day ? 'bg-[#a9c6ea]' : 'bg-[#03040c]'}`}>
      <TripMap scene={scene} preset={mapPreset} />
      {/* Shade under the panel so text stays readable over the map: deep at night, light by day */}
      <div aria-hidden className={`pointer-events-none fixed inset-0 transition-opacity duration-700 ${day
        ? `bg-[radial-gradient(ellipse_at_center,transparent_55%,rgba(15,23,42,0.3)_100%)] ${tripShown
          ? 'lg:bg-[linear-gradient(90deg,rgba(15,23,42,0.55)_0%,rgba(15,23,42,0.15)_38%,transparent_60%)]' : ''}`
        : `bg-[radial-gradient(ellipse_at_center,transparent_40%,rgba(3,4,12,0.85)_100%)] ${tripShown
          ? 'lg:bg-[linear-gradient(90deg,rgba(3,4,12,0.85)_0%,rgba(3,4,12,0.35)_38%,transparent_60%)]' : ''}`}`} />
      {/* Hero: fade the globe out behind the headline and prompt (shorter and lighter by day) */}
      <div aria-hidden className={`pointer-events-none fixed inset-x-0 bottom-0 bg-gradient-to-t transition-opacity duration-700
        ${day ? 'h-[50vh] from-slate-950/70 via-slate-950/30 to-transparent' : 'h-[70vh] from-[#03040c] via-[#03040c]/85 to-transparent'}
        ${tripShown ? 'opacity-0' : 'opacity-100'}`} />

      <Nav page={page} go={go} user={user} onNewTrip={trip ? reset : undefined} />

      <AnimatePresence mode="wait">
        {(page === 'login' && !user) || (page === 'account' && user === null) ? (
          <SignIn key="sign-in" onSignedIn={(u) => signedIn(u, true)} notice={authNotice} />
        ) : page === 'account' ? (
          user ? <Account key="account" user={user} onSignOut={leave} mapTheme={mapTheme} onMapTheme={setMapTheme} /> : null
        ) : page === 'explore' ? (
          <Explore key="explore" />
        ) : !trip ? (
          <motion.main key="hero" {...swap} className="relative z-10 flex min-h-dvh flex-col items-center justify-end px-4 pb-[12vh] text-center">
            <p className="mb-3 text-[11px] font-semibold tracking-[0.35em] text-sky-200/80 uppercase">Your AI travel agent</p>
            <h1 className="text-5xl font-semibold leading-[1.02] tracking-tight text-white drop-shadow-[0_4px_30px_rgba(0,0,0,0.6)] sm:text-7xl">
              Where to <span className="text-emerald-300">next?</span>
            </h1>
            <p className="mt-4 max-w-md text-slate-300">Describe a trip in your own words. I'll find flights, fares and hotels that fit your budget.</p>
            <form onSubmit={submit} className="glass mt-8 flex w-full max-w-2xl items-end gap-2 rounded-[28px] p-2 pl-5">
              <label className="sr-only" htmlFor="trip">Describe your trip</label>
              <textarea id="trip" rows={1} value={request} autoFocus placeholder={EXAMPLES[example]}
                onChange={(e) => setRequest(e.target.value)}
                onKeyDown={(e: KeyboardEvent) => { if (e.key === 'Enter' && !e.shiftKey) submit(e as unknown as FormEvent) }}
                className="max-h-40 min-h-12 flex-1 resize-none bg-transparent py-3 text-left text-lg text-white outline-none placeholder:text-slate-400 [field-sizing:content]" />
              <PrimaryButton disabled={!request.trim() || loading}>{loading ? 'Thinking…' : 'Plan trip'}</PrimaryButton>
            </form>
            <div className="mt-4 flex max-w-2xl flex-wrap justify-center gap-2">
              {EXAMPLES.map((ex) => (
                <button key={ex} type="button" onClick={() => setRequest(ex)}
                  className="rounded-full border border-white/10 bg-white/5 px-3 py-1.5 text-xs text-slate-300 backdrop-blur transition hover:border-sky-300/50 hover:text-white">
                  {ex}
                </button>
              ))}
            </div>
            {error && <ErrorNote>{error}</ErrorNote>}
          </motion.main>
        ) : (
          <motion.main key="panel" {...swap}
            className={`fixed inset-x-3 bottom-3 z-10 max-h-[62dvh] overflow-y-auto rounded-3xl [scrollbar-width:none]
              lg:inset-x-auto lg:top-24 lg:bottom-6 lg:left-6 lg:max-h-none lg:rounded-none ${done ? 'lg:w-[500px]' : 'lg:w-[440px]'}`}>
            <div className="grid grid-cols-[minmax(0,1fr)] gap-4 pb-6">
              <BoardingPass c={c} flight={flight} onEdit={loading ? undefined : onEdit} />
              <AnimatePresence mode="wait">
                {editing && !loading ? (
                  <motion.form key={`edit-${editing}`} {...swap} onSubmit={saveEdit} className="glass grid gap-5 rounded-3xl p-6">
                    <p className="-mb-3 text-[10px] font-semibold tracking-[0.25em] text-sky-200/70 uppercase">Change your trip</p>
                    <QuestionCard card={editCard(editing, c)} onChange={setEditAnswer} />
                    <p className="text-xs text-slate-400">{done ? 'I’ll search again with the new details.' : 'I’ll pick up where we left off with the new details.'}</p>
                    <div className="flex gap-2">
                      <PrimaryButton disabled={!editAnswer}>Update trip</PrimaryButton>
                      <button type="button" onClick={() => setEditing(null)}
                        className="rounded-full px-5 py-3 text-sm text-slate-300 transition hover:bg-white/10 hover:text-white">Cancel</button>
                    </div>
                  </motion.form>
                ) : searching || replaying || (loading && editing) ? (
                  <motion.div key="searching" {...swap}>
                    {playback.active
                      ? <LivePanel playback={playback} fly={fly} city={(c.destination_place as Place | undefined)?.city} />
                      : <Searching fly={fly} city={(c.destination_place as Place | undefined)?.city} done={steps} />}
                  </motion.div>
                ) : pause?.type === 'required_question' ? (
                  <motion.form key={`q${step}`} {...swap} onSubmit={submit}
                    className={`glass grid gap-5 rounded-3xl p-6 transition ${loading ? 'opacity-60' : ''}`} aria-busy={loading}>
                    {pause.error && <ErrorNote>{pause.error}</ErrorNote>}
                    <QuestionCard card={pause.card} onChange={(a) => setAnswer(pause.card.field, a)}
                      onPick={(a) => !loading && run((onStep, signal, onEvent) => resumeTrip(trip.id, a, onStep, signal, onEvent))} onHighlight={onHighlight} />
                    {(pause.card.input !== 'choice' || pause.card.allow_text) && (
                      <PrimaryButton disabled={loading || !answers[pause.card.field]}>{loading ? 'Thinking…' : 'Continue'}</PrimaryButton>
                    )}
                  </motion.form>
                ) : pause?.type === 'optional_cards' ? (
                  <motion.form key={`o${step}`} {...swap} onSubmit={submit} className="glass grid gap-6 rounded-3xl p-6">
                    <div>
                      <p className="text-[10px] font-semibold tracking-[0.25em] text-sky-200/70 uppercase">Optional</p>
                      <h2 className="text-2xl font-semibold tracking-tight text-white">Anything else?</h2>
                      <p className="text-sm text-slate-400">Answer what matters to you. Skip the rest.</p>
                    </div>
                    {pause.cards.map((card) => (
                      <QuestionCard key={`${step}-${card.field}`} card={card} compact onChange={(a) => setAnswer(card.field, a)} />
                    ))}
                    <PrimaryButton disabled={loading}>{Object.keys(answers).length ? 'Plan my trip' : 'Skip and plan my trip'}</PrimaryButton>
                  </motion.form>
                ) : (
                  <motion.div key="results" {...swap}><Results trip={trip} activeHotel={activeHotel} selectedHotel={pinnedHotel} onHotelHover={setActiveHotel}
                    onHotelSelect={(id) => setPinnedHotel((pinned) => (pinned === id ? null : id))}
                    shownFlight={routeFlight?.offer_id} onShowFlight={setShownFlight} onHotelsInView={setHotelFocus}
                    onAddNights={() => { onEdit('return'); document.querySelector('main')?.scrollTo({ top: 0, behavior: 'smooth' }) }} /></motion.div>
                )}
              </AnimatePresence>
              {error && <ErrorNote>{error}</ErrorNote>}
            </div>
          </motion.main>
        )}
      </AnimatePresence>
    </div>
  )
}

function PrimaryButton({ children, disabled }: { children: ReactNode; disabled?: boolean }) {
  return (
    <button type="submit" disabled={disabled}
      className="rounded-full bg-sky-300 px-6 py-3 font-semibold text-slate-950 shadow-[0_0_30px_rgba(56,189,248,0.45)] transition
        hover:bg-sky-200 hover:shadow-[0_0_40px_rgba(56,189,248,0.7)] focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-sky-300/40
        disabled:cursor-not-allowed disabled:bg-white/15 disabled:text-slate-400 disabled:shadow-none">
      {children}
    </button>
  )
}

function ErrorNote({ children }: { children: ReactNode }) {
  return <p role="alert" className="mt-3 rounded-2xl border border-rose-400/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-200">{children}</p>
}
