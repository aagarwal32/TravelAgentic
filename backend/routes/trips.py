"""Trip-planning agent over HTTP: the web version of the loop in services/agent/graph.py main()."""
import json
import logging
import queue
import sqlite3
import threading
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.responses import StreamingResponse
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from pydantic import BaseModel, Field
from sqlalchemy.engine import make_url

from core.config import settings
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
GENERIC_ERROR = "Something went wrong while planning your trip. Please try again."
DONE = object()           # end of a run's queue

log = logging.getLogger(__name__)

# Trips with a request running; a second request for one gets 409 instead of a double run
_busy: set[str] = set()
_busy_lock = threading.Lock()


def _config(thread_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id}}


def _trip(thread_id: str) -> dict:
    """What the frontend reads: the pause (or None when done), constraints and results."""
    snapshot = graph.get_state(_config(thread_id))
    values = snapshot.values
    messages = values.get("messages") or []
    return {
        "id": thread_id,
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


# The graph runs in its own thread (_run); these routes wait on its queue.
# ?stream=true answers with newline-delimited JSON: progress events ({"seq", "type", ...})
# while a step works, {"node"} lines as steps finish,
# {"type": "ping"} every KEEPALIVE_SECONDS while a step runs, then {"trip"} or {"error"}.
@router.post("")
def start_trip(body: StartRequest, stream: bool = False):
    return _reply(str(uuid4()), start_state(body.text.strip(), settings.LLM_MODEL), stream)


@router.post("/{trip_id}/resume")
def resume_trip(trip_id: str, body: ResumeRequest, stream: bool = False):
    state = graph.get_state(_config(trip_id))
    if not state.values:
        raise HTTPException(404, "Trip not found. Start over.")
    if not state.next:
        raise HTTPException(409, "This trip is already planned. Start over.")
    return _reply(trip_id, Command(resume=body.resume), stream)
