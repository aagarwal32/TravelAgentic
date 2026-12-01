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
from typing import Optional

from services.agent.state import (FlightOffers, FlightTrends, HotelArea, HotelOptions, HotelPick,
                                  TripConstraints, TripState, empty_result)
from services.agent.llm import generate
from services.agent.nodes.extract import parse_json_object
from services.agent.prompts import HOTEL_PREFERENCES_PROMPT
from services.flight_service import recommended_offer as pick_offer
from services.hotel_service import AMENITY_FACILITIES, facility_names, find_area, search_hotels_with_prices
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
    for key in ("latitude", "longitude", "address"):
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
    """(up to 5 picks, cheapest first; whether the rating floor removed hotels).

    hotels are already within the hotel budget and meet the hard amenities.
    - cheapest: the cheapest hotel rated RATING_FLOOR+, or the cheapest at all if none is.
    - better_value: within BETTER_VALUE_MAX_PRICE_RATIO of the cheapest pick's price and at
      least BETTER_VALUE_MIN_GAIN better (_quality); the best such hotel, cheaper on a tie.
    - upscale (up to 3): the pricier rest, better than the cheapest pick, split into price
      bands with the best hotel of each, so the 3 aren't near-duplicates at one price.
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
    return sorted(picks, key=lambda pick: pick["total_price"]), floor_applied


def hotel_search(state: TripState) -> dict:
    c = TripConstraints(**state["constraints"])
    if c.destination_place is None:
        return {"hotel_options": empty_result("skipped", "destination not resolved to a place")}
    stay = stay_dates(state)
    if stay is None:
        return {"hotel_options": empty_result("skipped", "no stay length (one-way trip without nights)")}
    checkin, checkout = stay
    travelers = c.travelers or 1
    requested = c.hotel_amenities or []
    amenities = [tag for tag in requested if tag in AMENITY_FACILITIES]
    result: HotelOptions = {
        "status": "empty", "reason": "no hotels found", "checkin": checkin.isoformat(),
        "checkout": checkout.isoformat(), "rooms": room_count(travelers), "hotel_budget": hotel_budget(state),
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "over_budget": False,
        "picks": [], "unknown_amenities": [tag for tag in requested if tag not in amenities],
        "unmet_hard": [], "rating_floor_applied": False, "preferences_used": False,
    }
    if result["hotel_budget"] <= 0:
        result.update(over_budget=True, reason="no budget left for hotels after the cheapest flight")
        return {"hotel_options": result}
    area, spot = _locate_area(c) if c.hotel_area else (None, None)
    if area is not None:
        result["area"] = area
    search_args = (checkin, checkout, travelers, result["rooms"])
    search_options = {"max_total": result["hotel_budget"], "mode": c.mode, "amenities": amenities}
    try:
        found = None
        if spot is not None:
            found = search_hotels_with_prices(spot, *search_args, **search_options, near_area=True)
            if not found["hotels"]:
                # Nothing near the place fits: say so and show hotels around the city instead
                area["status"] = "over_budget" if found["cheapest"] else "no_hotels"
                found = None
        if found is None:
            found = search_hotels_with_prices(c.destination_place, *search_args, **search_options)
    except LiteAPIError as exc:  # includes the daily call limit; never crash the graph
        result["reason"] = f"hotel search failed: {exc}"
        return {"hotel_options": result}
    if found["radius_km"] is not None:
        result["radius_m"] = round(found["radius_km"] * 1000)
    quoted = found["hotels"] or ([found["cheapest"]] if found["cheapest"] else [])
    if quoted:
        result["sandbox"] = quoted[0].get("sandbox", False)
        result["fetched_at"] = quoted[0].get("fetched_at", result["fetched_at"])
    hotels = found["hotels"]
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
    elif found["unmet_hard"]:
        result.update(unmet_hard=found["unmet_hard"],
                      reason=f"no hotel lists {', '.join(found['unmet_hard'])} within {found['radius_km']:g} km")
    elif found["cheapest"]:
        result.update(over_budget=True, reason=(f"no hotel fits the ${result['hotel_budget']:,.2f} hotel budget; "
                                                f"the cheapest found is ${found['cheapest']['total_price']:,.2f}"))
    else:
        result["reason"] = f"no hotels with prices found within {found['radius_km'] or 0:g} km"
    return {"hotel_options": result}
