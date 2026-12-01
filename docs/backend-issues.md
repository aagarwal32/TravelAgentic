# Backend issues found while building the frontend

Found during the first end-to-end test runs on 2026-11-30, with real Claude, Duffel and
LiteAPI keys. Items 1–3, 5, 6, 8 and 9 are fixed; 4 turned out not to be a bug; 7 is a note.

## 1. Hotel check-in could be a day after the flight leaves — fixed

A Chicago → Austin flight leaving 10:18 pm Feb 12 landed 1:11 am Feb 13, and hotel
check-in became Feb 13, leaving no room for that night. `_flight_stay` in
`services/agent/nodes/hotel_search.py` now checks in the day before when the flight lands
before `EARLY_ARRIVAL_HOUR` (6 am local). Test:
`test_after_midnight_arrival_checks_in_the_night_before`.

## 2. Trips in progress were lost when the server restarted — fixed

`routes/trips.py` now saves conversations with LangGraph's `SqliteSaver` in the same
SQLite file as `DATABASE_URL`, so a restart or `uvicorn --reload` keeps every trip. Any
non-SQLite `DATABASE_URL` falls back to memory (marked `shortcut:` in the code); moving
to Postgres needs `langgraph-checkpoint-postgres`.

## 3. No progress during the planning step — fixed

`POST /api/trips` and `/api/trips/{id}/resume` accept `?stream=true` and answer with
newline-delimited JSON: `{"node": "flight_search"}` as each agent step finishes, then
`{"trip": {...}}`, or `{"error": ..., "status": ...}` on failure. The frontend's search
panel ticks off each step from these events.

## 4. Flight shortlist looked like it had duplicates — not a bug

The five $314.24 ORD → AUS offers were different departure/return time combinations at
the same price. `flight_service._flights_key` already keeps one fare per set of flights
(plus a carry-on fare when the cheapest lacks one). The early frontend just didn't show
times.

## 5. Dataset downloads failed with `CERTIFICATE_VERIFY_FAILED` — fixed

`scripts/download_datasets.py` now uses `certifi`'s CA bundle (some Python installs ship
without root certificates) and downloads OurAirports from its official mirror,
`https://davidmegginson.github.io/ourairports-data/airports.csv`, since ourairports.com's
certificate chains to a GoDaddy root that macOS and `certifi` don't trust yet.

## 6. Results had no coordinates for the map — fixed

- Each `HotelPick` now carries `latitude`, `longitude` and `address` from LiteAPI.
- `flight_offers.airports` maps every shortlisted airport to `[longitude, latitude]` from
  the `airports` table.

## 7. Note: the shared `.env` uses a live Duffel key

`core/config.py` says to use a test-mode Duffel key during development and the live key
only for the pre-demo run. The current `.env` has a `duffel_live_` key; each flying trip
makes real (free, non-booking) searches.

## 8. One-way trips never got hotels — fixed

A one-way trip has no return date, and the agent never asked for nights (they are
only required on round trips), so hotel search was skipped with "no stay length". The
extraction prompt also told the AI to drop nights on one-way trips. Now:

- `ask_optional` (`services/agent/graph.py`) adds the nights card to the optional
  questions of a one-way trip without nights.
- The prompt keeps nights on one-way trips ("one-way to Miami for 3 nights").
- Flight steps still treat the trip as one-way: every return-flight path checks
  `trip_type == "round_trip"` first.

## 9. Hotels followed the cheapest flight, even into a far airport — fixed

Chicago → Austin: the nearby-hub search added Houston (IAH, ≈ 182 min from Austin), and
the cheapest offer ($275.96) landed there. flight_search ranked the $315.13 ORD → AUS
flight `best_balance` door to door, but `hotel_search` took its stay dates and budget
from the cheapest offer, and so did the frontend's boarding pass and map.
`hotel_search.recommended_offer` now picks the `best_balance` offer (else the cheapest)
for both, and the frontend features the same flight.

Open question for the flights code: should a hub ≈ 3 hours' drive away be searched at
all? It shows up as a $39-cheaper option that costs about 6.7 hours of driving
round trip. The frontend now labels it "Other airport" with the drive time.
