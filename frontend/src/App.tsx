import { AnimatePresence, motion } from 'motion/react'
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from 'react'
import { deleteTrip, listTrips, resumeTrip, SignedOut, watchSessionExpiry, startTrip, type OnEvent, type OnStep, type TripSummary } from './api.ts'
import { getChat, planChat, sendMessage, type ChatMessage } from './chats.ts'
import { ChatList } from './ChatList.tsx'
import { Composer, MessageBubble, TypedSuggestion } from './Conversation.tsx'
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

// Typed into the empty query box one at a time; short enough to stay on one line
const EXAMPLES = [
  'Chicago to Austin, Feb 12–16, $1,500',
  'Road trip Atlanta → Nashville in January',
  'NYC for a weekend near Central Park',
  'Seattle to Denver in March, 2 people',
]
const GREETING = 'Tell me about the trip you have in mind: where you’re starting from, roughly when, and your budget. Or ask me for ideas.'
const CHAT_LIST_WIDTH = 312 // the floating chats panel and its gap, kept clear on the map (lg screens)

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
  const [session, setSession] = useState({ generation: 0, notice: '' })
  // Unmount the whole private view, including child state and exit animations.
  return <SessionView key={session.generation} restore={session.generation === 0} notice={session.notice}
    onEnded={(notice) => setSession(s => ({ generation: s.generation + 1, notice }))} />
}

function SessionView({ restore, notice, onEnded }: {
  restore: boolean; notice: string; onEnded: (notice: string) => void
}) {
  const [trip, setTrip] = useState<TripResponse | null>(null)
  // undefined while checking the session; null = signed out (the sign-in screen shows)
  const [user, setUser] = useState<User | null | undefined>(restore ? undefined : null)
  const [authNotice, setAuthNotice] = useState<string | null>(notice)
  const [sessionWork] = useState(() => new AbortController())
  const [leaving, setLeaving] = useState(false)
  const [logoutError, setLogoutError] = useState('')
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
  // The open chat: its id (also the plan's id), its messages, and a reply still streaming in.
  // chatMode: talking with the agent before the chat has a first message.
  const [chatId, setChatId] = useState<string | null>(null)
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [pendingReply, setPendingReply] = useState<string | null>(null)
  const [chatMode, setChatMode] = useState(false)
  const [chatList, setChatList] = useState<TripSummary[]>([])
  const [listOpen, setListOpen] = useState(false) // small screens: the chats drawer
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
  const [pinnedHotel, setPinnedHotel] = useState<string | null>(null) // selected: outlined, map close up
  const [openHotel, setOpenHotel] = useState<string | null>(null) // its card is expanded (one at a time)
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
    setOpenHotel(null)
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
      setChatId(next.id)
      remember(next.id)
      syncChat(next.id)
      setAnswers({})
      setEditing(null)
      setStep((n) => n + 1)
    } catch (e) {
      if (e instanceof SignedOut) return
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

  // The chat's saved messages (after a reply or a plan) and the chats list
  async function syncChat(id: string) {
    const chat = await getChat(id).catch(() => null)
    if (chat) setMessages(chat.messages)
    refreshList()
  }
  function refreshList() {
    if (!user || sessionWork.signal.aborted) return
    listTrips().then(setChatList, () => {})
  }
  // Send a message to the agent; its reply streams into a bubble
  async function chat(text: string) {
    if (!user) { setAuthNotice('Log in to chat with the agent.'); go('login'); return }
    setError(null)
    setMessages((list) => [...list, { id: `local-${Date.now()}`, role: 'user', content: text, kind: 'chat', created_at: null }])
    setPendingReply('')
    try {
      const { chatId: id, reply } = await sendMessage(chatId, text, delta => setPendingReply(p => (p ?? '') + delta), sessionWork.signal)
      setChatId(id)
      remember(id)
      setMessages((list) => [...list, reply])
      refreshList()
    } catch (e) {
      if (e instanceof SignedOut) return
      setError(e instanceof Error ? e.message : 'Could not reach the agent.')
    } finally {
      setPendingReply(null)
    }
  }
  // Plan from the conversation: the agent condenses it, then asks what's missing
  function planFromChat() {
    if (chatId) run((onStep, signal, onEvent) => planChat(chatId, onStep, signal, onEvent))
  }
  function openChat(id: string) {
    reset()
    setListOpen(false)
    loadChat(id)
  }
  async function loadChat(id: string) {
    const opened = await getChat(id).catch(() => null)
    if (!opened) { refreshList(); return }
    setChatId(opened.id)
    setMessages(opened.messages)
    setChatMode(!opened.trip)
    if (opened.trip) { setTrip(opened.trip); setStep((n) => n + 1) }
    remember(opened.id)
  }
  async function removeChat(id: string) {
    await deleteTrip(id).catch(() => {})
    if (id === chatId) reset()
    refreshList()
  }

  // Also cancels a request in flight (the backend stops after its current step), so the
  // old trip can't come back when its reply arrives
  // The open chat is remembered per user in this browser, so a refresh reopens it (the server
  // keeps it; GET /api/trips/{id}). Storage can be unavailable (private mode): then it's skipped.
  const tripKey = (u: User) => `travelagentic.trip.${u.id}`
  function remember(id: string | null) {
    if (!user || sessionWork.signal.aborted) return
    try { if (id) localStorage.setItem(tripKey(user), id); else localStorage.removeItem(tripKey(user)) } catch { /* not saved */ }
  }
  function reopen(u: User) {
    let id: string | null = null
    try { id = localStorage.getItem(tripKey(u)) } catch { /* nothing saved */ }
    if (id) loadChat(id)
  }
  function signedIn(u: User, fromLogin = false) {
    if (sessionWork.signal.aborted) return
    setUser(u)
    setAuthNotice(null)
    if (fromLogin) go('agent')
  }
  function endSession(expired: boolean) {
    if (sessionWork.signal.aborted) return
    remember(null)
    sessionWork.abort()
    current.current.abort?.abort()
    current.current.id++
    go(expired ? 'login' : 'agent')
    onEnded(expired ? new SignedOut().message : '')
  }

  async function leave() {
    if (leaving || sessionWork.signal.aborted) return
    setLeaving(true)
    setLogoutError('')
    try {
      await signOut()
      endSession(false)
    } catch {
      setLogoutError('Could not sign out. Please try again.')
      setLeaving(false)
    }
  }

  useEffect(() => {
    if (!restore) return
    let active = true
    me().then(u => {
      if (!active) return
      if (u) signedIn(u)
      else setUser(null)
    }, () => { if (active) setUser(null) })
    return () => { active = false }
  // eslint-disable-next-line react-hooks/exhaustive-deps -- restore once on the initial mount
  }, [])

  useLayoutEffect(() => {
    if (user) return watchSessionExpiry(() => endSession(true), user.expiresAt)
  // eslint-disable-next-line react-hooks/exhaustive-deps -- install before child effects issue private requests
  }, [user])

  function reset() {
    current.current.abort?.abort()
    current.current = { id: current.current.id + 1, abort: null }
    setLoading(false); setSearching(false); setSteps([]); setLiveItems([]); setShownFlight(null); setPinnedHotel(null); setOpenHotel(null)
    setTrip(null); setRequest(''); setError(null); setAnswers({}); setEditing(null); setActiveHotel(null)
    setChatId(null); setMessages([]); setPendingReply(null); setChatMode(false)
    remember(null)
  }

  // The chats list follows the signed-in user
  useEffect(() => {
    if (!user || sessionWork.signal.aborted) return
    refreshList()
    // Preserve a guest’s draft on sign-in, otherwise restore this user’s last trip.
    if (!request.trim()) reopen(user)
  // eslint-disable-next-line react-hooks/exhaustive-deps -- load once for the signed-in user
  }, [user])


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
  // Selecting a hotel (its card or its map pin) also expands its card, closing any other
  function selectHotel(id: string) {
    setPinnedHotel(id)
    setOpenHotel(id)
  }
  function onHotelClick(id: string) {
    selectHotel(id)
    document.getElementById(`hotel-${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }
  const agentScene: Scene = {
    phase: !trip ? 'idle' : searching || replaying ? 'searching' : done ? 'results' : 'intake', live: playback.active ? playback.state : undefined,
    origin: routeStart, destination: routeEnd, choices, highlight, panelWidth: (done ? 524 : 464) + CHAT_LIST_WIDTH, onChoose,
    hotels, hotelFocus, activeHotel: activeHotel ?? pinnedHotel, onHotelHover: setActiveHotel, onHotelClick, groundLegs,
    focusHotel: hotels.find((h) => h.id === pinnedHotel)?.coords, // an open hotel card: fly in close
  }
  // Other pages leave the trip as it is and let the globe idle behind them
  const scene: Scene = onAgent ? agentScene : { phase: 'idle', panelWidth: 440 }
  const conversation = !!trip || !!chatId || chatMode // the chat panel is open (not the query box)
  const tripShown = conversation && onAgent
  const planIndex = messages.findLastIndex((m) => m.kind === 'plan')
  // The conversation up to the latest planning request, the plan, then what came after it
  // (the summary waits for the playback, so it doesn't give the results away)
  const before = planIndex >= 0 ? messages.slice(0, planIndex + 1) : messages
  const after = planIndex >= 0 ? messages.slice(planIndex + 1) : []
  const chatOpen = !trip || done // the composer shows except while the plan asks or runs
  const feed = useRef<HTMLElement>(null)
  useEffect(() => {
    if (trip && !done) return // keep the cards and live panel where they are
    feed.current?.scrollTo({ top: feed.current.scrollHeight, behavior: 'smooth' })
  }, [messages.length, pendingReply, trip, done])

  // An edit re-plans this chat from a sentence restating the trip (see editTrip.ts)
  const restart = (next: Record<string, unknown>) => run((onStep, signal, onEvent) => chatId
    ? planChat(chatId, onStep, signal, onEvent, describeTrip(next)) : startTrip(describeTrip(next), onStep, signal, onEvent))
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
      {/* Edge shading so the map recedes behind the UI: deep at night, faint by day. The chat
          feed has its own backdrop (below), so nothing extra darkens the map beside it. */}
      <div aria-hidden className={`pointer-events-none fixed inset-0 transition-opacity duration-700 ${day
        ? 'bg-[radial-gradient(ellipse_at_center,transparent_55%,rgba(15,23,42,0.22)_100%)]'
        : 'bg-[radial-gradient(ellipse_at_center,transparent_40%,rgba(3,4,12,0.85)_100%)]'}`} />
      {/* Hero: fade the globe behind the headline and prompt. By day a white haze, so the
          headline can be dark text over the light map. */}
      <div aria-hidden className={`pointer-events-none fixed inset-x-0 bottom-0 bg-gradient-to-t transition-opacity duration-700
        ${day ? 'h-[55vh] from-white/80 via-white/40 to-transparent' : 'h-[70vh] from-[#03040c] via-[#03040c]/85 to-transparent'}
        ${tripShown ? 'opacity-0' : 'opacity-100'}`} />

      <Nav page={page} go={go} user={user} onNewTrip={conversation ? reset : undefined} />

      {/* The chats: a floating panel on large screens, a drawer on small ones */}
      {onAgent && <>
        <div className="fixed top-24 bottom-6 left-3 z-20 hidden w-72 lg:block">
          <ChatList chats={chatList} activeId={chatId} signedIn={!!user} onOpen={openChat} onNew={reset}
            onDelete={removeChat} onLogin={() => go('login')} />
        </div>
        <button type="button" onClick={() => setListOpen(true)}
          className="glass fixed top-20 left-3 z-20 rounded-full px-3 py-1.5 text-sm text-slate-200 lg:hidden">☰ Chats</button>
        {listOpen && (
          <div className="fixed inset-x-3 top-20 bottom-3 z-40 lg:hidden">
            <ChatList chats={chatList} activeId={chatId} signedIn={!!user} onOpen={openChat}
              onNew={() => { reset(); setListOpen(false) }} onDelete={removeChat} onLogin={() => { setListOpen(false); go('login') }}
              onClose={() => setListOpen(false)} />
          </div>
        )}
      </>}

      <AnimatePresence mode="wait">
        {(page === 'login' && user === null) || (page === 'account' && user === null) ? (
          <SignIn key="sign-in" onSignedIn={(u) => signedIn(u, true)} notice={authNotice} />
        ) : page === 'account' ? (
          user ? <Account key="account" user={user} onSignOut={leave} leaving={leaving} logoutError={logoutError} mapTheme={mapTheme} onMapTheme={setMapTheme} /> : null
        ) : page === 'explore' ? (
          <Explore key="explore" />
        ) : !conversation ? (
          <motion.main key="hero" {...swap} className="relative z-10 flex min-h-dvh flex-col items-center justify-end px-4 pb-[12vh] text-center">
            {/* Text right on the map: dark by day, light at night */}
            <p className={`mb-3 text-[11px] font-semibold tracking-[0.35em] uppercase ${day ? 'text-sky-800' : 'text-sky-200/80'}`}>Your AI travel agent</p>
            <h1 className={`text-5xl font-semibold leading-[1.02] tracking-tight sm:text-7xl ${day
              ? 'text-slate-900 drop-shadow-[0_2px_16px_rgba(255,255,255,0.7)]' : 'text-white drop-shadow-[0_4px_30px_rgba(0,0,0,0.6)]'}`}>
              Where to <span className={day ? 'text-emerald-700' : 'text-emerald-300'}>next?</span>
            </h1>
            <p className={`mt-4 max-w-md ${day ? 'font-medium text-slate-700' : 'text-slate-300'}`}>Describe a trip in your own words. I'll find flights, fares and hotels that fit your budget.</p>
            <form onSubmit={submit} className="glass mt-8 flex w-full max-w-2xl items-end gap-2 rounded-[28px] p-2 pl-5">
              <label className="sr-only" htmlFor="trip">Describe your trip</label>
              <div className="relative min-w-0 flex-1">
                {/* The suggestion is typed in place of a placeholder, so it can fade from green */}
                {!request && (
                  <div className="pointer-events-none absolute inset-x-0 top-3 text-left text-lg">
                    <TypedSuggestion texts={EXAMPLES} />
                  </div>
                )}
                <textarea id="trip" rows={1} value={request} autoFocus aria-describedby="trip-hint"
                  onChange={(e) => setRequest(e.target.value)}
                  onKeyDown={(e: KeyboardEvent) => { if (e.key === 'Enter' && !e.shiftKey) submit(e as unknown as FormEvent) }}
                  className="relative max-h-40 min-h-12 w-full resize-none bg-transparent py-3 text-left text-lg text-white outline-none [field-sizing:content]" />
                <span id="trip-hint" className="sr-only">For example: {EXAMPLES[0]}</span>
              </div>
              <PrimaryButton disabled={!request.trim() || loading}>{loading ? 'Thinking…' : 'Plan trip'}</PrimaryButton>
            </form>
            <button type="button" onClick={() => { if (!user) { setAuthNotice('Log in to chat with the agent.'); go('login') } else setChatMode(true) }}
              className={`mt-4 rounded-full border px-5 py-2 text-sm backdrop-blur transition focus-visible:outline-none focus-visible:ring-4
                focus-visible:ring-emerald-300/30 ${day ? 'border-slate-900/15 bg-white/70 font-medium text-slate-800 hover:border-emerald-600/50 hover:text-slate-950'
                : 'border-white/15 bg-white/5 text-slate-200 hover:border-emerald-300/50 hover:text-white'}`}>
              Chat with the agent first
            </button>
            {error && <ErrorNote>{error}</ErrorNote>}
          </motion.main>
        ) : (
          <motion.main key="panel" ref={feed} {...swap}
            className={`fixed inset-x-3 bottom-3 z-10 max-h-[62dvh] overflow-y-auto rounded-[28px] p-3 backdrop-blur-sm [scrollbar-width:none]
              lg:inset-x-auto lg:top-24 lg:bottom-6 lg:left-[19.5rem] lg:max-h-none ${done ? 'lg:w-[524px]' : 'lg:w-[464px]'}
              ${day ? 'bg-slate-900/45 ring-1 ring-white/10' : 'bg-slate-950/45 ring-1 ring-white/5'}`}>
            <div className="grid grid-cols-[minmax(0,1fr)] gap-4 pb-3">
              {/* The conversation up to the plan */}
              {!trip && !messages.length && <MessageBubble message={{ id: 'greeting', role: 'assistant', content: GREETING, kind: 'chat', created_at: null }} />}
              {before.map((m) => <MessageBubble key={m.id} message={m} />)}
              {trip && <>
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
                    openHotel={openHotel} onHotelSelect={selectHotel} onHotelDeselect={() => setPinnedHotel(null)}
                    onHotelClose={() => { setPinnedHotel(null); setOpenHotel(null) }}
                    shownFlight={routeFlight?.offer_id} onShowFlight={setShownFlight} onHotelsInView={setHotelFocus}
                    onAddNights={() => { onEdit('return'); document.querySelector('main')?.scrollTo({ top: 0, behavior: 'smooth' }) }} /></motion.div>
                )}
              </AnimatePresence>
              </>}
              {/* After the plan: its summary and the rest of the conversation */}
              {!replaying && after.map((m) => <MessageBubble key={m.id} message={m} />)}
              {pendingReply != null && (
                <MessageBubble pending message={{ id: 'pending', role: 'assistant', content: pendingReply || '…', kind: 'chat', created_at: null }} />
              )}
              {error && <ErrorNote>{error}</ErrorNote>}
              {chatOpen && (
                <Composer onSend={chat} onPlan={planFromChat} busy={loading || pendingReply != null} autoFocus={!trip}
                  canPlan={!!chatId && messages.some((m) => m.role === 'user')} planLabel={trip ? 'Plan again from this chat' : 'Plan this trip'}
                  disabledReason={user ? null : 'Log in to chat with the agent'} />
              )}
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
