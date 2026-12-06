from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from core.config import settings
from db.database import create_tables
from routes import auth, auth_pages, chats, hotels, plans, trips
from schemas.user import UserRegisterRequest


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # create any missing tables on startup (existing tables and data are left alone)
    create_tables()
    yield


app = FastAPI(lifespan=lifespan)

_VALIDATION_MESSAGES = {
    "missing": "Field required.",
    "string_too_short": "Value is too short.",
    "string_too_long": "Value is too long.",
    "email_username": "Choose a username other than an email address.",
}


@app.exception_handler(RequestValidationError)
async def invalid_request(_request: Request, exc: RequestValidationError) -> JSONResponse:
    # Pydantic can include user input in messages, context, and nested locations
    # (e.g. dictionary keys). Build public errors solely from known labels.
    details = []
    for error in exc.errors():
        loc = error.get("loc", ())
        source = loc[0] if loc and loc[0] in ("body", "path", "query", "header", "cookie") else "request"
        public_loc = [source]
        if source == "body" and len(loc) == 2 and loc[1] in UserRegisterRequest.model_fields:
            public_loc.append(loc[1])
        kind = error["type"] if error["type"] in _VALIDATION_MESSAGES else "invalid"
        details.append({"loc": public_loc, "type": kind, "msg": _VALIDATION_MESSAGES.get(kind, "Invalid value.")})
    return JSONResponse(status_code=422, content={"detail": details})


app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"]
)

# include routers
app.include_router(auth.router, prefix=settings.API_PREFIX)
app.include_router(trips.router, prefix=settings.API_PREFIX)
app.include_router(chats.router, prefix=settings.API_PREFIX)
app.include_router(hotels.router, prefix=settings.API_PREFIX)
app.include_router(plans.router, prefix=settings.API_PREFIX)
app.include_router(auth_pages.router)
app.mount("/auth-assets", StaticFiles(directory=auth_pages.BACKEND / "auth_assets"), name="auth_assets")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True,
                forwarded_allow_ips=settings.FORWARDED_ALLOW_IPS)
