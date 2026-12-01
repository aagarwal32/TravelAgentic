import re
import secrets
from dataclasses import dataclass

from fastapi import HTTPException
from google.auth import exceptions
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2 import id_token
from jwt.exceptions import PyJWTError
from pydantic import EmailStr, TypeAdapter
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.config import settings
from core.security import verify_password
from models.user import User
from services.email_verification import CLEAR_LINKS


@dataclass(frozen=True)
class GoogleIdentity:
    subject: str
    email: str
    authoritative: bool = False


def verify_google_identity(credential: str) -> GoogleIdentity:
    if not settings.GOOGLE_CLIENT_ID:
        raise HTTPException(503, "Google sign-in is unavailable. Please use your password.")
    try:
        claims = id_token.verify_oauth2_token(
            credential, GoogleRequest(), audience=settings.GOOGLE_CLIENT_ID
        )
        subject = claims["sub"]
        if not isinstance(subject, str) or not 0 < len(subject) <= 255:
            raise ValueError("Invalid subject")
        if claims.get("email_verified") is not True:
            raise ValueError("Unverified email")
        email = TypeAdapter(EmailStr).validate_python(claims["email"]).lower()
        return GoogleIdentity(subject, email, email.endswith("@gmail.com") or bool(claims.get("hd")))
    except exceptions.TransportError as exc:
        raise HTTPException(503, "Google is unavailable. Please try again.") from exc
    except (exceptions.GoogleAuthError, ValueError, KeyError, TypeError, PyJWTError) as exc:
        raise HTTPException(401, "Google sign-in could not be verified. Please try again.") from exc


def resolve_google_user(db: Session, identity: GoogleIdentity, password: str | None) -> User:
    for _ in range(3):
        user = db.query(User).filter_by(google_sub=identity.subject).one_or_none()
        if user:
            return user

        user = db.query(User).filter_by(email=identity.email).one_or_none()
        try:
            if user:
                if user.google_sub == identity.subject:
                    return user  # Another request created the account between the two lookups.
                if user.google_sub or not user.hashed_password:
                    raise HTTPException(409, "This email is associated with another sign-in.")
                fields = {"google_sub": identity.subject}
                if user.email_verified:
                    if password is None:
                        raise HTTPException(409, {"code": "password_required", "username": user.username})
                    if not verify_password(password, user.hashed_password):
                        raise HTTPException(401, "Incorrect password. Your account has not been linked.")
                else:
                    if not identity.authoritative:
                        raise HTTPException(409, "Use Forgot password to confirm your mailbox, then link Google.")
                    fields.update(**CLEAR_LINKS, email_verified=True, hashed_password=None,
                                  credential_version=User.credential_version + 1)
                linked = db.execute(update(User).where(
                    User.id == user.id, User.google_sub.is_(None),
                    User.credential_version == user.credential_version,
                    User.hashed_password == user.hashed_password,
                ).values(**fields))
                if not linked.rowcount:
                    db.rollback()
                    continue
            else:
                stem = re.sub(r"[^a-z0-9]+", "-", identity.email.split("@")[0]).strip("-")
                username = f"{(stem or 'traveler')[:16]}-{secrets.token_hex(4)}"
                user = User(username=username, email=identity.email, google_sub=identity.subject, email_verified=True)
                db.add(user)

            db.commit()
            return user
        except IntegrityError:
            # Re-read the winner after concurrent account creation or a username collision.
            db.rollback()
    raise HTTPException(409, "Could not finish signing in. Please try again.")
