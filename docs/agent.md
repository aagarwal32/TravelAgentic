# Trip-intake agent

> [!WARNING]
> **⚠️ Before changing code, read [`docs/KNOWN_ISSUES.md`](docs/KNOWN_ISSUES.md)**: open
> problems (including a live Duffel key in the shared `.env`) and fixes that must not be undone.

The LangGraph agent in `backend/services/agent/` turns a user's trip request into
validated trip details (`TripConstraints` in `state.py`) before planning starts.

## How intake works

The user describes the trip in their own words. The agent fills in what's missing
with **cards**: one card at a time for required details, then one stack of optional
cards the user can skip.

```
first request ─► extract ─┬─ required detail missing → clarify      (pause: 1 card) ─┐
                    ▲     ├─ optionals not shown yet → ask_optional (pause: stack) ──┤
                    └─────┼───────────────────────────────────────────────────────────┘
                          └─ done → planning nodes (see "Planning nodes" below)
```

- **`extract`** (`nodes/extract.py`) is the only step that saves answers, and the
  only one that can call the AI.
  - Picker and button answers (`{"value": ...}`) are saved directly, with no AI.
  - Travelers is never asked: it's 1 unless the request says otherwise (`DEFAULT_TRAVELERS`
    in `state.py`), and the boarding pass can change it.
  - Typed answers (`{"text": ...}`) go to the AI in one call with `EXTRACT_PROMPT`.
  - Everything is checked by `TripConstraints`; invalid values are dropped, and the
    card is shown again with an error.
  - Each card only accepts its own kind of answer (`to_pending` in `clarify.py`):
    picker cards take `{"value"}`, text cards take `{"text"}`, and the departure card
    takes both. A wrong kind shows the card again with its error; it never reaches the AI.
- **`clarify`** (`nodes/clarify.py`) shows the card for the first missing required
  detail. The cards are defined in `QUESTIONS`; there is no AI here.
- **`ask_optional`** (`graph.py`) shows the optional cards once (layovers, activities,
  hotel). Cards the user leaves blank count as skipped.
  - The hotel card is always shown. It starts with what the request said (amenity tags,
    "Near <place>" for `hotel_area`, and the `hotel_preferences` text) and offers tags to add:
    5 common amenities (`COMMON_HOTEL_TAGS` in `clarify.py`) and one place the AI suggests
    staying near ("Near Disney World"; `suggest_area` in `nodes/area_hint.py`, one low-effort
    call made by `extract` just before the optional cards, saved as `area_suggestion`).
  - Left as it was, nothing is sent and the request's wishes are kept. Changed, its answer
    (tags and text as one line) replaces `hotel_amenities`, `hotel_area` and
    `hotel_preferences`, so a removed tag is gone.
  - A one-way flight without nights also gets the nights card here (optional: it may need
    no hotel). Once the hotel card asks for something (an answer, or what it started with
    when left as it was), the nights are needed: the frontend says so on the card and keeps
    the button off (`nightsNeeded` in `frontend/src/cards.ts`), and the backend asks the
    cards again with `NIGHTS_FOR_HOTELS` (`cards_error`) rather than skip hotels silently.
    Clearing the hotel card makes the nights optional again.
- **`ask_hotels`** (`graph.py`) is **Search hotels** on a finished plan, offered in the chat
  under every finished plan ("Edit hotel search" when hotels were found). `POST
  /api/chats/{id}/plan/hotels` runs the same plan again with `hotels_only` set: `START`
  goes to `ask_hotels`, which asks for:
  - the nights: required. Empty when the trip has no stay length; filled in when the stay is
    measured in nights (a one-way flight or a drive), so they can change without new flights;
  - the hotel card;
  - the **hotel budget**: filled in with what's left of the trip budget after the
    recommended flight (`budget_left`), or the traveler's own from an earlier search, with a
    note saying which. A new amount is saved as `hotel_budget_set` and `hotel_search` uses
    it instead of what's left, even above the trip budget (the summary then says by how
    much: `over_total_note` in `plan_facts.py`). It lives only in this plan's state, so
    planning again drops it.

  Then `extract` saves the answers and goes straight to `hotel_search` and a new summary.
  Flight trends and flight search don't run, so the flights stay as they were. `{"cancel":
  true}` (`POST .../plan/hotels/stop`) ends without changes. A hotel-only boarding-pass edit
  (a one-way flight's or a drive's nights, or the hotel wishes from the bed icon) sends the
  answers with the request (`hotel_answers`): `ask_hotels` uses them without pausing. A
  chat gets `MAX_HOTEL_SEARCHES_PER_CHAT` (10) of these; cancelled ones don't count.

| Card | Input |
|---|---|
| Fly or drive, one-way or round trip (flights only), layovers | buttons |
| Travelers, budget | number |
| Return date | calendar (from the earliest departure) |
| Departure date | calendar for one date or a range, **or** typed text ("sometime in March"); a drive picks one day |
| Which place ("Which Greenville?") | buttons, **or** typed text (see [Places](#places-origin-and-destination)) |
| Origin, destination, activities, hotel | typed text |

## Hotel preferences and amenities

The existing hotel card can fill three fields in one extraction call. For example,
"near the Santa Monica Pier, free parking, wifi, my dog is coming, quiet" saves:

```json
{"hotel_amenities": ["parking", "wifi", "pet friendly"],
 "hotel_preferences": "quiet",
 "hotel_area": "Santa Monica Pier, Santa Monica, CA"}
```

`hotel_area` is one specific, named place to stay near (a landmark, campus, venue,
park or neighborhood), written by the AI as "official name, city, state code". Vague
places ("near the beach", "downtown") stay in `hotel_preferences`, and activities
alone never set it. Blank text saves `null`. An answer with only an area, or an area
in the first trip message, completes the hotel card. The hotel search looks the place
up and centers on it; see [hotels.md](hotels.md#searching-near-a-place).

Intake accepts only the tags in `AMENITY_TAGS`, lowercases them and removes
duplicates. If no valid tags remain, `hotel_amenities` is `null`. Other wishes,
including features without a matching tag, stay in `hotel_preferences`.
There is no separate amenities card, and an amenities-only answer completes the
hotel card (which is asked even when the request already gave amenities; see above). Tags describe general features: for example, the `parking` tag
does not guarantee that parking is free. The hotel search filters and ranks on
the tags, and one AI call rates hotels against `hotel_preferences`; see
[hotels.md](hotels.md#hotel-preferences-one-ai-call).

## AI model

The agent uses Claude through the Anthropic API (`services/agent/llm.py`). Add these
to your `backend/.env` (never commit it):

```env
ANTHROPIC_API_KEY=<your Claude API key>
LLM_MODEL=claude-haiku-5-5
```

`LLM_MODEL` can be any Claude model id, e.g. `claude-sonnet-5-5` or
`claude-opus-5-5`; larger models cost more per call. Requests run at low effort
(`EFFORT` in `llm.py`), since extraction is short and well specified. The key is
optional when the app starts; AI calls raise a clear error if it is missing.

## Trip dates and length

A departure is either an **exact date** (`depart_date`) or a **departure window**
(`flexible_start` to `flexible_end`). "Sometime in December" means the user can
leave on *any* day from December 1 to December 31. The window only describes the
departure; the user can also supply a fixed return date or a number of nights.
Any departure selected later must satisfy those details too.

Windows are for flights only. A drive's hotels are booked from its departure day, and a
window would only search the window's first day, so `compute_missing` asks a drive with a
window for one day. The card has no range (`exact_only`), says why (`hint`), and a window
typed in answer is asked again (`ERROR_TEXT["depart_date_drive"]`).

A round trip needs a return date or a stated stay length. If neither is known,
an exact departure asks for the return date and a departure window asks for nights:

| Trip | What intake needs | Card asked if missing |
|---|---|---|
| Drive (never asked one-way or round trip) | departure date or window, and `trip_nights` or `return_date` | "How many nights do you want to stay?" (number, 1 to 30), even after an exact departure: hotels are all a drive plans |
| One-way flight | departure date or window | none |
| Round trip, exact departure date | `return_date` or `trip_nights` (code fills in the other) | "When do you want to come back?" (date picker, from the departure date) |
| Round trip, departure window | `return_date` or `trip_nights`; both are kept if supplied and compatible | "How many nights do you want to stay?" (number, 1 to 30) |

A window asks for nights, not a return date: a picked return would fix the stay to
the whole span from the window's start to that date and cut every later departure
out of the window. Nights keep the departure flexible and give hotels and flight
trends a trip length. The nights card is a number box, so its answer is saved
without an AI call; out-of-range answers show the card again with "Enter a number
of nights from 1 to 30."

A return date the user **states** is still kept. "Sometime in December, return
December 15" preserves December 1–31 and the December 15 return; it does not ask
for nights. A fixed return can fall inside the departure window.

For this app, **"return by December 15" means the same exact return date as
"return on December 15"**. It is not a separate latest-return deadline.

If the user supplies nights instead ("sometime in December, stay 2 nights"),
intake accepts `trip_nights` without asking a return-date question. Stated nights
must be 1–30. A window plus return date without nights leaves the length unknown
until a departure is selected; the code does not invent a duration.

Date arithmetic is done in code, not by the AI: `normalize_dates` in `state.py`
runs every time trip details are validated, including when saved details are
loaded. It preserves valid window/return combinations and rejects incompatible ones.

- exact date + `trip_nights` → `return_date` = departure + nights
- exact date + `return_date` → `trip_nights` = nights in between when that is 1 to
  30; a same-day return or a longer stay is still accepted, with no `trip_nights`
- exact departure, both given and they disagree → `return_date` wins, `trip_nights`
  is recalculated
- exact departure, a new value for one of them ("actually 6 nights") replaces the
  value that was derived from the old one
- departure window + `return_date` → both are preserved; the return cannot be
  before the window starts
- departure window + `return_date` + `trip_nights` → return minus nights must fall
  inside the window, including its boundaries; the original window stays saved
- with a window, editing nights does not erase the return date, and editing the
  return date does not erase nights; an incompatible update is rejected
- switching from an exact date to a window drops the saved return date (it belonged
  to the old date, often derived from it + nights) and keeps the nights, unless the
  same answer states a return

For example, a December 1–31 window with a December 15 return and 2 nights implies
a December 13 departure. A December 2 return with 2 nights would require leaving
November 30, so it is rejected. A January 2 return with 2 nights is valid because
December 31 is inside the window.

`EXTRACT_PROMPT` only extracts what the user said ("stay 2 nights" → `trip_nights: 2`,
"for a week" → 7, "a weekend" → 2, "2–3 nights" → 3). It never turns nights into
a return date or a return date into nights.

## Terminal demo

From `backend/`, with the virtual environment active:

```bash
python -m services.agent.graph                         # uses LLM_MODEL
python -m services.agent.graph --model claude-sonnet-5-5
python -m services.agent.graph --json                  # also print the full results
```

Type a trip request, then answer each card. For buttons, type the option ("fly",
"round trip"); for dates, `YYYY-MM-DD` or `YYYY-MM-DD to YYYY-MM-DD`; for optional
cards, press Enter to skip. Like the real frontend, picker cards only take a value
that fits them (`round` and `$500` work; `dec 15` on the return-date card is asked
again), and only text cards and the departure card send typed text to the AI. When every required detail is known, the demo prints the
saved trip details, then a short readable section per planning node: fare trends by
quarter and the dates to try, each flight search and the cheapest 8 shortlisted
offers, and the hotel picks with their amenities and preference fit
(`services/agent/report.py`). Add `--json` to also print the full results the
frontend reads. Flight trends reads local historical data; flight search calls Duffel and hotel search calls
LiteAPI, so the demo makes real searches (counted toward the daily limits) but never
books anything. Each typed
answer costs one AI call; picker answers cost none. Hotel preferences add one more
AI call when they're set.

## Graph image

The demo saves `services/agent/trip_intake_graph.png` at startup. To render it
without calling the model:

```bash
python -m services.agent.graph --graph-only
```

Rendering uses the online Mermaid service, so it needs network access. Only the
graph's structure is sent. Git ignores the generated image.

## Using the graph from a route

`routes/trips.py` serves the graph over HTTP. Every route needs a signed-in user (the
session cookie from `/api/auth/session` or `/google`, or a bearer token) and sees only
that user's trips; another user's trip id is a 404.

| Route | What it does |
|---|---|
| `POST /api/trips {text}` | Starts a trip: a `chats` row (title = the text) and the graph thread `chat-<id>` (`start_state(text, model)`) |
| `POST /api/trips/{id}/resume {resume}` | Answers the card it paused on (`Command(resume=answer)`) |
| `POST /api/trips/{id}/back` | Back to the question before the current one: replays the graph from the checkpoint where it was first asked (found by walking this trip's checkpoint parents, skipping the same card re-asked), so the later answers are dropped. No AI or search calls; 409 when there's no earlier question. Trips report `can_go_back` |
| `GET /api/trips` | The user's trips, newest first: id, title, destination, status (`asking`, `planning`, `stopped`, `done`) |
| `GET /api/trips/{id}` | A saved trip, as the two routes above return it (the frontend reopens it after a refresh) |
| `DELETE /api/trips/{id}` | Deletes the trip and its saved graph state |

A trip is one **chat** (`routes/chats.py`): its messages are in `messages`, its plan is
the thread above. The chat routes need sign-in too:

| Route | What it does |
|---|---|
| `POST /api/chats {text}` | A new chat starting with this message; streams the agent's reply |
| `POST /api/chats/{id}/messages {text}` | The next message; streams the reply as `{"type": "chat"}`, `{"type": "text", "delta"}` pieces, then `{"type": "message"}` (or `{"error", "status"}`) |
| `GET /api/chats/{id}` | Messages (`kind`: `chat`, `plan` for a planning request, `summary` for the plan summary), the plan as the trip routes return it (or null), and usage against the limits |
| `POST /api/chats/{id}/plan {request?}` | Plans from the conversation (condensed by one AI call, `CONDENSE_PROMPT`) or from `request` (a boarding-pass edit); streams like the trip routes. Planning again starts the plan over |
| `POST /api/chats/{id}/plan/hotels` | **Search hotels** on the chat's finished plan, without searching flights again: adds a `hotels` message ("Search hotels in San Diego, CA", plus "for 4 nights" or "with new hotel wishes: ..." for an edit), then runs `ask_hotels` (its cards are answered with `POST /api/trips/{id}/resume`), `hotel_search` and a new summary. Optional body `{"answers": {"trip_nights": {"value": n}, "hotel_preferences": {"text": "..."}}}` searches at once without the cards. Not counted as a plan or a message; `429` after 10 in a chat. `409` unless the plan has finished |
| `POST /api/chats/{id}/plan/hotels/stop` | **Cancel** on the Search hotels cards: the plan stays as it was (no search, no summary) and the `hotels` message is marked `stopped`. `409` unless those cards are open |
| `POST /api/chats/{id}/plan/stop` | **Stop planning** on a question card: drops the unfinished plan (the chat is back to chatting) and marks its request `stopped`, which the chat reply and `CONDENSE_PROMPT` read as "nothing was planned". Still counts toward the plan limits. `409` unless the plan is waiting on questions |

Replies use `CHAT_PROMPT` (US trips only, short, never a live price) with the newest 12
messages and, once a plan exists, its facts from `services/agent/plan_facts.py`. When a run
finishes a plan, `SUMMARY_PROMPT` writes 2-4 sentences from those facts, saved as the
chat's next message and returned as the trip's `message`. If the hotels couldn't be
centered on the place asked for, a code-written sentence (`area_note`) leads the summary.
Earlier plans in the chat are marked as replaced for replies, and planning again also
reads what the latest plan used, so answers given on question cards carry over. Limits are in `routes/chats.py`
(`LIMITS`): 40 messages and 5 plans per chat, 150 messages and 15 plans per user per day.
Planning from the query box (`POST /api/trips`) checks the daily plan limit too.

Starting and resuming return `{id, pause, constraints, results, message}`; `pause` is the
card or optional stack to show, or null once planning is done. Graph state is saved with
LangGraph's `SqliteSaver` in the `DATABASE_URL` file (in memory for any other database).
Each user keeps their newest `MAX_SAVED_TRIPS` (30); starting another deletes the oldest
and its saved state (not while it's planning or answering: the next new chat does). The graph runs in a worker thread: a second request on a running trip
gets 409, and closing a stream stops the run after its current step.

### Live progress events

With `?stream=true` the answer is newline-delimited JSON, in this order of kinds:

- **Progress events** while a planning node works: `{"seq", "type", "node", ...}`, sent
  by `emit()` in `services/agent/events.py` (the full list of types and fields is in
  its docstring). The frontend's map and status line read them:

  | type | what it shows |
  |---|---|
  | `stage` | a planning node started or was skipped |
  | `say` | one status sentence, from a code template (never the AI) |
  | `places` | the two cities |
  | `candidates` | per side, the search radius (400 km) and every airport weighed, yours first: position, distance, usual fare, `verdict` (home, alternative, near miss, hub or skipped) and a short `reason` ("32% cheaper, but IND is cheaper", "no recent fare history") |
  | `airports` | each side's search airports: position, role (home, alternative, near miss, hub), drive minutes, average fare |
  | `flight_search` | one Duffel search: `started`, then `done` (offers, cheapest), `empty` or `failed` |
  | `flight_pick` | the recommended offer (`recommended_offer_id`) |
  | `hotel_center` | where the hotel search is centered: the hotel area, then the city on a fallback (`because`) |
  | `hotel_ring` | each radius as it's `searching`, then `done` (listed, priced, fit) |
  | `hotels` | the picks with their positions |

- `{"node": name}` when a node finishes (untyped: progress events also carry `node`,
  so clients tell them apart by `type`).
- `{"type": "ping"}` every 15 s while a step runs, to keep proxies from closing the stream.
- Last, `{"trip": {...}}` or `{"error": ..., "status": ...}`.

The final `trip` is the source of truth; events only show progress, with numbers from
the same data. Under `invoke()` (the terminal demo, the non-streaming route, unit tests)
`emit` does nothing. Example (Urbana → Orlando, staying near Walt Disney World):
`places` → `airports` CMI (home), IND (alternative), PIA (near miss), ORD (hub) → a
`flight_search` started/done pair per route → `flight_pick` IND → `hotel_center` Walt
Disney World → `hotel_ring` 3, 8, 15 km → `hotel_center` Orlando (`because:
over_budget`) → `hotel_ring` 10 km → `hotels`.

## Places (origin and destination)

Intake resolves the origin and destination **once** into exact US places, so hotels,
fare trends and flights can use the same city instead of each interpreting the name
(one "Greenville" could otherwise mean South Carolina for hotels and nothing for fares).
`extract` looks each new city up in our own tables (`services/location_service.py`,
loaded as described in [data.md](data.md#us-places-and-airports-location-lookup)), with
no AI and no API calls, and saves the result next to the text the user typed:

```json
"destination": "Greenville",
"destination_place": {"id": "us-sc-greenville", "city": "Greenville", "state": "SC",
                      "latitude": 34.8526, "longitude": -82.394,
                      "airports": ["GSP", "AVL"], "dot_market_id": 31871,
                      "flight_airports": ["GSP", "AVL"]}
```

Hotel search accepts this saved place, and fare-trend functions accept its market ID.
The flight-trends node uses the local location and fare services. Flight and hotel
search retain the planning contracts described below.

- `airports`: airports with scheduled flights within 120 km, closest first (for the
  flight search). A driving trip keeps the place but doesn't use them.
- `dot_market_id`: the DOT Table 6 market of the closest of those airports that has one
  ("Fort Worth" -> "Dallas/Fort Worth, TX"), or `null` (no fare history then). The very
  closest airport can be a general-aviation field that DOT puts in no market (Meacham,
  FTW, for Fort Worth; BJC for Denver), so it is skipped for the market but still
  listed in `airports`.
  `flight_airports` keeps the subset with a DOT market, closest first. Flight search
  uses only its first entry (the place's own airport) when flight trends has no
  airports; older saved places without that field use the first saved airport.
  This deliberately differs from Issue #21's literal closest-airport rule. Approval
  of this interpretation is still required; the behavior is preserved in this change.
- Only code fills `*_place`. The AI never sees or sets them, and changing the city text
  clears the old place, so a new city never keeps the old city's airports.

### How a city is matched

Whole names only, never part of one ("Charlotte" never finds "Charlottesville").
Case, extra spaces, "St."/"Saint", "Ft."/"Fort" and a trailing ", USA" don't matter. A
state can follow the city as a code or a name ("Greenville, SC", "Greenville, South
Carolina"; the AI keeps it when the user gives one). A few nicknames work too: NYC, LA,
SF, DC, Philly, Vegas, NOLA. A state's name alone ("Florida") isn't a city. Every
Census place counts, however small: "Atlantis" is Atlantis, FL (about 2,000 people).

| Matches | What happens |
|---|---|
| One ("Fort Worth", "Chicago", "NYC", "Greenville, SC") | Saved; no card |
| Several ("Greenville", "Charlotte", "Saint Louis", "Denver") | "Which Greenville do you mean?" card, biggest first |
| None ("Narnia") | The city card again, with the error below |

Most big cities share their name with a small town somewhere (Charlotte, MI; Denver,
PA), so a city name alone usually gets the card, with the big city first. Typing the
state ("Denver, CO") skips it.

A state does not guarantee a unique place: `Greenville, NY` offers
`Greenville (CDP; Westchester County), NY` and
`Greenville (CDP; Greene County), NY`. Likewise, `Waukesha, WI` offers its city and
village separately. These labels use the existing `city` field; the ordinary name
still matches both. Each option has a distinct GEOID-suffixed ID, and selecting it
saves that entity's own coordinates, airports and market. The question remains
"Which Greenville do you mean?". A complete qualified label can also be looked up
exactly (case and whitespace aside); an unknown qualifier is rejected. Partial
county-name interpretation is not implemented.

### The place card

```json
{"type": "required_question",
 "card": {"field": "destination_place", "text": "Which Greenville do you mean?",
          "input": "choice", "allow_text": true,
          "options": [{"value": "us-nc-greenville", "label": "Greenville, NC"},
                      {"value": "us-sc-greenville", "label": "Greenville, SC"},
                      {"value": "us-tx-greenville", "label": "Greenville, TX"},
                      {"value": "us-ms-greenville", "label": "Greenville, MS"},
                      {"value": "us-wi-greenville", "label": "Greenville, WI"}]},
 "error": null}
```

- It comes right after its city card, with the five biggest matches, biggest first.
- Picking an option (`{"value": "us-sc-greenville"}`) is saved directly, with no AI
  call. An id that isn't one of the card's options shows the card again with "Choose
  one of these places, or type the city with its state."
- Typed text (`{"text": "the one in Texas"}`) goes through the AI as a new city
  ("Greenville, TX") and is looked up again.
- A city that isn't found shows the city card with: *We couldn't find that city in
  the US. Try adding the state, like "Greenville, SC".*

The terminal demo reads the location tables from the database in `DATABASE_URL`, so
load them first; if they are missing or empty it stops with the command that loads them.

## Planning nodes

After intake, three nodes gather prices. Each one writes **one** key of `TripState`
and never changes `constraints` or another node's key:

```
intake done ─┬─ fly ──► flight_trends ─► flight_search ─┐
             └─ drive ──────────────────────────────────┴─► hotel_search ─► planning (evaluator later)
```

| Node (file in `nodes/`) | Writes | Contract in `state.py` | Data | Tests |
|---|---|---|---|---|
| `flight_trends.py` | `flight_trends` | `FlightTrends` | DOT Table 6 (our DB) | `tests/test_flight_trends.py` |
| `flight_search.py` | `flight_offers` | `FlightOffers` | Duffel | `tests/test_flight_search.py` |
| `hotel_search.py` | `hotel_options` | `HotelOptions` | LiteAPI | `tests/test_hotel_search.py` |

`flight_trends` implements local historical analysis, and `flight_search` implements
live searches using the guarded Duffel client and helpers in `services/flight_service.py`.
`hotel_search` computes its input dates, rooms and budget before returning an empty
stub result.
`tests/planning_fixtures.py` has sample trips and `assert_contract`, which checks
status, required top-level keys, allowed keys and non-success reasons. The node
tests also assert every successful payload field and its nested contract.

**Shared rules** (the comment block above the contracts in `state.py`):

- **Status:** every result has `status`: `"ok"`, `"skipped"` (the node doesn't apply,
  e.g. flights on a driving trip) or `"empty"` (it ran and found nothing), plus a
  `reason` when it isn't `"ok"`. An `"ok"` result has every key of its contract.
- **Fallbacks:** each node works without the result before it.
  - Flights without trends search each place's own airport on the trip's dates.
  - Hotels without flights: the full budget, and dates from the trip.
- **Data only:** prices come from Table 6, Duffel or LiteAPI, never from the AI. Live
  results have `fetched_at`. Dates are ISO strings and money is USD.
- **Window → dates:** `flight_trends` produces `candidate_dates` that satisfy the
  original window and the supplied return details:
  - Nights only: up to 3 departures inside the window, returning `trip_nights` later.
  - Fixed return only: up to 3 departures inside the window and before the fixed
    return, all using that same return date.
  - Fixed return and nights: the single departure given by return minus nights.
  Flights and hotels use those concrete dates.
- **Flight search dates:** flight search validates trend candidates and uses them as seeds for
  `_initial_departure_dates()` in `services/flight_service.py`. The helper chooses
  at most 3 initial dates; exact departures use one search date. One-way flight
  searches never add a return leg, even with nights for hotels.
  - Flexible choices minimize exposure to actual/observed nationwide US federal
    holidays and their adjacent days on departure and return, using the
    [OPM calendar rules](https://www.opm.gov/policy-data-oversight/pay-leave/federal-holidays/).
    Observed New Year's Day can affect the preceding December. A holiday-only
    window remains searchable, and explicit dates are never shifted.
  - The least holiday-affected dates are divided into up to 3 chronological groups.
    Each group prefers dates outside March 8–24 (a coarse spring-break heuristic,
    not a school calendar), then Tue/Wed/Sat departures, then valid trend seeds.
    Ties favor proximity to the window's start, midpoint or end, then earlier dates.
    Duffel fares from those probes determine which neighboring dates to try next.

**What each node reads:**

- **`flight_trends`**: the places' DOT markets and coordinates, the dates, budget and
  travelers. It tells flights where and when to search (`search_airports`,
  `candidate_dates`).
- **`flight_search`**: `search_airports` and `candidate_dates` (fallback: each place's
  own airport and the trip's dates), travelers and `max_connections`. It searches only
  the airports trends lists (trends decides; flight search orders the searches), and
  marks an offer `from_alternative_airport` when its airport is in a trends option
  (suggested alternative, near miss or hub). All Duffel calls
  go through one guarded client limited by `DUFFEL_DAILY_SEARCH_LIMIT`. It writes
  up to 20 shortlisted offers with measured `metrics`, `cheapest_total`,
  `recommended_offer_id` (the `best_balance` offer, else the cheapest: the flight the
  hotel dates, hotel budget and frontend follow; `flight_service.recommended_offer`), and a
  `searches` list with each search's airports, dates, kind (`home`, `alternative`,
  `near_miss`, `hub`), offer count, cheapest price or error, so a route with no flights is
  visible.
  See [flights.md](flights.md) for setup, ranking and a test-mode run.
  - Duplicate airports/dates and identical origin/destination airport pairs are
    excluded. Routes are searched in priority order: (1) home to home, main airports
    first, then each place's own airport; (2) an alternative, then the hub, against
    the other side's main airport; (3) alternative to alternative; (4) a near miss
    against the other side's main airport only. A side with no home airport
    (Portsmouth, NH) searches its hub first; its log entries still say `hub`.
  - **Probe, widen, extras.** The main home route is searched on up to three
    initial dates; the cheapest becomes the date for every other route. While
    searches remain: probe dates within 5% of the cheapest, then the days next to
    the chosen date on the cheapest route, then the cheapest alternative routes to
    the other side's remaining home airport. Trend candidates must satisfy the
    original departure bounds, return and nights.
  - **Safety net.** When every search so far found nothing, the searches left try
    every route on the other probe dates too (the widen step only tried them on the
    first probe date, which was a guess without prices).
  - **Stop limit.** Duffel is searched with no stop limit (`max_connections=None`),
    and the user's limit is applied afterwards: dates and routes are chosen from
    offers within the limit when there are any. When none fit, the shortlist shows
    the fewest stops found instead of nothing and sets `stops_relaxed: true`.
  - **Missing airlines (`coverage`).** Duffel doesn't sell every airline (Delta,
    United and Southwest are missing for us). When a searched route's largest
    airline in Table 6 (`largest_carrier`, at least 30% of passengers) has no offer
    while other airlines on that route do, a note names it with its share, its
    homepage and a Google Flights link for the same airports and dates. A route with
    no offers at all gets no note (it says nothing about one airline).
  - **Sales horizon.** Airlines sell about 330 days ahead (`SALES_HORIZON_DAYS`). Probe
    dates whose return (or one-way flight) is later are dropped; when none are left,
    nothing is searched and `reason` says flights aren't on sale that far ahead. The app only shows these links; it never reads those
    sites.
  - `MAX_SEARCHES_PER_TRIP = 10` in `nodes/flight_search.py` caps each node run at
    ten guarded search attempts, in addition to the client's daily limit. Failed or
    blocked attempts consume a slot. The order means the cap cuts extras and the
    lowest-priority routes first; reaching it while routes remain reports
    `"per-trip search limit reached"`. Destin → Tampa on an exact date takes 2
    searches.
  - A near miss's offers are shortlisted only when its cheapest live offer beats
    the home airports' cheapest (or the home airports found nothing).
  - Each search requests all returned offers. Expired, non-USD, malformed and
    incomplete offers are excluded; the combined results are deduplicated by offer
    ID and checked for expiry again before shortlisting.
  - The shortlist includes the cheapest, fastest, best balance and cheapest
    eligible trends alternative when available. Ranking weighs price, door-to-door
    time (flight time plus `metrics.drive_min`, the estimated drive to and from the
    airports from trends' `drive_minutes`), stops and layovers, so a nonstop from a
    hub 2.5 hours away is weighed against a connection from the local airport. Of
    offers with the same price, airline, airports and dates at different times, only
    the two quickest are kept. Similar low-risk itineraries can displace offers with
    overnight connections or airport changes. Results are sorted by fare.
  - `searches_made` counts calls to the guarded search helper, including failed or
    blocked attempts. The daily HTTP allowance is maintained by the client per
    process. The node continues after individual search failures and stops if
    credentials or the allowance block further requests. It reports failures in
    `reason` and retains usable offers with `"ok"` status. A search with no usable
    offers returns `"empty"`, so hotels retain the full budget.
- **`hotel_search`**: the stay dates (from the recommended flight, `recommended_offer_id`,
  else trends' first candidate dates, else the trip's own dates), rooms (one per 2
  travelers) and the hotel budget (budget minus the recommended flight's total). A
  flight landing before 6 am local time checks in the night before
  (`EARLY_ARRIVAL_HOUR`). With no stay length (no `trip_nights` and no return date), it
  is `"skipped"`; one-way flights are offered an optional nights card so they can get
  hotels (a drive's nights are required). These
  inputs already work in the stub. Without flight/trend dates, a window plus
  return and nights uses return minus nights for check-in. Otherwise it uses the
  exact departure or window start, with checkout from the return date or nights.


## Issue #34: flight trends and alternative airports

`flight_trends` reads the resolved places, trip dates, travelers and budget and
returns only `{"flight_trends": result}`. It does not change constraints or another
node's state. The result follows the existing `FlightTrends` contract: a successful
analysis includes `home`, `options`, `chart`, `search_airports`, `drive_minutes`,
`candidate_dates` and `budget_check`. The home route remains present when it has no
fare history; `home.limited_history` is true when it has fares but fails the
fresh-history rule below (Champaign → Denver has three rows and none in Oct–Dec, so
its $324 is an all-year average), and the demo marks it as a rough guide.
`drive_minutes` gives each search airport's approximate one-way drive from the
place's center (straight-line km × 1.3 at 100 km/h; Urbana to ORD ≈ 2.7 h, to IND
≈ 2.2 h), which flight ranking adds to flight time.
All computation uses local data and code; this node makes no model or external API
calls.

### Candidate markets and fare selection

Each side measures from its own resolved city center to the nearest eligible
airport in each DOT market. A market qualifies within an inclusive **400 km
straight-line radius**, excluding the home market and any market smaller than it.
Equal-size markets qualify. Without a home market, the size filter is omitted.
ORD and MDW are one Chicago candidate, using the nearer eligible airport's
unrounded distance. Arrival distances use the destination's coordinates.

Market size uses one shared set of the dataset's newest four loaded year/quarter
pairs, or all loaded pairs if fewer than four exist. An absent market contributes
zero in that window. Normalizing unordered market pairs before counting their
passengers prevents duplicate routes or multiple airports from inflating a market.
The sum is a relative passengers/day index, not annual unique travelers. Details
and airport-evidence limitations are in [data.md](data.md#issue-34-comparison-data).

Selection fares average usable, positive, finite each-way route fares in the trip's
relevant quarters across all loaded years. Rows have equal weight; the calculation
is neither passenger-weighted nor an average of quarter means. An all-year mean is
used only when no usable fare exists in the requested quarters. Exact round trips
cover departure through return; one-way exact trips use the departure quarter.
Flexible trips use the departure-window quarters for comparison. `home.avg_fare`,
`options[].avg_fare`, savings and the budget estimate all use this selection-fare
basis across available years; the chart separately shows each seasonal mean.

For each side, select at most one alternative against the **original home fare**.
It must cost at most `0.80 * home_fare`, inclusively; if the home fare is missing,
any usable alternative fare can qualify, with unavailable savings left null.
Start with the cheapest candidate, breaking equal-fare ties by market ID. A closer
candidate replaces that original cheapest only when both conditions hold:

- `cheapest_fare >= 0.85 * closer_fare`
- `closer_distance <= 0.80 * cheapest_distance`

Among qualifying replacements, distance wins, then fare, then market ID. These
tests always use the original cheapest, never successive replacements. A closer
$100 route can replace $85, but cannot replace $84; the distance reduction must
also reach 20%. Comparisons use unrounded values. Named constants define the
radius and percentage thresholds; dollars are rounded only for presentation.

**Near miss.** Each side can also have one near miss, listed in `options` with
`suggested: false`: the closest other candidate within 150 km that is cheaper than
home but misses the 20% rule, and is at least 10% cheaper or saves at least $75 for
the trip (fare savings × travelers × directions). It needs a home fare. It is
searched by flight search and charted (every airport weighed gets a line in
`chart.series`, with its `kind`), but not used for candidate dates; the reply
mentions it only when live prices confirm it. Colorado Springs → Denver (18.3%,
115 km) and Santa Barbara → Los Angeles (18.8%, 125 km) are near misses.

**Fresh history.** An alternative or near miss needs current fares: rows in at least
4 of Table 6's newest 8 loaded quarters, one of them in the trip's quarter
(`has_fresh_history`, `FRESH_QUARTERS`/`FRESH_MIN_ROWS` in
`fare_trends_service.py`). A route without it is not a candidate. New Haven → Detroit
had only three 2025 rows, none in Jan–Mar, and was picked for Portsmouth, NH on an
$80 average; it is now rejected.

**Hub.** Each side can also have a hub (`kind: "hub"`, `suggested: false`): the
busiest market within 250 km (`HUB_MAX_KM`), searched whatever its average fare,
since averages don't show nonstops (Chicago for Urbana; Boston for Portsmouth). It
adds a route and never replaces the alternative; there is none when the busiest
market is home or already the alternative or near miss. Its `avg_fare` may be null.
Every option and `home` also carry the route's `largest_carrier`/`largest_share`
from Table 6's newest quarter, used for flight search's coverage notes.

### The five decisions

1. **Dates:** preserve an exact normalized departure/return pair. For a flexible
   departure window, split its inclusive bounds at calendar-quarter and year
   boundaries. Use home seasonal fares if any relevant home quarter has history;
   otherwise use the lowest seasonal fare among selected alternatives. Ignore
   missing fares, choose the earliest segment on a fare tie, and choose the earliest
   segment if all fares are missing. Return that segment's first, lower-middle and
   last departures, deduplicated and chronological (at most three). Round-trip
   returns are departure plus `trip_nights`, even when they extend beyond the
   departure window. A saved fixed return next to a window is normalized away by
   `TripConstraints`; it is not an extra return bound. One-way returns are null.
   Missing trip type, departure inputs or a required round-trip stay produce
   `empty` before data access, rather than a fabricated departure or stay.
2. **Combined route:** compare departure alternative → home destination and home
   origin → arrival alternative independently against the same home route. The
   result lists selected departure then selected arrival alternatives, and the
   chart keeps home first. There is no combined-alternative route or new `side`
   value. Both selected airport groups can be offered to the future flight search;
   historical savings do not claim a fare for every possible airport combination.
3. **Status:** preserve the existing flight skip rules and exact reasons:
   `"not a flying trip"` and `"origin or destination not resolved to a place"`.
   Skip before accessing local data. Completed analysis is `ok` even without fare
   history. Required-data access failures produce `empty` with a reason, including
   database failures and an airports table without verified market sources (an
   older load: rerun `python -m scripts.ingest_locations`); programming errors are not hidden by a blanket exception handler. Non-success results do not claim a completed analysis.
4. **Search airports:** an airport is eligible only when its market came from
   Table 1a or the loader's checked `MARKET_FIXES` (`Airport.market_source`
   `"table1a"`/`"fixed"`, recorded by `ingest_locations`; a Table 6 name match is
   not trusted). Each market's airports are ranked by `Airport.passengers` (Table 1a
   passengers/day, largest first), then distance; airports under 100/day are
   dropped while their market has a bigger one. `search_airports` per side lists
   the home market's main airport, the place's own airport (first of
   `flight_airports`) when different and over the same 100/day floor (Los Angeles'
   HHR is never searched), then the alternative's, near miss's and hub's
   main airport. When the home market has no searchable airport (Portsmouth, NH:
   PSM isn't verified), the hub's main airport comes first. Without a home market,
   only verified place-associated codes enter the home group, then the place's
   hand-checked Alaska/Hawaii airports (`NO_MARKET_AIRPORTS`: DOT's tables cover only
   the 48 contiguous states, so ANC or HNL have no market and would otherwise never
   be searched). A non-null market or membership in `Place.airports` alone is
   insufficient. `options[].airports` lists the whole market, main first.
5. **Budget:** estimate flights using the home route's selection fare times the
   number of travelers, multiplied by two for a round trip and one for one-way.
   Round-trip doubling is an estimate. `typical_trip_total` is rounded to cents;
   `fits` compares the unrounded flight estimate with the whole trip budget.
   Missing fare or travelers leaves the estimate null; a missing budget leaves
   `fits` null. The service also returns no estimate without a trip type; the node
   reports that incomplete trip as `empty` before date resolution. A true result covers flights only and does not imply that
   hotels or other trip costs fit. The hotel consumer still subtracts actual
   `flight_offers.cheapest_total`, never this historical estimate.

### Chart and downstream contracts

The chart has Q1–Q4 arithmetic means across loaded years, with explicit null gaps.
It never interpolates or substitutes the all-year mean for a missing quarter.
Home remains the first series even when all four values are null, followed by
selected alternatives. Its note identifies DOT Table 6, average each-way USD and
the historical nature of the figures. Its year range is the union of years in
the displayed routes, or `"No fare history"` when none have data. Distances in
options are straight-line km.
The separate service heuristic `straight_line_km * 1.3 / 80` gives approximate
driving hours; `RouteOption` has no driving-time field, so the node does not extend
the contract or report ground-transport costs.

Issue #34 left the flight-search node as a compatible stub. Issue #35 now executes
airport/date searches using the trend result as input; see [flights.md](flights.md).
The existing `hotel_search.stay_dates`
consumes the first candidate from an `ok` trend result, unless concrete flight
results take precedence. Candidate dates are ISO strings; one-way null returns
remain compatible with the hotel's existing no-stay behavior.

### Offline verification

Run from `backend/` with the existing installed dependencies:

```bash
.venv/bin/python -W always::ResourceWarning -m unittest discover -s tests
```

The service tests cover market-size aggregation, inclusive thresholds, tie
boundaries, airport eligibility and seasonal sampling. Node tests exercise the
actual adapter, preserve skip behavior, inject database failures, validate the
complete payload with `assert_contract` and deeper field assertions, and pass its
date pairs to the unchanged downstream helpers. No live API call is required.

Recorded verification on November 6, 2026, ran directly in the repository on
`feat/issue-34-flight-trends`, based on commit
`110fa94dbc496f48d10beff2b6da69a32d890dff`. The full suite passed **309 tests in
1.517 seconds**, with exit status 0 and `ResourceWarning` enabled as above. No
resource warnings, failures or skips were reported. This includes all 29 node
tests and the 74 trip-loop tests. The earlier 144-test targeted run also passed.
The successful full run supersedes the earlier missing-dependency import failure.

Trip-loop tests now bind both `extract` and `flight_trends` to the fixture's
in-memory database and supply fixture airport metadata. Teardown disposes that
database. The flying-trip regression check rejects connections to the application
engine; it caught the original isolation defect before the fix. The graph nodes
and their queries still execute, with no dependency substitutes or test skips.

Final submission preparation reused these recorded results after reviewing the
source changes and verification evidence. Only documentation changed during that
preparation; the full suite was not rerun. The existing environment's installed
distributions match the unchanged `backend/requirements.txt` pins.

Run the actual node against already available files without copying the database:

```bash
python -m scripts.verify_flight_trends_node --database /path/to/database.db --table1a /path/to/dot_table1a_airports.csv
```

The default inputs are Urbana, IL → New York, NY, January 15–22, 2027, two travelers,
round trip and a $2,000 whole-trip budget. The report includes explicit constraints,
the actual node result, `assert_contract` validation and service diagnostics. It
opens SQLite with `mode=ro` and `query_only` and verifies the database and metadata
hashes are unchanged. The recorded [real-data output](issue-34-real-data.json) is
separate from fixture tests. No data download, ingestion or external call is needed.

The node run repeated in this checkout used 105,115 Table 6 rows spanning 2022 Q1–2026 Q1,
31,828 place rows and 502 airports. The shared market-size window was 2025
Q2–2026 Q1. Home fare was $343.95 each way; Chicago was selected at $179.09,
saving $164.86 each way over 190.17 straight-line km. No arrival alternative met
the market-size filter. Search codes were CMI, MDW, ORD at departure and LGA, EWR,
JFK, HPN, ISP, SWF at arrival. The exact January 15–22 pair was retained, and the
home flight estimate was $1,375.79 with `fits: true` against $2,000. The output
passed `assert_contract`, preserved the input state and left both data hashes
unchanged. The JSON includes all four chart quarters and raw service diagnostics.

## Refreshing a selected flight offer (Issue #35)

`services.flight_service.refresh_offer(offer_id, travelers, *, from_alternative_airport=False)`
fetches one offer's current details with `GET /air/offers/{offer_id}` through the
same guarded Duffel client. Pass the original traveler count so per-person pricing
is calculated correctly, and the original alternative-airport flag when applicable.
It returns a newly parsed `FlightOffer` with the latest total, expiry, itinerary and
baggage metrics. Selection tags start empty because updated prices require reranking.

Each invocation with valid inputs makes one counted HTTP attempt, with no automatic
retry. Invalid inputs raise `ValueError` before a request. Missing credentials or an
already-reached daily limit block the request before an HTTP attempt is counted.
Unavailable, expired, non-USD, partial or malformed offers raise
`DuffelError`. This is an explicit service helper; page reloads and graph execution
do not invoke it automatically.
