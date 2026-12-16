"""Identity provider abstraction supporting Supabase Auth and local test auth."""

import logging
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
import jwt
from jwt import PyJWKClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.enums import AuthProvider
from app.core.errors import (
    BadRequestError,
    ConflictError,
    ForbiddenError,
    RateLimitError,
    ServiceUnavailableError,
    UnauthorizedError,
)
from app.core.security import hash_password, verify_password
from app.models.identity import User

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AuthenticatedIdentity:
    """Verified identity returned by an authentication provider."""

    provider: AuthProvider
    email: str
    full_name: str
    external_subject: str | None = None
    email_verified: bool = True


@dataclass(frozen=True)
class RegistrationResult:
    """Outcome of user registration with an identity provider."""

    identity: AuthenticatedIdentity
    requires_email_confirmation: bool = False


class AuthProviderProtocol(Protocol):
    """Contract implemented by SupabaseAuthProvider and LocalAuthProvider."""

    def authenticate(self, *, email: str, password: str) -> AuthenticatedIdentity:
        """Verify email + password credentials or raise UnauthorizedError."""

    def register(self, *, email: str, password: str, full_name: str) -> RegistrationResult:
        """Create a new user identity or raise ConflictError / BadRequestError."""

    def resend_confirmation(self, *, email: str) -> None:
        """Request a new signup confirmation email without leaking account existence."""

    def verify_access_token(self, token: str) -> AuthenticatedIdentity:
        """Verify an external JWT bearer token if supported."""


class SupabaseAuthProvider:
    """Supabase Auth REST + JWT verification adapter."""

    def __init__(
        self,
        *,
        supabase_url: str,
        anon_key: str,
        jwt_secret: str | None = None,
        jwt_audience: str = "authenticated",
        email_redirect_url: str | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._supabase_url = supabase_url.rstrip("/")
        self._anon_key = anon_key
        self._jwt_secret = jwt_secret
        self._jwt_audience = jwt_audience
        self._email_redirect_url = email_redirect_url
        self._http_client = http_client
        self._jwks_client = PyJWKClient(f"{self._supabase_url}/auth/v1/.well-known/jwks.json")

    def _headers(self) -> dict[str, str]:
        return {
            "apikey": self._anon_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def _post_auth(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        params: dict[str, str] | None = None,
    ) -> httpx.Response:
        url = f"{self._supabase_url}{path}"
        try:
            if self._http_client is not None:
                return self._http_client.post(
                    url,
                    json=payload,
                    params=params,
                    headers=self._headers(),
                    timeout=10.0,
                )
            with httpx.Client(timeout=10.0) as client:
                return client.post(url, json=payload, params=params, headers=self._headers())
        except httpx.HTTPError as exc:
            logger.warning("Supabase Auth HTTP failure: %s", type(exc).__name__)
            raise ServiceUnavailableError(
                code="AUTH_PROVIDER_UNAVAILABLE",
                message="Authentication service is temporarily unavailable.",
            ) from exc

    @staticmethod
    def _extract_error_info(response: httpx.Response) -> tuple[str | None, str | None]:
        """Safely extract Supabase GoTrue error_code and message without raising."""
        try:
            payload = response.json()
        except ValueError:
            return None, None
        if not isinstance(payload, dict):
            return None, None
        raw_code = payload.get("error_code") or payload.get("error")
        raw_msg = payload.get("msg") or payload.get("error_description") or payload.get("message")
        error_code = (
            str(raw_code).strip() if isinstance(raw_code, str) and raw_code.strip() else None
        )
        msg = str(raw_msg).strip()[:240] if isinstance(raw_msg, str) and raw_msg.strip() else None
        return error_code, msg

    @staticmethod
    def _parse_retry_after_seconds(response: httpx.Response, default: int = 60) -> int:
        raw = response.headers.get("Retry-After")
        if raw:
            try:
                parsed = int(float(raw.strip()))
                if parsed > 0:
                    return min(parsed, 3600)
            except ValueError:
                pass
        return default

    def authenticate(self, *, email: str, password: str) -> AuthenticatedIdentity:
        response = self._post_auth(
            "/auth/v1/token?grant_type=password",
            {"email": email, "password": password},
        )
        if response.status_code in (400, 401, 403, 422):
            error_code, _ = self._extract_error_info(response)
            logger.warning(
                "Supabase login rejected: status=%s error_code=%s",
                response.status_code,
                error_code,
            )
            if error_code == "email_not_confirmed":
                raise UnauthorizedError(
                    code="EMAIL_NOT_CONFIRMED",
                    message="Confirm your email address before signing in.",
                )
            raise UnauthorizedError(
                code="INVALID_CREDENTIALS",
                message="Invalid email or password.",
            )
        if response.status_code == 429:
            raise RateLimitError(
                code="AUTH_PROVIDER_RATE_LIMITED",
                message="Authentication service rate limit reached. Please try again shortly.",
                retry_after_seconds=self._parse_retry_after_seconds(response),
            )
        if response.status_code >= 500:
            raise ServiceUnavailableError(
                code="AUTH_PROVIDER_UNAVAILABLE",
                message="Authentication service is temporarily unavailable.",
            )

        data = response.json()
        user_obj = data.get("user") or {}
        sub = str(user_obj.get("id") or "").strip()
        resolved_email = str(user_obj.get("email") or email).strip().lower()
        metadata = user_obj.get("user_metadata") or {}
        full_name = str(metadata.get("full_name") or resolved_email.split("@")[0]).strip()
        if not sub:
            raise UnauthorizedError(
                code="INVALID_CREDENTIALS", message="Invalid email or password."
            )

        return AuthenticatedIdentity(
            provider=AuthProvider.SUPABASE,
            email=resolved_email,
            full_name=full_name,
            external_subject=sub,
            email_verified=bool(user_obj.get("email_confirmed_at")),
        )

    def register(self, *, email: str, password: str, full_name: str) -> RegistrationResult:
        params = (
            {"redirect_to": self._email_redirect_url}
            if self._email_redirect_url
            else None
        )
        response = self._post_auth(
            "/auth/v1/signup",
            {
                "email": email,
                "password": password,
                "data": {"full_name": full_name},
            },
            params=params,
        )
        if response.status_code >= 500:
            error_code, _ = self._extract_error_info(response)
            logger.warning(
                "Supabase signup server error: status=%s error_code=%s",
                response.status_code,
                error_code,
            )
            raise ServiceUnavailableError(
                code="AUTH_PROVIDER_UNAVAILABLE",
                message="Authentication service is temporarily unavailable.",
            )
        if response.status_code >= 400:
            error_code, provider_msg = self._extract_error_info(response)
            logger.warning(
                "Supabase signup rejected: status=%s error_code=%s",
                response.status_code,
                error_code,
            )
            if response.status_code == 429 or error_code in {
                "over_email_send_rate_limit",
                "over_request_rate_limit",
            }:
                raise RateLimitError(
                    code="AUTH_PROVIDER_RATE_LIMITED",
                    message=(
                        "The email verification service reached its temporary sending limit. "
                        "Please wait a few minutes before trying again. If you already registered "
                        "this email, check your Inbox/Spam folder or ask an admin to confirm "
                        "your account."
                    ),
                    retry_after_seconds=self._parse_retry_after_seconds(response),
                )
            if error_code in {"signup_disabled", "email_provider_disabled"} or (
                response.status_code == 403 and error_code != "weak_password"
            ):
                raise ForbiddenError(
                    code="REGISTRATION_DISABLED",
                    message=provider_msg or "Registration is currently disabled.",
                )
            if error_code == "weak_password":
                raise BadRequestError(
                    code="WEAK_PASSWORD",
                    message=(
                        provider_msg
                        or "Password is too weak. Choose a stronger password and try again."
                    ),
                )
            if error_code in {"user_already_exists", "email_exists"} or (
                response.status_code == 422 and error_code is None
            ):
                raise ConflictError(
                    code="ACCOUNT_EXISTS",
                    message="An account with these details could not be registered.",
                )
            raise BadRequestError(
                code="REGISTRATION_INVALID",
                message=(
                    provider_msg or "Registration details were rejected by the identity provider."
                ),
            )

        data = response.json()
        user_obj = data.get("user") or data
        sub = str(user_obj.get("id") or "").strip()
        if not sub:
            raise ServiceUnavailableError(
                code="AUTH_PROVIDER_ERROR",
                message="Authentication provider returned an incomplete registration response.",
            )
        has_session = bool(data.get("access_token") or data.get("session"))
        return RegistrationResult(
            identity=AuthenticatedIdentity(
                provider=AuthProvider.SUPABASE,
                email=email.strip().lower(),
                full_name=full_name.strip(),
                external_subject=sub,
                email_verified=bool(user_obj.get("email_confirmed_at")),
            ),
            requires_email_confirmation=not has_session,
        )

    def resend_confirmation(self, *, email: str) -> None:
        normalized_email = email.strip().lower()
        params = (
            {"redirect_to": self._email_redirect_url}
            if self._email_redirect_url
            else None
        )
        response = self._post_auth(
            "/auth/v1/resend",
            {
                "type": "signup",
                "email": normalized_email,
            },
            params=params,
        )
        if response.status_code >= 500:
            error_code, _ = self._extract_error_info(response)
            logger.warning(
                "Supabase resend server error: status=%s error_code=%s",
                response.status_code,
                error_code,
            )
            raise ServiceUnavailableError(
                code="AUTH_PROVIDER_UNAVAILABLE",
                message="Authentication service is temporarily unavailable.",
            )
        rate_limit_msg = (
            "The email provider temporarily rate-limited confirmation emails. "
            "Wait a minute, check your Inbox/Spam folder, "
            "or ask an admin to confirm your account."
        )
        if response.status_code == 429:
            raise RateLimitError(
                code="AUTH_PROVIDER_RATE_LIMITED",
                message=rate_limit_msg,
                retry_after_seconds=self._parse_retry_after_seconds(response),
            )
        if response.status_code >= 400:
            error_code, _ = self._extract_error_info(response)
            logger.warning(
                "Supabase resend non-success: status=%s error_code=%s",
                response.status_code,
                error_code,
            )
            if error_code in {"over_email_send_rate_limit", "over_request_rate_limit"}:
                raise RateLimitError(
                    code="AUTH_PROVIDER_RATE_LIMITED",
                    message=rate_limit_msg,
                    retry_after_seconds=self._parse_retry_after_seconds(response),
                )
            if error_code == "email_address_invalid":
                raise BadRequestError(
                    code="EMAIL_DELIVERY_REJECTED",
                    message=(
                        "The email provider rejected this address and no email was sent. "
                        "Double-check the email spelling or ask an admin to verify your account."
                    ),
                    details={"provider_error_code": error_code},
                )
            if error_code in {"email_provider_disabled", "signup_disabled"}:
                raise ForbiddenError(
                    code="EMAIL_CONFIRMATION_UNAVAILABLE",
                    message=(
                        "Confirmation emails are currently disabled. "
                        "Ask an admin to confirm your account."
                    ),
                )
            # Do not enumerate whether an account exists or is already confirmed.
            return

    def verify_access_token(self, token: str) -> AuthenticatedIdentity:
        try:
            header = jwt.get_unverified_header(token)
            alg = str(header.get("alg") or "")
            if alg.startswith("HS"):
                if not self._jwt_secret:
                    raise UnauthorizedError(
                        code="INVALID_TOKEN",
                        message="Your session is invalid or expired.",
                    )
                claims = jwt.decode(
                    token,
                    self._jwt_secret,
                    algorithms=["HS256", "HS384", "HS512"],
                    audience=self._jwt_audience,
                )
            else:
                signing_key = self._jwks_client.get_signing_key_from_jwt(token)
                claims = jwt.decode(
                    token,
                    signing_key.key,
                    algorithms=["ES256", "RS256"],
                    audience=self._jwt_audience,
                )
        except (jwt.PyJWTError, ValueError) as exc:
            raise UnauthorizedError(
                code="INVALID_TOKEN",
                message="Your session is invalid or expired.",
            ) from exc

        sub = str(claims.get("sub") or "").strip()
        email = str(claims.get("email") or "").strip().lower()
        metadata = claims.get("user_metadata") or {}
        full_name = str(metadata.get("full_name") or email.split("@")[0] or "User").strip()
        if not sub or not email:
            raise UnauthorizedError(
                code="INVALID_TOKEN",
                message="Your session is invalid or expired.",
            )
        return AuthenticatedIdentity(
            provider=AuthProvider.SUPABASE,
            email=email,
            full_name=full_name,
            external_subject=sub,
            email_verified=True,
        )


class LocalAuthProvider:
    """Database scrypt password provider for offline development and automated tests."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def authenticate(self, *, email: str, password: str) -> AuthenticatedIdentity:
        normalized_email = email.strip().lower()
        user = self._session.scalar(select(User).where(User.email == normalized_email))
        if user is None or not user.is_active or not user.password_hash:
            raise UnauthorizedError(
                code="INVALID_CREDENTIALS",
                message="Invalid email or password.",
            )
        if not verify_password(password, user.password_hash):
            raise UnauthorizedError(
                code="INVALID_CREDENTIALS",
                message="Invalid email or password.",
            )
        return AuthenticatedIdentity(
            provider=AuthProvider.LOCAL,
            email=user.email,
            full_name=user.full_name,
            external_subject=user.external_subject,
            email_verified=True,
        )

    def register(self, *, email: str, password: str, full_name: str) -> RegistrationResult:
        normalized_email = email.strip().lower()
        existing = self._session.scalar(select(User).where(User.email == normalized_email))
        if existing is not None:
            raise ConflictError(
                code="ACCOUNT_EXISTS",
                message="An account with this email already exists.",
            )
        user = User(
            email=normalized_email,
            full_name=full_name.strip(),
            password_hash=hash_password(password),
            auth_provider=AuthProvider.LOCAL,
            is_active=True,
        )
        self._session.add(user)
        self._session.flush()
        return RegistrationResult(
            identity=AuthenticatedIdentity(
                provider=AuthProvider.LOCAL,
                email=user.email,
                full_name=user.full_name,
                external_subject=None,
                email_verified=True,
            ),
            requires_email_confirmation=False,
        )

    def resend_confirmation(self, *, email: str) -> None:
        _ = email
        return None

    def verify_access_token(self, token: str) -> AuthenticatedIdentity:
        raise UnauthorizedError(
            code="INVALID_TOKEN",
            message="Bearer JWT tokens require Supabase auth configuration.",
        )


def get_auth_provider(
    *,
    settings: Settings,
    session: Session,
    http_client: httpx.Client | None = None,
) -> AuthProviderProtocol:
    """Resolve the configured authentication provider without silent unsafe fallback."""
    if settings.auth_provider == "supabase":
        if not settings.supabase_url or settings.supabase_anon_key is None:
            raise ServiceUnavailableError(
                code="AUTH_NOT_CONFIGURED",
                message=(
                    "Supabase Auth is selected but SUPABASE_URL / SUPABASE_ANON_KEY are not set."
                ),
            )
        return SupabaseAuthProvider(
            supabase_url=settings.supabase_url,
            anon_key=settings.supabase_anon_key.get_secret_value(),
            jwt_secret=settings.supabase_jwt_secret.get_secret_value()
            if settings.supabase_jwt_secret is not None
            else None,
            jwt_audience=settings.supabase_jwt_audience,
            email_redirect_url=settings.auth_email_redirect_url,
            http_client=http_client,
        )
    return LocalAuthProvider(session)
