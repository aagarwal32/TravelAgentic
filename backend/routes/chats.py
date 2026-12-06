"""Chats with the agent: talk a trip over before planning, plan from the conversation,
and keep talking about the plan afterwards.

A chat is a `chats` row with `messages`; its plan is the trip graph thread `chat-<id>`
(routes/trips.py). Every route needs a signed-in user and sees only that user's chats.
Replies stream as newline-delimited JSON (see send_message). Usage limits keep each
conversation, and what each user can spend, small (LIMITS below).
"""
import json
import logging
from typing import Literal
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.sql import func

from core.config import settings
from db.database import get_db
from models.chat import Chat, Message
from routes import trips
from routes.trips import CurrentUser, _busy, _busy_lock, _config, _owned, _thread, _trip
from langgraph.types import Command

from services.agent.graph import start_state
from services.agent.nodes.area_hint import suggest_area
from services.agent.state import TripConstraints
from services.location_service import place_label
from services.agent.llm import LLMError, generate, stream_chat
from services.agent.plan_facts import facts_text, plan_facts
from services.agent.prompts import CHAT_PLAN_FACTS, CHAT_PROMPT, CONDENSE_PROMPT

router = APIRouter(prefix="/chats", tags=["chats"])
log = logging.getLogger(__name__)

# Usage limits. Messages are the user's own; plans are planning runs (each can make up to
# 10 Duffel searches plus LiteAPI calls, so they're the scarce ones).
MAX_MESSAGES_PER_CHAT = 40
MAX_MESSAGES_PER_DAY = 150      # per user, UTC day
MAX_PLANS_PER_CHAT = 5
MAX_PLANS_PER_DAY = 15          # per user, UTC day
MAX_HOTEL_SEARCHES_PER_CHAT = 10   # Search hotels and hotel-only edits: no flight searches, but LiteAPI calls
CONTEXT_MESSAGES = 12           # the newest messages sent with each reply (plus the plan's facts)
CONDENSE_MESSAGES = 30          # the newest messages turned into a planning request

LIMITS = {"messages_per_chat": MAX_MESSAGES_PER_CHAT, "messages_per_day": MAX_MESSAGES_PER_DAY,
          "plans_per_chat": MAX_PLANS_PER_CHAT, "plans_per_day": MAX_PLANS_PER_DAY}


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class HotelsIn(BaseModel):
    # A hotel-only boarding-pass edit: the new nights ({"value": n}) or hotel wishes
    # ({"text": ...}), searched at once without the cards. Omitted, the cards are asked.
    answers: dict[Literal["trip_nights", "hotel_preferences"], dict] | None = None


class PlanIn(BaseModel):
    # The trip request to plan, e.g. a boarding-pass edit restating the trip; omitted, the
    # conversation is condensed into one
    request: str | None = Field(default=None, min_length=1, max_length=2000)


def _kind(message: Message) -> str:
    """"chat", "plan" (a planning request), "hotels" (Search hotels for the current plan) or
    "summary" (the agent's summary of a plan)."""
    return (message.data or {}).get("kind", "chat")


def _stopped(message: Message) -> bool:
    """A planning request the traveler stopped while the planner was asking questions."""
    return bool((message.data or {}).get("stopped"))


def _out(message: Message) -> dict:
    return {"id": message.id, "role": message.role, "content": message.content, "kind": _kind(message),
            "stopped": _stopped(message),
            "created_at": message.created_at.isoformat() if message.created_at else None}


def _usage(db: Session, user, chat: Chat | None) -> dict:
    """What this user has used: messages and plans in this chat and today (UTC)."""
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    rows = db.execute(select(Message.chat_id, Message.data, Message.created_at).join(Chat)
                      .where(Chat.user_id == user.id, Message.role == "user")).all()
    used = {"messages_per_chat": 0, "messages_per_day": 0, "plans_per_chat": 0, "plans_per_day": 0}
    for chat_id, data, created in rows:
        if (data or {}).get("kind") == "hotels":
            continue   # Search hotels adds to a plan (no flight searches): not a plan or a message
        kind = "plans" if (data or {}).get("kind") == "plan" else "messages"
        created = created.replace(tzinfo=None) if created and created.tzinfo else created
        used[f"{kind}_per_chat"] += chat is not None and chat_id == chat.id
        used[f"{kind}_per_day"] += bool(created and created >= today)
    return used


LIMIT_TEXT = {
    "messages_per_chat": "This chat has reached its {n}-message limit. Start a new chat to keep going.",
    "messages_per_day": "You've sent {n} messages today, the daily limit. Come back tomorrow.",
    "plans_per_chat": "This chat has planned {n} times, the limit. Start a new chat to plan again.",
    "plans_per_day": "You've planned {n} trips today, the daily limit. Come back tomorrow.",
}


def _check(db: Session, user, chat: Chat | None, kind: str) -> None:
    used = _usage(db, user, chat)
    for key in (f"{kind}_per_chat", f"{kind}_per_day"):
        if used[key] >= LIMITS[key]:
            raise HTTPException(429, LIMIT_TEXT[key].format(n=LIMITS[key]))


def _not_planning(chat: Chat) -> None:
    if _thread(chat.id) in _busy:
        raise HTTPException(409, "The agent is still planning this trip. Wait for it to finish.")


def _latest_plan(messages: list[Message]) -> int:
    """The index of the newest planning request, or -1."""
    return max((i for i, m in enumerate(messages) if _kind(m) == "plan"), default=-1)


def _latest_hotels(messages: list[Message], plan: int) -> int:
    """The index of the newest Search hotels (not stopped) after the latest plan, or -1."""
    return max((i for i, m in enumerate(messages) if i > plan and _kind(m) == "hotels" and not _stopped(m)),
               default=-1)


def _text(m: Message, i: int, latest: int, hotels: int = -1) -> str:
    """A message as the chat reply reads it. Planning requests and summaries from before the
    latest plan are marked as replaced: unmarked, Claude took an earlier plan's summary
    (Nashville) for its own mistake about the current one (Tampa) and "corrected" it. The
    latest request is marked as possibly changed by the question cards (the Tampa answer
    never reaches the messages)."""
    kind = _kind(m)
    if kind == "plan" and _stopped(m):
        return f"(Pressed Plan this trip, then stopped before answering the planner's questions, so nothing was planned: {m.content})"
    if kind == "plan" and i < latest:
        return f"(Pressed Plan this trip for an earlier plan, since replaced: {m.content})"
    if kind == "plan":
        return (f"(Pressed Plan this trip: {m.content}. The answers on the planner's question cards may have "
                "changed details; the current plan's facts say what was planned.)")
    if kind == "summary" and i < latest:
        return f"(Summary of an earlier plan, since replaced: {m.content})"
    if kind == "hotels" and _stopped(m):
        return f"(Pressed Search hotels for the current plan, then cancelled, so nothing changed: {m.content})"
    if kind == "hotels":
        return f"(Pressed Search hotels: searched hotels for the current plan, keeping its flights: {m.content})"
    if kind == "summary" and i < hotels:
        return f"(Summary of the current plan before its latest hotel search, since updated: {m.content})"
    return m.content


def _history(messages: list[Message]) -> list[dict]:
    """Messages as Claude takes them: alternating turns starting with the user's. Planning
    requests and summaries are marked (`_text`); consecutive turns of one role are joined."""
    turns: list[dict] = []
    latest = _latest_plan(messages)
    hotels = _latest_hotels(messages, latest)
    for i, m in enumerate(messages):
        role = "user" if m.role == "user" else "assistant"
        text = _text(m, i, latest, hotels)
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"] += f"\n\n{text}"
        else:
            turns.append({"role": role, "content": text})
    while turns and turns[0]["role"] != "user":
        turns.pop(0)
    return turns


def _instructions(chat: Chat) -> str:
    """The chat prompt, today's date, and the plan's facts once a plan exists."""
    parts = [CHAT_PROMPT, f"Today is {datetime.now(timezone.utc).date().isoformat()}."]
    facts = plan_facts(trips.graph.get_state(_config(_thread(chat.id))).values)
    if facts:
        parts.append(f"{CHAT_PLAN_FACTS}\n{facts_text(facts)}")
    return "\n\n".join(parts)


def _stream_reply(chat_id: int, title: str | None, instructions: str, history: list[dict]) -> StreamingResponse:
    """Stream Claude's reply: {"type": "chat"} first, then {"type": "text", "delta"} pieces,
    then {"type": "message"} (the saved reply), or {"error", "status"}. One reply per chat
    at a time: a second request gets a 409 line."""
    key = f"reply-{chat_id}"

    def lines():
        with _busy_lock:
            if key in _busy:
                yield json.dumps({"error": "The agent is still answering. Wait for it to finish.", "status": 409}) + "\n"
                return
            _busy.add(key)
        try:
            yield json.dumps({"type": "chat", "chat": {"id": str(chat_id), "title": title}}) + "\n"
            text = []
            try:
                for delta in stream_chat(settings.LLM_MODEL, instructions, history):
                    text.append(delta)
                    yield json.dumps({"type": "text", "delta": delta}) + "\n"
            except LLMError as e:
                yield json.dumps({"error": f"The AI request failed: {e}", "status": 502}) + "\n"
                return
            except Exception:
                log.exception("chat %s reply failed", chat_id)
                yield json.dumps({"error": trips.GENERIC_ERROR, "status": 500}) + "\n"
                return
            with trips.sessions() as db:
                reply = Message(chat_id=chat_id, role="assistant", content="".join(text).strip())
                db.add(reply)
                db.commit()
                yield json.dumps({"type": "message", "message": jsonable_encoder(_out(reply))}) + "\n"
        finally:
            with _busy_lock:
                _busy.discard(key)

    return StreamingResponse(lines(), media_type="application/x-ndjson")


def _send(db: Session, user, chat: Chat, text: str) -> StreamingResponse:
    _not_planning(chat)
    _check(db, user, chat, "messages")
    db.add(Message(chat_id=chat.id, role="user", content=text))
    chat.updated_at = func.now()
    db.commit()
    newest = db.scalars(select(Message).where(Message.chat_id == chat.id)
                        .order_by(Message.created_at.desc(), Message.id.desc()).limit(CONTEXT_MESSAGES)).all()
    return _stream_reply(chat.id, chat.title, _instructions(chat), _history(list(reversed(newest))))


@router.post("")
def start_chat(body: MessageIn, user: CurrentUser, db: Session = Depends(get_db)):
    """A new chat that starts with this message (chatting before planning)."""
    text = body.text.strip()
    _check(db, user, None, "messages")   # before creating it, so a refused chat isn't left empty
    return _send(db, user, trips.new_chat(db, user, text), text)


@router.get("/{chat_id}")
def get_chat(chat_id: int, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    """The chat's messages, its plan (as the trip routes return it, or null before any
    planning), and how much of the usage limits it has used."""
    chat = _owned(db, user, chat_id)
    has_plan = bool(trips.graph.get_state(_config(_thread(chat.id))).values)
    return {"id": str(chat.id), "title": chat.title, "messages": [_out(m) for m in chat.messages],
            "trip": _trip(_thread(chat.id)) if has_plan else None,
            "usage": _usage(db, user, chat), "limits": LIMITS}


@router.post("/{chat_id}/messages")
def send_message(chat_id: int, body: MessageIn, user: CurrentUser, db: Session = Depends(get_db)):
    return _send(db, user, _owned(db, user, chat_id), body.text.strip())


def _current_trip(chat: Chat) -> dict | None:
    """What the current plan was planned with (after the question cards), or None."""
    facts = plan_facts(trips.graph.get_state(_config(_thread(chat.id))).values)
    return facts["trip"] if facts else None


def _transcript(messages: list[Message], trip: dict | None) -> str:
    """The conversation for CONDENSE_PROMPT. Summaries are left out; earlier plans' requests
    are marked as replaced, and the latest request is followed by what that plan actually
    used. Without that line, an answer given on a card (flying from Tampa instead) was lost
    and planning again went back to the request's Nashville."""
    latest = _latest_plan(messages)
    out = []
    for i, m in enumerate(messages):
        if _kind(m) == "summary":
            continue
        who = "Traveler" if m.role == "user" else "Agent"
        if _kind(m) == "plan" and _stopped(m):
            out.append(f"{who} (started planning, then stopped before answering the planner's questions): {m.content}")
            continue
        if _kind(m) == "plan" and i < latest:
            out.append(f"{who} (an earlier plan, since replaced): {m.content}")
            continue
        if _kind(m) == "hotels":
            continue   # the plan's facts below already say which hotels it searched
        out.append(f"{who}: {m.content}")
        if i == latest and trip:
            out.append(f"Agent (the trip the latest plan used, after the traveler's answers): {facts_text(trip)}")
    return "\n".join(out)


@router.post("/{chat_id}/plan/stop")
def stop_plan(chat_id: int, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    """Leave the planner while it asks questions: the unfinished plan is dropped (the chat
    is back to chatting) and its request is marked stopped. It still counts as a plan, since
    reading the request already used the AI. Returns the chat like GET /chats/{id}."""
    chat = _owned(db, user, chat_id)
    thread = _thread(chat.id)
    with _busy_lock:   # held so a resume can't start while the plan is deleted
        if thread in _busy:
            raise HTTPException(409, "The agent is still working on this step. Wait for it to finish.")
        if not trips.graph.get_state(_config(thread)).interrupts:
            raise HTTPException(409, "There are no questions to stop.")
        latest = db.scalars(select(Message).where(Message.chat_id == chat.id)
                            .order_by(Message.created_at.desc(), Message.id.desc())).all()
        plan = next((m for m in latest if _kind(m) == "plan"), None)
        if plan is not None:
            plan.data = {**(plan.data or {}), "stopped": True}   # a new dict, so the JSON column saves
        chat.updated_at = func.now()
        db.commit()
        trips.graph.checkpointer.delete_thread(thread)
    return get_chat(chat_id, user, db)


def _finished_plan(thread: str):
    """The chat's plan when it has finished (no questions open), else a 409."""
    snapshot = trips.graph.get_state(_config(thread))
    if not snapshot.values or snapshot.next or not snapshot.values.get("constraints"):
        raise HTTPException(409, "There's no finished plan to search hotels for. Plan the trip first.")
    return snapshot


HOTEL_LIMIT_TEXT = f"This chat has searched hotels {MAX_HOTEL_SEARCHES_PER_CHAT} times, the limit."


def hotels_request(where: str, answers: dict | None) -> str:
    """The chat's line for a hotel search: "Search hotels in San Diego, CA", plus what a
    boarding-pass edit changed ("for 4 nights", "with new hotel wishes: Pool")."""
    changes = []
    nights = (answers or {}).get("trip_nights", {}).get("value")
    if isinstance(nights, int) and not isinstance(nights, bool):
        changes.append(f"for {nights} night{'s' if nights != 1 else ''}")
    if "text" in (answers or {}).get("hotel_preferences", {}):
        wishes = str(answers["hotel_preferences"]["text"]).strip()
        changes.append(f"with new hotel wishes: {wishes}" if wishes else "without hotel wishes")
    return " ".join([f"Search hotels in {where}", *changes])


@router.post("/{chat_id}/plan/hotels")
def search_hotels(chat_id: int, user: CurrentUser, body: HotelsIn | None = None, db: Session = Depends(get_db),
                  stream: bool = False):
    """Search hotels for the chat's finished plan without searching flights again: after a
    one-way flight without nights, or hotels that came back empty or over budget. The planner
    asks for the nights (when missing) and the hotel wishes, then runs hotel_search and a new
    summary on the same plan. Not counted as a plan (it makes no flight searches), but a chat
    gets MAX_HOTEL_SEARCHES_PER_CHAT. With body.answers (a hotel-only boarding-pass edit) the
    search runs at once. Answers like the trip routes; the cards are answered with POST
    /trips/{id}/resume."""
    chat = _owned(db, user, chat_id)
    _not_planning(chat)
    if sum(_kind(m) == "hotels" and not _stopped(m) for m in chat.messages) >= MAX_HOTEL_SEARCHES_PER_CHAT:
        raise HTTPException(429, HOTEL_LIMIT_TEXT)
    thread = _thread(chat.id)
    values = _finished_plan(thread).values
    c = TripConstraints(**values["constraints"])
    answers = body.answers if body and body.answers else None
    graph_input = {"hotels_only": True, "pending_answers": [], "cards_error": None, "hotel_answers": answers}
    if "area_suggestion" not in values and not c.hotel_area:
        # The hotel card's "Near ..." tag, when the plan never asked for one (an AI call here,
        # not in ask_hotels, which re-runs on resume)
        graph_input["area_suggestion"] = suggest_area(settings.LLM_MODEL, c)
    where = place_label(c.destination_place) if c.destination_place else (c.destination or "your destination")
    db.add(Message(chat_id=chat.id, role="user", content=hotels_request(where, answers), data={"kind": "hotels"}))
    chat.updated_at = func.now()
    db.commit()
    return trips._reply(thread, graph_input, stream)


@router.post("/{chat_id}/plan/hotels/stop")
def stop_hotels(chat_id: int, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    """Cancel Search hotels while its cards are open: the plan stays as it was (no search, no
    new summary) and the request is marked stopped. Returns the chat like GET /chats/{id}."""
    chat = _owned(db, user, chat_id)
    thread = _thread(chat.id)
    with _busy_lock:
        if thread in _busy:
            raise HTTPException(409, "The agent is still working on this step. Wait for it to finish.")
        snapshot = trips.graph.get_state(_config(thread))
        if not any(i.value.get("type") == "hotel_cards" for i in snapshot.interrupts):
            raise HTTPException(409, "There's no hotel search to cancel.")
        _busy.add(thread)
    try:
        trips.graph.invoke(Command(resume={"cancel": True}), _config(thread))
    finally:
        with _busy_lock:
            _busy.discard(thread)
    request = db.scalars(select(Message).where(Message.chat_id == chat.id)
                         .order_by(Message.created_at.desc(), Message.id.desc())).first()
    if request is not None and _kind(request) == "hotels":
        request.data = {**(request.data or {}), "stopped": True}
    chat.updated_at = func.now()
    db.commit()
    return get_chat(chat_id, user, db)


@router.post("/{chat_id}/plan")
def plan_chat(chat_id: int, user: CurrentUser, body: PlanIn | None = None, db: Session = Depends(get_db),
              stream: bool = False):
    """Plan from the conversation so far: one AI call condenses it into a trip request (or
    body.request is used as is), then the planner runs on it, asking cards for anything still
    missing. Planning again starts the plan over. Answers like the trip routes (stream or not)."""
    chat = _owned(db, user, chat_id)
    _not_planning(chat)
    _check(db, user, chat, "plans")
    request = body.request.strip() if body and body.request else None
    if request is None:
        newest = db.scalars(select(Message).where(Message.chat_id == chat.id)
                            .order_by(Message.created_at.desc(), Message.id.desc()).limit(CONDENSE_MESSAGES)).all()
        transcript = _transcript(list(reversed(newest)), _current_trip(chat))
        if not transcript:
            raise HTTPException(400, "Tell the agent about your trip first, or type it in the box above.")
        try:
            request = generate(settings.LLM_MODEL, CONDENSE_PROMPT, transcript).strip()
        except LLMError as e:
            raise HTTPException(502, f"The AI request failed: {e}") from None
    db.add(Message(chat_id=chat.id, role="user", content=request, data={"kind": "plan"}))
    chat.updated_at = func.now()
    db.commit()
    trips.graph.checkpointer.delete_thread(_thread(chat.id))   # planning again starts over
    return trips._reply(_thread(chat.id), start_state(request, settings.LLM_MODEL), stream)
