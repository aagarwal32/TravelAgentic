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


class TripRouteTests(unittest.TestCase):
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

    def test_trips_need_a_signed_in_user(self):
        app.dependency_overrides.pop(get_current_user)
        for method, path in (("post", "/api/trips"), ("get", "/api/trips"), ("get", "/api/trips/1"),
                             ("delete", "/api/trips/1"), ("post", "/api/trips/1/resume")):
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


if __name__ == "__main__":
    unittest.main()
