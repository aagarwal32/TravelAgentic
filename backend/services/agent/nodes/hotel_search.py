"""Live hotel search (LiteAPI): up to 5 hotel picks (cheapest, better value, upscale) within the hotel budget.

Works out the search inputs (the fallback rules are in each helper):
- the stay dates, from the chosen flights, else flight trends, else the trip itself
- the number of rooms
- the hotel budget: the trip budget minus the cheapest flight, if flights found one
When the trip names a place to stay near (hotel_area), find_area looks it up and the search
is centered there, falling back to the city center when the place isn't found, is too far,
or has nothing within the budget nearby (see _locate_area).
Then search_hotels_with_prices (hard amenities filter, soft ones rank). When the
user typed hotel_preferences ("near downtown"), one AI call rates the in-budget hotels
against them (rate_preferences); a fitting hotel ranks higher. The picks themselves, and
every price, stay in code; see pick_hotels.
"""
import json
from datetime import date, datetime, timedelta, timezone
from math import ceil
from typing import Callable, Optional

from services.agent.state import (FlightOffers, FlightTrends, HotelArea, HotelOptions, HotelPick,
                                  TripConstraints, TripState, empty_result)
from services.agent.events import emit, money
from services.agent.llm import generate
from services.agent.nodes.extract import parse_json_object
from services.agent.prompts import HOTEL_PREFERENCES_PROMPT
from services.flight_service import recommended_offer as pick_offer
from services.hotel_service import (AMENITY_FACILITIES, CHEAPEST_KEPT, facility_names, find_area,
                                    search_hotels_with_prices)
from services.liteapi_client import LiteAPIError

# Room planning default: change this if the itinerary should share rooms differently.
PEOPLE_PER_ROOM = 2

# Picks tuning (see pick_hotels).
# A guest rating counts only with this many reviews; fewer and the hotel is treated as unrated.
MIN_REVIEWS_FOR_RATING = 20
# Unrated hotels and the floor: with RATING_FLOOR_POOL or more hotels, those rated below
# RATING_FLOOR are left out (when that still leaves some).
RATING_FLOOR = 5.0
RATING_FLOOR_POOL = 50
# Each soft amenity the hotel lists is worth this many rating points when comparing hotels.
AMENITY_POINTS = 0.5
# better_value: at most this much pricier than the cheapest pick, and this many points better.
BETTER_VALUE_MAX_PRICE_RATIO = 1.25
BETTER_VALUE_MIN_GAIN = 1.0
UPSCALE_PICKS = 3
# When nothing beats the cheapest pick (it's also the best), still show this many hotels
# in all, filling with the next cheapest as "other": one option isn't a choice
MIN_PICKS = 3
# After those picks (at most 5), more hotels up to this many in all: the next best of the
# rest, shown behind "Show all" in the results and greyed on the map
MAX_PICKS = 10

# Preference step tuning (see rate_preferences).
# Rating points a hotel gains when the AI says it fits hotel_preferences.
PREFERENCE_POINTS = {"good": 2.0, "partial": 1.0}
# The AI rates at most this many in-budget hotels, cheapest first, to keep the call small.
MAX_PREFERENCE_HOTELS = 60
# Facility names sent per hotel, and the longest "why" kept from the reply.
MAX_FACILITIES_SHOWN = 40
WHY_MAX_CHARS = 120


# Arrivals before this local hour need the previous night's room
EARLY_ARRIVAL_HOUR = 6


def recommended_offer(offers: Optional[FlightOffers]) -> Optional[dict]:
    """The flight the trip would book: the one flight_search names in recommended_offer_id.

    Results without the id (saved before it existed) fall back to the same rule,
    flight_service.recommended_offer: best_balance, else the cheapest.
    """
    shortlist = (offers or {}).get("shortlist") or []
    if not offers or offers.get("status") != "ok" or not shortlist:
        return None
    wanted = offers.get("recommended_offer_id")
    named = next((offer for offer in shortlist if offer.get("offer_id") == wanted), None) if wanted else None
    return named or pick_offer(shortlist)


def _flight_stay(offers: FlightOffers) -> Optional[tuple[date, Optional[date]]]:
    """Check-in = the recommended flight's arrival day; check-out = its return departure day.

    A flight landing before EARLY_ARRIVAL_HOUR (local time) checks in the day before, so
    someone landing at 1 a.m. already has a room for that night.
    """
    flight = recommended_offer(offers)
    if flight is None:
        return None
    arrival = datetime.fromisoformat(flight["outbound"]["arrive_at"])
    checkin = arrival.date() - timedelta(days=1 if arrival.hour < EARLY_ARRIVAL_HOUR else 0)
    inbound = flight.get("inbound")
    return checkin, date.fromisoformat(inbound["depart_at"][:10]) if inbound else None


def _trends_stay(trends: FlightTrends) -> Optional[tuple[date, Optional[date]]]:
    """The first of flight trends' candidate dates (the window rule in state.py)."""
    candidates = trends.get("candidate_dates") or []
    if trends.get("status") != "ok" or not candidates:
        return None
    first = candidates[0]
    back = first.get("return_date")
    return date.fromisoformat(first["depart_date"]), date.fromisoformat(back) if back else None


def stay_dates(state: TripState) -> Optional[tuple[date, date]]:
    """(check-in, check-out), or None when the trip has no stay length.

    Dates come from the most concrete source available: the flights the user would
    take, else the dates flight trends picked, else the trip's own dates (an exact
    departure, return minus nights within a window, or the window's start).
    Check-out falls back to
    check-in + trip_nights; without it (or a return date) there is no stay to price.
    """
    c = TripConstraints(**state["constraints"])
    offers, trends = state.get("flight_offers"), state.get("flight_trends")
    stay = (_flight_stay(offers) if offers else None) or (_trends_stay(trends) if trends else None)
    if stay is None:
        checkin = c.depart_date or c.flexible_start
        if (c.depart_date is None and c.flexible_start and c.flexible_end
                and c.return_date and c.trip_nights):
            # Validation already checked that this implied departure fits the window.
            # Honor both the fixed return and stay length instead of using the start.
            checkin = c.return_date - timedelta(days=c.trip_nights)
        if checkin is None:
            return None
        stay = checkin, c.return_date
    checkin, checkout = stay
    if checkout is None and c.trip_nights:
        checkout = checkin + timedelta(days=c.trip_nights)
    if checkout is None or checkout <= checkin:
        return None
    return checkin, checkout


def room_count(travelers: int) -> int:
    """One room per two travelers, rounded up."""
    return ceil(travelers / PEOPLE_PER_ROOM)


def hotel_budget(state: TripState) -> float:
    """The traveler's own hotel budget (set on the Search hotels step), else what's left."""
    own = state.get("hotel_budget_set")
    return round(own, 2) if own is not None else budget_left(state)


def budget_left(state: TripState) -> float:
    """The trip budget minus the recommended flight, if flights found offers; never below 0."""
    budget = TripConstraints(**state["constraints"]).budget or 0.0
    flight = recommended_offer(state.get("flight_offers"))
    if flight is not None:
        budget -= flight["total_amount"]
    return round(max(budget, 0.0), 2)


def _rating(hotel: dict) -> Optional[float]:
    """The guest rating (0-10) if enough reviews back it, else None (see the hotel probe:
    a 4-review hotel rated 6 says little)."""
    rating, reviews = hotel.get("rating"), hotel.get("review_count") or 0
    return float(rating) if isinstance(rating, (int, float)) and reviews >= MIN_REVIEWS_FOR_RATING else None


def _quality(hotel: dict) -> float:
    """How good a hotel looks: its trusted rating (unrated counts as the floor), plus soft
    amenities, plus PREFERENCE_POINTS when the AI said it fits hotel_preferences.

    Stars are left out: LiteAPI's stars disagree with guests too often (a 4-star WoodSpring).
    """
    rating = _rating(hotel)
    return ((RATING_FLOOR if rating is None else rating)
            + AMENITY_POINTS * len(hotel.get("matched_amenities") or [])
            + PREFERENCE_POINTS.get(hotel.get("preference_fit"), 0.0))


def _pick(hotel: dict, role: str) -> HotelPick:
    pick: HotelPick = {"role": role, "hotel_id": hotel["hotel_id"], "name": hotel.get("name"),
                       "total_price": hotel["total_price"], "per_night": hotel["per_night"],
                       "rating": hotel.get("rating"), "distance_km": hotel["distance_km"]}
    # Where it is, for the frontend map pin and booking link
    # ...and its key photo, for the card's thumbnail
    for key in ("latitude", "longitude", "address", "photo"):
        if hotel.get(key) is not None:
            pick[key] = hotel[key]
    if "matched_amenities" in hotel:
        pick.update(matched_amenities=hotel["matched_amenities"], missing_amenities=hotel["missing_amenities"])
    if hotel.get("preference_fit"):
        pick.update(preference_fit=hotel["preference_fit"], preference_why=hotel.get("preference_why", ""))
    return pick


def _locate_area(c: TripConstraints) -> tuple[HotelArea, Optional[dict]]:
    """(what happened to hotel_area, the search center {"latitude", "longitude"} or None).

    None means the search uses the city center: the place wasn't found, is too far, or
    the lookup failed (LiteAPI error, including the daily limit or HTTP 429).
    """
    area: HotelArea = {"query": c.hotel_area, "status": "lookup_failed", "name": None, "km_from_city_center": None}
    place = c.destination_place
    try:
        found = find_area(c.hotel_area, place.latitude, place.longitude, place.state)
    except LiteAPIError:
        return area, None
    area.update(name=found["name"], km_from_city_center=found["km_from_center"],
                status="used" if found["status"] == "found" else found["status"])
    if found.get("latitude") is not None and found.get("longitude") is not None:
        area.update(latitude=found["latitude"], longitude=found["longitude"])
    if area["status"] != "used":
        return area, None
    return area, {"latitude": found["latitude"], "longitude": found["longitude"]}


def rate_preferences(model: str, preferences: str, hotels: list[dict],
                     center: str = "the city center") -> dict[str, dict]:
    """One AI call: {hotel_id: {"preference_fit": "good"|"partial", "preference_why": ...}}
    for the hotels that fit the user's free-text hotel wishes; the others are left out.
    center names where the hotels' distance_km is measured from (the hotel_area when used).

    The AI sees the MAX_PREFERENCE_HOTELS cheapest hotels with their facility names (one
    cached LiteAPI call; without it, it still judges location and rating). Replies are
    checked here: unknown hotel IDs and fit values are dropped. Raises RuntimeError
    (from generate) when the call fails.
    """
    try:
        names = facility_names()
    except LiteAPIError:
        names = {}
    shown = sorted(hotels, key=lambda hotel: hotel["total_price"])[:MAX_PREFERENCE_HOTELS]
    rows = [{"id": hotel["hotel_id"], "name": hotel.get("name"), "address": hotel.get("address"),
             "price": hotel["total_price"], "rating": hotel.get("rating"),
             "reviews": hotel.get("review_count") or 0, "distance_km": round(hotel["distance_km"], 1),
             "facilities": [names[fid] for fid in hotel.get("facility_ids") or [] if fid in names][:MAX_FACILITIES_SHOWN]}
            for hotel in shown]
    raw = generate(model, HOTEL_PREFERENCES_PROMPT, json.dumps({"preferences": preferences, "center": center, "hotels": rows}))
    fits = parse_json_object(raw).get("fits")
    known = {row["id"] for row in rows}
    rated = {}
    for item in fits if isinstance(fits, list) else []:
        if (isinstance(item, dict) and item.get("hotel_id") in known
                and item.get("fit") in PREFERENCE_POINTS and item["hotel_id"] not in rated):
            why = str(item.get("why") or "").strip()[:WHY_MAX_CHARS]
            rated[item["hotel_id"]] = {"preference_fit": item["fit"], "preference_why": why}
    return rated


def pick_hotels(hotels: list[dict]) -> tuple[list[HotelPick], bool]:
    """(up to MAX_PICKS picks; whether the rating floor removed hotels). The picks below
    (at most 5) come first, cheapest first; then "more", cheapest first.

    hotels are already within the hotel budget and meet the hard amenities.
    - cheapest: the cheapest hotel rated RATING_FLOOR+, or the cheapest at all if none is.
    - better_value: within BETTER_VALUE_MAX_PRICE_RATIO of the cheapest pick's price and at
      least BETTER_VALUE_MIN_GAIN better (_quality); the best such hotel, cheaper on a tie.
    - upscale (up to 3): the pricier rest, better than the cheapest pick, split into price
      bands with the best hotel of each, so the 3 aren't near-duplicates at one price.
    - other: when those give fewer than MIN_PICKS, the next cheapest of the rest that
      cost at least the cheapest pick and, when rated hotels exist, are rated
      RATING_FLOOR+ (they fit the budget but aren't better than the cheapest pick).
    - more: up to MAX_PICKS in all, the best of the rest (_quality, cheaper on a tie) that
      the same rule allows, for "Show all".
    """
    pool = sorted(hotels, key=lambda hotel: hotel["total_price"])
    floor_applied = False
    if len(pool) >= RATING_FLOOR_POOL:
        kept = [hotel for hotel in pool if (_rating(hotel) or 0) >= RATING_FLOOR]
        floor_applied, pool = (True, kept) if kept and len(kept) < len(pool) else (False, pool)
    if not pool:
        return [], floor_applied
    rated = [hotel for hotel in pool if (_rating(hotel) or 0) >= RATING_FLOOR]
    cheapest = (rated or pool)[0]
    picks = [_pick(cheapest, "cheapest")]
    base = _quality(cheapest)
    rest = [hotel for hotel in pool if hotel is not cheapest]

    value_cap = cheapest["total_price"] * BETTER_VALUE_MAX_PRICE_RATIO
    value = [hotel for hotel in rest if cheapest["total_price"] <= hotel["total_price"] <= value_cap
             and _quality(hotel) >= base + BETTER_VALUE_MIN_GAIN]
    floor_price = cheapest["total_price"]
    if value:
        better = max(value, key=lambda hotel: (_quality(hotel), -hotel["total_price"]))
        picks.append(_pick(better, "better_value"))
        rest.remove(better)
        floor_price = better["total_price"]

    nicer = [hotel for hotel in rest if hotel["total_price"] > floor_price and _quality(hotel) > base]
    bands = min(UPSCALE_PICKS, len(nicer))
    for band in range(bands):
        members = nicer[band * len(nicer) // bands:(band + 1) * len(nicer) // bands]
        best = max(members, key=lambda hotel: (_quality(hotel), -hotel["total_price"]))
        picks.append(_pick(best, "upscale"))
    chosen = {pick["hotel_id"] for pick in picks}
    # Never one the cheapest rule passed over: cheaper than it, or under the rating floor
    # (a trusted rating) when rated hotels exist
    allowed = [hotel for hotel in rest if not (hotel["total_price"] < cheapest["total_price"]
                                               or (rated and (_rating(hotel) or 0) < RATING_FLOOR))]
    for hotel in allowed:   # already cheapest first
        if len(picks) >= MIN_PICKS:
            break
        if hotel["hotel_id"] not in chosen:
            picks.append(_pick(hotel, "other"))
            chosen.add(hotel["hotel_id"])
    top = sorted(picks, key=lambda pick: pick["total_price"])
    others = sorted((hotel for hotel in allowed if hotel["hotel_id"] not in chosen),
                    key=lambda hotel: (-_quality(hotel), hotel["total_price"]))
    more = sorted((_pick(hotel, "more") for hotel in others[:MAX_PICKS - len(top)]), key=lambda pick: pick["total_price"])
    return top + more, floor_applied


FALLBACK_SAY = {
    "over_budget": "Nothing near {area} fits the budget, so looking near the city center.",
    "no_hotels": "No hotels near {area}, so looking near the city center.",
    "too_far": "{area} is too far from {city}, so looking near the city center.",
    "not_found": "Couldn't find {area}, so looking near the city center.",
    "lookup_failed": "Couldn't look up {area} right now, so looking near the city center.",
}


def _ring_events(on_widen_from: list) -> Callable[[dict], None]:
    """on_progress for search_hotels_with_prices: a hotel_ring event per radius, and a
    status sentence when the search has to widen."""
    def report(info: dict) -> None:
        if info["status"] == "searching" and on_widen_from:
            emit("say", text=f"Few hotels fit within {on_widen_from[-1]:g} km; widening to {info['radius_km']:g} km.")
        emit("hotel_ring", **info)
        if info["status"] == "done":
            on_widen_from.append(info["radius_km"])
    return report


def _center_event(name: str, lat: float, lon: float, source: str, because: Optional[str] = None) -> None:
    emit("hotel_center", name=name, lat=lat, lon=lon, source=source,
         **({"because": because} if because else {}))


def hotel_search(state: TripState) -> dict:
    c = TripConstraints(**state["constraints"])
    if c.destination_place is None:
        emit("stage", status="skipped")
        return {"hotel_options": empty_result("skipped", "destination not resolved to a place")}
    stay = stay_dates(state)
    if stay is None:
        emit("stage", status="skipped")
        return {"hotel_options": empty_result("skipped", "no stay length (one-way trip without nights)")}
    emit("stage", status="started")
    checkin, checkout = stay
    travelers = c.travelers or 1
    requested = c.hotel_amenities or []
    amenities = [tag for tag in requested if tag in AMENITY_FACILITIES]
    result: HotelOptions = {
        "status": "empty", "reason": "no hotels found", "checkin": checkin.isoformat(),
        "checkout": checkout.isoformat(), "rooms": room_count(travelers), "hotel_budget": hotel_budget(state),
        "budget_set": state.get("hotel_budget_set") is not None,
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "over_budget": False,
        "picks": [], "unknown_amenities": [tag for tag in requested if tag not in amenities],
        "unmet_hard": [], "rating_floor_applied": False, "preferences_used": False,
    }
    # With nothing left for hotels after the flight, search anyway (without a price cap) to
    # show the cheapest ones, marked over budget
    no_budget = result["hotel_budget"] <= 0
    area, spot = _locate_area(c) if c.hotel_area else (None, None)
    if area is not None:
        result["area"] = area
    search_args = (checkin, checkout, travelers, result["rooms"])
    search_options = {"max_total": None if no_budget else result["hotel_budget"], "mode": c.mode, "amenities": amenities}
    place = c.destination_place
    city = f"{place.city}, {place.state}"
    try:
        found = None
        if spot is not None:
            emit("say", text=f"Looking for hotels near {area['name'] or area['query']}.")
            _center_event(area["name"] or area["query"], spot["latitude"], spot["longitude"], "area")
            found = search_hotels_with_prices(spot, *search_args, **search_options, near_area=True,
                                              on_progress=_ring_events([]))
            if not found["hotels"]:
                # Nothing near the place fits: say so and show hotels around the city instead
                area["status"] = "over_budget" if found["cheapest"] else "no_hotels"
                found = None
        if found is None:
            because = area["status"] if area is not None else None
            emit("say", text=FALLBACK_SAY[because].format(area=area["name"] or area["query"], city=city)
                 if because else f"Looking for hotels near the center of {city}.")
            _center_event(city, place.latitude, place.longitude, "city", because)
            found = search_hotels_with_prices(place, *search_args, **search_options,
                                              on_progress=_ring_events([]))
    except LiteAPIError as exc:  # includes the daily call limit; never crash the graph
        result["reason"] = f"hotel search failed: {exc}"
        return {"hotel_options": result}
    if found["radius_km"] is not None:
        result["radius_m"] = round(found["radius_km"] * 1000)
    quoted = found["hotels"] or ([found["cheapest"]] if found["cheapest"] else [])
    if quoted:
        result["sandbox"] = quoted[0].get("sandbox", False)
        result["fetched_at"] = quoted[0].get("fetched_at", result["fetched_at"])
    hotels = [] if no_budget else found["hotels"]
    model = state.get("model")
    if c.hotel_preferences and hotels and model:
        try:
            center = area["name"] if area and area["status"] == "used" and area["name"] else "the city center"
            fits = rate_preferences(model, c.hotel_preferences, hotels, center)
            hotels = [{**hotel, **fits.get(hotel["hotel_id"], {})} for hotel in hotels]
            result["preferences_used"] = True
        except RuntimeError as exc:  # the AI call failed: pick on price, rating and amenities alone
            result["preferences_error"] = str(exc)
    picks, result["rating_floor_applied"] = pick_hotels(hotels)
    if picks:
        result.update(status="ok", picks=picks)
        del result["reason"]
        prices = [pick["total_price"] for pick in picks]
        emit("say", text=f"Found {len(picks)} hotel{'s' if len(picks) != 1 else ''} from "
                         f"{money(min(prices))} to {money(max(prices))} for the stay.")
        emit("hotels", sandbox=result.get("sandbox", False), picks=[
            {"hotel_id": pick["hotel_id"], "name": pick.get("name"), "lat": pick.get("latitude"),
             "lon": pick.get("longitude"), "role": pick["role"], "total_price": pick["total_price"]}
            for pick in picks])
    elif found["unmet_hard"]:
        result.update(unmet_hard=found["unmet_hard"],
                      reason=f"no hotel lists {', '.join(found['unmet_hard'])} within {found['radius_km']:g} km")
    elif (no_budget and found["hotels"]) or found.get("cheapest_few") or found["cheapest"]:
        # Nothing fits: show the cheapest few anyway, marked over budget (the summary says so)
        cheapest = sorted(found["hotels"], key=lambda hotel: hotel["total_price"])[:CHEAPEST_KEPT] if no_budget \
            else found.get("cheapest_few") or [found["cheapest"]]
        result.update(status="ok", over_budget=True, picks=[_pick(hotel, "over_budget") for hotel in cheapest])
        del result["reason"]
        emit("say", text=f"No hotel fits the budget, so showing the {len(cheapest)} cheapest, "
                         f"from {money(cheapest[0]['total_price'])}.")
        emit("hotels", sandbox=result.get("sandbox", False), picks=[
            {"hotel_id": pick["hotel_id"], "name": pick.get("name"), "lat": pick.get("latitude"),
             "lon": pick.get("longitude"), "role": pick["role"], "total_price": pick["total_price"]}
            for pick in result["picks"]])
    else:
        result["reason"] = f"no hotels with prices found within {found['radius_km'] or 0:g} km"
    return {"hotel_options": result}
