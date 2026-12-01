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
from sqlalchemy.orm import Session
from sqlalchemy.sql import func

from core.config import settings
from core.security import get_current_user
from db.database import get_db
from models.chat import Chat
from models.user import User
from services.agent.graph import PLANNING_RESULTS, build_graph, start_state
from services.agent.llm import LLMError
from services.location_service import LocationDataMissing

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
MAX_SAVED_TRIPS = 20     # per user; starting another deletes the oldest (and its saved graph state)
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


def _trip(thread_id: str) -> dict:
    """What the frontend reads: the pause (or None when done), constraints and results."""
    snapshot = graph.get_state(_config(thread_id))
    values = snapshot.values
    messages = values.get("messages") or []
    return {
        "id": thread_id.removeprefix("chat-"),
        "pause": snapshot.interrupts[0].value if snapshot.interrupts else None,
        "constraints": values.get("constraints", {}),
        "results": {key: values[key] for key in PLANNING_RESULTS.values() if key in values},
        "message": None if snapshot.interrupts or not messages else messages[-1].content,
    }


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
        events.put({"trip": _trip(thread_id)})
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
    """Delete trips and their saved graph state (checkpoints and writes)."""
    for chat in chats:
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
            # planning: running now; stopped: a run that failed or was abandoned mid-way
            "status": ("asking" if snapshot.interrupts else "done" if not snapshot.next
                       else "planning" if _thread(chat.id) in _busy else "stopped"),
            "updated_at": chat.updated_at.isoformat() if chat.updated_at else None}


CurrentUser = Annotated[User, Depends(get_current_user)]


# Every trip route needs a signed-in user (the session cookie or a bearer token) and only
# sees that user's trips. The graph runs in its own thread (_run); these routes wait on its queue.
# ?stream=true answers with newline-delimited JSON: progress events ({"seq", "type", ...})
# while a step works, {"node"} lines as steps finish,
# {"type": "ping"} every KEEPALIVE_SECONDS while a step runs, then {"trip"} or {"error"}.
@router.post("")
def start_trip(body: StartRequest, user: CurrentUser, db: Session = Depends(get_db), stream: bool = False):
    text = body.text.strip()
    chat = Chat(user_id=user.id, title=text[:TITLE_MAX_CHARS])
    db.add(chat)
    db.commit()
    # Keep each user's newest MAX_SAVED_TRIPS, so saved state doesn't grow forever
    older = db.scalars(select(Chat).where(Chat.user_id == user.id)
                       .order_by(Chat.updated_at.desc(), Chat.id.desc()).offset(MAX_SAVED_TRIPS)).all()
    if older:
        _forget(db, list(older))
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
