"""Saved travel plans: a signed-in owner saves a finished plan; anyone can browse them.

Saving takes only ids. The owner is the signed-in user (get_current_user), never a value in
the request, and the plan is read from the server's own record of the run: the final
checkpoint of the owner's trip graph (routes/trips.py), so a client can't save content the
planner didn't produce. Saving makes no AI or provider calls, so a retry costs nothing, and
the unique (user_id, generation_id) pair makes retries and repeated completion events return
the same plan.

The public routes need no sign-in and answer only with the allowlisted schemas in
schemas/travel_plan.py: no owner, account, chat, request or provider ids.
"""
import logging

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from db.database import get_db
from models.travel_plan import TravelPlan
from routes import trips
from routes.trips import CurrentUser, _owned, _thread
from schemas.travel_plan import PlanDates, PlanDetails, PublicPlan, PublicPlanPage, PublicPlanSummary
from services.travel_plans import PlanNotSaveable, finished, plan_record

router = APIRouter(prefix="/plans", tags=["plans"])
log = logging.getLogger(__name__)

PAGE_SIZE = 12          # plans per page by default
MAX_PAGE_SIZE = 50
MAX_OFFSET = 10_000     # deep pages are refused rather than scanned
GENERATION_ID = r"^[0-9A-Za-z-]{1,64}$"   # a LangGraph checkpoint id (a UUID)
PUBLIC_ID = r"^[0-9a-f]{32}$"

SAVE_ERROR = "Couldn't save your plan. Try again."
GONE = "This plan is no longer available to save. Plan the trip again to save it."
UNFINISHED = "This plan isn't finished, so it can't be saved yet."
NOT_FOUND = "Plan not found."


class SaveRequest(BaseModel):
    # Only these two ids: a user_id (or plan content) in the body is rejected, not ignored
    model_config = ConfigDict(extra="forbid")
    trip_id: int = Field(gt=0)
    generation_id: str = Field(pattern=GENERATION_ID)   # the trip's `generation.id`


def _saved(db: Session, user_id: int, generation_id: str) -> TravelPlan | None:
    return db.scalar(select(TravelPlan).where(TravelPlan.user_id == user_id,
                                              TravelPlan.generation_id == generation_id))


@router.post("", response_model=PublicPlan, status_code=201)
def save_plan(body: SaveRequest, response: Response, user: CurrentUser, db: Session = Depends(get_db)):
    """Save the signed-in user's finished plan: 201 with the public plan, or 200 with the plan
    already saved for this run."""
    try:
        existing = _saved(db, user.id, body.generation_id)
        if existing is not None:
            response.status_code = 200   # a retry, or the completion seen twice: the same plan
            return public_plan(existing)
        chat = _owned(db, user, body.trip_id)   # someone else's trip is a 404, as on the trip routes
        snapshot = trips.graph.get_state({"configurable": {"thread_id": _thread(chat.id),
                                                           "checkpoint_id": body.generation_id}})
        # An unknown checkpoint comes back empty (planning again deletes the old run's checkpoints)
        if not snapshot.values or snapshot.config["configurable"].get("checkpoint_id") != body.generation_id:
            raise HTTPException(404, GONE)
        if not finished(snapshot):
            raise HTTPException(409, UNFINISHED)
        try:
            record = plan_record(snapshot.values)
        except PlanNotSaveable as e:
            raise HTTPException(422, str(e)) from None
        plan = TravelPlan(user_id=user.id, generation_id=body.generation_id, **record.columns())
        db.add(plan)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            existing = _saved(db, user.id, body.generation_id)   # a concurrent save of the same run won
            if existing is None:
                raise
            response.status_code = 200
            return public_plan(existing)
        return public_plan(plan)
    except SQLAlchemyError:
        # SQL and driver text stay in the log, as on the trip routes
        db.rollback()
        log.exception("saving a plan for user %s failed", user.id)
        raise HTTPException(500, SAVE_ERROR) from None


@router.get("", response_model=PublicPlanPage)
def list_plans(db: Session = Depends(get_db),
               limit: int = Query(PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE),
               offset: int = Query(0, ge=0, le=MAX_OFFSET)) -> PublicPlanPage:
    """Saved plans, newest first, a page at a time. No sign-in."""
    total = db.scalar(select(func.count()).select_from(TravelPlan)) or 0
    plans = db.scalars(select(TravelPlan).order_by(TravelPlan.created_at.desc(), TravelPlan.id.desc())
                       .offset(offset).limit(limit)).all()
    return PublicPlanPage(items=[public_summary(plan) for plan in plans], total=total, limit=limit, offset=offset)


@router.get("/{plan_id}", response_model=PublicPlan)
def get_plan(plan_id: str = Path(pattern=PUBLIC_ID), db: Session = Depends(get_db)) -> PublicPlan:
    """One saved plan. No sign-in."""
    plan = db.scalar(select(TravelPlan).where(TravelPlan.public_id == plan_id))
    if plan is None:
        raise HTTPException(404, NOT_FOUND)
    return public_plan(plan)


def _summary_fields(plan: TravelPlan, details: PlanDetails) -> dict:
    options = details.flights.options if details.flights else []
    recommended = next((option for option in options if option.recommended), None)
    hotels = details.stay.hotels if details.stay else []
    return {
        "id": plan.public_id, "saved_at": plan.created_at, "origin": plan.origin, "destination": plan.destination,
        "mode": plan.mode, "trip_type": plan.trip_type,
        "dates": PlanDates(depart_date=plan.depart_date, flexible_start=plan.flexible_start,
                           flexible_end=plan.flexible_end, return_date=plan.return_date, nights=plan.nights),
        "travelers": plan.travelers, "budget_usd": plan.budget,
        "flight_total_usd": recommended.total_usd if recommended else None,
        "hotel_from_usd": min((hotel.total_usd for hotel in hotels), default=None),
        "hotel_count": len(hotels),
    }


def public_summary(plan: TravelPlan) -> PublicPlanSummary:
    return PublicPlanSummary(**_summary_fields(plan, PlanDetails.model_validate(plan.details or {})))


def public_plan(plan: TravelPlan) -> PublicPlan:
    """A saved plan as visitors see it: the allowlisted fields only, re-read through the schema."""
    details = PlanDetails.model_validate(plan.details or {})
    return PublicPlan(**_summary_fields(plan, details), flights=details.flights, stay=details.stay,
                      itinerary=details.itinerary)
