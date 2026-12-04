"""Hotel details route: sign-in, caching, room offers for the stay, and errors (LiteAPI stubbed)."""

import os
import unittest
from datetime import date
from unittest.mock import patch

from fastapi.testclient import TestClient

with patch.dict(os.environ, {
    "SECRET_KEY": "test-only-secret-key-at-least-32-bytes-long", "DATABASE_URL": "sqlite://",
}):
    from core.security import get_current_user
    from main import app
    from models.user import User
    from routes import hotels
    from services.liteapi_client import LiteAPIError

DETAILS = {"hotel_id": "lp1", "name": "Example Inn", "amenities": ["Gym", "Free WiFi"], "description": "A quiet inn.",
           "images": ["https://img/1.jpg"], "rooms": [{"name": "King Room"}]}
OFFER = {"hotel_id": "lp1", "room_name": "King Room", "board_type": "Room only", "refundable": True,
         "total_price": 412.0, "per_night": 137.33, "sandbox": True, "fetched_at": "x"}


class HotelRouteTests(unittest.TestCase):
    def setUp(self):
        hotels._cache.clear()
        self.details = patch.object(hotels, "get_hotel_details", return_value=DETAILS).start()
        self.offers = patch.object(hotels, "get_room_offers", return_value=[OFFER]).start()
        self.addCleanup(patch.stopall)
        app.dependency_overrides[get_current_user] = lambda: User(id=1, username="alice", email="a@example.com")
        self.addCleanup(app.dependency_overrides.clear)
        self.client = TestClient(app)

    def test_details_and_rooms_for_the_stay(self):
        r = self.client.get("/api/hotels/lp1?checkin=2027-03-05&checkout=2027-03-08&adults=2&rooms=1").json()
        self.assertEqual((r["name"], r["description"], r["rooms"]), ("Example Inn", "A quiet inn.", [{"name": "King Room"}]))
        self.assertEqual(r["room_offers"], [{"room_name": "King Room", "board_type": "Room only", "refundable": True,
                                             "total_price": 412.0, "per_night": 137.33, "sandbox": True}])
        self.offers.assert_called_once_with("lp1", date(2027, 3, 5), date(2027, 3, 8), 2, 1)

    def test_details_are_cached_but_room_prices_are_not(self):
        for _ in range(2):
            self.client.get("/api/hotels/lp1?checkin=2027-03-05&checkout=2027-03-08")
        self.assertEqual(self.details.call_count, 1)
        self.assertEqual(self.offers.call_count, 2)

    def test_without_dates_there_are_no_room_offers(self):
        r = self.client.get("/api/hotels/lp1").json()
        self.assertEqual(r["room_offers"], [])
        self.offers.assert_not_called()

    def test_errors(self):
        self.offers.side_effect = LiteAPIError("daily limit reached")
        r = self.client.get("/api/hotels/lp1?checkin=2027-03-05&checkout=2027-03-08").json()
        self.assertEqual(r["name"], "Example Inn")   # the details still come back
        self.assertIn("daily limit reached", r["room_offers_error"])
        hotels._cache.clear()
        self.details.return_value = {}
        self.assertEqual(self.client.get("/api/hotels/nope").status_code, 404)
        self.details.side_effect = LiteAPIError("timeout")
        self.assertEqual(self.client.get("/api/hotels/lp2").status_code, 502)

    def test_needs_sign_in(self):
        app.dependency_overrides.clear()
        self.assertEqual(self.client.get("/api/hotels/lp1").status_code, 401)


if __name__ == "__main__":
    unittest.main()
