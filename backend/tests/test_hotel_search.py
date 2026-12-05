import json
import unittest
from datetime import date
from unittest.mock import patch

from planning_fixtures import TRIP, WINDOW_TRIP, assert_contract, state
from services.agent.nodes.hotel_search import hotel_search, pick_hotels, rate_preferences, room_count
from services.agent.state import HotelOptions
from services.liteapi_client import LiteAPIError

NOTHING = {"hotels": [], "priced": 0, "cheapest": None, "cheapest_few": [], "radius_km": 10.0, "unmet_hard": []}


def hotel(hotel_id, total, rating=None, reviews=100, km=1.0, matched=None, missing=None):
    """A priced hotel as search_hotels_with_prices returns it (only the fields the node reads)."""
    found = {"hotel_id": hotel_id, "name": hotel_id.title(), "total_price": total, "per_night": round(total / 4, 2),
             "rating": rating, "review_count": reviews, "distance_km": km,
             "sandbox": True, "fetched_at": "2099-01-01T00:00:00+00:00"}
    if matched is not None:
        found.update(matched_amenities=matched, missing_amenities=missing or [])
    return found


def offer(total, arrive_at, inbound_depart_at=None, tags=()):
    """A shortlisted flight with only the fields hotel_search reads."""
    inbound = {"depart_at": inbound_depart_at} if inbound_depart_at else None
    return {"total_amount": total, "outbound": {"arrive_at": arrive_at}, "inbound": inbound, "tags": list(tags)}


def flights(*shortlist, cheapest_total=None):
    totals = [o["total_amount"] for o in shortlist]
    return {"status": "ok", "shortlist": list(shortlist),
            "cheapest_total": cheapest_total if cheapest_total is not None else min(totals)}


class HotelSearchTests(unittest.TestCase):
    """The hotel search node's inputs: stay dates, rooms and hotel budget, with every fallback.

    The real search (search_hotels_with_prices, then the picks) adds its tests here,
    with LiteAPI mocked.
    """

    def setUp(self):
        searching = patch("services.agent.nodes.hotel_search.search_hotels_with_prices", return_value=NOTHING)
        self.search = searching.start()
        self.addCleanup(searching.stop)

    def run_node(self, constraints, **results):
        result = hotel_search(state(constraints, **results))["hotel_options"]
        assert_contract(self, result, HotelOptions)
        return result

    def stay(self, result):
        return result["checkin"], result["checkout"]

    def test_exact_dates_and_full_budget_without_flights(self):
        result = self.run_node(TRIP)
        self.assertEqual(result["status"], "empty")
        self.assertEqual(self.stay(result), ("2099-03-10", "2099-03-14"))
        self.assertEqual((result["rooms"], result["hotel_budget"]), (2, 900.0))

    def test_window_uses_its_start_plus_nights(self):
        self.assertEqual(self.stay(self.run_node(WINDOW_TRIP)), ("2099-03-01", "2099-03-03"))

    def test_window_with_fixed_return_and_no_nights_keeps_checkout(self):
        trip = {**WINDOW_TRIP, "trip_nights": None, "return_date": "2099-03-15"}
        self.assertEqual(self.stay(self.run_node(trip)), ("2099-03-01", "2099-03-15"))

    def test_window_with_return_and_nights_uses_the_implied_departure(self):
        # With no concrete flights or trends, both user constraints still apply:
        # a 2-night stay returning March 15 starts March 13, not the window's start.
        for back, expected_departure in (("2099-03-03", "2099-03-01"),
                                         ("2099-03-15", "2099-03-13"),
                                         ("2099-04-02", "2099-03-31")):
            with self.subTest(return_date=back):
                trip = {**WINDOW_TRIP, "return_date": back}
                self.assertEqual(self.stay(self.run_node(trip)), (expected_departure, back))

    def test_rooms_are_one_per_two_travelers(self):
        for travelers, rooms in ((1, 1), (2, 1), (3, 2), (4, 2), (9, 5)):
            with self.subTest(travelers=travelers):
                self.assertEqual(room_count(travelers), rooms)

    def test_flights_set_the_dates_and_the_budget(self):
        # The cheapest offer decides: check in on its arrival day, out on its return day
        shortlist = [offer(520.0, "2099-03-11T09:00", "2099-03-15T17:00"),
                     offer(412.5, "2099-03-12T23:40", "2099-03-14T08:00")]
        result = self.run_node(WINDOW_TRIP, flight_offers=flights(*shortlist))
        self.assertEqual(self.stay(result), ("2099-03-12", "2099-03-14"))
        self.assertEqual(result["hotel_budget"], 487.5)

    def test_best_balance_flight_sets_dates_and_budget_over_a_cheaper_far_airport(self):
        # $276 into Houston (3 hours from Austin) vs the recommended $315 into Austin
        far = offer(275.96, "2099-02-12T22:00", "2099-02-17T07:00", tags=["cheapest", "alternative_airport"])
        home = offer(315.13, "2099-02-12T14:00", "2099-02-16T07:00", tags=["fastest", "best_balance"])
        result = self.run_node(WINDOW_TRIP, flight_offers=flights(far, home))
        self.assertEqual(self.stay(result), ("2099-02-12", "2099-02-16"))
        self.assertEqual(result["hotel_budget"], round(WINDOW_TRIP["budget"] - 315.13, 2))

    def test_recommended_offer_id_decides_the_flight(self):
        # flight_search names the offer; its id wins over the tags and the price
        named = {**offer(400.0, "2099-02-13T14:00", "2099-02-18T07:00"), "offer_id": "off_named"}
        tagged = {**offer(315.13, "2099-02-12T14:00", "2099-02-16T07:00", tags=["best_balance"]), "offer_id": "off_tagged"}
        result = self.run_node(WINDOW_TRIP, flight_offers={**flights(tagged, named), "recommended_offer_id": "off_named"})
        self.assertEqual(self.stay(result), ("2099-02-13", "2099-02-18"))
        self.assertEqual(result["hotel_budget"], round(WINDOW_TRIP["budget"] - 400.0, 2))
        # An id that isn't in the shortlist falls back to best_balance
        result = self.run_node(WINDOW_TRIP, flight_offers={**flights(tagged, named), "recommended_offer_id": "off_gone"})
        self.assertEqual(self.stay(result), ("2099-02-12", "2099-02-16"))

    def test_after_midnight_arrival_checks_in_the_night_before(self):
        # Leaves 10:18 pm Feb 12, lands 1:11 am Feb 13: the room is needed from Feb 12
        late = flights(offer(314.24, "2099-02-13T01:11", "2099-02-16T06:04"))
        self.assertEqual(self.stay(self.run_node(WINDOW_TRIP, flight_offers=late)), ("2099-02-12", "2099-02-16"))
        morning = flights(offer(314.24, "2099-02-13T06:00", "2099-02-16T06:04"))
        self.assertEqual(self.stay(self.run_node(WINDOW_TRIP, flight_offers=morning)), ("2099-02-13", "2099-02-16"))

    def test_one_way_flight_uses_arrival_plus_nights(self):
        result = self.run_node({**WINDOW_TRIP, "trip_type": "one_way"},
                               flight_offers=flights(offer(150.0, "2099-03-05T14:00")))
        self.assertEqual(self.stay(result), ("2099-03-05", "2099-03-07"))

    def test_trends_dates_are_used_without_flights(self):
        trends = {"status": "ok", "candidate_dates": [{"depart_date": "2099-03-18", "return_date": "2099-03-20"}]}
        self.assertEqual(self.stay(self.run_node(WINDOW_TRIP, flight_trends=trends)), ("2099-03-18", "2099-03-20"))
        # Flights win over trends: they are the dates the user would actually travel
        result = self.run_node(WINDOW_TRIP, flight_trends=trends,
                               flight_offers=flights(offer(300.0, "2099-03-25T10:00", "2099-03-27T10:00")))
        self.assertEqual(self.stay(result), ("2099-03-25", "2099-03-27"))

    def test_empty_or_skipped_upstream_results_are_ignored(self):
        for status in ("empty", "skipped"):
            with self.subTest(status=status):
                result = self.run_node(TRIP, flight_trends={"status": status, "reason": "x"},
                                       flight_offers={"status": status, "reason": "x", "cheapest_total": 400.0})
                self.assertEqual(self.stay(result), ("2099-03-10", "2099-03-14"))
                self.assertEqual(result["hotel_budget"], 900.0)

    def test_budget_never_goes_below_zero(self):
        result = self.run_node(TRIP, flight_offers=flights(offer(1200.0, "2099-03-10T09:00", "2099-03-14T09:00")))
        self.assertEqual(result["hotel_budget"], 0.0)
        self.search.assert_called_once()
        self.assertIsNone(self.search.call_args.kwargs["max_total"])   # nothing can fit $0: search without a cap

    def test_no_budget_left_still_shows_the_three_cheapest(self):
        self.search.return_value = {**NOTHING, "priced": 4, "hotels": [hotel("c", 400), hotel("a", 200), hotel("d", 500), hotel("b", 300)]}
        result = self.run_node(TRIP, flight_offers=flights(offer(1200.0, "2099-03-10T09:00", "2099-03-14T09:00")))
        self.assertEqual((result["status"], result["over_budget"]), ("ok", True))
        self.assertEqual([(p["role"], p["hotel_id"]) for p in result["picks"]],
                         [("over_budget", "a"), ("over_budget", "b"), ("over_budget", "c")])

    def test_driving_trip_searches_hotels(self):
        self.assertEqual(self.run_node({**TRIP, "mode": "drive"})["status"], "empty")

    def test_no_stay_length_is_skipped(self):
        one_way = {**TRIP, "trip_type": "one_way", "return_date": None}
        result = self.run_node(one_way)
        self.assertEqual(result["status"], "skipped")
        self.assertIn("no stay length", result["reason"])
        # With nights, a one-way trip does get hotels (the rule is the stay length, not trip_type)
        self.assertEqual(self.stay(self.run_node({**one_way, "trip_nights": 3})), ("2099-03-10", "2099-03-13"))

    def test_unresolved_destination_is_skipped(self):
        result = self.run_node({**TRIP, "destination_place": None})
        self.assertEqual((result["status"], result["reason"]), ("skipped", "destination not resolved to a place"))


    # --- The search call and its outcomes ---

    def test_search_gets_the_trip_inputs_and_ok_fills_the_contract(self):
        self.search.return_value = {**NOTHING, "hotels": [hotel("a", 300.0, 8.0, matched=["pool"])], "priced": 4}
        trip = {**TRIP, "mode": "drive", "hotel_amenities": ["parking", "pool"]}
        result = self.run_node(trip)
        args, kwargs = self.search.call_args
        self.assertEqual(args[0].city, "Testville")
        self.assertEqual(args[1:], (date(2099, 3, 10), date(2099, 3, 14), 3, 2))
        self.assertTrue(callable(kwargs.pop("on_progress")))   # the live map's radius rings
        self.assertEqual(kwargs, {"max_total": 900.0, "mode": "drive", "amenities": ["parking", "pool"]})
        self.assertEqual(result["status"], "ok")
        self.assertLessEqual(set(HotelOptions.__annotations__) - {"reason", "preferences_error", "area"}, result.keys())  # all keys when ok
        self.assertNotIn("reason", result)
        self.assertEqual((result["radius_m"], result["sandbox"]), (10_000, True))
        self.assertEqual(result["picks"][0]["matched_amenities"], ["pool"])

    def test_picks_carry_position_and_address_when_known(self):
        located = {**hotel("a", 300.0, 8.0), "latitude": 30.27, "longitude": -97.74, "address": "1 Main St"}
        self.search.return_value = {**NOTHING, "hotels": [located, hotel("b", 400.0, 9.0)], "priced": 2}
        picks = {p["hotel_id"]: p for p in self.run_node(TRIP)["picks"]}
        self.assertEqual((picks["a"]["latitude"], picks["a"]["longitude"], picks["a"]["address"]), (30.27, -97.74, "1 Main St"))
        self.assertNotIn("latitude", picks["b"])  # missing stays missing, never None

    def test_over_budget_names_the_cheapest_price(self):
        # Nothing fits: the cheapest few are shown anyway, marked over budget
        cheap = [hotel("x", 1234.5), hotel("y", 1300.0), hotel("z", 1450.0)]
        self.search.return_value = {**NOTHING, "priced": 30, "cheapest": cheap[0], "cheapest_few": cheap}
        result = self.run_node(TRIP)
        self.assertEqual((result["status"], result["over_budget"]), ("ok", True))
        self.assertNotIn("reason", result)
        self.assertEqual([(p["role"], p["hotel_id"]) for p in result["picks"]],
                         [("over_budget", "x"), ("over_budget", "y"), ("over_budget", "z")])

    def test_unmet_hard_amenity_is_reported(self):
        self.search.return_value = {**NOTHING, "radius_km": 40.0, "unmet_hard": ["pet friendly"]}
        result = self.run_node({**TRIP, "hotel_amenities": ["pet friendly"]})
        self.assertEqual((result["status"], result["unmet_hard"]), ("empty", ["pet friendly"]))
        self.assertEqual(result["reason"], "no hotel lists pet friendly within 40 km")
        self.assertFalse(result["over_budget"])

    def test_nothing_priced_and_api_errors_are_empty_not_crashes(self):
        self.assertIn("no hotels with prices found within 10 km", self.run_node(TRIP)["reason"])
        self.search.side_effect = LiteAPIError("LiteAPI daily call limit reached")
        result = self.run_node(TRIP)
        self.assertEqual(result["status"], "empty")
        self.assertIn("daily call limit", result["reason"])

    # --- The picks ---

    def roles(self, picks):
        return [(pick["role"], pick["hotel_id"]) for pick in picks]

    def test_roles_cheapest_first_and_upscale_spread_across_prices(self):
        hotels = [hotel("motel", 200, 6.0), hotel("value", 240, 7.5), hotel("meh", 260, 6.0),
                  hotel("up1", 300, 8.0), hotel("up1b", 310, 7.9), hotel("up2", 400, 8.5),
                  hotel("up2b", 420, 8.0), hotel("up3", 550, 9.0), hotel("up3b", 560, 8.6)]
        picks, floor = pick_hotels(hotels)
        self.assertEqual(self.roles(picks), [("cheapest", "motel"), ("better_value", "value"),
                                             ("upscale", "up1"), ("upscale", "up2"), ("upscale", "up3"),
                                             # then the rest for "Show all", cheapest first
                                             ("more", "meh"), ("more", "up1b"), ("more", "up2b"), ("more", "up3b")])
        self.assertFalse(floor)

    def test_cheapest_prefers_a_hotel_rated_5_or_more(self):
        picks, _ = pick_hotels([hotel("dive", 100, 3.9), hotel("ok", 120, 6.0)])
        self.assertEqual(picks[0]["hotel_id"], "ok")
        # ...but with no rated hotel, the cheapest one still gets picked
        picks, _ = pick_hotels([hotel("dive", 100, 3.9), hotel("dive2", 110, 4.2)])
        self.assertEqual(self.roles(picks)[0], ("cheapest", "dive"))

    def test_ratings_with_few_reviews_are_not_trusted(self):
        # "lucky" is rated 9.5 by 4 guests: it counts as unrated, so not a better value
        picks, _ = pick_hotels([hotel("base", 200, 7.0), hotel("lucky", 210, 9.5, reviews=4)])
        self.assertEqual(self.roles(picks), [("cheapest", "base")])

    def test_other_picks_fill_up_to_three_when_nothing_beats_the_cheapest(self):
        # The cheapest is also the best: two more hotels that fit the budget are still shown
        best = hotel("best", 300, 9.5)
        picks, _ = pick_hotels([best, hotel("b", 320, 7.0), hotel("c", 350, 6.5), hotel("d", 400, 6.0)])
        self.assertEqual(self.roles(picks), [("cheapest", "best"), ("other", "b"), ("other", "c"), ("more", "d")])
        # Never a hotel the cheapest rule passed over: cheaper but rated under 5
        picks, _ = pick_hotels([hotel("dive", 250, 3.0), best, hotel("b", 320, 7.0)])
        self.assertEqual(self.roles(picks), [("cheapest", "best"), ("other", "b")])
        # Real picks come first: other only fills what's left
        picks, _ = pick_hotels([hotel("base", 200, 6.0), hotel("pricey", 260, 9.0), hotel("plain", 270, 5.5)])
        self.assertEqual(self.roles(picks), [("cheapest", "base"), ("upscale", "pricey"), ("other", "plain")])

    def test_more_picks_stop_at_ten_and_take_the_best_of_the_rest(self):
        hotels = [hotel(f"h{i:02}", 200 + i * 10, 6.0 + (i % 4) * 0.5) for i in range(20)]
        picks, _ = pick_hotels(hotels)
        self.assertEqual(len(picks), 10)
        top = [p for p in picks if p["role"] != "more"]
        more = [p for p in picks if p["role"] == "more"]
        self.assertEqual(picks, top + more)   # the picks first, then more
        self.assertEqual([p["total_price"] for p in more], sorted(p["total_price"] for p in more))
        chosen = {p["hotel_id"] for p in picks}
        best_left = max((h["rating"] for h in hotels if h["hotel_id"] not in chosen), default=0)
        self.assertTrue(all(p["rating"] >= best_left for p in more))

    def test_better_value_stays_close_to_the_cheapest_price(self):
        picks, _ = pick_hotels([hotel("base", 200, 6.0), hotel("pricey", 260, 9.0)])
        self.assertEqual(self.roles(picks), [("cheapest", "base"), ("upscale", "pricey")])  # 30% more

    def test_soft_amenities_count_toward_better_value(self):
        picks, _ = pick_hotels([hotel("base", 200, 7.0, matched=[]),
                                hotel("pool+gym", 220, 7.0, matched=["pool", "gym"])])
        self.assertEqual(self.roles(picks)[1], ("better_value", "pool+gym"))

    def test_rating_floor_applies_only_to_large_pools(self):
        many = [hotel(f"low{i}", 100 + i, 4.0) for i in range(30)] + [hotel(f"ok{i}", 200 + i, 7.0) for i in range(20)]
        picks, floor = pick_hotels(many)
        self.assertTrue(floor)
        self.assertTrue(all(pick["rating"] >= 5 for pick in picks))
        self.assertEqual(pick_hotels(many[:49])[1], False)

    def test_no_hotels_no_picks(self):
        self.assertEqual(pick_hotels([]), ([], False))


class HotelPreferenceTests(unittest.TestCase):
    """The preference step: one mocked AI call rates hotels against hotel_preferences."""

    def setUp(self):
        for target, value in (("facility_names", {107: "Free WiFi", 900: "Kitchenette"}),
                              ("search_hotels_with_prices", NOTHING)):
            patcher = patch(f"services.agent.nodes.hotel_search.{target}", return_value=value)
            setattr(self, target, patcher.start())
            self.addCleanup(patcher.stop)
        generating = patch("services.agent.nodes.hotel_search.generate")
        self.generate = generating.start()
        self.addCleanup(generating.stop)

    def reply(self, *fits):
        self.generate.return_value = json.dumps({"fits": [dict(zip(("hotel_id", "fit", "why"), f)) for f in fits]})

    def found(self, *hotels):
        self.search_hotels_with_prices.return_value = {**NOTHING, "hotels": list(hotels), "priced": len(hotels)}

    def run_node(self, constraints, model="claude-test"):
        result = hotel_search({**state(constraints), **({"model": model} if model else {})})["hotel_options"]
        assert_contract(self, result, HotelOptions)
        return result

    def test_the_ai_sees_the_wishes_and_facility_names_and_bad_replies_are_dropped(self):
        hotels = [{**hotel("near", 200, 7.0), "facility_ids": [107, 900, 5]}, hotel("far", 210, 7.0, km=12.0)]
        self.reply(("near", "good", "1 km from the center"), ("ghost", "good", "x"), ("far", "great", "x"))
        rated = rate_preferences("claude-test", "near downtown, kitchen", hotels)
        self.assertEqual(rated, {"near": {"preference_fit": "good", "preference_why": "1 km from the center"}})
        model, _, context = self.generate.call_args.args
        sent = json.loads(context)
        self.assertEqual((model, sent["preferences"]), ("claude-test", "near downtown, kitchen"))
        self.assertEqual(sent["hotels"][0]["facilities"], ["Free WiFi", "Kitchenette"])
        self.assertNotIn("facility_ids", sent["hotels"][0])

    def test_a_fitting_hotel_becomes_the_better_value_pick(self):
        self.found(hotel("base", 200, 7.0, km=9.0), hotel("downtown", 220, 7.0, km=0.8))
        self.reply(("downtown", "good", "0.8 km from the center"))
        result = self.run_node({**TRIP, "hotel_preferences": "near downtown"})
        self.assertTrue(result["preferences_used"])
        self.assertEqual([(p["role"], p["hotel_id"]) for p in result["picks"]],
                         [("cheapest", "base"), ("better_value", "downtown")])
        self.assertEqual((result["picks"][1]["preference_fit"], result["picks"][1]["preference_why"]),
                         ("good", "0.8 km from the center"))
        self.assertNotIn("preference_fit", result["picks"][0])

    def test_no_ai_call_without_preferences_hotels_or_model(self):
        self.found(hotel("base", 200, 7.0))
        self.assertFalse(self.run_node(TRIP)["preferences_used"])
        self.run_node({**TRIP, "hotel_preferences": "quiet"}, model=None)
        self.found()
        self.run_node({**TRIP, "hotel_preferences": "quiet"})
        self.generate.assert_not_called()

    def test_a_failed_ai_call_keeps_the_code_picks(self):
        self.found(hotel("base", 200, 7.0))
        self.generate.side_effect = RuntimeError("Rate limited by the Anthropic API. Try again shortly.")
        result = self.run_node({**TRIP, "hotel_preferences": "near downtown"})
        self.assertEqual((result["status"], result["preferences_used"]), ("ok", False))
        self.assertIn("Rate limited", result["preferences_error"])

    def test_facility_names_failing_still_rates_location(self):
        self.facility_names.side_effect = LiteAPIError("daily limit reached")
        self.reply()
        self.assertEqual(rate_preferences("m", "central", [{**hotel("a", 100), "facility_ids": [107]}]), {})
        self.assertEqual(json.loads(self.generate.call_args.args[2])["hotels"][0]["facilities"], [])

class HotelAreaTests(unittest.TestCase):
    """hotel_area: search around the named place, else the city center with the reason recorded."""

    PIER = {"status": "found", "name": "Santa Monica Pier", "latitude": 34.0094, "longitude": -118.4973,
            "km_from_center": 24.0}

    def setUp(self):
        patchers = {"find_area": patch("services.agent.nodes.hotel_search.find_area", return_value=self.PIER),
                    "search": patch("services.agent.nodes.hotel_search.search_hotels_with_prices")}
        for name, patcher in patchers.items():
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    def run_node(self, constraints):
        result = hotel_search(state(constraints))["hotel_options"]
        assert_contract(self, result, HotelOptions)
        return result

    def centers(self):
        return [(call.args[0], call.kwargs.get("near_area", False)) for call in self.search.call_args_list]

    def test_the_search_is_centered_on_the_place_found(self):
        self.search.return_value = {**NOTHING, "hotels": [hotel("beach", 400.0, 8.0, km=0.6)], "radius_km": 3.0}
        result = self.run_node({**TRIP, "hotel_area": "Santa Monica Pier, Santa Monica, CA"})
        self.find_area.assert_called_once_with("Santa Monica Pier, Santa Monica, CA", 40.0, -88.0, "IL")
        self.assertEqual(self.centers(), [({"latitude": 34.0094, "longitude": -118.4973}, True)])
        self.assertEqual(result["area"], {"query": "Santa Monica Pier, Santa Monica, CA", "status": "used",
                                          "name": "Santa Monica Pier", "km_from_city_center": 24.0,
                                          "latitude": 34.0094, "longitude": -118.4973})
        self.assertEqual((result["status"], result["radius_m"]), ("ok", 3000))

    def test_the_preference_ai_hears_where_distances_are_from(self):
        self.search.return_value = {**NOTHING, "hotels": [hotel("beach", 400.0, 8.0, km=0.6)]}
        with patch("services.agent.nodes.hotel_search.rate_preferences", return_value={}) as rate:
            hotel_search({**state({**TRIP, "hotel_area": "Santa Monica Pier, Santa Monica, CA",
                                   "hotel_preferences": "walk to the pier"}), "model": "m"})
            self.assertEqual(rate.call_args.args[3], "Santa Monica Pier")
            self.find_area.return_value = {**self.PIER, "status": "not_found", "name": None}
            hotel_search({**state({**TRIP, "hotel_area": "Santa Monica Pier, Santa Monica, CA",
                                   "hotel_preferences": "walk to the pier"}), "model": "m"})
            self.assertEqual(rate.call_args.args[3], "the city center")

    def test_events_show_the_area_its_rings_then_the_city_fallback(self):
        def search(center, *args, on_progress=None, near_area=False, **kwargs):
            for radius in ((3.0, 8.0) if near_area else (10.0,)):
                on_progress({"radius_km": radius, "status": "searching"})
                on_progress({"radius_km": radius, "status": "done", "listed": 4, "priced": 4, "fit": 0})
            if near_area:
                return {**NOTHING, "priced": 4, "cheapest": hotel("ritz", 2000.0)}
            return {**NOTHING, "hotels": [{**hotel("downtown", 300.0, 7.0), "latitude": 40.01, "longitude": -88.01}]}
        self.search.side_effect = search
        events = []
        with patch("services.agent.nodes.hotel_search.emit", side_effect=lambda event_type, **fields: events.append({"type": event_type, **fields})):
            self.run_node({**TRIP, "hotel_area": "Santa Monica Pier, Santa Monica, CA"})
        self.assertEqual(events[0], {"type": "stage", "status": "started"})
        self.assertEqual([(e["source"], e["name"], e.get("because")) for e in events if e["type"] == "hotel_center"],
                         [("area", "Santa Monica Pier", None), ("city", "Testville, IL", "over_budget")])
        self.assertEqual([(e["radius_km"], e["status"]) for e in events if e["type"] == "hotel_ring"],
                         [(3.0, "searching"), (3.0, "done"), (8.0, "searching"), (8.0, "done"),
                          (10.0, "searching"), (10.0, "done")])
        says = [e["text"] for e in events if e["type"] == "say"]
        self.assertIn("Few hotels fit within 3 km; widening to 8 km.", says)
        self.assertIn("Nothing near Santa Monica Pier fits the budget, so looking near the city center.", says)
        self.assertFalse(any("within 8 km; widening to 10" in text for text in says))   # a new center, not a wider ring
        picks = next(e for e in events if e["type"] == "hotels")["picks"]
        self.assertEqual((picks[0]["hotel_id"], picks[0]["lat"], picks[0]["lon"]), ("downtown", 40.01, -88.01))

    def test_nothing_near_the_place_falls_back_to_the_city_center(self):
        city = {**NOTHING, "hotels": [hotel("downtown", 300.0, 7.0)]}
        for near, status in (({**NOTHING, "priced": 9, "cheapest": hotel("ritz", 2000.0)}, "over_budget"),
                             (NOTHING, "no_hotels")):
            with self.subTest(status):
                self.search.reset_mock()
                self.search.side_effect = [near, city]
                result = self.run_node({**TRIP, "hotel_area": "Santa Monica Pier, Santa Monica, CA"})
                self.assertEqual([near_area for _, near_area in self.centers()], [True, False])
                self.assertEqual(self.centers()[1][0].city, "Testville")
                self.assertEqual((result["area"]["status"], result["picks"][0]["hotel_id"]), (status, "downtown"))

    def test_a_place_not_found_too_far_or_failing_uses_the_city_center(self):
        self.search.return_value = {**NOTHING, "hotels": [hotel("downtown", 300.0, 7.0)]}
        outcomes = {"not_found": {**self.PIER, "status": "not_found", "name": None, "km_from_center": None},
                    "too_far": {**self.PIER, "status": "too_far", "km_from_center": 3600.0},
                    "lookup_failed": LiteAPIError("LiteAPI GET /data/places returned HTTP 429")}
        for status, outcome in outcomes.items():
            with self.subTest(status):
                self.search.reset_mock()
                self.find_area.side_effect = outcome if isinstance(outcome, Exception) else None
                self.find_area.return_value = outcome
                result = self.run_node({**TRIP, "hotel_area": "Times Square, New York, NY"})
                self.assertEqual(result["area"]["status"], status)
                self.assertEqual([near_area for _, near_area in self.centers()], [False])
                self.assertEqual(result["status"], "ok")

    def test_no_lookup_without_an_area(self):
        self.search.return_value = NOTHING
        self.assertNotIn("area", self.run_node(TRIP))
        self.find_area.assert_not_called()


if __name__ == "__main__":
    unittest.main()
