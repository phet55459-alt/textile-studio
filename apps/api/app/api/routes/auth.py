"""Authentication, registration, refresh, logout, and /me routes."""

import re
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies.auth import (
    ACCESS_COOKIE_NAME,
    CSRF_COOKIE_NAME,
    REFRESH_COOKIE_NAME,
    AuthContext,
    get_current_auth_context,
    verify_csrf_protection,
)
from app.core.config import Settings, get_settings
from app.core.enums import AuditAction, AuditActorType, AuditOutcome, MembershipStatus, OrgRole
from app.core.errors import AppError, ForbiddenError, UnauthorizedError
from app.core.rate_limit import enforce_email_rate_limit, rate_limit
from app.core.security import hash_token, verify_token_hash
from app.db.seed import seed_role_catalog
from app.db.session import get_db
from app.models.identity import AuthSession, Organization, OrganizationMembership, User
from app.schemas.auth import (
    AuthActionResponse,
    AuthPublicConfigResponse,
    CurrentUserResponse,
    LoginRequest,
    RegisterRequest,
    RegisterResponse,
    ResendConfirmationRequest,
    ResendConfirmationResponse,
)
from app.schemas.identity import UserRead
from app.services.audit import record_audit_event
from app.services.auth.provider import get_auth_provider
from app.services.auth.session_service import (
    create_auth_session,
    pick_active_organization_id,
    resolve_active_memberships,
    revoke_session,
    rotate_auth_session,
    sync_authenticated_user,
)

router = APIRouter(tags=["auth"])


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    if len(base) < 2:
        base = "workspace"
    return f"{base[:90]}-{uuid.uuid4().hex[:6]}"


def _set_auth_cookies(
    response: Response,
    *,
    raw_access: str,
    raw_refresh: str,
    raw_csrf: str,
    settings: Settings,
) -> None:
    access_max_age = settings.session_access_ttl_minutes * 60
    refresh_max_age = settings.session_refresh_ttl_days * 86400
    response.set_cookie(
        key=ACCESS_COOKIE_NAME,
        value=raw_access,
        max_age=access_max_age,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        path="/",
    )
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=raw_refresh,
        max_age=refresh_max_age,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        path="/",
    )
    # Readable by the browser UI solely to echo back in X-CSRF-Token header.
    response.set_cookie(
        key=CSRF_COOKIE_NAME,
        value=raw_csrf,
        max_age=refresh_max_age,
        httponly=False,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        path="/",
    )


def _clear_auth_cookies(response: Response, settings: Settings) -> None:
    for name, httponly in (
        (ACCESS_COOKIE_NAME, True),
        (REFRESH_COOKIE_NAME, True),
        (CSRF_COOKIE_NAME, False),
    ):
        response.delete_cookie(
            key=name,
            path="/",
            secure=settings.cookie_secure,
            samesite=settings.cookie_samesite,
            httponly=httponly,
        )


def build_current_user_response(
    *,
    user: User,
    active_organization_id: uuid.UUID | None,
    db: Session,
    settings: Settings,
) -> CurrentUserResponse:
    memberships = resolve_active_memberships(db, user.id)
    resolved_org_id = pick_active_organization_id(memberships, active_organization_id)
    active_membership = next((m for m in memberships if m.organization_id == resolved_org_id), None)
    return CurrentUserResponse(
        user=UserRead.model_validate(user),
        active_organization_id=resolved_org_id,
        active_organization=active_membership,
        memberships=memberships,
        allow_self_registration=settings.allow_self_registration,
    )


@router.get("/auth/config", response_model=AuthPublicConfigResponse)
def get_auth_public_config(
    settings: Annotated[Settings, Depends(get_settings)],
) -> AuthPublicConfigResponse:
    """Return non-sensitive auth configuration flags for login/register UI."""
    return AuthPublicConfigResponse(
        auth_provider=settings.auth_provider,
        allow_self_registration=settings.allow_self_registration,
    )


def _record_auth_security_event(
    db: Session,
    *,
    email: str,
    event_name: str,
    outcome: AuditOutcome,
    user: User | None = None,
    active_organization_id: uuid.UUID | None = None,
    auth_provider: str | None = None,
    client_ip: str | None = None,
    session_id: uuid.UUID | None = None,
    reason: str | None = None,
) -> None:
    """Record secret-free auth lifecycle security events inside relevant active orgs."""
    target_user = user
    if target_user is None:
        target_user = db.scalar(select(User).where(User.email == email.lower()))
    if target_user is None:
        return
    org_id = active_organization_id
    if org_id is None:
        memberships = resolve_active_memberships(db, target_user.id)
        org_id = pick_active_organization_id(memberships)
        if org_id is None and memberships:
            org_id = memberships[0].organization_id
    if org_id is None:
        return
    meta: dict[str, str | None] = {
        "event": event_name,
        "auth_provider": auth_provider,
        "client_ip": client_ip,
    }
    if reason is not None:
        meta["reason"] = reason
    record_audit_event(
        db,
        organization_id=org_id,
        actor_user_id=target_user.id,
        actor_type=AuditActorType.USER,
        action=AuditAction.SECURITY_EVENT,
        outcome=outcome,
        entity_type="auth_session",
        entity_id=session_id,
        metadata=meta,
    )


@router.post(
    "/auth/login",
    response_model=AuthActionResponse,
    dependencies=[Depends(rate_limit("auth:login"))],
)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AuthActionResponse:
    """Authenticate credentials via the configured provider and issue HTTP-only cookies."""
    enforce_email_rate_limit(
        "auth:login",
        email=payload.email,
        limit=settings.auth_rate_limit_requests,
        window_seconds=settings.auth_rate_limit_window_seconds,
    )
    client_ip = request.client.host if request.client else None
    provider = get_auth_provider(settings=settings, session=db)
    try:
        identity = provider.authenticate(email=payload.email, password=payload.password)
        user = sync_authenticated_user(db, identity)
    except AppError as exc:
        failure_reason = (
            "email_not_confirmed"
            if exc.code == "EMAIL_NOT_CONFIRMED"
            else "invalid_credentials"
            if exc.code == "INVALID_CREDENTIALS"
            else exc.code.lower()
        )
        _record_auth_security_event(
            db,
            email=payload.email,
            event_name="login_failed",
            outcome=AuditOutcome.FAILURE,
            auth_provider=settings.auth_provider,
            client_ip=client_ip,
            reason=failure_reason,
        )
        db.commit()
        raise

    memberships = resolve_active_memberships(db, user.id)
    active_org_id = pick_active_organization_id(memberships)
    auth_session, raw_access, raw_refresh, raw_csrf = create_auth_session(
        db,
        user=user,
        active_organization_id=active_org_id,
        settings=settings,
        user_agent=request.headers.get("User-Agent"),
        ip_address=client_ip,
    )
    _record_auth_security_event(
        db,
        email=user.email,
        event_name="login_succeeded",
        outcome=AuditOutcome.SUCCESS,
        user=user,
        active_organization_id=active_org_id,
        auth_provider=identity.provider.value,
        client_ip=client_ip,
        session_id=auth_session.id,
    )
    db.commit()

    _set_auth_cookies(
        response,
        raw_access=raw_access,
        raw_refresh=raw_refresh,
        raw_csrf=raw_csrf,
        settings=settings,
    )
    me = build_current_user_response(
        user=user,
        active_organization_id=auth_session.active_organization_id,
        db=db,
        settings=settings,
    )
    return AuthActionResponse(
        authenticated=True,
        session_expires_at=auth_session.access_expires_at,
        me=me,
    )


@router.post(
    "/auth/register",
    response_model=RegisterResponse,
    status_code=201,
    dependencies=[Depends(rate_limit("auth:register"))],
)
def register(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> RegisterResponse:
    """Register a new account when self-registration is enabled."""
    if not settings.allow_self_registration:
        raise ForbiddenError(
            code="REGISTRATION_DISABLED",
            message="Self-registration is disabled. Request an invitation from an admin.",
        )

    enforce_email_rate_limit(
        "auth:register",
        email=payload.email,
        limit=settings.auth_email_register_limit,
        window_seconds=settings.auth_email_register_window_seconds,
    )

    provider = get_auth_provider(settings=settings, session=db)
    reg_result = provider.register(
        email=payload.email,
        password=payload.password,
        full_name=payload.full_name,
    )
    user = sync_authenticated_user(db, reg_result.identity)

    existing_memberships = resolve_active_memberships(db, user.id)
    created_org_id: uuid.UUID | None = (
        existing_memberships[0].organization_id if existing_memberships else None
    )
    if payload.organization_name and not existing_memberships:
        roles = seed_role_catalog(db)
        org = Organization(
            name=payload.organization_name,
            slug=_slugify(payload.organization_name),
        )
        db.add(org)
        db.flush()
        db.add(
            OrganizationMembership(
                organization_id=org.id,
                user_id=user.id,
                role_id=roles[OrgRole.OWNER_ADMIN].id,
                status=MembershipStatus.ACTIVE,
            )
        )
        record_audit_event(
            db,
            organization_id=org.id,
            actor_user_id=user.id,
            action=AuditAction.SETTINGS_CHANGED,
            entity_type="organization",
            entity_id=org.id,
            metadata={"event": "workspace_created_on_signup"},
        )
        created_org_id = org.id

    if reg_result.requires_email_confirmation:
        db.commit()
        return RegisterResponse(
            authenticated=False,
            requires_email_confirmation=True,
            message="Account created. Confirm your email address before signing in.",
            me=None,
        )

    client_ip = request.client.host if request.client else None
    auth_session, raw_access, raw_refresh, raw_csrf = create_auth_session(
        db,
        user=user,
        active_organization_id=created_org_id,
        settings=settings,
        user_agent=request.headers.get("User-Agent"),
        ip_address=client_ip,
    )
    db.commit()

    _set_auth_cookies(
        response,
        raw_access=raw_access,
        raw_refresh=raw_refresh,
        raw_csrf=raw_csrf,
        settings=settings,
    )
    me = build_current_user_response(
        user=user,
        active_organization_id=auth_session.active_organization_id,
        db=db,
        settings=settings,
    )
    return RegisterResponse(
        authenticated=True,
        requires_email_confirmation=False,
        message="Account created.",
        me=me,
    )


@router.post(
    "/auth/resend-confirmation",
    response_model=ResendConfirmationResponse,
    dependencies=[Depends(rate_limit("auth:resend_confirmation"))],
)
def resend_confirmation(
    payload: ResendConfirmationRequest,
    request: Request,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> ResendConfirmationResponse:
    """Resend a signup confirmation email via the configured provider without enumerating users."""
    enforce_email_rate_limit(
        "auth:resend_confirmation",
        email=payload.email,
        limit=settings.auth_email_resend_limit,
        window_seconds=settings.auth_email_resend_window_seconds,
    )
    client_ip = request.client.host if request.client else None
    provider = get_auth_provider(settings=settings, session=db)
    try:
        provider.resend_confirmation(email=payload.email)
    except AppError as exc:
        provider_reason: str | None = None
        if isinstance(exc.details, dict):
            raw_provider_code = exc.details.get("provider_error_code")
            if isinstance(raw_provider_code, str) and raw_provider_code.strip():
                provider_reason = raw_provider_code.strip()
        _record_auth_security_event(
            db,
            email=payload.email,
            event_name="confirmation_email_resend_failed",
            outcome=AuditOutcome.FAILURE,
            auth_provider=settings.auth_provider,
            client_ip=client_ip,
            reason=provider_reason or exc.code.lower(),
        )
        db.commit()
        raise

    _record_auth_security_event(
        db,
        email=payload.email,
        event_name="confirmation_email_resent",
        outcome=AuditOutcome.SUCCESS,
        auth_provider=settings.auth_provider,
        client_ip=client_ip,
    )
    db.commit()
    return ResendConfirmationResponse(
        sent=True,
        message=(
            "If an unconfirmed account matches that email, a new confirmation link has been sent. "
            "Check your inbox and spam folder."
        ),
    )


@router.post(
    "/auth/refresh",
    response_model=AuthActionResponse,
    dependencies=[Depends(rate_limit("auth:refresh"))],
)
def refresh_session(
    request: Request,
    response: Response,
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> AuthActionResponse:
    """Rotate HTTP-only access and refresh cookies after CSRF verification."""
    raw_refresh = request.cookies.get(REFRESH_COOKIE_NAME)
    if not raw_refresh:
        raise UnauthorizedError(
            code="SESSION_EXPIRED",
            message="Your session has expired. Sign in again.",
        )

    csrf_header = request.headers.get("X-CSRF-Token")
    csrf_cookie = request.cookies.get(CSRF_COOKIE_NAME)
    existing_session = db.scalar(
        select(AuthSession).where(AuthSession.refresh_token_hash == hash_token(raw_refresh))
    )
    if existing_session is not None and (
        not csrf_header
        or not csrf_cookie
        or csrf_header != csrf_cookie
        or not verify_token_hash(csrf_header, existing_session.csrf_token_hash)
    ):
        raise ForbiddenError(code="CSRF_FAILED", message="Invalid or missing CSRF token.")

    try:
        new_session, user, raw_access, next_refresh, raw_csrf = rotate_auth_session(
            db,
            raw_refresh_token=raw_refresh,
            settings=settings,
        )
    except UnauthorizedError as exc:
        if existing_session is not None and existing_session.active_organization_id is not None:
            user_row = db.get(User, existing_session.user_id)
            if user_row is not None:
                _record_auth_security_event(
                    db,
                    email=user_row.email,
                    event_name="session_refresh_rejected",
                    outcome=AuditOutcome.DENIED
                    if exc.code == "SESSION_REVOKED"
                    else AuditOutcome.FAILURE,
                    user=user_row,
                    active_organization_id=existing_session.active_organization_id,
                    auth_provider=settings.auth_provider,
                    client_ip=request.client.host if request.client else None,
                    session_id=existing_session.id,
                )
                db.commit()
        raise
    _record_auth_security_event(
        db,
        email=user.email,
        event_name="session_refreshed",
        outcome=AuditOutcome.SUCCESS,
        user=user,
        active_organization_id=new_session.active_organization_id,
        auth_provider=user.auth_provider.value,
        client_ip=request.client.host if request.client else None,
        session_id=new_session.id,
    )
    db.commit()

    _set_auth_cookies(
        response,
        raw_access=raw_access,
        raw_refresh=next_refresh,
        raw_csrf=raw_csrf,
        settings=settings,
    )
    me = build_current_user_response(
        user=user,
        active_organization_id=new_session.active_organization_id,
        db=db,
        settings=settings,
    )
    return AuthActionResponse(
        authenticated=True,
        session_expires_at=new_session.access_expires_at,
        me=me,
    )


@router.post("/auth/logout")
def logout(
    response: Response,
    auth: Annotated[AuthContext, Depends(verify_csrf_protection)],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, str]:
    """Revoke the active server session and clear auth cookies."""
    if auth.session is not None:
        revoke_session(db, auth.session)
        _record_auth_security_event(
            db,
            email=auth.user.email,
            event_name="logout",
            outcome=AuditOutcome.SUCCESS,
            user=auth.user,
            active_organization_id=auth.active_organization_id,
            session_id=auth.session.id,
        )
        db.commit()
    _clear_auth_cookies(response, settings)
    return {"status": "logged_out"}


@router.get("/me", response_model=CurrentUserResponse)
def get_me(
    auth: Annotated[AuthContext, Depends(get_current_auth_context)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> CurrentUserResponse:
    """Return authenticated user profile, memberships, and active workspace."""
    return CurrentUserResponse(
        user=UserRead.model_validate(auth.user),
        active_organization_id=auth.active_organization_id,
        active_organization=auth.active_membership,
        memberships=auth.memberships,
        allow_self_registration=settings.allow_self_registration,
    )
