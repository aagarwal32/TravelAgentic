"""A hotel's details for its card in the results: description, photos, amenities, times,
its room types, and the rooms available for the stay with their prices (LiteAPI)."""
from collections import OrderedDict
from datetime import date
from threading import Lock
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from routes.trips import CurrentUser
from services.hotel_service import get_hotel_details, get_room_offers
from services.liteapi_client import LiteAPIError

router = APIRouter(prefix="/hotels", tags=["hotels"])

DETAILS_CACHED = 200   # hotels kept per process: details rarely change, so a reopened card is free
ROOM_OFFERS_SHOWN = 4
_cache: "OrderedDict[str, dict]" = OrderedDict()
_cache_lock = Lock()


def _details(hotel_id: str) -> dict:
    with _cache_lock:
        if hotel_id in _cache:
            _cache.move_to_end(hotel_id)
            return _cache[hotel_id]
    details = get_hotel_details(hotel_id)
    with _cache_lock:
        _cache[hotel_id] = details
        while len(_cache) > DETAILS_CACHED:
            _cache.popitem(last=False)
    return details


@router.get("/{hotel_id}")
def hotel(hotel_id: str, user: CurrentUser, checkin: Optional[date] = None, checkout: Optional[date] = None,
          adults: int = Query(1, ge=1, le=18), rooms: int = Query(1, ge=1, le=9)) -> dict:
    """The hotel's details, plus up to ROOM_OFFERS_SHOWN rooms for the stay (cheapest first)
    when checkin and checkout are given. Prices are LiteAPI's (sandbox prices in development).
    Room offers are fetched fresh: they change. A failed part comes back as an error string."""
    try:
        details = _details(hotel_id)
    except ValueError:
        raise HTTPException(422, "That isn't a hotel ID.") from None
    except LiteAPIError as e:
        raise HTTPException(502, f"Couldn't load the hotel's details: {e}") from None
    if not details:
        raise HTTPException(404, "Hotel not found.")
    offers, offers_error = [], None
    if checkin and checkout and checkout > checkin:
        try:
            offers = [{k: offer.get(k) for k in ("room_name", "board_type", "refundable", "total_price", "per_night", "sandbox")}
                      for offer in get_room_offers(hotel_id, checkin, checkout, adults, rooms)[:ROOM_OFFERS_SHOWN]]
        except (LiteAPIError, ValueError) as e:
            offers_error = f"Couldn't load rooms for your dates: {e}"
    return {**details, "room_offers": offers, "room_offers_error": offers_error}
