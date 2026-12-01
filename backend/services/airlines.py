"""US airline names and sites, keyed by the IATA codes DOT Table 6 uses (carrier_lg, carrier_low).

Flight search uses this to notice when a route's largest airline is missing from the
Duffel results (Duffel doesn't sell every airline) and to link to that airline's own
site, so the user can check it there. Links are plain homepages: the app never scrapes
or books through them.
"""
from typing import NamedTuple, Optional
from urllib.parse import quote


class Airline(NamedTuple):
    name: str
    site: str
    match: str      # lowercase word that identifies the airline in an offer's carrier name


AIRLINES = {
    "AA": Airline("American Airlines", "https://www.aa.com", "american"),
    "AS": Airline("Alaska Airlines", "https://www.alaskaair.com", "alaska"),
    "B6": Airline("JetBlue", "https://www.jetblue.com", "jetblue"),
    "DL": Airline("Delta Air Lines", "https://www.delta.com", "delta"),
    "F9": Airline("Frontier Airlines", "https://www.flyfrontier.com", "frontier"),
    "G4": Airline("Allegiant Air", "https://www.allegiantair.com", "allegiant"),
    "HA": Airline("Hawaiian Airlines", "https://www.hawaiianairlines.com", "hawaiian"),
    "MX": Airline("Breeze Airways", "https://www.flybreeze.com", "breeze"),
    "NK": Airline("Spirit Airlines", "https://www.spirit.com", "spirit"),
    "SY": Airline("Sun Country Airlines", "https://www.suncountry.com", "sun country"),
    "UA": Airline("United Airlines", "https://www.united.com", "united"),
    "WN": Airline("Southwest Airlines", "https://www.southwest.com", "southwest"),
    "XP": Airline("Avelo Airlines", "https://www.aveloair.com", "avelo"),
}


def airline_name(code: Optional[str]) -> Optional[str]:
    """'DL' -> 'Delta Air Lines'; an unknown code is returned as is; None stays None."""
    if not code:
        return None
    airline = AIRLINES.get(code.strip().upper())
    return airline.name if airline else code.strip().upper()


def flies_with(carriers: list[str], code: str) -> bool:
    """Whether an offer's carriers (names or codes, as FlightSlice.carriers) include this airline."""
    code = code.strip().upper()
    airline = AIRLINES.get(code)
    for carrier in carriers:
        text = str(carrier).strip()
        if text.upper() == code or (airline and airline.match in text.casefold()):
            return True
    return False


def google_flights_url(origin: str, destination: str, depart: str, back: Optional[str]) -> str:
    """A Google Flights search for the route and dates, typed in as a plain-language query.

    Only a link for the user to open: the app never reads Google Flights itself.
    """
    trip = f"on {depart} through {back}" if back else f"on {depart} one way"
    return "https://www.google.com/travel/flights?q=" + quote(f"Flights from {origin} to {destination} {trip}")
