"""Auth route tests against an in-memory database; database.db is never touched."""

import io
import re
from contextlib import redirect_stdout

import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
import unittest
from unittest.mock import patch

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

# Supply required application settings when no .env is present.
with patch.dict(os.environ, {
    "SECRET_KEY": "test-only-secret-key-at-least-32-bytes-long", "DATABASE_URL": "sqlite://",
}):
    import models  # noqa: F401  registers every model on Base.metadata
    from core.auth_limits import MemoryRateLimiter, get_auth_limiter
    from core.config import settings
    from core.security import SESSION_COOKIE, get_current_user
    from db.database import Base, get_db
    from main import app
    from routes import auth

REGISTER = "/api/auth/register"
LOGIN = "/api/auth/login"
ME = "/api/auth/me"
USER = {"username": "testname", "email": "Testname@Example.com", "password": "password123",
        "first_name": "Testname"}


def email_token(outbox, path):
    tokens = re.findall(r"/" + path + r"#token=([A-Za-z0-9._-]+)", outbox.getvalue())
    if not tokens:
        raise AssertionError(f"No {path} link in the test mailbox")
    return tokens[-1]


class AuthTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(settings, "EMAIL_BACKEND", "console"))
        self.outbox = self.enterContext(redirect_stdout(io.StringIO()))
        # Fresh in-memory database per test; StaticPool keeps one shared connection
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False},
                               poolclass=StaticPool)
        Base.metadata.create_all(engine)
        self.addCleanup(engine.dispose)
        Session = sessionmaker(bind=engine)
        self.session = Session

        def test_db():
            db = Session()
            try:
                yield db
            finally:
                db.close()

        app.dependency_overrides[get_db] = test_db
        limiter = MemoryRateLimiter(900)
        app.dependency_overrides[get_auth_limiter] = lambda: limiter
        self.addCleanup(app.dependency_overrides.clear)
        # Not used as a context manager, so the startup hook (create_tables) doesn't run
        self.client = TestClient(app)

    def register(self, **changes):
        return self.client.post(REGISTER, json={**USER, **changes})

    def register_verified(self):
        registered = self.register()
        registered.raise_for_status()
        self.client.post("/api/auth/verify-email", json={"token": email_token(self.outbox, "verify-email"),
                         "password": USER["password"]}).raise_for_status()
        return registered

    def login(self, identifier, password="password123"):
        return self.client.post(LOGIN, data={"username": identifier, "password": password})

    def token(self):
        self.register_verified()
        return self.login("testname").json()["access_token"]

    # register

    def test_register_returns_user_without_password(self):
        r = self.register()
        self.assertEqual(r.status_code, 201)
        body = r.json()
        self.assertEqual(body["username"], "testname")
        self.assertEqual(body["email"], "testname@example.com")  # stored lowercase
        self.assertNotIn("password", body)
        self.assertNotIn("hashed_password", body)

    def test_register_duplicate_username_or_email_is_409(self):
        self.register()
        self.assertEqual(self.register(email="new@example.com").status_code, 409)
        self.assertEqual(self.register(username="other", email="TESTNAME@example.com").status_code, 409)

    def test_register_rejects_invalid_input(self):
        for changes in ({"password": "short"}, {"email": "not-an-email"}, {"username": "ab"}):
            with self.subTest(changes=changes):
                self.assertEqual(self.register(**changes).status_code, 422)

    def test_validation_errors_keep_submitted_values_private(self):
        app.dependency_overrides[get_current_user] = lambda: models.User(id=1)
        marker = "Qx!9"
        responses = [
            self.register(password=marker),
            self.client.post(REGISTER, json={"password": marker}),  # missing fields expose the whole body
            self.client.get("/api/hotels/test", params={"adults": marker}),
        ]
        for response in responses:
            with self.subTest(path=response.request.url.path):
                self.assertEqual(response.status_code, 422)
                self.assertNotIn(marker, response.text)

    def test_registration_rejects_email_shaped_username(self):
        self.assertEqual(self.register(username="Other@Example.org").status_code, 422)
        with self.session() as db:
            self.assertEqual(db.query(models.User).count(), 0)

    def test_register_limits_match_database_columns(self):
        # The users table allows 25 characters; longer values would crash on Postgres
        self.assertEqual(self.register(username="u" * 26).status_code, 422)
        self.assertEqual(self.register(username="other", email="o@example.com",
                                       first_name="f" * 26).status_code, 422)
        self.assertEqual(self.register(username="u" * 25).status_code, 201)

    def test_pending_signup_blocks_cookie_and_bearer_until_verified(self):
        self.register().raise_for_status()
        self.assertEqual(self.login("testname").status_code, 403)
        response = self.client.post("/api/auth/session", data=USER, headers={"Origin": "http://testserver"})
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("set-cookie", response.headers)
        self.assertEqual(self.client.get(ME).status_code, 401)
        token = email_token(self.outbox, "verify-email")
        body = {"token": token, "password": USER["password"]}
        self.assertEqual(self.client.post("/api/auth/verify-email", json={**body, "password": "incorrect"}).status_code, 400)
        self.assertEqual(self.client.post("/api/auth/verify-email", json=body).status_code, 204)
        self.assertEqual(self.client.post("/api/auth/verify-email", json=body).status_code, 400)
        self.assertEqual(self.login("testname").status_code, 200)

    def test_expired_and_superseded_links_and_reset_privacy(self):
        self.register().raise_for_status()
        first = email_token(self.outbox, "verify-email")
        address = {"email": USER["email"]}
        self.client.post("/api/auth/resend-verification", json=address).raise_for_status()
        second = email_token(self.outbox, "verify-email")
        self.assertNotEqual(first, second)
        body = {"password": USER["password"]}
        self.assertEqual(self.client.post("/api/auth/verify-email", json={**body, "token": first}).status_code, 400)
        known = self.client.post("/api/auth/forgot-password", json=address)
        before = self.outbox.getvalue()
        unknown = self.client.post("/api/auth/forgot-password", json={"email": "missing@example.org"})
        self.assertEqual((known.status_code, known.content), (202, unknown.content))
        self.assertEqual(unknown.status_code, 202)
        self.assertEqual(self.outbox.getvalue(), before)
        reset = email_token(self.outbox, "reset-password")
        with self.session.begin() as db:
            user = db.query(models.User).one()
            self.assertNotIn(second.split(".")[-1], user.verification_digest)
            self.assertNotIn(reset.split(".")[-1], user.reset_digest)
            user.verification_expires = user.reset_expires = 1
        for route, token in (("verify-email", second), ("reset-password", reset)):
            self.assertEqual(self.client.post("/api/auth/" + route, json={**body, "token": token}).status_code, 400)

    def test_email_requests_are_limited_per_address_and_per_ip(self):
        self.register_verified()
        sent = lambda: self.outbox.getvalue().count("Subject: Reset your TravelAgentic password")
        for _ in range(settings.AUTH_EMAIL_ADDRESS_LIMIT):
            self.assertEqual(self.client.post("/api/auth/forgot-password", json={"email": USER["email"]}).status_code, 202)
        self.assertEqual(sent(), settings.AUTH_EMAIL_ADDRESS_LIMIT)
        over = self.client.post("/api/auth/forgot-password", json={"email": USER["email"]})
        self.assertEqual(over.status_code, 429)
        self.assertTrue(int(over.headers["Retry-After"]) > 0)
        self.assertEqual(sent(), settings.AUTH_EMAIL_ADDRESS_LIMIT)   # no more mail to that inbox
        # The address limit counts unknown addresses too, so a 429 doesn't reveal accounts
        for _ in range(settings.AUTH_EMAIL_ADDRESS_LIMIT):
            self.client.post("/api/auth/forgot-password", json={"email": "nobody@example.org"})
        self.assertEqual(self.client.post("/api/auth/forgot-password", json={"email": "nobody@example.org"}).status_code, 429)
        # One IP can't spread requests over many addresses either (shared with resend)
        codes = [self.client.post("/api/auth/resend-verification", json={"email": f"user{n}@example.org"}).status_code
                 for n in range(settings.AUTH_EMAIL_IP_LIMIT)]
        self.assertIn(429, codes)

    def test_link_redemptions_are_limited_per_ip(self):
        body = {"token": "1." + "x" * 43, "password": "whatever12"}
        codes = [self.client.post("/api/auth/reset-password", json=body).status_code
                 for _ in range(settings.AUTH_LINK_IP_LIMIT + 1)]
        self.assertEqual(codes[:settings.AUTH_LINK_IP_LIMIT], [400] * settings.AUTH_LINK_IP_LIMIT)   # bad links
        self.assertEqual(codes[-1], 429)
        self.assertEqual(self.client.post("/api/auth/verify-email", json=body).status_code, 429)   # shared quota

    def test_reset_replaces_password_invalidates_session_and_is_single_use(self):
        self.register().raise_for_status()
        self.client.post("/api/auth/verify-email", json={"token": email_token(self.outbox, "verify-email"),
                         "password": USER["password"]}).raise_for_status()
        session = self.login("testname").json()["access_token"]
        self.client.post("/api/auth/forgot-password", json={"email": USER["email"]}).raise_for_status()
        body = {"token": email_token(self.outbox, "reset-password"), "password": "replacement-pass"}
        self.assertEqual(self.client.post("/api/auth/verify-email", json=body).status_code, 400)
        self.assertEqual(self.client.post("/api/auth/reset-password", json=body).status_code, 204)
        self.assertEqual(self.client.post("/api/auth/reset-password", json=body).status_code, 400)
        self.assertEqual(self.login("testname").status_code, 401)
        self.assertEqual(self.login("testname", body["password"]).status_code, 200)
        self.assertEqual(self.client.get(ME, headers={"Authorization": "Bearer " + session}).status_code, 401)

    def test_concurrent_reset_can_be_redeemed_only_once(self):
        from fastapi import HTTPException
        from core.security import get_password_hash
        from services.email_verification import consume_link, new_link

        with TemporaryDirectory() as directory:
            engine = create_engine("sqlite:///" + str(Path(directory) / "reset.db"))
            self.addCleanup(engine.dispose)
            Base.metadata.create_all(engine)
            sessions = sessionmaker(bind=engine)
            secret, fields = new_link("reset-password")
            with sessions.begin() as db:
                db.add(models.User(id=1, username="traveler", email="traveler@example.org",
                                   hashed_password=get_password_hash("previous-password"), **fields))
            start = Barrier(2)

            def redeem(password):
                with sessions() as db:
                    start.wait(timeout=5)
                    try:
                        consume_link(db, "reset-password", f"1.{secret}", password)
                        return 204
                    except HTTPException as exc:
                        return exc.status_code

            with ThreadPoolExecutor(max_workers=2) as workers:
                results = workers.map(redeem, ["first-password", "second-password"])
                self.assertEqual(sorted(results), [204, 400])

    def test_smtp_registration_and_failed_reset_delivery(self):
        from services.account_mail import SMTPMailer, get_mailer
        app.dependency_overrides[get_mailer] = SMTPMailer
        with patch("services.account_mail.smtplib.SMTP") as transport:
            smtp = transport.return_value.__enter__.return_value
            self.register().raise_for_status()
            smtp.starttls.assert_called_once()
            message = smtp.send_message.call_args.args[0]
            self.assertEqual(str(message["To"]), USER["email"].lower())
            self.assertIn("/verify-email#token=", message.get_content())
            smtp.send_message.side_effect = OSError("SMTP unavailable")
            with self.assertLogs("services.account_mail", level="ERROR"):
                failed = self.client.post("/api/auth/forgot-password", json={"email": USER["email"]})
            missing = self.client.post("/api/auth/forgot-password", json={"email": "nobody@example.org"})
            self.assertEqual((failed.status_code, failed.content), (202, missing.content))

    # login

    def test_legacy_login_selects_exactly_one_password_match(self):
        from core.security import get_password_hash

        identifier = "shared@example.org"
        with self.session.begin() as db:
            db.add_all([
                models.User(id=1, username=identifier, email="first@example.org", email_verified=True,
                            hashed_password=get_password_hash("first-password")),
                models.User(id=2, username="second", email=identifier, email_verified=True,
                            hashed_password=get_password_hash("second-password")),
            ])
        for user_id, password in ((1, "first-password"), (2, "second-password")):
            with self.subTest(user_id=user_id):
                response = self.login(identifier, password)
                self.assertEqual(response.status_code, 200)
                me = self.client.get(ME, headers={"Authorization": "Bearer " + response.json()["access_token"]})
                self.assertEqual(me.json()["id"], user_id)

        with self.session.begin() as db:
            db.get(models.User, 2).hashed_password = db.get(models.User, 1).hashed_password
        ambiguous = self.login(identifier, "first-password")
        self.assertEqual(ambiguous.status_code, 401)
        self.assertEqual(ambiguous.json(), self.login(identifier, "wrong-password").json())

    def test_login_throttles_one_identifier_across_both_routes_and_ips(self):
        with (patch.object(settings, "AUTH_LOGIN_IDENTIFIER_LIMIT", 10),
              patch.object(auth, "authenticate_user", return_value=None) as authenticate):
            for _ in range(10):
                self.assertEqual(self.login("Shared@Example.org").status_code, 401)
            other = TestClient(app, client=("192.0.2.8", 1234))
            blocked = other.post("/api/auth/session", headers={"Origin": "http://testserver"},
                                 data={"username": "shared@example.org", "password": "wrong"})
            self.assertEqual(blocked.status_code, 429)
            self.assertTrue(1 <= int(blocked.headers["Retry-After"]) <= 900)
            self.assertEqual(authenticate.call_count, 10)
            self.assertEqual(other.post(LOGIN, data=USER).status_code, 401)

    def test_ip_quotas_cover_auth_routes_and_ignore_untrusted_forwarding(self):
        headers = {"Origin": "http://testserver"}
        client = TestClient(app, headers=headers)
        for route, limit in ((LOGIN, settings.AUTH_LOGIN_IP_LIMIT),
                             (REGISTER, settings.AUTH_SIGNUP_IP_LIMIT),
                             ("/api/auth/google", settings.AUTH_GOOGLE_IP_LIMIT)):
            with self.subTest(route=route):
                for i in range(limit):
                    response = client.post(route, json={}, headers={"X-Forwarded-For": f"192.0.2.{i + 1}"})
                    self.assertEqual(response.status_code, 422)
                if route == LOGIN:
                    blocked = client.post("/api/auth/session", data=USER)
                elif route == REGISTER:
                    blocked = client.post(route, json=USER)
                else:
                    blocked = client.post(route, json={"credential": "sample", "password": "link-password"})
                self.assertEqual(blocked.status_code, 429)
                self.assertIn("Retry-After", blocked.headers)
        with self.session() as db:
            self.assertEqual(db.query(models.User).count(), 0)

    def test_trusted_proxy_uses_nearest_untrusted_client_ip(self):
        proxy = ProxyHeadersMiddleware(app, trusted_hosts="10.0.0.0/24")
        client = TestClient(proxy, client=("10.0.0.1", 1234))
        for i in range(settings.AUTH_SIGNUP_IP_LIMIT + 1):
            response = client.post(REGISTER, json={}, headers={
                "X-Forwarded-For": f"192.0.2.{i + 1}, 198.51.100.1, 10.0.0.2",
            })
            self.assertEqual(response.status_code, 422 if i < settings.AUTH_SIGNUP_IP_LIMIT else 429)
        other = client.post(REGISTER, json={}, headers={"X-Forwarded-For": "198.51.100.2, 10.0.0.2"})
        self.assertEqual(other.status_code, 422)

    def test_login_with_username_or_email_in_any_case(self):
        self.register_verified()
        for identifier in ("testname", "testname@example.com", "Testname@Example.com"):
            with self.subTest(identifier=identifier):
                r = self.login(identifier)
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.json()["token_type"], "bearer")
                self.assertTrue(r.json()["access_token"])

    def test_login_failures_share_one_message(self):
        self.register_verified()
        wrong = self.login("testname", password="wrong-password")
        unknown = self.login("ghost")
        self.assertEqual(wrong.status_code, 401)
        self.assertEqual(unknown.status_code, 401)
        # Same message, so the response doesn't reveal which accounts exist
        self.assertEqual(wrong.json(), unknown.json())

    def test_password_is_stored_hashed(self):
        self.register_verified()
        db = next(app.dependency_overrides[get_db]())
        stored = db.query(models.User).one().hashed_password
        self.assertNotEqual(stored, USER["password"])
        self.assertTrue(stored.startswith("$argon2"))

    # protected route

    def test_me_with_valid_token(self):
        r = self.client.get(ME, headers={"Authorization": f"Bearer {self.token()}"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["username"], "testname")

    def test_me_rejects_missing_or_bad_token(self):
        self.assertEqual(self.client.get(ME).status_code, 401)
        bad = self.client.get(ME, headers={"Authorization": "Bearer not-a-token"})
        self.assertEqual(bad.status_code, 401)

    def test_me_rejects_expired_token(self):
        self.register_verified()
        with patch.object(settings, "ACCESS_TOKEN_EXPIRE_MINUTES", -1):
            expired = self.login("testname").json()["access_token"]
        r = self.client.get(ME, headers={"Authorization": f"Bearer {expired}"})
        self.assertEqual(r.status_code, 401)

    def test_me_rejects_token_signed_with_another_key(self):
        token = self.token()
        with patch.object(settings, "SECRET_KEY", "a-different-secret-key-at-least-32-bytes"):
            r = self.client.get(ME, headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(r.status_code, 401)

    def test_config_gives_the_public_google_client_id(self):
        with patch.object(settings, "GOOGLE_CLIENT_ID", "abc.apps.googleusercontent.com"):
            self.assertEqual(self.client.get("/api/auth/config").json(), {"google_client_id": "abc.apps.googleusercontent.com"})
        with patch.object(settings, "GOOGLE_CLIENT_ID", None):
            self.assertEqual(self.client.get("/api/auth/config").json(), {"google_client_id": None})

    def test_swagger_login_url_matches_route(self):
        spec = self.client.get("/openapi.json").json()
        flow = spec["components"]["securitySchemes"]["OAuth2PasswordBearer"]["flows"]["password"]
        self.assertEqual(flow["tokenUrl"], LOGIN)

    def test_browser_session_requires_origin_and_sets_https_cookie(self):
        self.register_verified()
        data = {"username": USER["email"], "password": USER["password"]}
        self.client.base_url = "https://testserver"
        for origin in (None, "null", "https://other.example"):
            headers = {"Origin": origin} if origin else {}
            result = self.client.post("/api/auth/session", data=data, headers=headers)
            self.assertEqual(result.status_code, 403)
            self.assertNotIn("set-cookie", result.headers)
        result = self.client.post("/api/auth/session", data=data, headers={"Origin": "https://testserver"})
        self.assertEqual(result.json()["username"], USER["username"])
        self.assertNotIn("access_token", result.json())
        for flag in ["HttpOnly", "Secure", "SameSite=lax", "Max-Age=1800"]:
            self.assertIn(flag, result.headers["set-cookie"])
        self.assertEqual(SimpleCookie(result.headers["set-cookie"])[SESSION_COOKIE]["path"], "/api")
        self.assertEqual(self.client.get(ME).json(), result.json())
        self.assertEqual(self.client.get(ME, headers={"Authorization": "Bearer invalid"}).status_code, 401)
        with patch("jwt.api_jwt.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime.now(timezone.utc) + timedelta(hours=1)
            self.assertEqual(self.client.get(ME).status_code, 401)

    def test_cookie_authenticates_protected_route_outside_auth(self):
        self.register_verified()
        test_app = FastAPI()
        test_app.include_router(auth.router, prefix=settings.API_PREFIX)
        test_app.dependency_overrides[get_db] = app.dependency_overrides[get_db]

        @test_app.get("/api/trips")
        def trips(user: models.User = Depends(get_current_user)):
            return {"owner": user.id}

        origin = "https://testserver"
        with TestClient(test_app, base_url=origin + "/planner", root_path="/planner") as client:
            signed_in = client.post("api/auth/session", data=USER, headers={"Origin": origin})
            self.assertEqual(signed_in.status_code, 200)
            cookie = SimpleCookie(signed_in.headers["set-cookie"])[SESSION_COOKIE]
            self.assertEqual(cookie["path"], "/planner/api")
            self.assertEqual(client.get("api/trips").json(), {"owner": signed_in.json()["id"]})
            self.assertEqual(client.post("api/auth/logout", headers={"Origin": origin}).status_code, 204)
            self.assertEqual(client.get("api/trips").status_code, 401)

    def test_logout_requires_origin_and_clears_current_and_legacy_cookies(self):
        self.register_verified()
        origin = "https://testserver"
        self.client.base_url = origin
        signed_in = self.client.post("/api/auth/session", data=USER, headers={"Origin": origin})
        self.assertEqual(signed_in.status_code, 200)
        cookie = SimpleCookie(signed_in.headers["set-cookie"])[SESSION_COOKIE]
        self.client.cookies.set(SESSION_COOKIE, cookie.value, domain="testserver.local", path="/api/auth")
        for headers in ({}, {"Origin": "https://other.example"}):
            denied = self.client.post("/api/auth/logout", headers=headers)
            self.assertEqual(denied.status_code, 403)
            self.assertNotIn("set-cookie", denied.headers)
        self.assertEqual(self.client.get(ME).status_code, 200)

        for _ in range(2):
            result = self.client.post("/api/auth/logout", headers={"Origin": origin})
            self.assertEqual(result.status_code, 204)
            self.assertEqual(result.content, b"")
            self.assertEqual(result.headers["cache-control"], "no-store")
            expired = [SimpleCookie(header)[SESSION_COOKIE] for header in result.headers.get_list("set-cookie")]
            self.assertIn(cookie["path"], [entry["path"] for entry in expired])
            for entry in expired:
                self.assertEqual(entry["max-age"], "0")
                for flag in ("httponly", "secure", "samesite"):
                    self.assertEqual(entry[flag], cookie[flag])
            self.assertEqual(self.client.get(ME).status_code, 401)

    def test_logout_revokes_only_the_presented_session(self):
        other_session = self.token()
        origin = {"Origin": "http://testserver"}
        self.client.post("/api/auth/session", data=USER, headers=origin).raise_for_status()
        session = self.client.cookies.get(SESSION_COOKIE)
        self.assertEqual(self.client.post("/api/auth/logout", headers=origin).status_code, 204)
        self.assertEqual(self.client.get(ME, headers={"Authorization": f"Bearer {session}"}).status_code, 401)
        self.assertEqual(self.client.get(ME, headers={"Authorization": f"Bearer {other_session}"}).status_code, 200)

    def test_logout_revokes_a_bearer_issued_before_session_ids(self):
        user_id = self.register().json()["id"]
        with self.session.begin() as db:
            db.get(models.User, user_id).email_verified = True
        token = jwt.encode({"sub": str(user_id), "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
                           settings.SECRET_KEY, algorithm=settings.ALGORITHM)
        headers = {"Origin": "http://testserver", "Authorization": f"Bearer {token}"}
        self.assertEqual(self.client.get(ME, headers=headers).status_code, 200)
        for _ in range(2):
            self.assertEqual(self.client.post("/api/auth/logout", headers=headers).status_code, 204)
        self.assertEqual(self.client.get(ME, headers=headers).status_code, 401)

    def test_logout_revokes_distinct_cookies_on_both_supported_paths(self):
        legacy = self.token()
        headers = {"Origin": "http://testserver"}
        self.client.post("/api/auth/session", data=USER, headers=headers).raise_for_status()
        current = self.client.cookies.get(SESSION_COOKIE)
        self.client.cookies.set(SESSION_COOKIE, legacy, domain="testserver.local", path="/api/auth")
        self.assertEqual(self.client.post("/api/auth/logout", headers=headers).status_code, 204)
        for token in (legacy, current):
            self.assertEqual(self.client.get(ME, headers={"Authorization": f"Bearer {token}"}).status_code, 401)

    def test_standalone_routes_and_google_unavailable(self):
        for path, heading in (("/login", "Sign in"), ("/signup", "Create account")):
            page = self.client.get(path)
            self.assertEqual(page.status_code, 200)
            self.assertIn(f">{heading}</h1>", page.text)
            self.assertIn('role="alert"', page.text)
        with patch.object(settings, "GOOGLE_CLIENT_ID", None):
            result = self.client.post("/api/auth/google", json={"credential": "test"},
                                      headers={"Origin": "http://testserver"})
            self.assertEqual(result.status_code, 503)


class GoogleAuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.public_key = cls.key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo,
        ).decode()

    def setUp(self):
        self.enterContext(patch.object(settings, "EMAIL_BACKEND", "console"))
        self.outbox = self.enterContext(redirect_stdout(io.StringIO()))
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.session = sessionmaker(bind=engine)

        def test_db():
            with self.session() as db:
                yield db

        app.dependency_overrides[get_db] = test_db
        limiter = MemoryRateLimiter(900)
        app.dependency_overrides[get_auth_limiter] = lambda: limiter
        self.addCleanup(app.dependency_overrides.clear)
        self.client = TestClient(app, headers={"Origin": "http://testserver"})
        self.enterContext(patch.object(settings, "GOOGLE_CLIENT_ID", "test-web-client"))
        # Only key retrieval is stubbed. google-auth checks the actual signature and claims.
        self.enterContext(patch("google.oauth2.id_token._fetch_certs", return_value={"test": self.public_key}))

    def credential(self, **changes):
        now = int(time.time())
        claims = {"sub": "google-user", "email": USER["email"], "email_verified": True,
                  "aud": "test-web-client", "iss": "https://accounts.google.com",
                  "iat": now - 10, "exp": now + 300, **changes}
        return jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": "test"})

    def google(self, credential, **extra):
        return self.client.post("/api/auth/google", json={"credential": credential, **extra})

    def test_google_creates_one_account_and_recognizes_sub_after_email_change(self):
        first = self.google(self.credential())
        self.assertEqual(first.status_code, 200)
        self.assertEqual(self.client.get(ME).json(), first.json())
        self.assertEqual(self.google(self.credential()).json(), first.json())
        self.assertEqual(self.google(self.credential(email="other@example.org")).json(), first.json())
        with self.session() as db:
            user = db.query(models.User).one()
            self.assertIsNone(user.hashed_password)
            self.assertLessEqual(len(user.username), 25)
        wrong = self.client.post(LOGIN, data={"username": first.json()["username"], "password": "password"})
        self.assertEqual(wrong.status_code, 401)

    def test_google_takes_over_pending_signup_and_discards_all_credentials(self):
        user = self.client.post(REGISTER, json=USER).json()
        self.client.post("/api/auth/forgot-password", json={"email": USER["email"]})
        signed_in = self.google(self.credential(hd="example.com"))
        self.assertEqual(signed_in.status_code, 200)
        self.assertEqual(signed_in.json()["id"], user["id"])
        self.assertEqual(self.client.post(LOGIN, data=USER).status_code, 401)
        for route in ("verify-email", "reset-password"):
            token = email_token(self.outbox, route)
            self.assertEqual(self.client.post("/api/auth/" + route, json={"token": token, "password": USER["password"]}).status_code, 400)
        with self.session() as db:
            account = db.get(models.User, user["id"])
            self.assertIsNone(account.hashed_password)
            self.assertTrue(account.email_verified)

    def test_external_google_address_recovers_pending_account_through_mailbox(self):
        self.client.post(REGISTER, json=USER).raise_for_status()
        token = self.credential()  # external address, no Google Workspace domain
        self.assertEqual(self.google(token).status_code, 409)
        self.client.post("/api/auth/forgot-password", json={"email": USER["email"]}).raise_for_status()
        body = {"token": email_token(self.outbox, "reset-password"), "password": "mailbox-owner-pass"}
        self.client.post("/api/auth/reset-password", json=body).raise_for_status()
        self.assertEqual(self.google(token).json()["detail"]["code"], "password_required")
        self.assertEqual(self.google(token, password=USER["password"]).status_code, 401)
        self.assertEqual(self.google(token, password=body["password"]).status_code, 200)
        self.assertEqual(self.client.post("/api/auth/verify-email", json={
            "token": email_token(self.outbox, "verify-email"), "password": USER["password"]}).status_code, 400)

    def test_google_only_account_receives_no_password_reset(self):
        self.google(self.credential()).raise_for_status()
        result = self.client.post("/api/auth/forgot-password", json={"email": USER["email"]})
        unknown = self.client.post("/api/auth/forgot-password", json={"email": "unknown@example.org"})
        self.assertEqual(result.status_code, 202)
        self.assertEqual(result.content, unknown.content)
        self.assertEqual(self.outbox.getvalue(), "")

    def test_link_requires_password_and_preserves_chats(self):
        user = self.client.post(REGISTER, json=USER).json()
        self.client.post("/api/auth/verify-email", json={"token": email_token(self.outbox, "verify-email"),
                         "password": USER["password"]}).raise_for_status()
        with self.session.begin() as db:
            db.add(models.Chat(user_id=user["id"], title="Earlier trip"))
        credential = self.credential()
        result = self.google(credential)
        self.assertEqual(result.status_code, 409)
        self.assertEqual(result.json()["detail"]["code"], "password_required")
        self.assertEqual(self.google(credential, password="incorrect").status_code, 401)
        self.assertEqual(self.google(self.credential(aud="other"), password=USER["password"]).status_code, 401)
        with self.session() as db:
            self.assertIsNone(db.query(models.User).one().google_sub)
        self.assertEqual(self.google(credential, password=USER["password"]).json(), user)
        self.assertEqual(self.google(credential).json(), user)
        self.assertEqual(self.google(self.credential(sub="different"), password=USER["password"]).status_code, 409)
        self.assertEqual(self.client.post(LOGIN, data={"username": USER["username"], "password": USER["password"]}).status_code, 200)
        with self.session() as db:
            self.assertEqual(db.query(models.User).one().chats[0].title, "Earlier trip")

    def test_simultaneous_google_signins_converge(self):
        from services.google_signin import GoogleIdentity, resolve_google_user

        with TemporaryDirectory() as directory:
            engine = create_engine("sqlite:///" + str(Path(directory) / "accounts.db"))
            sessions = sessionmaker(bind=engine)
            try:
                Base.metadata.create_all(engine)
                start = Barrier(4)
                identity = GoogleIdentity("same-subject", "parallel@example.org")

                def sign_in(_):
                    with sessions() as db:
                        start.wait(timeout=5)
                        return resolve_google_user(db, identity, None).id

                with ThreadPoolExecutor(max_workers=4) as workers:
                    self.assertEqual(len(set(workers.map(sign_in, range(4)))), 1)
                with sessions() as db:
                    self.assertEqual(db.query(models.User).count(), 1)
            finally:
                engine.dispose()

    def test_invalid_google_credentials_and_origins(self):
        for changes in ({"iss": "wrong"}, {"exp": int(time.time()) - 1}, {"aud": "wrong"},
                        {"email_verified": False}, {"email": "invalid"}, {"sub": ""}):
            with self.subTest(changes=changes):
                self.assertEqual(self.google(self.credential(**changes)).status_code, 401)
        other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        with patch.object(self, "key", other_key):
            self.assertEqual(self.google(self.credential()).status_code, 401)
        denied = self.client.post("/api/auth/google", json={"credential": self.credential()},
                                  headers={"Origin": "https://other.example"})
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(self.client.get(ME).status_code, 401)
        with self.session() as db:
            self.assertEqual(db.query(models.User).count(), 0)


class RateLimiterTests(unittest.TestCase):
    def test_concurrent_attempts_and_rolling_expiry(self):
        now = 0
        limiter = MemoryRateLimiter(15, clock=lambda: now)
        key = ("login-ip", "192.0.2.1")
        with ThreadPoolExecutor(max_workers=8) as workers:
            delays = list(workers.map(lambda _: limiter.consume(key, 2), range(8)))
        self.assertEqual(sorted(delays), [0, 0] + [15] * 6)
        now = 14.9
        self.assertEqual(limiter.consume(key, 2), 1)
        now = 15
        self.assertEqual(limiter.consume(key, 2), 0)
        now = 18
        self.assertEqual(limiter.consume(key, 2), 0)
        now = 30
        self.assertEqual(limiter.consume(key, 2), 0)
        self.assertEqual(limiter.consume(key, 2), 3)


if __name__ == "__main__":
    unittest.main()
