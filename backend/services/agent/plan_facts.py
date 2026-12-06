"""A finished plan as a few facts, for the AI summary and the chat about the plan.

Claude never sees prices it could misread or invent: only these numbers, copied from the
planning results (flight_offers, hotel_options, flight_trends), go into its prompts.
"""
import json
from typing import Optional

from services.agent.nodes.hotel_search import recommended_offer

HOTELS_IN_FACTS = 3


def _place(c: dict, key: str) -> Optional[str]:
    place = c.get(f"{key}_place") or {}
    return f"{place['city']}, {place['state']}" if place.get("city") else c.get(key)


def plan_facts(values: dict) -> Optional[dict]:
    """The plan's facts, or None when planning hasn't produced results yet."""
    offers = values.get("flight_offers") or {}
    hotels = values.get("hotel_options") or {}
    if not offers and not hotels:
        return None
    c = values.get("constraints") or {}
    facts: dict = {"trip": {k: v for k, v in {
        "from": _place(c, "origin"), "to": _place(c, "destination"), "mode": c.get("mode"),
        "depart_date": c.get("depart_date"), "window": [c["flexible_start"], c["flexible_end"]] if c.get("flexible_start") else None,
        "return_date": c.get("return_date"), "nights": c.get("trip_nights"), "travelers": c.get("travelers"),
        "budget_usd": c.get("budget")}.items() if v is not None}}
    flight = recommended_offer(offers)
    if flight:
        legs = [leg for leg in (flight["outbound"], flight.get("inbound")) if leg]
        facts["recommended_flight"] = {
            "airports": f"{flight['outbound']['origin']} to {flight['outbound']['destination']}",
            "total_usd": flight["total_amount"], "stops": max(leg["stops"] for leg in legs),
            "airlines": sorted({carrier for leg in legs for carrier in leg["carriers"]}),
            "leaves": flight["outbound"]["depart_at"], "returns": flight["inbound"]["depart_at"] if flight.get("inbound") else None,
            "why": [tag.replace("_", " ") for tag in flight.get("tags", [])]}
    elif offers:
        facts["flights"] = offers.get("reason") or "no flights found"
    picks = hotels.get("picks") or []
    if picks:
        facts["hotels"] = [{"name": p.get("name"), "role": p["role"].replace("_", " "), "total_usd": p["total_price"],
                            "per_night_usd": p["per_night"], "rating": p.get("rating"), "km_from_center": p["distance_km"]}
                           for p in picks[:HOTELS_IN_FACTS]]
        # km_from_center is measured from here: the place asked for when the search used it
        facts["stay"] = {"checkin": hotels.get("checkin"), "checkout": hotels.get("checkout"),
                         "hotels_near": _hotels_near(hotels.get("area"))}
    elif hotels:
        facts["hotels"] = hotels.get("reason") or "no hotels found"
    if hotels.get("budget_set") and hotels.get("hotel_budget") is not None:
        facts["hotel_budget_usd"] = hotels["hotel_budget"]   # the traveler's own, from Search hotels
    if c.get("budget") is not None:
        spent = (flight["total_amount"] if flight else 0) + (picks[0]["total_price"] if picks else 0)
        facts["budget_left_usd"] = round(c["budget"] - spent, 2)
        if hotels.get("budget_set") and picks and spent > c["budget"]:
            # Allowed on purpose (a bigger hotel budget than the flight leaves), but said plainly
            facts["over_total_note"] = (f"With your ${hotels['hotel_budget']:,.2f} hotel budget, the flight and the "
                                        f"cheapest hotel come to ${spent:,.2f}, ${spent - c['budget']:,.2f} over the "
                                        f"${c['budget']:,.2f} trip budget.")
    notes = [f"{n['airline']} carries {round(n['market_share'] * 100)}% of {n['airports']} but isn't in our results"
             for n in offers.get("coverage") or []]
    if offers.get("stops_relaxed"):
        notes.append("no flight fit the stop limit, so these have the fewest stops found")
    if (values.get("flight_trends") or {}).get("home", {}).get("limited_history"):
        notes.append("the route has little recent fare history")
    if hotels.get("sandbox"):
        notes.append("hotel prices are sandbox test prices and may differ when booking")
    if notes:
        facts["notes"] = notes
    missed = area_note(hotels.get("area"))
    if missed:
        facts["area_note"] = missed
    over = budget_note(hotels, bool(flight))
    if over:
        facts["budget_note"] = over
    return facts


def _hotels_near(area: Optional[dict]) -> str:
    return (area.get("name") or area["query"]) if area and area.get("status") == "used" else "the city center"


# Why the hotels aren't near the place the traveler asked for (HotelArea status)
AREA_MISSED = {
    "over_budget": "nothing near {area} fits the budget",
    "no_hotels": "no hotels near {area} had rooms for these dates",
    "too_far": "{area} is too far from the destination city",
    "not_found": "the hotel search couldn't find {area}",
    "lookup_failed": "the hotel search couldn't look up {area} right now",
}


def area_note(area: Optional[dict]) -> Optional[str]:
    """A sentence saying the hotels aren't near the place asked for, or None when they are
    (or no place was asked for). Code-written and always in the summary (UI feedback 10:
    the chat promised hotels by Disney World, and the plan quietly used the city center)."""
    if not area or area.get("status") == "used":
        return None
    reason = AREA_MISSED.get(area.get("status"), AREA_MISSED["lookup_failed"])
    name = area.get("name") or area["query"]
    return (f"You asked to stay near {name}, but {reason.format(area=name)}, "
            "so these hotels are near the city center.")


def budget_note(hotels: dict, flew: bool) -> Optional[str]:
    """A sentence saying no hotel fits the budget and these are the cheapest anyway, or None.
    Code-written and always in the summary, like area_note."""
    picks = hotels.get("picks") or []
    if not hotels.get("over_budget") or not picks:
        return None
    left = hotels.get("hotel_budget") or 0
    cheapest = f"the {len(picks)} cheapest found, from ${picks[0]['total_price']:,.2f}" if len(picks) > 1 \
        else f"the cheapest found, at ${picks[0]['total_price']:,.2f}"
    if hotels.get("budget_set"):
        why = f"No hotel fits your ${left:,.2f} hotel budget"
    elif left <= 0:
        why = "The flight uses the whole budget, so nothing is left for hotels"
    else:
        why = f"No hotel fits the ${left:,.2f} left for hotels after the flight" if flew \
            else f"No hotel fits the ${left:,.2f} budget"
    return f"{why}; these are {cheapest}. Check their exact room prices, or raise the hotel budget with Edit hotel search."


# Notes written by code that lead the summary word for word (the AI summarizes the rest)
LEAD_NOTES = ("area_note", "budget_note", "over_total_note")


def facts_text(facts: dict) -> str:
    return json.dumps(facts, ensure_ascii=False, separators=(",", ":"))


def fallback_summary(facts: dict) -> str:
    """A summary from templates, for when the AI call fails."""
    parts = [facts[key] for key in LEAD_NOTES if facts.get(key)]
    flight = facts.get("recommended_flight")
    if flight:
        stops = "nonstop" if flight["stops"] == 0 else f"{flight['stops']} stop{'s' if flight['stops'] > 1 else ''}"
        parts.append(f"The recommended flight is {flight['airports']} for ${flight['total_usd']:,.2f}, {stops}.")
    elif isinstance(facts.get("flights"), str):
        parts.append(f"No flights: {facts['flights']}.")
    hotels = facts.get("hotels")
    if isinstance(hotels, list) and hotels:
        parts.append(f"The best-priced hotel is {hotels[0]['name']} at ${hotels[0]['total_usd']:,.2f} for the stay.")
    elif isinstance(hotels, str):
        parts.append(f"No hotels: {hotels}.")
    if "budget_left_usd" in facts:
        left = facts["budget_left_usd"]
        parts.append(f"That leaves ${left:,.2f} of the budget." if left >= 0 else f"That's ${-left:,.2f} over the budget.")
    parts.append("Ask me anything about the plan.")
    return " ".join(parts)
