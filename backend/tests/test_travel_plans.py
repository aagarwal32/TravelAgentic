"""Saved travel plans: saving a finished plan (routes/plans.py), the public list and detail,
the stored record (services/travel_plans.py) and the migration. A stand-in graph returns a
completed plan shaped like the real planning nodes' results (Duffel and LiteAPI responses
already parsed), and each test gets its own in-memory database: no AI, Duffel or LiteAPI calls.
"""
import copy
import json
import os
import unittest
from datetime import date
from typing import TypedDict
from unittest.mock import patch

import sqlalchemy as sa
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

with patch.dict(os.environ, {
    "SECRET_KEY": "test-only-secret-key-at-least-32-bytes-long", "DATABASE_URL": "sqlite://",
}):
    import models  # noqa: F401  registers every model on Base.metadata
    from core.security import get_current_user
    from db.database import Base, get_db
    from main import app
    from models.travel_plan import TravelPlan
    from models.user import User
    from routes import plans, trips
    from scripts.migrate_travel_plans import migrate_database
    from services.travel_plans import INCOMPLETE, NOTHING, UNRESOLVED, PlanNotSaveable, plan_record

CHICAGO = {"id": "us-il-chicago", "city": "Chicago", "state": "IL", "latitude": 41.88, "longitude": -87.63,
           "airports": ["MDW", "ORD"], "dot_market_id": 30977, "flight_airports": ["MDW", "ORD"]}
AUSTIN = {"id": "us-tx-austin", "city": "Austin", "state": "TX", "latitude": 30.27, "longitude": -97.74,
          "airports": ["AUS"], "dot_market_id": 30423, "flight_airports": ["AUS"]}

# What the traveler typed, with personal details in it
REQUEST = "Plan a surprise trip for Jane Doe (jane.doe@example.com, 555-0100) from Chicago to Austin"
# None of these may be stored with a plan or shown to visitors: the request, free text from the
# trip details, provider ids, and the owner's account (alice, set up below)
PRIVATE = ["Plan a surprise", "Jane Doe", "jane.doe@example.com", "555-0100", "12 Elm St", "Max the dog",
           "off_0000SECRET", "lp_SECRET", "duffel_live_", "alice", "Liddell"]
FORBIDDEN_KEYS = {"user_id", "user", "username", "email", "first_name", "last_name", "generation_id", "chat_id",
                  "title", "message", "messages", "request", "pending_answers", "constraints", "offer_id", "hotel_id",
                  "expires_at", "preference_fit", "preference_why", "matched_amenities", "missing_amenities",
                  "hotel_amenities", "hotel_preferences", "activities", "hotel_area", "area", "query", "searches",
                  "coverage", "reason"}
SUMMARY_KEYS = {"id", "saved_at", "origin", "destination", "mode", "trip_type", "dates", "travelers", "budget_usd",
                "flight_total_usd", "hotel_from_usd", "hotel_count"}


def leg(origin, destination, depart, arrive, minutes):
    return {"origin": origin, "destination": destination, "depart_at": depart, "arrive_at": arrive,
            "duration_min": minutes, "stops": 0, "carriers": ["American Airlines"]}


def offer(offer_id, total, tags, depart="2099-03-10T08:05:00"):
    return {"offer_id": offer_id, "total_amount": total, "per_person": round(total / 2, 2), "currency": "USD",
            "expires_at": "2099-03-01T12:30:00Z", "from_alternative_airport": False, "tags": tags,
            "outbound": leg("ORD", "AUS", depart, "2099-03-10T11:02:00", 177),
            "inbound": leg("AUS", "ORD", "2099-03-14T17:00:00", "2099-03-14T19:40:00", 160),
            "metrics": {"longest_layover_min": None, "shortest_connection_min": None, "overnight_layover": False,
                        "airport_change": False, "different_return_airport": False, "red_eye": False,
                        "carry_on_included": True, "drive_min": 64}}


def pick(hotel_id, name, role, total):
    return {"role": role, "hotel_id": hotel_id, "name": name, "total_price": total, "per_night": round(total / 4, 2),
            "rating": 8.1, "distance_km": 1.2, "latitude": 30.268, "longitude": -97.739, "address": "701 E 11th St",
            "matched_amenities": ["accessible"], "missing_amenities": ["pet friendly"],
            "preference_fit": "good", "preference_why": "Quiet street, and Max the dog is welcome"}


# A finished flying round trip, as the planning nodes leave it
COMPLETED = {
    "constraints": {
        "origin": "Chicago (Jane Doe's place, 12 Elm St)", "destination": "Austin",
        "origin_place": CHICAGO, "destination_place": AUSTIN, "mode": "fly", "trip_type": "round_trip",
        "depart_date": "2099-03-10", "return_date": "2099-03-14", "trip_nights": 4, "travelers": 2, "budget": 1500.0,
        "max_connections": 0, "activities": ["visit Jane Doe at 12 Elm St"],
        "hotel_preferences": "quiet; Max the dog is coming; call 555-0100",
        "hotel_amenities": ["accessible", "pet friendly"], "hotel_area": "Jane Doe's office, 12 Elm St, Austin, TX"},
    "messages": [AIMessage(content="Your trip details are ready for planning.")],
    "flight_trends": {"status": "ok", "drive_minutes": {"origin": {"ORD": 32}, "destination": {"AUS": 15}}},
    "flight_offers": {
        "status": "ok", "fetched_at": "2099-03-01T12:00:00+00:00", "cheapest_total": 498.6, "searches_made": 2,
        "recommended_offer_id": "off_0000SECRET2",
        "shortlist": [offer("off_0000SECRET1", 498.6, ["cheapest"], depart="2099-03-10T06:00:00"),
                      offer("off_0000SECRET2", 560.0, ["best_balance", "fastest"]),
                      *[offer(f"off_0000SECRET{n}", 600.0 + n, []) for n in range(3, 9)]],
        "searches": [{"origin": "ORD", "destination": "AUS", "depart_date": "2099-03-10", "return_date": "2099-03-14",
                      "kind": "home", "offers": 0, "cheapest_total": None, "error": "rejected key duffel_live_x"}],
        "coverage": [{"route": "Chicago → Austin", "airports": "ORD → AUS", "airline": "Delta Air Lines",
                      "airline_code": "DL", "market_share": 0.4, "offers_found": 8, "airline_url": None,
                      "google_flights_url": "https://www.google.com/travel/flights"}],
        "airports": {"ORD": [-87.9, 41.98], "AUS": [-97.67, 30.19]}},
    "hotel_options": {
        "status": "ok", "fetched_at": "2099-03-01T12:01:00+00:00", "sandbox": True, "checkin": "2099-03-10",
        "checkout": "2099-03-14", "rooms": 1, "hotel_budget": 940.0, "over_budget": False, "preferences_used": True,
        "area": {"query": "Jane Doe's office, 12 Elm St, Austin, TX", "status": "used", "name": "Jane Doe's office",
                 "km_from_city_center": 2.0},
        "picks": [pick("lp_SECRET1", "Downtown Inn", "cheapest", 412.0),
                  pick("lp_SECRET2", "Riverside Hotel", "better_value", 520.0)]},
}


class PlanState(TypedDict, total=False):
    pending_answers: list
    constraints: dict
    messages: list
    flight_trends: dict
    flight_offers: dict
    hotel_options: dict


def plan_graph(case):
    """Asks one card, then "plan" stands in for flight_trends → flight_search → hotel_search:
    it returns case.result (or raises it, like a provider failing mid-run) and counts its runs."""
    def ask(state):
        interrupt({"type": "optional_cards", "cards": []})
        return {"constraints": state.get("constraints") or {}}

    def plan(state):
        case.planning_runs += 1
        if isinstance(case.result, Exception):
            raise case.result
        return copy.deepcopy(case.result)

    b = StateGraph(PlanState)
    b.add_node("ask", ask)
    b.add_node("plan", plan)
    b.add_edge(START, "ask")
    b.add_edge("ask", "plan")
    b.add_edge("plan", END)
    return b.compile(checkpointer=InMemorySaver())


def keys(value) -> set:
    """Every dict key at any depth."""
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in keys(v)}
    if isinstance(value, list):
        return {k for v in value for k in keys(v)}
    return set()


class PlanRouteCase(unittest.TestCase):
    """Signed-in requests (as alice) against the stand-in graph and a fresh database."""
    def setUp(self):
        self.result, self.planning_runs, self.summaries = COMPLETED, 0, 0

        def summary(*args):
            self.summaries += 1   # the plan summary's AI call
            return "Here's your plan."
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        self.addCleanup(engine.dispose)
        self.Session = sessionmaker(bind=engine)
        with self.Session() as db:
            db.add_all([User(username="alice", email="alice@example.com", first_name="Alice", last_name="Liddell",
                             email_verified=True),
                        User(username="bob", email="bob@example.com", email_verified=True)])
            db.commit()
        for patcher in (patch.object(trips, "graph", plan_graph(self)),
                        patch.object(trips, "start_state", lambda text, model: {
                            "pending_answers": [{"field": None, "question": None, "text": text}], "constraints": {}}),
                        patch.object(trips, "sessions", self.Session),
                        patch.object(trips, "generate", summary)):
            patcher.start()
            self.addCleanup(patcher.stop)

        def test_db():
            db = self.Session()
            try:
                yield db
            finally:
                db.close()
        self.signed_in = 1
        app.dependency_overrides[get_db] = test_db
        app.dependency_overrides[get_current_user] = lambda: self.Session().get(User, self.signed_in)
        self.addCleanup(app.dependency_overrides.clear)
        self.client = TestClient(app)

    def plan_trip(self) -> dict:
        """Plan a trip to the end, as the app does: start it, then answer its card."""
        trip = self.client.post("/api/trips", json={"text": REQUEST}).json()
        return self.client.post(f"/api/trips/{trip['id']}/resume", json={"resume": {"answers": {}}}).json()

    def save(self, trip: dict):
        return self.client.post("/api/plans", json={"trip_id": int(trip["id"]), "generation_id": trip["generation"]["id"]})

    def save_checkpoint(self, trip_id: str):
        """Try to save whatever the trip's latest checkpoint is."""
        snapshot = trips.graph.get_state(trips._config(trips._thread(int(trip_id))))
        return self.client.post("/api/plans", json={"trip_id": int(trip_id),
                                                   "generation_id": snapshot.config["configurable"]["checkpoint_id"]})

    def count(self) -> int:
        with self.Session() as db:
            return db.scalar(select(func.count()).select_from(TravelPlan))


class SavePlanTests(PlanRouteCase):
    def test_a_finished_plan_is_saved_for_its_signed_in_owner(self):
        trip = self.plan_trip()
        self.assertIsNone(trip["pause"])
        self.assertEqual(trip["generation"]["saved_plan_id"], None)
        r = self.save(trip)
        self.assertEqual(r.status_code, 201)
        plan = r.json()
        with self.Session() as db:
            row = db.scalar(select(TravelPlan))
            self.assertEqual((row.user_id, row.public_id, row.generation_id), (1, plan["id"], trip["generation"]["id"]))
            self.assertEqual((row.origin, row.destination, row.mode, row.trip_type),
                             ("Chicago, IL", "Austin, TX", "fly", "round_trip"))
            self.assertEqual((row.depart_date, row.return_date, row.flexible_start, row.flexible_end, row.nights),
                             (date(2099, 3, 10), date(2099, 3, 14), None, None, 4))
            self.assertEqual((row.travelers, row.budget), (2, 1500.0))
            self.assertIsNotNone(row.created_at)
            self.assertIsNotNone(row.updated_at)
        # Flights: the recommended one first, then the cheapest others, five at most
        options = plan["flights"]["options"]
        self.assertEqual([o["total_usd"] for o in options], [560.0, 498.6, 603.0, 604.0, 605.0])
        self.assertEqual([o["recommended"] for o in options], [True, False, False, False, False])
        self.assertEqual(options[0]["tags"], ["best_balance", "fastest"])
        self.assertEqual((options[0]["outbound"]["origin"], options[0]["inbound"]["depart_at"]), ("ORD", "2099-03-14T17:00:00"))
        self.assertEqual(plan["flights"]["status"], "ok")
        # Hotels, and where their distances are measured from (not which place was asked for)
        self.assertEqual([(h["name"], h["total_usd"], h["address"]) for h in plan["stay"]["hotels"]],
                         [("Downtown Inn", 412.0, "701 E 11th St"), ("Riverside Hotel", 520.0, "701 E 11th St")])
        self.assertEqual((plan["stay"]["checkin"], plan["stay"]["checkout"], plan["stay"]["distances_from"],
                          plan["stay"]["sandbox_prices"]), ("2099-03-10", "2099-03-14", "requested_area", True))
        self.assertEqual([(i["date"], i["kind"]) for i in plan["itinerary"]],
                         [("2099-03-10", "outbound_flight"), ("2099-03-10", "check_in"),
                          ("2099-03-14", "check_out"), ("2099-03-14", "return_flight")])
        self.assertEqual((plan["flight_total_usd"], plan["hotel_from_usd"], plan["hotel_count"]), (560.0, 412.0, 2))
        self.assertEqual(plan["dates"], {"depart_date": "2099-03-10", "flexible_start": None, "flexible_end": None,
                                         "return_date": "2099-03-14", "nights": 4})
        # Reopening the trip shows it saved
        self.assertEqual(self.client.get(f"/api/trips/{trip['id']}").json()["generation"]["saved_plan_id"], plan["id"])

    def test_saving_needs_a_signed_in_user(self):
        trip = self.plan_trip()
        app.dependency_overrides.pop(get_current_user)
        self.assertEqual(self.save(trip).status_code, 401)
        self.assertEqual(self.count(), 0)

    def test_the_owner_comes_from_the_session_never_the_request(self):
        trip = self.plan_trip()   # alice's
        body = {"trip_id": int(trip["id"]), "generation_id": trip["generation"]["id"]}
        # A user_id in the body is refused, not used
        self.assertEqual(self.client.post("/api/plans", json={**body, "user_id": 2}).status_code, 422)
        self.signed_in = 2   # bob can't save alice's plan, naming himself or her
        self.assertEqual(self.client.post("/api/plans", json=body).status_code, 404)
        self.assertEqual(self.client.post("/api/plans", json={**body, "user_id": 1}).status_code, 422)
        self.assertEqual(self.count(), 0)
        self.signed_in = 1
        self.assertEqual(self.save(trip).status_code, 201)
        self.signed_in = 2   # nor get hers back as his once it's saved
        self.assertEqual(self.client.post("/api/plans", json=body).status_code, 404)
        with self.Session() as db:
            self.assertEqual(db.scalars(select(TravelPlan.user_id)).all(), [1])

    def test_retries_and_repeated_completion_events_save_one_plan(self):
        trip = self.plan_trip()
        first, again = self.save(trip), self.save(trip)
        self.assertEqual((first.status_code, again.status_code), (201, 200))
        self.assertEqual(first.json(), again.json())
        self.assertEqual(self.count(), 1)

    def test_a_concurrent_save_of_the_same_run_returns_the_plan_it_made(self):
        trip = self.plan_trip()
        first = self.save(trip).json()
        real, calls = plans._saved, []

        def raced(db, user_id, generation_id):
            # The other request's lookup ran before this one committed
            calls.append(generation_id)
            return None if len(calls) == 1 else real(db, user_id, generation_id)
        with patch.object(plans, "_saved", raced):
            r = self.save(trip)
        self.assertEqual((r.status_code, r.json()["id"]), (200, first["id"]))
        self.assertEqual(self.count(), 1)

    def test_unfinished_failed_and_empty_runs_are_not_saved(self):
        # Asking a card: no generation, and its checkpoint can't be saved
        asking = self.client.post("/api/trips", json={"text": REQUEST}).json()
        self.assertIsNone(asking["generation"])
        self.assertEqual(self.save_checkpoint(asking["id"]).status_code, 409)
        # A run that failed partway (a provider error) stopped before the end
        self.result = RuntimeError("LiteAPI timed out")
        with self.assertLogs("routes.trips", "ERROR"):
            failed = self.client.post(f"/api/trips/{asking['id']}/resume", json={"resume": {"answers": {}}})
        self.assertEqual(failed.status_code, 500)
        self.assertEqual(self.save_checkpoint(asking["id"]).status_code, 409)
        # A finished run that found nothing has nothing to save
        self.result = {**COMPLETED, "flight_offers": {"status": "empty", "reason": "no flights on sale"},
                       "hotel_options": {"status": "empty", "reason": "no hotels fit the budget"}}
        empty = self.plan_trip()
        self.assertIsNone(empty["pause"])
        self.assertIsNone(empty["generation"])
        r = self.save_checkpoint(empty["id"])
        self.assertEqual((r.status_code, r.json()["detail"]), (422, NOTHING))
        # A run that isn't there (planning again deletes the old run's checkpoints)
        r = self.client.post("/api/plans", json={"trip_id": int(empty["id"]),
                                                 "generation_id": "1f0d0c5e-0000-6000-8000-000000000000"})
        self.assertEqual((r.status_code, r.json()["detail"]), (404, plans.GONE))
        self.assertEqual(self.count(), 0)

    def test_the_request_is_validated(self):
        trip = self.plan_trip()
        trip_id, generation = int(trip["id"]), trip["generation"]["id"]
        for body in ({}, {"trip_id": trip_id}, {"generation_id": generation},
                     {"trip_id": 0, "generation_id": generation}, {"trip_id": "x", "generation_id": generation},
                     {"trip_id": trip_id, "generation_id": "../../etc/passwd"},
                     {"trip_id": trip_id, "generation_id": "a" * 65},
                     {"trip_id": trip_id, "generation_id": generation, "plan": {"origin": "Narnia"}}):
            with self.subTest(body=body):
                self.assertEqual(self.client.post("/api/plans", json=body).status_code, 422)
        self.assertEqual(self.count(), 0)

    def test_a_failed_save_keeps_the_plan_and_a_retry_saves_it_without_planning_again(self):
        trip = self.plan_trip()
        self.assertEqual((self.planning_runs, self.summaries), (1, 1))
        broken = OperationalError("INSERT INTO travel_plans", {}, Exception("database is locked: /srv/app/database.db"))
        with patch.object(Session, "commit", side_effect=broken), self.assertLogs("routes.plans", "ERROR"):
            r = self.save(trip)
        self.assertEqual((r.status_code, r.json()["detail"]), (500, plans.SAVE_ERROR))
        self.assertNotIn("database.db", r.text)
        self.assertEqual(self.count(), 0)
        # The plan is still there and still unsaved, as the browser reopens it
        reopened = self.client.get(f"/api/trips/{trip['id']}").json()
        self.assertEqual(reopened["results"], trip["results"])
        self.assertEqual(reopened["generation"], {"id": trip["generation"]["id"], "saved_plan_id": None})
        # Retrying saves it, with no new planning run, AI call or search
        self.assertEqual(self.save(trip).status_code, 201)
        self.assertEqual((self.planning_runs, self.summaries), (1, 1))
        self.assertEqual(self.count(), 1)

    def test_a_saved_plan_outlives_its_chat(self):
        trip = self.plan_trip()
        saved = self.save(trip).json()
        self.assertEqual(self.client.delete(f"/api/trips/{trip['id']}").status_code, 204)
        self.assertEqual(self.save(trip).json(), saved)   # a late retry still finds it
        app.dependency_overrides.pop(get_current_user)
        self.assertEqual(self.client.get(f"/api/plans/{saved['id']}").json(), saved)


class PublicPlanTests(PlanRouteCase):
    def test_requested_area_distances_are_private_on_save_and_read(self):
        trip = self.plan_trip()
        saved = self.save(trip).json()
        self.assertTrue(all(h["distance_km"] is None for h in saved["stay"]["hotels"]))
        with self.Session() as db:
            row = db.scalar(select(TravelPlan))
            self.assertTrue(all(h["distance_km"] is None for h in row.details["stay"]["hotels"]))
            # Also protect snapshots saved before this fix, including an idempotent retry.
            details = copy.deepcopy(row.details)
            for hotel in details["stay"]["hotels"]:
                hotel["distance_km"] = 1.234
            row.details = details
            db.commit()
        for response in (self.save(trip), self.client.get(f"/api/plans/{saved['id']}")):
            self.assertEqual(response.status_code, 200)
            self.assertTrue(all(h["distance_km"] is None for h in response.json()["stay"]["hotels"]))

    def test_public_reads_drop_unknown_fields_from_stored_details_at_every_depth(self):
        saved = self.save(self.plan_trip()).json()
        with self.Session() as db:
            row = db.scalar(select(TravelPlan))
            def contaminate(value):
                if isinstance(value, dict):
                    return {**{k: contaminate(v) for k, v in value.items()}, "request": REQUEST}
                if isinstance(value, list):
                    return [contaminate(v) for v in value]
                return value
            row.details = contaminate(row.details)
            db.commit()
        app.dependency_overrides.pop(get_current_user)
        for response in (self.client.get("/api/plans"), self.client.get(f"/api/plans/{saved['id']}")):
            self.assertEqual(response.status_code, 200)
            self.assertNotIn("Jane Doe", response.text)
            self.assertEqual(FORBIDDEN_KEYS & keys(response.json()), set())

    def test_visitors_browse_and_view_plans_without_signing_in(self):
        saved = self.save(self.plan_trip()).json()
        app.dependency_overrides.pop(get_current_user)
        page = self.client.get("/api/plans")
        self.assertEqual(page.status_code, 200)
        body = page.json()
        self.assertEqual((body["total"], body["limit"], body["offset"]), (1, plans.PAGE_SIZE, 0))
        self.assertEqual(set(body["items"][0]), SUMMARY_KEYS)
        self.assertEqual((body["items"][0]["id"], body["items"][0]["origin"], body["items"][0]["destination"]),
                         (saved["id"], "Chicago, IL", "Austin, TX"))
        detail = self.client.get(f"/api/plans/{saved['id']}")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(set(detail.json()), SUMMARY_KEYS | {"flights", "stay", "itinerary"})
        self.assertEqual(detail.json(), saved)

    def test_public_responses_hold_no_private_data_at_any_depth(self):
        trip = self.plan_trip()
        responses = [self.save(trip)]
        plan_id = responses[0].json()["id"]
        app.dependency_overrides.pop(get_current_user)
        responses += [self.client.get("/api/plans"), self.client.get(f"/api/plans/{plan_id}")]
        for r in responses:
            with self.subTest(url=str(r.url)):
                self.assertLess(r.status_code, 300)
                for secret in PRIVATE:
                    self.assertNotIn(secret.lower(), r.text.lower())
                self.assertNotIn(trip["generation"]["id"], r.text)
                self.assertEqual(FORBIDDEN_KEYS & keys(r.json()), set())
        # Nor is any of it stored with the plan
        with self.Session() as db:
            row = db.scalar(select(TravelPlan))
            stored = json.dumps(row.details) + row.origin + row.destination
            details = row.details
        for secret in PRIVATE:
            self.assertNotIn(secret.lower(), stored.lower())
        self.assertEqual(FORBIDDEN_KEYS & keys(details), set())

    def test_the_list_is_newest_first_in_bounded_pages(self):
        ids = [self.save(self.plan_trip()).json()["id"] for _ in range(3)]
        app.dependency_overrides.pop(get_current_user)
        first = self.client.get("/api/plans?limit=2").json()
        self.assertEqual(([p["id"] for p in first["items"]], first["total"], first["limit"]), ([ids[2], ids[1]], 3, 2))
        rest = self.client.get("/api/plans?limit=2&offset=2").json()
        self.assertEqual([p["id"] for p in rest["items"]], [ids[0]])
        for query in ("limit=0", f"limit={plans.MAX_PAGE_SIZE + 1}", "offset=-1", f"offset={plans.MAX_OFFSET + 1}",
                      "limit=all"):
            with self.subTest(query=query):
                self.assertEqual(self.client.get(f"/api/plans?{query}").status_code, 422)

    def test_no_plans_yet_and_unknown_plans(self):
        app.dependency_overrides.pop(get_current_user)
        self.assertEqual(self.client.get("/api/plans").json(),
                         {"items": [], "total": 0, "limit": plans.PAGE_SIZE, "offset": 0})
        self.assertEqual(self.client.get(f"/api/plans/{'0' * 32}").status_code, 404)
        self.assertEqual(self.client.get("/api/plans/not-a-plan-id").status_code, 422)


class PlanRecordTests(unittest.TestCase):
    """plan_record on its own: what is kept from a run, and what is never filled in."""
    def test_private_area_distances_are_removed_from_new_and_old_snapshots(self):
        record = plan_record(COMPLETED)
        self.assertTrue(all(h.distance_km is None for h in record.details.stay.hotels))
        # Public reads revalidate existing JSON; they must protect old snapshots too.
        details = record.columns()["details"]
        for hotel in details["stay"]["hotels"]:
            hotel["distance_km"] = 1.234
            hotel["preference_why"] = REQUEST
        from schemas.travel_plan import PlanDetails
        reread = PlanDetails.model_validate(details)
        self.assertTrue(all(h.distance_km is None for h in reread.stay.hotels))
        self.assertNotIn("Jane Doe", reread.model_dump_json())

    def test_a_drive_keeps_its_stay_and_window_and_invents_nothing(self):
        record = plan_record({
            "constraints": {"origin_place": CHICAGO, "destination_place": AUSTIN, "mode": "drive",
                            "flexible_start": "2099-03-01", "flexible_end": "2099-03-31", "trip_nights": 3,
                            "travelers": 1},
            "hotel_options": {**COMPLETED["hotel_options"], "checkin": "2099-03-02", "checkout": "2099-03-05",
                              "area": None}})
        self.assertIsNone(record.details.flights)
        self.assertEqual(record.dates.model_dump(), {"depart_date": None, "flexible_start": date(2099, 3, 1),
                                                     "flexible_end": date(2099, 3, 31), "return_date": None, "nights": 3})
        self.assertIsNone(record.budget)      # not given, not made up
        self.assertIsNone(record.trip_type)
        self.assertEqual(record.details.stay.distances_from, "city_center")
        self.assertEqual(record.details.stay.hotels[0].distance_km, 1.2)
        self.assertEqual([item.kind for item in record.details.itinerary], ["check_in", "check_out"])
        self.assertEqual(record.columns()["details"]["version"], 1)

    def test_nonfinite_numbers_cannot_be_persisted(self):
        for value in (float("inf"), float("-inf"), float("nan")):
            for container, field in (("constraints", "budget"), ("hotel_options", "hotel_budget")):
                values = copy.deepcopy(COMPLETED)
                values[container][field] = value
                with self.subTest(container=container, field=field, value=value):
                    with self.assertRaisesRegex(PlanNotSaveable, INCOMPLETE):
                        plan_record(values)

    def test_a_one_way_flight_without_hotels_is_still_a_plan(self):
        one_way = {**offer("off_0000SECRET1", 249.3, ["cheapest"]), "inbound": None}
        record = plan_record({
            **COMPLETED,
            "constraints": {**COMPLETED["constraints"], "trip_type": "one_way", "return_date": None, "trip_nights": None},
            "flight_offers": {**COMPLETED["flight_offers"], "shortlist": [one_way], "recommended_offer_id": "off_0000SECRET1"},
            "hotel_options": {"status": "skipped", "reason": "no stay length (no trip_nights or return date)"}})
        self.assertEqual((record.details.stay.status, record.details.stay.hotels), ("skipped", []))
        self.assertIsNone(record.details.flights.options[0].inbound)
        self.assertEqual([item.kind for item in record.details.itinerary], ["outbound_flight"])

    def test_an_early_arrival_checks_in_the_night_before_in_order(self):
        late = {**offer("off_0000SECRET1", 300.0, ["cheapest"], depart="2099-03-09T22:18:00"), "inbound": None}
        record = plan_record({**COMPLETED, "flight_offers": {**COMPLETED["flight_offers"], "shortlist": [late],
                                                             "recommended_offer_id": "off_0000SECRET1"},
                              "hotel_options": {**COMPLETED["hotel_options"], "checkin": "2099-03-09"}})
        self.assertEqual([(str(item.date), item.kind) for item in record.details.itinerary],
                         [("2099-03-09", "outbound_flight"), ("2099-03-09", "check_in"), ("2099-03-14", "check_out")])

    def test_nothing_found_or_malformed_results_are_not_saveable(self):
        bad_time = {**offer("off_0000SECRET1", 1.0, []), "outbound": {**leg("ORD", "AUS", "soon", "later", 1)}}
        cases = (
            ({**COMPLETED, "flight_offers": {"status": "empty", "reason": "none"},
              "hotel_options": {"status": "empty", "reason": "none"}}, NOTHING),
            ({**COMPLETED, "constraints": {**COMPLETED["constraints"], "destination_place": None}}, UNRESOLVED),
            ({**COMPLETED, "constraints": {**COMPLETED["constraints"], "travelers": None}}, INCOMPLETE),
            ({**COMPLETED, "constraints": {**COMPLETED["constraints"], "mode": None}}, INCOMPLETE),
            ({**COMPLETED, "hotel_options": {**COMPLETED["hotel_options"], "picks": [{"role": "cheapest"}]}}, INCOMPLETE),
            ({**COMPLETED, "flight_offers": {**COMPLETED["flight_offers"], "shortlist": [bad_time],
                                             "recommended_offer_id": "off_0000SECRET1"}}, INCOMPLETE),
        )
        for values, message in cases:
            with self.subTest(message=message), self.assertRaises(PlanNotSaveable) as caught:
                plan_record(values)
            self.assertEqual(str(caught.exception), message)


class MigrationTests(unittest.TestCase):
    def test_an_existing_database_gets_the_table_once_and_keeps_its_data(self):
        engine = sa.create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        with engine.begin() as conn:
            for sql in (
                "CREATE TABLE users(id INTEGER PRIMARY KEY, username VARCHAR(25) NOT NULL, email VARCHAR(255) NOT NULL)",
                "CREATE TABLE chats(id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id) ON DELETE CASCADE, "
                "title VARCHAR(255))",
                "INSERT INTO users VALUES (1, 'existing', 'existing@example.com')",
                "INSERT INTO chats VALUES (9, 1, 'Chicago to Austin')",
            ):
                conn.exec_driver_sql(sql)

        migrate_database(engine)
        migrate_database(engine)   # rerunnable
        inspector = sa.inspect(engine)
        self.assertEqual({column["name"] for column in inspector.get_columns("travel_plans")},
                         {"id", "public_id", "user_id", "generation_id", "origin", "destination", "mode", "travelers",
                          "details", "created_at", "updated_at", "trip_type", "depart_date", "flexible_start",
                          "flexible_end", "return_date", "nights", "budget"})
        self.assertIn(["user_id", "generation_id"],
                      [unique["column_names"] for unique in inspector.get_unique_constraints("travel_plans")])
        self.assertLessEqual({"ix_travel_plans_public_id", "ix_travel_plans_user_id", "ix_travel_plans_created_at"},
                             {index["name"] for index in inspector.get_indexes("travel_plans")})
        with engine.begin() as conn:
            self.assertEqual(conn.exec_driver_sql(
                "SELECT username, title FROM users JOIN chats ON chats.user_id = users.id").one(),
                ("existing", "Chicago to Austin"))
            insert = ("INSERT INTO travel_plans (public_id, user_id, generation_id, origin, destination, mode, "
                      "travelers, details) VALUES (?, 1, 'run-1', 'Chicago, IL', 'Austin, TX', 'fly', 2, '{}')")
            conn.exec_driver_sql(insert, ("a" * 32,))
            self.assertIsNotNone(conn.exec_driver_sql("SELECT created_at FROM travel_plans").scalar_one())
        with engine.connect() as conn, self.assertRaises(sa.exc.IntegrityError):
            conn.exec_driver_sql(insert, ("b" * 32,))   # the same run for the same owner

    def test_a_fresh_database_is_left_to_startup(self):
        engine = sa.create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        migrate_database(engine)
        self.assertFalse(sa.inspect(engine).has_table("travel_plans"))


if __name__ == "__main__":
    unittest.main()
