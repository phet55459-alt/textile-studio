"""Production & staging configuration validation and pre-start CLI checks."""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass

from app.core.config import Settings, get_settings

DEFAULT_INSECURE_AUTH_SECRET = "dev-insecure-change-me-in-production"


@dataclass(frozen=True)
class DeploymentValidationReport:
    """Sanitized result of validating runtime configuration for target environment."""

    environment: str
    errors: tuple[str, ...]
    warnings: tuple[str, ...]

    @property
    def is_valid(self) -> bool:
        return len(self.errors) == 0


def validate_deployment_settings(settings: Settings) -> DeploymentValidationReport:
    """
    Audit runtime configuration safety without exposing secret values.

    Enforces fail-fast guarantees in `staging` and `production` (`TAD §20`, `Security §8/§13`).
    """
    env = settings.app_env
    is_deployed = env in ("staging", "production")
    errors: list[str] = []
    warnings: list[str] = []

    secret_val = settings.auth_secret.get_secret_value().strip()
    if is_deployed:
        if not secret_val or secret_val == DEFAULT_INSECURE_AUTH_SECRET:
            errors.append(
                "AUTH_SECRET must be replaced with a cryptographically random secret "
                f"in {env} environments."
            )
        elif len(secret_val) < 32:
            errors.append(f"AUTH_SECRET must be at least 32 characters in {env} environments.")

        db_url = (settings.database_url or "").strip()
        if not db_url:
            errors.append(f"DATABASE_URL must be configured in {env} environments.")
        elif not db_url.startswith("postgresql"):
            errors.append(f"DATABASE_URL must point to PostgreSQL in {env} environments.")

        if settings.auth_provider != "supabase":
            errors.append(
                f"AUTH_PROVIDER='{settings.auth_provider}' is unsupported in {env}; "
                "set AUTH_PROVIDER=supabase."
            )
        else:
            if not settings.supabase_url or not settings.supabase_url.startswith("https://"):
                errors.append(f"SUPABASE_URL must use https:// in {env} environments.")
            if not settings.supabase_anon_key or not settings.supabase_anon_key.get_secret_value():
                errors.append(f"SUPABASE_ANON_KEY must be set in {env} environments.")

        if not settings.cors_origins:
            errors.append(f"CORS_ORIGINS cannot be empty in {env} environments.")
        elif "*" in settings.cors_origins:
            errors.append(
                "CORS_ORIGINS cannot contain wildcard '*' when allow_credentials=True."
            )

        if env == "production":
            if not settings.cookie_secure:
                errors.append("COOKIE_SECURE must be true in production HTTPS deployments.")
            if any(origin.startswith("http://") for origin in settings.cors_origins):
                errors.append("CORS_ORIGINS must use https:// origins in production.")
            if "*" in settings.trusted_hosts:
                warnings.append(
                    "TRUSTED_HOSTS is set to '*'; restrict TRUSTED_HOSTS to your exact API "
                    "hostnames before exposing production traffic."
                )
        else:
            if not settings.cookie_secure:
                warnings.append(
                    "COOKIE_SECURE=false in staging; enable true once terminated behind HTTPS."
                )

        if settings.cookie_samesite == "none" and not settings.cookie_secure:
            errors.append("COOKIE_SAMESITE=none requires COOKIE_SECURE=true.")

        if settings.storage_backend == "local":
            warnings.append(
                f"STORAGE_BACKEND=local in {env}; ensure a persistent volume or switch to "
                "STORAGE_BACKEND=s3 before multi-instance deployment."
            )

    if settings.storage_backend == "s3":
        missing_s3: list[str] = []
        if not settings.supabase_url:
            missing_s3.append("SUPABASE_URL")
        if (
            not settings.supabase_service_role_key
            or not settings.supabase_service_role_key.get_secret_value().strip()
        ):
            missing_s3.append("SUPABASE_SERVICE_ROLE_KEY")
        if not settings.object_storage_bucket or not settings.object_storage_bucket.strip():
            missing_s3.append("OBJECT_STORAGE_BUCKET")
        if missing_s3:
            errors.append(
                "STORAGE_BACKEND=s3 requires non-empty configuration for: "
                + ", ".join(missing_s3)
                + "."
            )

    if env in ("development", "test") and secret_val == DEFAULT_INSECURE_AUTH_SECRET:
        warnings.append(
            "Using development default AUTH_SECRET placeholder (acceptable only locally)."
        )

    return DeploymentValidationReport(
        environment=env,
        errors=tuple(errors),
        warnings=tuple(warnings),
    )


def assert_deployment_settings_valid(settings: Settings) -> DeploymentValidationReport:
    """Validate configuration and raise RuntimeError with sanitized findings on failure."""
    report = validate_deployment_settings(settings)
    if not report.is_valid:
        joined = "; ".join(report.errors)
        raise RuntimeError(f"Invalid deployment configuration for '{settings.app_env}': {joined}")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate Textile Studio runtime deployment configuration safely."
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate active settings and exit non-zero on staging/production errors.",
    )
    args = parser.parse_args(argv)
    if not args.check:
        parser.print_help()
        return 0

    settings = get_settings()
    report = validate_deployment_settings(settings)
    print(f"Environment: {report.environment}")
    for warn in report.warnings:
        print(f"WARNING: {warn}")
    for err in report.errors:
        print(f"ERROR: {err}", file=sys.stderr)
    if not report.is_valid:
        return 1
    print("Deployment configuration check passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
