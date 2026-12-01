import unittest

from services.agent.report import FORMATTERS, format_hotel_options, format_trip


class ReportTests(unittest.TestCase):
    """The demo's terminal summaries: never crash on a partial result, and show the key facts."""

    def test_results_without_details_print_status_and_reason(self):
        for key, formatter in FORMATTERS.items():
            with self.subTest(key):
                lines = formatter({"status": "empty", "reason": "nothing found"})
                self.assertEqual(len(lines), 2)   # a blank line, then the header
                self.assertIn("empty (nothing found)", lines[1])

    def test_hotel_picks_show_sandbox_prices_amenities_and_preference_fit(self):
        text = "\n".join(format_hotel_options({
            "status": "ok", "sandbox": True, "checkin": "2026-12-19", "checkout": "2026-12-21", "rooms": 1,
            "hotel_budget": 213.6, "preferences_used": True,
            "picks": [{"role": "better_value", "hotel_id": "b", "name": "Element", "total_price": 120.29,
                       "per_night": 60.15, "rating": 8.8, "distance_km": 0.8, "matched_amenities": ["parking"],
                       "missing_amenities": ["pool"], "preference_fit": "good", "preference_why": "0.8 km away"}]}))
        for expected in ("1 of the picks fit", "sandbox: test prices", "Sat Dec 19 -> Mon Dec 21", "$120.29", "rated 8.8", "has parking",
                         "doesn't list pool", "good fit: 0.8 km away"):
            self.assertIn(expected, text)

    def test_hotel_area_line_says_where_distances_are_from(self):
        base = {"status": "ok", "picks": []}
        used = {"query": "Santa Monica Pier, Santa Monica, CA", "status": "used", "name": "Santa Monica Pier",
                "km_from_city_center": 24.0}
        self.assertIn("Near Santa Monica Pier, 24 km from the city center: distances below are from there",
                      "\n".join(format_hotel_options({**base, "area": used})))
        text = "\n".join(format_hotel_options({**base, "area": {**used, "status": "over_budget"}}))
        self.assertIn("Nothing near Santa Monica Pier fits the budget; showing hotels near the city center", text)
        text = "\n".join(format_hotel_options({**base, "area": {**used, "status": "not_found", "name": None}}))
        self.assertIn("Couldn't find Santa Monica Pier, Santa Monica, CA", text)

    def test_trend_options_are_labeled_by_kind(self):
        text = "\n".join(FORMATTERS["flight_trends"]({"status": "ok", "options": [
            {"route": "Peoria, IL → Denver, CO", "airports": ["PIA"], "distance_km": 140, "avg_fare": 158.42,
             "savings_each_way": 165.67, "suggested": True, "kind": "alternative"},
            {"route": "Chicago, IL → Denver, CO", "airports": ["ORD", "MDW"], "distance_km": 190, "avg_fare": None,
             "savings_each_way": None, "suggested": False, "kind": "hub"}]}))
        self.assertIn("Alternative: Peoria, IL → Denver, CO via PIA, 140 km away, $158.42 each way, saves $165.67", text)
        self.assertIn("Nearby hub (searched only): Chicago, IL → Denver, CO via ORD/MDW, 190 km away, "
                      "no recent fare history", text)

    def test_flights_show_a_relaxed_stop_limit_and_missing_airlines(self):
        text = "\n".join(FORMATTERS["flight_offers"]({"status": "ok", "stops_relaxed": True, "coverage": [{
            "route": "Boston, MA → Detroit, MI", "airports": "BOS → DTW", "airline": "Delta Air Lines",
            "airline_code": "DL", "market_share": 0.781, "offers_found": 3, "airline_url": "https://www.delta.com",
            "google_flights_url": "https://www.google.com/travel/flights?q=x"}]}))
        self.assertIn("No flights within your stop limit; showing the fewest stops found", text)
        self.assertIn("Delta Air Lines carries 78% of passengers on Boston, MA → Detroit, MI", text)
        self.assertIn("https://www.delta.com", text)
        self.assertIn("https://www.google.com/travel/flights?q=x", text)

    def test_limited_home_history_and_drive_time_are_shown(self):
        text = "\n".join(FORMATTERS["flight_trends"]({"status": "ok", "home": {
            "route": "Champaign, IL → Denver, CO", "avg_fare": 324.09, "has_data": True, "limited_history": True}}))
        self.assertIn("$324.09 each way on average (limited history", text)
        leg = {"origin": "ORD", "destination": "DEN", "depart_at": "2026-12-19T06:05:00",
               "arrive_at": "2026-12-19T07:40:00", "duration_min": 155, "stops": 0, "carriers": ["United"]}
        text = "\n".join(FORMATTERS["flight_offers"]({"status": "ok", "shortlist": [{
            "total_amount": 198.0, "outbound": leg, "inbound": None, "tags": ["fastest"],
            "metrics": {"drive_min": 300}}]}))
        self.assertIn("fastest, about 5h00 driving to and from airports", text)

    def test_long_chart_labels_are_not_cut_off(self):
        label = "Chicago, IL → Los Angeles, CA"
        text = "\n".join(FORMATTERS["flight_trends"]({"status": "ok", "chart": {
            "x": ["Q1 (Jan-Mar)"], "years": "2022–2026", "series": [{"label": label, "values": [265.02]}]}}))
        self.assertIn(label, text)

    def test_trip_shows_places_and_skips_empty_fields(self):
        text = "\n".join(format_trip({"origin": "Urbana", "origin_place": {"city": "Urbana", "state": "IL",
                                                                          "airports": ["CMI"]},
                                      "budget": 500, "activities": None, "hotel_amenities": []}))
        self.assertIn("Urbana, IL (CMI)", text)
        self.assertIn("$500.00", text)
        self.assertNotIn("activities", text)
        self.assertNotIn("hotel amenities", text)


if __name__ == "__main__":
    unittest.main()
