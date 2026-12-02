"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_ROOT_ENV = Path(__file__).resolve().parents[4] / ".env"
_API_ENV = Path(__file__).resolve().parents[2] / ".env"
_API_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Typed environment settings for the Textile Studio API."""

    model_config = SettingsConfigDict(
        env_file=(_ROOT_ENV, _API_ENV),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "Textile Studio API"
    app_version: str = "0.1.0"
    app_env: Literal["development", "test", "staging", "production"] = "development"
    api_v1_prefix: str = "/api/v1"

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_format: Literal["json", "text"] = "json"

    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000"]
    )
    database_url: str | None = None

    # Authentication & Session configuration
    auth_provider: Literal["supabase", "local"] = "supabase"
    auth_secret: SecretStr = SecretStr("dev-insecure-change-me-in-production")
    allow_self_registration: bool = True
    session_access_ttl_minutes: int = 30
    session_refresh_ttl_days: int = 7
    invitation_ttl_hours: int = 72
    cookie_secure: bool = False
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    auth_rate_limit_requests: int = 10
    auth_rate_limit_window_seconds: int = 60

    # Supabase configuration
    supabase_url: str | None = None
    supabase_anon_key: SecretStr | None = None
    supabase_service_role_key: SecretStr | None = None
    supabase_jwt_secret: SecretStr | None = None
    supabase_jwt_audience: str = "authenticated"

    # Private object/local storage configuration (ADR-007)
    storage_backend: Literal["local", "s3"] = "local"
    local_storage_path: Path = Path("./storage")
    object_storage_endpoint: str | None = None
    object_storage_bucket: str | None = None
    object_storage_access_key: SecretStr | None = None
    object_storage_secret_key: SecretStr | None = None

    # Provisional artwork intake limits (SRS FR-UP-001/003, OQ-PERF-01; override via env)
    max_upload_size_mb: int = Field(default=50, ge=1, le=500)
    max_image_pixels: int = Field(default=100_000_000, ge=1, le=1_000_000_000)
    max_image_dimension_px: int = Field(default=20_000, ge=1, le=100_000)
    allowed_upload_formats: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["png", "jpeg"]
    )
    thumbnail_max_size_px: int = Field(default=640, ge=64, le=2048)

    # Provisional colour analysis limits & defaults (SRS FR-COL-001..013; override via env)
    analysis_max_exact_colours: int = Field(default=256, ge=1, le=4096)
    analysis_default_target_colours: int = Field(default=12, ge=2, le=64)
    analysis_min_target_colours: int = Field(default=2, ge=2, le=16)
    analysis_max_target_colours: int = Field(default=64, ge=2, le=256)
    analysis_default_ignore_transparent: bool = True
    analysis_alpha_threshold: int = Field(default=128, ge=1, le=255)

    # Phase 9 Separation Editor limits & feature gates (SRS FR-EDIT-001..015, TAD §8.3-8.4)
    enable_production_sensitive_plate_ops: bool = False
    edit_max_brush_size_px: int = Field(default=128, ge=4, le=512)
    edit_max_morph_radius_px: int = Field(default=5, ge=1, le=20)
    edit_snapshot_interval: int = Field(default=5, ge=1, le=50)

    @property
    def max_upload_size_bytes(self) -> int:
        """Maximum single upload byte ceiling derived from MAX_UPLOAD_SIZE_MB."""
        return self.max_upload_size_mb * 1024 * 1024

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: object) -> list[str]:
        """Support comma-separated CORS origins in environment files."""
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        if isinstance(value, list):
            return [str(origin).strip() for origin in value if str(origin).strip()]
        raise ValueError("CORS_ORIGINS must be a comma-separated string or list of origins.")

    @field_validator("allowed_upload_formats", mode="before")
    @classmethod
    def parse_allowed_upload_formats(cls, value: object) -> list[str]:
        """Parse and validate supported artwork formats."""
        supported = {"png", "jpeg"}
        if isinstance(value, str):
            raw = [item.strip().lower() for item in value.split(",") if item.strip()]
        elif isinstance(value, list):
            raw = [str(item).strip().lower() for item in value if str(item).strip()]
        else:
            raise ValueError("ALLOWED_UPLOAD_FORMATS must be a comma-separated string or list.")
        normalized = ["jpeg" if fmt == "jpg" else fmt for fmt in raw]
        invalid = [fmt for fmt in normalized if fmt not in supported]
        if invalid:
            raise ValueError(f"Unsupported upload format(s) configured: {', '.join(invalid)}")
        if not normalized:
            raise ValueError("At least one supported upload format is required.")
        return list(dict.fromkeys(normalized))

    @field_validator("local_storage_path", mode="before")
    @classmethod
    def resolve_local_storage_path(cls, value: object) -> Path:
        """Resolve relative local storage paths cleanly inside apps/api rather than cwd drift."""
        raw = Path(str(value).strip() or "./storage")
        if raw.is_absolute():
            return raw.resolve()
        return (_API_ROOT / raw).resolve()

    @field_validator("api_v1_prefix")
    @classmethod
    def normalize_api_prefix(cls, value: str) -> str:
        """Ensure API prefix always starts with '/' and has no trailing slash."""
        stripped = value.strip()
        if not stripped.startswith("/"):
            stripped = f"/{stripped}"
        return stripped.rstrip("/") or "/api/v1"

    @field_validator("supabase_url")
    @classmethod
    def normalize_supabase_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().rstrip("/")
        return cleaned or None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
