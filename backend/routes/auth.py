from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.security import (
    SESSION_COOKIE, authenticate_user, create_access_token, get_current_user, get_password_hash,
    oauth2_scheme, revoke_tokens, token_expiry,
    )
from db.database import get_db
from models import User
from schemas.user import GoogleSignInRequest, UserRegisterRequest, UserResponse
from services.google_signin import resolve_google_user, verify_google_identity
from core.config import settings

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/config")
def config() -> dict:
    """Public sign-in settings for the frontend: the Google web client ID (null when Google
    sign-in is off). The client ID is public by design; no secret is involved."""
    return {"google_client_id": settings.GOOGLE_CLIENT_ID or None}


@router.get("/me", response_model=UserResponse)
def me(request: Request, response: Response, current_user: Annotated[User, Depends(get_current_user)]) -> User:
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Session-Expires"] = str(request.state.session_expires)
    return current_user


def password_user(form: Annotated[OAuth2PasswordRequestForm, Depends()], db: Session = Depends(get_db)) -> User:
    user = authenticate_user(db, form.username, form.password)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username/email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


@router.post("/login")
def login(user: Annotated[User, Depends(password_user)]) -> dict:
    access_token = create_access_token(data={"sub": str(user.id)})
    return {"access_token": access_token, "token_type": "bearer"}


def require_same_origin(request: Request) -> None:
    origin = f"{request.url.scheme}://{request.url.netloc}"
    if request.headers.get("origin") != origin:
        raise HTTPException(403, "Sign in from the TravelAgentic page.")


def session_cookie_path(request: Request) -> str:
    return request.scope.get("root_path", "") + settings.API_PREFIX


def start_session(request: Request, response: Response, user: User) -> User:
    expire = token_expiry()
    response.headers["X-Session-Expires"] = str(int(expire.timestamp()))
    response.set_cookie(
        SESSION_COOKIE, create_access_token({"sub": str(user.id)}, expire),
        max_age=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        httponly=True, secure=request.url.scheme == "https", samesite="lax",
        path=session_cookie_path(request),
    )
    response.headers["Cache-Control"] = "no-store"
    return user


@router.post("/session", response_model=UserResponse, dependencies=[Depends(require_same_origin)])
def password_session(request: Request, response: Response, user: Annotated[User, Depends(password_user)]) -> User:
    return start_session(request, response, user)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_same_origin)])
def logout(request: Request, response: Response, bearer: Annotated[str | None, Depends(oauth2_scheme)],
           db: Session = Depends(get_db)) -> None:
    tokens = {bearer} if bearer else set()
    # request.cookies collapses duplicate names. Both the current and the legacy
    # path may present a distinct session on this endpoint.
    for header in request.headers.getlist("cookie"):
        for entry in header.split(";"):
            name, _, value = entry.strip().partition("=")
            if name == SESSION_COOKIE and value:
                tokens.add(value.strip('"'))
    revoke_tokens(db, tokens)
    path = session_cookie_path(request)
    # Browsers that signed in before the path change may also have the narrower cookie.
    for cookie_path in (path + "/auth", path):
        response.delete_cookie(
            SESSION_COOKIE, path=cookie_path, httponly=True,
            secure=request.url.scheme == "https", samesite="lax",
        )
    response.headers["Cache-Control"] = "no-store"


@router.post("/google", response_model=UserResponse, dependencies=[Depends(require_same_origin)])
def google_session(
    body: GoogleSignInRequest, request: Request, response: Response, db: Session = Depends(get_db),
) -> User:
    identity = verify_google_identity(body.credential)
    user = resolve_google_user(db, identity, body.password)
    return start_session(request, response, user)


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def register(
    request: UserRegisterRequest,
    db: Session = Depends(get_db),
) -> User:
    email = request.email.lower()

    existing_user = (
        db.query(User)
        .filter((User.username == request.username) | (User.email == email))
        .first()
    )
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username or email already registered",
        )

    new_user = User(
        username=request.username,
        email=email,
        hashed_password=get_password_hash(request.password),
        first_name=request.first_name,
        last_name=request.last_name,
    )
    db.add(new_user)

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username or email already registered",
        )

    db.refresh(new_user)
    return new_user
