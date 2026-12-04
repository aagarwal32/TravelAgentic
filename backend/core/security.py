from datetime import datetime, timedelta, timezone
from hashlib import sha256
from typing import Annotated
from uuid import uuid4

import jwt
from jwt.exceptions import InvalidTokenError
from pwdlib import PasswordHash
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.config import settings
from db.database import get_db
from models.user import RevokedToken, User

password_hash = PasswordHash.recommended()
DUMMY_HASH = password_hash.hash("dummy-password-for-timing-safety")

SESSION_COOKIE = "travelagentic_session"
oauth2_scheme = OAuth2PasswordBearer(tokenUrl=f"{settings.API_PREFIX}/auth/login", auto_error=False)

# password verification & hashing
def verify_password(plain_password: str, hashed_password: str) -> bool:
    return password_hash.verify(plain_password, hashed_password)

def get_password_hash(password: str) -> str:
    return password_hash.hash(password)

# token creation
def token_expiry() -> datetime:
    return datetime.now(timezone.utc) + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)


def create_access_token(data: dict, expire: datetime | None = None) -> str:
    to_encode = data.copy()
    # set expiry to payload
    to_encode.update({"exp": expire or token_expiry(), "jti": uuid4().hex})
    return jwt.encode(
        to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM
        )

def token_fingerprint(token: str) -> str:
    # The signed header and payload also identify tokens issued before jti was added.
    return sha256(token.rsplit(".", 1)[0].encode()).hexdigest()


def decode_token(token: str) -> dict:
    return jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM],
                      options={"require": ["exp", "sub"]})


def revoke_tokens(db: Session, tokens: set[str]) -> None:
    valid = {}
    for token in tokens:
        try:
            expires = int(decode_token(token)["exp"])
        except (InvalidTokenError, ValueError, TypeError):
            continue  # Logout is idempotent even if a cookie has expired.
        valid[token_fingerprint(token)] = expires
    if not valid:
        return
    db.execute(delete(RevokedToken).where(RevokedToken.expires_at <= int(datetime.now(timezone.utc).timestamp())))
    for fingerprint, expiry in sorted(valid.items()):
        if db.get(RevokedToken, fingerprint) is None:
            try:
                with db.begin_nested():
                    db.add(RevokedToken(fingerprint=fingerprint, expires_at=expiry))
            except IntegrityError:
                # Another worker may have committed this logout first.
                if db.get(RevokedToken, fingerprint) is None:
                    raise
    db.commit()


# authentication
def authenticate_user(db: Session, identifier: str, password: str) -> User | None:
    candidates = (
        db.query(User)
        .filter((User.username == identifier) | (User.email == identifier.lower()))
        .all()
    )
    if not candidates:
        # Keep a password comparison even for an unknown identifier.
        verify_password(password, DUMMY_HASH)
    matches = []
    for candidate in candidates:
        verified = verify_password(password, candidate.hashed_password or DUMMY_HASH)
        if verified and candidate.hashed_password is not None:
            matches.append(candidate)
    if len(matches) != 1:
        return None
    user = matches[0]
    if not user.email_verified:
        raise HTTPException(403, "Check your email to verify your account, or request a new verification link.")
    return user

# authorization - used on every protected route
def get_current_user(
        request: Request,
        token: Annotated[str | None, Depends(oauth2_scheme)],
        db: Session = Depends(get_db),
) -> User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if "authorization" not in request.headers:
        token = request.cookies.get(SESSION_COOKIE)
    if not token:
        raise credentials_exception
    try:
        payload = decode_token(token)
        user_id = payload.get("sub")
        user_id = int(user_id)
        request.state.session_expires = int(payload["exp"])
    except (InvalidTokenError, ValueError, TypeError, KeyError):
        raise credentials_exception

    user = db.query(User).filter(User.id == user_id).first()
    if (user is None or not user.email_verified or user.credential_version != payload.get("ver", 0)
            or db.get(RevokedToken, token_fingerprint(token)) is not None):
        raise credentials_exception
    return user
