"""Readable terminal summaries of the trip and the planning results, for the local demo
(python -m services.agent.graph). The frontend reads the same state as JSON instead.

Each formatter takes one node's result and returns lines of text; missing keys are
fine, since a result that isn't "ok" may hold only status and reason.
"""
from datetime import datetime
from typing import Optional

SHORTLIST_SHOWN = 8   # flight offers printed; the full shortlist stays in state


def _money(amount: Optional[float]) -> str:
    return "-" if amount is None else f"${amount:,.2f}"


def _day(iso: Optional[str]) -> str:
    """'2026-12-19' or a datetime -> 'Sat Dec 19'."""
    if not iso:
        return "-"
    return datetime.fromisoformat(iso[:10]).strftime("%a %b %d").replace(" 0", " ")


def _time(iso: str) -> str:
    """'2026-12-19T06:05:00' -> '6:05am'."""
    return datetime.fromisoformat(iso).strftime("%I:%M%p").lstrip("0").lower()


def _duration(minutes: int) -> str:
    return f"{minutes // 60}h{minutes % 60:02d}"


def _header(title: str, result: dict) -> list[str]:
    status = result.get("status", "?")
    line = f"== {title}: {status}"
    if result.get("reason"):
        line += f" ({result['reason']})"
    return ["", line]


def format_trip(constraints: dict) -> list[str]:
    """The finished intake, one field per line, places shown as 'City, ST (airports)'."""
    lines = ["", "== Trip"]
    for key, value in constraints.items():
        if value is None or value == [] or key in ("origin", "destination"):
            continue
        if key.endswith("_place") and isinstance(value, dict):
            airports = ", ".join(value.get("airports") or [])
            value = f"{value.get('city')}, {value.get('state')}" + (f" ({airports})" if airports else "")
            key = key.removesuffix("_place")
        elif isinstance(value, list):
            value = ", ".join(map(str, value))
        elif key == "budget":
            value = _money(value)
        lines.append(f"  {key.replace('_', ' '):<18} {value}")
    return lines


def format_flight_trends(trends: dict) -> list[str]:
    lines = _header("Flight trends (DOT Table 6, typical past fares)", trends)
    home = trends.get("home")
    if home:
        fare = f"{_money(home['avg_fare'])} each way on average" if home.get("has_data") else "no fare history"
        if home.get("limited_history"):
            fare += " (limited history: few recent quarters, so a rough guide)"
        lines.append(f"  Route: {home['route']}, {fare}")
    for option in trends.get("options") or []:
        kind = option.get("kind") or ("alternative" if option.get("suggested") else "near_miss")
        label = {"alternative": "Alternative", "near_miss": "Near miss (searched only)",
                 "hub": "Nearby hub (searched only)"}.get(kind, kind)
        saves = option.get("savings_each_way")
        fare = f"{_money(option['avg_fare'])} each way" if option.get("avg_fare") is not None else "no recent fare history"
        lines.append(f"  {label}: {option['route']} via {'/'.join(option['airports'])}, "
                     f"{option['distance_km']:.0f} km away, {fare}"
                     + (f", saves {_money(saves)}" if saves and saves > 0 else ""))
    chart = trends.get("chart")
    if chart:
        lines.append(f"  Average fare by quarter ({chart.get('years', '')}):")
        quarters = [label.split(" ")[0] for label in chart.get("x") or []]
        width = max((len(series["label"]) for series in chart.get("series") or []), default=0) + 2
        lines.append("    " + " " * width + "".join(f"{q:>10}" for q in quarters))
        for series in chart.get("series") or []:
            values = "".join(f"{_money(v):>10}" for v in series.get("values") or [])
            lines.append(f"    {series['label']:<{width}}{values}")
    airports = trends.get("search_airports")
    if airports:
        lines.append(f"  Search airports: {', '.join(airports['origin'])} -> {', '.join(airports['destination'])}")
    dates = trends.get("candidate_dates") or []
    if dates:
        lines.append("  Dates to try: " + "; ".join(
            _day(d["depart_date"]) + (f" -> {_day(d['return_date'])}" if d.get("return_date") else "")
            for d in dates))
    check = trends.get("budget_check")
    if check and check.get("typical_trip_total") is not None:
        verdict = "fits the budget" if check.get("fits") else "is over the budget"
        lines.append(f"  Budget: a typical trip's flights ({_money(check['typical_trip_total'])}) {verdict}")
    return lines


def _slice(flight: dict) -> str:
    stops = "nonstop" if flight["stops"] == 0 else f"{flight['stops']} stop" + ("s" if flight["stops"] > 1 else "")
    return (f"{flight['origin']}->{flight['destination']} {_day(flight['depart_at'])} "
            f"{_time(flight['depart_at'])}-{_time(flight['arrive_at'])} "
            f"({_duration(flight['duration_min'])}, {stops}, {'/'.join(dict.fromkeys(flight['carriers']))})")


def format_flight_offers(offers: dict) -> list[str]:
    lines = _header("Flights (Duffel, live)", offers)
    searches = offers.get("searches") or []
    if searches:
        lines.append(f"  {len(searches)} searches:")
        for search in searches:
            when = _day(search["depart_date"]) + (f" -> {_day(search['return_date'])}" if search.get("return_date") else "")
            found = (f"error: {search['error']}" if search.get("error")
                     else f"{search['offers']} offers, from {_money(search.get('cheapest_total'))}")
            lines.append(f"    {search['origin']}->{search['destination']:<4} {when:<22} {search['kind']:<12} {found}")
    if offers.get("stops_relaxed"):
        lines.append("  No flights within your stop limit; showing the fewest stops found")
    for note in offers.get("coverage") or []:
        lines.append(f"  {note['airline']} carries {note['market_share']:.0%} of passengers on {note['route']} "
                     f"but isn't in these results (our flight provider may not sell it). Check:")
        for url in filter(None, (note.get("airline_url"), note["google_flights_url"])):
            lines.append(f"    {url}")
    shortlist = sorted(offers.get("shortlist") or [], key=lambda offer: offer["total_amount"])
    if shortlist:
        lines.append(f"  Shortlist, cheapest first ({min(len(shortlist), SHORTLIST_SHOWN)} of {len(shortlist)}):")
        for offer in shortlist[:SHORTLIST_SHOWN]:
            lines.append(f"    {_money(offer['total_amount']):>10}  out  {_slice(offer['outbound'])}")
            if offer.get("inbound"):
                lines.append(f"    {'':>10}  back {_slice(offer['inbound'])}")
            notes = list(offer.get("tags") or [])
            metrics = offer.get("metrics") or {}
            notes += [label for key, label in (("red_eye", "red-eye"), ("overnight_layover", "overnight layover"),
                                               ("airport_change", "airport change"),
                                               ("different_return_airport", "returns to another airport"))
                      if metrics.get(key)]
            if metrics.get("drive_min"):
                notes.append(f"about {_duration(metrics['drive_min'])} driving to and from airports")
            if notes:
                lines.append(f"    {'':>10}  {', '.join(notes).replace('_', ' ')}")
    return lines


def format_hotel_options(hotels: dict) -> list[str]:
    source = {True: "LiteAPI sandbox: test prices, may differ from real rates", False: "LiteAPI, live"}.get(
        hotels.get("sandbox"), "LiteAPI")
    lines = _header(f"Hotels ({source})", hotels)
    if hotels.get("checkin"):
        rooms = hotels.get("rooms", 1)
        stay = f"  {_day(hotels['checkin'])} -> {_day(hotels.get('checkout'))}, {rooms} room{'s' if rooms != 1 else ''}"
        if "hotel_budget" in hotels:
            stay += f", hotel budget {_money(hotels['hotel_budget'])}"
        if hotels.get("radius_m"):
            stay += f", within {hotels['radius_m'] / 1000:g} km"
        lines.append(stay)
    area = hotels.get("area")
    if area:
        name = area.get("name") or area["query"]
        km = area.get("km_from_city_center")
        away = f", {km:g} km from the city center" if km is not None else ""
        lines.append({
            "used": f"  Near {name}{away}: distances below are from there",
            "not_found": f"  Couldn't find {area['query']}; showing hotels near the city center",
            "too_far": f"  {name} is too far from the destination{away}; showing hotels near the city center",
            "lookup_failed": f"  Couldn't look up {area['query']} (LiteAPI error); showing hotels near the city center",
            "over_budget": f"  Nothing near {name} fits the budget; showing hotels near the city center",
            "no_hotels": f"  No hotels found near {name}; showing hotels near the city center",
        }.get(area.get("status"), f"  Area: {name}"))
    if hotels.get("preferences_used"):
        fits = sum(1 for pick in hotels.get("picks") or [] if pick.get("preference_fit"))
        lines.append("  Preferences: rated by AI, " + (f"{fits} of the picks fit (marked below)" if fits
                                                       else "none of the picks fit"))
    elif hotels.get("preferences_error"):
        lines.append(f"  Preferences: not used ({hotels['preferences_error']})")
    for key, label in (("unknown_amenities", "Unknown amenities"), ("unmet_hard", "No hotel lists")):
        if hotels.get(key):
            lines.append(f"  {label}: {', '.join(hotels[key])}")
    if hotels.get("rating_floor_applied"):
        lines.append("  Hotels rated below 5 were left out")
    for pick in hotels.get("picks") or []:
        rating = f"rated {pick['rating']:g}" if pick.get("rating") is not None else "unrated"
        lines.append(f"    {pick['role']:<13}{_money(pick['total_price']):>10} ({_money(pick['per_night'])}/night)  "
                     f"{rating:<10} {pick['distance_km']:>4.1f} km  {pick.get('name') or pick['hotel_id']}")
        details = []
        if pick.get("matched_amenities"):
            details.append("has " + ", ".join(pick["matched_amenities"]))
        if pick.get("missing_amenities"):
            details.append("doesn't list " + ", ".join(pick["missing_amenities"]))
        if pick.get("preference_fit"):
            details.append(f"{pick['preference_fit']} fit: {pick.get('preference_why') or ''}".rstrip(": "))
        if details:
            lines.append(f"    {'':<13}{'':>10}  " + "; ".join(details))
    return lines


FORMATTERS = {"flight_trends": format_flight_trends, "flight_offers": format_flight_offers,
              "hotel_options": format_hotel_options}
