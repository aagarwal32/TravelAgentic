"""Chat route tests: a stand-in graph, an in-memory database and stand-in AI calls."""

import json
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from test_trips_api import State, ask, fake_graph, plan

with patch.dict(os.environ, {
    "SECRET_KEY": "test-only-secret-key-at-least-32-bytes-long", "DATABASE_URL": "sqlite://",
}):
    import models  # noqa: F401  registers every model on Base.metadata
    from core.security import get_current_user
    from db.database import Base, get_db
    from main import app
    from models.chat import Chat, Message
    from models.user import User
    from routes import chats, trips
    from services.agent.llm import LLMError
    from services.agent.plan_facts import fallback_summary, plan_facts


class HotelsState(State, total=False):
    hotels_only: bool
    pending_answers: list
    cards_error: str | None
    area_suggestion: str | None
    hotel_answers: dict | None


def ask_hotels(state: HotelsState) -> dict:
    if state.get("hotel_answers"):   # given up front: nothing asked
        return {"hotel_answers": None}
    reply = interrupt({"type": "hotel_cards", "cards": [], "error": None})
    if reply.get("cancel"):
        return {"hotels_only": False}
    return {}


def hotels_graph():
    """The stand-in graph plus a Search hotels path, like the real one: START goes to the hotel
    cards when hotels_only is set, and Cancel ends without planning."""
    b = StateGraph(HotelsState)
    b.add_node("ask", ask)
    b.add_node("ask_hotels", ask_hotels)
    b.add_node("plan", lambda state: {**plan(state), "hotels_only": False})
    b.add_conditional_edges(START, lambda s: "ask_hotels" if s.get("hotels_only") else "ask", ["ask", "ask_hotels"])
    b.add_edge("ask", "plan")
    b.add_conditional_edges("ask_hotels", lambda s: "plan" if s.get("hotels_only") else END, ["plan", END])
    b.add_edge("plan", END)
    return b.compile(checkpointer=InMemorySaver())


def lines(response) -> list[dict]:
    return [json.loads(line) for line in response.text.splitlines() if line]


class ChatRouteTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(engine)
        self.addCleanup(engine.dispose)
        self.Session = sessionmaker(bind=engine)
        with self.Session() as db:
            db.add_all([User(username="alice", email="alice@example.com"), User(username="bob", email="bob@example.com")])
            db.commit()
        self.replies = []   # what each stand-in chat reply got: (instructions, history)

        def reply(model, instructions, history):
            self.replies.append((instructions, history))
            yield from ("Where are ", "you leaving from?")
        for patcher in (patch.object(trips, "graph", fake_graph()),
                        patch.object(trips, "start_state", lambda text, model: {"constraints": {}}),
                        patch.object(trips, "sessions", self.Session),
                        patch.object(trips, "generate", lambda *args: "Here's your plan."),
                        patch.object(chats, "stream_chat", reply),
                        patch.object(chats, "generate", lambda *args: "Fly from Chicago to Austin in March")):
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

    def start(self, text="Somewhere warm in March"):
        events = lines(self.client.post("/api/chats", json={"text": text}))
        return events[0]["chat"]["id"], events

    def test_a_new_chat_streams_the_reply_and_saves_both_messages(self):
        chat_id, events = self.start()
        self.assertEqual([e["type"] for e in events], ["chat", "text", "text", "message"])
        self.assertEqual("".join(e["delta"] for e in events if e["type"] == "text"), "Where are you leaving from?")
        self.assertEqual(events[-1]["message"]["content"], "Where are you leaving from?")
        chat = self.client.get(f"/api/chats/{chat_id}").json()
        self.assertEqual([(m["role"], m["content"]) for m in chat["messages"]],
                         [("user", "Somewhere warm in March"), ("assistant", "Where are you leaving from?")])
        self.assertIsNone(chat["trip"])   # no plan yet
        self.assertEqual(self.client.get("/api/trips").json()[0]["status"], "chatting")

    def test_replies_get_the_conversation_and_never_a_plan_before_one_exists(self):
        chat_id, _ = self.start()
        lines(self.client.post(f"/api/chats/{chat_id}/messages", json={"text": "From Chicago"}))
        instructions, history = self.replies[-1]
        self.assertEqual([turn["role"] for turn in history], ["user", "assistant", "user"])
        self.assertEqual(history[-1]["content"], "From Chicago")
        self.assertNotIn(chats.CHAT_PLAN_FACTS, instructions)

    def test_plan_condenses_the_chat_then_plans_and_summarizes(self):
        chat_id, _ = self.start("Chicago to Austin sometime in March")
        trip = self.client.post(f"/api/chats/{chat_id}/plan").json()
        self.assertEqual(trip["pause"]["type"], "required_question")   # the planner asks what's missing
        trip = self.client.post(f"/api/trips/{chat_id}/resume", json={"resume": {"value": "fly"}}).json()
        self.assertEqual(trip["message"], "Here's your plan.")
        messages = self.client.get(f"/api/chats/{chat_id}").json()["messages"]
        self.assertEqual([(m["role"], m["kind"]) for m in messages],
                         [("user", "chat"), ("assistant", "chat"), ("user", "plan"), ("assistant", "summary")])
        self.assertEqual(messages[2]["content"], "Fly from Chicago to Austin in March")
        # After planning, replies get the plan's facts
        with patch.object(chats, "plan_facts", lambda values: {"recommended_flight": {"total_usd": 248.3}}):
            lines(self.client.post(f"/api/chats/{chat_id}/messages", json={"text": "Is that nonstop?"}))
        self.assertIn('"total_usd":248.3', self.replies[-1][0])

    def test_the_summary_leads_with_the_budget_note_in_code_not_the_ai(self):
        seen = []
        facts = {"hotels": [], "budget_note": "No hotel fits the $600.00 budget; these are the 3 cheapest found."}

        def summary(model, prompt, text):
            seen.append(text)
            return "Here's your plan."
        chat_id, _ = self.start()
        with patch.object(trips, "plan_facts", lambda values: facts), patch.object(trips, "generate", summary):
            self.client.post(f"/api/chats/{chat_id}/plan")
            trip = self.client.post(f"/api/trips/{chat_id}/resume", json={"resume": {"value": "fly"}}).json()
        self.assertEqual(trip["message"], "No hotel fits the $600.00 budget; these are the 3 cheapest found. Here's your plan.")
        self.assertNotIn("budget_note", seen[0])

    def test_the_summary_leads_with_a_missed_area_in_code_not_the_ai(self):
        seen = []
        facts = {"hotels": [], "area_note": "You asked to stay near Walt Disney World Resort, but it's too far."}

        def summary(model, prompt, text):
            seen.append(text)
            return "Here's your plan."
        chat_id, _ = self.start()
        with patch.object(trips, "plan_facts", lambda values: facts), patch.object(trips, "generate", summary):
            self.client.post(f"/api/chats/{chat_id}/plan")
            trip = self.client.post(f"/api/trips/{chat_id}/resume", json={"resume": {"value": "fly"}}).json()
        self.assertEqual(trip["message"], "You asked to stay near Walt Disney World Resort, but it's too far. Here's your plan.")
        self.assertNotIn("area_note", seen[0])   # not said twice

    def test_planning_again_starts_the_plan_over(self):
        chat_id, _ = self.start()
        self.client.post(f"/api/chats/{chat_id}/plan")
        self.client.post(f"/api/trips/{chat_id}/resume", json={"resume": {"value": "fly"}})
        again = self.client.post(f"/api/chats/{chat_id}/plan").json()
        self.assertIsNotNone(again["pause"])   # a fresh run, paused on its first card again

    def test_stopping_the_questions_goes_back_to_chatting(self):
        chat_id, _ = self.start()
        self.client.post(f"/api/chats/{chat_id}/plan")   # paused on its first card
        chat = self.client.post(f"/api/chats/{chat_id}/plan/stop").json()
        self.assertIsNone(chat["trip"])
        plan = [m for m in chat["messages"] if m["kind"] == "plan"]
        self.assertTrue(plan[-1]["stopped"])
        self.assertEqual(self.client.get("/api/trips").json()[0]["status"], "chatting")
        # The chat carries on, and its reply knows nothing was planned
        lines(self.client.post(f"/api/chats/{chat_id}/messages", json={"text": "Actually, what about April?"}))
        self.assertIn("stopped before answering the planner's questions", self.replies[-1][1][-1]["content"])
        self.assertNotIn(chats.CHAT_PLAN_FACTS, self.replies[-1][0])
        # Planning again works, and still counts the stopped plan
        with patch.dict(chats.LIMITS, {"plans_per_chat": 1}):
            self.assertEqual(self.client.post(f"/api/chats/{chat_id}/plan").status_code, 429)
        self.assertIsNotNone(self.client.post(f"/api/chats/{chat_id}/plan").json()["pause"])

    def test_only_questions_can_be_stopped(self):
        chat_id, _ = self.start()
        self.assertEqual(self.client.post(f"/api/chats/{chat_id}/plan/stop").status_code, 409)   # nothing planned
        self.client.post(f"/api/chats/{chat_id}/plan")
        self.client.post(f"/api/trips/{chat_id}/resume", json={"resume": {"value": "fly"}})
        self.assertEqual(self.client.post(f"/api/chats/{chat_id}/plan/stop").status_code, 409)   # finished
        self.assertIsNotNone(self.client.get(f"/api/chats/{chat_id}").json()["trip"])   # and kept

    def test_a_running_step_cant_be_stopped(self):
        chat_id, _ = self.start()
        self.client.post(f"/api/chats/{chat_id}/plan")
        trips._busy.add(trips._thread(int(chat_id)))
        try:
            r = self.client.post(f"/api/chats/{chat_id}/plan/stop")
        finally:
            trips._busy.discard(trips._thread(int(chat_id)))
        self.assertEqual(r.status_code, 409)
        self.assertIsNotNone(self.client.get(f"/api/chats/{chat_id}").json()["trip"])

    def test_an_edit_plans_its_own_request_without_condensing(self):
        chat_id, _ = self.start()
        with patch.object(chats, "generate", side_effect=AssertionError("no condensing for an edit")):
            self.client.post(f"/api/chats/{chat_id}/plan", json={"request": "Fly from Chicago to Austin, 3 nights"})
        plan = [m for m in self.client.get(f"/api/chats/{chat_id}").json()["messages"] if m["kind"] == "plan"]
        self.assertEqual(plan[-1]["content"], "Fly from Chicago to Austin, 3 nights")

    def test_limits_return_a_message_not_a_crash(self):
        chat_id, _ = self.start()
        with patch.object(chats, "MAX_MESSAGES_PER_CHAT", 1), patch.dict(chats.LIMITS, {"messages_per_chat": 1}):
            r = self.client.post(f"/api/chats/{chat_id}/messages", json={"text": "From Chicago"})
        self.assertEqual(r.status_code, 429)
        self.assertIn("Start a new chat", r.json()["detail"])
        with patch.dict(chats.LIMITS, {"plans_per_chat": 1}):
            self.assertEqual(self.client.post(f"/api/chats/{chat_id}/plan").status_code, 200)
            r = self.client.post(f"/api/chats/{chat_id}/plan")
        self.assertEqual(r.status_code, 429)
        with patch.dict(chats.LIMITS, {"messages_per_day": 1}):
            r = self.client.post("/api/chats", json={"text": "Another trip"})
        self.assertEqual(r.status_code, 429)
        self.assertEqual(len(self.client.get("/api/trips").json()), 1)   # no empty chat left behind

    def test_chats_are_private_and_need_sign_in(self):
        chat_id, _ = self.start()
        self.signed_in = 2
        self.assertEqual(self.client.get(f"/api/chats/{chat_id}").status_code, 404)
        self.assertEqual(self.client.post(f"/api/chats/{chat_id}/messages", json={"text": "hi"}).status_code, 404)
        self.assertEqual(self.client.post(f"/api/chats/{chat_id}/plan").status_code, 404)
        self.assertEqual(self.client.post(f"/api/chats/{chat_id}/plan/stop").status_code, 404)
        app.dependency_overrides.pop(get_current_user)
        self.assertEqual(self.client.post("/api/chats", json={"text": "hi"}).status_code, 401)

    def test_no_messages_while_the_plan_runs(self):
        chat_id, _ = self.start()
        trips._busy.add(trips._thread(int(chat_id)))
        try:
            r = self.client.post(f"/api/chats/{chat_id}/messages", json={"text": "hi"})
        finally:
            trips._busy.discard(trips._thread(int(chat_id)))
        self.assertEqual(r.status_code, 409)

    def test_ai_errors_arrive_in_the_stream(self):
        def broken(*args):
            raise LLMError("Rate limited by the Anthropic API. Try again shortly.")
            yield
        with patch.object(chats, "stream_chat", broken):
            _, events = self.start()
        self.assertEqual(events[-1], {"error": "The AI request failed: Rate limited by the Anthropic API. Try again shortly.",
                                      "status": 502})


class SearchHotelsRouteTests(ChatRouteTests):
    """Search hotels on a finished plan (the chat's suggestion): same plan, flights kept."""
    def setUp(self):
        super().setUp()
        for patcher in (patch.object(trips, "graph", hotels_graph()),
                        patch.object(chats, "suggest_area", lambda model, c: "Balboa Park")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def planned(self):
        chat_id, _ = self.start()
        self.client.post(f"/api/chats/{chat_id}/plan")
        self.client.post(f"/api/trips/{chat_id}/resume", json={"resume": {"value": "fly"}})
        return chat_id

    def test_search_hotels_adds_to_the_plan_with_a_new_summary_and_isnt_a_plan(self):
        chat_id = self.planned()
        used = self.client.get(f"/api/chats/{chat_id}").json()["usage"]
        trip = self.client.post(f"/api/chats/{chat_id}/plan/hotels").json()
        self.assertEqual(trip["pause"]["type"], "hotel_cards")
        self.assertFalse(trip["can_go_back"])   # Back would reopen the plan's own questions
        state = trips.graph.get_state(trips._config(trips._thread(int(chat_id)))).values
        self.assertEqual(state["area_suggestion"], "Balboa Park")
        trip = self.client.post(f"/api/trips/{chat_id}/resume", json={"resume": {"answers": {}}}).json()
        self.assertEqual(trip["message"], "Here's your plan.")
        chat = self.client.get(f"/api/chats/{chat_id}").json()
        self.assertEqual([m["kind"] for m in chat["messages"]][-4:], ["plan", "summary", "hotels", "summary"])
        self.assertEqual(chat["messages"][-2]["content"], "Search hotels in your destination")
        self.assertEqual(chat["usage"], used)   # neither a plan nor a message
        # The chat's reply knows the first summary came before the hotel search
        lines(self.client.post(f"/api/chats/{chat_id}/messages", json={"text": "Which hotel?"}))
        history = self.replies[-1][1]
        self.assertIn("(Summary of the current plan before its latest hotel search, since updated", history[-4]["content"])
        self.assertIn("(Pressed Search hotels", history[-3]["content"])
        self.assertEqual(history[-2]["content"], "Here's your plan.")   # the new summary, unmarked

    def test_only_a_finished_plan_can_search_hotels(self):
        chat_id, _ = self.start()
        self.assertEqual(self.client.post(f"/api/chats/{chat_id}/plan/hotels").status_code, 409)   # nothing planned
        self.client.post(f"/api/chats/{chat_id}/plan")
        self.assertEqual(self.client.post(f"/api/chats/{chat_id}/plan/hotels").status_code, 409)   # still asking
        self.assertNotIn("hotels", [m["kind"] for m in self.client.get(f"/api/chats/{chat_id}").json()["messages"]])

    def test_cancel_leaves_the_plan_as_it_was(self):
        chat_id = self.planned()
        self.assertEqual(self.client.post(f"/api/chats/{chat_id}/plan/hotels/stop").status_code, 409)   # nothing open
        self.client.post(f"/api/chats/{chat_id}/plan/hotels")
        chat = self.client.post(f"/api/chats/{chat_id}/plan/hotels/stop").json()
        self.assertIsNone(chat["trip"]["pause"])
        self.assertEqual(chat["trip"]["results"]["hotel_options"], {"status": "ok"})
        self.assertEqual([(m["kind"], m["stopped"]) for m in chat["messages"]][-2:], [("summary", False), ("hotels", True)])
        # The plan's first summary is still the current one
        history = chats._history(self.Session().scalars(select(Message).order_by(Message.id)).all())
        self.assertIn("then cancelled, so nothing changed", history[-1]["content"])
        self.assertNotIn("since updated", json.dumps(history))


    def test_a_hotel_only_edit_searches_at_once_and_says_what_changed(self):
        chat_id = self.planned()
        trip = self.client.post(f"/api/chats/{chat_id}/plan/hotels",
                                json={"answers": {"trip_nights": {"value": 4}}}).json()
        self.assertIsNone(trip["pause"])
        self.assertEqual(trip["message"], "Here's your plan.")
        messages = self.client.get(f"/api/chats/{chat_id}").json()["messages"]
        self.assertEqual(messages[-2]["content"], "Search hotels in your destination for 4 nights")
        self.client.post(f"/api/chats/{chat_id}/plan/hotels", json={"answers": {"hotel_preferences": {"text": "Pool"}}})
        messages = self.client.get(f"/api/chats/{chat_id}").json()["messages"]
        self.assertEqual(messages[-2]["content"], "Search hotels in your destination with new hotel wishes: Pool")
        # Only the nights and the hotel wishes can be given this way
        bad = self.client.post(f"/api/chats/{chat_id}/plan/hotels", json={"answers": {"budget": {"value": 1}}})
        self.assertEqual(bad.status_code, 422)

    def test_a_chat_searches_hotels_at_most_ten_times(self):
        chat_id = self.planned()
        for _ in range(chats.MAX_HOTEL_SEARCHES_PER_CHAT - 1):
            self.client.post(f"/api/chats/{chat_id}/plan/hotels", json={"answers": {"trip_nights": {"value": 2}}})
        # A cancelled one doesn't count
        self.client.post(f"/api/chats/{chat_id}/plan/hotels")
        self.client.post(f"/api/chats/{chat_id}/plan/hotels/stop")
        self.client.post(f"/api/chats/{chat_id}/plan/hotels", json={"answers": {"trip_nights": {"value": 2}}})
        over = self.client.post(f"/api/chats/{chat_id}/plan/hotels")
        self.assertEqual((over.status_code, over.json()["detail"]), (429, chats.HOTEL_LIMIT_TEXT))


class ChatPromptTests(unittest.TestCase):
    def test_the_agent_answers_first_and_asks_at_most_two_main_questions(self):
        # A question before planning was met with a list of trip questions instead of an answer
        from services.agent.prompts import CHAT_PROMPT
        self.assertIn("Always answer what they asked first", CHAT_PROMPT)
        self.assertIn("at most two short questions", CHAT_PROMPT)
        self.assertIn("Never list\neverything the planner needs", CHAT_PROMPT)


class HistoryTests(unittest.TestCase):
    def test_turns_alternate_start_with_the_user_and_mark_plan_requests(self):
        msgs = [Message(role="assistant", content="Hi!"), Message(role="user", content="Chicago to Austin"),
                Message(role="user", content="Fly from Chicago to Austin", data={"kind": "plan"}),
                Message(role="assistant", content="Here's your plan.", data={"kind": "summary"}),
                Message(role="assistant", content="Anything else?")]
        history = chats._history(msgs)
        self.assertEqual([turn["role"] for turn in history], ["user", "assistant"])
        self.assertTrue(history[0]["content"].startswith("Chicago to Austin\n\n(Pressed Plan this trip: Fly from Chicago to Austin."))
        self.assertIn("question cards may have changed details", history[0]["content"])
        self.assertEqual(history[1]["content"], "Here's your plan.\n\nAnything else?")

    # Planned Nashville, then planned again and answered Tampa on a card: the reply took the
    # Nashville summary for its own mistake and "corrected" it
    PLANNED_TWICE = [
        Message(role="user", content="Fly from Nashville to Kansas City", data={"kind": "plan"}),
        Message(role="assistant", content="Your flight is BNA to MCI.", data={"kind": "summary"}),
        Message(role="user", content="Fly from Nashville to Kansas City.", data={"kind": "plan"}),
        Message(role="assistant", content="Your flight is TPA to MCI.", data={"kind": "summary"}),
        Message(role="user", content="Which hotel is closest to downtown?")]

    def test_an_earlier_plan_is_marked_as_replaced(self):
        history = chats._history(self.PLANNED_TWICE)
        self.assertEqual([turn["role"] for turn in history], ["user", "assistant", "user", "assistant", "user"])
        self.assertIn("earlier plan, since replaced: Fly from Nashville", history[0]["content"])
        self.assertEqual(history[1]["content"], "(Summary of an earlier plan, since replaced: Your flight is BNA to MCI.)")
        self.assertIn("question cards may have changed details", history[2]["content"])
        self.assertEqual(history[3]["content"], "Your flight is TPA to MCI.")   # the current plan's, unmarked

    def test_planning_again_starts_from_what_the_last_plan_used(self):
        transcript = chats._transcript(self.PLANNED_TWICE, {"from": "Tampa, FL", "to": "Kansas City, MO"})
        self.assertEqual(transcript.splitlines(), [
            "Traveler (an earlier plan, since replaced): Fly from Nashville to Kansas City",
            "Traveler: Fly from Nashville to Kansas City.",
            'Agent (the trip the latest plan used, after the traveler\'s answers): {"from":"Tampa, FL","to":"Kansas City, MO"}',
            "Traveler: Which hotel is closest to downtown?"])
        self.assertNotIn("the latest plan used", chats._transcript(self.PLANNED_TWICE, None))   # still on its cards

    def test_a_stopped_plan_is_marked_so(self):
        msgs = [Message(role="user", content="Fly from Chicago to Austin", data={"kind": "plan", "stopped": True}),
                Message(role="user", content="Make it April")]
        self.assertIn("stopped before answering the planner's questions, so nothing was planned",
                      chats._history(msgs)[0]["content"])
        self.assertEqual(chats._transcript(msgs, None).splitlines()[0],
                         "Traveler (started planning, then stopped before answering the planner's questions): Fly from Chicago to Austin")


class PlanFactsTests(unittest.TestCase):
    VALUES = {
        "constraints": {"origin_place": {"city": "Chicago", "state": "IL"}, "destination_place": {"city": "Austin", "state": "TX"},
                        "mode": "fly", "travelers": 1, "budget": 1500},
        "flight_offers": {"status": "ok", "recommended_offer_id": "o1", "coverage": [
            {"airline": "Delta Air Lines", "market_share": 0.4, "airports": "ORD → AUS"}], "shortlist": [{
                "offer_id": "o1", "total_amount": 315.13, "tags": ["best_balance"],
                "outbound": {"origin": "ORD", "destination": "AUS", "depart_at": "2027-03-05T08:00", "stops": 0, "carriers": ["United"]},
                "inbound": {"origin": "AUS", "destination": "ORD", "depart_at": "2027-03-09T17:00", "stops": 0, "carriers": ["United"]}}]},
        "hotel_options": {"status": "ok", "sandbox": True, "checkin": "2027-03-05", "checkout": "2027-03-09", "picks": [
            {"role": "cheapest", "name": "Downtown Inn", "total_price": 412.0, "per_night": 103.0, "rating": 8.1, "distance_km": 1.2}]},
    }

    def test_facts_hold_only_the_results_numbers(self):
        facts = plan_facts(self.VALUES)
        self.assertEqual(facts["recommended_flight"]["total_usd"], 315.13)
        self.assertEqual(facts["hotels"][0]["total_usd"], 412.0)
        self.assertEqual(facts["budget_left_usd"], round(1500 - 315.13 - 412.0, 2))
        self.assertTrue(any("Delta" in note for note in facts["notes"]))
        self.assertTrue(any("sandbox" in note for note in facts["notes"]))
        self.assertIsNone(plan_facts({"constraints": {}}))   # nothing planned yet

    def over_budget(self, hotel_budget, flight=True):
        picks = [{"role": "over_budget", "name": n, "total_price": t, "per_night": t / 4, "rating": 7.0, "distance_km": 2.0}
                 for n, t in (("Budget Inn", 820.0), ("Motel Six", 860.0), ("Value Stay", 910.0))]
        values = {**self.VALUES, "hotel_options": {**self.VALUES["hotel_options"], "over_budget": True,
                                                   "hotel_budget": hotel_budget, "picks": picks}}
        if not flight:
            values = {k: v for k, v in values.items() if k != "flight_offers"}
        return plan_facts(values)

    def test_over_budget_hotels_come_with_a_note_that_leads_the_summary(self):
        note = self.over_budget(600.0)["budget_note"]
        self.assertEqual(note, "No hotel fits the $600.00 left for hotels after the flight; these are the 3 cheapest found, "
                               "from $820.00. Check their exact room prices, or raise the hotel budget with Edit hotel search.")
        self.assertTrue(self.over_budget(600.0, flight=False)["budget_note"].startswith("No hotel fits the $600.00 budget;"))
        self.assertTrue(self.over_budget(0.0)["budget_note"].startswith("The flight uses the whole budget"))
        self.assertNotIn("budget_note", plan_facts(self.VALUES))   # hotels that fit: no note

    def test_a_hotel_budget_of_your_own_is_named_and_going_over_the_trip_budget_is_said(self):
        own = {**self.VALUES["hotel_options"], "budget_set": True, "hotel_budget": 1400.0,
               "picks": [{**self.VALUES["hotel_options"]["picks"][0], "total_price": 1300.0}]}
        facts = plan_facts({**self.VALUES, "hotel_options": own})
        self.assertEqual(facts["hotel_budget_usd"], 1400.0)
        self.assertEqual(facts["over_total_note"], "With your $1,400.00 hotel budget, the flight and the cheapest hotel "
                                                   "come to $1,615.13, $115.13 over the $1,500.00 trip budget.")
        self.assertTrue(fallback_summary(facts).startswith("With your $1,400.00 hotel budget"))
        self.assertNotIn("over_total_note", plan_facts(self.VALUES))
        over = {**self.VALUES["hotel_options"], "budget_set": True, "hotel_budget": 300.0, "over_budget": True}
        self.assertTrue(plan_facts({**self.VALUES, "hotel_options": over})["budget_note"].startswith(
            "No hotel fits your $300.00 hotel budget;"))
        self.assertTrue(fallback_summary(self.over_budget(600.0)).startswith("No hotel fits"))

    def with_area(self, status, name="Walt Disney World Resort"):
        hotels = {**self.VALUES["hotel_options"], "area": {
            "query": "Walt Disney World Resort, Orlando, FL", "status": status, "name": name, "km_from_city_center": 30}}
        return plan_facts({**self.VALUES, "hotel_options": hotels})

    def test_hotel_distances_say_where_they_are_measured_from(self):
        self.assertEqual(plan_facts(self.VALUES)["stay"]["hotels_near"], "the city center")
        facts = self.with_area("used")
        self.assertEqual(facts["stay"]["hotels_near"], "Walt Disney World Resort")
        self.assertNotIn("area_note", facts)

    def test_a_missed_area_is_said_plainly(self):
        facts = self.with_area("over_budget")
        self.assertEqual(facts["stay"]["hotels_near"], "the city center")
        self.assertEqual(facts["area_note"], "You asked to stay near Walt Disney World Resort, but nothing near "
                         "Walt Disney World Resort fits the budget, so these hotels are near the city center.")
        self.assertIn("couldn't find Walt Disney World Resort, Orlando, FL", self.with_area("not_found", name=None)["area_note"])
        self.assertTrue(fallback_summary(facts).startswith("You asked to stay near Walt Disney World Resort"))

    def test_fallback_summary_when_the_ai_is_unavailable(self):
        text = fallback_summary(plan_facts(self.VALUES))
        self.assertIn("ORD to AUS for $315.13, nonstop", text)
        self.assertIn("Downtown Inn at $412.00", text)
        self.assertIn("$772.87 of the budget", text)


if __name__ == "__main__":
    unittest.main()
