"""Probe flight dates and airports within the trip budget and shortlist Duffel offers."""
from datetime import date, datetime, timedelta, timezone
from itertools import product
import re
from typing import Optional

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from db.database import SessionLocal
from services.agent.events import emit, money
from models.location import Airport

from services.agent.state import (CoverageNote, FlightOffers, TripConstraints, TripState, empty_result,
                                  flight_skip_reason)
from services.airlines import AIRLINES, airline_name, flies_with, google_flights_url
from services.duffel_client import DuffelError, DuffelSearchBlocked
from services.location_service import no_market_airport_codes, place_label
from services.flight_service import _initial_departure_dates, _search_offers, _shortlist_offers, recommended_offer

MAX_SEARCHES_PER_TRIP = 10
NEAR_TIE_RATIO = 1.05   # a probe date within 5% of the cheapest is also worth a look
# A route's largest airline (Table 6) with at least this passenger share is noted when the
# Duffel results don't include it: Duffel doesn't sell every airline (Delta, Southwest).
COVERAGE_MIN_SHARE = 0.30
# Airlines open sales about 11 months (330-ish days) before departure; trips whose return
# (or one-way flight) is later than this find nothing, so they aren't searched at all
SALES_HORIZON_DAYS = 330
TOO_FAR_AHEAD = ("airlines haven't put flights this far ahead on sale yet (sales open about "
                 f"{SALES_HORIZON_DAYS} days before departure); check the trip's year")


KINDS = ("home", "alternative", "near_miss", "hub")


def _sides(airports: dict, kinds: dict) -> dict:
    """{"origin": {"home": [...], "alternative": [...], "near_miss": [...], "hub": [...]}, ...}.

    "home" is the group searched first. When a side has no home airport (Portsmouth, NH),
    the hub takes its place, else its first airport. Those airports keep their own kind
    in the search log (_route_kind); only their search order changes.
    """
    grouped = {}
    for side, codes in airports.items():
        groups = {kind: [] for kind in KINDS}
        for code in codes:
            groups[kinds[side].get(code, "home")].append(code)
        if not groups["home"]:
            if groups["hub"]:
                groups["home"], groups["hub"] = groups["hub"], []
            else:
                groups["home"] = codes[:1]
        grouped[side] = groups
    return grouped


def _route_kind(pair: tuple[str, str], kinds: dict) -> str:
    """A route's kind from its two airports: near_miss, then alternative, then hub, else home."""
    found = {kinds["origin"].get(pair[0], "home"), kinds["destination"].get(pair[1], "home")}
    return next((kind for kind in ("near_miss", "alternative", "hub") if kind in found), "home")


def _priority_routes(airports: dict, kinds: dict) -> list[tuple[tuple[str, str], str]]:
    """Airport pairs in search order, each with its kind (home, alternative, near_miss, hub).

    1. Home to home: the main airports first, then each place's own airport.
    2. An alternative or the hub against the other side's main airport.
    3. Alternative to alternative.
    4. A near miss against the other side's main airport only.
    """
    sides = _sides(airports, kinds)
    o, d = sides["origin"], sides["destination"]
    main_o, main_d = o["home"][0], d["home"][0]
    ordered = (
        list(product(o["home"], d["home"]))
        + [(a, main_d) for a in o["alternative"]] + [(main_o, b) for b in d["alternative"]]
        + [(a, main_d) for a in o["hub"]] + [(main_o, b) for b in d["hub"]]
        + list(product(o["alternative"], d["alternative"]))
        + [(a, main_d) for a in o["near_miss"]] + [(main_o, b) for b in d["near_miss"]]
    )
    routes = {}
    for pair in ordered:
        if pair[0] != pair[1]:
            routes.setdefault(pair, _route_kind(pair, kinds))
    return list(routes.items())


def _extras(anchor: date, near_ties: list[date], start: date, end: date, prices: dict,
            routes: list, kinds: dict, airports: dict):
    """Searches worth spending what is left of the cap on, best first.

    a. The near-tie probe dates on the cheapest route found.
    b. The days next to the chosen date on that route (inside the departure window).
    c. Each alternative or near-miss route, cheapest first, to the other side's
       remaining home airports (the place's own airport when it isn't the main one).
    """
    if not prices:
        return
    route_kind = dict(routes)
    order = {pair: index for index, (pair, _) in enumerate(routes)}
    # Ties go to the higher-priority route, then the earlier date
    _, best = min(prices, key=lambda key: (prices[key], order.get(key[1], len(order)), key[0]))
    for day in near_ties:
        yield day, best
    for offset in (-1, 1):
        ordinal = anchor.toordinal() + offset
        if start.toordinal() <= ordinal <= end.toordinal():
            yield date.fromordinal(ordinal), best
    sides = _sides(airports, kinds)
    priced = sorted({pair for _, pair in prices if route_kind.get(pair, "home") != "home"},
                    key=lambda pair: min(price for (_, p), price in prices.items() if p == pair))
    for origin, destination in priced:
        if kinds["origin"].get(origin) and not kinds["destination"].get(destination):
            for home in sides["destination"]["home"][1:]:
                if home != origin:
                    yield anchor, (origin, home)
        elif kinds["destination"].get(destination) and not kinds["origin"].get(origin):
            for home in sides["origin"]["home"][1:]:
                if home != destination:
                    yield anchor, (home, destination)


def _stops(offer: dict) -> int:
    """The most stops on any slice: max_connections limits each slice, like Duffel's own filter."""
    return max(leg["stops"] for leg in (offer["outbound"], offer.get("inbound")) if leg)


def _drive_minutes(trends: dict) -> Optional[tuple[dict, dict]]:
    """(origin, destination) {IATA: minutes} from flight_trends, or None without them."""
    drive = trends.get("drive_minutes")
    if not isinstance(drive, dict):
        return None
    sides = []
    for side in ("origin", "destination"):
        found = drive.get(side)
        if not isinstance(found, dict):
            return None
        sides.append({str(code).strip().upper(): minutes for code, minutes in found.items()
                      if isinstance(minutes, (int, float)) and minutes >= 0})
    return sides[0], sides[1]


def _add_drive(offer: dict, origin_drive: dict, destination_drive: dict) -> None:
    """Set metrics.drive_min: to and from the airports, both ends, every leg of the trip.

    Outbound leaves from the origin side and lands on the destination side; the return
    the other way round. An airport without an estimate counts as 0.
    """
    total = 0
    for leg, leave, land in ((offer.get("outbound"), origin_drive, destination_drive),
                             (offer.get("inbound"), destination_drive, origin_drive)):
        if leg:
            total += leave.get(leg["origin"], 0) + land.get(leg["destination"], 0)
    offer["metrics"]["drive_min"] = round(total)


def _coverage(trends: dict, options: dict, logs: list[dict], found: list[list[dict]]) -> list[CoverageNote]:
    """Notes for routes whose largest airline (Table 6) is missing from the offers found.

    options maps each side's airport code to its trends option, so a search is matched to
    its market route: the home route, or the alternative / near miss / hub it used. A
    search between two non-home markets, or one that failed, says nothing either way, and
    neither does a route where no airline had offers.
    """
    routes = {}
    for log, offers in zip(logs, found):
        if log["error"]:
            continue
        origin_option = options["origin"].get(log["origin"])
        destination_option = options["destination"].get(log["destination"])
        if origin_option and destination_option:
            continue
        source = origin_option or destination_option or trends.get("home") or {}
        code, share = source.get("largest_carrier"), source.get("largest_share")
        if not code or share is None or share < COVERAGE_MIN_SHARE:
            continue
        entry = routes.setdefault(source.get("route") or f"{log['origin']} → {log['destination']}",
                                  {"code": code, "share": share, "log": log, "offers": []})
        entry["offers"].extend(offers)
    notes = []
    for route, entry in routes.items():
        code, log = entry["code"], entry["log"]
        # A route with no offers at all says nothing about one airline (dates not on sale,
        # no service that day): only note an airline missing next to others that showed up
        if not entry["offers"]:
            continue
        if any(flies_with(leg["carriers"], code) for offer in entry["offers"]
               for leg in (offer["outbound"], offer.get("inbound")) if leg):
            continue
        airline = AIRLINES.get(code)
        notes.append({"route": route, "airports": f"{log['origin']} → {log['destination']}",
                      "airline": airline_name(code), "airline_code": code, "market_share": entry["share"],
                      "offers_found": len(entry["offers"]), "airline_url": airline.site if airline else None,
                      "google_flights_url": google_flights_url(log["origin"], log["destination"],
                                                               log["depart_date"], log["return_date"])})
    return notes


def airport_positions(codes: set[str]) -> dict[str, list[float]]:
    """{IATA: [longitude, latitude]} for the frontend map's flight arcs; {} if unreadable."""
    if not codes:
        return {}
    try:
        with SessionLocal() as db:
            rows = db.execute(select(Airport.iata, Airport.longitude, Airport.latitude)
                              .where(Airport.iata.in_(sorted(codes)))).all()
    except SQLAlchemyError:
        return {}  # the map just falls back to the city centers
    return {code: [lon, lat] for code, lon, lat in rows}


AIRLINES_PER_SEARCH = 6


def _airlines(offers: list[dict]) -> list[dict]:
    """The airlines a search found, most offers first, with their logos when Duffel gave
    them: the live panel shows them as the sources the agent looked through."""
    counts: dict[str, int] = {}
    logos: dict[str, str] = {}
    for offer in offers:
        for leg in (offer["outbound"], offer.get("inbound")):
            for carrier in (leg or {}).get("carriers", []):
                counts[carrier] = counts.get(carrier, 0) + 1
                if (leg.get("logos") or {}).get(carrier):
                    logos.setdefault(carrier, leg["logos"][carrier])
    ranked = sorted(counts, key=lambda name: (-counts[name], name))[:AIRLINES_PER_SEARCH]
    return [{"name": name, **({"logo": logos[name]} if name in logos else {})} for name in ranked]


def flight_search(state: TripState) -> dict:
    """Probe dates on the main route, widen to the other routes, then spend the rest.

    At most MAX_SEARCHES_PER_TRIP guarded attempts; see _priority_routes and _extras.
    """
    try:
        c = TripConstraints(**state["constraints"])
    except ValidationError:
        return {"flight_offers": empty_result("empty", "trip constraints are invalid for flight search")}
    skip = flight_skip_reason(c)
    if skip:
        emit("stage", status="skipped")
        return {"flight_offers": empty_result("skipped", skip)}
    emit("stage", status="started")
    result: FlightOffers = {
        "status": "empty", "reason": "no usable flight offers found", "searches_made": 0,
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "cheapest_total": None, "shortlist": [], "searches": [],
    }
    if c.travelers is None or c.trip_type is None:
        result["reason"] = "traveler count or trip type is missing"
        return {"flight_offers": result}
    start, end = c.depart_date or c.flexible_start, c.depart_date or c.flexible_end
    if start is None or end is None:
        result["reason"] = "departure dates are missing"
        return {"flight_offers": result}
    if c.trip_type == "round_trip" and c.return_date is None and c.trip_nights is None:
        result["reason"] = "return date or stay length is missing"
        return {"flight_offers": result}

    trends = state.get("flight_trends") or {}
    if trends.get("status") != "ok":
        trends = {}
    suggested = trends.get("search_airports") or {}
    if not isinstance(suggested, dict):
        suggested = {}
    # Trends chooses which airports to search; flight search only orders the searches.
    # Its options name the alternative airports for each side.
    # Each option has a kind; older results without one: suggested = alternative, else near miss.
    kinds = {"origin": {}, "destination": {}}
    options = {"origin": {}, "destination": {}}   # airport code -> its trends option
    for option in trends.get("options") or []:
        side = {"departure": "origin", "arrival": "destination"}.get(option.get("side"))
        if side:
            kind = option.get("kind")
            if kind not in ("alternative", "near_miss", "hub"):
                kind = "near_miss" if option.get("suggested") is False else "alternative"
            for code in option.get("airports") or []:
                kinds[side].setdefault(str(code).strip().upper(), kind)
                options[side].setdefault(str(code).strip().upper(), option)
    airports = {}
    for side, place in (("origin", c.origin_place), ("destination", c.destination_place)):
        codes = suggested.get(side)
        if not isinstance(codes, list) or not codes:
            # Without trends: the place's own airport only, the closest one with a DOT
            # market (flight_airports is closest first). Older saved places lack it.
            codes = ((place.flight_airports if place.flight_airports is not None else place.airports)[:1]
                     or no_market_airport_codes(place)[:1])   # Alaska and Hawaii have no market
        selected = [code.strip().upper() for code in codes
                    if isinstance(code, str) and re.fullmatch(r"[A-Z]{3}", code.strip().upper())]
        airports[side] = list(dict.fromkeys(selected))
    unsearchable = [(side, place) for side, place in (("origin", c.origin_place), ("destination", c.destination_place))
                    if not airports[side]]
    if unsearchable:
        # Said plainly in the card and the summary: which city, and that no airport near it
        # is one we can search (not that the airports "couldn't be identified")
        side, place = unsearchable[0]
        result["reason"] = (f"no airport we can search flights {'from' if side == 'origin' else 'to'} "
                            f"near {place_label(place)}")
        return {"flight_offers": result}

    # Narrow candidate bounds before using trend dates as calendar-heuristic seeds.
    if c.trip_type == "round_trip" and c.return_date:
        if c.trip_nights and c.depart_date is None:
            start = end = c.return_date - timedelta(days=c.trip_nights)
        else:
            end = min(end, c.return_date)
    elif c.trip_type == "round_trip":
        end = min(end, date.max - timedelta(days=c.trip_nights))
    dates = []
    candidates = trends.get("candidate_dates") or []
    if not isinstance(candidates, list):
        candidates = []
    for candidate in candidates:
        try:
            depart = date.fromisoformat(candidate["depart_date"])
            back = None
            if c.trip_type == "round_trip":
                raw_back = candidate.get("return_date")
                back = date.fromisoformat(raw_back) if raw_back is not None else (
                    c.return_date or depart + timedelta(days=c.trip_nights))
        except (KeyError, TypeError, ValueError):
            continue
        if not start <= depart <= end:
            continue
        if back is not None and (back < depart or (c.return_date and back != c.return_date)
                                 or (c.trip_nights and (back - depart).days != c.trip_nights)):
            continue
        if (depart, back) not in dates:
            dates.append((depart, back))
        if len(dates) == 3:
            break
    departures = _initial_departure_dates(c, preferred_dates=[depart for depart, _ in dates])
    if departures and SALES_HORIZON_DAYS is not None:
        # Keep the probe dates whose whole trip is already on sale
        last_day = datetime.now(timezone.utc).date() + timedelta(days=SALES_HORIZON_DAYS)
        on_sale = [depart for depart in departures if (
            depart if c.trip_type == "one_way" else c.return_date or depart + timedelta(days=c.trip_nights)) <= last_day]
        if not on_sale:
            result["reason"] = TOO_FAR_AHEAD
            emit("say", text="Airlines haven't put flights this far ahead on sale yet, so I didn't search. "
                             "Check the trip's year.")
            return {"flight_offers": result}
        departures = on_sale
    routes = _priority_routes(airports, kinds)
    if not routes or not departures:
        result["reason"] = "no distinct origin/destination airport pairs" if not routes else "no usable departure dates"
        return {"flight_offers": result}
    route_kind = dict(routes)
    if not trends:
        # Trends didn't run or found nothing, so the map hasn't seen these airports yet
        positions = airport_positions({code for codes in airports.values() for code in codes})
        for side, codes in airports.items():
            emit("airports", side=side, airports=[
                {"code": code, "name": None, "lat": positions[code][1], "lon": positions[code][0], "role": "home",
                 "drive_min": None, "avg_fare": None, "saves_each_way": None}
                for code in codes if code in positions])

    offers_by_kind = {kind: [] for kind in KINDS}
    errors, attempted, found_per_search = [], set(), []
    # Duffel is searched with no stop limit, so a nonstop-only trip still finds something.
    # Dates and routes are chosen from offers within max_connections (prices) when any exist,
    # else from every offer (any_prices). See the shortlist step for how the limit applies.
    prices, any_prices = {}, {}
    blocked = None
    drive = _drive_minutes(trends)   # ranking compares flight + drive time when known

    def choosing() -> dict:
        return prices or any_prices

    def search(depart, pair):
        nonlocal blocked
        origin, destination = pair
        kind = route_kind.get(pair) or _route_kind(pair, kinds)
        back = None if c.trip_type == "one_way" else c.return_date or depart + timedelta(days=c.trip_nights)
        attempted.add((depart, pair))
        result["searches_made"] += 1
        log = {"origin": origin, "destination": destination, "depart_date": depart.isoformat(),
               "return_date": back.isoformat() if back else None, "kind": kind, "offers": 0,
               "cheapest_total": None, "error": None}
        result["searches"].append(log)
        search_id = f"s{result['searches_made']}"
        emit("flight_search", id=search_id, status="started", **{"from": origin, "to": destination}, kind=kind,
             depart_date=log["depart_date"], return_date=log["return_date"])
        try:
            found = _search_offers(
                origin, destination, depart, c.travelers, return_date=back,
                max_connections=None, from_alternative_airport=kind != "home",
            )
        except DuffelSearchBlocked as exc:
            blocked = log["error"] = str(exc)
            found_per_search.append([])
        except DuffelError as exc:
            errors.append(str(exc))
            log["error"] = str(exc)
            found_per_search.append([])
        else:
            if drive:
                for offer in found:
                    _add_drive(offer, *drive)
            found_per_search.append(found)
            offers_by_kind[kind].extend(found)
            within = [offer for offer in found if c.max_connections is None or _stops(offer) <= c.max_connections]
            if found:
                any_prices[(depart, pair)] = min(offer["total_amount"] for offer in found)
            if within:
                prices[(depart, pair)] = min(offer["total_amount"] for offer in within)
            log.update(offers=len(found), cheapest_total=any_prices.get((depart, pair)))
        if log["error"]:
            emit("flight_search", id=search_id, status="failed", error=log["error"])
        elif log["offers"]:
            emit("flight_search", id=search_id, status="done", offers=log["offers"], cheapest=log["cheapest_total"],
                 airlines=_airlines(found_per_search[-1]))
        else:
            emit("flight_search", id=search_id, status="empty")

    def can_search() -> bool:
        return not blocked and result["searches_made"] < MAX_SEARCHES_PER_TRIP

    # 1. Probe: the main home route on each initial date picks the date
    probe = routes[0][0]
    for depart in departures:
        if not can_search():
            break
        search(depart, probe)
    chosen = choosing()
    probed = {depart: chosen[(depart, probe)] for depart in departures if (depart, probe) in chosen}
    anchor = min(probed, key=lambda day: (probed[day], day)) if probed else departures[0]
    near_ties = [day for day in departures if day != anchor and day in probed
                 and probed[day] <= probed[anchor] * NEAR_TIE_RATIO]

    # 2. Widen: every other route on the best date, in priority order
    budget_reached = False
    for pair, _ in routes[1:]:
        if (anchor, pair) in attempted:
            continue
        if not can_search():
            budget_reached = not blocked
            break
        search(anchor, pair)

    # 3. Extras while searches remain, chosen from what the searches found
    if not budget_reached and not blocked:
        for depart, pair in _extras(anchor, near_ties, start, end, choosing(), routes, kinds, airports):
            if (depart, pair) in attempted:
                continue
            if not can_search():
                break
            search(depart, pair)

    # 4. Safety net: nothing found at all, so try every route on the other dates too
    # (step 2 only tried them on the anchor date, which was a guess without prices)
    if not any_prices and not budget_reached and not blocked:
        if can_search() and any((depart, pair) not in attempted for depart in departures for pair, _ in routes):
            emit("say", text="No flights found yet, so I'm trying every route on the other dates too.")
        for depart in departures:
            for pair, _ in routes:
                if (depart, pair) in attempted or not can_search():
                    continue
                search(depart, pair)

    # The stop limit: keep only offers within max_connections when there are any; else
    # relax it to the fewest stops found and say so (stops_relaxed), never an empty result.
    if c.max_connections is not None:
        found_stops = [_stops(offer) for kind in KINDS for offer in offers_by_kind[kind]]
        allowed = max(c.max_connections, min(found_stops, default=c.max_connections))
        result["stops_relaxed"] = allowed > c.max_connections
        offers_by_kind = {kind: [offer for offer in offers if _stops(offer) <= allowed]
                          for kind, offers in offers_by_kind.items()}

    # A near miss is shown only when its live price beats the home airports.
    home_best = min((offer["total_amount"] for offer in offers_by_kind["home"]), default=None)
    near_best = min((offer["total_amount"] for offer in offers_by_kind["near_miss"]), default=None)
    near_shown = near_best is not None and (home_best is None or near_best < home_best)
    offers = offers_by_kind["home"] + offers_by_kind["alternative"] + offers_by_kind["hub"] + (
        offers_by_kind["near_miss"] if near_shown else [])

    fetched_at = datetime.now(timezone.utc)
    shortlist = _shortlist_offers(offers, now=fetched_at)
    result.update(fetched_at=fetched_at.isoformat(timespec="seconds"), shortlist=shortlist,
                  coverage=_coverage(trends, options, result["searches"], found_per_search))
    if shortlist:
        result.update(status="ok", cheapest_total=min(offer["total_amount"] for offer in shortlist),
                      recommended_offer_id=recommended_offer(shortlist)["offer_id"])
        result.pop("reason")
        codes = {leg[end] for offer in shortlist for leg in (offer["outbound"], offer["inbound"]) if leg
                 for end in ("origin", "destination")}
        result["airports"] = airport_positions(codes)
        if result.get("stops_relaxed"):
            emit("say", text="Nothing fits your stop limit, so I'm showing the fewest stops I found.")
        pick = recommended_offer(shortlist)
        out, back = pick["outbound"], pick.get("inbound")
        stops = max(leg["stops"] for leg in (out, back) if leg)
        emit("flight_pick", offer_id=pick["offer_id"], **{"from": out["origin"], "to": out["destination"]},
             total=pick["total_amount"], stops=stops, tags=pick["tags"],
             depart_date=out["depart_at"][:10], return_date=back["depart_at"][:10] if back else None)
        emit("say", text=f"Recommended: {money(pick['total_amount'])} from {out['origin']} to {out['destination']}, "
                         + ("nonstop." if stops == 0 else f"{stops} stop{'s' if stops > 1 else ''}."))
    reasons = []
    if errors:
        reasons.append(f"{len(errors)} flight search attempt(s) failed: {errors[0]}")
    if blocked:
        reasons.append(f"search stopped early: {blocked}")
    elif budget_reached:
        reasons.append("per-trip search limit reached")
    if reasons:
        result["reason"] = ". ".join(reasons)
    return {"flight_offers": result}
