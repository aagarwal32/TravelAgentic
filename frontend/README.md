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
calls them with `?stream=true`, which sends `{"node": ...}` lines as each agent step
finishes, then `{"trip": ...}`; the search panel ticks off steps from these.

## Checks

```bash
npm run build && npm run lint
node src/mock.check.ts       # walks the mock through a full trip
node src/editTrip.check.ts   # boarding-pass edits restate the trip correctly
node src/bookingLinks.check.ts  # Google Flights / Booking.com links
```
