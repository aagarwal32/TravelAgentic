"""Trip route tests with a tiny stand-in graph: no AI, Duffel, LiteAPI or database calls."""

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

with patch.dict(os.environ, {
    "SECRET_KEY": "test-only-secret-key-at-least-32-bytes-long", "DATABASE_URL": "sqlite://",
}):
    from main import app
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
        self.client = TestClient(app)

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
        self.assertEqual(done["message"], "Your trip details are ready for planning.")

        # A finished trip can't be resumed again
        r = self.client.post(f"/api/trips/{body['id']}/resume", json={"resume": {"value": "fly"}})
        self.assertEqual(r.status_code, 409)

    def test_unknown_trip_is_404(self):
        r = self.client.post("/api/trips/nope/resume", json={"resume": {"value": "fly"}})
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
