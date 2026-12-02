from typing import List, Literal, Optional
from pydantic_settings import BaseSettings
from pydantic import AnyHttpUrl, PositiveInt, SecretStr, field_validator

# reads from .env
class Settings(BaseSettings):
    SECRET_KEY: str
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    
    GOOGLE_CLIENT_ID: Optional[str] = None

    AUTH_PUBLIC_URL: AnyHttpUrl = AnyHttpUrl("http://localhost:5173")
    AUTH_RATE_WINDOW_SECONDS: PositiveInt = 900
    AUTH_LOGIN_IP_LIMIT: PositiveInt = 60
    AUTH_LOGIN_IDENTIFIER_LIMIT: PositiveInt = 10
    AUTH_SIGNUP_IP_LIMIT: PositiveInt = 20
    AUTH_GOOGLE_IP_LIMIT: PositiveInt = 60
    # Email links: requests that send mail (forgot password, resend verification) per IP and
    # per address, and redemptions (verify, reset) per IP, all per AUTH_RATE_WINDOW_SECONDS
    AUTH_EMAIL_IP_LIMIT: PositiveInt = 10
    AUTH_EMAIL_ADDRESS_LIMIT: PositiveInt = 3
    AUTH_LINK_IP_LIMIT: PositiveInt = 30
    FORWARDED_ALLOW_IPS: str = ""
    EMAIL_BACKEND: Literal["console", "smtp"] = "console"
    EMAIL_FROM: str = "TravelAgentic <no-reply@localhost>"
    SMTP_HOST: str = "localhost"
    SMTP_PORT: int = 587
    SMTP_SECURITY: Literal["starttls", "ssl"] = "starttls"
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: SecretStr = SecretStr("")

    API_PREFIX: str = "/api"
    DEBUG: bool = False

    DATABASE_URL: str
    ALLOWED_ORIGINS: str = ""

    # LiteAPI (hotels). Use a sandbox key in .env during development.
    LITEAPI_API_KEY: Optional[str] = None
    LITEAPI_BASE_URL: str = "https://api.liteapi.travel/v3.0"
    LITEAPI_DAILY_LIMIT: int = 200

    # Duffel (live flights). Use a test-mode key in .env; the live key is only for the
    # pre-demo run. Every search goes through the guarded Duffel client, which stops
    # (and fails clearly) once the daily limit is reached.
    DUFFEL_API_KEY: Optional[str] = None
    DUFFEL_DAILY_SEARCH_LIMIT: int = 50

    # Claude API (the agent's LLM). Optional at startup; AI calls fail clearly without it.
    ANTHROPIC_API_KEY: Optional[str] = None
    LLM_MODEL: str = "claude-haiku-5-5"

    @field_validator("AUTH_PUBLIC_URL")
    @classmethod
    def mail_link_origin(cls, url: AnyHttpUrl) -> AnyHttpUrl:
        if url.username or url.password or url.query or url.fragment or url.path not in ("", "/"):
            raise ValueError("Use the public origin of the React application.")
        if url.scheme != "https" and url.host not in {"localhost", "127.0.0.1", "[::1]"}:
            raise ValueError("Email links require HTTPS outside localhost.")
        return url

    @field_validator("ALLOWED_ORIGINS")
    def parse_allowed_origins(cls, v: str) -> List[str]:
        return v.split(",") if v else []
    
    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"
        case_sensitive = True

settings = Settings() #type: ignore[call-arg]
