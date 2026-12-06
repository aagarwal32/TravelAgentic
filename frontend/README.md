# Frontend

Vite + React + TypeScript app for the trip-planning agent. This is the barebones agent
page: describe a trip, answer the agent's question cards, then see the raw results.

```bash
cd frontend
npm install
npm run dev        # http://localhost:5173
```

## Chats

Each trip is a chat with the agent. The floating **Chats** panel on the left
(`ChatList.tsx`; a drawer on small screens) lists them with search, a filter (All,
Planned, Chatting) and **+ New** (starts a new chat; the nav has no separate "New trip").
On large screens it shrinks into a sidebar button inside the chat panel's top-left corner
when the agent starts planning (the panel slides left, giving the map room), and grows
back out of the button when clicked; its **‹** button collapses it any time. It isn't
collapsed again in the same plan after you reopen it. A new chat opens on the query box, whose example
trips are typed out letter by letter (green fading to grey, one line each;
`TypedSuggestion` in `Conversation.tsx`); **Tab** in the empty box fills in the one shown:

- Type a trip and press **Plan trip** to plan it straight away, or press **Chat with the
  agent first** to talk it over (`chats.ts`, `POST /api/chats`).
- **Plan this trip** (or **Plan again from this chat**) is offered as a suggestion under the
  agent's latest message (`Suggestions` in `Conversation.tsx`), not under the message box. It
  plans from the conversation: the agent fills
  in what it learned and asks only what's still missing (or searches at once).
- The chat shows the conversation, then the plan (questions, the live map, the results)
  where it was started, then the agent's short summary; you can keep chatting about the
  plan and plan again. Boarding-pass edits re-plan inside the same chat, after a confirm
  ("This plans the trip again"; Cancel goes back to the editor with the change kept). A
  flight's corner ("Flight · One-way") switches it between one-way and round trip. Once
  the plan has finished, two edits search hotels only and keep the flights: the nights of a
  one-way flight or a drive, and the hotel wishes (the bed icon in the corner, next to the
  travelers and budget icons; `hotelCard`/`hotelOnlyEdit` in `editTrip.ts`).
- Question cards have **Back** (the previous question) and **Stop planning** (back to the chat,
  `POST /api/chats/{id}/plan/stop`; the divider then reads "Planning stopped"). On the optional
  cards, clicking a chosen option again clears it. Travelers isn't asked: it's 1 unless the
  request says otherwise.
- A finished plan offers **Search hotels** (amber, a magnifying glass) under the summary, or
  **Edit hotel search** when hotels were found. It's a step of its own in the chat ("Search
  hotels in San Diego, CA"): the nights (required), the hotel card and the hotel budget
  (filled in with what the flight leaves, with a note), then a hotels-only search on the
  same plan (`searchHotels`/`stopHotels` in `chats.ts`). After 10 in a chat it says so instead. The flights stay where they were, with the first summary; the hotels show under
  the new step (`Results` `part`), then a new summary. Only the latest search keeps its hotels.
  On the optional cards, hotel wishes make the nights required (`cards.ts`).
- Deleting a chat (the trash icon on hover) asks in its row: Cancel or Delete.
- Usage limits (per chat and per day) come back as a message saying what to do.
- Clicking a hotel card opens it in place with the hotel's details (`hotels.ts`,
  `GET /api/hotels/{id}`): photos, description, amenities (the ones asked for highlighted),
  check-in and check-out times, the rooms available for your dates with prices, and room
  types. The photo strip scrolls sideways (or with its ‹ › buttons); clicking a photo opens
  it larger, where ‹ › or the arrow keys step through them. Each room type is one line;
  clicking it opens all its details (`Modal.tsx`). The map flies in close to that hotel in 3D. Clicking another hotel card (or pin)
  switches to that one; a click outside or Esc deselects (the map goes back to the hotels,
  the card stays open); Minimize closes the card.
- A finished plan's map stays on the hotels (where the planning playback leaves it); scrolling
  the results doesn't move it. The round button at the map's top right switches to the whole
  route (route icon) and back to the hotels (pin icon); "Show on map" on a flight shows the route.
- The pin where the hotel search was centered (the place asked for, ★, or the city) stays with
  the hotels. In the route view, or whenever the map is well zoomed out from the hotels (by
  hand or by any camera move: 1.5 zoom levels past their close-up), it stands in for them, as
  "Orlando · 4 offers"; clicking it flies back to the hotels.
- The message box is always at the bottom of the chat panel: the conversation (and the plan)
  scrolls above it, so it stays in view however far up you scroll, and sits at the bottom
  even when the chat is short. It's hidden only while the planner asks or runs.
- The chat sits in its own padded, translucent container; by day the query box's
  headline and text are dark, over a light haze, so they read against the light map.

## Date cards

The departure and return cards use our own calendar (`Calendar.tsx`), not the browser's
date input: two months side by side (one when the card is narrow), days before today (or
before the card's `min`) disabled, and about a year ahead at most. A range takes two clicks,
start then end. Arrow keys move by day and week, Page Up/Down by month. Dates are local
`YYYY-MM-DD` strings built in `dates.ts`, never through `toISOString()`, which would shift
them to UTC. Checks: `src/dates.check.ts`, `tests/calendar.spec.ts`.

## Light and dark

The app follows the map: light by day, dark at night (US Central time), or whatever
**Appearance** in Account says (Auto, Light, Dark; `map/theme.ts`). `App.tsx` sets
`data-theme` on `<html>`, and `index.css` does the rest:

- Components are written for the dark look. In light mode every Tailwind color scale is
  mirrored (950↔50, 900↔100, … 600↔400, and `white` becomes near-black), so `text-white`
  is dark text, `bg-slate-950/45` near-white glass, and `text-amber-200` a readable amber-800.
  `glass` turns to white frosted glass.
- `light:` styles apply only in light mode, for what the mirror doesn't cover. Inside them,
  use `paper` for a true white and `ink` for near-black (neither flips), or a hex color.
- The map's lines and pins have day colors in `map/TripMap.tsx` (`LINES`, `PIN`, `LABEL`):
  a darker blue route, a red destination pin, and white hotel price pills with dark text (the
  selected one dark). `amber-300` isn't mirrored, so fills and outlines stay golden; amber
  text on hotel cards becomes a blue link or grey by day.
- The idle globe (home, empty query box) draws each example trip's route as it's typed in the
  box (`map/idleRoutes.ts`, `map/IdleRoute.tsx`): circles pulse at the start, any connection
  and the end, the line (dashed for a drive) fades out with the text, and the camera doesn't
  move. A lone city only pulses. Nothing with reduced motion.
- Map buttons (`map/MapControls.tsx`, large screens, once a trip is being planned): zoom in and out, and a
  compass pad that faces the camera north, east, south or west; the middle needle turns with
  the map and faces north again. Not in the browser tests: they run without a Mapbox token.
- Hotel review scores are a colored pill by the card's label (`RatingPill` in `Results.tsx`):
  8+ Great (green), 6–7.9 Okay (yellow), below 6 Poor (red). The hotel's key photo fills the
  card's left side; it's also first in the opened card's gallery, to see it full size.
- Flight cards: each flight (going, and coming back) leads with its airline's logo
  (`AirlineLogo.tsx`; initials without one) and lists its connections ("1 stop (DFW)").
  Clicking a flight's route line shows that flight on the map: the departure in blue, the
  return in red, through its connections, each marked with its layover. While flights are
  searched, the live panel lists the airlines found, with their logos.

## Sign in

The floating navigation bar (`Nav.tsx`) has the pages: **Agent** (`/`, the planner),
**Explore** (`/explore`, a placeholder for now), and on the right **Login** (`/login`) or,
once signed in, **Account** (`/account`: your details and saved-trip count, Appearance, and Sign out;
clicking Account again goes back to the page you were on).
Pages live in `pages.tsx`; `router.ts` keeps them in step with the URL and the back button.

Anyone can view every page and type a trip; planning it needs an account, so "Plan trip"
sends a guest to Login (what they typed is kept). The Login page (`SignIn.tsx`, calls in
`auth.ts`) has password sign-in with a username or email, account creation, and **Continue
with Google** when `GOOGLE_CLIENT_ID` is set in `backend/.env` (the app reads it from
`GET /api/auth/config`). The session is the backend's HTTP-only cookie; a 401 from the trip
routes returns to Login. The open trip is remembered per user in this browser, so a
refresh reopens it. The mock backend signs in as a demo user. The whole app uses Inter;
numbers use its tabular figures (`font-mono` in `index.css`).

- **Google:** add `http://localhost:5173` (the Vite dev origin) to the OAuth client's
  **Authorized JavaScript origins** in Google Cloud, next to `http://localhost` and
  `http://localhost:8000`, and open the app at `localhost`, not `127.0.0.1`.
- The sign-in routes check that the request's Origin matches its Host. The Vite proxy keeps
  the browser's Host (`changeOrigin: false` in `vite.config.ts`), so they match in dev.
  `API_TARGET=http://localhost:8767 npm run dev` points the proxy at another backend.

## Backend connection

`src/api.ts` calls the FastAPI trip routes (`backend/routes/trips.py`) when
`VITE_USE_MOCK=false`, and an in-browser mock (`src/mock.ts`) otherwise. The mock
follows the agent's card order and answer rules but always asks every required
question and returns sample results.

```bash
cp .env.example .env.local   # VITE_USE_MOCK=false: use the real backend
```

Restart `npm run dev` after changing it. In dev, Vite proxies `/api` to
`http://localhost:8000`, so start the backend first (see the root README); it needs
`ANTHROPIC_API_KEY`, `DUFFEL_API_KEY` and `LITEAPI_API_KEY` in `backend/.env`.

| Route | Body |
|---|---|
| `POST /api/trips` | `{ "text": "..." }` |
| `POST /api/trips/{id}/resume` | `{ "resume": { "value": ... } \| { "text": "..." } \| { "answers": {...} } }` |
| `POST /api/trips/{id}/back` | none: back to the previous question (the **Back** button on question cards, shown when `can_go_back`) |

They return `{ id, pause, can_go_back, constraints, results, message }`; see `src/types.ts`. The app
calls them with `?stream=true`, which sends progress events (`{"seq", "type", "node",
...}`: airports, each flight search, the hotel center and radius rings; see
[docs/agent.md](../docs/agent.md#live-progress-events)) while a step works, `{"node": ...}`
lines as each agent step finishes, `{"type": "ping"}` every 15 s while a slow step runs,
then `{"trip": ...}` or `{"error": ..., "status": ...}`. The search panel ticks off steps
from the `{"node"}` lines; `api.ts` passes progress events to an `onEvent` callback.

- Closing the stream (the app aborts it on "+ New") stops the run after its current
  step, so an abandoned trip doesn't keep making Duffel or LiteAPI calls.
- A second request for a trip that is still running gets `409`.
- Errors show the AI's or the location data's own short message; anything else is
  logged on the server and shown as a generic "Something went wrong…" line.

## Checks

```bash
npm run build && npm run lint
npm test                     # every src/**/*.check.ts below (scripts/run-checks.mjs)
npm run test:e2e             # Playwright browser tests in tests/ (stubbed API; starts its own dev server)
# Without Playwright's browsers installed, use your Chrome: PLAYWRIGHT_CHANNEL=chrome npm run test:e2e
# (or install them once: npx playwright install chromium). Output goes to test-results/, which git ignores.

# Or one check at a time:
node src/mock.check.ts       # walks the mock through a full trip
node src/editTrip.check.ts   # boarding-pass edits restate the trip correctly
node src/bookingLinks.check.ts  # Google Flights / Booking.com links
node src/api.check.ts        # reading the trip stream: steps, progress events, errors
node src/format.check.ts     # date labels show the year outside the current year
node src/live/live.check.ts  # live map playback of a recorded stream (src/live/fixtures)
node src/map/theme.check.ts  # day/night map by US Central time, and the Account override
```

## Live planning map

While the agent plans, `src/live/` plays its progress events on the map and in the
"Working on it" panel. Each side zooms into its 400 km search radius and every airport
weighed drops in one at a time, yours first: kept ones in their role's color, skipped
ones grey with ✕, the latest with its reason ("32% cheaper, but IND is cheaper"). Each
search then draws its arc (dashed while searching, then a price or a grey ✕), the
recommended route brightens, the camera flies to the hotel area and its search rings
grow, and the center moves to the city on a fallback. The panel shows the steps, one
status line for what's on the map right now, and "What I decided": only the agent's
main points, written by the backend.

- `reduce.ts`: events → playback items (each airport and hotel is its own item) → map
  state, comments and camera moves. Pure, so `live.check.ts` replays a recorded stream.
- `usePlayback.ts`: shows one item at a time for its `dwell` time (~45 s for a typical
  trip), however fast the backend answered; the results appear when playback ends.
  "2× speed" is in the panel (there's no Skip: results can't show before the backend has
  them); reduced motion skips to the end.
- The mock backend plays a scripted run (Chicago → Miami, landing at FLL, with a South
  Beach hotel area that falls back to downtown), so the map works without API keys.
- To record a real stream for `src/live/fixtures/`, save the `?stream=true` response
  lines of a planning request (DevTools → Network → the request → Response).
