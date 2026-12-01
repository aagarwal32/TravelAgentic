from pathlib import Path

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from core.config import settings

BACKEND = Path(__file__).resolve().parents[1]
templates = Jinja2Templates(directory=BACKEND / "templates")
router = APIRouter(include_in_schema=False)


@router.get("/login", response_class=HTMLResponse, name="login_page")
@router.get("/signup", response_class=HTMLResponse, name="signup_page")
def auth_page(request: Request):
    local_http = request.url.scheme == "http" and request.url.hostname in {"localhost", "127.0.0.1", "::1"}
    return templates.TemplateResponse(
        request=request,
        name="auth.html",
        context={
            "signup": request.scope["route"].name == "signup_page",
            "api": request.scope.get("root_path", "") + settings.API_PREFIX + "/auth",
            "auth_public_url": str(settings.AUTH_PUBLIC_URL).rstrip("/"),
            "google_client": settings.GOOGLE_CLIENT_ID or "",
        },
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer-when-downgrade" if local_http else "strict-origin-when-cross-origin",
            "Cross-Origin-Opener-Policy": "same-origin-allow-popups",
        },
    )
