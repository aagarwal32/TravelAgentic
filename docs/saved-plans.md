# Saved travel plans and Explore

> [!WARNING]
> **⚠️ Before changing code, read [`docs/KNOWN_ISSUES.md`](KNOWN_ISSUES.md)**: open
> problems (including a live Duffel key in the shared `.env`) and fixes that must not be undone.

When the agent finishes a plan, the app saves it to the database, owned by the signed-in
user. Anyone can browse saved plans on **Explore** (`/explore`) without signing in. Visitors
see the trip, the flights, hotels and prices the agent found, and nothing about who planned it.

| Part | Where |
|---|---|
| Table | `travel_plans`, model `backend/models/travel_plan.py` |
| What's stored and shown (allowlists) | `backend/schemas/travel_plan.py` |
| Finished run → plan | `backend/services/travel_plans.py` |
| Routes | `backend/routes/plans.py`, plus `generation` in `backend/routes/trips.py` `_trip` |
| Migration for existing databases | `backend/scripts/migrate_travel_plans.py` |
| Frontend | `src/plans.ts` (API), `src/PlanSave.tsx` (save status), `src/Explore.tsx`, `src/planFormat.ts` |
| Tests | `backend/tests/test_travel_plans.py`, `frontend/src/plans.check.ts`, `frontend/tests/save-plan.spec.ts`, `frontend/tests/explore.spec.ts` |

## Generation → save → Explore

1. **A run finishes.** The trip routes return a trip with `generation`:
   `{"id": <the run's final LangGraph checkpoint id>, "saved_plan_id": <public id or null>}`.
   `generation` is `null` while a card is waiting, when the run stopped early (failed,
   cancelled or still running), and when the plan found no flight and no hotel. This
   applies to streaming (`?stream=true`, in the final `{"trip"}` line) and non-streaming
   replies alike, and to `GET /api/trips/{id}` and `GET /api/chats/{id}`. Planning again
   gives a new id.
2. **The page saves it.** When a run finishes in the tab (`App.tsx` `run` → `trackSave`), the
   frontend sends `POST /api/plans {"trip_id", "generation_id"}` straight away. Only the two
   ids are sent.
3. **The server rebuilds the plan from its own record.**
   - The owner is the signed-in user (`get_current_user`). A `user_id`, or anything
     besides the two ids, gets a 422.
   - Another user's trip gets a 404, as on the trip routes.
   - The server loads that exact checkpoint of the trip's graph and checks the run
     finished: nothing left to run, no card waiting, hotel results present.
   - It then copies the allowlisted fields into a new `travel_plans` row
     (`plan_record`).
   - Saving makes no AI, Duffel or LiteAPI call: everything comes from what the run
     already found. A retry costs nothing and repeats no search.
4. **Idempotent.** `(user_id, generation_id)` is unique. Saving the same run again returns
   the saved plan with 200 instead of 201, including two saves that race (the losing
   insert's `IntegrityError` is caught and the winner returned).
5. **The page shows the status** above the results (`PlanSave.tsx`):
   - "Saving…", then "Saved to Explore" with a link to the plan's page.
   - On a failure: the error, the line "Your plan is still here", and **Retry save**. The
     plan stays on screen. A retry sends the same two ids again; it never re-plans.
   - Reopening a chat never saves by itself. An unsaved plan offers **Save plan**; a saved
     one shows its link.
6. **Explore** lists saved plans newest first (`GET /api/plans`), 12 at a time with
   "Show more". `/explore/<id>` opens one (`GET /api/plans/{id}`). Both views have
   loading, empty, error (with Try again) and not-found states. The mock backend
   (`VITE_USE_MOCK`, the default) keeps saved plans in the tab, so the whole flow works
   without the backend.

A saved plan is a snapshot. Planning the chat again, or deleting the chat, leaves it as it
was. There's no link from a plan to its chat.

## What's stored

Columns of `travel_plans`:

| Column | Meaning |
|---|---|
| `id` | Primary key (never shown) |
| `public_id` | Random 32-hex id, the only id visitors see |
| `user_id` | The owner (FK `users.id`, `ON DELETE CASCADE`; never shown) |
| `generation_id` | The run's checkpoint id (never shown) |
| `origin`, `destination` | "City, ST" from our places table, not the text as typed |
| `mode`, `trip_type` | `fly`/`drive`; `one_way`/`round_trip` (null for a drive) |
| `depart_date`, `flexible_start`, `flexible_end`, `return_date`, `nights` | The dates as planned: an exact departure or a window, plus a return and/or nights when known. Nothing is filled in. |
| `travelers`, `budget` | As given (budget is the whole trip, USD) |
| `details` | JSON (`PlanDetails`, JSONB on Postgres): see below |
| `created_at`, `updated_at` | Timestamps (UTC) |

`details` holds three things:

- **`flights`** (fly only)
  - Search status and when prices were fetched.
  - Whether the stop limit was relaxed.
  - Up to 5 options, recommended first. Each has:
    - totals per trip and per person;
    - tags from a fixed list, and whether it uses an alternative airport;
    - each leg: airports, times, duration, stops and airline names;
    - red-eye, overnight layover, airport change and carry-on flags.
- **`stay`**
  - Status, check-in and check-out, rooms, hotel budget and whether it ran over budget.
  - Whether prices are sandbox prices, and when they were fetched.
  - Whether distances are from the city center or the requested area.
  - Up to 5 hotels, each with its role, name, totals, rating, coordinates and the
    hotel's street address. Distances are kept only when measured from the city center;
    distances from a requested area are omitted because they can locate a home or workplace.
- **`itinerary`**: dated steps arranged in code from the recommended flight and the stay
  (outbound flight, check in, check out, return flight). There are no invented days or
  activities.

**Not stored, on purpose:**

- The raw request and the chat messages.
- The whole graph state.
- Activities, hotel wishes and the named place to stay near. These are free text that
  can name people, homes or workplaces.
- Amenity tags and how hotels match them, which can reveal health needs.
- The AI's "why it fits" notes.
- Duffel offer ids and LiteAPI hotel ids, and offer expiry.
- Search logs, fare history, coverage notes, errors.
- Anything from the user's account.

## What visitors see

`PublicPlanSummary` (list) and `PublicPlan` (one plan) are explicit allowlists.

- **Summary:** `id` (the public id), `saved_at`, `origin`, `destination`, `mode`,
  `trip_type`, `dates`, `travelers`, `budget_usd`, `flight_total_usd` (the recommended
  flight), `hotel_from_usd` (the cheapest hotel's stay), `hotel_count`.
- **One plan:** the summary plus `flights`, `stay` and `itinerary` as stored above.

Never in a public response: `user_id`, the owner's username, name or email, the chat or
trip id, `generation_id`, the request, provider ids, or the internal row id. Stored details
are read back through the same schemas (unknown keys dropped) before they're returned.
Distances from a requested area are also removed on read, protecting older snapshots.
`test_travel_plans.py` checks every key and value, at every depth, against a fixture whose
free-text fields hold a name, an email, a phone number, an address and provider ids.

## Routes

| Route | Auth | What it does |
|---|---|---|
| `POST /api/plans {trip_id, generation_id}` | Signed in | Saves the user's finished run: **201** with the public plan, **200** if that run is already saved |
| `GET /api/plans?limit=12&offset=0` | None | `{items, total, limit, offset}`, newest first. `limit` 1–50, `offset` 0–10,000; outside that is a 422 |
| `GET /api/plans/{id}` | None | One plan by its public id (32 hex); 404 if there's none |

Save errors (the message is in `detail`, written to show the user):

| Status | When |
|---|---|
| 401 | Not signed in |
| 404 | Not the user's trip, or that run is gone (re-planned, or the chat deleted) |
| 409 | The run isn't finished: a card is waiting, or it stopped before the end |
| 422 | Bad body (wrong types, extra fields such as `user_id`), or a finished run with nothing to save (no flight, no hotel) or broken results |
| 500 | A database error. Logged with `log.exception`; the response says only "Couldn't save your plan. Try again." |

## Setup and migration

- **Fresh database:** nothing to do. Startup (`create_tables`) creates `travel_plans`
  like every other table.
- **Existing database:**
  1. Stop the backend and back up the database.
  2. From `backend/`, run:

     ```bash
     python -m scripts.migrate_travel_plans
     ```

  It reads `backend/.env`, like the backend itself: `SECRET_KEY` and `DATABASE_URL` must be
  set there. A `Field required` error for either means they're missing. The migration creates the `travel_plans` table, its indexes and the unique
  `(user_id, generation_id)` constraint in one transaction. It changes no other table and
  can be rerun. Startup would also create the missing table, but the script lets you
  migrate before deploying, as with the other `migrate_*` scripts. It supports SQLite and
  PostgreSQL. Try it on a copy first:

  ```bash
  cp database.db /tmp/travelagentic-migrate-test.db
  DATABASE_URL=sqlite:////tmp/travelagentic-migrate-test.db python -m scripts.migrate_travel_plans
  sqlite3 /tmp/travelagentic-migrate-test.db ".schema travel_plans"
  ```

No new settings or keys are needed. Saving reads the run's checkpoint, so it depends on
where checkpoints live (see KNOWN_ISSUES O4): with a non-SQLite `DATABASE_URL`, a restart
forgets runs. Plans already saved are unaffected; an unsaved plan from before the restart
can't be saved any more (404).

## Tests

```bash
cd backend && python -m unittest discover -s tests -p test_travel_plans.py -v   # this feature
cd backend && python -m unittest discover -s tests -v                           # everything
cd frontend && npm test                                        # includes src/plans.check.ts
cd frontend && npx playwright test tests/save-plan.spec.ts tests/explore.spec.ts
```

The backend tests use an in-memory SQLite database and a small fake graph with a completed
plan fixture. They make no AI, Duffel or LiteAPI calls. The Playwright tests stub every
`/api` call.
