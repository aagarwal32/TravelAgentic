"""Local card demo. Run from backend: python -m services.agent.graph"""
import argparse
import json
from datetime import date
from uuid import uuid4
from pathlib import Path
from langchain_core.messages import AIMessage
from langgraph.graph import START, END, StateGraph
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command, interrupt
from services.agent.state import OPTIONAL, TripConstraints, TripState
from services.agent.report import FORMATTERS, format_trip
from services.agent.nodes.extract import extract
from services.agent.nodes.clarify import NIGHTS_FOR_HOTELS, build_card, clarify, to_pending, wants_hotel
from services.agent.nodes.flight_search import flight_search
from services.agent.nodes.flight_trends import flight_trends
from services.agent.nodes.hotel_search import budget_left, hotel_search, recommended_offer, stay_dates
from services.location_service import LocationDataMissing

# Planning nodes after intake, in order, with the TripState key each one writes
PLANNING_RESULTS = {"flight_trends": "flight_trends", "flight_search": "flight_offers",
                    "hotel_search": "hotel_options"}


def ask_optional(state: TripState) -> dict:
    """Pause once with every optional card still open; unanswered cards count as skipped."""
    c = TripConstraints(**state["constraints"])
    skipped = list(state.get("skipped", []))
    # The hotel card is asked even when the request already said something about hotels:
    # it starts filled in with that (tags and text), so more can be added or some removed
    fields = [f for f in OPTIONAL if (getattr(c, f) is None or f == "hotel_preferences") and f not in skipped]
    if c.mode == "drive":
        fields = [f for f in fields if f != "max_connections"]
    # A one-way flight has no return to measure the stay by (a drive's nights are required); without nights the hotel
    # search has nothing to price, so offer the nights card here (optional: a one-way
    # trip may need no hotel).
    if c.trip_type == "one_way" and c.trip_nights is None and "trip_nights" not in skipped:
        fields.append("trip_nights")
    if not fields:
        return {"optional_asked": True}
    cards = [build_card(f, c, area_suggestion=state.get("area_suggestion")) for f in fields]
    reply = interrupt({"type": "optional_cards", "cards": cards, "error": state.get("cards_error")})
    answers = reply.get("answers", {}) if isinstance(reply, dict) else {}
    pending = []
    for card in cards:
        if card["field"] not in answers:
            continue
        try:
            pending.append(to_pending(card, answers[card["field"]]))
        except ValueError:
            pass  # wrong kind for the card: treated as unanswered, so it's skipped below
    answered = {a["field"] for a in pending}
    if ("trip_nights" in fields and "trip_nights" not in answered and "hotel_preferences" in fields
            and wants_hotel(c, answers)):
        # Hotel wishes without nights: hotels can't be searched, so the cards are asked again
        # (the hotel card filled in with the wishes) instead of skipping hotels silently. The
        # frontend asks for nights first; this catches anything that gets past it.
        later = ("trip_nights", "hotel_preferences")
        skipped += [f for f in fields if f not in answered and f not in later]
        return {"pending_answers": pending, "skipped": skipped, "cards_error": NIGHTS_FOR_HOTELS}
    skipped += [f for f in fields if f not in answered]
    return {"pending_answers": pending, "skipped": skipped, "optional_asked": True, "cards_error": None}


def _money(amount: float) -> str:
    return f"${amount:,.0f}" if amount == int(amount) else f"${amount:,.2f}"


def hotel_budget_card(state: TripState, c: TripConstraints) -> dict:
    """The Search hotels step's hotel budget: prefilled with the traveler's own (set on an
    earlier search) or what's left of the trip budget after the flight, with a note saying
    which. Left as it is, nothing changes; a new amount is used for this plan's hotels only.
    Whole dollars: the number box takes no cents."""
    left = round(budget_left(state))
    flight = recommended_offer(state.get("flight_offers"))
    own = state.get("hotel_budget_set")
    if own is not None:
        value = round(own)
        note = f"Your hotel budget from the last hotel search. {_money(left)} of the trip budget is left after the flight."
    elif flight is not None and c.budget:
        value = left
        note = (f"Prefilled with the {_money(left)} left of your {_money(c.budget)} budget after the "
                f"{_money(flight['total_amount'])} flight. Change it if you like.")
    else:
        value = left
        note = f"Prefilled with your {_money(left)} trip budget. Change it if you like."
    card = {"field": "hotel_budget", "text": "What's your hotel budget for the whole stay, in USD?",
            "input": "number", "min": 1, "note": note}
    if value >= 1:
        card["prefill_value"] = value
    else:
        card["note"] = "The flight uses the whole trip budget. Add a hotel budget to search hotels within it."
    return card


def ask_hotels(state: TripState) -> dict:
    """Hotels for a finished plan, without searching flights again: the nights (required:
    prefilled when the stay is measured in nights, empty when the trip has none), the hotel card
    and the hotel budget. Answered, extract saves them and hotel_search runs; {"cancel": true}
    leaves the plan as it was. Started by POST /chats/{id}/plan/hotels, which can also give
    the answers up front (a hotel-only boarding-pass edit): then nothing is asked."""
    c = TripConstraints(**state["constraints"])
    needs_nights = stay_dates(state) is None and c.trip_nights is None
    # A one-way flight's or a drive's stay is its nights, so they can change without new
    # flights; a round trip's stay follows its return flight
    by_nights = c.trip_nights is not None and (c.mode == "drive" or c.trip_type == "one_way")
    fields = (["trip_nights"] if needs_nights or by_nights else []) + ["hotel_preferences"]
    cards = [build_card(f, c, area_suggestion=state.get("area_suggestion")) for f in fields]
    if fields[0] == "trip_nights":
        cards[0]["required"] = True
        if by_nights:
            cards[0]["prefill_value"] = c.trip_nights
    cards.append(hotel_budget_card(state, c))
    preset = state.get("hotel_answers")
    if preset is not None:
        reply = {"answers": preset}
    else:
        reply = interrupt({"type": "hotel_cards", "cards": cards, "error": state.get("cards_error")})
    if isinstance(reply, dict) and reply.get("cancel"):
        return {"hotels_only": False, "cards_error": None, "pending_answers": [], "hotel_answers": None}
    answers = dict(reply.get("answers", {})) if isinstance(reply, dict) else {}
    out: dict = {"hotel_answers": None}
    budget = answers.pop("hotel_budget", None)
    if isinstance(budget, dict) and isinstance(budget.get("value"), (int, float)) and not isinstance(budget["value"], bool):
        if budget["value"] > 0:
            out["hotel_budget_set"] = round(float(budget["value"]), 2)
    pending = []
    for card in cards:
        if card["field"] in answers:
            try:
                pending.append(to_pending(card, answers[card["field"]]))
            except ValueError:
                pass
    answered = {a["field"] for a in pending}
    if needs_nights and "trip_nights" not in answered:
        return {**out, "pending_answers": pending, "cards_error": NIGHTS_FOR_HOTELS}
    # Answered now: no longer skipped (extract skips the hotel card again if it was cleared)
    skipped = [f for f in state.get("skipped", []) if f not in answered]
    return {**out, "pending_answers": pending, "skipped": skipped, "cards_error": None}


def route_start(state: TripState) -> str:
    return "ask_hotels" if state.get("hotels_only") else "extract"


def route_after_hotel_cards(state: TripState) -> str:
    return "extract" if state.get("hotels_only") else END


def route_after_extract(state: TripState) -> str:
    if state.get("hotels_only"):
        # Searching hotels for a finished plan: the flights stay as they are. Without a stay
        # length yet (nights not given), the hotel cards are asked again.
        if stay_dates(state) is None and state["constraints"].get("trip_nights") is None:
            return "ask_hotels"
        return "hotel_search"
    if state["missing"]:
        return "clarify"
    if not state.get("optional_asked"):
        return "ask_optional"
    # Intake is done: flying trips start with fare trends; driving trips skip both
    # flight nodes and go straight to hotels
    if state["constraints"].get("mode") == "fly":
        return "flight_trends"
    return "hotel_search"


def next_step(state: TripState) -> dict:
    # Replace this node with the evaluator when its implementation lands.
    return {"messages": [AIMessage(content="Your trip details are ready for planning.")], "hotels_only": False}


def build_graph(checkpointer=None):
    builder = StateGraph(TripState)
    builder.add_node("extract", extract)
    builder.add_node("clarify", clarify)
    builder.add_node("ask_optional", ask_optional)
    builder.add_node("ask_hotels", ask_hotels)
    builder.add_node("flight_trends", flight_trends)
    builder.add_node("flight_search", flight_search)
    builder.add_node("hotel_search", hotel_search)
    builder.add_node("planning", next_step)
    builder.add_conditional_edges(START, route_start, ["extract", "ask_hotels"])
    builder.add_conditional_edges("extract", route_after_extract,
                                  ["clarify", "ask_optional", "ask_hotels", "flight_trends", "hotel_search"])
    builder.add_conditional_edges("ask_hotels", route_after_hotel_cards, ["extract", END])
    builder.add_edge("clarify", "extract")
    builder.add_edge("ask_optional", "extract")
    builder.add_edge("flight_trends", "flight_search")
    builder.add_edge("flight_search", "hotel_search")
    builder.add_edge("hotel_search", "planning")
    builder.add_edge("planning", END)
    return builder.compile(checkpointer=checkpointer or InMemorySaver())


def start_state(request: str, model: str) -> dict:
    return {"pending_answers": [{"field": None, "question": None, "text": request}],
            "model": model, "constraints": {}, "missing": [], "skipped": []}


def parse_line(card: dict, line: str) -> dict | None:
    """Turn a typed line into a resume answer, like the frontend's widget would.

    Picker cards accept only a value that fits them; None means "ask again".
    Text cards (and picker cards with allow_text) send anything else as text.
    """
    kind = card["input"]
    if kind == "number":
        try:
            number = float(line.replace("$", "").replace(",", "").strip())
        except ValueError:
            number = None
        if number is not None:
            return {"value": int(number) if number.is_integer() else number}
    if kind == "choice":
        typed = line.lower()
        exact = [o for o in card["options"] if typed in (str(o["value"]).lower(), o["label"].lower())]
        # "round" picks "Round trip" when only one label starts with it
        starts = [o for o in card["options"] if o["label"].lower().startswith(typed)]
        picked = exact or (starts if len(starts) == 1 else [])
        if picked:
            return {"value": picked[0]["value"]}
    if kind in ("date", "date_or_range"):
        parts = [p.strip() for p in line.split(" to ")]
        try:
            dates = [date.fromisoformat(p).isoformat() for p in parts]
        except ValueError:
            dates = []
        if len(dates) == 1:
            return {"value": dates[0]}
        if len(dates) == 2 and kind == "date_or_range":
            return {"value": {"start": dates[0], "end": dates[1]}}
    if kind == "text" or card.get("allow_text"):
        return {"text": line}
    return None


def ask(card: dict, optional: bool = False) -> dict | None:
    """Prompt until the line fits the card. Optional cards return None on Enter (skip)."""
    while True:
        line = input(describe(card) + "\n> ").strip()
        if not line:
            if optional:
                return None
            continue
        answer = parse_line(card, line)
        if answer is not None:
            return answer
        print("! That doesn't fit this card; use one of the options shown.")


def describe(card: dict) -> str:
    kind, hint = card["input"], None
    if kind == "number":
        hint = f"{card['min']}-{card['max']}" if "max" in card else f"at least {card['min']}"
    elif kind == "choice":
        hint = " / ".join(o["label"] for o in card["options"])
    elif kind == "date":
        hint = "YYYY-MM-DD" + (f", from {card['min']}" if "min" in card else "")
    elif kind == "date_or_range":
        hint = "YYYY-MM-DD, or YYYY-MM-DD to YYYY-MM-DD"
    if card.get("allow_text"):
        hint += ", or type it"
    return f"{card['text']}" + (f" [{hint}]" if hint else "")


def main():
    from core.config import settings
    parser = argparse.ArgumentParser(description="Card-based trip intake using the Claude API")
    parser.add_argument("--model", help="Claude model id; defaults to LLM_MODEL in backend/.env")
    parser.add_argument("--graph-only", action="store_true", help="Render the graph without calling the model")
    parser.add_argument("--json", action="store_true", help="Also print the full planning results as JSON")
    args = parser.parse_args()
    graph = build_graph()
    image_path = Path(__file__).with_name("trip_intake_graph.png")
    try:
        # Mermaid renders topology only; no conversation state or credentials are sent.
        image_path.write_bytes(graph.get_graph().draw_mermaid_png(max_retries=0))
        print(f"Graph saved to {image_path}")
    except Exception:
        print("Could not render graph PNG. Check your connection to the Mermaid rendering service.")
        if args.graph_only:
            raise SystemExit(1) from None
    if args.graph_only:
        return
    model = args.model or settings.LLM_MODEL
    print(f"Using model {model}")
    config = {"configurable": {"thread_id": str(uuid4())}}
    try:
        request = input("Your trip: ").strip()
        if not request:
            return
        result = graph.invoke(start_state(request, model), config)
        while result.get("__interrupt__"):
            pause = result["__interrupt__"][0].value
            print("\nSo far:", json.dumps({k: v for k, v in result["constraints"].items() if v is not None}))
            if pause["type"] == "required_question":
                if pause["error"]:
                    print("!", pause["error"])
                resume = ask(pause["card"])
            else:
                print("Optional (press Enter to skip):")
                answers = {}
                for card in pause["cards"]:
                    answer = ask(card, optional=True)
                    if answer is not None:
                        answers[card["field"]] = answer
                resume = {"answers": answers}
            result = graph.invoke(Command(resume=resume), config)
        print("\n" + result["messages"][-1].content)
        print("\n".join(format_trip(result["constraints"])))
        for node, key in PLANNING_RESULTS.items():
            if key not in result:  # e.g. the flight nodes on a driving trip
                print(f"\n== {node}: not run")
                continue
            print("\n".join(FORMATTERS[key](result[key])))
        if args.json:
            print("\nFull results (what the frontend reads):")
            print(json.dumps({key: result[key] for key in PLANNING_RESULTS.values() if key in result}, indent=2))
    except (EOFError, KeyboardInterrupt):
        print("\nIntake ended.")
    except LocationDataMissing as error:  # cities are looked up in our own tables
        print(error)
        raise SystemExit(1) from None
    except RuntimeError as e:
        # llm.generate raises short messages that never include the API key
        print(f"The request failed: {e}")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
