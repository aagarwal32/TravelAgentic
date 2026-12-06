"""Trip-planning agent over HTTP: the web version of the loop in services/agent/graph.py main()."""
import json
import logging
import queue
import sqlite3
import threading
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.sql import func

from core.config import settings
from core.security import get_current_user
from db.database import SessionLocal, get_db
from models.chat import Chat, Message
from models.travel_plan import TravelPlan
from models.user import User
from services.agent.llm import generate
from services.agent.plan_facts import facts_text, fallback_summary, plan_facts
from services.agent.prompts import SUMMARY_PROMPT
from services.agent.graph import PLANNING_RESULTS, build_graph, start_state
from services.agent.llm import LLMError
from services.location_service import LocationDataMissing
from services.travel_plans import finished, saveable

router = APIRouter(prefix="/trips", tags=["trips"])


def _checkpointer():
    """Save conversations in the app's SQLite file, so a restart or reload keeps every trip.

    shortcut: any other DATABASE_URL (e.g. Postgres) keeps trips in memory only;
    switch to langgraph-checkpoint-postgres if the app moves off SQLite.
    """
    url = make_url(settings.DATABASE_URL)
    if url.get_backend_name() == "sqlite" and url.database not in (None, "", ":memory:"):
        return SqliteSaver(sqlite3.connect(url.database, check_same_thread=False))
    return InMemorySaver()


graph = build_graph(_checkpointer())


class StartRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class ResumeRequest(BaseModel):
    # {"value": ...} or {"text": ...} for a required card, {"answers": {...}} for the
    # optional cards; the graph checks the shape against the card it paused on
    resume: dict


KEEPALIVE_SECONDS = 15   # a ping line while a slow step runs, so proxies keep the stream open
MAX_SAVED_TRIPS = 30     # chats per user; starting another deletes the oldest (and its saved graph state)
TITLE_MAX_CHARS = 80
GENERIC_ERROR = "Something went wrong while planning your trip. Please try again."
DONE = object()           # end of a run's queue

log = logging.getLogger(__name__)

# Trips with a request running; a second request for one gets 409 instead of a double run
_busy: set[str] = set()
_busy_lock = threading.Lock()


def _thread(trip_id: int) -> str:
    """A trip is a row in chats (owned by a user); its graph state is this LangGraph thread."""
    return f"chat-{trip_id}"


def _config(thread_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id}}


def _question(snapshot) -> tuple | None:
    """Which question a paused checkpoint asks: its type, field and wording. The same key
    means the same question, whether re-asked after an answer it couldn't use (with an
    error) or copied by a replay (_previous_question). "Where to?" and "Which Springfield?"
    share a field but not their wording, so they stay separate steps."""
    if not snapshot.interrupts:
        return None
    pause = snapshot.interrupts[0].value
    card = pause.get("card") or {}
    return pause.get("type"), card.get("field"), card.get("text")


def _previous_question(snapshot):
    """The checkpoint where the question before this one was first asked, or None.

    Walks this trip's own lineage (parent by parent), not the thread's whole history: going
    back forks the thread, so the history also holds the branch that was abandoned. In a run
    of checkpoints asking the same question, the oldest is the one asked without an error."""
    current = _question(snapshot)
    if current is None:
        return None
    found = None
    while snapshot.parent_config:
        snapshot = graph.get_state(snapshot.parent_config)
        asks = _question(snapshot)
        if found is None:
            if asks is not None and asks != current:
                found = snapshot
        elif asks == _question(found):
            found = snapshot
        elif asks is not None:
            break
    return found


def _trip(thread_id: str) -> dict:
    """What the frontend reads: the pause (or None when done), constraints and results,
    whether Back can return to an earlier question, and the finished run to save
    (`generation`, see _generation)."""
    snapshot = graph.get_state(_config(thread_id))
    values = snapshot.values
    messages = values.get("messages") or []
    return {
        "id": thread_id.removeprefix("chat-"),
        "pause": snapshot.interrupts[0].value if snapshot.interrupts else None,
        "can_go_back": _previous_question(snapshot) is not None,
        "constraints": values.get("constraints", {}),
        "results": {key: values[key] for key in PLANNING_RESULTS.values() if key in values},
        "message": None if snapshot.interrupts or not messages else messages[-1].content,
        "generation": _generation(thread_id, snapshot),
    }


def _generation(thread_id: str, snapshot) -> dict | None:
    """The finished run behind this plan, for saving it (POST /api/plans, routes/plans.py):
    {"id": the run's final checkpoint id, "saved_plan_id": its saved plan's public id or None}.
    None while a card is waiting or a run is unfinished (failed, abandoned or still going), and
    for a plan with no flight or hotel to save. Planning again gives a new id."""
    if not thread_id.startswith("chat-") or not finished(snapshot) or not saveable(snapshot.values):
        return None
    generation_id = snapshot.config["configurable"]["checkpoint_id"]
    try:
        with sessions() as db:
            saved = db.scalar(select(TravelPlan.public_id).join(Chat, Chat.user_id == TravelPlan.user_id)
                              .where(Chat.id == int(thread_id.removeprefix("chat-")),
                                     TravelPlan.generation_id == generation_id))
    except SQLAlchemyError:
        # The plan still reaches the browser; saving it reports its own error if the database is down
        log.exception("saved-plan lookup for %s failed", thread_id)
        saved = None
    return {"id": generation_id, "saved_plan_id": saved}


def _error(status: int, message: str) -> dict:
    return {"error": message, "status": status}


def _run(thread_id: str, graph_input, events: queue.Queue, cancel: threading.Event) -> None:
    """Run the graph in a worker thread, putting each node's progress events ({"seq",
    "type", "node", ...}, see services/agent/events.py) and {"node"} after each step, then
    {"trip"} or {"error", "status"}, then DONE. Stops after the current step once cancel is set
    (the browser left), so an abandoned trip doesn't keep spending API calls."""
    seq = 0
    try:
        for mode, chunk in graph.stream(graph_input, _config(thread_id), stream_mode=["custom", "updates"]):
            if mode == "custom":
                # A node's progress event (services/agent/events.py), numbered for the frontend
                seq += 1
                events.put({"seq": seq, **chunk})
                continue
            for node in chunk:
                if not node.startswith("__"):
                    events.put({"node": node})
            if cancel.is_set():
                return
        trip = _trip(thread_id)
        if trip["pause"] is None and trip["results"]:
            trip["message"] = _summarize(thread_id)   # planning finished: a short summary, saved as a message
        events.put({"trip": trip})
    except LocationDataMissing as e:
        events.put(_error(503, str(e)))
    except LLMError as e:
        # llm.generate's messages are short and never include the API key
        events.put(_error(502, f"The AI request failed: {e}"))
    except Exception:
        # Anything else may hold internals (paths, SQL, provider responses): log it, show a generic line
        log.exception("trip %s failed", thread_id)
        events.put(_error(500, GENERIC_ERROR))
    finally:
        with _busy_lock:
            _busy.discard(thread_id)
        events.put(DONE)


# The worker thread's own database sessions (tests point this at their database)
sessions = SessionLocal


def _summarize(thread_id: str) -> str:
    """A 2-4 sentence summary of the finished plan from its facts only, saved as the chat's
    next assistant message. Templates stand in if the AI call fails."""
    facts = plan_facts(graph.get_state(_config(thread_id)).values) or {}
    try:
        # The area note leads the summary word for word, so the AI is left to summarize the rest
        rest = {k: v for k, v in facts.items() if k != "area_note"}
        text = generate(settings.LLM_MODEL, SUMMARY_PROMPT, facts_text(rest)).strip()
        if facts.get("area_note"):
            text = f"{facts['area_note']} {text}"
    except LLMError:
        text = fallback_summary(facts)
    with sessions() as db:
        db.add(Message(chat_id=int(thread_id.removeprefix("chat-")), role="assistant", content=text,
                       data={"kind": "summary"}))
        db.commit()
    return text


def _start(thread_id: str, graph_input) -> tuple[queue.Queue, threading.Event]:
    with _busy_lock:
        if thread_id in _busy:
            raise HTTPException(409, "This trip is still working on your last answer. Wait for it to finish.")
        _busy.add(thread_id)
    events, cancel = queue.Queue(), threading.Event()
    try:
        threading.Thread(target=_run, args=(thread_id, graph_input, events, cancel), daemon=True).start()
    except BaseException:
        with _busy_lock:
            _busy.discard(thread_id)
        raise
    return events, cancel


def _reply(thread_id: str, graph_input, stream: bool):
    events, cancel = _start(thread_id, graph_input)
    if not stream:
        result = None
        while (event := events.get()) is not DONE:
            result = event
        if "error" in result:
            raise HTTPException(result["status"], result["error"])
        return result["trip"]

    def lines():
        # One JSON object per line; an error after streaming started can't change the
        # HTTP status, so it arrives as {"error", "status"} instead
        try:
            while True:
                try:
                    event = events.get(timeout=KEEPALIVE_SECONDS)
                except queue.Empty:
                    yield json.dumps({"type": "ping"}) + "\n"
                    continue
                if event is DONE:
                    return
                yield json.dumps(jsonable_encoder(event)) + "\n"
        finally:
            cancel.set()   # the browser closed the stream, or the run finished
    return StreamingResponse(lines(), media_type="application/x-ndjson")


def _owned(db: Session, user: User, trip_id: int) -> Chat:
    chat = db.get(Chat, trip_id)
    if chat is None or chat.user_id != user.id:
        raise HTTPException(404, "Trip not found. Start over.")   # someone else's trip looks the same as none
    return chat


def _forget(db: Session, chats: list[Chat]) -> None:
    """Delete trips and their saved graph state (checkpoints and writes). A chat that is
    planning or answering right now is kept: deleting it would pull its checkpoint out from
    under the running worker, whose summary would then be saved to a chat that's gone. It's
    still past the newest MAX_SAVED_TRIPS, so the next new chat deletes it."""
    with _busy_lock:
        running = set(_busy)
    for chat in chats:
        if _thread(chat.id) in running or f"reply-{chat.id}" in running:
            continue
        graph.checkpointer.delete_thread(_thread(chat.id))
        db.delete(chat)
    db.commit()


def _summary(chat: Chat) -> dict:
    """One row of the trip list: where it stands without its full results."""
    snapshot = graph.get_state(_config(_thread(chat.id)))
    constraints = snapshot.values.get("constraints") or {}
    place = constraints.get("destination_place") or {}
    return {"id": str(chat.id), "title": chat.title,
            "destination": f"{place['city']}, {place['state']}" if place.get("city") else constraints.get("destination"),
            # chatting: no plan yet; planning: running now; stopped: a run that failed or was abandoned
            "status": ("chatting" if not snapshot.values else "asking" if snapshot.interrupts
                       else "done" if not snapshot.next else "planning" if _thread(chat.id) in _busy else "stopped"),
            "messages": len(chat.messages),
            "updated_at": chat.updated_at.isoformat() if chat.updated_at else None}


CurrentUser = Annotated[User, Depends(get_current_user)]


# Every trip route needs a signed-in user (the session cookie or a bearer token) and only
# sees that user's trips. The graph runs in its own thread (_run); these routes wait on its queue.
# ?stream=true answers with newline-delimited JSON: progress events ({"seq", "type", ...})
# while a step works, {"node"} lines as steps finish,
# {"type": "ping"} every KEEPALIVE_SECONDS while a step runs, then {"trip"} or {"error"}.
def new_chat(db: Session, user: User, title: str) -> Chat:
    """A new chat for this user, keeping only their newest MAX_SAVED_TRIPS (older ones are
    deleted with their messages and saved graph state)."""
    chat = Chat(user_id=user.id, title=title[:TITLE_MAX_CHARS])
    db.add(chat)
    db.commit()
    older = db.scalars(select(Chat).where(Chat.user_id == user.id)
                       .order_by(Chat.updated_at.desc(), Chat.id.desc()).offset(MAX_SAVED_TRIPS)).all()
    if older:
        _forget(db, list(older))
    return chat


@router.post("")
def start_trip(body: StartRequest, user: CurrentUser, db: Session = Depends(get_db), stream: bool = False):
    """Plan straight from the query box: a new chat whose first message is the request."""
    from routes.chats import _check   # here, not at the top: routes.chats imports this module
    text = body.text.strip()
    # The same daily plan limit as planning from a chat (each plan can make up to 10 Duffel
    # searches); checked before the chat is made, so a refused plan leaves no empty chat
    _check(db, user, None, "plans")
    chat = new_chat(db, user, text)
    db.add(Message(chat_id=chat.id, role="user", content=text, data={"kind": "plan"}))
    db.commit()
    return _reply(_thread(chat.id), start_state(text, settings.LLM_MODEL), stream)


@router.get("")
def list_trips(user: CurrentUser, db: Session = Depends(get_db)) -> list[dict]:
    """The user's saved trips, most recently used first."""
    chats = db.scalars(select(Chat).where(Chat.user_id == user.id)
                       .order_by(Chat.updated_at.desc(), Chat.id.desc()).limit(MAX_SAVED_TRIPS)).all()
    return [_summary(chat) for chat in chats]


@router.get("/{trip_id}")
def get_trip(trip_id: int, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    """A saved trip as the trip routes return it, so the page can reopen it after a refresh."""
    chat = _owned(db, user, trip_id)
    if not graph.get_state(_config(_thread(chat.id))).values:
        raise HTTPException(404, "Trip not found. Start over.")
    return _trip(_thread(chat.id))


@router.delete("/{trip_id}", status_code=204)
def delete_trip(trip_id: int, user: CurrentUser, db: Session = Depends(get_db)) -> Response:
    _forget(db, [_owned(db, user, trip_id)])
    return Response(status_code=204)


@router.post("/{trip_id}/back")
def back_trip(trip_id: int, user: CurrentUser, db: Session = Depends(get_db)) -> dict:
    """Return a trip that's asking a question to the question before it.

    Replays the graph from the checkpoint where that question was asked: the question node
    runs again and pauses with the same card, as the trip's newest state, so answering
    continues from there and the later answers are dropped. The question nodes only read
    state before they pause (clarify, ask_optional), so this makes no AI or search calls."""
    chat = _owned(db, user, trip_id)
    thread = _thread(chat.id)
    with _busy_lock:
        if thread in _busy:
            raise HTTPException(409, "This trip is still working on your last answer. Wait for it to finish.")
        _busy.add(thread)
    try:
        snapshot = graph.get_state(_config(thread))
        if not snapshot.values:
            raise HTTPException(404, "Trip not found. Start over.")
        previous = _previous_question(snapshot)
        if previous is None:
            raise HTTPException(409, "There's no earlier question to go back to.")
        graph.invoke(None, previous.config)
    finally:
        with _busy_lock:
            _busy.discard(thread)
    chat.updated_at = func.now()
    db.commit()
    return _trip(thread)


@router.post("/{trip_id}/resume")
def resume_trip(trip_id: int, body: ResumeRequest, user: CurrentUser, db: Session = Depends(get_db),
                stream: bool = False):
    chat = _owned(db, user, trip_id)
    thread = _thread(chat.id)
    state = graph.get_state(_config(thread))
    if not state.values:
        raise HTTPException(404, "Trip not found. Start over.")
    if not state.next:
        raise HTTPException(409, "This trip is already planned. Start over.")
    chat.updated_at = func.now()
    db.commit()
    return _reply(thread, Command(resume=body.resume), stream)
