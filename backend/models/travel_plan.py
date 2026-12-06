from datetime import date, datetime
from typing import TYPE_CHECKING, Any, Optional
from uuid import uuid4

from sqlalchemy import JSON, Date, DateTime, Float, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from db.database import Base

if TYPE_CHECKING:
    from models.user import User


def new_public_id() -> str:
    return uuid4().hex


class TravelPlan(Base):
    """A finished plan its owner saved (routes/plans.py). Anyone can view it, through the
    allowlisted public schemas in schemas/travel_plan.py only.

    It is a snapshot, not a link to the chat: planning the chat again or deleting it leaves
    the saved plan as it was. The details hold only fields copied from the run's results
    (services/travel_plans.py), never the request, the chat or the run's internal state.
    """
    __tablename__ = "travel_plans"
    # One saved plan per run per owner: retries and repeated completion events find this row
    __table_args__ = (UniqueConstraint("user_id", "generation_id", name="uq_travel_plans_user_generation"),)

    # required
    id: Mapped[int] = mapped_column(primary_key=True)
    public_id: Mapped[str] = mapped_column(String(32), unique=True, index=True, default=new_public_id)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # The finished run: the id of its final LangGraph checkpoint (routes/trips.py _generation)
    generation_id: Mapped[str] = mapped_column(String(64))
    origin: Mapped[str] = mapped_column(String(120))           # "Chicago, IL", from our places table
    destination: Mapped[str] = mapped_column(String(120))
    mode: Mapped[str] = mapped_column(String(8))               # "fly" or "drive"
    travelers: Mapped[int] = mapped_column(Integer)
    details: Mapped[dict[str, Any]] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))   # schemas.travel_plan.PlanDetails
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # optional: what the trip had (an exact departure or a window, a return and/or nights)
    trip_type: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    depart_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    flexible_start: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    flexible_end: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    return_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    nights: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    budget: Mapped[Optional[float]] = mapped_column(Float, nullable=True)   # whole trip, USD

    # relationship
    user: Mapped["User"] = relationship(back_populates="travel_plans")
