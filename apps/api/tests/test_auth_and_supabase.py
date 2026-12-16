"""Tests for auth lifecycle, Supabase provider, CSRF, rate limits, and session rotation."""

from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.enums import AuthProvider
from app.core.rate_limit import get_rate_limiter
from app.db.seed import seed_role_catalog
from app.db.session import build_engine, build_session_factory, get_db
from app.main import create_app
from app.models import AuthSession, Base, User
from app.services.auth.provider import SupabaseAuthProvider


@pytest.fixture()
def auth_client(tmp_path: Path) -> Generator[tuple[TestClient, sessionmaker[Session]], None, None]:
    get_rate_limiter().reset()
    db_file = tmp_path / "auth_test.db"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(engine)
    session_factory = build_session_factory(engine)
    with session_factory() as s:
        seed_role_catalog(s)
        s.commit()

    settings = Settings(
        app_env="test",
        auth_provider="local",
        allow_self_registration=True,
        auth_rate_limit_requests=6,
        auth_rate_limit_window_seconds=60,
        cookie_secure=False,
    )
    app = create_app(settings)

    def _override_db() -> Generator[Session, None, None]:
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: settings

    with TestClient(app) as client:
        yield client, session_factory

    engine.dispose()
    get_rate_limiter().reset()


def test_register_login_me_csrf_refresh_rotation_and_logout(
    auth_client: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, session_factory = auth_client

    # Register with workspace
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "owner@studio.test",
            "full_name": "Studio Owner",
            "password": "StrongPassword123!",
            "organization_name": "Atelier One",
        },
    )
    assert reg.status_code == 201
    reg_body = reg.json()
    assert reg_body["authenticated"] is True
    assert reg_body["me"]["user"]["email"] == "owner@studio.test"
    assert reg_body["me"]["active_organization"]["organization_name"] == "Atelier One"
    assert reg_body["me"]["active_organization"]["role_key"] == "owner_admin"
    assert "ts_access" in client.cookies
    assert "ts_refresh" in client.cookies
    csrf_token = client.cookies.get("ts_csrf")
    assert csrf_token

    # GET /me succeeds with cookie
    me_resp = client.get("/api/v1/me")
    assert me_resp.status_code == 200
    assert me_resp.json()["user"]["email"] == "owner@studio.test"

    # Cookie-authenticated mutation WITHOUT X-CSRF-Token must fail with 403
    no_csrf = client.post("/api/v1/organizations", json={"name": "Second Org"})
    assert no_csrf.status_code == 403
    assert no_csrf.json()["error"]["code"] == "CSRF_FAILED"

    # Refresh rotates tokens; replaying old refresh token revokes sessions
    old_refresh = client.cookies.get("ts_refresh")
    assert old_refresh is not None
    refresh_resp = client.post(
        "/api/v1/auth/refresh",
        headers={"X-CSRF-Token": csrf_token},
    )
    assert refresh_resp.status_code == 200
    new_csrf = client.cookies.get("ts_csrf")
    new_refresh = client.cookies.get("ts_refresh")
    assert new_csrf and new_csrf != csrf_token
    assert new_refresh and new_refresh != old_refresh

    # Replay old refresh token in a clean client -> must fail and revoke active sessions
    replay_client = TestClient(client.app)
    replay_client.cookies.set("ts_refresh", old_refresh)
    replay_client.cookies.set("ts_csrf", csrf_token)
    replay_resp = replay_client.post(
        "/api/v1/auth/refresh",
        headers={"X-CSRF-Token": csrf_token},
    )
    assert replay_resp.status_code == 401
    assert replay_resp.json()["error"]["code"] == "SESSION_REVOKED"

    # Original session was revoked by replay detection
    assert client.get("/api/v1/me").status_code == 401

    # Fresh login succeeds
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": "owner@studio.test", "password": "StrongPassword123!"},
    )
    assert login_resp.status_code == 200
    fresh_csrf = client.cookies.get("ts_csrf")
    assert fresh_csrf

    # Logout revokes active session
    logout_resp = client.post(
        "/api/v1/auth/logout",
        headers={"X-CSRF-Token": fresh_csrf},
    )
    assert logout_resp.status_code == 200
    assert client.get("/api/v1/me").status_code == 401

    # Verify DB session is marked revoked
    with session_factory() as s:
        sessions = s.scalars(select(AuthSession)).all()
        assert len(sessions) >= 3
        assert all(sess.revoked_at is not None for sess in sessions)


def test_expired_session_and_invalid_login_errors_and_rate_limit(
    auth_client: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, session_factory = auth_client

    # Register without organization -> tests no-workspace state
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "solo@studio.test",
            "full_name": "Solo User",
            "password": "StrongPassword123!",
        },
    )
    assert reg.status_code == 201
    assert reg.json()["me"]["memberships"] == []
    assert reg.json()["me"]["active_organization_id"] is None

    # Expire session in DB -> /me must reject with 401 SESSION_EXPIRED
    with session_factory() as s:
        sess = s.scalar(select(AuthSession).where(AuthSession.revoked_at.is_(None)))
        assert sess is not None
        sess.access_expires_at = datetime.now(UTC) - timedelta(minutes=5)
        s.commit()

    expired = client.get("/api/v1/me")
    assert expired.status_code == 401
    assert expired.json()["error"]["code"] == "SESSION_EXPIRED"

    # Unknown email vs wrong password return identical generic error
    r1 = client.post(
        "/api/v1/auth/login",
        json={"email": "missing@studio.test", "password": "wrong"},
    )
    r2 = client.post(
        "/api/v1/auth/login",
        json={"email": "solo@studio.test", "password": "wrong"},
    )
    assert r1.status_code == 401
    assert r2.status_code == 401
    assert r1.json()["error"]["message"] == r2.json()["error"]["message"]

    # Exceed auth rate limit (limit=6 in fixture; 2 already spent -> 5 more triggers 429)
    statuses = [
        client.post(
            "/api/v1/auth/login",
            json={"email": "solo@studio.test", "password": "wrong"},
        ).status_code
        for _ in range(5)
    ]
    assert 429 in statuses


def test_supabase_auth_provider_and_bearer_jwt(tmp_path: Path) -> None:
    jwt_secret = "super-secret-supabase-jwt-signing-key-32bytes"
    supa_user_id = "11111111-2222-3333-4444-555555555555"

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/auth/v1/token":
            return httpx.Response(
                200,
                json={
                    "access_token": "supa-access",
                    "user": {
                        "id": supa_user_id,
                        "email": "supa@textile.test",
                        "email_confirmed_at": "2026-11-27T00:00:00Z",
                        "user_metadata": {"full_name": "Supabase Designer"},
                    },
                },
            )
        if request.url.path == "/auth/v1/signup":
            return httpx.Response(
                200,
                json={
                    "id": supa_user_id,
                    "email": "new@textile.test",
                    "user_metadata": {"full_name": "New User"},
                },
            )
        return httpx.Response(404, json={"error": "not_found"})

    mock_client = httpx.Client(transport=httpx.MockTransport(_mock_handler))
    provider = SupabaseAuthProvider(
        supabase_url="https://demo.supabase.co",
        anon_key="anon-key",
        jwt_secret=jwt_secret,
        http_client=mock_client,
    )

    identity = provider.authenticate(email="supa@textile.test", password="Password123!")
    assert identity.provider == AuthProvider.SUPABASE
    assert identity.external_subject == supa_user_id
    assert identity.full_name == "Supabase Designer"

    reg = provider.register(email="new@textile.test", password="Password123!", full_name="New User")
    assert reg.requires_email_confirmation is True

    # Verify HS256 JWT token validation + FastAPI Bearer auth flow
    now = datetime.now(UTC)
    token = jwt.encode(
        {
            "sub": supa_user_id,
            "email": "supa@textile.test",
            "aud": "authenticated",
            "exp": now + timedelta(minutes=15),
            "user_metadata": {"full_name": "Supabase Designer"},
        },
        jwt_secret,
        algorithm="HS256",
    )
    verified = provider.verify_access_token(token)
    assert verified.external_subject == supa_user_id

    # End-to-end /api/v1/me with Bearer token on FastAPI
    db_file = tmp_path / "supa_bearer.db"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(engine)
    session_factory = build_session_factory(engine)
    settings = Settings(
        app_env="test",
        auth_provider="supabase",
        supabase_url="https://demo.supabase.co",
        supabase_anon_key="anon-key",  # type: ignore[arg-type]
        supabase_jwt_secret=jwt_secret,  # type: ignore[arg-type]
    )
    app = create_app(settings)

    def _override_db() -> Generator[Session, None, None]:
        with session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: settings

    with TestClient(app) as client:
        me_resp = client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})
        assert me_resp.status_code == 200
        assert me_resp.json()["user"]["email"] == "supa@textile.test"

        bad_resp = client.get("/api/v1/me", headers={"Authorization": "Bearer invalid.jwt.token"})
        assert bad_resp.status_code == 401

    with session_factory() as s:
        synced_user = s.scalar(select(User).where(User.external_subject == supa_user_id))
        assert synced_user is not None
        assert synced_user.auth_provider == AuthProvider.SUPABASE
    engine.dispose()


def test_supabase_auth_provider_maps_signup_and_login_errors() -> None:
    from app.core.errors import (
        BadRequestError,
        ConflictError,
        RateLimitError,
        UnauthorizedError,
    )

    def _provider_with_response(
        path: str, status_code: int, payload: dict[str, object]
    ) -> SupabaseAuthProvider:
        def _handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == path:
                return httpx.Response(status_code, json=payload)
            return httpx.Response(404)

        return SupabaseAuthProvider(
            supabase_url="https://demo.supabase.co",
            anon_key="anon-key",
            http_client=httpx.Client(transport=httpx.MockTransport(_handler)),
        )

    weak_provider = _provider_with_response(
        "/auth/v1/signup",
        422,
        {
            "error_code": "weak_password",
            "msg": "Password is known to be weak and easy to guess.",
        },
    )
    with pytest.raises(BadRequestError) as weak_exc:
        weak_provider.register(email="a@example.com", password="Password123!", full_name="A")
    assert weak_exc.value.code == "WEAK_PASSWORD"
    assert "weak" in weak_exc.value.message.lower()

    invalid_email_provider = _provider_with_response(
        "/auth/v1/signup",
        400,
        {
            "error_code": "email_address_invalid",
            "msg": "Email address is invalid.",
        },
    )
    with pytest.raises(BadRequestError) as email_exc:
        invalid_email_provider.register(
            email="bad@example.com", password="StrongPassword123!", full_name="A"
        )
    assert email_exc.value.code == "REGISTRATION_INVALID"
    assert email_exc.value.message == "Email address is invalid."

    exists_provider = _provider_with_response(
        "/auth/v1/signup",
        422,
        {"error_code": "user_already_exists", "msg": "User already registered"},
    )
    with pytest.raises(ConflictError) as exists_exc:
        exists_provider.register(
            email="dup@example.com", password="StrongPassword123!", full_name="A"
        )
    assert exists_exc.value.code == "ACCOUNT_EXISTS"

    rate_provider = _provider_with_response(
        "/auth/v1/signup",
        429,
        {"error_code": "over_email_send_rate_limit", "msg": "Email rate limit exceeded"},
    )
    with pytest.raises(RateLimitError) as rate_exc:
        rate_provider.register(
            email="rate@example.com", password="StrongPassword123!", full_name="A"
        )
    assert rate_exc.value.status_code == 429
    assert rate_exc.value.code == "AUTH_PROVIDER_RATE_LIMITED"
    assert rate_exc.value.headers == {"Retry-After": "60"}
    assert "temporary sending limit" in rate_exc.value.message.lower()
    assert rate_exc.value.message.lower() != "email rate limit exceeded"

    unconfirmed_provider = _provider_with_response(
        "/auth/v1/token",
        400,
        {"error_code": "email_not_confirmed", "msg": "Email not confirmed"},
    )
    with pytest.raises(UnauthorizedError) as unconf_exc:
        unconfirmed_provider.authenticate(email="user@example.com", password="StrongPassword123!")
    assert unconf_exc.value.code == "EMAIL_NOT_CONFIRMED"


def test_email_confirmation_redirect_resend_audit_reason_and_no_duplicate_workspace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.models import AuditEvent, Organization, OrganizationMembership
    from app.services.auth.provider import (
        AuthenticatedIdentity,
        RegistrationResult,
    )

    captured_requests: list[tuple[str, str, dict[str, object]]] = []

    def _mock_handler(request: httpx.Request) -> httpx.Response:
        import json as _json

        captured_requests.append(
            (
                request.url.path,
                str(request.url.params.get("redirect_to") or ""),
                _json.loads(request.content.decode("utf-8")) if request.content else {},
            )
        )
        if request.url.path == "/auth/v1/signup":
            return httpx.Response(
                200,
                json={"id": "supa-u-1", "email": "new@studio.test", "email_confirmed_at": None},
            )
        if request.url.path == "/auth/v1/resend":
            body = _json.loads(request.content.decode("utf-8"))
            if body.get("email") == "ratelimit@studio.test":
                return httpx.Response(
                    429,
                    headers={"Retry-After": "90"},
                    json={
                        "error_code": "over_email_send_rate_limit",
                        "msg": "Email rate limit exceeded",
                    },
                )
            if body.get("email") == "rejected@studio.test":
                return httpx.Response(
                    400,
                    json={"error_code": "email_address_invalid", "msg": "Email address invalid"},
                )
            if body.get("email") == "disabled@studio.test":
                return httpx.Response(
                    403,
                    json={"error_code": "email_provider_disabled"},
                )
            if body.get("email") == "unknown@studio.test":
                return httpx.Response(400, json={"error_code": "validation_failed"})
            return httpx.Response(200, json={})
        return httpx.Response(404)

    provider = SupabaseAuthProvider(
        supabase_url="https://demo.supabase.co",
        anon_key="anon-key",
        email_redirect_url="https://textile-studio.ai.studio/login",
        http_client=httpx.Client(transport=httpx.MockTransport(_mock_handler)),
    )

    # 1. Signup and resend include redirect_to query parameter
    reg_res = provider.register(
        email="new@studio.test", password="StrongPassword123!", full_name="New User"
    )
    assert reg_res.requires_email_confirmation is True
    provider.resend_confirmation(email="new@studio.test")
    # Non-existent / already-confirmed errors are swallowed for non-enumeration
    provider.resend_confirmation(email="unknown@studio.test")
    assert captured_requests[0][0] == "/auth/v1/signup"
    assert captured_requests[0][1] == "https://textile-studio.ai.studio/login"
    assert captured_requests[1][0] == "/auth/v1/resend"
    assert captured_requests[1][1] == "https://textile-studio.ai.studio/login"
    assert captured_requests[1][2] == {"type": "signup", "email": "new@studio.test"}

    # 2. FastAPI end-to-end: duplicate signup guard, EMAIL_NOT_CONFIRMED audit reason, resend API
    from app.core.errors import UnauthorizedError

    class _FakeUnconfirmedProvider:
        def register(self, *, email: str, password: str, full_name: str) -> RegistrationResult:
            _ = password
            return RegistrationResult(
                identity=AuthenticatedIdentity(
                    provider=AuthProvider.SUPABASE,
                    email=email.strip().lower(),
                    full_name=full_name.strip(),
                    external_subject="supa-unconf-1",
                    email_verified=False,
                ),
                requires_email_confirmation=True,
            )

        def authenticate(self, *, email: str, password: str) -> AuthenticatedIdentity:
            _ = (email, password)
            raise UnauthorizedError(
                code="EMAIL_NOT_CONFIRMED",
                message="Confirm your email address before signing in.",
            )

        def resend_confirmation(self, *, email: str) -> None:
            provider.resend_confirmation(email=email)

        def verify_access_token(self, token: str) -> AuthenticatedIdentity:
            _ = token
            raise UnauthorizedError(code="INVALID_TOKEN", message="Invalid")

    get_rate_limiter().reset()
    db_file = tmp_path / "confirm_flow.db"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(engine)
    sf = build_session_factory(engine)
    with sf() as s:
        seed_role_catalog(s)
        s.commit()

    settings = Settings(
        app_env="test",
        auth_provider="supabase",
        allow_self_registration=True,
        auth_email_redirect_url="https://textile-studio.ai.studio/login",
        auth_rate_limit_requests=10,
        auth_rate_limit_window_seconds=60,
        cookie_secure=False,
    )
    monkeypatch.setattr(
        "app.api.routes.auth.get_auth_provider",
        lambda **kwargs: _FakeUnconfirmedProvider(),
    )
    app = create_app(settings)

    def _override_db() -> Generator[Session, None, None]:
        with sf() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: settings

    try:
        with TestClient(app) as client:
            # First signup creates 1 workspace
            r1 = client.post(
                "/api/v1/auth/register",
                json={
                    "email": "repeat@studio.test",
                    "full_name": "Repeat User",
                    "password": "StrongPassword123!",
                    "organization_name": "Alpha Mills",
                },
            )
            assert r1.status_code == 201
            assert r1.json()["requires_email_confirmation"] is True

            # Second signup before confirming MUST NOT create a duplicate workspace
            r2 = client.post(
                "/api/v1/auth/register",
                json={
                    "email": "repeat@studio.test",
                    "full_name": "Repeat User",
                    "password": "StrongPassword123!",
                    "organization_name": "Alpha Mills",
                },
            )
            assert r2.status_code == 201
            assert r2.json()["requires_email_confirmation"] is True

            with sf() as s:
                orgs = s.scalars(select(Organization)).all()
                mems = s.scalars(select(OrganizationMembership)).all()
                assert len(orgs) == 1
                assert len(mems) == 1

            # Login failure records reason='email_not_confirmed'
            login_res = client.post(
                "/api/v1/auth/login",
                json={"email": "repeat@studio.test", "password": "StrongPassword123!"},
            )
            assert login_res.status_code == 401
            assert login_res.json()["error"]["code"] == "EMAIL_NOT_CONFIRMED"

            with sf() as s:
                ev = s.scalar(
                    select(AuditEvent)
                    .where(AuditEvent.action == "security_event")
                    .order_by(AuditEvent.created_at.desc())
                )
                assert ev is not None
                assert ev.metadata_json.get("event") == "login_failed"
                assert ev.metadata_json.get("reason") == "email_not_confirmed"

            # Resend succeeds (generic non-enumerating 200)
            resend_ok = client.post(
                "/api/v1/auth/resend-confirmation",
                json={"email": "repeat@studio.test"},
            )
            assert resend_ok.status_code == 200
            assert resend_ok.json()["sent"] is True
            assert "spam" in resend_ok.json()["message"].lower()

            # Resend on unknown email still returns 200 non-enumerating response
            resend_unknown = client.post(
                "/api/v1/auth/resend-confirmation",
                json={"email": "unknown@studio.test"},
            )
            assert resend_unknown.status_code == 200
            assert resend_unknown.json()["sent"] is True

            # Supabase email_address_invalid MUST return honest 400 EMAIL_DELIVERY_REJECTED
            resend_invalid = client.post(
                "/api/v1/auth/resend-confirmation",
                json={"email": "rejected@studio.test"},
            )
            assert resend_invalid.status_code == 400
            assert resend_invalid.json()["error"]["code"] == "EMAIL_DELIVERY_REJECTED"
            assert "no email was sent" in resend_invalid.json()["error"]["message"].lower()

            # Supabase email_provider_disabled MUST return 403 EMAIL_CONFIRMATION_UNAVAILABLE
            resend_disabled = client.post(
                "/api/v1/auth/resend-confirmation",
                json={"email": "disabled@studio.test"},
            )
            assert resend_disabled.status_code == 403
            assert resend_disabled.json()["error"]["code"] == "EMAIL_CONFIRMATION_UNAVAILABLE"

            # Supabase 429 rate limit surfaces as HTTP 429 AUTH_PROVIDER_RATE_LIMITED + Retry-After
            resend_rl = client.post(
                "/api/v1/auth/resend-confirmation",
                json={"email": "ratelimit@studio.test"},
            )
            assert resend_rl.status_code == 429
            assert resend_rl.json()["error"]["code"] == "AUTH_PROVIDER_RATE_LIMITED"
            assert resend_rl.headers.get("Retry-After") == "90"
    finally:
        engine.dispose()
        get_rate_limiter().reset()


def test_per_email_rate_limits_protect_across_rotating_ips_and_duplicate_local_signup(
    tmp_path: Path,
) -> None:
    """Per-email limits block repeated register/resend/login bursts even from different IPs."""
    get_rate_limiter().reset()
    db_file = tmp_path / "per_email_rl.db"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(engine)
    sf = build_session_factory(engine)
    with sf() as s:
        seed_role_catalog(s)
        s.commit()

    settings = Settings(
        app_env="test",
        auth_provider="local",
        allow_self_registration=True,
        auth_rate_limit_requests=20,
        auth_rate_limit_window_seconds=60,
        auth_email_register_limit=2,
        auth_email_register_window_seconds=300,
        auth_email_resend_limit=2,
        auth_email_resend_window_seconds=120,
        cookie_secure=False,
    )
    app = create_app(settings)

    def _override_db() -> Generator[Session, None, None]:
        with sf() as s:
            yield s

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_settings] = lambda: settings

    try:
        with TestClient(app) as client:
            # 1. New local signup succeeds; duplicate email returns 409; 3rd from new IP hits 429
            r1 = client.post(
                "/api/v1/auth/register",
                json={
                    "email": "dup-check@studio.test",
                    "full_name": "Dup Check",
                    "password": "StrongPassword123!",
                },
                headers={"X-Forwarded-For": "203.0.113.1"},
            )
            assert r1.status_code == 201
            r2 = client.post(
                "/api/v1/auth/register",
                json={
                    "email": "dup-check@studio.test",
                    "full_name": "Dup Check",
                    "password": "StrongPassword123!",
                },
                headers={"X-Forwarded-For": "203.0.113.2"},
            )
            assert r2.status_code == 409
            assert r2.json()["error"]["code"] == "ACCOUNT_EXISTS"

            r3 = client.post(
                "/api/v1/auth/register",
                json={
                    "email": "dup-check@studio.test",
                    "full_name": "Dup Check",
                    "password": "StrongPassword123!",
                },
                headers={"X-Forwarded-For": "203.0.113.3"},
            )
            assert r3.status_code == 429
            assert r3.headers.get("Retry-After") is not None

            # 2. Password hash is stored as salted scrypt (never plaintext)
            with sf() as s:
                user_row = s.scalar(select(User).where(User.email == "dup-check@studio.test"))
                assert user_row is not None
                assert user_row.password_hash is not None
                assert user_row.password_hash.startswith("scrypt$")
                assert "StrongPassword123!" not in user_row.password_hash

            # 3. Per-email resend limit blocks 3rd attempt even across rotating IPs
            assert (
                client.post(
                    "/api/v1/auth/resend-confirmation",
                    json={"email": "dup-check@studio.test"},
                    headers={"X-Forwarded-For": "203.0.113.10"},
                ).status_code
                == 200
            )
            assert (
                client.post(
                    "/api/v1/auth/resend-confirmation",
                    json={"email": "dup-check@studio.test"},
                    headers={"X-Forwarded-For": "203.0.113.11"},
                ).status_code
                == 200
            )
            resend_blocked = client.post(
                "/api/v1/auth/resend-confirmation",
                json={"email": "dup-check@studio.test"},
                headers={"X-Forwarded-For": "203.0.113.12"},
            )
            assert resend_blocked.status_code == 429
            assert resend_blocked.headers.get("Retry-After") is not None
    finally:
        engine.dispose()
        get_rate_limiter().reset()
