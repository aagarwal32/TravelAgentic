"""Trip-planning agent over HTTP: the web version of the loop in services/agent/graph.py main()."""
import json
import sqlite3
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


class TripError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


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


def _steps(thread_id: str, graph_input):
    """Yield {"node": name} as each agent step finishes, then {"trip": ...}."""
    try:
        for update in graph.stream(graph_input, _config(thread_id), stream_mode="updates"):
            yield from ({"node": node} for node in update if not node.startswith("__"))
    except LocationDataMissing as e:
        raise TripError(503, str(e)) from None
    except RuntimeError as e:
        # llm.generate raises short messages that never include the API key
        raise TripError(502, f"The request failed: {e}") from None
    yield {"trip": _trip(thread_id)}


def _reply(thread_id: str, graph_input, stream: bool):
    if not stream:
        try:
            *_, last = _steps(thread_id, graph_input)
        except TripError as e:
            raise HTTPException(e.status, e.detail) from None
        return last["trip"]

    def lines():
        # One JSON object per line; an error after streaming started can't change the
        # HTTP status, so it arrives as {"error", "status"} instead
        try:
            for event in _steps(thread_id, graph_input):
                yield json.dumps(jsonable_encoder(event)) + "\n"
        except TripError as e:
            yield json.dumps({"error": e.detail, "status": e.status}) + "\n"
    return StreamingResponse(lines(), media_type="application/x-ndjson")


# Plain def: the graph blocks on AI and API calls, so FastAPI runs it in a worker thread.
# ?stream=true answers with newline-delimited JSON: progress lines, then the trip.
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
