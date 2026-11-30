# Hotel search (LiteAPI)

Hotel data and prices come from [LiteAPI](https://www.liteapi.travel/). The
functions live in `backend/services/hotel_service.py`, and every request goes through
the guarded client in `backend/services/liteapi_client.py`. They are plain Python
functions; connecting them to the LangGraph agent is separate work, and the app
never books anything.

## Setup

Create a LiteAPI account and add your **sandbox** key to your own `backend/.env`.
Never commit that file.

```env
LITEAPI_API_KEY=<your sandbox key>
```

The sandbox returns real hotels and real market prices, but they can't be booked.

The key is optional when the app starts; hotel functions raise `LiteAPIError` if it
is missing. Optional settings:

| Setting | Default | Meaning |
|---|---|---|
| `LITEAPI_BASE_URL` | `https://api.liteapi.travel/v3.0` | API address |
| `LITEAPI_DAILY_LIMIT` | `200` | Requests allowed per process per day |

The daily counter is thread-safe but kept in memory: it resets when the server
restarts and isn't shared between processes, so it is not the account's real quota.
Requests have timeouts and are never retried automatically.

## Try it

From `backend/`, with the virtual environment active, in a Python shell
(`python`). Use dates in the future:

```python
from datetime import date
from services.hotel_service import search_hotels_with_prices

hotels = search_hotels_with_prices(
    "Denver", date(2026, 11, 18), date(2026, 11, 21),
    adults=2, rooms=1, radius_m=5000, max_total=600,
)
print(hotels["hotels"][:3])   # within budget, cheapest first
print(hotels["priced"], hotels["cheapest"], hotels["radius_km"])
```

The result is a dict: `hotels` (quoted within `max_total`, cheapest first),
`priced` (how many hotels came back with a quote, in or over budget), `cheapest`
(the cheapest quoted hotel even when it is over budget), `radius_km` (the widest
radius listed) and `unmet_hard` (hard amenities no hotel had, see below). This tells
"over budget" (`hotels` empty, `cheapest` set) apart from "nothing nearby" (`priced` 0)
and from "no hotel with the required amenities" (`unmet_hard` set).

A search finds hotels near the city (`/data/hotels`), then prices them
(`/hotels/min-rates`). The service accepts the trip's resolved place
(`TripConstraints.destination_place`, see [agent.md](agent.md#places-origin-and-destination))
instead of a name, and its coordinates are used directly. A city name, as above, still
works for testing by hand: its center is looked up first with `get_city_location`
(1-6 more LiteAPI calls). The agent's `hotel_search` node calls this search; see
[The hotel_search node](#the-hotel_search-node).

## The hotel_search node

`services/agent/nodes/hotel_search.py` works out the stay dates, rooms and hotel
budget (below), makes one `search_hotels_with_prices` call with the trip's
`hotel_amenities` and travel mode, and picks up to 5 hotels in code:

| Role | How it's chosen |
|---|---|
| `cheapest` (1) | The cheapest hotel rated 5+, or the cheapest at all if none is |
| `better_value` (0-1) | At most 25% pricier than the cheapest pick and at least 1 point better |
| `upscale` (0-3) | Pricier hotels that beat the cheapest pick, split into price bands with the best of each |

"Better" compares the guest rating plus 0.5 per soft amenity the hotel lists. A
rating counts only with 20+ reviews, and stars are ignored because LiteAPI's stars
often disagree with guests. With 50+ hotels, those rated below 5 are left out
(`rating_floor_applied`). The tuning constants are at the top of the node.

When there are no picks, the result is `"empty"` with a reason:
- `over_budget: true` and the cheapest price found, when hotels exist but none fits
  (or when flights leave no hotel budget, which skips the search)
- `unmet_hard` when no hotel lists a required amenity, even at the widest radius
- the LiteAPI error (including the daily limit), which never crashes the graph

### Hotel preferences (one AI call)

When the trip has `hotel_preferences` (free text such as "near downtown" or "has a
kitchen", the wishes the amenity table can't match), `rate_preferences` sends the 60
cheapest in-budget hotels to the AI: name, address, price, rating and reviews,
distance from the center, and the hotel's facility names (from one cached
`/data/facilities` call per process). The prompt is `HOTEL_PREFERENCES_PROMPT` in
`services/agent/prompts.py`. The AI marks each hotel that fits as `good` or
`partial`, with a short reason, and leaves the rest out.

The AI only rates; code still makes the picks and owns every price. A `good` fit adds
2 points to the hotel's score and a `partial` fit 1 (`PREFERENCE_POINTS`), so fitting
hotels win `better_value` and `upscale`. The `cheapest` pick stays the cheapest
hotel, fit or not. Picks that fit carry `preference_fit` and `preference_why`, and
the result sets `preferences_used`. If the AI call fails, the picks ignore
preferences and `preferences_error` says why. Wishes about price ("cheap") are left
to the code, and wishes the data can't answer ("quiet") don't count either way.

## Agent stay dates

The agent's `stay_dates()` helper in `services/agent/nodes/hotel_search.py` uses
the cheapest shortlisted flight's dates first, then the first fare-trends date
candidate. When neither provides dates, it falls back to the trip constraints:

| Known trip details | Check-in | Check-out |
|---|---|---|
| Exact departure and return | Departure date | Return date |
| Departure window, return, and nights | Return minus nights | Return date |
| Departure window and return, no nights | Window start | Return date |
| Departure window and nights, no return | Window start | Check-in plus nights |

For example, a March window, a March 15 return, and 2 nights produce a March 13–15
stay, not March 1–15. Intake validates that the implied departure fits the window.
The helper returns no stay when checkout is missing or is not after check-in.

## Search radius and tuning

The defaults are grouped at the top of `backend/services/hotel_service.py`.
For example, set `RADIUS_STEPS_KM["fly"]` to `(10, 15, 20)` to start at 10 km
and widen by 5 km each time. The entries are total distances from the same center,
so list them in increasing order.

| Setting | What it changes |
|---|---|
| `DEFAULT_RADIUS_KM` | One-pass distance when neither a mode nor a radius is given (5 km). |
| `RADIUS_STEPS_KM` | Total radii for flying (10, 20, 40 km) and driving (25, 40 km). |
| `MIN_AFFORDABLE_HOTELS` | Stop pricing when this many unique hotels have a quote within budget (5). |
| `SEARCH_LIST_LIMIT` | Hotels listed per radius by `search_hotels_with_prices` (1000), still one call. |
| `HOTEL_LIST_LIMIT` | Default list size for `search_hotels_near` on its own (50). |
| `PRICE_CANDIDATE_LIMIT` | Hotels sent in a single rates request (50). Check the provider's request cap before increasing it. |
| `MAX_RATE_REQUESTS` | Rates requests allowed per search (4, so at most 200 hotels priced). |

To try widening, pass `mode="fly"` or `mode="drive"` to
`search_hotels_with_prices` without a `radius_m` override. An override such as
`radius_m=15000` forces a single radius.

Each radius makes one list call and sorts the hotels by distance. The search then
prices the closest hotels not yet quoted, 50 per rates request, until 5 fit the
budget. It lists the next radius only when the current one runs out of hotels, and
stops after `MAX_RATE_REQUESTS` rates requests. So in a city with many hotels the
search usually stays in the first circle, and the closest affordable hotels win.

Pass `amenities` (words from `AMENITY_TAGS`, e.g. `["parking", "pool"]`) to match
the user's wishes. Hard amenities (`HARD_AMENITIES`: pet friendly and accessible,
plus parking on drive trips) remove every hotel that doesn't list them, and are
never relaxed. If no listed hotel has them all, even at the widest radius, the result's
`unmet_hard` names them. Other amenities only rank: hotels listing more of them are
priced first, closest first among equals. Each priced hotel carries
`matched_amenities` and `missing_amenities`. Matching uses the facility IDs that the
list call already returned, so amenities add no API calls.

LiteAPI's hotel list has no sort option, and a capped list is an arbitrary sample
(a 40 km list can even hold fewer hotels than a 20 km one). That is why each list
asks for up to 1000 hotels and the distance sort happens locally.

## What the results mean

- **Prices** are USD for the whole stay and every requested room. `per_night` is the
  average total per night across those rooms. `max_total` is the budget for the
  whole stay.
- **Quotes** carry a `sandbox` flag and a UTC `fetched_at` time, and can change
  between requests.
- **Empty results:** a search with nothing in budget returns `"hotels": []`, a city that isn't found returns
  `None`, missing details return `{}`, and an empty review summary has an unknown
  average and zero sampled reviews.
- **Distances** are straight-line kilometres. LiteAPI's minimum search radius is
  1000 m, so Python applies the requested radius itself, including smaller ones.
- **Not every hotel:** each list is capped at `SEARCH_LIST_LIMIT` and at most 200
  hotels are priced, so the search isn't a complete list of a city's hotels.
- **Room offers:** `get_room_offers` keeps multi-room offers grouped and returns USD
  stay totals. Refundability is marked unknown when cancellation information is
  missing, and a refundable rate can still have deadlines or penalties.
- **Amenities:** `AMENITY_FACILITIES` maps each intake tag (`AMENITY_TAGS`) to the
  LiteAPI facility IDs that count as it, for example `wifi` covers "Free WiFi", "WiFi
  available" and "Paid WiFi". The IDs were hand-picked from `/data/facilities` and
  checked against about 1,800 sandbox hotels. Every listed hotel keeps its
  `facility_ids`, and `amenity_match(hotel, tags)` returns `(matched, missing)` with no
  extra API calls. LiteAPI's lists are incomplete, so "missing" means "not listed".
  Some tags are rare in the data (airport shuttle, breakfast, spa, hot tub: under 5%
  of hotels list them), so they suit ranking better than filtering. A test fails if
  `AMENITY_TAGS` gains a tag without table entries. The older `find_facility_ids`
  matches facility names live and isn't used by the search.
- **Reviews:** averages and common phrases describe only the reviews requested, and
  no reviewer identities are returned. `total_reviews` is LiteAPI's full count.

## Tests

The hotel tests mock the API and use cleaned-up sandbox responses in
`backend/tests/fixtures/liteapi/`. They never call the real API. Run them with the
rest of the tests (see [Run the tests](../README.md#6-run-the-tests)).
