"""Trip route tests with a tiny stand-in graph and an in-memory database: no AI, Duffel or LiteAPI calls."""

import json
import os
import tempfile
import threading
import time
import unittest
from typing import TypedDict
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

with patch.dict(os.environ, {
    "SECRET_KEY": "test-only-secret-key-at-least-32-bytes-long", "DATABASE_URL": "sqlite://",
}):
    import models  # noqa: F401  registers every model on Base.metadata
    from core.security import get_current_user
    from db.database import Base, get_db
    from main import app
    from models.chat import Chat
    from models.user import User
    from routes import trips
    from services.agent.events import emit
    from services.agent.llm import LLMError
    from services.location_service import LocationDataMissing

CARD = {"field": "mode", "text": "Fly or drive?", "input": "choice",
        "options": [{"value": "fly", "label": "Fly"}]}


class State(TypedDict, total=False):
    constraints: dict
    messages: list
    hotel_options: dict


def ask(state: State) -> dict:
    answer = interrupt({"type": "required_question", "card": CARD, "error": None})
    return {"constraints": {"mode": answer["value"]}}


def plan(state: State) -> dict:
    from langchain_core.messages import AIMessage
    emit("say", text="Planning.")   # a progress event, as the real planning nodes send
    return {"hotel_options": {"status": "ok"},
            "messages": [AIMessage(content="Your trip details are ready for planning.")]}


def fake_graph():
    return fake_graph_with(InMemorySaver())


def fake_graph_with(checkpointer):
    b = StateGraph(State)
    b.add_node("ask", ask)
    b.add_node("plan", plan)
    b.add_edge(START, "ask")
    b.add_edge("ask", "plan")
    b.add_edge("plan", END)
    return b.compile(checkpointer=checkpointer)


class RouteTestCase(unittest.TestCase):
    """Signed-in requests against the stand-in graph and a fresh database."""
    def setUp(self):
        patcher = patch.object(trips, "graph", fake_graph())
        patcher.start()
        self.addCleanup(patcher.stop)
        # Stand-in input: the fake graph doesn't read start_state's keys
        start = patch.object(trips, "start_state", lambda text, model: {"constraints": {}})
        start.start()
        self.addCleanup(start.stop)
        # A fresh database with two users; requests are signed in as the first
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        self.addCleanup(engine.dispose)
        self.Session = sessionmaker(bind=engine)
        with self.Session() as db:
            db.add_all([User(username="alice", email="alice@example.com"), User(username="bob", email="bob@example.com")])
            db.commit()
        def test_db():
            db = self.Session()
            try:
                yield db
            finally:
                db.close()
        self.signed_in = 1
        # The worker thread's sessions use the same database, and the plan summary's AI call
        # is a stand-in
        for patcher in (patch.object(trips, "sessions", self.Session),
                        patch.object(trips, "generate", lambda *args: "Here's your plan.")):
            patcher.start()
            self.addCleanup(patcher.stop)
        app.dependency_overrides[get_db] = test_db
        app.dependency_overrides[get_current_user] = lambda: self.Session().get(User, self.signed_in)
        self.addCleanup(app.dependency_overrides.clear)
        self.client = TestClient(app)

    def start(self, text="Chicago to Austin"):
        return self.client.post("/api/trips", json={"text": text}).json()


class TripRouteTests(RouteTestCase):
    def test_trips_need_a_signed_in_user(self):
        app.dependency_overrides.pop(get_current_user)
        for method, path in (("post", "/api/trips"), ("get", "/api/trips"), ("get", "/api/trips/1"),
                             ("delete", "/api/trips/1"), ("post", "/api/trips/1/resume"),
                             ("post", "/api/trips/1/back")):
            with self.subTest(path=path):
                r = getattr(self.client, method)(path, **({"json": {"text": "x", "resume": {}}} if method == "post" else {}))
                self.assertEqual(r.status_code, 401)

    def test_a_trip_belongs_to_its_user(self):
        trip = self.start()
        self.signed_in = 2   # bob can't see, resume or delete alice's trip
        self.assertEqual(self.client.get(f"/api/trips/{trip['id']}").status_code, 404)
        self.assertEqual(self.client.post(f"/api/trips/{trip['id']}/resume", json={"resume": {"value": "fly"}}).status_code, 404)
        self.assertEqual(self.client.delete(f"/api/trips/{trip['id']}").status_code, 404)
        self.assertEqual(self.client.get("/api/trips").json(), [])

    def test_saved_trips_are_listed_reopened_and_deleted(self):
        first = self.start("Chicago to Austin")
        second = self.start("Seattle to Greenville")
        listed = self.client.get("/api/trips").json()
        self.assertEqual([(t["id"], t["title"], t["status"]) for t in listed],
                         [(second["id"], "Seattle to Greenville", "asking"), (first["id"], "Chicago to Austin", "asking")])
        # Reopening returns the trip as the other routes do, paused on its card
        self.assertEqual(self.client.get(f"/api/trips/{first['id']}").json(), first)
        # Deleting removes the row and its saved graph state
        self.assertEqual(self.client.delete(f"/api/trips/{first['id']}").status_code, 204)
        self.assertEqual(self.client.get(f"/api/trips/{first['id']}").status_code, 404)
        self.assertFalse(trips.graph.get_state(trips._config(trips._thread(int(first["id"])))).values)

    def test_a_failed_run_is_listed_as_stopped(self):
        with patch.object(trips.graph, "stream", side_effect=LLMError("ANTHROPIC_API_KEY is not set")):
            self.client.post("/api/trips", json={"text": "Chicago to Austin"})
        # The fake graph never ran, so the thread holds nothing: give it a pending step
        trip_id = self.client.get("/api/trips").json()[0]["id"]
        trips.graph.update_state(trips._config(trips._thread(int(trip_id))), {"constraints": {}}, as_node="ask")
        self.assertEqual(self.client.get("/api/trips").json()[0]["status"], "stopped")

    def test_only_the_newest_trips_are_kept(self):
        with patch.object(trips, "MAX_SAVED_TRIPS", 2):
            ids = [self.start(f"trip {n}")["id"] for n in range(3)]
            self.assertEqual([t["id"] for t in self.client.get("/api/trips").json()], [ids[2], ids[1]])
        self.assertFalse(trips.graph.get_state(trips._config(trips._thread(int(ids[0])))).values)
        with self.Session() as db:
            self.assertIsNone(db.get(Chat, int(ids[0])))

    def test_a_chat_still_running_is_kept_until_the_next_new_chat(self):
        with patch.object(trips, "MAX_SAVED_TRIPS", 2):
            ids = [self.start(f"trip {n}")["id"] for n in range(2)]
            thread = trips._thread(int(ids[0]))
            trips._busy.add(thread)   # the oldest is planning right now
            try:
                ids.append(self.start("trip 2")["id"])
            finally:
                trips._busy.discard(thread)
            self.assertTrue(trips.graph.get_state(trips._config(thread)).values)   # its run keeps its state
            with self.Session() as db:
                self.assertIsNotNone(db.get(Chat, int(ids[0])))
            # Once it's done, the next new chat deletes it with the rest past the limit
            ids.append(self.start("trip 3")["id"])
            self.assertEqual([t["id"] for t in self.client.get("/api/trips").json()], [ids[3], ids[2]])
        self.assertFalse(trips.graph.get_state(trips._config(thread)).values)

    def test_planning_from_the_query_box_has_the_daily_plan_limit(self):
        from routes import chats
        with patch.dict(chats.LIMITS, {"plans_per_day": 2}):
            for n in range(2):
                self.assertEqual(self.client.post("/api/trips", json={"text": f"trip {n}"}).status_code, 200)
            r = self.client.post("/api/trips", json={"text": "trip 2"})
        self.assertEqual(r.status_code, 429)
        self.assertEqual(r.json()["detail"], "You've planned 2 trips today, the daily limit. Come back tomorrow.")
        self.assertEqual(len(self.client.get("/api/trips").json()), 2)   # no empty chat left behind

    def test_pause_then_resume_to_results(self):
        r = self.client.post("/api/trips", json={"text": "Chicago to Austin"})
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["pause"], {"type": "required_question", "card": CARD, "error": None})
        self.assertIsNone(body["message"])

        r = self.client.post(f"/api/trips/{body['id']}/resume", json={"resume": {"value": "fly"}})
        self.assertEqual(r.status_code, 200)
        done = r.json()
        self.assertIsNone(done["pause"])
        self.assertEqual(done["constraints"], {"mode": "fly"})
        self.assertEqual(done["results"], {"hotel_options": {"status": "ok"}})
        self.assertEqual(done["message"], "Here's your plan.")   # the plan's summary, saved as a message
        with self.Session() as db:
            self.assertEqual([(m.role, m.content, (m.data or {}).get("kind")) for m in db.get(Chat, int(body["id"])).messages],
                             [("user", "Chicago to Austin", "plan"), ("assistant", "Here's your plan.", "summary")])

        # A finished trip can't be resumed again
        r = self.client.post(f"/api/trips/{body['id']}/resume", json={"resume": {"value": "fly"}})
        self.assertEqual(r.status_code, 409)

    def test_unknown_trip_is_404(self):
        r = self.client.post("/api/trips/999/resume", json={"resume": {"value": "fly"}})
        self.assertEqual(r.status_code, 404)

    def test_empty_text_is_rejected(self):
        self.assertEqual(self.client.post("/api/trips", json={"text": ""}).status_code, 422)

    def test_errors_map_to_status_codes(self):
        for error, code in ((LocationDataMissing("Load the location tables first."), 503),
                            (LLMError("ANTHROPIC_API_KEY is not set"), 502)):
            with patch.object(trips.graph, "stream", side_effect=error):
                r = self.client.post("/api/trips", json={"text": "Chicago to Austin"})
            self.assertEqual(r.status_code, code)
            self.assertIn(str(error), r.json()["detail"])

    def test_unexpected_errors_are_logged_not_shown(self):
        secret = RuntimeError("sqlite3.OperationalError at /Users/someone/database.db")
        with patch.object(trips.graph, "stream", side_effect=secret), self.assertLogs("routes.trips", "ERROR"):
            r = self.client.post("/api/trips", json={"text": "Chicago to Austin"})
        self.assertEqual((r.status_code, r.json()["detail"]), (500, trips.GENERIC_ERROR))
        with patch.object(trips.graph, "stream", side_effect=secret), self.assertLogs("routes.trips", "ERROR"):
            r = self.client.post("/api/trips?stream=true", json={"text": "Chicago to Austin"})
        self.assertEqual(json.loads(r.text), {"error": trips.GENERIC_ERROR, "status": 500})

    def test_slow_steps_send_pings(self):
        def slow(*args, **kwargs):
            time.sleep(0.25)
            yield "updates", {"ask": {}}
        with patch.object(trips, "KEEPALIVE_SECONDS", 0.05), patch.object(trips.graph, "stream", side_effect=slow):
            r = self.client.post("/api/trips?stream=true", json={"text": "Chicago to Austin"})
        events = [json.loads(line) for line in r.text.splitlines()]
        self.assertIn({"type": "ping"}, events[:-2])
        self.assertEqual(events[-2], {"node": "ask"})
        self.assertIn("trip", events[-1])

    def test_a_second_request_on_a_busy_trip_is_409(self):
        release = threading.Event()
        def blocked(*args, **kwargs):
            release.wait(5)
            yield "updates", {"ask": {}}
        with patch.object(trips.graph, "stream", side_effect=blocked):
            events, _ = trips._start("t-busy", {})
            with self.assertRaises(HTTPException) as busy:
                trips._start("t-busy", {})
            self.assertEqual(busy.exception.status_code, 409)
            release.set()
            while events.get(timeout=5) is not trips.DONE:
                pass
        self.assertNotIn("t-busy", trips._busy)   # free again once the run ends

    def test_a_closed_stream_stops_after_the_current_step(self):
        steps, ready = [], threading.Event()
        def two_steps(*args, **kwargs):
            ready.wait(5)   # the test has closed the stream before the first step ends
            for node in ("flight_trends", "flight_search"):
                steps.append(node)
                yield "updates", {node: {}}
        with patch.object(trips.graph, "stream", side_effect=two_steps):
            events, cancel = trips._start("t-cancel", {})
            cancel.set()   # what closing the stream does
            ready.set()
            got = []
            while (event := events.get(timeout=5)) is not trips.DONE:
                got.append(event)
        self.assertEqual(steps, ["flight_trends"])
        self.assertEqual(got, [{"node": "flight_trends"}])   # no trip: the run stopped

    def test_stream_sends_each_step_then_the_trip(self):
        start = self.client.post("/api/trips", json={"text": "Chicago to Austin"}).json()
        r = self.client.post(f"/api/trips/{start['id']}/resume?stream=true", json={"resume": {"value": "fly"}})
        self.assertEqual(r.headers["content-type"], "application/x-ndjson")
        events = [json.loads(line) for line in r.text.splitlines()]
        self.assertEqual(events[:-1], [{"node": "ask"}, {"seq": 1, "type": "say", "node": "plan", "text": "Planning."},
                                       {"node": "plan"}])
        self.assertIsNone(events[-1]["trip"]["pause"])
        self.assertEqual(events[-1]["trip"]["results"], {"hotel_options": {"status": "ok"}})

    def test_stream_reports_errors_in_the_body(self):
        with patch.object(trips.graph, "stream", side_effect=LLMError("ANTHROPIC_API_KEY is not set")):
            r = self.client.post("/api/trips?stream=true", json={"text": "Chicago to Austin"})
        self.assertEqual(r.status_code, 200)  # headers were already sent
        self.assertEqual(json.loads(r.text), {"error": "The AI request failed: ANTHROPIC_API_KEY is not set", "status": 502})


class CheckpointTests(unittest.TestCase):
    def test_sqlite_trips_survive_a_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            url = f"sqlite:///{os.path.join(tmp, 'app.db')}"
            with patch.object(trips.settings, "DATABASE_URL", url):
                first = trips._checkpointer()
                self.assertIsInstance(first, trips.SqliteSaver)
                config = {"configurable": {"thread_id": "t1"}}
                fake_graph_with(first).invoke({"constraints": {}}, config)
                first.conn.close()
                # A new process: fresh connection and graph, same file
                second = trips._checkpointer()
                resumed = fake_graph_with(second).invoke(Command(resume={"value": "drive"}), config)
                second.conn.close()
        self.assertEqual(resumed["constraints"], {"mode": "drive"})

    def test_in_memory_database_keeps_trips_in_memory(self):
        with patch.object(trips.settings, "DATABASE_URL", "sqlite://"):
            self.assertIsInstance(trips._checkpointer(), InMemorySaver)


# A stand-in with several questions, shaped like clarify and extract: one node asks for the
# first missing field (pausing again with an error when the answer can't be used), and a
# typed "Springfield" gets a "Which Springfield?" card for the same field.
MODE = {"field": "mode", "text": "Fly or drive?", "input": "choice", "options": [{"value": "fly"}, {"value": "drive"}]}
WHERE = {"field": "destination", "text": "Where to?", "input": "text"}
WHICH = {"field": "destination", "text": "Which Springfield?", "input": "choice",
         "options": [{"value": "Springfield, IL"}, {"value": "Springfield, MO"}]}


class Questions(TypedDict, total=False):
    constraints: dict
    error: str | None
    hotel_options: dict


def next_card(c: dict) -> dict | None:
    if "mode" not in c:
        return MODE
    if "destination" not in c:
        return WHERE
    if c["destination"] == "Springfield":
        return WHICH
    return None


def question(state: Questions) -> dict:
    c = dict(state.get("constraints") or {})
    card = next_card(c)
    answer = interrupt({"type": "required_question", "card": card, "error": state.get("error")})
    value = (answer.get("value") or answer.get("text") or "").strip()
    if not value:
        return {"error": "Sorry, I couldn't understand that."}
    c[card["field"]] = value
    return {"constraints": c, "error": None}


def questions_graph(checkpointer=None):
    b = StateGraph(Questions)
    b.add_node("question", question)
    b.add_node("plan", lambda state: {"hotel_options": {"status": "ok"}})
    b.add_edge(START, "question")
    b.add_conditional_edges("question", lambda s: "question" if next_card(s.get("constraints") or {}) else "plan",
                            ["question", "plan"])
    b.add_edge("plan", END)
    return b.compile(checkpointer=checkpointer or InMemorySaver())


class BackTests(RouteTestCase):
    """POST /api/trips/{id}/back: return to the question before the current one."""
    def setUp(self):
        super().setUp()
        patcher = patch.object(trips, "graph", questions_graph())
        patcher.start()
        self.addCleanup(patcher.stop)

    def answer(self, trip, value):
        return self.client.post(f"/api/trips/{trip['id']}/resume", json={"resume": {"value": value}}).json()

    def back(self, trip):
        return self.client.post(f"/api/trips/{trip['id']}/back")

    @staticmethod
    def card(trip):
        return trip["pause"]["card"]["text"]

    def test_back_returns_to_the_last_question_and_forgets_its_answer(self):
        trip = self.start()
        self.assertEqual(self.card(trip), "Fly or drive?")
        self.assertFalse(trip["can_go_back"])
        self.assertEqual(self.back(trip).status_code, 409)   # nothing before the first question

        trip = self.answer(trip, "fly")
        self.assertEqual((self.card(trip), trip["can_go_back"]), ("Where to?", True))
        r = self.back(trip)
        self.assertEqual(r.status_code, 200)
        trip = r.json()
        self.assertEqual((self.card(trip), trip["can_go_back"], trip["constraints"]), ("Fly or drive?", False, {}))
        # Reopening shows the same question; answering continues from it
        self.assertEqual(self.client.get(f"/api/trips/{trip['id']}").json(), trip)
        trip = self.answer(trip, "drive")
        self.assertEqual((self.card(trip), trip["constraints"]), ("Where to?", {"mode": "drive"}))

    def test_a_follow_up_card_goes_back_to_the_question_it_followed(self):
        trip = self.answer(self.answer(self.start(), "fly"), "Springfield")
        self.assertEqual(self.card(trip), "Which Springfield?")
        trip = self.back(trip).json()   # the wrong city: back to "Where to?", not to fly or drive
        self.assertEqual((self.card(trip), trip["constraints"]), ("Where to?", {"mode": "fly"}))
        trip = self.answer(trip, "Austin")
        self.assertIsNone(trip["pause"])
        self.assertEqual(trip["constraints"], {"mode": "fly", "destination": "Austin"})

    def test_back_skips_a_question_asked_again_after_a_bad_answer(self):
        trip = self.answer(self.answer(self.start(), "fly"), "  ")
        self.assertEqual((self.card(trip), trip["pause"]["error"]), ("Where to?", "Sorry, I couldn't understand that."))
        trip = self.back(trip).json()
        self.assertEqual((self.card(trip), trip["pause"]["error"]), ("Fly or drive?", None))

    def test_back_follows_this_trip_not_the_branch_it_left(self):
        # fly → Where to? → back → drive → Where to? → back: fly or drive again, then nothing
        trip = self.answer(self.back(self.answer(self.start(), "fly")).json(), "drive")
        trip = self.back(trip).json()
        self.assertEqual((self.card(trip), trip["can_go_back"]), ("Fly or drive?", False))
        self.assertEqual(self.back(trip).status_code, 409)

    def test_back_needs_a_question_an_owner_and_an_idle_trip(self):
        trip = self.answer(self.answer(self.start(), "fly"), "Austin")
        self.assertIsNone(trip["pause"])
        self.assertEqual(self.back(trip).status_code, 409)   # planned: change the trip instead
        trip = self.answer(self.start(), "fly")
        self.signed_in = 2
        self.assertEqual(self.back(trip).status_code, 404)
        self.signed_in = 1
        trips._busy.add(trips._thread(int(trip["id"])))
        self.addCleanup(trips._busy.clear)
        self.assertEqual(self.back(trip).status_code, 409)
        self.assertEqual(self.card(self.client.get(f"/api/trips/{trip['id']}").json()), "Where to?")

    def test_back_works_on_the_sqlite_checkpoints_the_app_uses(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(trips.settings, "DATABASE_URL", f"sqlite:///{os.path.join(tmp, 'app.db')}"):
            saver = trips._checkpointer()
            self.addCleanup(saver.conn.close)
            with patch.object(trips, "graph", questions_graph(saver)):
                trip = self.back(self.answer(self.answer(self.start(), "fly"), "Springfield")).json()
                self.assertEqual((self.card(trip), trip["constraints"]), ("Where to?", {"mode": "fly"}))
                trip = self.back(trip).json()
                self.assertEqual((self.card(trip), trip["can_go_back"]), ("Fly or drive?", False))


if __name__ == "__main__":
    unittest.main()
