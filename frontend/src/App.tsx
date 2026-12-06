import { AnimatePresence, motion } from 'motion/react'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from 'react'
import { backTrip, deleteTrip, listTrips, resumeTrip, SignedOut, startTrip, watchSessionExpiry, type OnEvent, type OnStep, type TripSummary } from './api.ts'
import { getChat, planChat, searchHotels, sendMessage, stopHotels, stopPlan, type ChatMessage } from './chats.ts'
import { useElement, useFollowBottom } from './follow.ts'
import { ChatList, SidebarIcon } from './ChatList.tsx'
import { Composer, MessageBubble, Suggestions, TypedSuggestion } from './Conversation.tsx'
import { me, signOut, type User } from './auth.ts'
import { SignIn } from './SignIn.tsx'
import { Nav } from './Nav.tsx'
import { Account, Explore } from './pages.tsx'
import { usePage } from './router.ts'
import { useMapTheme } from './map/theme.ts'
import { BoardingPass } from './BoardingPass.tsx'
import { applyEdit, describeTrip, editCard, hotelCard, hotelOnlyEdit, type EditField } from './editTrip.ts'
import { geocode, km, type LngLat } from './map/geo.ts'
import { TripMap, type Scene } from './map/TripMap.tsx'
import { EXAMPLES } from './map/idleRoutes.ts'
import { QuestionCard } from './QuestionCard.tsx'
import { nightsNeeded } from './cards.ts'
import { HOTELS_SHOWN, Results } from './Results.tsx'
import { Searching } from './Searching.tsx'
import { LivePanel } from './live/LivePanel.tsx'
import { candidateKeys, expand, type Item } from './live/reduce.ts'
import { usePlayback } from './live/usePlayback.ts'
import { money } from './format.ts'
import { recommendedOffer, type Answer, type Card, type Option, type Place, type TripResponse } from './types.ts'

// Search hotels and hotel-only edits a chat gets (routes/chats.py MAX_HOTEL_SEARCHES_PER_CHAT)
const HOTEL_SEARCHES_PER_CHAT = 10

// The chat's line for a hotel search, like routes/chats.py hotels_request: "Search hotels in
// San Diego, CA", plus what a boarding-pass edit changed
function hotelsRequest(c: Record<string, unknown>, answers?: Record<string, Answer>): string {
  const to = c.destination_place as Place | undefined
  const parts = [`Search hotels in ${to ? `${to.city}, ${to.state}` : 'your destination'}`]
  const nights = answers?.trip_nights
  if (nights && 'value' in nights && typeof nights.value === 'number') parts.push(`for ${nights.value} night${nights.value === 1 ? '' : 's'}`)
  const wishes = answers?.hotel_preferences
  if (wishes && 'text' in wishes) parts.push(wishes.text.trim() ? `with new hotel wishes: ${wishes.text.trim()}` : 'without hotel wishes')
  return parts.join(' ')
}

// Typed into the empty query box one at a time (short enough to stay on one line); the idle
// globe draws each one's route behind it (map/idleRoutes.ts)
const EXAMPLE_TEXTS = EXAMPLES.map((e) => e.text)
const GREETING = 'Tell me about the trip you have in mind: where you’re starting from, roughly when, and your budget. Or ask me for ideas.'
const CHAT_LIST_WIDTH = 312 // the floating chats panel and its gap, kept clear on the map (lg screens)
const COLLAPSED_LIST_WIDTH = 24 // collapsed: just the panel's left margin (the round button overlaps its corner)
// The sidebar's morph and the chat panel's slide share one duration and easing, so they move together
const SLIDE = { type: 'tween' as const, duration: 0.5, ease: [0.22, 1, 0.36, 1] as const }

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
  // The whole UI follows the map: light by day (index.css mirrors the colors), dark at night
  useLayoutEffect(() => { document.documentElement.dataset.theme = day ? 'light' : 'dark' }, [day])
  const onAgent = page === 'agent' || (page === 'login' && !!user)
  const [request, setRequest] = useState('')
  // The example trip on screen in the empty query box; Tab fills it in
  const suggestion = useRef('')
  // ...and its route on the idle globe, which fades out with the text
  const [shownExample, setShownExample] = useState<{ text: string; fading: boolean } | null>(null)
  const showSuggestion = useCallback((text: string) => { suggestion.current = text; setShownExample({ text, fading: false }) }, [])
  const fadeSuggestion = useCallback(() => setShownExample((e) => e && { ...e, fading: true }), [])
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
  const showLatest = useRef(false) // scroll the feed to the newest message after the next render
  // Large screens: the chats sidebar shrinks into a round button while the agent plans, so
  // the map has room; it stays that way until the user opens it again. A sidebar the user
  // reopens during a plan isn't collapsed again until the next plan starts.
  const [listCollapsed, setListCollapsed] = useState(false)
  const reopenedDuringPlan = useRef(false)
  const collapseForPlanning = () => { if (!reopenedDuringPlan.current) setListCollapsed(true) }
  const [found, setFound] = useState<{ card: unknown; list: NonNullable<Scene['choices']> }>()
  const [highlight, setHighlight] = useState<string | null>(null)
  const [editing, setEditing] = useState<EditField | null>(null)
  const [editAnswer, setEditAnswer] = useState<Answer | null>(null)
  // The trip an edit would plan again, waiting for the traveler to confirm (it searches anew)
  const [replan, setReplan] = useState<Record<string, unknown> | null>(null)
  // The bed on the boarding pass: the hotel card (and the nights, when missing), searched alone
  const [hotelEdit, setHotelEdit] = useState(false)
  const [hotelEditAnswers, setHotelEditAnswers] = useState<Record<string, Answer>>({})
  const [steps, setSteps] = useState<string[]>([]) // agent steps finished during the current request
  // The agent's progress events for the current request, played back on the map at a
  // readable pace (src/live); the results wait until playback ends
  const [liveItems, setLiveItems] = useState<Item[]>([])
  const playback = usePlayback(liveItems, !loading)
  // The finished plan's map: the hotels close up (where the planning playback leaves the
  // camera) or the whole route. Only the map button, showing a flight, or picking a hotel
  // changes it: scrolling the results used to swing the camera back and forth.
  const [mapView, setMapView] = useState<'hotels' | 'route'>('hotels')
  const [activeHotel, setActiveHotel] = useState<string | null>(null) // hovered
  const [pinnedHotel, setPinnedHotel] = useState<string | null>(null) // selected: outlined, map close up
  const [openHotel, setOpenHotel] = useState<string | null>(null) // its card is expanded (one at a time)
  const [shownFlight, setShownFlight] = useState<string | null>(null) // the route on the map; null = recommended
  const [shownLeg, setShownLeg] = useState<'outbound' | 'inbound'>('outbound') // which of its flights

  const pause = trip?.pause ?? null
  const c = trip?.constraints ?? {}
  // The request in flight: reset() aborts it, and a reply from an older run is ignored
  const current = useRef<{ id: number; abort: AbortController | null }>({ id: 0, abort: null })

  // isSearch: this answer is known to start planning; otherwise the first planning step
  // streamed back (e.g. after an edit restates a complete trip) switches to the search view
  async function run(call: (onStep: OnStep, signal: AbortSignal, onEvent: OnEvent) => Promise<TripResponse>, isSearch = false): Promise<boolean> {
    current.current.abort?.abort()
    const abort = new AbortController()
    const id = current.current.id + 1
    current.current = { id, abort }
    const live = () => current.current.id === id
    setLoading(true)
    setSearching(isSearch)
    planRan.current = true // when this run ends in results, show their top
    reopenedDuringPlan.current = false
    if (isSearch) collapseForPlanning()
    setSteps([])
    setLiveItems([])
    setShownFlight(null); setShownLeg('outbound')
    setPinnedHotel(null)
    setOpenHotel(null)
    setError(null)
    const onEvent: OnEvent = (event) => {
      if (!live()) return
      setLiveItems((items) => [...items, ...expand(event, candidateKeys(items))])
      setSearching(true)
      collapseForPlanning()
    }
    const onStep: OnStep = (node) => {
      if (!live()) return
      setSteps((done) => [...done, node])
      if (PLANNING.has(node)) { setSearching(true); collapseForPlanning() }
    }
    try {
      const next = await call(onStep, abort.signal, onEvent)
      if (!live()) return false
      setTrip(next)
      setChatId(next.id)
      remember(next.id)
      syncChat(next.id)
      setAnswers({})
      setEditing(null); setReplan(null); setHotelEdit(false)
      setStep((n) => n + 1)
      return true
    } catch (e) {
      if (e instanceof SignedOut) return false
      if (live() && !abort.signal.aborted) setError(e instanceof Error ? e.message : 'Something went wrong.')
    } finally {
      if (live()) {
        setLoading(false)
        setSearching(false)
        current.current.abort = null
      }
    }
    return false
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
    } else if (pause?.type === 'optional_cards' || pause?.type === 'hotel_cards') {
      if (nightsNeeded(pause.cards, answers)) return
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
    showLatest.current = true
    setPendingReply('')
    try {
      const { chatId: id, reply } = await sendMessage(chatId, text, delta => setPendingReply(p => (p ?? '') + delta), sessionWork.signal)
      setChatId(id)
      remember(id)
      setMessages((list) => [...list, reply])
      showLatest.current = true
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
  // Leave the question cards for the chat; "Plan this trip" starts over later
  async function stopPlanning() {
    if (!trip || loading) return
    setError(null)
    try {
      const chat = await stopPlan(trip.id)
      setTrip(null); setAnswers({}); setEditing(null); setChatMode(true)
      setMessages(chat.messages)
      showLatest.current = true
      refreshList()
    } catch (e) {
      if (e instanceof SignedOut) return
      setError(e instanceof Error ? e.message : 'Could not stop planning.')
    }
  }
  // Search hotels on the finished plan, without searching its flights again (the agent's
  // suggestion when the plan has none: no nights given, none found, or all over budget). It
  // shows as its own step in the chat, under which the cards and then the hotels appear.
  // With answers (a hotel-only boarding-pass edit: new nights or hotel wishes), it searches at
  // once instead of opening the cards.
  function startHotelSearch(answers?: Record<string, Answer>) {
    if (!trip || !chatId || loading) return
    setEditing(null); setReplan(null); setHotelEdit(false)
    const local: ChatMessage = { id: `local-hotels-${messages.length}`, role: 'user', kind: 'hotels', created_at: null,
      content: hotelsRequest(c, answers) }
    setMessages((list) => [...list, local])
    run((onStep, signal, onEvent) => searchHotels(chatId, onStep, signal, onEvent, answers), !!answers)
      .then((ok) => { if (!ok) setMessages((list) => list.filter((m) => m !== local)) })
  }
  // Cancel it while its cards are open: the plan stays as it was
  async function cancelHotelSearch() {
    if (!trip || loading) return
    setError(null)
    try {
      const chat = await stopHotels(trip.id)
      planRan.current = false // nothing new to land on
      setAnswers({})
      if (chat.trip) setTrip(chat.trip)
      setMessages(chat.messages)
    } catch (e) {
      if (e instanceof SignedOut) return
      setError(e instanceof Error ? e.message : 'Could not cancel the hotel search.')
    }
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
    showLatest.current = true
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
    setTrip(null); setRequest(''); setError(null); setAnswers({}); setEditing(null); setReplan(null); setHotelEdit(false); setActiveHotel(null)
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
  // The plan's results are on screen: done, or Search hotels asking its cards under them
  const settled = !!trip && !replaying && (!pause || pause.type === 'hotel_cards')
  // Each finished plan opens on the hotels (a re-plan too: done goes false, then true)
  const resultsKey = done ? trip.id : null
  const [mapViewFor, setMapViewFor] = useState(resultsKey)
  if (mapViewFor !== resultsKey) {
    setMapViewFor(resultsKey)
    setMapView('hotels')
  }
  // Only once playback ends: the boarding pass and map shouldn't give the answer away early
  const flight = settled ? recommendedOffer(trip?.results.flight_offers) : undefined
  // The route on the map: the recommended flight, or the card the user clicked
  const routeFlight = (shownFlight && trip?.results.flight_offers?.shortlist?.find((o) => o.offer_id === shownFlight)) || flight
  // Once flights are found, the arc runs between the real airports, through the connections,
  // of the departure or (clicked on its card) the return flight
  const routeSlice = (shownLeg === 'inbound' && routeFlight?.inbound) || routeFlight?.outbound
  const returning = !!routeFlight?.inbound && routeSlice === routeFlight.inbound
  const airports = trip?.results.flight_offers?.airports
  const where = (code: string) => routeSlice?.airports?.[code] ?? airports?.[code]
  const fromAirport = routeSlice && where(routeSlice.origin)
  const toAirport = routeSlice && where(routeSlice.destination)
  const via = useMemo(() => settled && routeSlice?.connections
    ? routeSlice.connections.flatMap((v) => { const at = where(v.airport); return at ? [{ code: v.airport, coords: at, layover_min: v.layover_min }] : [] })
    : undefined,
  // eslint-disable-next-line react-hooks/exhaustive-deps -- the slice's connections by value
  [settled, routeFlight?.offer_id, returning])
  const fromKey = fromAirport?.join(), toKey = toAirport?.join()
  // eslint-disable-next-line react-hooks/exhaustive-deps -- recompute only when the airports change
  const routeStart = useMemo(() => (settled && fromAirport) || origin, [settled, fromKey, origin])
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const routeEnd = useMemo(() => (settled && toAirport) || destination, [settled, toKey, destination])
  const picks = trip?.results.hotel_options?.picks
  // Every hotel gets a pin; those past the first few (behind "Show all") are greyed
  const hotels = useMemo(() => (picks ?? []).flatMap((h, k) => h.latitude != null && h.longitude != null
    ? [{ id: h.hotel_id, label: money(h.total_price), coords: [h.longitude, h.latitude] as LngLat, minor: k >= HOTELS_SHOWN }] : []), [picks])
  // Where the hotel search was centered: the place asked for (when it was used) or the city.
  // Its pin stays with the hotels, and stands in for them in the route view.
  const area = trip?.results.hotel_options?.area
  const usedArea = area?.status === 'used' && area.latitude != null && area.longitude != null ? area : null
  const cityName = (c.destination_place as { city?: string } | undefined)?.city ?? (c.destination as string | undefined)
  const centerName = usedArea ? usedArea.name ?? usedArea.query : cityName
  const hotelCenter = useMemo<Scene['hotelCenter']>(() => {
    if (!done || !picks?.length || !centerName) return undefined
    const at: LngLat | undefined = usedArea ? [usedArea.longitude!, usedArea.latitude!] : destination
    return at && { name: centerName, coords: at, offers: picks.length, area: !!usedArea }
  // eslint-disable-next-line react-hooks/exhaustive-deps -- the area compared by value
  }, [done, picks?.length, centerName, usedArea?.latitude, usedArea?.longitude, destination])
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
    if (returning) {
      // The way back: from the hotels to the departing airport, then home from where it lands
      add(stay, fromAirport, drive?.destination?.[routeFlight.inbound!.origin], false)
      add(toAirport, origin, drive?.origin?.[routeFlight.inbound!.destination], true)
    } else {
      add(origin, fromAirport, drive?.origin?.[routeFlight.outbound.origin], false)
      add(toAirport, stay, drive?.destination?.[routeFlight.outbound.destination], true)
    }
    return legs
  // eslint-disable-next-line react-hooks/exhaustive-deps -- airports compared by value
  }, [done, routeFlight?.offer_id, returning, hotels, origin, destination, fromKey, toKey, drive])
  // Selecting a hotel (its card or its map pin) also expands its card, closing any other
  function selectHotel(id: string) {
    setMapView('hotels') // closing the card returns to the hotels, not the route
    setPinnedHotel(id)
    setOpenHotel(id)
  }
  function onHotelClick(id: string) {
    selectHotel(id)
    // Next frame: a hotel past the first few joins the list once it's open
    requestAnimationFrame(() => document.getElementById(`hotel-${id}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' }))
  }
  const agentScene: Scene = {
    phase: !trip ? 'idle' : searching || replaying ? 'searching' : settled ? 'results' : 'intake', live: playback.active ? playback.state : undefined,
    origin: routeStart, destination: routeEnd, choices, highlight, panelWidth: (settled ? 524 : 464) + (listCollapsed ? COLLAPSED_LIST_WIDTH : CHAT_LIST_WIDTH), onChoose,
    hotels, hotelCenter, onCenterClick: () => { setPinnedHotel(null); setMapView('hotels') },
    hotelFocus: mapView === 'hotels', activeHotel: activeHotel ?? pinnedHotel, onHotelHover: setActiveHotel, onHotelClick, groundLegs,
    focusHotel: hotels.find((h) => h.id === pinnedHotel)?.coords, // an open hotel card: fly in close
    via, returning,
    // The example trip in the empty query box, drawn faintly on the idle globe (home only)
    idleRoute: !trip && !chatId && !chatMode && !request && shownExample
      ? (() => { const e = EXAMPLES.find((x) => x.text === shownExample.text); return e && { ...e, fading: shownExample.fading } })()
      : undefined,
    controls: !!trip, // the map buttons, once a trip is being planned (not on a new chat)
  }
  // Other pages leave the trip as it is and let the globe idle behind them
  const scene: Scene = onAgent ? agentScene : { phase: 'idle', panelWidth: 440 }
  const conversation = !!trip || !!chatId || chatMode // the chat panel is open (not the query box)
  const tripShown = conversation && onAgent
  const planIndex = messages.findLastIndex((m) => m.kind === 'plan')
  // Search hotels on this plan (the newest one not cancelled): the plan's flights stay where
  // they were, and its hotels go under that step, so it's clear they were searched apart
  const hotelsIndex = trip ? messages.findLastIndex((m, k) => k > planIndex && m.kind === 'hotels' && !m.stopped) : -1
  const hotelsMode = !!trip && (hotelsIndex >= 0 || pause?.type === 'hotel_cards')
  // The conversation up to the latest planning request, the plan, then what came after it
  // (the summary waits for the playback, so it doesn't give the results away). With Search
  // hotels: the plan, what came before Search hotels, the hotels, then what came after.
  const before = planIndex >= 0 ? messages.slice(0, planIndex + 1) : messages
  const middle = hotelsMode && hotelsIndex >= 0 ? messages.slice(planIndex + 1, hotelsIndex + 1) : []
  const after = hotelsIndex >= 0 ? messages.slice(hotelsIndex + 1) : planIndex >= 0 ? messages.slice(planIndex + 1) : []
  // Hotels to search again: none searched (a one-way flight without nights), none found, or
  // all over budget. Offered as the agent's suggestion under its summary.
  // Offered on every finished plan: "Edit hotel search" when hotels were found (to change the
  // wishes, nights or hotel budget), else "Search hotels". A chat gets HOTEL_SEARCHES_PER_CHAT.
  const hotelResult = trip?.results.hotel_options
  const hotelLimitReached = messages.filter((m) => m.kind === 'hotels' && !m.stopped).length >= HOTEL_SEARCHES_PER_CHAT
  const hotelsOffered = done && !!chatId && !!hotelResult
  const canSearchHotels = hotelsOffered && !hotelLimitReached
  const hotelsFound = hotelResult?.status === 'ok' && !hotelResult.over_budget
  const chatOpen = !trip || done // the composer shows except while the plan asks or runs
  // Planning from the chat needs something the traveler said
  const canPlan = !!chatId && messages.some((m) => m.role === 'user')
  const feed = useRef<HTMLElement>(null), tripTop = useRef<HTMLDivElement>(null), hotelsTop = useRef<HTMLDivElement>(null)
  const [feedBox, setFeedBox] = useElement<HTMLElement>(), [feedContent, setFeedContent] = useElement<HTMLDivElement>()
  const feedRef = useCallback((el: HTMLElement | null) => { feed.current = el; setFeedBox(el) }, [setFeedBox])
  const watching = searching || replaying || (loading && !!editing)
  // The feed follows what's being added: the agent's progress while it searches, and the
  // chat (with a streamed reply). Not the results or question cards: there the reader
  // decides where to look, and an opening hotel card mustn't pull the page down.
  useFollowBottom(feedBox, feedContent, watching || !trip || pendingReply != null)
  // A message sent or a chat opened shows the latest message. (Not the reload of the
  // messages after a plan: that would pull the finished plan down to the bottom.)
  useEffect(() => {
    if (!showLatest.current) return
    showLatest.current = false
    if (trip && !done) return // keep the cards and live panel where they are
    feed.current?.scrollTo({ top: feed.current.scrollHeight, behavior: 'smooth' })
  }, [messages, trip, done])
  // A plan that finishes here lands on the top of its results (the boarding pass), not at
  // the bottom of the page: scrolling to the bottom while the results were still fading in
  // stopped partway, around the fare chart. Opening a saved chat isn't a plan finishing.
  const planRan = useRef(false)
  useEffect(() => {
    if (!done || !planRan.current) return
    planRan.current = false
    // Search hotels lands on its hotels, under the plan's flights
    const box = feed.current, top = (hotelsMode ? hotelsTop : tripTop).current
    if (!box || !top) return
    const clear = listCollapsed ? 64 : 12 // below the sidebar button, or the panel's padding
    const target = box.scrollTop + top.getBoundingClientRect().top - box.getBoundingClientRect().top - clear
    box.scrollTo({ top: Math.max(0, target), behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' })
  // eslint-disable-next-line react-hooks/exhaustive-deps -- when a plan finishes
  }, [done])
  // Search hotels' cards open under the plan: bring them into view
  const hotelCards = pause?.type === 'hotel_cards' ? step : null
  useEffect(() => {
    if (hotelCards == null) return
    hotelsTop.current?.scrollIntoView({ behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start' })
  }, [hotelCards])

  // Back to the previous question (a wrong city, a wrong date); the answers after it are dropped
  const goBack = () => { if (trip && !loading) run((_onStep, signal) => backTrip(trip.id, signal)) }

  // An edit re-plans this chat from a sentence restating the trip (see editTrip.ts). The new
  // planning request shows at once, so the earlier plan's Search hotels steps make way for it.
  function restart(next: Record<string, unknown>) {
    const request = describeTrip(next)
    const local: ChatMessage = { id: `local-plan-${messages.length}`, role: 'user', kind: 'plan', created_at: null, content: request }
    if (chatId) setMessages((list) => [...list, local])
    run((onStep, signal, onEvent) => chatId
      ? planChat(chatId, onStep, signal, onEvent, request) : startTrip(request, onStep, signal, onEvent))
      .then((ok) => { if (!ok) setMessages((list) => list.filter((m) => m !== local)) })
  }
  function onEdit(field: EditField | 'mode') {
    if (loading) return
    setHotelEdit(false); setReplan(null)
    // Switching fly/drive plans again: asked first, like any edit that searches anew
    if (field === 'mode') { setEditing(null); setReplan({ ...c, mode: c.mode === 'drive' ? 'fly' : 'drive' }) }
    else { setEditing(field); setEditAnswer(null) }
  }
  // A finished one-way flight's or drive's nights search hotels only; other edits plan the trip
  // again, once the traveler confirms
  const hotelsOnlyEdit = done && !!chatId && !!editing && hotelOnlyEdit(editing, c)
  function saveEdit(e: FormEvent) {
    e.preventDefault()
    if (replan) { restart(replan); return } // confirmed
    if (!editing || !editAnswer) return
    if (hotelsOnlyEdit) startHotelSearch({ trip_nights: editAnswer })
    else setReplan(applyEdit(c, editing, editAnswer))
  }
  // The bed on the boarding pass: the hotel card, plus the nights when a one-way flight has none
  function openHotelEdit() {
    if (loading) return
    setEditing(null); setReplan(null); setHotelEditAnswers({}); setHotelEdit(true)
  }
  const hotelEditCards: Card[] = [
    ...(c.mode !== 'drive' && c.trip_type === 'one_way' && c.trip_nights == null
      ? [{ field: 'trip_nights', text: 'How many nights do you want to stay?', input: 'number' as const, min: 1, max: 30, required: true }] : []),
    hotelCard(c),
  ]
  function saveHotelEdit(e: FormEvent) {
    e.preventDefault()
    if (Object.keys(hotelEditAnswers).length && !nightsNeeded(hotelEditCards, hotelEditAnswers)) startHotelSearch(hotelEditAnswers)
  }
  // Clicking a "Which Greenville?" pin picks it, like its button
  function onChoose(label: string) {
    const option = placeCard?.options?.find((o) => o.label === label)
    if (option && trip && !loading) run((onStep, signal, onEvent) => resumeTrip(trip.id, { value: option.value }, onStep, signal, onEvent))
  }
  const onHighlight = (o: Option | null) => setHighlight(o?.label ?? null)
  const fly = c.mode !== 'drive'
  // The plan's results: all of them, or (after Search hotels) its flights and its hotels apart
  const resultsProps = trip && {
    trip, activeHotel, selectedHotel: pinnedHotel, onHotelHover: setActiveHotel, openHotel, onHotelSelect: selectHotel,
    onHotelDeselect: () => setPinnedHotel(null), onHotelClose: () => { setPinnedHotel(null); setOpenHotel(null) },
    shownFlight: routeFlight?.offer_id, shownLeg: returning ? 'inbound' as const : 'outbound' as const,
    onShowFlight: (id: string, leg: 'outbound' | 'inbound' = 'outbound') => { setShownFlight(id); setShownLeg(leg); setMapView('route') },
  }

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
        ${day ? 'h-[55vh] from-paper/80 via-paper/40 to-transparent' : 'h-[70vh] from-[#03040c] via-[#03040c]/85 to-transparent'}
        ${tripShown ? 'opacity-0' : 'opacity-100'}`} />

      <Nav page={page} go={go} user={user} />

      {/* The chats: a floating panel on large screens, a drawer on small ones */}
      {onAgent && <>
        {/* One glass shape: the sidebar morphs into the round button at the chat panel's
            top-left corner and back (shared layoutId), its contents fading out first and
            back in after, while the panel slides with the same easing */}
        <AnimatePresence initial={false}>
          {listCollapsed ? (
            <motion.button key="chats-button" layoutId="chats-shell" type="button" transition={SLIDE}
              onClick={() => { setListCollapsed(false); reopenedDuringPlan.current = true }}
              aria-label="Show chats" aria-expanded={false} title="Show chats"
              // A rounded square whose corner radius barely changes as it grows into the
              // 24px-radius sidebar, so the shape never turns into a pill mid-morph
              style={{ borderRadius: 12 }}
              // In the chat panel's top-left corner, centered in the header the collapsed panel
              // leaves (top 96px to 148px, where its content starts scrolling): 32px with 10px
              // above and below, so content never scrolls right up against it. The panel's
              // translucent look.
              className={`fixed top-[6.625rem] left-[2.125rem] z-30 hidden size-8 place-items-center text-slate-100 backdrop-blur-sm
                transition-colors hover:text-white focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-emerald-300/40 lg:grid
                bg-slate-950/45 ring-1 ring-white/10 hover:bg-slate-950/65 light:bg-paper/80 light:ring-ink/10 light:hover:bg-paper`}>
              <motion.span aria-hidden className="grid"
                initial={{ opacity: 0, scale: 0.6 }} animate={{ opacity: 1, scale: 1, transition: { delay: 0.25, duration: 0.2 } }}>
                <SidebarIcon className="size-[18px]" />
              </motion.span>
            </motion.button>
          ) : (
            // layoutCrossfade off: growing out of the button, the sidebar hides it at once.
            // Crossfading them doubled the translucent layers (a light flash around the
            // edges) and showed the button's icon, scale-corrected, mid-sidebar. Collapsing
            // keeps the crossfade: there the button is the new element.
            <motion.div key="chats-panel" layoutId="chats-shell" transition={SLIDE} style={{ borderRadius: 24 }} layoutCrossfade={false}
              className="glass fixed top-24 bottom-6 left-3 z-20 hidden w-72 overflow-hidden lg:block">
              <motion.div className="h-full w-72" initial={{ opacity: 0 }}
                animate={{ opacity: 1, transition: { delay: 0.22, duration: 0.25 } }} exit={{ opacity: 0, transition: { duration: 0.1 } }}>
                <ChatList chats={chatList} activeId={chatId} signedIn={!!user} onOpen={openChat} onNew={reset} bare
                  onDelete={removeChat} onLogin={() => go('login')} onCollapse={() => setListCollapsed(true)} />
              </motion.div>
            </motion.div>
          )}
        </AnimatePresence>
        {/* The finished plan's map view: the route, or the hotels close up. At the chat
            panel's height, in the map's top-right corner. */}
        {done && hotels.length > 0 && routeStart && routeEnd && (
          <MapViewButton view={mapView}
            onToggle={() => { setPinnedHotel(null); setMapView(mapView === 'hotels' ? 'route' : 'hotels') }} />
        )}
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
            {/* Text right on the map: light at night, dark by day (over a white haze) */}
            <p className="mb-3 text-[11px] font-semibold tracking-[0.35em] text-sky-200/80 uppercase light:text-sky-200">Your AI travel agent</p>
            <h1 className="text-5xl font-semibold leading-[1.02] tracking-tight text-white drop-shadow-[0_4px_30px_rgba(0,0,0,0.6)] sm:text-7xl
              light:drop-shadow-[0_2px_16px_rgba(255,255,255,0.7)]">
              Where to <span className="text-emerald-300">next?</span>
            </h1>
            <p className="mt-4 max-w-md text-slate-300 light:font-medium">Describe a trip in your own words. I'll find flights, fares and hotels that fit your budget.</p>
            {/* One line of text is as tall as the button (48px), so they line up; longer text grows
                upward and the button stays at the bottom */}
            <form onSubmit={submit} className="glass mt-8 flex w-full max-w-2xl items-end gap-2 rounded-[32px] p-2 pl-5">
              <label className="sr-only" htmlFor="trip">Describe your trip</label>
              <div className="relative min-w-0 flex-1">
                {/* The suggestion is typed in place of a placeholder, so it can fade from green.
                    Tab in the empty box fills it in. */}
                {!request && (
                  <div className="pointer-events-none absolute inset-x-0 top-3 flex h-6 items-center gap-3 text-left text-lg leading-6">
                    <span className="min-w-0 flex-1"><TypedSuggestion texts={EXAMPLE_TEXTS} onShow={showSuggestion} onFade={fadeSuggestion} /></span>
                    <kbd aria-hidden className="hidden shrink-0 rounded-md border border-white/15 px-1.5 font-sans text-[11px] leading-5 text-slate-400 sm:block">Tab</kbd>
                  </div>
                )}
                <textarea id="trip" rows={1} value={request} autoFocus aria-describedby="trip-hint"
                  onChange={(e) => setRequest(e.target.value)}
                  onKeyDown={(e: KeyboardEvent) => {
                    if (e.key === 'Enter' && !e.shiftKey) submit(e as unknown as FormEvent)
                    // Only while empty, so Tab still moves focus once something is typed
                    else if (e.key === 'Tab' && !e.shiftKey && !request && suggestion.current) { e.preventDefault(); setRequest(suggestion.current) }
                  }}
                  className="relative block max-h-40 min-h-12 w-full resize-none bg-transparent py-3 text-left text-lg leading-6 text-white outline-none [field-sizing:content]" />
                <span id="trip-hint" className="sr-only">Press Tab to use the example trip shown, such as: {EXAMPLE_TEXTS[0]}</span>
              </div>
              <PrimaryButton disabled={!request.trim() || loading}>{loading ? 'Thinking…' : 'Plan trip'}</PrimaryButton>
            </form>
            <button type="button" onClick={() => { if (!user) { setAuthNotice('Log in to chat with the agent.'); go('login') } else setChatMode(true) }}
              className={`mt-4 rounded-full border px-5 py-2 text-sm backdrop-blur transition focus-visible:outline-none focus-visible:ring-4
                focus-visible:ring-emerald-300/30 border-white/15 bg-white/5 text-slate-200 hover:border-emerald-300/50 hover:text-white
                light:bg-paper/75 light:font-medium`}>
              Chat with the agent first
            </button>
            {error && <ErrorNote>{error}</ErrorNote>}
          </motion.main>
        ) : (
          // The panel: the conversation scrolls inside it, and the message box sits below that,
          // at the panel's bottom however short the chat, always in view (nothing scrolls under it)
          <motion.main key="panel" {...swap}
            // overflow-hidden: what scrolls is clipped to the panel's rounded corners, not a rectangle
            className={`fixed inset-x-3 bottom-3 z-10 flex max-h-[62dvh] flex-col overflow-hidden rounded-[28px] p-3 backdrop-blur-sm
              lg:inset-x-auto lg:top-24 lg:bottom-6 lg:max-h-none ${settled ? 'lg:w-[524px]' : 'lg:w-[464px]'}
              lg:transition-[left] lg:duration-500 lg:ease-[cubic-bezier(0.22,1,0.36,1)] motion-reduce:transition-none
              ${listCollapsed ? 'lg:left-6 lg:pt-16' : 'lg:left-[19.5rem]'}
              bg-slate-950/45 ring-1 ring-white/5 light:bg-paper/45 light:ring-ink/10`}>
            {/* Reaches the panel's edges (its padding moved inside), so card outlines and shadows aren't clipped */}
            {/* Without the message box (the planner asking or running) it runs to the panel's bottom too */}
            <div ref={feedRef} className={`-mx-3 -mt-3 min-h-0 flex-1 overflow-y-auto px-3 pt-3 [scrollbar-width:none] ${chatOpen ? '' : '-mb-3'}`}>
            <div ref={setFeedContent} className="grid grid-cols-[minmax(0,1fr)] gap-4 pb-3">
              {/* The conversation up to the plan */}
              {!trip && !messages.length && <MessageBubble message={{ id: 'greeting', role: 'assistant', content: GREETING, kind: 'chat', created_at: null }} />}
              {before.map((m) => <MessageBubble key={m.id} message={m} />)}
              {trip && <>
              <div ref={tripTop}><BoardingPass c={c} flight={flight} onEdit={loading ? undefined : onEdit}
                onHotel={canSearchHotels && !loading ? openHotelEdit : undefined} /></div>
              <AnimatePresence mode="wait">
                {(editing || replan) && !loading ? (
                  <motion.form key={`edit-${editing ?? 'mode'}`} {...swap} onSubmit={saveEdit} className="glass grid gap-5 rounded-3xl p-6">
                    <p className="-mb-3 text-[10px] font-semibold tracking-[0.25em] text-sky-200/70 uppercase">Change your trip</p>
                    {editing
                      ? <QuestionCard card={editCard(editing, c)} onChange={(a) => { setEditAnswer(a); setReplan(null) }} />
                      : <p className="text-2xl font-semibold leading-snug tracking-tight text-white">Switch to {replan?.mode === 'drive' ? 'driving' : 'flying'}?</p>}
                    {replan ? (
                      // Edits that search anew are confirmed first: Cancel goes back to the editor
                      <div role="alert" className="grid gap-3 rounded-2xl border border-amber-300/30 bg-amber-300/10 p-4">
                        <p className="text-sm text-amber-100">
                          This plans the trip again: new {replan.mode === 'drive' ? 'route and hotel' : 'flight and hotel'} searches.
                          It counts toward this chat’s plan limit.
                        </p>
                        <div className="flex gap-2">
                          <PrimaryButton>Continue</PrimaryButton>
                          <button type="button" onClick={() => setReplan(null)}
                            className="rounded-full px-5 py-3 text-sm text-slate-300 transition hover:bg-white/10 hover:text-white">Cancel</button>
                        </div>
                      </div>
                    ) : <>
                      <p className="text-xs text-slate-400">{hotelsOnlyEdit ? 'I’ll search hotels only for the new stay and keep the rest of the plan.'
                        : done ? 'I’ll search again with the new details.' : 'I’ll pick up where we left off with the new details.'}</p>
                      <div className="flex gap-2">
                        <PrimaryButton disabled={!editAnswer}>{hotelsOnlyEdit ? 'Search hotels' : 'Update trip'}</PrimaryButton>
                        <button type="button" onClick={() => setEditing(null)}
                          className="rounded-full px-5 py-3 text-sm text-slate-300 transition hover:bg-white/10 hover:text-white">Cancel</button>
                      </div>
                    </>}
                  </motion.form>
                ) : hotelEdit && !loading ? (
                  <motion.form key="edit-hotel" {...swap} onSubmit={saveHotelEdit} className="glass grid gap-5 rounded-3xl p-6">
                    <p className="-mb-3 text-[10px] font-semibold tracking-[0.25em] text-amber-200/80 uppercase">Hotel wishes</p>
                    {hotelEditCards.map((card) => (
                      <QuestionCard key={card.field} card={card} compact hint={card.required ? 'Needed to search hotels' : undefined}
                        onChange={(a) => setHotelEditAnswers((prev) => {
                          const next = { ...prev }
                          if (a) next[card.field] = a
                          else delete next[card.field]
                          return next
                        })} />
                    ))}
                    <p className="text-xs text-slate-400">I’ll search hotels only and keep the rest of the plan as it is.</p>
                    <div className="flex gap-2">
                      <PrimaryButton disabled={!Object.keys(hotelEditAnswers).length || nightsNeeded(hotelEditCards, hotelEditAnswers)}>
                        {nightsNeeded(hotelEditCards, hotelEditAnswers) ? 'Add the nights to search hotels' : 'Search hotels'}
                      </PrimaryButton>
                      <button type="button" onClick={() => setHotelEdit(false)}
                        className="rounded-full px-5 py-3 text-sm text-slate-300 transition hover:bg-white/10 hover:text-white">Cancel</button>
                    </div>
                  </motion.form>
                ) : (searching || replaying || (loading && editing)) && !hotelsMode ? (
                  <motion.div key="searching" {...swap}>
                    {playback.active
                      ? <LivePanel playback={playback} fly={fly} city={(c.destination_place as Place | undefined)?.city} />
                      : <Searching fly={fly} city={(c.destination_place as Place | undefined)?.city} done={steps} />}
                  </motion.div>
                ) : pause?.type === 'required_question' ? (
                  <motion.form key={`q${step}`} {...swap} onSubmit={submit}
                    className={`glass grid gap-5 rounded-3xl p-6 transition ${loading ? 'opacity-60' : ''}`} aria-busy={loading}>
                    <CardTop onBack={trip.can_go_back ? goBack : undefined} onStop={stopPlanning} disabled={loading} />
                    {pause.error && <ErrorNote>{pause.error}</ErrorNote>}
                    <QuestionCard card={pause.card} onChange={(a) => setAnswer(pause.card.field, a)}
                      onPick={(a) => !loading && run((onStep, signal, onEvent) => resumeTrip(trip.id, a, onStep, signal, onEvent))} onHighlight={onHighlight} />
                    {(pause.card.input !== 'choice' || pause.card.allow_text) && (
                      <PrimaryButton disabled={loading || !answers[pause.card.field]}>{loading ? 'Thinking…' : 'Continue'}</PrimaryButton>
                    )}
                  </motion.form>
                ) : pause?.type === 'optional_cards' ? (
                  <motion.form key={`o${step}`} {...swap} onSubmit={submit} className="glass grid gap-6 rounded-3xl p-6">
                    <CardTop onBack={trip.can_go_back ? goBack : undefined} onStop={stopPlanning} disabled={loading} />
                    <div>
                      <p className="text-[10px] font-semibold tracking-[0.25em] text-sky-200/70 uppercase">Optional</p>
                      <h2 className="text-2xl font-semibold tracking-tight text-white">Anything else?</h2>
                      <p className="text-sm text-slate-400">Answer what matters to you. Skip the rest.</p>
                    </div>
                    {pause.error && <ErrorNote>{pause.error}</ErrorNote>}
                    {pause.cards.map((card) => (
                      <QuestionCard key={`${step}-${card.field}`} card={card} compact onChange={(a) => setAnswer(card.field, a)}
                        hint={card.field === 'trip_nights' && nightsNeeded(pause.cards, answers) ? 'Needed to search hotels' : undefined} />
                    ))}
                    <PrimaryButton disabled={loading || nightsNeeded(pause.cards, answers)}>
                      {nightsNeeded(pause.cards, answers) ? 'Add the nights to search hotels'
                        : Object.keys(answers).length ? 'Plan my trip' : 'Skip and plan my trip'}
                    </PrimaryButton>
                  </motion.form>
                ) : (
                  <motion.div key="results" {...swap}><Results {...resultsProps!} part={hotelsMode ? 'plan' : undefined} /></motion.div>
                )}
              </AnimatePresence>
              </>}
              {/* Search hotels: what came before it (the plan's first summary), then its cards,
                  its search and its hotels, apart from the flights above */}
              {middle.map((m) => <MessageBubble key={m.id} message={m} />)}
              {trip && hotelsMode && (
                <div ref={hotelsTop} className="scroll-mt-16">
                  <AnimatePresence mode="wait">
                    {searching || replaying ? (
                      <motion.div key="hotels-searching" {...swap}>
                        {playback.active
                          ? <LivePanel playback={playback} fly={false} city={(c.destination_place as Place | undefined)?.city} />
                          : <Searching fly={false} city={(c.destination_place as Place | undefined)?.city} done={steps} />}
                      </motion.div>
                    ) : pause?.type === 'hotel_cards' ? (
                      <motion.form key={`h${step}`} {...swap} onSubmit={submit}
                        className={`glass grid gap-6 rounded-3xl p-6 transition ${loading ? 'opacity-60' : ''}`} aria-busy={loading}>
                        <div className="-mx-2 -mt-2 -mb-3 flex justify-end">
                          <button type="button" onClick={cancelHotelSearch} disabled={loading}
                            className="flex items-center gap-1 rounded-full py-1 pr-2 pl-3 text-xs font-medium text-slate-300 transition hover:bg-white/10 hover:text-white
                              focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300/50 disabled:opacity-50">
                            Cancel
                            <svg aria-hidden viewBox="0 0 20 20" className="size-4" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"><path d="M6 6l8 8M14 6l-8 8" /></svg>
                          </button>
                        </div>
                        <div>
                          <p className="text-[10px] font-semibold tracking-[0.25em] text-amber-200/80 uppercase">Search hotels</p>
                          <h2 className="text-2xl font-semibold tracking-tight text-white">Where do you want to stay?</h2>
                          <p className="text-sm text-slate-400">I’ll search hotels for this trip and keep its flights as they are.</p>
                        </div>
                        {pause.error && <ErrorNote>{pause.error}</ErrorNote>}
                        {pause.cards.map((card) => (
                          <QuestionCard key={`${step}-${card.field}`} card={card} compact onChange={(a) => setAnswer(card.field, a)}
                            hint={card.required ? 'Needed to search hotels' : undefined} />
                        ))}
                        <PrimaryButton disabled={loading || nightsNeeded(pause.cards, answers)}>
                          {loading ? 'Searching…' : nightsNeeded(pause.cards, answers) ? 'Add the nights to search hotels' : 'Find hotels'}
                        </PrimaryButton>
                      </motion.form>
                    ) : done && !loading ? (
                      <motion.div key="hotels-results" {...swap}><Results {...resultsProps!} part="hotels" /></motion.div>
                    ) : null}
                  </AnimatePresence>
                </div>
              )}
              {/* After the plan: its summary and the rest of the conversation */}
              {!replaying && after.map((m) => <MessageBubble key={m.id} message={m} />)}
              {pendingReply != null && (
                <MessageBubble pending message={{ id: 'pending', role: 'assistant', content: pendingReply || '…', kind: 'chat', created_at: null }} />
              )}
              {/* What to do next, under the agent's latest message */}
              {chatOpen && !replaying && pendingReply == null && (canPlan || canSearchHotels) && (
                <Suggestions disabled={loading} items={[
                  ...(canSearchHotels ? [{ label: hotelsFound ? 'Edit hotel search' : 'Search hotels', onClick: () => startHotelSearch(),
                    tone: 'amber' as const, icon: 'search' as const }] : []),
                  ...(canPlan ? [{ label: trip ? 'Plan again from this chat' : 'Plan this trip', onClick: planFromChat }] : []),
                ]} />
              )}
              {chatOpen && !replaying && pendingReply == null && hotelsOffered && hotelLimitReached && (
                <p className="-mt-2 pl-1 text-xs text-slate-400">This chat has searched hotels {HOTEL_SEARCHES_PER_CHAT} times, the limit.</p>
              )}
              {error && <ErrorNote>{error}</ErrorNote>}
            </div>
            </div>
            {chatOpen && (
              <div className="shrink-0 pt-1">
                <Composer onSend={chat} busy={loading || pendingReply != null} autoFocus={!trip}
                  disabledReason={user ? null : 'Log in to chat with the agent'} />
              </div>
            )}
          </motion.main>
        )}
      </AnimatePresence>
    </div>
  )
}

// The top of a question card: Back to the previous question (when there is one) on the
// left, and Stop planning (back to the chat) on the right
function CardTop({ onBack, onStop, disabled }: { onBack?: () => void; onStop: () => void; disabled?: boolean }) {
  const small = 'flex items-center gap-1 rounded-full py-1 text-xs font-medium text-slate-300 transition hover:bg-white/10 hover:text-white '
    + 'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-300/50 disabled:opacity-50'
  const icon = (d: string) => (
    <svg aria-hidden viewBox="0 0 20 20" className="size-4" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d={d} />
    </svg>
  )
  return (
    <div className="-mx-2 -mt-2 -mb-3 flex items-center justify-between">
      {onBack ? <button type="button" onClick={onBack} disabled={disabled} className={`${small} pr-3 pl-2`}>{icon('M12.5 5 7.5 10l5 5')}Back</button> : <span />}
      <button type="button" onClick={onStop} disabled={disabled} className={`${small} pr-2 pl-3`}>
        Stop planning{icon('M6 6l8 8M14 6l-8 8')}
      </button>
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

// Round map button: on the hotels it offers the route (a route icon); on the route it offers
// the hotels again (a pin icon)
function MapViewButton({ view, onToggle }: { view: 'hotels' | 'route'; onToggle: () => void }) {
  const label = view === 'hotels' ? 'Show the route' : 'Show the hotels'
  return (
    <button type="button" onClick={onToggle} aria-label={label} title={label}
      className={`fixed top-24 right-4 z-20 grid size-11 place-items-center rounded-full text-slate-100 backdrop-blur-sm transition-colors
        hover:text-white focus-visible:outline-none focus-visible:ring-4 focus-visible:ring-emerald-300/40 lg:right-6
        bg-slate-950/45 ring-1 ring-white/10 hover:bg-slate-950/65 light:bg-paper/80 light:ring-ink/10 light:hover:bg-paper`}>
      <AnimatePresence mode="wait" initial={false}>
        <motion.svg key={view} aria-hidden viewBox="0 0 24 24" className="size-5" fill="none" stroke="currentColor" strokeWidth="1.8"
          strokeLinecap="round" strokeLinejoin="round"
          initial={{ opacity: 0, scale: 0.6 }} animate={{ opacity: 1, scale: 1 }} exit={{ opacity: 0, scale: 0.6 }}
          transition={{ duration: 0.15 }}>
          {view === 'hotels' ? <>
            {/* A route: two stops joined by a winding path */}
            <circle cx="6" cy="18" r="2.2" />
            <circle cx="18" cy="6" r="2.2" />
            <path d="M8.2 18H15a3 3 0 0 0 0-6H9a3 3 0 0 1 0-6h6.8" />
          </> : <>
            {/* A map pin */}
            <path d="M12 21s-6.5-5.6-6.5-11a6.5 6.5 0 0 1 13 0c0 5.4-6.5 11-6.5 11Z" />
            <circle cx="12" cy="10" r="2.4" />
          </>}
        </motion.svg>
      </AnimatePresence>
    </button>
  )
}
