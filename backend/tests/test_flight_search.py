from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import os
import unittest
from unittest.mock import call, patch

from planning_fixtures import TRIP as BASE_TRIP, WINDOW_TRIP as BASE_WINDOW_TRIP, assert_contract, state

with patch.dict(os.environ, {
    "SECRET_KEY": "test-only", "DATABASE_URL": "sqlite://", "DEBUG": "false",
}):
    from services.agent.nodes import flight_search as fs
    from services.agent.nodes.flight_search import MAX_SEARCHES_PER_TRIP, flight_search
    from services.agent.nodes.hotel_search import hotel_search
    from services.agent.state import FlightOffers, Place
    from services.duffel_client import DuffelError, DuffelSearchBlocked
    from services.flight_service import _parse_offer, _search_offers


TRIP = {**BASE_TRIP,
        "origin_place": {**BASE_TRIP["origin_place"], "airports": ["ORD"]},
        "destination_place": {**BASE_TRIP["destination_place"], "airports": ["JFK"]}}
WINDOW_TRIP = {**BASE_WINDOW_TRIP,
               "origin_place": TRIP["origin_place"], "destination_place": TRIP["destination_place"]}


FULL_TRENDS = {"status": "ok", "search_airports": {
    # main, own, alternative, near miss on each side
    "origin": ["ORD", "MDW", "MKE", "RFD"], "destination": ["JFK", "LGA", "EWR", "HPN"],
}, "options": [{"side": "departure", "airports": ["MKE"], "suggested": True},
               {"side": "departure", "airports": ["RFD"], "suggested": False},
               {"side": "arrival", "airports": ["EWR"], "suggested": True},
               {"side": "arrival", "airports": ["HPN"], "suggested": False}]}
PRIORITY_ORDER = [
    ("ORD", "JFK", "home"), ("ORD", "LGA", "home"), ("MDW", "JFK", "home"), ("MDW", "LGA", "home"),
    ("MKE", "JFK", "alternative"), ("ORD", "EWR", "alternative"), ("MKE", "EWR", "alternative"),
    ("RFD", "JFK", "near_miss"), ("ORD", "HPN", "near_miss"),
]


class FlightSearchTests(unittest.TestCase):
    """Offline orchestration: input selection, guarded searches, and result contracts."""

    def setUp(self):
        self.now = datetime(2099, 2, 1, 12, tzinfo=timezone.utc)
        clock = patch("services.agent.nodes.flight_search.datetime", wraps=datetime)
        self.clock = clock.start()
        self.clock.now.return_value = self.now
        self.addCleanup(clock.stop)
        positions = patch("services.agent.nodes.flight_search.airport_positions",
                          side_effect=lambda codes: {code: [-87.9, 41.98] for code in codes})
        self.positions = positions.start()
        self.addCleanup(positions.stop)
        search = patch("services.agent.nodes.flight_search._search_offers", return_value=[])
        self.search = search.start()
        self.addCleanup(search.stop)
        outbound = {
            "duration": "PT2H10M", "segments": [{
                "origin": {"iata_code": "ORD", "time_zone": "America/Chicago"},
                "destination": {"iata_code": "JFK", "time_zone": "America/New_York"},
                "departing_at": "2099-03-10T08:00:00", "arriving_at": "2099-03-10T11:10:00",
                "operating_carrier": {"name": "American Airlines"},
            }],
        }
        inbound = deepcopy(outbound)
        inbound["segments"][0].update(
            origin={"iata_code": "JFK", "time_zone": "America/New_York"},
            destination={"iata_code": "ORD", "time_zone": "America/Chicago"},
            departing_at="2099-03-14T08:00:00", arriving_at="2099-03-14T09:10:00",
        )
        self.raw_offer = {
            "id": "off_example", "total_amount": "420.00", "total_currency": "USD",
            "expires_at": "2099-02-01T12:30:00Z", "slices": [outbound, inbound],
        }
        self.offer = _parse_offer(self.raw_offer, 3, now=self.now)

    def offer_from(self, origin, amount, offer_id):
        """self.offer from another origin airport at another price."""
        offer = deepcopy(self.offer)
        offer.update(offer_id=offer_id, total_amount=amount, per_person=round(amount / 3, 2))
        offer["outbound"]["origin"] = offer["inbound"]["destination"] = origin
        return offer

    def run_node(self, constraints, **results):
        result = flight_search(state(constraints, **results))["flight_offers"]
        assert_contract(self, result, FlightOffers)
        return result

    def test_flying_trip_returns_a_contract_result(self):
        result = self.run_node(TRIP)
        self.assertEqual(result["status"], "empty")
        self.assertEqual(result["searches_made"], 1)
        self.assertEqual(result["shortlist"], [])
        self.assertIsNone(result["cheapest_total"])
        self.assertEqual(result["fetched_at"], "2099-02-01T12:00:00+00:00")

    def test_driving_trip_is_skipped(self):
        result = self.run_node({**TRIP, "mode": "drive"})
        self.assertEqual((result["status"], result["reason"]), ("skipped", "not a flying trip"))
        self.search.assert_not_called()

    def test_unresolved_place_is_skipped(self):
        self.assertEqual(self.run_node({**TRIP, "destination_place": None})["status"], "skipped")
        self.search.assert_not_called()

    def test_runs_without_a_trends_result(self):
        # The fallback rule: a missing, skipped or empty trends result never stops the search
        for trends in (None, {"status": "skipped", "reason": "x"}, {"status": "empty", "reason": "x"}):
            with self.subTest(trends=trends):
                self.search.reset_mock()
                results = {} if trends is None else {"flight_trends": trends}
                self.assertEqual(self.run_node(TRIP, **results)["status"], "empty")
                self.search.assert_called_once_with(
                    "ORD", "JFK", date(2099, 3, 10), 3, return_date=date(2099, 3, 14),
                    max_connections=None, from_alternative_airport=False,
                )

    def test_success_returns_real_shortlist_and_cheapest_total(self):
        self.search.return_value = [self.offer]
        result = self.run_node({**TRIP, "max_connections": 0})
        self.assertEqual(result["status"], "ok")
        self.assertNotIn("reason", result)
        self.assertEqual(result["cheapest_total"], 420.0)
        self.assertEqual(result["shortlist"][0]["per_person"], 140.0)
        self.assertEqual(result["shortlist"][0]["tags"], ["cheapest", "fastest", "best_balance"])
        # Duffel is searched with no stop limit; the limit is applied to the shortlist
        self.assertIsNone(self.search.call_args.kwargs["max_connections"])
        self.assertFalse(result["stops_relaxed"])
        # The one offer everything else follows (best_balance here, as the only offer)
        self.assertEqual(result["recommended_offer_id"], result["shortlist"][0]["offer_id"])
        # Every shortlisted airport gets a map position
        self.assertEqual(set(result["airports"]), {"ORD", "JFK"})
        self.assertEqual(self.positions.call_args.args[0], {"ORD", "JFK"})

    def test_trends_airports_are_deduplicated_and_alternatives_are_marked(self):
        trends = {"status": "ok", "search_airports": {
            "origin": [" ord ", "ORD", "MDW", "MKE"], "destination": ["JFK", "EWR", "EWR"],
        }, "options": [{"side": "departure", "airports": ["MKE"]},
                       {"side": "arrival", "airports": ["EWR"]}]}
        result = self.run_node(TRIP, flight_trends=trends)
        pairs = [((item.args[0], item.args[1]), item.kwargs["from_alternative_airport"])
                 for item in self.search.call_args_list]
        # Alternatives are tried against the other side's main airport only (not MDW -> EWR)
        self.assertEqual(pairs, [(("ORD", "JFK"), False), (("MDW", "JFK"), False),
                                 (("MKE", "JFK"), True), (("ORD", "EWR"), True), (("MKE", "EWR"), True)])
        self.assertEqual(result["searches_made"], 5)

    def test_exact_date_searches_every_route_once_in_priority_order(self):
        result = self.run_node(TRIP, flight_trends=FULL_TRENDS)
        self.assertEqual([(item.args[0], item.args[1], item.kwargs["from_alternative_airport"])
                          for item in self.search.call_args_list],
                         [(o, d, kind != "home") for o, d, kind in PRIORITY_ORDER])
        self.assertEqual([(log["origin"], log["destination"], log["kind"]) for log in result["searches"]],
                         PRIORITY_ORDER)
        self.assertTrue(all(item.args[2] == date(2099, 3, 10) for item in self.search.call_args_list))
        self.assertEqual(result["reason"], "no usable flight offers found")  # all 9 fit in the cap

    def test_hub_routes_come_after_alternatives_and_before_alternative_pairs(self):
        trends = {"status": "ok", "search_airports": {"origin": ["CMI", "PIA", "ORD"], "destination": ["DEN"]},
                  "options": [{"side": "departure", "airports": ["PIA"], "suggested": True, "kind": "alternative"},
                              {"side": "departure", "airports": ["ORD", "MDW"], "suggested": False, "kind": "hub"}]}
        result = self.run_node(TRIP, flight_trends=trends)
        self.assertEqual([(log["origin"], log["destination"], log["kind"]) for log in result["searches"]],
                         [("CMI", "DEN", "home"), ("PIA", "DEN", "alternative"), ("ORD", "DEN", "hub")])
        self.assertEqual([item.kwargs["from_alternative_airport"] for item in self.search.call_args_list],
                         [False, True, True])

    def test_offers_carry_the_drive_to_and_from_the_airports(self):
        trends = {"status": "ok", "search_airports": {"origin": ["ORD", "MKE"], "destination": ["JFK"]},
                  "options": [{"side": "departure", "airports": ["MKE"], "suggested": False, "kind": "hub"}],
                  "drive_minutes": {"origin": {"ORD": 20, "MKE": 120}, "destination": {"JFK": 30}}}
        self.search.side_effect = lambda origin, *args, **kwargs: [
            self.offer_from(origin, 420.0, f"off_{origin}")]
        result = self.run_node(TRIP, flight_trends=trends)
        drive = {offer["outbound"]["origin"]: offer["metrics"]["drive_min"] for offer in result["shortlist"]}
        # Both ends, both ways: (20 + 30) x 2 and (120 + 30) x 2
        self.assertEqual(drive, {"ORD": 100, "MKE": 300})
        fastest = next(offer for offer in result["shortlist"] if "fastest" in offer["tags"])
        self.assertEqual(fastest["outbound"]["origin"], "ORD")

    def test_without_drive_minutes_offers_have_no_drive_time(self):
        self.search.return_value = [self.offer]
        result = self.run_node(TRIP, flight_trends={**FULL_TRENDS, "drive_minutes": "bad"})
        self.assertNotIn("drive_min", result["shortlist"][0]["metrics"])

    def test_events_track_each_search_and_the_pick(self):
        trends = {"status": "ok", "search_airports": {"origin": ["ORD", "MKE"], "destination": ["JFK"]},
                  "options": [{"side": "departure", "airports": ["MKE"], "suggested": False, "kind": "hub"}]}
        def found(origin, *args, **kwargs):
            if origin == "MKE":
                raise DuffelError("Duffel timed out")
            return [self.offer_from(origin, 420.0, f"off_{origin}")]
        self.search.side_effect = found
        events = []
        with patch("services.agent.nodes.flight_search.emit", side_effect=lambda event_type, **fields: events.append({"type": event_type, **fields})):
            result = self.run_node(TRIP, flight_trends=trends)
        searches = [e for e in events if e["type"] == "flight_search"]
        self.assertEqual([(e["id"], e["status"]) for e in searches],
                         [("s1", "started"), ("s1", "done"), ("s2", "started"), ("s2", "failed")])
        self.assertEqual((searches[0]["from"], searches[0]["to"], searches[0]["kind"]), ("ORD", "JFK", "home"))
        self.assertEqual((searches[1]["offers"], searches[1]["cheapest"]), (1, 420.0))
        self.assertEqual(searches[3]["error"], "Duffel timed out")
        pick = next(e for e in events if e["type"] == "flight_pick")
        self.assertEqual((pick["offer_id"], pick["stops"]), (result["recommended_offer_id"], 0))
        self.assertNotIn("airports", [e["type"] for e in events])   # trends already sent them

    def test_without_trends_the_airports_are_sent_for_the_map(self):
        events = []
        with patch("services.agent.nodes.flight_search.emit", side_effect=lambda event_type, **fields: events.append({"type": event_type, **fields})):
            self.run_node(TRIP)
        self.assertEqual([(e["side"], [a["code"] for a in e["airports"]], e["airports"][0]["role"])
                          for e in events if e["type"] == "airports"],
                         [("origin", ["ORD"], "home"), ("destination", ["JFK"], "home")])
        self.assertEqual([e["status"] for e in events if e["type"] == "flight_search"], ["started", "empty"])

    def test_hub_offers_are_always_kept(self):
        trends = {"status": "ok", "search_airports": {"origin": ["ORD", "MKE"], "destination": ["JFK"]},
                  "options": [{"side": "departure", "airports": ["MKE"], "suggested": False, "kind": "hub"}]}
        self.search.side_effect = lambda origin, *args, **kwargs: [
            self.offer_from(origin, 500.0 if origin == "MKE" else 420.0, f"off_{origin}")]
        result = self.run_node(TRIP, flight_trends=trends)
        self.assertEqual(sorted(offer["outbound"]["origin"] for offer in result["shortlist"]), ["MKE", "ORD"])

    def test_without_a_home_airport_the_hub_is_searched_first_and_logged_as_hub(self):
        # Portsmouth, NH: no searchable home airport, so Boston leads and keeps its real kind
        trends = {"status": "ok", "search_airports": {"origin": ["BOS", "HVN"], "destination": ["JFK"]},
                  "options": [{"side": "departure", "airports": ["BOS"], "suggested": False, "kind": "hub"},
                              {"side": "departure", "airports": ["HVN"], "suggested": True, "kind": "alternative"}]}
        result = self.run_node(TRIP, flight_trends=trends)
        self.assertEqual([(log["origin"], log["kind"]) for log in result["searches"]],
                         [("BOS", "hub"), ("HVN", "alternative")])

    def test_an_alternative_is_never_logged_as_home(self):
        trends = {"status": "ok", "search_airports": {"origin": ["HVN"], "destination": ["JFK"]},
                  "options": [{"side": "departure", "airports": ["HVN"], "suggested": True}]}
        result = self.run_node(TRIP, flight_trends=trends)
        self.assertEqual([(log["origin"], log["kind"]) for log in result["searches"]], [("HVN", "alternative")])
        self.assertTrue(self.search.call_args.kwargs["from_alternative_airport"])

    def with_stops(self, amount, stops, offer_id, carriers=None):
        """self.offer at another price, with this many stops (and carriers) on the way out."""
        offer = deepcopy(self.offer)
        offer.update(offer_id=offer_id, total_amount=amount, per_person=round(amount / 3, 2))
        offer["outbound"]["stops"] = stops
        if carriers:
            offer["outbound"]["carriers"] = offer["inbound"]["carriers"] = carriers
        return offer

    def test_the_stop_limit_keeps_only_offers_within_it(self):
        self.search.return_value = [self.with_stops(300.0, 1, "one_stop"), self.with_stops(420.0, 0, "nonstop")]
        result = self.run_node({**TRIP, "max_connections": 0})
        self.assertEqual([offer["offer_id"] for offer in result["shortlist"]], ["nonstop"])
        self.assertFalse(result["stops_relaxed"])

    def test_no_offer_within_the_stop_limit_relaxes_it_to_the_fewest_stops(self):
        # Boston -> Detroit "nonstop only" found nothing on Duffel; the 1-stop offers are shown, labeled
        self.search.return_value = [self.with_stops(300.0, 1, "one_stop"), self.with_stops(250.0, 2, "two_stops")]
        result = self.run_node({**TRIP, "max_connections": 0})
        self.assertEqual((result["status"], result["stops_relaxed"]), ("ok", True))
        self.assertEqual([offer["offer_id"] for offer in result["shortlist"]], ["one_stop"])
        self.assertNotIn("stops_relaxed", self.run_node(TRIP))   # no limit, nothing to relax

    def test_dates_are_chosen_from_offers_within_the_stop_limit(self):
        trends = {"status": "ok", "search_airports": {"origin": ["ORD", "MKE"], "destination": ["JFK"]},
                  "options": [{"side": "departure", "airports": ["MKE"], "suggested": True}]}

        def search(origin, destination, depart, *args, **kwargs):
            if depart == date(2099, 3, 3):   # a cheap 1-stop, an expensive nonstop
                return [self.with_stops(200.0, 1, "cheap_stop"), self.with_stops(500.0, 0, "pricey_nonstop")]
            return [self.with_stops(300.0, 0, f"nonstop_{depart.day}")]

        self.search.side_effect = search
        self.run_node({**WINDOW_TRIP, "max_connections": 0}, flight_trends=trends)
        tried = [item.args[:3] for item in self.search.call_args_list]
        self.assertEqual(tried[3], ("MKE", "JFK", date(2099, 3, 17)))   # widened on the nonstop date

    def coverage_trends(self, share=0.781):
        return {"status": "ok", "search_airports": {"origin": ["BOS"], "destination": ["DTW"]},
                "home": {"route": "Boston, MA → Detroit, MI", "largest_carrier": "DL", "largest_share": share},
                "options": []}

    def test_a_missing_largest_airline_is_noted_with_links(self):
        self.search.return_value = [self.with_stops(300.0, 1, "aa", carriers=["American Airlines"])]
        result = self.run_node(TRIP, flight_trends=self.coverage_trends())
        note, = result["coverage"]
        self.assertEqual((note["route"], note["airports"], note["airline"], note["market_share"], note["offers_found"]),
                         ("Boston, MA → Detroit, MI", "BOS → DTW", "Delta Air Lines", 0.781, 1))
        self.assertEqual(note["airline_url"], "https://www.delta.com")
        self.assertTrue(note["google_flights_url"].startswith("https://www.google.com/travel/flights?q=Flights%20from%20BOS%20to%20DTW%20on%202099-03-10%20through%202099-03-14"))

    def test_no_note_when_the_airline_is_found_small_or_the_search_failed(self):
        self.search.return_value = [self.with_stops(300.0, 0, "dl", carriers=["Delta Air Lines"])]
        self.assertEqual(self.run_node(TRIP, flight_trends=self.coverage_trends())["coverage"], [])
        self.search.return_value = []
        self.assertEqual(self.run_node(TRIP, flight_trends=self.coverage_trends(share=0.2))["coverage"], [])
        self.search.side_effect = DuffelError("Duffel timed out")
        self.assertEqual(self.run_node(TRIP, flight_trends=self.coverage_trends())["coverage"], [])

    def test_no_note_when_no_airline_had_offers(self):
        # Zero offers (dates not on sale, no service that day) says nothing about one airline
        self.search.return_value = []
        self.assertEqual(self.run_node(TRIP, flight_trends=self.coverage_trends())["coverage"], [])

    def test_trips_past_the_sales_horizon_are_not_searched(self):
        # The clock is 2099-02-01; sales are open through about 2099-12-28
        far = {**TRIP, "depart_date": "2100-01-10", "return_date": "2100-01-14"}
        events = []
        with patch("services.agent.nodes.flight_search.emit",
                   side_effect=lambda event_type, **fields: events.append({"type": event_type, **fields})):
            result = self.run_node(far)
        self.search.assert_not_called()
        self.assertEqual((result["status"], result["reason"]), ("empty", fs.TOO_FAR_AHEAD))
        self.assertIn("this far ahead", next(e["text"] for e in events if e["type"] == "say"))
        # The return counts: leaving inside the window but back after it is still too far
        late_return = {**TRIP, "depart_date": "2099-12-20", "return_date": "2100-01-03"}
        self.assertEqual(self.run_node(late_return)["reason"], fs.TOO_FAR_AHEAD)
        self.search.assert_not_called()

    def test_a_window_past_the_horizon_searches_only_the_dates_on_sale(self):
        window = {**WINDOW_TRIP, "flexible_start": "2099-12-01", "flexible_end": "2100-01-31", "trip_nights": 2}
        self.run_node(window)
        departed = {item.args[2] for item in self.search.call_args_list}
        self.assertTrue(departed)
        self.assertTrue(all(day + timedelta(days=2) <= date(2099, 12, 28) for day in departed), departed)

    def test_cap_cuts_the_lowest_priority_routes_first(self):
        result = self.run_node(WINDOW_TRIP, flight_trends=FULL_TRENDS)
        self.assertEqual(result["searches_made"], MAX_SEARCHES_PER_TRIP)
        self.assertEqual(self.search.call_count, 10)
        tried = [(item.args[0], item.args[1]) for item in self.search.call_args_list]
        # 3 probes on the main route, then the 7 next routes; ORD -> HPN is cut
        self.assertEqual(tried[:3], [("ORD", "JFK")] * 3)
        self.assertEqual(tried[3:], [(o, d) for o, d, _ in PRIORITY_ORDER[1:8]])
        self.assertEqual(result["reason"], "per-trip search limit reached")

    def test_window_probes_dates_then_widens_on_the_best_date_then_tries_neighbours(self):
        trends = {"status": "ok", "search_airports": {
            "origin": ["ORD", "MKE"], "destination": ["JFK", "EWR"],
        }, "options": [{"side": "departure", "airports": ["MKE"]},
                       {"side": "arrival", "airports": ["EWR"]}]}
        for offers, expected_status in (([], "empty"), ([self.offer], "ok")):
            with self.subTest(status=expected_status):
                self.search.reset_mock()
                self.search.return_value = offers
                result = self.run_node(WINDOW_TRIP, flight_trends=trends)
                self.assertEqual(result["status"], expected_status)
                tried = [item.args[:3] for item in self.search.call_args_list]
                self.assertEqual(tried[:6], [
                    ("ORD", "JFK", date(2099, 3, 3)),
                    ("ORD", "JFK", date(2099, 3, 17)),
                    ("ORD", "JFK", date(2099, 3, 31)),
                    ("MKE", "JFK", date(2099, 3, 3)),
                    ("ORD", "EWR", date(2099, 3, 3)),
                    ("MKE", "EWR", date(2099, 3, 3)),
                ])
                if offers:
                    # Equal prices: the main route and the earliest date win; then its neighbours
                    self.assertEqual(tried[6:], [("ORD", "JFK", date(2099, 3, 2)),
                                                 ("ORD", "JFK", date(2099, 3, 4))])
                    self.assertEqual(result["cheapest_total"], 420.0)
                else:
                    # Nothing found: the safety net tries the other routes on the other dates, up to the cap
                    self.assertEqual(tried[6:], [("MKE", "JFK", date(2099, 3, 17)), ("ORD", "EWR", date(2099, 3, 17)),
                                                 ("MKE", "EWR", date(2099, 3, 17)), ("MKE", "JFK", date(2099, 3, 31))])
                self.assertNotIn("per-trip search limit reached", result.get("reason", ""))

    def test_near_tie_probe_date_is_tried_on_the_cheapest_route(self):
        trends = {"status": "ok", "search_airports": {"origin": ["ORD", "MKE"], "destination": ["JFK"]},
                  "options": [{"side": "departure", "airports": ["MKE"]}]}
        prices = {("ORD", date(2099, 3, 3)): 420.0, ("ORD", date(2099, 3, 17)): 410.0,
                  ("ORD", date(2099, 3, 31)): 500.0, ("MKE", date(2099, 3, 17)): 300.0}

        def search(origin, destination, depart, *args, **kwargs):
            price = prices.get((origin, depart))
            return [self.offer_from(origin, price, f"off_{origin}_{depart.day}")] if price else []

        self.search.side_effect = search
        self.run_node(WINDOW_TRIP, flight_trends=trends)
        tried = [item.args[:3] for item in self.search.call_args_list]
        self.assertEqual(tried[3], ("MKE", "JFK", date(2099, 3, 17)))
        # Mar 3 ($420) is within 5% of Mar 17 ($410); MKE -> JFK became the cheapest route
        self.assertEqual(tried[4:], [("MKE", "JFK", date(2099, 3, 3)),
                                     ("MKE", "JFK", date(2099, 3, 16)),
                                     ("MKE", "JFK", date(2099, 3, 18))])

    def test_cheapest_alternative_is_also_tried_to_the_places_own_airport(self):
        trends = {"status": "ok", "search_airports": {"origin": ["ORD", "MKE"], "destination": ["JFK", "LGA"]},
                  "options": [{"side": "departure", "airports": ["MKE"]}]}
        self.search.return_value = [self.offer]
        result = self.run_node(TRIP, flight_trends=trends)
        self.assertEqual([item.args[:2] for item in self.search.call_args_list],
                         [("ORD", "JFK"), ("ORD", "LGA"), ("MKE", "JFK"), ("MKE", "LGA")])
        self.assertEqual(result["searches"][-1]["kind"], "alternative")

    def test_near_miss_offers_are_kept_only_when_they_beat_the_home_airports(self):
        trends = {"status": "ok", "search_airports": {"origin": ["ORD", "RFD"], "destination": ["JFK"]},
                  "options": [{"side": "departure", "airports": ["RFD"], "suggested": False}]}
        for near_price, shown in ((300.0, True), (500.0, False)):
            with self.subTest(near_price=near_price):
                self.search.reset_mock()
                self.search.side_effect = lambda origin, *args, **kwargs: [
                    self.offer_from(origin, 420.0 if origin == "ORD" else near_price, f"off_{origin}")]
                result = self.run_node(TRIP, flight_trends=trends)
                self.assertEqual([log["kind"] for log in result["searches"]], ["home", "near_miss"])
                self.assertEqual("off_RFD" in {o["offer_id"] for o in result["shortlist"]}, shown)
                self.assertEqual(result["cheapest_total"], 300.0 if shown else 420.0)

    def test_fallback_skips_airports_without_a_dot_market(self):
        trip = {**TRIP, "origin_place": {**TRIP["origin_place"], "airports": ["FTW", "DFW"],
                                        "flight_airports": ["DFW"]}}
        self.run_node(trip)
        self.search.assert_called_once()
        self.assertEqual(self.search.call_args.args[:2], ("DFW", "JFK"))

    def test_fallback_uses_an_alaska_or_hawaii_airport_without_a_market(self):
        # Anchorage: DOT leaves Alaska out, so no airport has a market; MRI is general aviation
        trip = {**TRIP, "origin_place": {**TRIP["origin_place"], "airports": ["MRI", "ANC"],
                                        "dot_market_id": None, "flight_airports": []}}
        self.run_node(trip)
        self.search.assert_called_once()
        self.assertEqual(self.search.call_args.args[:2], ("ANC", "JFK"))

    def test_no_searchable_airport_names_the_city(self):
        origin = {**TRIP["origin_place"], "airports": ["MRI"], "dot_market_id": None, "flight_airports": []}
        result = self.run_node({**TRIP, "origin_place": origin})
        self.search.assert_not_called()
        self.assertEqual(result["reason"], f"no airport we can search flights from near {fs.place_label(Place(**origin))}")
        destination = {**TRIP["destination_place"], "airports": [], "flight_airports": []}
        result = self.run_node({**TRIP, "destination_place": destination})
        self.assertTrue(result["reason"].startswith("no airport we can search flights to near "))

    def test_flexible_followups_use_cheapest_probe_and_preserve_stay_length(self):
        cheaper = {**self.offer, "offer_id": "off_cheaper", "total_amount": 210.0}
        self.search.side_effect = [[self.offer], [cheaper], [], [], []]
        result = self.run_node(WINDOW_TRIP)
        self.assertEqual(result["cheapest_total"], 210.0)
        followups = self.search.call_args_list[3:]
        self.assertEqual([item.args[2].day for item in followups], [16, 18])
        self.assertTrue(all((item.kwargs["return_date"] - item.args[2]).days == 2 for item in followups))

    def test_only_trends_airports_are_searched(self):
        # Nearby airports that trends left out (e.g. a near miss like DEN) are never added
        trip = {**TRIP, "origin_place": {**TRIP["origin_place"], "airports": ["ORD", "MDW"],
                                        "flight_airports": ["ORD", "MDW"]}}
        result = self.run_node(trip, flight_trends={"status": "ok", "search_airports": {
            "origin": ["ORD"], "destination": ["JFK"]}, "options": []})
        self.assertEqual(result["searches_made"], 1)
        self.search.assert_called_once()
        self.assertEqual(self.search.call_args.args[:2], ("ORD", "JFK"))
        self.assertFalse(self.search.call_args.kwargs["from_alternative_airport"])

    def test_fallback_without_trends_searches_only_each_places_own_airport(self):
        trip = {**WINDOW_TRIP,
                "origin_place": {**TRIP["origin_place"], "airports": ["ORD", "MDW", "MKE"],
                                 "flight_airports": ["ORD", "MDW", "MKE"]},
                "destination_place": {**TRIP["destination_place"], "airports": ["JFK", "LGA", "EWR"],
                                      "flight_airports": ["JFK", "LGA", "EWR"]}}
        result = self.run_node(trip, flight_trends={"status": "empty", "reason": "no data"})
        self.assertEqual(result["searches_made"], 3)  # the 3 date probes, no follow-ups without fares
        self.assertEqual({item.args[:2] for item in self.search.call_args_list}, {("ORD", "JFK")})
        self.assertTrue(all(not item.kwargs["from_alternative_airport"]
                            for item in self.search.call_args_list))

    def test_failed_sixth_attempt_counts_and_stops_without_a_seventh_call(self):
        self.search.side_effect = [[] for _ in range(5)] + [DuffelSearchBlocked("Duffel daily search limit reached")]
        trends = {"status": "ok", "search_airports": {
            "origin": ["ORD", "MDW", "MKE"], "destination": ["JFK", "LGA", "EWR"],
        }}
        result = self.run_node(TRIP, flight_trends=trends)
        self.assertEqual(result["status"], "empty")
        self.assertEqual(result["searches_made"], 6)
        self.assertEqual(self.search.call_count, 6)
        self.assertIn("daily search limit", result["reason"])

    def test_duplicates_and_same_airport_pairs_do_not_consume_search_budget(self):
        trends = {"status": "ok", "search_airports": {
            "origin": ["ORD", "ORD", "MDW", "JFK"], "destination": ["ORD", "JFK", "EWR", "EWR"]}}
        result = self.run_node(TRIP, flight_trends=trends)
        pairs = [(item.args[0], item.args[1]) for item in self.search.call_args_list]
        # 3 x 3 home airports minus ORD -> ORD and JFK -> JFK
        self.assertEqual(result["searches_made"], 7)
        self.assertEqual(len(pairs), 7)
        self.assertEqual(len(set(pairs)), 7)
        self.assertTrue(all(origin != destination for origin, destination in pairs))

    def test_trends_candidate_dates_seed_calendar_probes_and_respect_stay_length(self):
        trends = {"status": "ok", "candidate_dates": [
            {"depart_date": "2099-03-04", "return_date": "2099-03-06"},
            {"depart_date": "2099-03-04", "return_date": "2099-03-06"},
            {"depart_date": "2099-03-18", "return_date": "2099-03-20"},
            {"depart_date": "2099-03-28", "return_date": "2099-03-30"},
        ]}
        result = self.run_node(WINDOW_TRIP, flight_trends=trends)
        self.assertEqual(result["searches_made"], 3)
        self.assertEqual(self.search.call_args_list, [
            call("ORD", "JFK", date(2099, 3, 4), 3, return_date=date(2099, 3, 6),
                 max_connections=None, from_alternative_airport=False),
            call("ORD", "JFK", date(2099, 3, 18), 3, return_date=date(2099, 3, 20),
                 max_connections=None, from_alternative_airport=False),
            call("ORD", "JFK", date(2099, 3, 28), 3, return_date=date(2099, 3, 30),
                 max_connections=None, from_alternative_airport=False),
        ])

    def test_window_fallback_spreads_preferred_weekdays_with_nights(self):
        self.run_node(WINDOW_TRIP)
        self.assertEqual([(item.args[2], item.kwargs["return_date"]) for item in self.search.call_args_list], [
            (date(2099, 3, 3), date(2099, 3, 5)),
            (date(2099, 3, 17), date(2099, 3, 19)),
            (date(2099, 3, 31), date(2099, 4, 2)),
        ])

    def test_window_fixed_return_is_preserved_and_bounds_departures(self):
        trip = {**WINDOW_TRIP, "trip_nights": None, "return_date": "2099-03-15"}
        self.run_node(trip)
        self.assertEqual([item.args[2] for item in self.search.call_args_list],
                         [date(2099, 3, 3), date(2099, 3, 7), date(2099, 3, 14)])
        self.assertTrue(all(item.kwargs["return_date"] == date(2099, 3, 15)
                            for item in self.search.call_args_list))

    def test_window_return_and_nights_use_only_the_implied_departure(self):
        trip = {**WINDOW_TRIP, "return_date": "2099-03-15"}
        self.run_node(trip, flight_trends={"status": "ok", "candidate_dates": [
            {"depart_date": "2099-03-05", "return_date": "2099-03-07"},
        ]})
        self.search.assert_called_once_with(
            "ORD", "JFK", date(2099, 3, 13), 3, return_date=date(2099, 3, 15),
            max_connections=None, from_alternative_airport=False,
        )

    def test_invalid_or_conflicting_trend_dates_fall_back_to_trip_dates(self):
        for candidate in (None, {}, {"depart_date": "not-a-date"},
                          {"depart_date": "2099-03-11", "return_date": "2099-03-14"},
                          {"depart_date": "2099-03-10", "return_date": "2099-03-15"}):
            with self.subTest(candidate=candidate):
                self.search.reset_mock()
                self.run_node(TRIP, flight_trends={"status": "ok", "candidate_dates": [candidate]})
                self.assertEqual(self.search.call_args.args[2], date(2099, 3, 10))
                self.assertEqual(self.search.call_args.kwargs["return_date"], date(2099, 3, 14))
                self.search.assert_called_once()

    def test_invalid_trend_dates_do_not_override_calendar_probes_inside_original_window(self):
        self.run_node(WINDOW_TRIP, flight_trends={"status": "ok", "candidate_dates": [
            {"depart_date": "2099-02-28", "return_date": "2099-03-02"},
            {"depart_date": "2099-03-01", "return_date": "2099-03-04"},  # Wrong nights.
            *[{"depart_date": f"2099-03-{day:02d}", "return_date": f"2099-03-{day + 2:02d}"}
              for day in (4, 8, 12, 16)],
        ]})
        self.assertEqual([item.args[2] for item in self.search.call_args_list],
                         [date(2099, 3, 4), date(2099, 3, 17), date(2099, 3, 31)])

    def test_one_way_does_not_search_return_even_when_nights_are_for_hotels(self):
        self.run_node({**TRIP, "trip_type": "one_way", "return_date": None, "trip_nights": 3})
        self.search.assert_called_once_with(
            "ORD", "JFK", date(2099, 3, 10), 3, return_date=None,
            max_connections=None, from_alternative_airport=False,
        )

    def test_missing_search_details_do_not_make_requests(self):
        for fields in ({"travelers": None}, {"trip_type": None}, {"depart_date": None},
                       {"return_date": None, "trip_nights": None},
                       {"origin_place": {**TRIP["origin_place"], "airports": []}}):
            with self.subTest(fields=fields):
                result = self.run_node({**TRIP, **fields})
                self.assertEqual(result["status"], "empty")
                self.assertEqual(result["searches_made"], 0)
        self.search.assert_not_called()

    def test_past_departure_returns_empty_without_a_request(self):
        result = self.run_node({**TRIP, "depart_date": "2020-03-15"})
        self.assertEqual(result["status"], "empty")
        self.search.assert_not_called()

    def test_same_airport_pairs_are_not_searched(self):
        result = self.run_node(BASE_TRIP)
        self.assertEqual(result["searches_made"], 0)
        self.assertIn("no distinct", result["reason"])
        self.search.assert_not_called()

    def test_client_error_stops_searching_and_returns_an_empty_reason(self):
        self.search.side_effect = DuffelSearchBlocked("Duffel daily search limit reached")
        result = self.run_node(WINDOW_TRIP)
        self.assertEqual(result["status"], "empty")
        self.assertIn("daily search limit", result["reason"])
        self.assertEqual(result["searches_made"], 1)
        self.search.assert_called_once()

    def test_client_error_preserves_offers_from_previous_searches(self):
        self.search.side_effect = [[self.offer], DuffelSearchBlocked("Duffel daily search limit reached")]
        result = self.run_node(WINDOW_TRIP)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["cheapest_total"], 420.0)
        self.assertEqual(result["searches_made"], 2)
        self.assertIn("stopped early", result["reason"])
        self.assertEqual(self.search.call_count, 2)

    def test_recoverable_error_allows_later_route_to_supply_offers(self):
        self.search.side_effect = [DuffelError("Duffel request timed out"), [self.offer]]
        trends = {"status": "ok", "search_airports": {"origin": ["ORD", "MDW"]}}
        result = self.run_node(TRIP, flight_trends=trends)
        self.assertEqual((result["status"], result["searches_made"]), ("ok", 2))
        self.assertIn("1 flight search attempt(s) failed", result["reason"])

    def test_each_search_is_recorded_with_its_offers_or_error(self):
        self.search.side_effect = [DuffelError("Duffel request timed out"), [self.offer]]
        trends = {"status": "ok", "search_airports": {"origin": ["ORD", "MDW"]}}
        result = self.run_node(TRIP, flight_trends=trends)
        self.assertEqual(result["searches"], [
            {"origin": "ORD", "destination": "JFK", "depart_date": "2099-03-10",
             "return_date": "2099-03-14", "kind": "home", "offers": 0, "cheapest_total": None,
             "error": "Duffel request timed out"},
            {"origin": "MDW", "destination": "JFK", "depart_date": "2099-03-10",
             "return_date": "2099-03-14", "kind": "home", "offers": 1, "cheapest_total": 420.0, "error": None},
        ])

    def test_all_recoverable_failures_return_empty(self):
        self.search.side_effect = DuffelError("Duffel request timed out")
        result = self.run_node(WINDOW_TRIP)
        self.assertEqual((result["status"], result["searches_made"]), ("empty", 3))
        self.assertIn("timed out", result["reason"])

    def test_search_results_are_combined_deduplicated_and_filtered_before_cheapest_total(self):
        offers = []
        for index in range(30):  # different flights (departure minute), so none are fare duplicates
            offer = deepcopy(self.offer)
            offer.update(offer_id=f"off_{index:02d}", total_amount=600.0 - index)
            offer["outbound"]["depart_at"] = f"2099-03-10T08:{index:02d}:00"
            offers.append(offer)
        offers[-1]["total_amount"] = 50.0
        expired = {**self.offer, "offer_id": "off_expired", "total_amount": 1.0,
                   "expires_at": self.now.isoformat()}
        self.search.side_effect = [offers[:15], [offers[0], expired] + offers[15:]]
        trends = {"status": "ok", "search_airports": {"origin": ["ORD", "MDW"]}}
        result = self.run_node(TRIP, flight_trends=trends)
        self.assertEqual(result["searches_made"], 2)
        self.assertEqual(result["cheapest_total"], 50.0)
        self.assertEqual(len(result["shortlist"]), 20)
        self.assertEqual(len({offer["offer_id"] for offer in result["shortlist"]}), 20)
        self.assertNotIn("off_expired", {offer["offer_id"] for offer in result["shortlist"]})

    def test_only_flight_offers_is_written_and_inputs_are_not_mutated(self):
        self.search.return_value = [self.offer]
        incoming = state(TRIP, flight_trends={"status": "empty", "reason": "no trends"},
                         hotel_options={"status": "empty", "reason": "sentinel"})
        original, original_offer = deepcopy(incoming), deepcopy(self.offer)
        result = flight_search(incoming)
        self.assertEqual(set(result), {"flight_offers"})
        self.assertEqual(incoming, original)
        self.assertEqual(self.offer, original_offer)

    def test_duffel_response_flows_through_parsers_and_into_hotel_budget_and_dates(self):
        self.search.side_effect = _search_offers
        with patch("services.flight_service._request", return_value={"data": {"offers": [self.raw_offer]}}) as request:
            result = self.run_node(TRIP)
        request.assert_called_once()
        self.assertEqual(result["status"], "ok")
        nothing = {"hotels": [], "priced": 0, "cheapest": None, "radius_km": 10.0, "unmet_hard": []}
        with patch("services.agent.nodes.hotel_search.search_hotels_with_prices", return_value=nothing):
            hotels = hotel_search(state(TRIP, flight_offers=result))["hotel_options"]
        self.assertEqual((hotels["checkin"], hotels["checkout"]), ("2099-03-10", "2099-03-14"))
        self.assertEqual(hotels["hotel_budget"], 480.0)
        self.assertEqual(hotels["rooms"], 2)


if __name__ == "__main__":
    unittest.main()


class AirportPositionTests(unittest.TestCase):
    def test_positions_come_from_the_airports_table(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from db.database import Base
        from models.location import Airport
        from services.agent.nodes.flight_search import airport_positions
        engine = create_engine("sqlite://")
        Base.metadata.create_all(engine, tables=[Airport.__table__])
        Session = sessionmaker(bind=engine)
        with Session() as db:
            db.add(Airport(iata="AUS", name="Austin-Bergstrom", city="Austin", state="TX",
                           latitude=30.19, longitude=-97.67))
            db.commit()
        with patch("services.agent.nodes.flight_search.SessionLocal", Session):
            self.assertEqual(airport_positions({"AUS", "ZZZ"}), {"AUS": [-97.67, 30.19]})
            self.assertEqual(airport_positions(set()), {})
        engine.dispose()


class AirlinesFoundTests(unittest.TestCase):
    def test_airlines_a_search_found_most_offers_first_with_logos(self):
        # Shown in the live panel as the sources the agent looked through
        leg = lambda *names, logos=None: {"carriers": list(names), **({"logos": logos} if logos else {})}
        offers = [{"outbound": leg("Delta", logos={"Delta": "https://x/DL.svg"}), "inbound": leg("Delta")},
                  {"outbound": leg("United", "Delta"), "inbound": None},
                  {"outbound": leg("Spirit"), "inbound": None}]
        self.assertEqual(fs._airlines(offers), [{"name": "Delta", "logo": "https://x/DL.svg"}, {"name": "Spirit"}, {"name": "United"}])
        self.assertEqual(fs._airlines([]), [])
