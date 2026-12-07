# ⚠️ Known issues and gotchas — read before changing the code

Everything found while building and testing the frontend against the real agent
(2026-11-30, real Claude, Duffel and LiteAPI keys). **Open** items are still true today
and will bite you; **Fixed** items explain why the code looks the way it does — don't
undo those fixes without reading why they exist.

Contents: [Open](#open) · [Fixed](#fixed) · [Frontend and tooling notes](#frontend-and-tooling-notes)

---

## Open

### O1. The shared `.env` uses a LIVE Duffel key

`backend/core/config.py` says to use a test-mode Duffel key in development and the live
key only for the pre-demo run. The current `backend/.env` has a `duffel_live_` key. Every
flying trip makes real Duffel searches (free, no booking), up to
`MAX_SEARCHES_PER_TRIP` per trip and `DUFFEL_DAILY_SEARCH_LIMIT` (50) per day.
**Test with driving trips** (no Duffel calls) or the frontend's mock backend
(`VITE_USE_MOCK=true`) unless you need live flights.

### O2. Should a hub ~3 hours away be searched at all?

Chicago → Austin searched Houston (IAH, ≈ 182 min from Austin) as the destination's hub.
It came back $39 cheaper and cost about 6.7 hours of driving round trip. Since fix F9 it
no longer drives the hotels or the map, and the frontend labels it "Other airport" with
the drive time, but whether it should be searched is a call for the flights code owner
(`services/agent/nodes/flight_search.py`, `flight_trends.py`).

### O3. Editing a boarding-pass field restarts the trip

The agent only accepts an answer to the card it's currently asking
(`extract.py` `ANSWER_KEYS`), so the frontend applies an edit by restating the whole trip
as one sentence (`frontend/src/editTrip.ts`) and re-planning: `POST /api/chats/{id}/plan`
with that sentence as `request`, so the edit stays in the same chat. Each edit still costs
a Claude call, re-asks skipped optional questions, counts as a plan toward the limits,
and — after results — runs the Duffel searches again. A real fix needs an "edit any
field" path in the graph.

### O4. Saved trips only persist with a SQLite `DATABASE_URL`

`routes/trips.py` saves conversations with LangGraph's `SqliteSaver` in the same file as
`DATABASE_URL`. Any other database (e.g. Postgres) silently falls back to in-memory, so a
restart loses trips in progress. Moving off SQLite needs `langgraph-checkpoint-postgres`.

### O5. Drive times are estimates

`flight_trends.drive_minutes` and `metrics.drive_min` come from distances, not live
traffic. The frontend shows them with "≈"; don't present them as exact.

### O6. Hotel prices are LiteAPI sandbox prices

A `sand_` LiteAPI key returns real-looking but **unbookable** prices
(`hotel_options.sandbox: true`, shown as "Sandbox prices"). Booking.com shows the real
price, which can differ.

### O7. You can't send users to buy the exact offer

Duffel and LiteAPI sell only through their own APIs (create an order with passenger and
payment details), so there's no "buy this offer on the airline's site" link. The frontend
links to prefilled searches instead (see N1). Real checkout would need a booking flow,
or Duffel Links (a hosted checkout — with the live key that means real charges).

### O9. Registration accepts whitespace in usernames

React trims usernames while the API stores them as submitted, including whitespace-only
names that satisfy the length limits.

---

## Fixed

### F43. The logo didn't go home (UI feedback 3)

The TravelAgentic logo only switched to the Agent page, so an open trip stayed on screen.
It now also calls `reset()` (`onHome` in `Nav.tsx`), like the sidebar's **+ New**: a
running plan is stopped and the open trip and chat are cleared.

### F42. The drive to the hotels ended beside the hotel pin, not on it

With hotels centered on a named place (Walt Disney World Resort), the dashed drive from
the landing airport stopped a few km from the ★ pin. `groundLegs` in `App.tsx` ended it
at the average of the hotels' positions, while the pin sits where the hotel search was
centered. It now ends at that center (`hotelCenter`), or the city without one.

### F41. The chat agent answered a question with more trip questions

Asked something before planning ("is Austin fun in March?"), the agent skipped the question
and asked for the trip's details instead. The chat agent and the planner's intake were
already separate prompts; `CHAT_PROMPT` (`prompts.py`) told it to "help them decide" every
detail. It now answers first and asks at most two short questions, only about where from,
where to and roughly when (the planner asks for the rest).

### F40. A drive with a date window searched hotels from the window's first day only

"Drive to Orlando sometime in March" planned hotels checking in March 1, as if that were the
date. `stay_dates` (`hotel_search.py`) uses the window's start when there's no flight to
follow, and searching every day of the window would cost several hotel searches per plan.
Drives now leave on one day: `compute_missing` asks a drive with a window for an exact day
(the card has no range). Flights keep their windows.

### F39. Adding nights to a one-way plan searched flights again, and hotel wishes without nights were dropped

A one-way flight planned without nights skipped hotels. Its **Add nights** button opened the
boarding-pass edit, which re-plans from scratch: the flights were searched again (live Duffel
searches) and the first plan's results were gone. Separately, the optional cards let you fill
in the hotel card but not the nights, and hotels were then skipped without a word. Now a plan
without hotels offers **Search hotels** in the chat, a hotels-only run on the same plan
(`ask_hotels` in `graph.py`, `POST /api/chats/{id}/plan/hotels`) that keeps the flights. On
the optional cards, hotel wishes make the nights required (`cards.ts` in the frontend,
`ask_optional` on the backend).

Follow-up: boarding-pass edits of the nights (one-way flight or drive) and of the hotel wishes
also searched flights again. They now search hotels only (`hotel_answers` in `ask_hotels`), and
every other edit asks before planning again. The Search hotels step also takes a hotel budget
of its own, which may go over the trip budget on purpose (the summary says by how much).

### F38. Flights to or from Alaska and Hawaii couldn't be searched

Anchorage → San Diego (round trip) ended with "no usable origin or destination airports"
and 0 searches, though Alaska Airlines flies it. The DOT tables we load (Table 1a and
Table 6) only cover the 48 contiguous states, so all 62 Alaska and 10 Hawaii airports have
no `dot_market_id`, and flight search only searches airports with a checked market
(`location_service._search_eligible_airports`). The "no home market" branch of
`search_airport_codes` used the same list, and without trends `flight_search` read
`Place.flight_airports`, also empty. Falling back to `Place.airports` wouldn't do:
Anchorage's closest is MRI (Merrill Field, general aviation).

Now a hand-checked `NO_MARKET_AIRPORTS` list (Alaska and Hawaii airports with scheduled
service) is the home group for a place without a market, in both places. Lower-48 places
all have markets, and the radius keeps these airports away from them, so nothing else
changes. These trips have no fare history: live prices only, no chart or alternatives.
Two side effects of the same trip are fixed too: the San Diego side's hub was labeled
"DOT market 32575" (its name came from a fare trend, which needs a market at both ends;
now `get_market_name` names it), and the card and summary said the airports "could not
be identified" (the reason now names the city with no airport we can search).

### F36. Planning from the query box skipped the plan limits (UI feedback 11)

`start_trip` (`POST /api/trips`) made a chat and started planning without the daily plan
check that `POST /api/chats/{id}/plan` runs, so a signed-in user could start unlimited
plans (each up to 10 Duffel searches) from the query box. It now calls `chats._check(...,
"plans")` before creating the chat, and a refused plan leaves no empty chat. Still open:
the daily count is read from chat messages, so plans in chats deleted past
`MAX_SAVED_TRIPS` drop out of it (it takes 30+ new chats in a day to matter).

### F37. A new chat could delete a chat that was still planning (UI feedback 12)

Past `MAX_SAVED_TRIPS`, `new_chat` deleted the oldest chats with `_forget`, which didn't
check `_busy`: a chat mid-run lost its checkpoint under the worker, whose summary then went
to a deleted chat. `_forget` now skips chats that are planning or answering; the next new
chat deletes them.

### F35. A driving trip was asked one-way or round trip, and could end with no hotels

A drive was asked "One-way or round trip?" though nothing we price depends on it. A
one-way drive then left the stay length to an optional card, so skipping it gave an empty
plan (no flights, no hotels); a round-trip drive asked for a return date. `compute_missing`
(`state.py`) now skips `trip_type` for a drive and requires its nights (a number box)
unless a return date was given. The mock backend, boarding pass ("Stay"), boarding-pass
edits (`staysByNights` in `editTrip.ts`) and the "Add nights" fallback follow it.

### F34. The chat promised hotels by Disney World; the plan used the city center (UI feedback 10)

Asked "which hotel is closest to Disney World?", the chat offered to "set the destination
to Disney World", and the next plan still centered hotels on Orlando. The chat prompt
didn't say the planner can center hotels on one named place (`hotel_area`); the condense
step could drop the wish as a "maybe"; and when the area lookup missed, only a note in the
facts said so. Now `CHAT_PROMPT` lists what re-planning can change (including one place to
stay near, named in full, with the destination staying the city), `CONDENSE_PROMPT` writes
an asked-about place as "hotel near <place>", the facts say where hotel distances are
measured from (`stay.hotels_near`), and a missed area is a code-written sentence
(`area_note` in `plan_facts.py`) that leads the summary. The card answers that were also
lost on re-planning are F33.

### F33. After planning again, the chat "corrected" an earlier plan's summary

Planning Nashville → Kansas City, then planning again and answering Tampa on a question
card, left the chat history holding the Nashville summary and a planning request that still
said Nashville (card answers never reach the messages). The next reply took that summary
for its own mistake about the Tampa plan and apologized for it, and a third plan would have
gone back to Nashville. `routes/chats.py` now marks earlier plans' requests and summaries as
replaced (`_text`), notes that cards may have changed the latest request, and gives the
condense step the trip the latest plan actually used (`_transcript`). `CHAT_PROMPT` and
`CONDENSE_PROMPT` say how to read those marks.

### F32. The map dove to the destination for a moment as planning started (UI feedback 8)

When planning started, the map entered its searching phase before the first live step had
played. With no live focus yet, `TripMap.tsx` fell back to an older move: fly close to the
destination (zoom 13) and orbit it. Then the first live step (`places`) framed the whole
route and the camera jumped back out. Now, until that first step plays, the map frames the
route the same way (`ROUTE_VIEW` in `live/reduce.ts`, shared with `places`), so the live
steps carry on from where it already is. The searching orbit was removed. Driving trips
have no `places` step: they go from the route view to the hotel area, their first live
move.

### F31. The fare chart wasn't about the user's dates (UI feedback 6)

The results led with a chart of quarterly average fares for each nearby airport. Those
are history, not prices for these dates. The fare card (`Results.tsx` `FareInsight`) now
leads with facts from `src/fareFacts.ts` (checked by `fareFacts.check.ts`). They're
built from the results' numbers, with no AI call, so a sentence never states a price the
results don't hold:
- How the recommended fare compares with the typical fare for the airports it uses. A
  round trip is split in half, to match DOT's each-way averages; within $10 or 5% is
  "about typical".
- Whether a nearby airport was cheaper, from the searches for these dates
  (`flight_offers.searches`: totals for all travelers). It falls back to the fare
  history's savings, worded "typically".

The chart sits behind a **Display fare chart** button. The first time it opens on a page
load, the axes fade in and then each line draws in. After that it just shows (an
in-memory set of trips already drawn). Hiding takes 0.12 s. The live panel's "Skip to
results" was removed: results can't show before they exist.

### F30. No way to go back a step during planning (UI feedback 5)

A wrong answer (a wrong city, say) couldn't be undone; the user had to start over.
Question cards now have **Back** (`App.tsx`), calling `POST /api/trips/{id}/back`
(`routes/trips.py`). It replays the graph from the checkpoint where the previous question
was asked, so answering continues from there. Two things look odd but are needed:
- `_previous_question` walks the current checkpoint's parents, not
  `get_state_history`: a replay forks the thread, and the history also lists the
  abandoned branch.
- Questions are told apart by type, field and card text (`_question`). That skips the
  same card re-asked after a bad answer and the replay's own copy, but keeps "Where to?"
  and "Which Springfield?" separate.

Replaying re-runs `clarify` or `ask_optional`, which only read state before they pause, so
going back makes no AI or search calls. Keep it that way if those nodes change. The mock
(`src/mock.ts`) does the same from a history of snapshots.

### F29. The chat panel didn't follow the agent, and finished plans landed mid-page (UI feedback 1–2)

While the agent searched, its newest comments ended up below the visible part of the chat
panel. The panel's auto-scroll (`App.tsx`) only ran for chat messages, and nothing
followed the live panel as it grew. `src/follow.ts` (`useFollowBottom`) now keeps both the
panel and the comments box (`live/LivePanel.tsx`) at their bottom while content grows (a
ResizeObserver on the content). Scrolling up with the wheel, a touch drag or a key stops
it; reaching the bottom again resumes it. It takes elements through callback refs, not
refs: the panel's `<main>` mounts after following switches on (the start screen comes
first), so a plain ref left it watching nothing. Don't decide "the reader scrolled up"
from the scroll position: content shrinking as cards swap moves it up too, and that
switched following off.

When a plan finished, the page jumped to the bottom while the results were still fading
in, so it stopped around the fare chart. Now a plan that finishes in this tab scrolls to
the boarding pass, and only sending a message or opening a chat scrolls to the newest
message, not the reload of messages after a plan. The large-screen chats sidebar also
collapses while planning (UI feedback 1). `tests/scroll.spec.ts` and
`tests/sidebar.spec.ts` cover these.

### F26. Request validation echoed submitted values (formerly part of O9)

FastAPI's default 422 response could include a password on its own or inside the
entire registration body. The application-wide request validation handler returns
public field labels and fixed messages. Raw input, validator context and arbitrary
nested keys stay out of the response.

### F27. An email and another account's username could share a login (formerly part of O9)

Registration rejects email-shaped usernames. For existing collisions, both password
login routes compare every candidate and authenticate only a unique password match
with a verified email. An ambiguous password gets the usual 401. Existing accounts
need no migration.

### F28. Authentication attempts lacked application-level throttling (formerly O11)

Bearer and cookie login share limits of 60 attempts per IP and 10 per identifier
in a rolling 15-minute window. Signup allows 20 per IP and Google sign-in and linking
share 60 per IP. The email-link routes are limited too: forgot-password and
resend-verification share 10 per IP and send at most 3 emails of each kind per address
(counted for unknown addresses as well, so a 429 reveals nothing), and verify-email and
reset-password share 30 per IP. A blocked request returns 429 with the seconds to wait in
`Retry-After`. Each process keeps its own counters, which reset on restart.
The [backend environment example](../backend/.env.example) lists the settings.
See the [server setup](../README.md) for trusted proxy configuration.

### F25. Password signup and account recovery (formerly O8)

Password accounts must confirm their mailbox before signing in. Verification and password
reset use expiring, single-use links. Google can claim a pending signup with current
mailbox proof. Existing databases need the email-verification migration before deployment.
See [email verification decisions and setup](EMAIL_VERIFICATION_DECISIONS.md).

### F23. Private trip data survived session changes (formerly O10)

The React app unmounts the session's view on confirmed logout, at the server's expiry
time, or when a protected request returns 401 for the current session. Open trips,
messages, and chat lists leave the screen together. A late response belongs to its
original view. Browser regressions in `frontend/tests/session.spec.ts` cover expiry
and switching accounts with a chat-list request in flight.

### F24. Logout could report success while credentials remained valid (formerly O10 and O11)

The Account page waits for the server's 204 response. A failed logout keeps the account
open and offers a retry. The API records the presented credentials' fingerprints before
clearing the cookies and checks revocation on every protected request. New tokens have
unique IDs so logging out of one session preserves other sessions. Existing tokens and
both cookie paths are supported. Backend startup creates the `revoked_tokens` table
in existing and fresh databases. Expired entries are pruned during subsequent logouts.

### F1. Hotel check-in could be the day after the flight left

A flight leaving 10:18 pm Feb 12 and landing 1:11 am Feb 13 checked into the hotel on
Feb 13, leaving no room for that night. `_flight_stay` (`hotel_search.py`) now checks in
the day before when the flight lands before `EARLY_ARRIVAL_HOUR` (6 am local).

### F2. Trips in progress were lost on restart

Conversations lived in an `InMemorySaver`. Now saved in SQLite (see O4). Verified by
restarting the server mid-trip.

### F3. No progress during the 12–14 s planning step

`POST /api/trips` and `/api/trips/{id}/resume` accept `?stream=true` and send
newline-delimited JSON: `{"node": ...}` as each agent step finishes, then
`{"trip": ...}` or `{"error", "status"}`. The frontend's search panel ticks off steps
from these.

### F4. "Duplicate" flights: same price, different times

Several offers at the same price were different time combinations;
`flight_service._flights_key` already keeps one fare per set of flights, and since the
flight-ranking change on main, `LOOKALIKES_KEPT` keeps at most 2 offers with the same
price, airline, airports and dates (the quickest).

### F5. Dataset downloads failed with `CERTIFICATE_VERIFY_FAILED`

Some Python installs ship without root certificates, and ourairports.com's certificate
chains to a GoDaddy root that macOS and `certifi` don't trust yet.
`scripts/download_datasets.py` now uses `certifi`'s bundle and the official OurAirports
mirror (`https://davidmegginson.github.io/ourairports-data/airports.csv`).

### F6. Results had no coordinates for the map

`HotelPick` now carries `latitude`, `longitude` and `address`; `flight_offers.airports`
maps each shortlisted airport to `[longitude, latitude]`.

### F7. One-way trips never got hotels

The agent never asked for nights on a one-way trip, and the extraction prompt told the
AI to drop them, so hotel search was skipped ("no stay length"). Now `ask_optional`
offers the nights card for one-way trips, the prompt keeps nights ("one-way to Miami for
3 nights"), and the boarding pass can add them. Return flights are still never searched
on one-way trips (every return path checks `trip_type == "round_trip"`).

### F8. The map showed landing far from the hotels

Not a data bug: Miami trips can land at FLL, ≈ 34 min from downtown. The hotel close-up
now frames the landing airport with the hotels and draws the drive between them; flight
cards note drives of 20 min or more.

### F9. Hotels and the map followed the cheapest flight, even into a far airport

Hotel dates and budget, the boarding pass, the map and the budget bar all used the
cheapest offer, which could land 3 hours away (see O2). They now use
`hotel_search.recommended_offer`: flight_search's door-to-door `best_balance` pick, else
the cheapest. The frontend's `recommendedOffer` (`frontend/src/types.ts`) mirrors it —
keep the two in step.

### F10. The recommended flight was decided in two places

`hotel_search` (Python) and the frontend (TypeScript) each picked "best_balance, else the
cheapest" and had to be kept in step. `flight_search` now names it in
`flight_offers.recommended_offer_id` (rule: `flight_service.recommended_offer`); hotel
search and the frontend follow the id, with the same rule only as a fallback for results
saved before it existed.

### F11. Errors, keep-alive, cancel and double requests on the trip routes

`routes/trips.py` runs the graph in a worker thread:
- Errors: `LLMError` (`services/agent/llm.py`, short and key-free) and missing location
  data show their own message; anything else is logged and shown as a generic line,
  so SQL, paths or provider text never reach the browser.
- A `{"type": "ping"}` line every 15 s while a step runs keeps proxies from closing
  the stream during long Duffel calls.
- Closing the stream stops the run after its current step; the frontend aborts the
  request on "+ New" or the logo, and ignores replies from an older run (the old trip
  used to pop back).
- A second request for a trip that is still running gets 409.

### F12. Place-choice pins were geocoded by name

"Which Greenville?" options now carry each place's `latitude`/`longitude` from our
places table (`extract.py`); the frontend pins those and geocodes only options without
them.

### F13. Results the backend computed but the frontend dropped

The results now show: the stop-limit notice (`stops_relaxed`), missing-airline notes
(`coverage`) with links, `limited_history`, a "How I searched" list (trends options and
every search with its result), all flights behind "Show all", the recommended badge,
hotel area status, preference fit summary, unmet or unknown amenities and the rating
floor. The mock includes samples of each and the one-way nights card.

### F14. The stream only said which step finished

The planning nodes now send progress events while they work (`services/agent/events.py`,
documented in [agent.md](agent.md#live-progress-events)): the airports weighed, each
Duffel search, the pick, the hotel center (area, then the city on a fallback) and each
radius ring. **Gotcha:** these events carry `node` too, so a client must tell a finished
step (`{"node"}`, no `type`) from an event by `type`; `frontend/src/api.ts` does, and
`src/api.check.ts` checks it.

### F15. "December" on Dec 1 became next December, and flights came back empty

On 2026-12-01, "in December" was saved as 2027-12-01 to 2027-12-31: the prompt said a
date without a year is "the next time it comes after today", and the month had already
started. Every Duffel search came back with 0 offers (airlines sell about 330 days
ahead), and the UI hid the year. Now:
- the prompt says the current month means the rest of it, from tomorrow (Dec 2–31);
- `flight_search` drops probe dates past `SALES_HORIZON_DAYS` (330; the return counts)
  and says so instead of searching when none are left;
- the frontend shows the year on dates outside the current year (`format.ts`);
- a route with 0 offers from every airline no longer gets a "missing airline" note
  (American was "missing" from CMI → MCO only because nothing was on sale).

### F16. One hotel shown when the cheapest was also the best

`better_value` and `upscale` must beat the cheapest pick, so a 9.0-rated cheapest hotel
that also fit the user's wishes left nothing else. `pick_hotels` now fills up to
`MIN_PICKS` (3) with `other` picks: the next cheapest that fit the budget, never ones
the cheapest rule passed over (cheaper but rated under 5).

### F22. Hotel cards had no details

`GET /api/hotels/{id}` (`routes/hotels.py`) returns a hotel's details from LiteAPI's
`/data/hotel` (`get_hotel_details`: plain-text description from `normalizedDescription`,
photos, amenities, check-in and check-out, room types) plus up to 4 rooms for the stay
from `/hotels/rates` (`get_room_offers`). Details are cached per process (200 hotels);
room prices are fetched each time. The fields beyond amenities and times follow LiteAPI's
documented response; the saved test fixture doesn't include them, so check a real hotel
once: if a field comes back empty, the card simply leaves that section out.

### F21. Chat with the agent (draft 21, step 5)

`routes/chats.py`: talk a trip over before planning, plan from the conversation (one AI
call condenses it into a request for the planner, which then asks only what's missing),
and keep chatting about the plan, whose facts (`services/agent/plan_facts.py`, numbers
from the results only) go into each reply's instructions. A finished plan gets a short AI
summary saved as a message (templates if the AI call fails). Limits: 40 messages and 5
plans per chat, 150 messages and 15 plans per user per UTC day, the newest 12 messages as
context, 800-token replies, one reply per chat at a time; over a limit is a 429 with a
sentence saying what to do. The frontend lists chats in a floating panel (`ChatList.tsx`).

### F20. Trips weren't tied to users, couldn't be reopened, and piled up

`feat/login-signup` is merged into this branch. The trip routes now need a signed-in user
and only show that user's trips (C1); each trip is a `chats` row whose graph thread is
`chat-<id>`, so `GET /api/trips` and `GET /api/trips/{id}` list and reopen them (the app
reopens the last one after a refresh, C8); and each user keeps their newest 20, older ones
deleted with their saved state (C9). The React app has its own sign-in screen (password
and Google). **Older saved trips** from before this change use random thread ids no chat
points to; remove them once with
`sqlite3 backend/database.db "DELETE FROM checkpoints WHERE thread_id NOT LIKE 'chat-%'; DELETE FROM writes WHERE thread_id NOT LIKE 'chat-%';"`
(backend stopped).

### F19. One hotel near Central Park, without the gym asked for

The search priced its 4 batches of 50 within 3 km of Central Park, where almost nothing
fit a $1,044 budget, and never widened; cheap low-rated hostels also counted toward
"enough hotels". Now each radius may use at most `RATE_REQUESTS_PER_RADIUS` (2) of the
now 6 batches while wider radii remain, and only hotels the picks can use (unrated or
rated 5+) count toward `MIN_AFFORDABLE_HOTELS`. Gym and wifi are soft amenities: hotels
listing them are priced first and rank higher, but one without them can still be picked.

### F18. The departure area went by too fast and didn't show what was weighed

Trends only sent the airports it kept, so nothing on the map said why others were left
out, and each airport's 1.2 s on screen was shorter than its 1.4 s camera move (the camera
never settled). Now `flight_trends` sends a `candidates` event per side (the 400 km radius
and every nearby airport with its verdict and reason, from `_verdict`, which mirrors the
selection rules), the map zooms to that radius and holds it while each airport drops in
(2.4 s kept, 1.5 s skipped), and the panel's log keeps only the agent's main points (its
sentences, one "Skipped near …" summary per side); per-airport detail is on the map and in
a status line. The fare chart is a line per airport weighed (`chart.series[].kind`).

### F17. The map only showed the final answer

The frontend now plays the agent's progress events (F14) on the map and in a comments
panel (`frontend/src/live/`, see the frontend README). **Why the results wait:** the
backend often finishes in 15 s, but playback holds each step on screen for a minimum time
so a person can follow it (~45 s, with 2× and Skip). Don't "fix" the delay by showing the
results as soon as they arrive; change the `dwell` times in `live/reduce.ts` instead.

---

## Frontend and tooling notes

### N1. Booking links: what works and what doesn't (tested in a browser)

| Link | Result |
|---|---|
| Google Flights `?q=Flights from ORD to AUS on … through … for 1 adult` | ✅ route, dates, passengers all applied |
| Booking.com `searchresults.html?ss=<hotel name>&checkin=…&checkout=…` | ✅ "1 property found" with dates and guests |
| Booking.com with `, Austin, TX` or the street address appended to `ss` | ❌ 0 properties, dates dropped — **keep the name alone** |
| Google Hotels `travel/search?q=<name + dates>` | ⚠️ right hotel, dates ignored |
| Expedia `Hotel-Search?destination=…` | ⚠️ blocked automated browsers with a bot check; untested by hand |

### N2. Airport lists are closest-first, not busiest-first

`Place.airports` for Seattle starts with BFI (Boeing Field), Chicago with MDW. Don't show
`airports[0]` as "the" airport; the boarding pass shows a city code until flights return,
then the flight's real airports.

### N3. The agent asks what the first message leaves unclear

"Road trip … for 3 nights" still gets "One-way or round trip?", and a message without a
date gets "When do you want to leave?". The hero's example chips include both so demos
skip those questions.

### N4. CSS traps in the glass UI

- A CSS `filter` on a parent (e.g. a `blur` in a motion animation) turns off its
  children's `backdrop-filter`: the glass stops frosting. Animate opacity/transform only.
- The `glass` utility sets `box-shadow`, which overrides Tailwind `ring-*`. Use
  `outline-*` to highlight a glass card.
- Long text in a CSS grid needs `grid-cols-[minmax(0,1fr)]` or it widens the panel past
  the screen.

### N5. Mapbox

- Set the Standard style's starting light preset with the `config` map option, not
  `setConfigProperty` in `onLoad`: that waits for the full first load (which never came
  in a backgrounded tab during testing) and shows the other preset first. Later changes
  (sunrise or sunset in the US, or the Account page's Map appearance) go through
  `setConfigProperty` once the style has loaded (`TripMap.tsx`, `map/theme.ts`).
- The idle globe fits the lower 48 between the nav and the prompt (`US_BOUNDS`,
  `idlePadding`) and drifts a few degrees (`DRIFT` in `TripMap.tsx`): the app only plans
  US trips, so it doesn't spin the whole world. By day the sky around the globe
  (`space-color`), the page background and the edge shading are light, so there's no dark
  ring around it.
- Map pins for "Which Greenville?" options use the coordinates the backend sends on each
  option (F12); Mapbox Geocoding v6 is only a fallback for options without them.
- Free tier is 50,000 map loads a month; the app creates one map per page load.

### N6. Local dev gotchas

- Vite allows **one dev server per project** (`vite:command-lock`). For a second copy
  (e.g. the mock backend while the real one runs), `npx vite build --outDir /tmp/x` and
  serve that folder.
- `.env` changes need a server restart (backend and Vite both read them at startup).
- After pulling, run `pip install -r backend/requirements.txt`: this branch added
  `langgraph-checkpoint-sqlite` and bumped `langgraph-checkpoint`.
- Run backend tests from `backend/` with `python -m unittest discover -s tests`
  (single-module runs can't import `planning_fixtures`).
- In-app browser panes (Paradev) close or throttle when the window is hidden, which
  stalls scripted UI tests mid-flow.
