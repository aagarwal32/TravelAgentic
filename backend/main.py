from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from core.config import settings
from db.database import create_tables
from routes import auth, auth_pages, chats, hotels, trips


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # create any missing tables on startup (existing tables and data are left alone)
    create_tables()
    yield


app = FastAPI(lifespan=lifespan)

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
app.include_router(auth_pages.router)
app.mount("/auth-assets", StaticFiles(directory=auth_pages.BACKEND / "auth_assets"), name="auth_assets")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
