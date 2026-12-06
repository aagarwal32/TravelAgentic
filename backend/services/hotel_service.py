"""Small hotel-search results for agents, backed by LiteAPI's guarded client.

Prices are USD for the entire requested stay and all requested rooms. Geographic
distances are straight-line kilometres, not walking or driving distances.
"""

from collections import Counter
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from math import asin, cos, isfinite, radians, sin, sqrt
import re
from typing import TYPE_CHECKING, Callable, Literal, Optional, TypedDict, Union
from urllib.parse import quote

from core.config import settings
from services.liteapi_client import LiteAPIError, _request

if TYPE_CHECKING:
    from services.agent.state import Place


# Hotel search tuning: edit these defaults to change search breadth and cost.
# Searches without a travel mode make one pass at this distance.
DEFAULT_RADIUS_KM = 5
# These are total radii, not increments. Keep each mode's sequence increasing.
# Example: (10, 15, 20) widens by 5 km at each step after the first search.
RADIUS_STEPS_KM = {"fly": (10, 20, 40), "drive": (25, 40)}
# Total radii around a named place (find_area) instead of a city: a landmark is a point.
AREA_RADIUS_STEPS_KM = (3, 8, 15)
# Stop pricing after this many unique hotels have a quote within the stay budget (the
# results show up to 10: the 5 picks, then more behind "Show all").
MIN_AFFORDABLE_HOTELS = 10
# When none fits the budget, this many of the cheapest quoted hotels are kept to show anyway
CHEAPEST_KEPT = 3
# Maximum candidate hotels search_hotels_near lists by default.
HOTEL_LIST_LIMIT = 50
# Hotels to list per radius in search_hotels_with_prices. LiteAPI has no sort option,
# so a small list is an arbitrary sample in a dense city; a large one lets the local
# distance sort find the closest hotels. Still one list call per radius.
SEARCH_LIST_LIMIT = 1_000
# Maximum hotels to quote in one rates request. Check LiteAPI's cap before raising it.
PRICE_CANDIDATE_LIMIT = 50
# Maximum rates requests per search, so an over-budget search can't price every hotel.
MAX_RATE_REQUESTS = 6
# Rates requests one radius may use while wider radii remain, so a dense center (hundreds
# of hotels within 3 km of Central Park, most over budget) can't spend them all before the
# search widens to where prices drop
RATE_REQUESTS_PER_RADIUS = 2
# Hotels with a trusted rating under this don't count toward MIN_AFFORDABLE_HOTELS: the
# picks leave them out (hotel_search.RATING_FLOOR and MIN_REVIEWS_FOR_RATING), so cheap
# low-rated hostels mustn't stop the search early
COUNT_RATING_FLOOR = 5.0
COUNT_MIN_REVIEWS = 20
# Amenities that are never relaxed: a hotel without them is removed before pricing.
# Every other requested amenity only ranks hotels (more matches are priced first).
HARD_AMENITIES = ("pet friendly", "accessible")
# Also hard on drive trips, where the car has to be parked somewhere.
HARD_AMENITIES_WHEN_DRIVING = ("parking",)
# Searching near a named place (find_area): it must be this close to the destination's
# center, and at most this many suggestions get a details call (one per suggestion).
AREA_MAX_KM = 80
AREA_DETAILS_TRIES = 2
# Suggestion types that mark a piece of a place (a road, a building, its parking lot, a
# hotel) rather than the place itself: "Disney World Monorail" is a route. Such
# suggestions are tried after the others.
AREA_PART_TYPES = frozenset({"route", "premise", "subpremise", "street_address", "parking",
                             "parking_lot", "lodging", "hotel", "transit_station", "bus_station"})

# Amenity tag (AMENITY_TAGS in services/agent/state.py) -> the LiteAPI facility IDs that
# count as it; a hotel has the amenity if its facilityIds include ANY of them.
# Hand-picked from /data/facilities (sandbox, Nov 2026) and checked against 1,791 hotels in
# Greenville, Chicago and Denver. "at least N%" is the most common single ID's share of those
# hotels (the probe didn't count hotels with any of the IDs, so the real share is higher).
# Left out on purpose: off-site or nearby options ("Offsite parking", "Access to nearby
# pool"), "Street parking", "No parking available", generic or non-airport shuttles,
# COVID-era entries ("Breakfast takeaway containers") and wired-only internet.
AMENITY_FACILITIES: dict[str, tuple[int, ...]] = {
    "wifi": (107, 47, 164, 775),  # Free WiFi, WiFi available, Paid WiFi, Free WiFi (limited); at least 64%
    "air conditioning": (109,),  # at least 60%
    "24-hour front desk": (8,),  # at least 21%
    "laundry": (22, 920, 23),  # Laundry, Coin laundry on site, Dry cleaning; at least 16%
    "parking": (2, 46, 52, 161, 181, 184, 590, 628, 674, 675, 676, 857, 859, 880),  # on-site, free or paid; at least 49%
    "airport shuttle": (17, 139, 140, 209, 210, 493, 689, 690, 691, 692, 1023),  # rare, at least 0.8%
    "ev charging": (182, 765, 2014),  # at least 6%
    "breakfast": (24, 43, 519, 529, 729, 730, 731, 732, 733, 756, 780, 923, 924, 925, 926,
                  987, 1054, 12112),  # free or paid; rare in this data, at least 3%
    "restaurant": (3, 115, 116, 944),  # at least 10%
    "bar": (7, 199),  # Bar, Pool bar; at least 11%
    "pool": (301, 103, 104, 120, 122, 192, 193, 194, 195, 196, 781, 830, 832, 835, 837, 941),  # at least 10%
    "gym": (11, 492, 757, 6848, 1725, 723, 942),  # at least 19%
    "hot tub": (63, 758, 1092, 9231, 12111),  # Hot tub/Jacuzzi, spa tubs; at least 4%
    "spa": (54, 236, 244, 557, 1102, 940),  # spa/wellness center, full-service spa; at least 2%
    "pet friendly": (4, 217, 218, 956, 957, 958, 2293, 2455),  # Pets allowed, pet bowls/basket, dog area; at least 32%
    "accessible": (185, 25, 588, 591),  # Wheelchair accessible, Facilities for disabled guests, accessible rooms; at least 28%
    "non-smoking": (108, 16, 564),  # Non-smoking throughout/rooms, Smoke-free property; at least 59%
    "family rooms": (28,),  # at least 26%
    "luggage storage": (91,),  # at least 24%
}

# Provider limits and unit conversion, separate from the product settings above.
METERS_PER_KM = 1_000
LITEAPI_MIN_SEARCH_RADIUS_M = 1_000  # Smaller requested radii are enforced locally.
LITEAPI_MAX_LIST_LIMIT = 5_000       # Upper bound accepted by the hotel's list endpoint.


def _positive_int(value: int, name: str, maximum: Optional[int] = None) -> int:
    """Validate a positive integer input, optionally with an API upper bound."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer")
    if maximum is not None and value > maximum:
        raise ValueError(f"{name} must be at most {maximum}")
    return value


def _number(value) -> Optional[float]:
    """Read a finite API number; missing or malformed values remain unknown."""
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
        return result if isfinite(result) else None
    except (TypeError, ValueError):
        return None


def _coordinates(latitude, longitude) -> tuple[float, float]:
    """Validate latitude/longitude in degrees without treating zero as missing."""
    lat, lon = _number(latitude), _number(longitude)
    if lat is None or lon is None or not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise ValueError("latitude/longitude must be finite coordinates in degrees")
    return lat, lon


def _distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return unrounded great-circle distance in kilometres using haversine."""
    dlat, dlon = radians(lat2 - lat1), radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 6371.0088 * 2 * asin(sqrt(min(1.0, max(0.0, a))))


def _rows(body: dict) -> list[dict]:
    """Read an endpoint's data array; distinguish malformed data from no results."""
    data = body.get("data")
    if data is None:
        return []
    if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
        raise LiteAPIError("LiteAPI returned an unexpected data array")
    return data


def _text(value) -> str:
    """Read Google-style display names as well as ordinary text fields."""
    return str(value.get("text", "")) if isinstance(value, dict) else str(value or "")


def _hotel_id(value: str) -> str:
    """Validate a nonempty hotel identifier before making a request."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("hotel_id must be a nonempty string")
    return value.strip()


def _occupancies(adults: int, rooms: int = 1) -> list[dict]:
    """Spread adults evenly across rooms, with at least one adult in every room."""
    _positive_int(adults, "adults")
    _positive_int(rooms, "rooms")
    if rooms > adults:
        raise ValueError("rooms must not exceed adults")
    per_room, extra = divmod(adults, rooms)
    return [{"adults": per_room + (index < extra)} for index in range(rooms)]


def _stay_payload(checkin: date, checkout: date, adults: int, rooms: int) -> tuple[dict, int]:
    """Validate a stay and build the shared dates, guests, and USD rate payload."""
    if type(checkin) is not date or type(checkout) is not date:
        raise ValueError("checkin and checkout must be datetime.date objects")
    nights = (checkout - checkin).days
    if nights < 1:
        raise ValueError("checkout must be after checkin")
    return {
        "checkin": checkin.isoformat(), "checkout": checkout.isoformat(),
        "occupancies": _occupancies(adults, rooms),
        "currency": "USD", "guestNationality": "US", "timeout": 10,
    }, nights


def _money(value) -> Optional[Decimal]:
    """Read a finite nonnegative monetary amount without binary-float arithmetic."""
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = Decimal(str(value))
        return amount if amount.is_finite() and amount >= 0 else None
    except (InvalidOperation, ValueError):
        return None


def _usd_amount(value) -> Optional[Decimal]:
    """Select the USD amount from a rate's currency object or currency array."""
    entries = value if isinstance(value, list) else [value]
    for entry in entries:
        if isinstance(entry, dict) and entry.get("currency") == "USD":
            return _money(entry.get("amount"))
    return None


def _prices(total: Decimal, nights: int) -> dict:
    """Return total USD and average nightly USD, rounded to cents."""
    cent = Decimal("0.01")
    return {
        "total_price": float(total.quantize(cent, rounding=ROUND_HALF_UP)),
        "per_night": float((total / nights).quantize(cent, rounding=ROUND_HALF_UP)),
        "currency": "USD",
    }


def _source(body: dict) -> dict:
    """Label fetched prices with their UTC retrieval time and sandbox status."""
    sandbox = body.get("sandbox")
    if not isinstance(sandbox, bool):
        sandbox = bool(settings.LITEAPI_API_KEY and settings.LITEAPI_API_KEY.startswith("sand_"))
    return {"sandbox": sandbox, "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def get_city_location(city: str, state: Optional[str] = None) -> Optional[dict]:
    """Return a US city's name, place_id, latitude and longitude in degrees, or None."""
    if not isinstance(city, str) or not city.strip():
        raise ValueError("city must be a nonempty string")
    if state is not None and (not isinstance(state, str) or not state.strip()):
        raise ValueError("state must be a nonempty string when supplied")
    query = ", ".join(part for part in (city.strip(), state.strip() if state else None, "United States") if part)
    candidates = _rows(_request("GET", "/data/places", params={"textQuery": query, "type": "locality"}))
    # Cap disambiguation requests; the shared daily allowance still covers each.
    for candidate in candidates[:5]:
        place_id = candidate.get("placeId")
        if not place_id:
            continue
        if _text(candidate.get("displayName")).casefold() != city.split(",")[0].strip().casefold():
            continue
        data = _request("GET", f"/data/places/{quote(str(place_id), safe='')}").get("data")
        if not data:
            continue
        if not isinstance(data, dict):
            raise LiteAPIError("LiteAPI returned unexpected place details")
        if data.get("countryCode") != "US":
            continue
        if state:
            regions = [part for part in data.get("addressComponents", [])
                       if "administrative_area_level_1" in part.get("types", [])]
            if not any(state.strip().casefold() in {str(part.get("longText", "")).casefold(),
                                                   str(part.get("shortText", "")).casefold()} for part in regions):
                continue
        location = data.get("location") or {}
        try:
            lat, lon = _coordinates(location.get("latitude"), location.get("longitude"))
        except ValueError:
            raise LiteAPIError("LiteAPI returned invalid city coordinates") from None
        return {"name": _text(data.get("displayName")) or city.strip(), "place_id": str(place_id),
                "latitude": lat, "longitude": lon}
    return None


class AreaResult(TypedDict):
    status: Literal["found", "not_found", "too_far"]
    name: Optional[str]                 # LiteAPI's name for the place; None when not found
    latitude: Optional[float]
    longitude: Optional[float]
    km_from_center: Optional[float]     # straight line from the destination's center


def _in_state(address: str, state: Optional[str]) -> bool:
    """Whether a suggestion's address names the state, by code ("CA") or name ("California")."""
    if not state:
        return False
    from services.location_service import STATES  # local import: hotel_service stays light to load
    name = STATES.get(state.upper())
    return bool(re.search(rf"\b{re.escape(state.upper())}\b", address)
                or (name and re.search(rf"\b{re.escape(name)}\b", address, re.IGNORECASE)))


def find_area(text: str, latitude: float, longitude: float, state: Optional[str] = None) -> AreaResult:
    """Find a named place (landmark, campus, neighborhood) near a destination: its name and coordinates.

    text should be the full name with city and state ("Las Vegas Strip, Las Vegas, NV"):
    short text like "the strip" can put a South Carolina distillery first. One
    /data/places call lists suggestions; code keeps US addresses, tries the destination's
    state first and pieces of places (AREA_PART_TYPES) last, else keeps LiteAPI's order.
    Then up to AREA_DETAILS_TRIES details calls fetch coordinates, and the first place within
    AREA_MAX_KM of (latitude, longitude) is "found". "too_far" carries the closest
    place tried. Raises LiteAPIError when a call fails (including HTTP 429).
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text must be a nonempty string")
    center_lat, center_lon = _coordinates(latitude, longitude)
    missing: AreaResult = {"status": "not_found", "name": None, "latitude": None, "longitude": None,
                           "km_from_center": None}
    rows = _rows(_request("GET", "/data/places", params={"textQuery": text.strip()}))
    usable = [(index, row) for index, row in enumerate(rows)
              if row.get("placeId") and _text(row.get("formattedAddress")).endswith("USA")]
    usable.sort(key=lambda item: (not _in_state(_text(item[1].get("formattedAddress")), state),
                                  bool(AREA_PART_TYPES.intersection(item[1].get("types") or [])),
                                  item[0]))
    closest: Optional[AreaResult] = None
    for _, row in usable[:AREA_DETAILS_TRIES]:
        data = _request("GET", f"/data/places/{quote(str(row['placeId']), safe='')}").get("data")
        if not isinstance(data, dict) or data.get("countryCode") != "US":
            continue
        location = data.get("location") or {}
        try:
            lat, lon = _coordinates(location.get("latitude"), location.get("longitude"))
        except ValueError:
            continue
        km = round(_distance_km(center_lat, center_lon, lat, lon), 1)
        place: AreaResult = {"status": "found" if km <= AREA_MAX_KM else "too_far",
                             "name": _text(data.get("displayName")) or _text(row.get("displayName")) or None,
                             "latitude": lat, "longitude": lon, "km_from_center": km}
        if place["status"] == "found":
            return place
        if closest is None or km < closest["km_from_center"]:
            closest = place
    return closest or missing


def search_hotels_near(
    latitude: float, longitude: float, radius_m: int = DEFAULT_RADIUS_KM * METERS_PER_KM,
    min_rating: Optional[float] = None, facility_ids: Optional[list[int]] = None,
    limit: int = HOTEL_LIST_LIMIT,
) -> list[dict]:
    """Return up to limit US hotel candidates inside radius_m, sorted by distance in km.

    The provider limits the candidate set before local sorting. Results are not
    guaranteed to be the globally nearest hotels when that candidate cap is hit.
    Guest min_rating uses the hotel-data endpoint's 0–10 scale, not star ratings.
    """
    lat, lon = _coordinates(latitude, longitude)
    _positive_int(radius_m, "radius_m")
    _positive_int(limit, "limit", LITEAPI_MAX_LIST_LIMIT)
    params = {"countryCode": "US", "latitude": lat, "longitude": lon,
              "radius": max(radius_m, LITEAPI_MIN_SEARCH_RADIUS_M), "limit": limit}
    if min_rating is not None:
        rating = _number(min_rating)
        if rating is None or not 0 <= rating <= 10:
            raise ValueError("min_rating must be between 0 and 10")
        params["minRating"] = rating
    if facility_ids:
        for facility_id in facility_ids:
            _positive_int(facility_id, "facility_id")
        params.update(facilityIds=",".join(map(str, facility_ids)), strictFacilitiesFiltering="true")
    hotels = []
    for hotel in _rows(_request("GET", "/data/hotels", params=params)):
        if not hotel.get("id"):
            continue
        try:
            hotel_lat, hotel_lon = _coordinates(hotel.get("latitude"), hotel.get("longitude"))
        except ValueError:
            continue  # A missing location cannot satisfy a geographic filter.
        distance = _distance_km(lat, lon, hotel_lat, hotel_lon)
        # LiteAPI's minimum is 1000 m; retain the user's smaller radius locally.
        if distance * METERS_PER_KM > radius_m:
            continue
        hotels.append({"hotel_id": hotel["id"], "name": hotel.get("name"),
                       "address": hotel.get("address"), "stars": hotel.get("stars"),
                       "rating": hotel.get("rating"), "review_count": hotel.get("reviewCount"),
                       "distance_km": distance, "photo": hotel.get("main_photo"),
                       "latitude": hotel_lat, "longitude": hotel_lon,
                       "facility_ids": [fid for fid in hotel.get("facilityIds") or [] if isinstance(fid, int)]})
    hotels.sort(key=lambda hotel: hotel["distance_km"])
    return [{**hotel, "distance_km": round(hotel["distance_km"], 3)} for hotel in hotels[:limit]]


DESCRIPTION_MAX_CHARS = 1500
ROOM_DESCRIPTION_MAX_CHARS = 300
DETAIL_IMAGES = 6
DETAIL_ROOMS = 6
ROOM_AMENITIES_SHOWN = 8


def _plain(value, limit: int) -> Optional[str]:
    """Plain text, whitespace tidied, cut at a word near limit; None when empty. Any HTML
    tags left in a field are dropped (LiteAPI's normalizedDescription has none)."""
    if not isinstance(value, str):
        return None
    text = re.sub(r"<[^>]+>", " ", value)
    text = re.sub(r"[ \t]+", " ", re.sub(r"\s*\n\s*", "\n", text)).strip()
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(",.;:") + "…"
    return text or None


def _room(room: dict) -> Optional[dict]:
    """One room type from LiteAPI's details: name, size, sleeps, beds, amenities, a photo."""
    name = room.get("roomName") if isinstance(room.get("roomName"), str) else None
    if not name:
        return None
    size, unit = _number(room.get("roomSizeSquare")), room.get("roomSizeUnit")
    beds = [f"{bed.get('quantity') or 1} {bed['bedType']}" + (f" ({bed['bedSize']})" if bed.get("bedSize") else "")
            for bed in room.get("bedTypes") or [] if isinstance(bed, dict) and bed.get("bedType")]
    photo = next((p.get("url") for p in room.get("photos") or [] if isinstance(p, dict) and p.get("url")), None)
    return {"name": name.strip(),
            "description": _plain(room.get("normalizedDescription") or room.get("description"), ROOM_DESCRIPTION_MAX_CHARS),
            "size": f"{size:g} {unit}" if size and isinstance(unit, str) else None,
            "sleeps": room.get("maxOccupancy") if isinstance(room.get("maxOccupancy"), int) else None,
            "beds": beds,
            "amenities": [a["name"] for a in room.get("roomAmenities") or []
                          if isinstance(a, dict) and isinstance(a.get("name"), str)][:ROOM_AMENITIES_SHOWN],
            "photo": photo}


def get_hotel_details(hotel_id: str) -> dict:
    """Return compact hotel details, amenity names, times and policies; {} if absent.

    Also the description (plain text), up to DETAIL_IMAGES photo URLs (the default one
    first: the card's key photo, kept so it can be opened full size) and up to
    DETAIL_ROOMS room types, for the hotel card's details."""
    hotel_id = _hotel_id(hotel_id)
    data = _request("GET", "/data/hotel", params={"hotelId": hotel_id}).get("data")
    if not data:
        return {}
    if not isinstance(data, dict):
        raise LiteAPIError("LiteAPI returned unexpected hotel details")
    amenities = [name for name in (data.get("hotelFacilities") or []) if isinstance(name, str)]
    amenities.extend(facility["name"] for facility in (data.get("facilities") or []) if facility.get("name"))
    policies = data.get("policies") or []
    pet_policies = [policy.get("pets_allowed") for policy in policies if policy.get("pets_allowed")]
    parking_policies = [policy.get("description") for policy in policies
                        if "parking" in str(policy.get("policy_type", "")).casefold()
                        or "parking" in str(policy.get("name", "")).casefold()]
    times = data.get("checkinCheckoutTimes") or {}
    return {
        "hotel_id": hotel_id, "name": data.get("name"), "stars": data.get("starRating"),
        "rating": data.get("rating"), "amenities": list(dict.fromkeys(amenities)),
        "check_in": times.get("checkin_start") or times.get("checkin"), "check_out": times.get("checkout"),
        "check_in_end": times.get("checkin_end") or None,
        "parking": data.get("parking"), "parking_policy": " ".join(filter(None, parking_policies)) or None,
        "pets_allowed": data.get("petsAllowed"), "pet_policy": " ".join(pet_policies) or None,
        "photo": data.get("main_photo"),
        "description": _plain(data.get("normalizedDescription") or data.get("hotelDescription"), DESCRIPTION_MAX_CHARS),
        "important_information": _plain(data.get("hotelImportantInformation"), DESCRIPTION_MAX_CHARS),
        "images": list(dict.fromkeys(image["url"] for image in sorted(
            (i for i in data.get("hotelImages") or [] if isinstance(i, dict) and isinstance(i.get("url"), str)),
            key=lambda i: (not i.get("defaultImage"), i.get("order") if isinstance(i.get("order"), int) else 999))))[:DETAIL_IMAGES],
        "rooms": [room for room in (_room(r) for r in data.get("rooms") or [] if isinstance(r, dict)) if room][:DETAIL_ROOMS],
        "address": data.get("address") if isinstance(data.get("address"), str) else None,
    }


def find_facility_ids(names: list[str]) -> list[int]:
    """Return facility IDs for exact names/common aliases, ignoring case/punctuation.

    Unknown names have no match. Choose one canonical facility per requested
    name; matching every substring would incorrectly require e.g. a pool bar.
    """
    if any(not isinstance(name, str) or not name.strip() for name in names):
        raise ValueError("facility names must be nonempty strings")
    if not names:
        return []
    # Ignore punctuation so 'WiFi' also matches the provider's 'Wi-Fi'.
    normalize = lambda text: re.sub(r"[^\w]", "", text.casefold())
    aliases = {"wifi": ["wifiavailable", "freewifi"], "pool": ["swimmingpool"],
               "gym": ["fitnesscenter", "fitnessfacilities"]}
    facilities = {}
    for facility in _rows(_request("GET", "/data/facilities")):
        label = normalize(str(facility.get("facility", facility.get("name", ""))))
        identifier = facility.get("facility_id", facility.get("facilityId"))
        try:
            identifier = int(identifier)
        except (TypeError, ValueError):
            continue
        if identifier > 0:
            facilities.setdefault(label, identifier)
    result = []
    for name in names:
        term = normalize(name)
        for label in [term, *aliases.get(term, [])]:
            identifier = facilities.get(label)
            if identifier is not None:
                if identifier not in result:
                    result.append(identifier)
                break
    return result


def amenity_match(hotel: dict, tags: list[str]) -> tuple[list[str], list[str]]:
    """Split amenity tags into (matched, missing) for a hotel from search_hotels_near.

    A tag matches when the hotel's facility_ids include any of its AMENITY_FACILITIES IDs.
    LiteAPI's facility lists are incomplete, so "missing" means "not listed", not "absent".
    """
    unknown = [tag for tag in tags if tag not in AMENITY_FACILITIES]
    if unknown:
        raise ValueError(f"no facility IDs for amenity tags {unknown}")
    have = set(hotel.get("facility_ids") or [])
    matched = [tag for tag in tags if have.intersection(AMENITY_FACILITIES[tag])]
    return matched, [tag for tag in tags if tag not in matched]


_facility_names: dict[int, str] = {}


def facility_names() -> dict[int, str]:
    """LiteAPI's facility names by ID ({107: "Free WiFi", ...}), so a hotel's facility_ids can
    be read as words. One /data/facilities call per process; the list rarely changes.

    Raises LiteAPIError when the call fails (a failure isn't cached, so the next call retries).
    """
    if not _facility_names:
        names = {}
        for row in _rows(_request("GET", "/data/facilities")):
            try:
                identifier = int(row.get("facility_id", row.get("facilityId")))
            except (TypeError, ValueError):
                continue
            name = row.get("facility", row.get("name"))
            if identifier > 0 and isinstance(name, str) and name.strip():
                names[identifier] = name.strip()
        _facility_names.update(names)
    return dict(_facility_names)


def get_cheapest_rates(
    hotel_ids: list[str], checkin: date, checkout: date, adults: int, rooms: int = 1,
) -> list[dict]:
    """Return minimum whole-stay/all-room USD totals and average nightly prices, cheapest first."""
    payload, nights = _stay_payload(checkin, checkout, adults, rooms)
    if not hotel_ids:
        return []
    ids = list(dict.fromkeys(_hotel_id(identifier) for identifier in hotel_ids))
    body = _request("POST", "/hotels/min-rates", json={**payload, "hotelIds": ids}, timeout=20.0)
    metadata = _source(body)
    rates = {}
    for row in _rows(body):
        identifier, total = row.get("hotelId"), _money(row.get("price"))
        if identifier not in ids or total is None:
            continue
        # Sandbox verified: price is the requested stay total, not a nightly rate.
        rate = {"hotel_id": identifier, **_prices(total, nights), **metadata}
        if identifier not in rates or rate["total_price"] < rates[identifier]["total_price"]:
            rates[identifier] = rate
    return sorted(rates.values(), key=lambda rate: rate["total_price"])


def get_room_offers(
    hotel_id: str, checkin: date, checkout: date, adults: int, rooms: int = 1,
) -> list[dict]:
    """Return available room offers sorted by whole-stay/all-room USD total.

    A multi-room offer stays grouped. refundable is True only when every room is
    RFN, False if any is NRFN, and None when the provider leaves it unspecified.
    Refundable offers can still carry cancellation deadlines and penalties.
    """
    hotel_id = _hotel_id(hotel_id)
    payload, nights = _stay_payload(checkin, checkout, adults, rooms)
    body = _request("POST", "/hotels/rates", json={**payload, "hotelIds": [hotel_id]}, timeout=20.0)
    metadata, offers = _source(body), []
    for hotel in _rows(body):
        if hotel.get("hotelId") != hotel_id:
            continue
        for offer in hotel.get("roomTypes") or []:
            rates = offer.get("rates") or []
            # Each occupancy must be covered; never quote one room as a whole
            # multi-room stay. Repeated occupancy numbers are invalid here.
            occupancies = [rate.get("occupancyNumber", 1) for rate in rates]
            if sorted(occupancies) != list(range(1, rooms + 1)):
                continue
            total = _usd_amount(offer.get("offerRetailRate"))
            if total is None:
                amounts = [_usd_amount((rate.get("retailRate") or {}).get("total")) for rate in rates]
                if any(amount is None for amount in amounts):
                    continue
                total = sum(amounts, Decimal(0))
            # retailRate.total is a room's stay total; offerRetailRate is the
            # combined total for every requested room (verified in the sandbox).
            tags = [(rate.get("cancellationPolicies") or {}).get("refundableTag") for rate in rates]
            refundable = False if "NRFN" in tags else True if all(tag == "RFN" for tag in tags) else None
            room_names = list(dict.fromkeys(rate.get("name") for rate in rates if rate.get("name")))
            board_names = list(dict.fromkeys(rate.get("boardName") or rate.get("boardType") for rate in rates
                                           if rate.get("boardName") or rate.get("boardType")))
            offers.append({"hotel_id": hotel_id, "room_name": " / ".join(room_names),
                           "board_type": " / ".join(board_names), "refundable": refundable,
                           **_prices(total, nights), **metadata})
    return sorted(offers, key=lambda offer: offer["total_price"])


def get_review_summary(hotel_id: str, limit: int = 20) -> dict:
    """Summarize at most limit reviews: sampled average, headlines and repeated pros/cons.

    Counts describe the fetched sample; total_reviews is the provider's total.
    Common pros/cons count repeated text, without inventing semantic themes.
    """
    hotel_id = _hotel_id(hotel_id)
    _positive_int(limit, "limit", 5000)
    body = _request("GET", "/data/reviews", params={"hotelId": hotel_id, "limit": limit})
    reviews = _rows(body)[:limit]
    scores = [score for review in reviews if (score := _number(review.get("averageScore"))) is not None]
    headlines = list(dict.fromkeys(review["headline"].strip() for review in reviews if review.get("headline")))[:5]

    def common(field: str) -> list[dict]:
        """Return five most common nonempty phrases, preserving their frequency."""
        counts = Counter(" ".join(review[field].split()).casefold() for review in reviews
                         if isinstance(review.get(field), str) and review[field].strip())
        return [{"text": text, "count": count} for text, count in counts.most_common(5)]

    return {"hotel_id": hotel_id, "average_score": round(sum(scores) / len(scores), 2) if scores else None,
            "review_count": len(reviews), "total_reviews": body.get("total", len(reviews)),
            "headlines": headlines, "pros": common("pros"), "cons": common("cons")}


class HotelSearchResult(TypedDict):
    """What search_hotels_with_prices found, so callers can tell "over budget" from "nothing nearby"."""
    hotels: list[dict]        # quoted within max_total, cheapest first
    priced: int               # hotels that came back with a quote, in or over budget
    cheapest: Optional[dict]  # the cheapest quoted hotel even if over budget; None if nothing was quoted
    cheapest_few: list[dict]  # the CHEAPEST_KEPT cheapest quoted hotels, in budget or not, cheapest first
    radius_km: Optional[float]  # the widest radius listed; None if no list call was made
    unmet_hard: list[str]     # hard amenities no listed hotel had all of; [] when some hotel did


def hard_amenities(amenities: list[str], mode: Optional[str] = None) -> list[str]:
    """The requested amenities that remove hotels instead of ranking them (see HARD_AMENITIES)."""
    hard = HARD_AMENITIES + (HARD_AMENITIES_WHEN_DRIVING if mode == "drive" else ())
    return [tag for tag in amenities if tag in hard]


def search_hotels_with_prices(
    city: Union[str, "Place", dict], checkin: date, checkout: date, adults: int, rooms: int = 1,
    radius_m: Optional[int] = None, max_total: Optional[float] = None,
    *, mode: Optional[Literal["fly", "drive"]] = None, amenities: Optional[list[str]] = None,
    near_area: bool = False, on_progress: Optional[Callable[[dict], None]] = None,
) -> HotelSearchResult:
    """Price the best-matching, closest US hotels first until enough fit max_total; see HotelSearchResult.

    city is the trip's resolved place (TripConstraints.destination_place, as a Place or
    the dict saved in the graph state): its coordinates are searched directly, so the hotels are around the same city that
    fare trends and flights use, with no extra LiteAPI calls. A city name still
    works for testing by hand; it is looked up with get_city_location (1-6 calls).

    amenities are AMENITY_TAGS words. Hard ones (hard_amenities) remove hotels that don't
    list them; the rest rank hotels, so ones listing more of them are priced first. Each
    priced hotel gets matched_amenities and missing_amenities ("missing" = not listed).

    Each radius makes one list call (up to SEARCH_LIST_LIMIT hotels), sorted by distance.
    Its unquoted hotels are priced in that ranked order (most soft amenities, then
    closest), PRICE_CANDIDATE_LIMIT per rates request, until MIN_AFFORDABLE_HOTELS fit. Only when a radius runs out of hotels does the search
    list the next one (mode's RADIUS_STEPS_KM, or AREA_RADIUS_STEPS_KM when near_area: city
    is then a named place from find_area, as {"latitude", "longitude"}). An explicit
    radius_m means one radius; omitting both uses DEFAULT_RADIUS_KM. At most MAX_RATE_REQUESTS rates requests in all,
    and RATE_REQUESTS_PER_RADIUS per radius while wider ones remain. Only hotels the picks can use
    (unrated or rated COUNT_RATING_FLOOR+) count toward MIN_AFFORDABLE_HOTELS.
    max_total applies to the entire stay and every room, not per person/night.

    on_progress, if given, is called as each radius starts ({"radius_km", "status":
    "searching"}) and ends ({"radius_km", "status": "done", "listed", "priced", "fit"},
    priced and fit counted over the whole search so far), for the live map's rings.
    """
    _stay_payload(checkin, checkout, adults, rooms)
    if mode is not None and mode not in RADIUS_STEPS_KM:
        raise ValueError("mode must be 'fly' or 'drive'")
    if radius_m is not None:
        radii = (_positive_int(radius_m, "radius_m"),)
    else:
        steps_km = (AREA_RADIUS_STEPS_KM if near_area else (DEFAULT_RADIUS_KM,) if mode is None
                    else RADIUS_STEPS_KM[mode])
        radii = tuple(km * METERS_PER_KM for km in steps_km)
    budget = _money(max_total) if max_total is not None else None
    if max_total is not None and budget is None:
        raise ValueError("max_total must be a finite nonnegative USD amount")
    amenities = list(dict.fromkeys(amenities or []))
    unknown = [tag for tag in amenities if tag not in AMENITY_FACILITIES]
    if unknown:
        raise ValueError(f"no facility IDs for amenity tags {unknown}")
    hard = hard_amenities(amenities, mode)
    result: HotelSearchResult = {"hotels": [], "priced": 0, "cheapest": None, "cheapest_few": [], "radius_km": None,
                                 "unmet_hard": []}
    if isinstance(city, str):
        location = get_city_location(city)
        if location is None:
            return result
        latitude, longitude = location["latitude"], location["longitude"]
    elif isinstance(city, dict):  # a place as saved in the graph state
        latitude, longitude = city.get("latitude"), city.get("longitude")
    else:  # a Place; search_hotels_near rejects anything without valid coordinates
        latitude, longitude = getattr(city, "latitude", None), getattr(city, "longitude", None)

    quoted = {}  # hotel_id -> listing + rate
    considered = set()  # hotels already sent for quotes; wider circles list them again
    rate_requests = 0
    found_hard = False  # some listed hotel had every hard amenity

    def affordable() -> list[dict]:
        return [hotel for hotel in quoted.values()
                if budget is None or Decimal(str(hotel["total_price"])) <= budget]

    def pickable() -> int:
        """Affordable hotels the picks can use: unrated, too few reviews, or rated well enough."""
        return sum(1 for hotel in affordable()
                   if not isinstance(hotel.get("rating"), (int, float)) or (hotel.get("review_count") or 0) < COUNT_MIN_REVIEWS
                   or hotel["rating"] >= COUNT_RATING_FLOOR)

    for index, search_radius in enumerate(radii):
        if pickable() >= MIN_AFFORDABLE_HOTELS or rate_requests >= MAX_RATE_REQUESTS:
            break
        # Leave rates requests for the wider radii still to come
        radius_cap = rate_requests + (RATE_REQUESTS_PER_RADIUS if index < len(radii) - 1 else MAX_RATE_REQUESTS)
        radius_km = search_radius / METERS_PER_KM
        if on_progress:
            on_progress({"radius_km": radius_km, "status": "searching"})
        nearby = search_hotels_near(latitude, longitude, radius_m=search_radius, limit=SEARCH_LIST_LIMIT)
        result["radius_km"] = radius_km
        waiting = []
        for hotel in nearby:
            matched, missing = amenity_match(hotel, amenities)
            if any(tag in missing for tag in hard):
                continue
            found_hard = True
            if hotel["hotel_id"] not in considered:
                waiting.append({**hotel, "matched_amenities": matched, "missing_amenities": missing})
        # Most matched amenities first; nearby is in distance order and the sort is stable,
        # so hotels with the same matches stay closest first.
        waiting.sort(key=lambda hotel: -len(hotel["matched_amenities"]))
        while (waiting and pickable() < MIN_AFFORDABLE_HOTELS
               and rate_requests < min(MAX_RATE_REQUESTS, radius_cap)):
            batch = {hotel["hotel_id"]: hotel for hotel in waiting[:PRICE_CANDIDATE_LIMIT]}
            waiting = waiting[PRICE_CANDIDATE_LIMIT:]
            considered.update(batch)
            rate_requests += 1
            for rate in get_cheapest_rates(list(batch), checkin, checkout, adults, rooms):
                if rate["hotel_id"] in batch:
                    quoted[rate["hotel_id"]] = {**batch[rate["hotel_id"]], **rate}
        if on_progress:
            on_progress({"radius_km": radius_km, "status": "done", "listed": len(nearby),
                         "priced": len(quoted), "fit": len(affordable())})

    by_price = sorted(quoted.values(), key=lambda hotel: hotel["total_price"])
    result.update(hotels=sorted(affordable(), key=lambda hotel: hotel["total_price"]), priced=len(by_price),
                  cheapest=by_price[0] if by_price else None, cheapest_few=by_price[:CHEAPEST_KEPT],
                  unmet_hard=hard if hard and result["radius_km"] is not None and not found_hard else [])
    return result
