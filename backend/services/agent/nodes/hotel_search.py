"""Live hotel search (LiteAPI): up to 5 hotel picks (cheapest, better value, upscale) within the hotel budget.

Works out the search inputs (the fallback rules are in each helper):
- the stay dates, from the chosen flights, else flight trends, else the trip itself
- the number of rooms
- the hotel budget: the trip budget minus the cheapest flight, if flights found one
Then one search_hotels_with_prices call (hard amenities filter, soft ones rank) and
code-only picks; see pick_hotels. No AI call yet: matching hotel_preferences is next.
"""
from datetime import date, datetime, timedelta, timezone
from math import ceil
from typing import Optional

from services.agent.state import (FlightOffers, FlightTrends, HotelOptions, HotelPick, TripConstraints,
                                  TripState, empty_result)
from services.hotel_service import AMENITY_FACILITIES, search_hotels_with_prices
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


def _flight_stay(offers: FlightOffers) -> Optional[tuple[date, Optional[date]]]:
    """Check-in = the cheapest shortlisted flight's arrival day; check-out = its return departure day."""
    shortlist = offers.get("shortlist") or []
    if offers.get("status") != "ok" or not shortlist:
        return None
    cheapest = min(shortlist, key=lambda offer: offer["total_amount"])
    checkin = date.fromisoformat(cheapest["outbound"]["arrive_at"][:10])
    inbound = cheapest.get("inbound")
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
    """The trip budget minus the cheapest flight, if flights found offers; never below 0."""
    budget = TripConstraints(**state["constraints"]).budget or 0.0
    offers = state.get("flight_offers")
    cheapest = offers.get("cheapest_total") if offers and offers["status"] == "ok" else None
    if cheapest is not None:
        budget -= cheapest
    return round(max(budget, 0.0), 2)


def _rating(hotel: dict) -> Optional[float]:
    """The guest rating (0-10) if enough reviews back it, else None (see the hotel probe:
    a 4-review hotel rated 6 says little)."""
    rating, reviews = hotel.get("rating"), hotel.get("review_count") or 0
    return float(rating) if isinstance(rating, (int, float)) and reviews >= MIN_REVIEWS_FOR_RATING else None


def _quality(hotel: dict) -> float:
    """How good a hotel looks: its trusted rating (unrated counts as the floor) plus soft amenities.

    Stars are left out: LiteAPI's stars disagree with guests too often (a 4-star WoodSpring).
    """
    rating = _rating(hotel)
    return (RATING_FLOOR if rating is None else rating) + AMENITY_POINTS * len(hotel.get("matched_amenities") or [])


def _pick(hotel: dict, role: str) -> HotelPick:
    pick: HotelPick = {"role": role, "hotel_id": hotel["hotel_id"], "name": hotel.get("name"),
                       "total_price": hotel["total_price"], "per_night": hotel["per_night"],
                       "rating": hotel.get("rating"), "distance_km": hotel["distance_km"]}
    if "matched_amenities" in hotel:
        pick.update(matched_amenities=hotel["matched_amenities"], missing_amenities=hotel["missing_amenities"])
    return pick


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
    try:
        found = search_hotels_with_prices(
            c.destination_place, checkin, checkout, travelers, result["rooms"],
            max_total=result["hotel_budget"], mode=c.mode, amenities=amenities)
    except LiteAPIError as exc:  # includes the daily call limit; never crash the graph
        result["reason"] = f"hotel search failed: {exc}"
        return {"hotel_options": result}
    if found["radius_km"] is not None:
        result["radius_m"] = round(found["radius_km"] * 1000)
    quoted = found["hotels"] or ([found["cheapest"]] if found["cheapest"] else [])
    if quoted:
        result["sandbox"] = quoted[0].get("sandbox", False)
        result["fetched_at"] = quoted[0].get("fetched_at", result["fetched_at"])
    picks, result["rating_floor_applied"] = pick_hotels(found["hotels"])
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
