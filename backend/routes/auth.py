from hashlib import sha256
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.auth_limits import RateLimiter, get_auth_limiter
from core.security import (
    SESSION_COOKIE, authenticate_user, create_access_token, get_current_user, get_password_hash,
    oauth2_scheme, revoke_tokens, token_expiry,
    )
from db.database import get_db
from models import User
from schemas.user import EmailLinkRequest, EmailRequest, GoogleSignInRequest, UserRegisterRequest, UserResponse
from services.google_signin import resolve_google_user, verify_google_identity
from core.config import settings
from services.account_mail import Mailer, deliver_link, get_mailer
from services.email_verification import consume_link, new_link, request_link

router = APIRouter(prefix="/auth", tags=["auth"])
AuthLimiter = Annotated[RateLimiter, Depends(get_auth_limiter)]


def check_quota(limiter: RateLimiter, action: str, key: str, limit: int) -> None:
    retry = limiter.consume((action, key), limit)
    if retry:
        raise HTTPException(429, "Too many attempts. Please try again later.",
                            headers={"Retry-After": str(retry)})


def ip_quota(action: str, limit: int):
    def check_ip(request: Request, limiter: AuthLimiter) -> None:
        # Uvicorn resolves trusted proxy hops once, before creating this request.
        client = request.client.host if request.client else "unknown"
        check_quota(limiter, action, client, limit)
    return check_ip


login_ip_quota = ip_quota("login-ip", settings.AUTH_LOGIN_IP_LIMIT)
# Both mail-sending routes share one per-IP quota; link redemptions have their own
email_ip_quota = ip_quota("email-ip", settings.AUTH_EMAIL_IP_LIMIT)
link_ip_quota = ip_quota("link-ip", settings.AUTH_LINK_IP_LIMIT)


def email_address_quota(limiter: RateLimiter, purpose: str, email: str) -> None:
    """At most AUTH_EMAIL_ADDRESS_LIMIT emails of one purpose to one address per window, so
    the server can't be used to flood an inbox. Counted whether or not the account exists,
    so a 429 says nothing about who has an account; keyed by a hash, not the address."""
    check_quota(limiter, f"email-{purpose}", sha256(email.encode()).hexdigest(), settings.AUTH_EMAIL_ADDRESS_LIMIT)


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


def password_user(_ip: Annotated[None, Depends(login_ip_quota)], form: Annotated[OAuth2PasswordRequestForm, Depends()],
                  limiter: AuthLimiter, db: Session = Depends(get_db)) -> User:
    identifier = form.username.lower() if "@" in form.username else form.username
    check_quota(limiter, "login-id", sha256(identifier.encode()).hexdigest(), settings.AUTH_LOGIN_IDENTIFIER_LIMIT)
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
    access_token = create_access_token(data={"sub": str(user.id), "ver": user.credential_version})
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
        SESSION_COOKIE, create_access_token({"sub": str(user.id), "ver": user.credential_version}, expire),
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


@router.post("/google", response_model=UserResponse, dependencies=[
    Depends(require_same_origin), Depends(ip_quota("google-ip", settings.AUTH_GOOGLE_IP_LIMIT)),
])
def google_session(
    body: GoogleSignInRequest, request: Request, response: Response, db: Session = Depends(get_db),
) -> User:
    identity = verify_google_identity(body.credential)
    user = resolve_google_user(db, identity, body.password)
    return start_session(request, response, user)


@router.post("/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED,
             dependencies=[Depends(ip_quota("signup-ip", settings.AUTH_SIGNUP_IP_LIMIT))])
def register(
    request: UserRegisterRequest, tasks: BackgroundTasks, mailer: Annotated[Mailer, Depends(get_mailer)],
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

    secret, verification = new_link("verify-email")
    new_user = User(
        **verification, email_verified=False,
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
    tasks.add_task(deliver_link, mailer, email, "verify-email", f"{new_user.id}.{secret}")
    return new_user

@router.post("/forgot-password", status_code=202, dependencies=[Depends(email_ip_quota)])
def forgot_password(body: EmailRequest, tasks: BackgroundTasks, mailer: Annotated[Mailer, Depends(get_mailer)],
                    limiter: AuthLimiter, db: Session = Depends(get_db)) -> dict:
    email_address_quota(limiter, "reset-password", body.email.lower())
    tasks.add_task(request_link, db.get_bind(), body.email.lower(), "reset-password", mailer)
    return {"message": "If this address has a password account, check your email for a reset link."}


@router.post("/resend-verification", status_code=202, dependencies=[Depends(email_ip_quota)])
def resend_verification(body: EmailRequest, tasks: BackgroundTasks, mailer: Annotated[Mailer, Depends(get_mailer)],
                        limiter: AuthLimiter, db: Session = Depends(get_db)) -> dict:
    email_address_quota(limiter, "verify-email", body.email.lower())
    tasks.add_task(request_link, db.get_bind(), body.email.lower(), "verify-email", mailer)
    return {"message": "If this address is awaiting verification, check your email for a new link."}


@router.post("/verify-email", status_code=204, dependencies=[Depends(link_ip_quota)])
def verify_email(body: EmailLinkRequest, db: Session = Depends(get_db)) -> None:
    consume_link(db, "verify-email", body.token.get_secret_value(), body.password.get_secret_value())


@router.post("/reset-password", status_code=204, dependencies=[Depends(link_ip_quota)])
def reset_password(body: EmailLinkRequest, db: Session = Depends(get_db)) -> None:
    password = body.password.get_secret_value()
    if not 8 <= len(password) <= 128:
        raise HTTPException(422, "Choose a password of 8–128 characters.")
    consume_link(db, "reset-password", body.token.get_secret_value(), password)
