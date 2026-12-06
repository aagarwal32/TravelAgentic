"""Saved travel plans: what is stored for a finished plan, and what visitors are shown.

Every model here is an allowlist. A saved plan is built field by field from a finished run
(services/travel_plans.py), and the public routes (routes/plans.py) answer only with
PublicPlanSummary / PublicPlan, so nothing else from a run's state, the owner's account or
the chat can reach a visitor. None of these fields is text a traveler typed: places come from
our places table, flights from Duffel, hotels from LiteAPI, and the rest are numbers, dates
and fixed labels.
"""
import datetime as dt
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

DETAILS_VERSION = 1   # travel_plans.details layout; bump it when the stored shape changes

Status = Literal["ok", "skipped", "empty"]
FlightTag = Literal["cheapest", "fastest", "best_balance", "alternative_airport", "home_airport"]
AirportCode = Annotated[str, Field(pattern=r"^[A-Z0-9]{3}$")]
Carrier = Annotated[str, Field(min_length=1, max_length=80)]


class _Schema(BaseModel):
    # Stored details are read back through these models: keys a later version adds or drops
    # are ignored rather than passed through
    model_config = ConfigDict(extra="ignore", allow_inf_nan=False)


class PlanDates(_Schema):
    """The dates the trip was planned with, as given: an exact departure or a departure
    window, and a return date and/or nights when known. Nothing is filled in."""
    depart_date: Optional[dt.date] = None
    flexible_start: Optional[dt.date] = None
    flexible_end: Optional[dt.date] = None
    return_date: Optional[dt.date] = None
    nights: Optional[int] = Field(None, ge=1, le=30)


class FlightLeg(_Schema):
    origin: AirportCode
    destination: AirportCode
    depart_at: dt.datetime        # local time at the airport, as Duffel gives it
    arrive_at: dt.datetime
    duration_min: int = Field(ge=0)
    stops: int = Field(ge=0)
    carriers: list[Carrier] = Field(default_factory=list, max_length=10)   # airline names, in flight order


class FlightOption(_Schema):
    recommended: bool = False     # the flight the hotel dates and budget follow
    total_usd: float = Field(ge=0)   # all travelers
    per_person_usd: float = Field(ge=0)
    tags: list[FlightTag] = Field(default_factory=list)
    from_alternative_airport: bool = False
    outbound: FlightLeg
    inbound: Optional[FlightLeg] = None   # None for one-way
    red_eye: Optional[bool] = None
    overnight_layover: Optional[bool] = None
    airport_change: Optional[bool] = None
    carry_on_included: Optional[bool] = None


class PlanFlights(_Schema):
    status: Status
    prices_fetched_at: Optional[dt.datetime] = None   # prices are a snapshot from this time
    stops_relaxed: bool = False   # nothing fit the stop limit, so these have the fewest stops found
    options: list[FlightOption] = Field(default_factory=list)   # the recommended flight first


class PlanHotel(_Schema):
    role: Literal["cheapest", "better_value", "upscale", "other"]
    name: Optional[str] = Field(None, max_length=200)
    total_usd: float = Field(ge=0)   # the whole stay, all rooms
    per_night_usd: float = Field(ge=0)
    rating: Optional[float] = Field(None, ge=0, le=10)
    distance_km: Optional[float] = Field(None, ge=0)
    latitude: Optional[float] = Field(None, ge=-90, le=90)
    longitude: Optional[float] = Field(None, ge=-180, le=180)
    address: Optional[str] = Field(None, max_length=300)   # the hotel's street address


class PlanStay(_Schema):
    status: Status
    checkin: Optional[dt.date] = None
    checkout: Optional[dt.date] = None
    rooms: Optional[int] = Field(None, ge=1)
    hotel_budget_usd: Optional[float] = None
    over_budget: Optional[bool] = None
    sandbox_prices: bool = False   # LiteAPI sandbox prices: real-looking, not bookable
    prices_fetched_at: Optional[dt.datetime] = None
    # Where distance_km is measured from. Which place the traveler asked to stay near is not
    # kept: it is their own wording and can be a home or a workplace.
    distances_from: Literal["city_center", "requested_area"] = "city_center"
    hotels: list[PlanHotel] = Field(default_factory=list)

    @model_validator(mode="after")
    def omit_private_distances(self) -> "PlanStay":
        # Distances from several known hotels can locate a private home or workplace.
        # Apply this on both new saves and reads of older stored snapshots.
        if self.distances_from == "requested_area":
            for hotel in self.hotels:
                hotel.distance_km = None
        return self


class ItineraryItem(_Schema):
    """One dated step, arranged in code from the recommended flight and the hotel stay."""
    date: dt.date
    kind: Literal["outbound_flight", "check_in", "check_out", "return_flight"]
    time: Optional[dt.datetime] = None   # flights: local departure time
    origin: Optional[AirportCode] = None   # flights: airport codes
    destination: Optional[AirportCode] = None


class PlanDetails(_Schema):
    """The JSON in travel_plans.details."""
    version: int = DETAILS_VERSION
    flights: Optional[PlanFlights] = None   # None for a drive
    stay: Optional[PlanStay] = None
    itinerary: list[ItineraryItem] = Field(default_factory=list)


class PlanRecord(_Schema):
    """A finished plan ready to store: the travel_plans columns plus its details."""
    origin: str = Field(max_length=120)        # "Chicago, IL"
    destination: str = Field(max_length=120)
    mode: Literal["fly", "drive"]
    trip_type: Optional[Literal["one_way", "round_trip"]] = None
    dates: PlanDates
    travelers: int = Field(ge=1, le=9)
    budget: Optional[float] = Field(None, gt=0)   # whole trip, USD
    details: PlanDetails

    def columns(self) -> dict:
        return {"origin": self.origin, "destination": self.destination, "mode": self.mode,
                "trip_type": self.trip_type, **self.dates.model_dump(), "travelers": self.travelers,
                "budget": self.budget, "details": self.details.model_dump(mode="json")}


# --- Public responses (no sign-in) ---------------------------------------------------

class PublicPlanSummary(_Schema):
    id: str                      # the plan's public id, never the owner's or the chat's
    saved_at: dt.datetime
    origin: str
    destination: str
    mode: Literal["fly", "drive"]
    trip_type: Optional[Literal["one_way", "round_trip"]] = None
    dates: PlanDates
    travelers: int
    budget_usd: Optional[float] = None
    flight_total_usd: Optional[float] = None   # the recommended flight, all travelers
    hotel_from_usd: Optional[float] = None     # the cheapest hotel's whole stay
    hotel_count: int = 0

    @field_validator("saved_at")
    @classmethod
    def as_utc(cls, value: dt.datetime) -> dt.datetime:
        # SQLite hands timestamps back without a zone; they are UTC
        return value if value.tzinfo else value.replace(tzinfo=dt.timezone.utc)


class PublicPlan(PublicPlanSummary):
    flights: Optional[PlanFlights] = None
    stay: Optional[PlanStay] = None
    itinerary: list[ItineraryItem] = Field(default_factory=list)


class PublicPlanPage(_Schema):
    items: list[PublicPlanSummary]
    total: int
    limit: int
    offset: int
