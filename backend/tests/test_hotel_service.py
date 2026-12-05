"""Contract and edge-case tests using sanitized sandbox response excerpts."""
from datetime import date, datetime
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

with patch.dict(os.environ, {"SECRET_KEY": "test-only", "DATABASE_URL": "sqlite://", "LITEAPI_API_KEY": "test-only"}):
    from services import hotel_service as hotels
    from services.agent.state import AMENITY_TAGS, Place

FIXTURES = Path(__file__).parent / "fixtures" / "liteapi"
CHECKIN, CHECKOUT = date(2026, 11, 18), date(2026, 11, 21)


def fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


class HotelServiceTests(unittest.TestCase):
    def setUp(self):
        self.transport = patch("services.liteapi_client.httpx.request", side_effect=AssertionError("Network forbidden in unit tests"))
        self.transport.start()
        self.addCleanup(self.transport.stop)
        self.calls = patch("services.hotel_service._request")
        self.request = self.calls.start()
        self.addCleanup(self.calls.stop)

    def test_city_uses_places_details_and_state(self):
        self.request.side_effect = [fixture("places"), fixture("place")]
        location = hotels.get_city_location("Denver", "CO")
        self.assertEqual(location["name"], "Denver")
        self.assertAlmostEqual(location["latitude"], 39.7392358)
        self.assertAlmostEqual(location["longitude"], -104.990251)
        self.assertIn("CO", self.request.call_args_list[0].kwargs["params"]["textQuery"])
        self.assertEqual(self.request.call_args_list[0].kwargs["params"]["type"], "locality")
        self.assertTrue(self.request.call_args_list[1].args[1].startswith("/data/places/"))

    def test_unknown_city_is_none(self):
        self.request.return_value = {"data": []}
        self.assertIsNone(hotels.get_city_location("Unknown city"))
        self.assertEqual(self.request.call_count, 1)

    def test_city_rejects_foreign_or_wrong_state_results(self):
        for change in [{"countryCode": "CA"}, {"addressComponents": []}]:
            with self.subTest(change=change):
                place = fixture("place")
                place["data"].update(change)
                self.request.side_effect = [{"data": fixture("places")["data"][:1]}, place]
                self.assertIsNone(hotels.get_city_location("Denver", "CO"))

    def test_city_supports_display_name_object(self):
        places, place = fixture("places"), fixture("place")
        places["data"][0]["displayName"] = {"text": "Denver"}
        place["data"]["displayName"] = {"text": "Denver"}
        self.request.side_effect = [places, place]
        self.assertEqual(hotels.get_city_location("Denver")["name"], "Denver")

    def test_nearby_hotels_sorted_and_bounded(self):
        self.request.return_value = fixture("hotels")
        result = hotels.search_hotels_near(39.7392358, -104.990251, min_rating=8, facility_ids=[2, 301])
        distances = [hotel["distance_km"] for hotel in result]
        self.assertEqual(distances, sorted(distances))
        self.assertTrue(all(distance <= 5 for distance in distances))
        self.assertTrue(result)
        params = self.request.call_args.kwargs["params"]
        self.assertEqual(params["facilityIds"], "2,301")
        self.assertEqual(params["strictFacilitiesFiltering"], "true")
        self.assertEqual(params["minRating"], 8)
        self.assertNotIn("facilityIds", result[0])
        self.assertIn(107, result[0]["facility_ids"])  # kept for amenity matching
        # Position and address ride along for the frontend's map pins and booking links
        self.assertTrue(all(isinstance(h["latitude"], float) and isinstance(h["longitude"], float) for h in result))
        self.assertIn("address", result[0])

    def test_subkilometre_radius_excludes_outer_candidates_before_rounding(self):
        self.request.return_value = {"data": [
            {"id": "inside", "latitude": 0.004, "longitude": 0},
            {"id": "outside", "latitude": 0.0045, "longitude": 0},
            {"id": "unknown", "latitude": None, "longitude": 0},
        ]}
        result = hotels.search_hotels_near(0, 0, radius_m=500)
        self.assertEqual([hotel["hotel_id"] for hotel in result], ["inside"])
        self.assertEqual(self.request.call_args.kwargs["params"]["radius"], 1000)

    def test_invalid_search_inputs_do_not_call_api(self):
        for kwargs in [{"latitude": 100}, {"longitude": float("nan")}, {"radius_m": 0},
                       {"limit": -1}, {"min_rating": 11}, {"facility_ids": [0]}]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                hotels.search_hotels_near(**{"latitude": 0, "longitude": 0, **kwargs})
        self.request.assert_not_called()

    def test_details_return_names_and_actual_checkin_field(self):
        data = fixture("hotel")
        self.request.return_value = data
        result = hotels.get_hotel_details(data["data"]["id"])
        self.assertEqual(result["check_in"], "04:00 PM")
        self.assertEqual(result["check_out"], "11:00 AM")
        self.assertTrue(result["amenities"])
        self.assertTrue(all(isinstance(name, str) for name in result["amenities"]))
        self.assertEqual(len(result["amenities"]), len(set(result["amenities"])))
        self.assertNotIn("email", result)

    def test_details_carry_description_photos_and_rooms(self):
        # Shaped like LiteAPI's documented /data/hotel response
        self.request.return_value = {"data": {
            "name": "Example Inn", "normalizedDescription": "A quiet inn.\n\n  Near the park.  ",
            "hotelDescription": "<p>ignored when the plain text is there</p>",
            "hotelImages": [{"url": "https://img/2.jpg", "order": 2}, {"url": "https://img/1.jpg", "order": 5, "defaultImage": True},
                            {"url": "https://img/2.jpg", "order": 3}],
            "rooms": [{"roomName": "King Room", "normalizedDescription": "<b>Spacious</b> room", "roomSizeSquare": 28,
                       "roomSizeUnit": "m2", "maxOccupancy": 2, "bedTypes": [{"quantity": 1, "bedType": "King bed", "bedSize": "193 cm"}],
                       "roomAmenities": [{"amenitiesId": 1, "name": "Coffee maker"}], "photos": [{"url": "https://img/room.jpg"}]},
                      {"roomName": None}]}}
        result = hotels.get_hotel_details("example")
        self.assertEqual(result["description"], "A quiet inn.\nNear the park.")
        self.assertEqual(result["images"], ["https://img/1.jpg", "https://img/2.jpg"])   # default first, no repeats
        self.assertEqual(result["rooms"], [{"name": "King Room", "description": "Spacious room", "size": "28 m2", "sleeps": 2,
                                            "beds": ["1 King bed (193 cm)"], "amenities": ["Coffee maker"],
                                            "photo": "https://img/room.jpg"}])
        # The HTML description is a fallback, without its tags, and long text is cut at a word
        self.request.return_value = {"data": {"name": "X", "hotelDescription": "<p>" + "word " * 400 + "</p>"}}
        text = hotels.get_hotel_details("x")["description"]
        self.assertTrue(text.endswith("…") and "<" not in text and len(text) <= hotels.DESCRIPTION_MAX_CHARS + 1)

    def test_missing_details_are_empty(self):
        self.request.return_value = {"data": None}
        self.assertEqual(hotels.get_hotel_details("none"), {})

    def test_details_keep_unknown_policies_unknown(self):
        self.request.return_value = {"data": {"name": "Example", "hotelFacilities": None, "facilities": None, "policies": [
            {"policy_type": "parking", "description": "Paid parking"},
            {"pets_allowed": "Pets on request"},
        ]}}
        result = hotels.get_hotel_details("example")
        self.assertIsNone(result["pets_allowed"])
        self.assertEqual(result["amenities"], [])
        self.assertEqual(result["parking_policy"], "Paid parking")
        self.assertEqual(result["pet_policy"], "Pets on request")

    # find_area: suggestion rows and place details shaped like the Nov 2026 sandbox probe.
    LAS_VEGAS = (36.1750, -115.1372)

    @staticmethod
    def suggestion(place_id, name, address, *types):
        return {"placeId": place_id, "displayName": name, "formattedAddress": address, "types": list(types)}

    @staticmethod
    def details(name, lat, lon, country="US"):
        return {"data": {"displayName": name, "countryCode": country, "location": {"latitude": lat, "longitude": lon}}}

    def detail_calls(self):
        return [call.args[1] for call in self.request.call_args_list[1:]]

    def test_find_area_tries_the_destination_state_first(self):
        # "the strip": a South Carolina distillery came first, the Las Vegas Strip second
        self.request.side_effect = [
            {"data": [self.suggestion("sc", "Striped Pig Distillery", "Old School Drive, North Charleston, SC, USA",
                                      "tourist_attraction"),
                      self.suggestion("lv", "The Strip", "NV, USA", "colloquial_area", "geocode", "political")]},
            self.details("The Strip", 36.1147, -115.1728)]
        area = hotels.find_area("the strip", *self.LAS_VEGAS, state="NV")
        self.assertEqual((area["status"], area["name"], area["km_from_center"]), ("found", "The Strip", 7.4))
        self.assertEqual(self.detail_calls(), ["/data/places/lv"])
        self.assertEqual(self.request.call_args_list[0].kwargs["params"], {"textQuery": "the strip"})

    def test_find_area_skips_foreign_places_and_tries_pieces_of_places_last(self):
        self.request.side_effect = [
            {"data": [self.suggestion("rail", "Disney World Monorail", "Bay Lake, FL, USA", "geocode", "route"),
                      self.suggestion("in", "Silicon Valley, Madhapur", "Hyderabad, Telangana, India", "sublocality"),
                      self.suggestion("wdw", "Walt Disney World Resort", "FL, USA", "amusement_park")]},
            self.details("Walt Disney World® Resort", 28.3772, -81.5707)]
        area = hotels.find_area("Disney World", 28.5383, -81.3792, state="FL")
        self.assertEqual((area["status"], area["name"]), ("found", "Walt Disney World® Resort"))
        self.assertEqual(self.detail_calls(), ["/data/places/wdw"])

    def test_find_area_tries_a_second_place_then_reports_the_closest_too_far_one(self):
        far = [self.suggestion("a", "Times Square", "New York, NY, USA", "plaza"),
               self.suggestion("b", "Times Square", "Manhattan, NY, USA", "plaza"),
               self.suggestion("c", "Times Square", "NY, USA", "plaza")]
        self.request.side_effect = [{"data": far}, self.details("Times Square", 40.758, -73.9855),
                                    self.details("Times Square", 41.0, -74.0)]
        area = hotels.find_area("Times Square, New York, NY", *self.LAS_VEGAS, state="NV")
        self.assertEqual(area["status"], "too_far")
        self.assertGreater(area["km_from_center"], hotels.AREA_MAX_KM)
        self.assertEqual(self.detail_calls(), ["/data/places/a", "/data/places/b"])   # AREA_DETAILS_TRIES

        self.request.reset_mock()
        self.request.side_effect = [{"data": far[:2]}, self.details("Times Square", 40.758, -73.9855),
                                    self.details("Times Square", 36.2, -115.1)]
        self.assertEqual(hotels.find_area("Times Square", *self.LAS_VEGAS)["status"], "found")

    def test_find_area_not_found_and_errors(self):
        self.request.side_effect = [{"data": [self.suggestion("x", "Skolkovo", "Moscow Oblast, Russia", "locality")]}]
        self.assertEqual(hotels.find_area("Silicon Valley", *self.LAS_VEGAS)["status"], "not_found")
        self.assertEqual(self.request.call_count, 1)   # no details call for a foreign place
        self.request.side_effect = hotels.LiteAPIError("LiteAPI GET /data/places returned HTTP 429")
        with self.assertRaises(hotels.LiteAPIError):
            hotels.find_area("Santa Monica Pier, Santa Monica, CA", 34.05, -118.24, state="CA")
        with self.assertRaises(ValueError):
            hotels.find_area("  ", 34.05, -118.24)

    def test_facility_names_are_fetched_once_and_failures_are_not_cached(self):
        self.addCleanup(hotels._facility_names.clear)
        hotels._facility_names.clear()
        self.request.side_effect = hotels.LiteAPIError("daily limit reached")
        with self.assertRaises(hotels.LiteAPIError):
            hotels.facility_names()
        self.request.side_effect = None
        self.request.return_value = {"data": [{"facility_id": 107, "facility": "Free WiFi"},
                                              {"facility_id": "x", "facility": "bad id"}, {"facility_id": 9}]}
        self.assertEqual(hotels.facility_names(), {107: "Free WiFi"})
        self.assertEqual(hotels.facility_names(), {107: "Free WiFi"})
        self.assertEqual(self.request.call_count, 2)   # the failure, then one successful call

    def test_every_amenity_tag_has_facility_ids(self):
        # Drift guard: a tag intake can save but the search can't match would be silently ignored.
        self.assertEqual(sorted(hotels.AMENITY_FACILITIES), sorted(AMENITY_TAGS))
        for tag, ids in hotels.AMENITY_FACILITIES.items():
            with self.subTest(tag=tag):
                self.assertTrue(ids)
                self.assertEqual(len(ids), len(set(ids)))

    def test_amenity_match_counts_any_listed_facility(self):
        hotel = {"facility_ids": [107, 4, 999]}  # Free WiFi, Pets allowed, something unrelated
        self.assertEqual(hotels.amenity_match(hotel, ["wifi", "pool", "pet friendly"]),
                         (["wifi", "pet friendly"], ["pool"]))
        self.assertEqual(hotels.amenity_match({"facility_ids": [47]}, ["wifi"]), (["wifi"], []))
        self.assertEqual(hotels.amenity_match({}, ["parking"]), ([], ["parking"]))  # no list = not listed
        self.assertEqual(hotels.amenity_match(hotel, []), ([], []))

    def test_amenity_match_rejects_unknown_tags(self):
        with self.assertRaises(ValueError):
            hotels.amenity_match({"facility_ids": [141]}, ["kitchen"])

    def test_pool_bar_or_street_parking_alone_do_not_count(self):
        self.assertEqual(hotels.amenity_match({"facility_ids": [199, 180]}, ["pool", "parking"]),
                         ([], ["pool", "parking"]))

    def test_facilities_match_case_punctuation_and_aliases(self):
        self.request.return_value = fixture("facilities")
        self.assertEqual(hotels.find_facility_ids(["Wi-Fi", "PARKING", "pool", "wifi"]), [47, 2, 301])
        self.assertNotIn(199, hotels.find_facility_ids(["pool"]))  # Pool bar is not a pool.

    def test_facilities_empty_or_unmatched(self):
        self.assertEqual(hotels.find_facility_ids([]), [])
        self.request.assert_not_called()
        self.request.return_value = fixture("facilities")
        self.assertEqual(hotels.find_facility_ids(["nonexistent amenity"]), [])

    def test_cheapest_rates_normalize_sort_and_preserve_sandbox(self):
        self.request.return_value = {"data": [
            {"hotelId": "expensive", "price": 600}, {"hotelId": "cheap", "price": 300}], "sandbox": True}
        result = hotels.get_cheapest_rates(["expensive", "cheap"], CHECKIN, CHECKOUT, 3, 2)
        self.assertEqual([rate["hotel_id"] for rate in result], ["cheap", "expensive"])
        self.assertEqual(result[0]["total_price"], 300)
        self.assertEqual(result[0]["per_night"], 100)
        self.assertTrue(result[0]["sandbox"])
        datetime.fromisoformat(result[0]["fetched_at"])
        payload = self.request.call_args.kwargs["json"]
        self.assertEqual(payload["occupancies"], [{"adults": 2}, {"adults": 1}])
        self.assertEqual(payload["checkin"], "2026-11-18")
        self.assertEqual(payload["currency"], "USD")
        self.assertEqual(payload["guestNationality"], "US")

    def test_sandbox_minimum_response_contract(self):
        self.request.return_value = fixture("min_rates")
        identifiers = [row["hotelId"] for row in fixture("min_rates")["data"]]
        result = hotels.get_cheapest_rates(identifiers, CHECKIN, CHECKOUT, 2)
        self.assertEqual(len(result), 5)
        self.assertEqual(result[0]["total_price"], 332.31)
        self.assertEqual(result[0]["per_night"], 110.77)

    def test_cheapest_ignores_missing_invalid_or_unrequested_prices(self):
        self.request.return_value = {"data": [{"hotelId": "missing"}, {"hotelId": "nan", "price": "NaN"},
            {"hotelId": "unrequested", "price": 1}, {"hotelId": "valid", "price": "300"},
            {"hotelId": "valid", "price": "330"}]}
        result = hotels.get_cheapest_rates(["missing", "nan", "valid"], CHECKIN, CHECKOUT, 2)
        self.assertEqual([row["hotel_id"] for row in result], ["valid"])
        self.assertEqual(result[0]["total_price"], 300)

    def test_empty_hotel_ids_do_not_request_prices(self):
        self.assertEqual(hotels.get_cheapest_rates([], CHECKIN, CHECKOUT, 2), [])
        self.request.assert_not_called()

    def test_invalid_stays_and_occupancies_fail_before_network(self):
        for checkin, checkout, adults, rooms in [(CHECKOUT, CHECKIN, 2, 1), (CHECKIN, CHECKIN, 2, 1),
                ("2026-11-18", CHECKOUT, 2, 1), (CHECKIN, CHECKOUT, 0, 1),
                (CHECKIN, CHECKOUT, 2, 3), (CHECKIN, CHECKOUT, True, 1)]:
            with self.subTest(adults=adults, rooms=rooms), self.assertRaises(ValueError):
                hotels.get_cheapest_rates(["hotel"], checkin, checkout, adults, rooms)
        self.request.assert_not_called()

    def test_adults_spread_evenly_across_rooms(self):
        self.assertEqual(hotels._occupancies(4, 2), [{"adults": 2}, {"adults": 2}])
        self.assertEqual(hotels._occupancies(3, 2), [{"adults": 2}, {"adults": 1}])

    def test_room_offers_parse_real_single_room_response(self):
        body = fixture("rates")
        self.request.return_value = body
        result = hotels.get_room_offers(body["data"][0]["hotelId"], CHECKIN, CHECKOUT, 2)
        self.assertEqual(len(result), 3)
        self.assertEqual(result[0]["total_price"], 610.41)
        self.assertEqual(result[0]["per_night"], 203.47)
        self.assertEqual(result[0]["board_type"], "Room Only")
        self.assertFalse(result[0]["refundable"])

    def test_multi_room_offer_uses_whole_offer_total(self):
        body = fixture("multiroom_rates")
        self.request.return_value = body
        result = hotels.get_room_offers(body["data"][0]["hotelId"], CHECKIN, CHECKOUT, 4, 2)
        self.assertTrue(result)
        self.assertEqual(result[0]["total_price"], 1220.82)
        self.assertEqual(result[0]["per_night"], 406.94)

    def test_multiroom_fallback_sums_rooms_without_mixing_currencies(self):
        body = fixture("multiroom_rates")
        identifier = body["data"][0]["hotelId"]
        offer = body["data"][0]["roomTypes"][0]
        offer.pop("offerRetailRate")
        body["data"][0]["roomTypes"] = [offer]
        self.request.return_value = body
        result = hotels.get_room_offers(identifier, CHECKIN, CHECKOUT, 4, 2)
        self.assertEqual(result[0]["total_price"], 1220.82)
        offer["rates"][0]["retailRate"]["total"][0]["currency"] = "EUR"
        self.assertEqual(hotels.get_room_offers(identifier, CHECKIN, CHECKOUT, 4, 2), [])

    def test_incomplete_room_occupancies_are_not_quoted(self):
        body = fixture("rates")
        self.request.return_value = body
        self.assertEqual(hotels.get_room_offers(body["data"][0]["hotelId"], CHECKIN, CHECKOUT, 4, 2), [])

    def test_refundability_is_conservative_for_multiple_rooms(self):
        body = fixture("multiroom_rates")
        body["data"][0]["roomTypes"] = body["data"][0]["roomTypes"][:1]
        rates = body["data"][0]["roomTypes"][0]["rates"]
        self.request.return_value = body
        identifier = body["data"][0]["hotelId"]
        for tags, expected in [(["RFN", "RFN"], True), (["RFN", "NRFN"], False), (["RFN", None], None)]:
            for rate, tag in zip(rates, tags):
                rate["cancellationPolicies"]["refundableTag"] = tag
            with self.subTest(tags=tags):
                self.assertIs(hotels.get_room_offers(identifier, CHECKIN, CHECKOUT, 4, 2)[0]["refundable"], expected)

    def test_review_summary_uses_sample_and_does_not_expose_authors(self):
        self.request.return_value = fixture("reviews")
        result = hotels.get_review_summary("hotel", 5)
        self.assertEqual(result["average_score"], 8.6)
        self.assertEqual(result["review_count"], 5)
        self.assertEqual(result["total_reviews"], 1185)
        self.assertEqual(result["pros"][0], {"text": "helpful staff", "count": 3})
        self.assertEqual(result["cons"][0], {"text": "small room", "count": 2})
        self.assertEqual(len(result["headlines"]), 5)
        self.assertNotIn("name", result)

    def test_empty_reviews_leave_average_unknown(self):
        self.request.return_value = {"data": [], "total": 0}
        result = hotels.get_review_summary("hotel")
        self.assertIsNone(result["average_score"])
        self.assertEqual(result["pros"], [])
        self.assertEqual(result["headlines"], [])

    def test_combined_search_filters_budget_and_unpriced_hotels(self):
        candidates = [{"hotel_id": "cheap", "name": "Near Hotel", "distance_km": 1},
                      {"hotel_id": "expensive"}, {"hotel_id": "unpriced"}]
        with patch.object(hotels, "get_city_location", return_value={"latitude": 39.7, "longitude": -105}) as city, \
             patch.object(hotels, "search_hotels_near", return_value=candidates) as search, \
             patch.object(hotels, "get_cheapest_rates", return_value=[
                 {"hotel_id": "cheap", "total_price": 300, "per_night": 100, "sandbox": True},
                 {"hotel_id": "expensive", "total_price": 600}]) as rates:
            found = hotels.search_hotels_with_prices("Denver", CHECKIN, CHECKOUT, 3, 2, max_total=300)
        result = found["hotels"]
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["name"], "Near Hotel")
        self.assertEqual(result[0]["total_price"], 300)
        self.assertTrue(result[0]["sandbox"])
        self.assertEqual((found["priced"], found["radius_km"]), (2, 5))
        self.assertEqual(found["cheapest"]["hotel_id"], "cheap")
        self.assertEqual(rates.call_args.args[-2:], (3, 2))
        self.assertEqual(search.call_args.kwargs["radius_m"], 5000)

    def test_mode_search_stops_at_first_radius_when_enough_hotels_fit(self):
        candidates = [{"id": f"h{i}", "latitude": 0, "longitude": 0} for i in range(hotels.MIN_AFFORDABLE_HOTELS)]
        rates = [{"hotelId": hotel["id"], "price": 300} for hotel in candidates]
        self.request.side_effect = [{"data": candidates}, {"data": rates}]

        found = hotels.search_hotels_with_prices(
            {"latitude": 0, "longitude": 0}, CHECKIN, CHECKOUT, 2, mode="fly", max_total=300,
        )

        self.assertEqual(len(found["hotels"]), hotels.MIN_AFFORDABLE_HOTELS)
        self.assertEqual(self.request.call_count, 2)
        self.assertEqual(self.request.call_args_list[0].kwargs["params"]["radius"], 10_000)
        self.assertEqual(self.request.call_args_list[0].kwargs["params"]["limit"], hotels.SEARCH_LIST_LIMIT)
        self.assertEqual(found["radius_km"], 10)

    def test_prices_the_closest_hotels_in_batches_before_widening(self):
        # 3 hotels in the first circle, listed farthest first: the search sorts by distance,
        # prices them 2 at a time, and lists the next circle only when they run out.
        inner = [{"id": f"in{i}", "latitude": lat, "longitude": 0} for i, lat in enumerate((0.03, 0.01, 0.02))]
        self.request.side_effect = [
            {"data": inner},
            {"data": [{"hotelId": "in1", "price": 400}]},
            {"data": [{"hotelId": "in0", "price": 350}]},
            {"data": [*inner, {"id": "outer", "latitude": 0.1, "longitude": 0}]},
            {"data": [{"hotelId": "outer", "price": 250}]},
        ]
        with patch.object(hotels, "RADIUS_STEPS_KM", {"drive": (7, 12, 18)}), \
             patch.object(hotels, "MIN_AFFORDABLE_HOTELS", 1), \
             patch.object(hotels, "PRICE_CANDIDATE_LIMIT", 2):
            found = hotels.search_hotels_with_prices(
                {"latitude": 0, "longitude": 0}, CHECKIN, CHECKOUT, 2, mode="drive", max_total=300,
            )

        rate_ids = [call.kwargs["json"]["hotelIds"] for call in self.request.call_args_list if "json" in call.kwargs]
        self.assertEqual(rate_ids, [["in1", "in2"], ["in0"], ["outer"]])  # closest first, never re-quoted
        self.assertEqual([call.kwargs["params"]["radius"] for call in self.request.call_args_list
                          if "params" in call.kwargs], [7_000, 12_000])  # stopped before 18 km
        self.assertEqual([hotel["hotel_id"] for hotel in found["hotels"]], ["outer"])
        self.assertEqual((found["priced"], found["radius_km"], found["cheapest"]["hotel_id"]), (3, 12, "outer"))

    def test_a_dense_center_leaves_rates_requests_for_the_wider_radii(self):
        # Central Park: many hotels within 3 km, all over budget; cheaper ones 8 km out
        inner = [{"id": f"in{i}", "latitude": 0.001 * i, "longitude": 0} for i in range(6)]
        outer = inner + [{"id": "out", "latitude": 0.05, "longitude": 0}]
        self.request.side_effect = [{"data": inner},
                                    {"data": [{"hotelId": "in0", "price": 900}, {"hotelId": "in1", "price": 950}]},
                                    {"data": [{"hotelId": "in2", "price": 990}]},
                                    {"data": outer},
                                    {"data": [{"hotelId": "in4", "price": 980}]},
                                    {"data": [{"hotelId": "out", "price": 400}]}]
        with patch.object(hotels, "PRICE_CANDIDATE_LIMIT", 2), patch.object(hotels, "MIN_AFFORDABLE_HOTELS", 1):
            found = hotels.search_hotels_with_prices({"latitude": 0, "longitude": 0}, CHECKIN, CHECKOUT, 2,
                                                     max_total=500, near_area=True)
        radii = [call.kwargs["params"]["radius"] for call in self.request.call_args_list if "params" in call.kwargs]
        self.assertEqual(radii, [3_000, 8_000])   # 2 rates requests at 3 km (in4, in5 left), then it widened
        self.assertEqual([hotel["hotel_id"] for hotel in found["hotels"]], ["out"])

    def test_low_rated_cheap_hotels_dont_stop_the_search(self):
        listed = [{"id": "hostel", "latitude": 0.001, "longitude": 0, "rating": 3.1, "reviewCount": 400},
                  {"id": "good", "latitude": 0.002, "longitude": 0, "rating": 8.4, "reviewCount": 900}]
        self.request.side_effect = [{"data": listed},
                                    {"data": [{"hotelId": "hostel", "price": 200}]},
                                    {"data": [{"hotelId": "good", "price": 420}]}]
        with patch.object(hotels, "PRICE_CANDIDATE_LIMIT", 1), patch.object(hotels, "MIN_AFFORDABLE_HOTELS", 1):
            found = hotels.search_hotels_with_prices({"latitude": 0, "longitude": 0}, CHECKIN, CHECKOUT, 2,
                                                     mode="fly", max_total=500)
        # The 3.1-rated hostel fits the budget but the picks would leave it out: keep pricing
        self.assertEqual(sorted(hotel["hotel_id"] for hotel in found["hotels"]), ["good", "hostel"])

    def test_over_budget_search_reports_the_cheapest_quote_and_stops_at_the_rate_cap(self):
        listed = [{"id": f"h{i}", "latitude": 0.001 * i, "longitude": 0} for i in range(10)]
        self.request.side_effect = [{"data": listed},
                                    {"data": [{"hotelId": "h0", "price": 480}, {"hotelId": "h1", "price": 460}]},
                                    {"data": [{"hotelId": "h2", "price": 455.5}]}]
        with patch.object(hotels, "PRICE_CANDIDATE_LIMIT", 2), patch.object(hotels, "MAX_RATE_REQUESTS", 2):
            found = hotels.search_hotels_with_prices(
                {"latitude": 0, "longitude": 0}, CHECKIN, CHECKOUT, 2, mode="fly", max_total=150,
            )

        self.assertEqual(self.request.call_count, 3)  # one list call, then the 2 allowed rates requests
        self.assertEqual(found["hotels"], [])
        self.assertEqual((found["priced"], found["radius_km"]), (3, 10))
        self.assertEqual((found["cheapest"]["hotel_id"], found["cheapest"]["total_price"]), ("h2", 455.5))

    def test_hard_amenities_remove_hotels_and_soft_ones_rank(self):
        # Drive trip asking for parking (hard when driving), a pool and a gym (soft).
        listed = [
            {"id": "close-no-parking", "latitude": 0.001, "longitude": 0, "facilityIds": [301, 11]},
            {"id": "close-parking", "latitude": 0.002, "longitude": 0, "facilityIds": [2]},
            {"id": "far-parking-pool-gym", "latitude": 0.05, "longitude": 0, "facilityIds": [46, 103, 492]},
            {"id": "mid-parking-pool", "latitude": 0.01, "longitude": 0, "facilityIds": [2, 301]},
        ]
        self.request.side_effect = [{"data": listed}, {"data": [
            {"hotelId": "close-parking", "price": 200}, {"hotelId": "far-parking-pool-gym", "price": 250},
            {"hotelId": "mid-parking-pool", "price": 220}]}]
        with patch.object(hotels, "MIN_AFFORDABLE_HOTELS", 1):
            found = hotels.search_hotels_with_prices(
                {"latitude": 0, "longitude": 0}, CHECKIN, CHECKOUT, 2, mode="drive", max_total=300,
                amenities=["parking", "pool", "gym"])

        rate_ids = self.request.call_args_list[1].kwargs["json"]["hotelIds"]
        self.assertEqual(rate_ids, ["far-parking-pool-gym", "mid-parking-pool", "close-parking"])
        self.assertEqual(found["unmet_hard"], [])
        best = next(h for h in found["hotels"] if h["hotel_id"] == "mid-parking-pool")
        self.assertEqual((best["matched_amenities"], best["missing_amenities"]), (["parking", "pool"], ["gym"]))

    def test_parking_only_ranks_on_fly_trips(self):
        self.assertEqual(hotels.hard_amenities(["parking", "pet friendly", "pool"], "fly"), ["pet friendly"])
        self.assertEqual(hotels.hard_amenities(["parking", "pool"], "drive"), ["parking"])
        self.assertEqual(hotels.hard_amenities(["accessible"]), ["accessible"])

    def test_unmet_hard_amenity_widens_then_reports(self):
        no_pets = {"data": [{"id": "h1", "latitude": 0.001, "longitude": 0, "facilityIds": [107]}]}
        self.request.side_effect = [no_pets, no_pets, no_pets]
        found = hotels.search_hotels_with_prices(
            {"latitude": 0, "longitude": 0}, CHECKIN, CHECKOUT, 2, mode="fly", max_total=600,
            amenities=["pet friendly", "wifi"])

        self.assertEqual(self.request.call_count, 3)  # all 3 radii listed, nothing sent for prices
        self.assertEqual((found["priced"], found["radius_km"], found["unmet_hard"]), (0, 40, ["pet friendly"]))

    def test_near_area_widens_over_the_area_radii_and_keeps_the_mode_hard_amenities(self):
        no_parking = {"data": [{"id": "h1", "latitude": 0.001, "longitude": 0, "facilityIds": [107]}]}
        self.request.side_effect = [no_parking] * 3
        found = hotels.search_hotels_with_prices(
            {"latitude": 0, "longitude": 0}, CHECKIN, CHECKOUT, 2, mode="drive", max_total=600,
            amenities=["parking"], near_area=True)
        radii = [call.kwargs["params"]["radius"] for call in self.request.call_args_list]
        self.assertEqual(radii, [km * 1000 for km in hotels.AREA_RADIUS_STEPS_KM])
        self.assertEqual(found["unmet_hard"], ["parking"])   # still hard on a drive trip

    def test_on_progress_reports_each_radius_start_and_end(self):
        no_parking = {"data": [{"id": "h1", "latitude": 0.001, "longitude": 0, "facilityIds": [107]}]}
        self.request.side_effect = [no_parking] * 3
        progress = []
        hotels.search_hotels_with_prices(
            {"latitude": 0, "longitude": 0}, CHECKIN, CHECKOUT, 2, mode="drive", max_total=600,
            amenities=["parking"], near_area=True, on_progress=progress.append)
        steps = hotels.AREA_RADIUS_STEPS_KM
        self.assertEqual([(p["radius_km"], p["status"]) for p in progress],
                         [(km, status) for km in steps for status in ("searching", "done")])
        self.assertEqual(progress[1], {"radius_km": steps[0], "status": "done", "listed": 1, "priced": 0, "fit": 0})

    def test_unknown_amenity_fails_before_api(self):
        with self.assertRaises(ValueError):
            hotels.search_hotels_with_prices({"latitude": 0, "longitude": 0}, CHECKIN, CHECKOUT, 2,
                                             amenities=["kitchen"])
        self.request.assert_not_called()

    def test_explicit_radius_overrides_widening_even_when_no_hotels_fit(self):
        self.request.return_value = {"data": []}
        result = hotels.search_hotels_with_prices(
            {"latitude": 0, "longitude": 0}, CHECKIN, CHECKOUT, 2, mode="drive", radius_m=12_000,
        )
        self.assertEqual(result, {"hotels": [], "priced": 0, "cheapest": None, "cheapest_few": [], "radius_km": 12, "unmet_hard": []})
        self.request.assert_called_once()
        self.assertEqual(self.request.call_args.kwargs["params"]["radius"], 12_000)

    def test_combined_search_uses_resolved_place_coordinates(self):
        place = Place(id="us-co-denver", city="Denver", state="CO", latitude=39.7392, longitude=-104.9847,
                      airports=["DEN"], dot_market_id=30325)
        candidates = [{"hotel_id": "near", "name": "Near Hotel", "distance_km": 1}]
        with patch.object(hotels, "get_city_location", side_effect=AssertionError("no city lookup")) as city, \
             patch.object(hotels, "search_hotels_near", return_value=candidates) as search, \
             patch.object(hotels, "get_cheapest_rates", return_value=[
                 {"hotel_id": "near", "total_price": 300, "per_night": 100, "sandbox": True}]):
            result = hotels.search_hotels_with_prices(place, CHECKIN, CHECKOUT, 2, radius_m=3000)
        city.assert_not_called()
        self.assertEqual(search.call_args.args, (39.7392, -104.9847))
        self.assertEqual(search.call_args.kwargs["radius_m"], 3000)
        self.assertEqual([hotel["hotel_id"] for hotel in result["hotels"]], ["near"])
        self.request.assert_not_called()  # no LiteAPI places calls at all
        # The same place as the graph state stores it (constraints are saved as JSON dicts)
        with patch.object(hotels, "get_city_location") as city, \
             patch.object(hotels, "search_hotels_near", return_value=[]) as search:
            self.assertEqual(hotels.search_hotels_with_prices(place.model_dump(), CHECKIN, CHECKOUT, 2)["hotels"], [])
        city.assert_not_called()
        self.assertEqual(search.call_args.args, (39.7392, -104.9847))

    def test_missing_place_fails_before_api(self):
        with patch.object(hotels, "get_city_location") as city, self.assertRaises(ValueError):
            hotels.search_hotels_with_prices(None, CHECKIN, CHECKOUT, 2)
        city.assert_not_called()
        self.request.assert_not_called()

    def test_unknown_city_or_empty_candidates_short_circuit(self):
        with patch.object(hotels, "get_city_location", return_value=None), \
             patch.object(hotels, "search_hotels_near") as search:
            self.assertEqual(hotels.search_hotels_with_prices("Unknown", CHECKIN, CHECKOUT, 2),
                             {"hotels": [], "priced": 0, "cheapest": None, "cheapest_few": [], "radius_km": None, "unmet_hard": []})
        search.assert_not_called()
        with patch.object(hotels, "get_city_location", return_value={"latitude": 0, "longitude": 0}), \
             patch.object(hotels, "search_hotels_near", return_value=[]), \
             patch.object(hotels, "get_cheapest_rates") as rates:
            self.assertEqual(hotels.search_hotels_with_prices("Unknown", CHECKIN, CHECKOUT, 2),
                             {"hotels": [], "priced": 0, "cheapest": None, "cheapest_few": [], "radius_km": 5, "unmet_hard": []})
        rates.assert_not_called()

    def test_negative_or_nonfinite_budget_fails_before_api(self):
        for budget in [-1, float("nan"), float("inf")]:
            with self.subTest(budget=budget), self.assertRaises(ValueError):
                hotels.search_hotels_with_prices("Denver", CHECKIN, CHECKOUT, 2, max_total=budget)
        self.request.assert_not_called()

    def test_malformed_provider_array_is_not_silently_no_results(self):
        self.request.return_value = {"data": {"unexpected": "object"}}
        with self.assertRaises(hotels.LiteAPIError):
            hotels.search_hotels_near(0, 0)

    def test_api_failure_propagates(self):
        self.request.side_effect = hotels.LiteAPIError("API failure")
        with self.assertRaises(hotels.LiteAPIError):
            hotels.get_city_location("Denver")


if __name__ == "__main__":
    unittest.main()
