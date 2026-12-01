"""Trip-planning agent over HTTP: the web version of the loop in services/agent/graph.py main()."""
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from langgraph.types import Command
from pydantic import BaseModel, Field

from core.config import settings
from services.agent.graph import PLANNING_RESULTS, build_graph, start_state
from services.location_service import LocationDataMissing

router = APIRouter(prefix="/trips", tags=["trips"])

# shortcut: conversations live in the graph's InMemorySaver, so a server restart (or
# a second worker) loses them; move to a database checkpointer keyed by Chat.id later.
graph = build_graph()


class StartRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class ResumeRequest(BaseModel):
    # {"value": ...} or {"text": ...} for a required card, {"answers": {...}} for the
    # optional cards; the graph checks the shape against the card it paused on
    resume: dict


def _run(thread_id: str, graph_input) -> dict:
    config = {"configurable": {"thread_id": thread_id}}
    try:
        result = graph.invoke(graph_input, config)
    except LocationDataMissing as e:
        raise HTTPException(503, str(e)) from None
    except RuntimeError as e:
        # llm.generate raises short messages that never include the API key
        raise HTTPException(502, f"The request failed: {e}") from None
    interrupts = result.get("__interrupt__")
    messages = result.get("messages") or []
    return {
        "id": thread_id,
        "pause": interrupts[0].value if interrupts else None,
        "constraints": result.get("constraints", {}),
        "results": {key: result[key] for key in PLANNING_RESULTS.values() if key in result},
        "message": None if interrupts or not messages else messages[-1].content,
    }


# Plain def: graph.invoke blocks on AI and API calls, so FastAPI runs it in a worker thread
@router.post("")
def start_trip(body: StartRequest) -> dict:
    return _run(str(uuid4()), start_state(body.text.strip(), settings.LLM_MODEL))


@router.post("/{trip_id}/resume")
def resume_trip(trip_id: str, body: ResumeRequest) -> dict:
    state = graph.get_state({"configurable": {"thread_id": trip_id}})
    if not state.values:
        raise HTTPException(404, "Trip not found. Start over.")
    if not state.next:
        raise HTTPException(409, "This trip is already planned. Start over.")
    return _run(trip_id, Command(resume=body.resume))
