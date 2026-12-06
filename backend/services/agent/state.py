from datetime import date, timedelta
from typing import Annotated, Literal, Optional, TypedDict, NotRequired
from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field, model_validator, field_validator, ConfigDict

# How long a round trip can be, whether the user gives nights or a return date
TRIP_NIGHTS_MIN, TRIP_NIGHTS_MAX = 1, 30

# Provides amenity tags; list subject to change
AMENITY_TAGS = [
    "wifi", "air conditioning", "24-hour front desk", "laundry",
    "parking", "airport shuttle", "ev charging", "breakfast",
    "restaurant", "bar", "pool", "gym", "hot tub", "spa", "pet friendly",
    "accessible", "non-smoking", "family rooms", "luggage storage",
]


class Place(BaseModel):
    """One exact US place that a typed city resolved to (services/location_service.py).

    Intake resolves origin and destination once and saves the Place, so hotels, fare
    trends and flights all use the same city instead of each interpreting the name.
    """
    model_config = ConfigDict(extra="forbid")
    id: str                    # our id, e.g. "us-sc-greenville"
    city: str                  # "Greenville"
    state: str                 # "SC"
    latitude: float
    longitude: float
    airports: list[str]        # nearby airports with scheduled flights, closest first: ["GSP"]
    dot_market_id: Optional[int] = None   # DOT Table 6 market of the closest airport that has one
    flight_airports: Optional[list[str]] = None  # Nearby airports with a DOT market, closest first.


class TripConstraints(BaseModel):
    model_config = ConfigDict(extra="forbid")
    origin: Optional[str] = None               # what the user typed
    destination: Optional[str] = None
    # What the text resolved to. Only code fills these (never the AI), and a changed
    # origin/destination text clears its place so old airports never stick to a new city.
    origin_place: Optional[Place] = None
    destination_place: Optional[Place] = None
    mode: Optional[Literal["fly", "drive"]] = None
    trip_type: Optional[Literal["one_way", "round_trip"]] = None
    depart_date: Optional[date] = None
    # A departure window: the user can leave on ANY day from flexible_start to
    # flexible_end ("sometime in March" -> Mar 1 to Mar 31). It only describes the
    # departure; a stated return_date can still fix when the trip ends.
    flexible_start: Optional[date] = None
    flexible_end: Optional[date] = None
    budget: Optional[float] = Field(None, gt=0)   
    travelers: Optional[int] = Field(None, ge=1, le=9)
    # Round trips: after an exact departure date normalize_dates derives one of these
    # from the other (nights only when the stay is 1 to 30, the range the nights card
    # can express). A departure window can retain a stated return_date, trip_nights,
    # or both; no exact departure is inferred here.
    return_date: Optional[date] = None
    trip_nights: Optional[int] = Field(None, ge=TRIP_NIGHTS_MIN, le=TRIP_NIGHTS_MAX)
    max_connections: Optional[int] = Field(None, ge=0, le=2)
    activities: Optional[list[str]] = None
    hotel_preferences: Optional[str] = None
    hotel_amenities: Optional[list[str]] = None
    # A specific place to stay near, written out in full by the AI ("Santa Monica Pier,
    # Santa Monica, CA"). hotel_search looks it up and centers the hotel search there.
    hotel_area: Optional[str] = None

    @field_validator("hotel_amenities", mode="before")
    @classmethod
    def normalize_amenities(cls, value) -> Optional[list[str]]:
        if value is None:
            return None
        if isinstance(value, str):
            value = [value]  # the AI sometimes returns one tag as a plain string
        if not isinstance(value, list):
            raise ValueError("hotel_amenities must be a list")
        tags = (item.strip().lower() for item in value if isinstance(item, str))
        return list(dict.fromkeys(tag for tag in tags if tag in AMENITY_TAGS)) or None

    @field_validator("hotel_area", mode="before")
    @classmethod
    def optional_text(cls, value):
        # Blank text means "no area", never an error: the search just uses the city center.
        if isinstance(value, str):
            value = value.strip() or None
        return value

    @field_validator("origin", "destination", "hotel_preferences")
    @classmethod
    def nonempty_text(cls, value):
        if value is not None:
            value = value.strip()
            if not value:
                raise ValueError("Text must not be empty")
        return value


    @model_validator(mode="after")
    def normalize_dates(self):
        """Check the dates, then derive return_date and trip_nights from each other.

        The date math lives here, in code: the AI only extracts what the user said
        ("4 nights" -> trip_nights: 4) and never computes a return date itself. This
        runs on every validation, including when saved trip details are loaded.
        A departure window does not erase an explicitly stated return date.
        """
        today = date.today()
        if self.flexible_start and self.flexible_start < today:
            raise ValueError("flexible_start is in the past")
        if self.flexible_end and self.flexible_end < today:
            raise ValueError("flexible_end is in the past")
        if self.depart_date and self.depart_date < today:
            raise ValueError("depart_date is in the past")
        if self.return_date and self.return_date < today:
            raise ValueError("return_date is in the past")
        if self.flexible_start and self.flexible_end and self.flexible_end < self.flexible_start:
            raise ValueError("flexible window is backwards")
        if self.depart_date and self.return_date:
            if self.return_date < self.depart_date:
                raise ValueError("return_date before depart_date")
            # Exact departure + return date: return_date wins and trip_nights follows from
            # it. A same-day return or a stay over 30 nights is still a valid return date
            # (as before this field existed); it just has no trip_nights.
            nights = (self.return_date - self.depart_date).days
            self.trip_nights = nights if TRIP_NIGHTS_MIN <= nights <= TRIP_NIGHTS_MAX else None
        elif self.depart_date and self.trip_nights:
            # Exact departure + nights: the return date is departure + nights
            self.return_date = self.depart_date + timedelta(days=self.trip_nights)
        elif self.flexible_start and self.flexible_end and self.return_date:
            # A fixed return may fall inside the departure window, but cannot be
            # before every possible departure. Keep the user's original bounds.
            if self.return_date < self.flexible_start:
                raise ValueError("return_date before the start of the departure window")
            if self.trip_nights is not None:
                # Return minus nights implies one departure. Check that it fits
                # the window without replacing the user's flexible date fields.
                implied_departure = self.return_date - timedelta(days=self.trip_nights)
                if not self.flexible_start <= implied_departure <= self.flexible_end:
                    raise ValueError("return_date and trip_nights require a departure outside the window")
        return self

# Travelers isn't asked: it's 1 unless the user says otherwise (extract sets it)
REQUIRED = ["origin", "destination", "mode", "trip_type", "budget"]
DEFAULT_TRAVELERS = 1
OPTIONAL = ["max_connections", "activities", "hotel_preferences"]
# The place field that belongs to each city text field
PLACE_FIELDS = {"origin": "origin_place", "destination": "destination_place"}

def compute_missing(c: TripConstraints) -> list[str]:
    missing = []
    drive = c.mode == "drive"
    for f in REQUIRED:
        if f == "trip_type" and drive:
            # A drive has no fares that depend on it; its stay length is asked below
            continue
        if getattr(c, f) is None:
            missing.append(f)
        elif f in PLACE_FIELDS and getattr(c, PLACE_FIELDS[f]) is None:
            # The city is typed but not resolved yet (several matches): ask right after it
            missing.append(PLACE_FIELDS[f])
    # A drive needs one departure day: its hotels are booked from that day (a window would
    # only search the window's first day), so a window is asked again as an exact date
    has_dates = c.depart_date or (not drive and c.flexible_start and c.flexible_end)
    if not has_dates:
        missing.append("depart_date")
    if drive:
        # Hotels are all a drive plans, so it needs a stay length: nights (a number box),
        # unless a return date was already given. Asked even for an exact departure, where a
        # flight would ask for the return date: a drive's return needs no flight dates.
        if c.return_date is None and c.trip_nights is None:
            missing.append("trip_nights")
    elif c.trip_type == "round_trip" and c.return_date is None and c.trip_nights is None:
        # A return date or nights the user already gave needs no follow-up. Otherwise an
        # exact departure asks for the return date; a window (or no departure yet) asks
        # for nights, so the departure stays flexible and later steps know the stay length
        missing.append("return_date" if c.depart_date else "trip_nights")
    return missing

# --- Planning node results ---------------------------------------------------------
#
# After intake, three nodes each write ONE key of TripState and never change
# constraints or another node's key:
#     flight_trends (fly only) -> flight_trends: FlightTrends
#     flight_search (fly only) -> flight_offers: FlightOffers
#     hotel_search             -> hotel_options: HotelOptions
#
# Shared rules:
# - Every result has "status": "ok", "skipped" (the node doesn't apply to this trip)
#   or "empty" (it ran and found nothing), and a "reason" when it isn't "ok". The
#   other keys are always present when "ok"; they may be missing otherwise.
# - A node must still work when the node before it has no result (missing,
#   "skipped" or "empty"):
#     flights without trends: search each place's own airport on the trip's dates
#     hotels without flights: the full budget, and dates from the trip itself
# - Prices come only from data (DOT Table 6, Duffel, LiteAPI), never from the AI.
#   Live results carry "fetched_at" (UTC, ISO 8601).
# - Dates are ISO strings ("2027-03-10") and money is USD rounded to cents, so state
#   stays JSON-friendly like constraints.
# - Candidate dates (flight_trends): an exact departure has one candidate,
#   (depart_date, return_date). A window with nights alone has up to 3 departures
#   inside the window (in its cheapest quarter, spread out), returning depart_date +
#   trip_nights. With a fixed return alone, candidates use that return and departures
#   inside the window before it. With return and nights, only return_date -
#   trip_nights fits.
#   One-way trips have return_date None.

ResultStatus = Literal["ok", "skipped", "empty"]


def empty_result(status: ResultStatus, reason: str) -> dict:
    """A node result with nothing found yet: {"status": ..., "reason": ...}."""
    return {"status": status, "reason": reason}


def flight_skip_reason(c: "TripConstraints") -> Optional[str]:
    """Why the flight nodes don't apply to this trip, or None if they do."""
    if c.mode != "fly":
        return "not a flying trip"
    if c.origin_place is None or c.destination_place is None:
        return "origin or destination not resolved to a place"
    return None


class RouteTrend(TypedDict):
    route: str                       # "Champaign/Urbana, IL → New York City, NY"
    avg_fare: Optional[float]        # average each-way fare over all years; None without data
    has_data: bool
    # The route's largest airline in Table 6's newest quarter ("DL") and its passenger share
    # (0-1); None without history. Also on RouteOption. Flight search notes it when missing.
    largest_carrier: Optional[str]
    largest_share: Optional[float]
    # True when the route has fares but not in at least 4 of the newest 8 quarters with one
    # in the trip's quarter (the same freshness rule alternatives need), so avg_fare may be
    # an all-year or old average. Only on the home route.
    limited_history: NotRequired[bool]


class RouteOption(TypedDict):
    route: str
    side: Literal["departure", "arrival"]   # which end of the trip uses the other airport
    airports: list[str]              # that market's airports, main (busiest) first: ["ORD", "MDW"]
    distance_km: float               # from the place's center to the closest of them
    avg_fare: Optional[float]
    savings_each_way: Optional[float]   # vs the home route; None if either has no data
    # True: the alternative (>= 20% cheaper), suggested; its seasons pick the candidate
    # dates. Every option is charted (ChartSeries.kind). False: a near miss
    # (within 150 km, 10-20% cheaper or >= $75 saved per trip) or the hub, only searched;
    # the reply mentions them when live prices beat the home airports.
    suggested: bool
    # "alternative" (suggested), "near_miss", or "hub": the busiest market within 250 km,
    # always searched whatever its average fare (avg_fare may be None). At most one of
    # each per side. Alternatives and near misses need fresh fare history
    # (fare_trends_service.has_fresh_history).
    kind: Literal["alternative", "near_miss", "hub"]
    largest_carrier: Optional[str]
    largest_share: Optional[float]


class ChartSeries(TypedDict):
    label: str                       # "From Chicago (ORD/MDW)"
    values: list[Optional[float]]    # Q1..Q4 averages over all years; None = no data
    home: bool                       # the route the user asked for
    # "home", or the option's kind: every airport weighed is charted (one line each) when
    # its route has any quarterly fare; only the alternative also picks candidate dates
    kind: Literal["home", "alternative", "near_miss", "hub"]


class FareChart(TypedDict):
    x: list[str]                     # ["Q1 (Jan-Mar)", "Q2 (Apr-Jun)", "Q3 (Jul-Sep)", "Q4 (Oct-Dec)"]
    series: list[ChartSeries]
    years: str                       # "2022–2026"
    note: str                        # what the numbers are and their source


class SearchAirports(TypedDict):
    # Home market's main airport, the place's own airport if different, then the
    # alternative's and the near miss's main airport
    origin: list[str]
    destination: list[str]


class DriveMinutes(TypedDict):
    # Approximate one-way drive from each place's center to each search airport, in minutes
    # (straight-line km x 1.3 at 100 km/h). Flight ranking adds them to flight time.
    origin: dict[str, int]           # {"ORD": 148, "CMI": 7}
    destination: dict[str, int]


class CandidateDates(TypedDict):
    depart_date: str
    return_date: Optional[str]       # None for one-way


class BudgetCheck(TypedDict):
    typical_trip_total: Optional[float]   # typical round-trip fares x travelers, from Table 6
    fits: Optional[bool]                  # None when there is no fare history


class FlightTrends(TypedDict):
    status: ResultStatus
    reason: NotRequired[str]
    home: NotRequired[RouteTrend]                 # always the route the user asked for
    options: NotRequired[list[RouteOption]]
    chart: NotRequired[FareChart]
    search_airports: NotRequired[SearchAirports]  # what flight_search should search
    drive_minutes: NotRequired[DriveMinutes]      # to each search airport
    candidate_dates: NotRequired[list[CandidateDates]]
    budget_check: NotRequired[BudgetCheck]


class FlightSlice(TypedDict):
    origin: str                      # airport codes: "ORD"
    destination: str
    depart_at: str                   # local time, ISO 8601
    arrive_at: str
    duration_min: int
    stops: int
    carriers: list[str]              # airline names or codes, in flight order
    # Each only when Duffel gave it (flight_service._slice_extras): where the traveler changes
    # planes ({"airport": "DFW", "city": "Dallas", "layover_min": 130}), [lon, lat] by
    # airport code, and each airline's symbol (tail logo) URL by name
    connections: NotRequired[list[dict]]
    airports: NotRequired[dict[str, list[float]]]
    logos: NotRequired[dict[str, str]]


class FlightMetrics(TypedDict):
    # Measured in code from the offer's segments, so the evaluator never does time math
    longest_layover_min: Optional[int]       # None for nonstop
    shortest_connection_min: Optional[int]   # under ~45 min domestic is risky
    overnight_layover: bool
    airport_change: bool                     # e.g. land at LGA, leave from JFK
    different_return_airport: bool           # round trip: out of BUR, back to LGB
    red_eye: bool                            # in the air between 1 and 4 am local time
    carry_on_included: Optional[bool]        # None when the fare rules don't say
    # Approximate driving to and from the airports for the whole trip (both ends, both ways),
    # from flight_trends.drive_minutes; None without it. Ranking compares flight + drive time.
    drive_min: NotRequired[Optional[int]]


class FlightOffer(TypedDict):
    offer_id: str                    # Duffel's id; the evaluator picks by id only
    total_amount: float              # all passengers
    per_person: float
    currency: str
    expires_at: str                  # Duffel offers expire (~30 min); never show after this
    from_alternative_airport: bool
    tags: list[str]                  # why it's shortlisted: "cheapest", "fastest", "best_balance",
                                     # "alternative_airport", "home_airport" (best home offer when alternatives exist)
    outbound: FlightSlice
    inbound: Optional[FlightSlice]   # None for one-way
    metrics: FlightMetrics


class FlightSearchLog(TypedDict):
    # One Duffel search, so "no flights on this route" is visible next to the shortlist
    origin: str
    destination: str
    depart_date: str
    return_date: Optional[str]       # None for one-way
    kind: Literal["home", "alternative", "near_miss", "hub"]   # which airports the route uses
    offers: int                      # usable offers it returned (0 when it failed)
    cheapest_total: Optional[float]
    error: Optional[str]             # the failure, without secrets; None when it worked


class CoverageNote(TypedDict):
    # A route's largest airline (DOT Table 6) missing from the Duffel results, usually
    # because Duffel doesn't sell it (Delta, Southwest). Links let the user check there;
    # the app never reads those sites.
    route: str                       # the market route: "Boston, MA (Metropolitan Area) → Detroit, MI"
    airports: str                    # the airports searched for it: "BOS → DTW"
    airline: str                     # "Delta Air Lines"
    airline_code: str                # "DL"
    market_share: float              # its share of the route's passengers, 0-1
    offers_found: int                # offers from other airlines on this route
    airline_url: Optional[str]       # the airline's homepage, when known
    google_flights_url: str          # a Google Flights search for the same airports and dates


class FlightOffers(TypedDict):
    status: ResultStatus
    reason: NotRequired[str]
    searches_made: NotRequired[int]          # guarded search attempts, including failed/blocked calls
    searches: NotRequired[list[FlightSearchLog]]   # one entry per attempt, in search order
    fetched_at: NotRequired[str]
    cheapest_total: NotRequired[Optional[float]]   # cheapest shortlisted total, for display
    # The offer the trip would book (best_balance, else the cheapest): hotel dates and
    # budget, the boarding pass and the map follow it. Set whenever status is "ok".
    recommended_offer_id: NotRequired[str]
    shortlist: NotRequired[list[FlightOffer]]      # up to 20, chosen in code; every searched
                                                   # airport pair keeps its cheapest offer
    # Duffel is searched with no stop limit. With max_connections set, the shortlist keeps
    # only offers within it; if there are none, the fewest stops found, and this is True.
    stops_relaxed: NotRequired[bool]
    coverage: NotRequired[list[CoverageNote]]     # largest airlines missing from the results
    airports: NotRequired[dict[str, list[float]]]  # {"ORD": [lon, lat]} for every shortlist airport (map)


class HotelPick(TypedDict):
    # Why it was picked: "cheapest" (1), "better_value" (1: a bit pricier, better rated),
    # "upscale" (up to 3: nicer hotels still within hotel_budget)
    # other: fills up to 3 when nothing beats the cheapest; more: up to 10 in all, after the
    # picks ("Show all"); over_budget: none fits the hotel budget, so the cheapest few anyway
    role: Literal["cheapest", "better_value", "upscale", "other", "more", "over_budget"]
    hotel_id: str
    name: Optional[str]
    total_price: float               # whole stay, all rooms
    per_night: float
    rating: Optional[float]          # guest rating, 0-10
    distance_km: float               # from the destination's center
    latitude: NotRequired[float]     # LiteAPI's position, for the frontend map
    longitude: NotRequired[float]
    address: NotRequired[str]        # street address, e.g. "701 E 11th St"
    photo: NotRequired[str]          # the hotel's key photo URL (LiteAPI main_photo), the card's thumbnail
    matched_amenities: NotRequired[list[str]]
    missing_amenities: NotRequired[list[str]]
    # Set only when the AI matched hotel_preferences: "good" or "partial", and a short why.
    # A hotel that doesn't fit (or wasn't judged) has neither key.
    preference_fit: NotRequired[Literal["good", "partial"]]
    preference_why: NotRequired[str]


class HotelArea(TypedDict):
    # The place the user wants to stay near (TripConstraints.hotel_area) and what came of it.
    # "used": the search was centered there and every pick's distance_km is from it.
    # Otherwise the search used the city center: "not_found", "too_far" (over AREA_MAX_KM
    # from the center), "lookup_failed" (LiteAPI error), or "over_budget" / "no_hotels"
    # (the area search found nothing that fits the budget / no hotel at all nearby).
    query: str
    status: Literal["used", "not_found", "too_far", "lookup_failed", "over_budget", "no_hotels"]
    name: Optional[str]                  # LiteAPI's name for the place, when found
    km_from_city_center: Optional[float]
    latitude: NotRequired[float]         # where LiteAPI put it (also when too far), for the map
    longitude: NotRequired[float]


class HotelOptions(TypedDict):
    status: ResultStatus
    reason: NotRequired[str]
    fetched_at: NotRequired[str]
    sandbox: NotRequired[bool]               # LiteAPI sandbox prices: real, but not bookable
    checkin: NotRequired[str]
    checkout: NotRequired[str]
    rooms: NotRequired[int]
    hotel_budget: NotRequired[float]         # trip budget minus the recommended flight, if any
    budget_set: NotRequired[bool]            # hotel_budget is the traveler's own (Search hotels)
    over_budget: NotRequired[bool]           # none fits: the picks are the cheapest few, over budget
    picks: NotRequired[list[HotelPick]]      # up to 5, cheapest first, all within hotel_budget
    radius_m: NotRequired[int]
    unknown_amenities: NotRequired[list[str]]
    unmet_hard: NotRequired[list[str]]
    rating_floor_applied: NotRequired[bool]  # hotels rated below the floor were left out
    preferences_used: NotRequired[bool]      # an AI call rated hotels against hotel_preferences
    preferences_error: NotRequired[str]      # why that call failed; the picks then ignore preferences
    area: NotRequired[HotelArea]             # only when the trip has a hotel_area


class TripState(TypedDict):
    model: NotRequired[str]
    pending_answers: NotRequired[list[dict]]   # answers waiting for extract
    optional_asked: NotRequired[bool]          # optional stack already shown
    field_error: NotRequired[Optional[str]]    # error text for the next card
    # Places offered on an open "Which Greenville?" card, as card options
    # ({"destination_place": [{"value": "us-sc-greenville", "label": "Greenville, SC",
    #   "latitude": 34.85, "longitude": -82.39}, ...]}).
    # Saved by extract so clarify builds the card without a database lookup.
    place_choices: NotRequired[dict[str, list[dict]]]
    # A place the AI thinks this trip would want to stay near ("Disney World"), offered as a
    # tag on the hotel card; None when nothing stands out. Asked for once, before that card.
    area_suggestion: NotRequired[Optional[str]]
    # Searching hotels for a finished plan without searching flights again (the chat's
    # "Search hotels"): the run starts at ask_hotels and goes from extract to hotel_search
    hotels_only: NotRequired[bool]
    # Search hotels / a hotel-only boarding-pass edit: answers given up front (nights, hotel
    # wishes), used by ask_hotels instead of pausing on its cards
    hotel_answers: NotRequired[Optional[dict]]
    # The traveler's own hotel budget, set on the Search hotels step; None: what's left of
    # the trip budget after the flight. Planning again starts over without it.
    hotel_budget_set: NotRequired[Optional[float]]
    # Shown on the next optional or hotel cards: why they're asked again (hotel wishes
    # without the nights to search them)
    cards_error: NotRequired[Optional[str]]
    messages: Annotated[list, add_messages]   
    constraints: dict                       
    missing: list[str]
    skipped: list[str]
    # Planning node results (see the shared rules above)
    flight_trends: NotRequired[FlightTrends]
    flight_offers: NotRequired[FlightOffers]
    hotel_options: NotRequired[HotelOptions]
    evaluation: NotRequired[dict]
