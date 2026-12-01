"""Mailbox proofs are scoped to a user, a purpose and the current credential version."""
import secrets
import time
from hashlib import sha256
from typing import Literal

from fastapi import HTTPException
from sqlalchemy import Engine, update
from sqlalchemy.orm import Session

from core.security import get_password_hash, verify_password
from models.user import User
from services.account_mail import Mailer, deliver_link

Purpose = Literal["verify-email", "reset-password"]
CLEAR_LINKS = dict(verification_digest=None, verification_expires=None, reset_digest=None, reset_expires=None)


def new_link(purpose: Purpose) -> tuple[str, dict]:
    secret = secrets.token_urlsafe(32)
    digest = sha256(secret.encode()).hexdigest()
    now = int(time.time())
    if purpose == "verify-email":
        return secret, dict(verification_digest=digest, verification_expires=now + 86400)
    return secret, dict(reset_digest=digest, reset_expires=now + 1800)


def request_link(bind: Engine, email: str, purpose: Purpose, mailer: Mailer) -> None:
    # The caller queues this same task for every address, after sending the 202.
    with Session(bind) as db:
        user = db.query(User).filter_by(email=email).one_or_none()
        if not user or not user.hashed_password or (purpose == "verify-email" and user.email_verified):
            return
        secret, fields = new_link(purpose)
        user_id = user.id
        changed = db.execute(update(User).where(
            User.id == user_id, User.credential_version == user.credential_version,
        ).values(**fields))
        db.commit()
        if not changed.rowcount:
            return
    deliver_link(mailer, email, purpose, f"{user_id}.{secret}")


def consume_link(db: Session, purpose: Purpose, token: str, password: str) -> None:
    invalid = HTTPException(400, "Invalid or expired link. Request a new link and try again.")
    identifier, _, secret = token.partition(".")
    if (not identifier.isascii() or not identifier.isdecimal() or len(identifier) > 19
            or int(identifier) > 2**63 - 1 or len(secret) != 43 or len(password) > 128):
        raise invalid
    user = db.get(User, int(identifier))
    verify = purpose == "verify-email"
    digest_col = User.verification_digest if verify else User.reset_digest
    expires_col = User.verification_expires if verify else User.reset_expires
    digest = sha256(secret.encode()).hexdigest()
    stored = getattr(user, digest_col.key, None)
    if not secrets.compare_digest(stored or "0" * 64, digest) or user is None or not user.hashed_password:
        raise invalid
    if (getattr(user, expires_col.key) or 0) <= time.time():
        raise invalid
    fields = dict(**CLEAR_LINKS, email_verified=True, credential_version=User.credential_version + 1)
    if verify:
        if user.email_verified or not verify_password(password, user.hashed_password):
            raise HTTPException(400, "Check the signup password or request a password reset.")
    else:
        fields["hashed_password"] = get_password_hash(password)
    # Only one concurrent redemption can update this row. Also recheck expiry after hashing.
    changed = db.execute(update(User).where(
        User.id == user.id, User.credential_version == user.credential_version,
        digest_col == digest, expires_col > int(time.time()),
    ).values(**fields))
    if not changed.rowcount:
        db.rollback()
        raise invalid
    db.commit()
