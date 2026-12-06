from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    BigInteger, Boolean, Integer, false,
    DateTime,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from db.database import Base

if TYPE_CHECKING:
    from models.chat import Chat
    from models.travel_plan import TravelPlan


class RevokedToken(Base):
    __tablename__ = "revoked_tokens"

    fingerprint: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[int] = mapped_column(BigInteger, index=True)


class User(Base):
    __tablename__ = "users"

    # required
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(25), unique=True, index=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    hashed_password: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    google_sub: Mapped[Optional[str]] = mapped_column(String(255), unique=True, nullable=True)
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    credential_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    verification_digest: Mapped[Optional[str]] = mapped_column(String(64))
    verification_expires: Mapped[Optional[int]] = mapped_column(BigInteger)
    reset_digest: Mapped[Optional[str]] = mapped_column(String(64))
    reset_expires: Mapped[Optional[int]] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # optional
    first_name: Mapped[Optional[str]] = mapped_column(String(25), nullable=True)
    last_name: Mapped[Optional[str]] = mapped_column(String(25), nullable=True)

    # relationship
    chats: Mapped[list["Chat"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    travel_plans: Mapped[list["TravelPlan"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
