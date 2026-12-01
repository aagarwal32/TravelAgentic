# Backend issues found while building the frontend

Found during the first end-to-end test runs on 2026-11-30, with real Claude, Duffel and
LiteAPI keys. The frontend works around none of these; each needs a backend fix.

## 1. Hotel check-in can be a day after the flight leaves

**Seen:** Chicago → Austin, round trip, depart 2027-02-12, return 2027-02-16. The
cheapest flight was a $314.24 nonstop ORD → AUS, but `hotel_options.checkin` came back
as `2027-02-13`, not `2027-02-12`.

**Cause (likely):** `_flight_stay` in `backend/services/agent/nodes/hotel_search.py`
sets check-in to the date of the cheapest flight's `outbound.arrive_at`. A flight that
lands after midnight moves check-in to the next day. The traveler then lands at, say,
1 a.m. with no room booked for that night. The arrival time wasn't checked, to avoid
spending more live Duffel searches.

**Suggested fix:** use the outbound *departure* date for check-in (or the arrival
date minus one day when arrival is between midnight and early morning), and add a test
with an after-midnight arrival to `backend/tests/test_hotel_search.py`.

## 2. Trips in progress are lost when the server restarts

`backend/routes/trips.py` keeps conversations in the graph's `InMemorySaver`. A
restart, a code reload (`uvicorn --reload`) or a second worker process loses every
trip in progress, and the frontend gets `404 Trip not found`. Fix: a database
checkpointer (e.g. LangGraph's SQLite or Postgres saver) keyed by `Chat.id`, as the
comment in `backend/models/chat.py` already plans.

## 3. Requests block until the agent's next pause

`POST /api/trips` and `/resume` return only when the graph pauses or finishes. The
last step (fare trends, Duffel and LiteAPI) took 12–14 s in testing, with no progress
shown. Fix: stream node progress (Server-Sent Events) so the frontend can show "Searching
flights…", "Finding hotels…".

## 4. Flight shortlist shows near-duplicates

The same Chicago → Austin run returned five $314.24 nonstop ORD → AUS offers; only the
first had tags. They are probably different departure times or fare brands, but nothing
in the offer says which. Consider returning the fare brand / cabin, or collapsing
offers with the same price, route and times.

## 5. `ourairports` dataset fails to download

`python scripts/download_datasets.py` fails for `ourairports` with
`CERTIFICATE_VERIFY_FAILED`: ourairports.com's certificate chains to "GoDaddy TLS
Root CA - R1", which neither macOS nor `certifi` trusts yet. The same file is on the
official mirror: `https://davidmegginson.github.io/ourairports-data/airports.csv`.
Fix: switch the URL in `download_datasets.py` to the mirror (same columns, no checksum).

`dot_table1a_airports` can also fail with the same error on Python installs without
root certificates. Running with `SSL_CERT_FILE=$(python -m certifi)` fixes it; the
script could pass `certifi`'s bundle itself.

## 6. Results have no coordinates for the map

The frontend map (Mapbox) needs a position for everything it pins:

- **Hotels:** `HotelPick` (in `backend/services/agent/state.py`) has `distance_km` but no
  `latitude`/`longitude`. LiteAPI returns both for each hotel (see
  `backend/tests/fixtures/liteapi/hotels.json`); add them to each pick.
- **Airports:** flight slices carry only codes (`"ORD"`). The `airports` table has
  their coordinates; adding `origin_coords`/`destination_coords` (or one
  `airports: {code: [lon, lat]}` map on `flight_offers`) would let the map draw flight arcs
  between the real airports.

Origin and destination cities already work: `constraints.origin_place` and
`destination_place` include `latitude` and `longitude`.

## 7. Note: the shared `.env` uses a live Duffel key

`backend/core/config.py` says to use a test-mode Duffel key during development and the
live key only for the pre-demo run. The current `.env` has a `duffel_live_` key; one
test trip used 2 live searches (no booking or charge).
