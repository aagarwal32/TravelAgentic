# Frontend

Vite + React + TypeScript app for the trip-planning agent. This is the barebones agent
page: describe a trip, answer the agent's question cards, then see the raw results.

```bash
cd frontend
npm install
npm run dev        # http://localhost:5173
```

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

Both return `{ id, pause, constraints, results, message }`; see `src/types.ts`. The app
calls them with `?stream=true`, which sends progress events (`{"seq", "type", "node",
...}`: airports, each flight search, the hotel center and radius rings; see
[docs/agent.md](../docs/agent.md#live-progress-events)) while a step works, `{"node": ...}`
lines as each agent step finishes, `{"type": "ping"}` every 15 s while a slow step runs,
then `{"trip": ...}` or `{"error": ..., "status": ...}`. The search panel ticks off steps
from the `{"node"}` lines; `api.ts` passes progress events to an `onEvent` callback.

- Closing the stream (the app aborts it on "New trip") stops the run after its current
  step, so an abandoned trip doesn't keep making Duffel or LiteAPI calls.
- A second request for a trip that is still running gets `409`.
- Errors show the AI's or the location data's own short message; anything else is
  logged on the server and shown as a generic "Something went wrong…" line.

## Checks

```bash
npm run build && npm run lint
node src/mock.check.ts       # walks the mock through a full trip
node src/editTrip.check.ts   # boarding-pass edits restate the trip correctly
node src/bookingLinks.check.ts  # Google Flights / Booking.com links
node src/api.check.ts        # reading the trip stream: steps, progress events, errors
node src/format.check.ts     # date labels show the year outside the current year
node src/live/live.check.ts  # live map playback of a recorded stream (src/live/fixtures)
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
  "2× speed" and "Skip to results" are in the panel; reduced motion skips to the end.
- The mock backend plays a scripted run (Chicago → Miami, landing at FLL, with a South
  Beach hotel area that falls back to downtown), so the map works without API keys.
- To record a real stream for `src/live/fixtures/`, save the `?stream=true` response
  lines of a planning request (DevTools → Network → the request → Response).
