"""A finished trip run as a saved travel plan (models/travel_plan.py, routes/plans.py).

plan_record reads the run's resolved trip details and planning results and copies an
allowlist of fields into schemas/travel_plan.py. It makes no AI or provider calls: everything
comes from what the run already found, so saving (or retrying a save) costs nothing.

Left out on purpose:
- the request and the chat (raw prompts), and the city text as typed (the resolved place is kept)
- activities, hotel wishes, the place to stay near and the AI's "why it fits" notes: free text
  that can name people, homes or workplaces
- amenity tags asked for (and which hotels have them): they can reveal health needs ("accessible")
- provider ids (Duffel offers, LiteAPI hotels) and offer expiry
- the run's internals: messages, cards, errors, search logs, fare history and coverage notes
"""
from typing import Optional

from schemas.travel_plan import (FlightLeg, FlightOption, ItineraryItem, PlanDates, PlanDetails, PlanFlights,
                                 PlanHotel, PlanRecord, PlanStay)
from services.agent.nodes.hotel_search import recommended_offer

FLIGHT_OPTIONS_KEPT = 5   # the recommended flight, then the cheapest others
HOTELS_KEPT = 5           # hotel_search picks at most 5
NAME_MAX, ADDRESS_MAX, CARRIER_MAX, CARRIERS_KEPT = 200, 300, 80, 10
FLIGHT_TAGS = {"cheapest", "fastest", "best_balance", "alternative_airport", "home_airport"}
STATUSES = {"ok", "skipped", "empty"}
# Same-day steps in travel order
ITINERARY_ORDER = {"outbound_flight": 0, "check_in": 1, "check_out": 2, "return_flight": 3}

INCOMPLETE = "This plan's results are incomplete, so it can't be saved."
NOTHING = "This plan found no flights or hotels, so there's nothing to save."
UNRESOLVED = "This plan's cities aren't resolved, so it can't be saved."


class PlanNotSaveable(ValueError):
    """A run that isn't a finished plan with something in it. The message is shown to the user."""


def finished(snapshot) -> bool:
    """The run went all the way: nothing left to run, no card waiting, and hotel_search (the
    last planning step, run for every trip) has its result. A run that failed or was abandoned
    stops before the end and still has a next step."""
    values = snapshot.values
    return bool(values) and not snapshot.next and not snapshot.interrupts and "hotel_options" in values


def plan_record(values: dict) -> PlanRecord:
    """The plan to store from a finished run's state. Raises PlanNotSaveable when the results
    are malformed or hold neither a flight nor a hotel."""
    try:
        record = _record(values)
    except PlanNotSaveable:
        raise
    except (ValueError, KeyError, TypeError, AttributeError) as e:   # pydantic's ValidationError is a ValueError
        raise PlanNotSaveable(INCOMPLETE) from e
    flights = record.details.flights
    stay = record.details.stay
    if not (flights and flights.options) and not (stay and stay.hotels):
        raise PlanNotSaveable(NOTHING)
    return record


def saveable(values: dict) -> bool:
    try:
        plan_record(values)
    except PlanNotSaveable:
        return False
    return True


def _record(values: dict) -> PlanRecord:
    c = values.get("constraints") or {}
    mode = c.get("mode")
    if mode not in ("fly", "drive"):
        raise PlanNotSaveable(INCOMPLETE)
    flights = _flights(values.get("flight_offers")) if mode == "fly" else None
    stay = _stay(values.get("hotel_options"))
    first = flights.options[0] if flights and flights.options else None
    return PlanRecord(
        origin=_place(c, "origin"), destination=_place(c, "destination"), mode=mode,
        trip_type=c.get("trip_type"),
        dates=PlanDates(depart_date=c.get("depart_date"), flexible_start=c.get("flexible_start"),
                        flexible_end=c.get("flexible_end"), return_date=c.get("return_date"),
                        nights=c.get("trip_nights")),
        travelers=c.get("travelers"), budget=c.get("budget"),
        details=PlanDetails(flights=flights, stay=stay,
                            itinerary=_itinerary(first if first and first.recommended else None, stay)))


def _place(c: dict, key: str) -> str:
    """"City, ST" from the resolved place (our places table), never the text as typed."""
    place = c.get(f"{key}_place")
    if not isinstance(place, dict) or not place.get("city") or not place.get("state"):
        raise PlanNotSaveable(UNRESOLVED)
    return f"{place['city']}, {place['state']}"


def _text(value, limit: int) -> Optional[str]:
    if not isinstance(value, str):
        return None
    return value.strip()[:limit] or None


def _flights(offers) -> Optional[PlanFlights]:
    if not isinstance(offers, dict) or offers.get("status") not in STATUSES:
        return None
    pick = recommended_offer(offers)   # None unless the search is "ok" with a shortlist
    shortlist = (offers.get("shortlist") or []) if pick else []
    # The recommended flight leads; the shortlist is already cheapest first
    chosen = [pick] + [offer for offer in shortlist if offer is not pick] if pick else []
    return PlanFlights(status=offers["status"], prices_fetched_at=offers.get("fetched_at"),
                       stops_relaxed=bool(offers.get("stops_relaxed")),
                       options=[_flight(offer, offer is pick) for offer in chosen[:FLIGHT_OPTIONS_KEPT]])


def _flight(offer: dict, recommended: bool) -> FlightOption:
    metrics = offer.get("metrics") or {}
    return FlightOption(
        recommended=recommended, total_usd=offer["total_amount"], per_person_usd=offer["per_person"],
        tags=[tag for tag in offer.get("tags") or [] if tag in FLIGHT_TAGS],
        from_alternative_airport=bool(offer.get("from_alternative_airport")),
        outbound=_leg(offer["outbound"]), inbound=_leg(offer["inbound"]) if offer.get("inbound") else None,
        red_eye=metrics.get("red_eye"), overnight_layover=metrics.get("overnight_layover"),
        airport_change=metrics.get("airport_change"), carry_on_included=metrics.get("carry_on_included"))


def _leg(leg: dict) -> FlightLeg:
    carriers = [name for name in (_text(c, CARRIER_MAX) for c in leg.get("carriers") or []) if name]
    return FlightLeg(origin=leg["origin"], destination=leg["destination"], depart_at=leg["depart_at"],
                     arrive_at=leg["arrive_at"], duration_min=leg["duration_min"], stops=leg["stops"],
                     carriers=carriers[:CARRIERS_KEPT])


def _stay(hotels) -> Optional[PlanStay]:
    if not isinstance(hotels, dict) or hotels.get("status") not in STATUSES:
        return None
    picks = (hotels.get("picks") or []) if hotels["status"] == "ok" else []
    area = hotels.get("area") or {}
    return PlanStay(
        status=hotels["status"], checkin=hotels.get("checkin"), checkout=hotels.get("checkout"),
        rooms=hotels.get("rooms"), hotel_budget_usd=hotels.get("hotel_budget"), over_budget=hotels.get("over_budget"),
        sandbox_prices=bool(hotels.get("sandbox")), prices_fetched_at=hotels.get("fetched_at"),
        distances_from="requested_area" if area.get("status") == "used" else "city_center",
        hotels=[_hotel(pick) for pick in picks[:HOTELS_KEPT]])


def _hotel(pick: dict) -> PlanHotel:
    rating = pick.get("rating")
    return PlanHotel(
        role=pick["role"], name=_text(pick.get("name"), NAME_MAX), total_usd=pick["total_price"],
        per_night_usd=pick["per_night"],
        # LiteAPI ratings are 0-10; anything else is dropped rather than failing the plan
        rating=rating if isinstance(rating, (int, float)) and 0 <= rating <= 10 else None,
        distance_km=pick.get("distance_km"), latitude=pick.get("latitude"), longitude=pick.get("longitude"),
        address=_text(pick.get("address"), ADDRESS_MAX))


def _itinerary(flight: Optional[FlightOption], stay: Optional[PlanStay]) -> list[ItineraryItem]:
    """The plan's dated steps, from the recommended flight and the stay only (no day-by-day
    activities: the planner doesn't make them, and none are invented here)."""
    items = []
    if flight:
        out = flight.outbound
        items.append(ItineraryItem(date=out.depart_at.date(), kind="outbound_flight", time=out.depart_at,
                                   origin=out.origin, destination=out.destination))
        if flight.inbound:
            back = flight.inbound
            items.append(ItineraryItem(date=back.depart_at.date(), kind="return_flight", time=back.depart_at,
                                       origin=back.origin, destination=back.destination))
    if stay and stay.hotels:
        if stay.checkin:
            items.append(ItineraryItem(date=stay.checkin, kind="check_in"))
        if stay.checkout:
            items.append(ItineraryItem(date=stay.checkout, kind="check_out"))
    return sorted(items, key=lambda item: (item.date, ITINERARY_ORDER[item.kind]))
