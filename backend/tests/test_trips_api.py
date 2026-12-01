"""Trip route tests with a tiny stand-in graph: no AI, Duffel, LiteAPI or database calls."""

import os
import unittest
from typing import TypedDict
from unittest.mock import patch

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

with patch.dict(os.environ, {
    "SECRET_KEY": "test-only-secret-key-at-least-32-bytes-long", "DATABASE_URL": "sqlite://",
}):
    from main import app
    from routes import trips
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
    return {"hotel_options": {"status": "ok"},
            "messages": [AIMessage(content="Your trip details are ready for planning.")]}


def fake_graph():
    b = StateGraph(State)
    b.add_node("ask", ask)
    b.add_node("plan", plan)
    b.add_edge(START, "ask")
    b.add_edge("ask", "plan")
    b.add_edge("plan", END)
    return b.compile(checkpointer=InMemorySaver())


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
                            (RuntimeError("ANTHROPIC_API_KEY is not set"), 502)):
            with patch.object(trips.graph, "invoke", side_effect=error):
                r = self.client.post("/api/trips", json={"text": "Chicago to Austin"})
            self.assertEqual(r.status_code, code)
            self.assertIn(str(error), r.json()["detail"])


if __name__ == "__main__":
    unittest.main()
