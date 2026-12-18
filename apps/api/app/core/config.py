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
    auth_email_register_limit: int = Field(default=3, ge=1, le=50)
    auth_email_register_window_seconds: int = Field(default=300, ge=30, le=3600)
    auth_email_resend_limit: int = Field(default=2, ge=1, le=20)
    auth_email_resend_window_seconds: int = Field(default=120, ge=30, le=3600)
    upload_rate_limit_requests: int = 30
    upload_rate_limit_window_seconds: int = 60
    processing_rate_limit_requests: int = 40
    processing_rate_limit_window_seconds: int = 60
    export_rate_limit_requests: int = 30
    export_rate_limit_window_seconds: int = 60

    # Supabase configuration
    supabase_url: str | None = None
    supabase_anon_key: SecretStr | None = None
    supabase_service_role_key: SecretStr | None = None
    supabase_jwt_secret: SecretStr | None = None
    supabase_jwt_audience: str = "authenticated"
    auth_email_redirect_url: str | None = None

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
    # Working screens are up to 4x the upload, so brushes reach 256 px (64 source px at 4x).
    edit_max_brush_size_px: int = Field(default=256, ge=4, le=512)
    # Screens are separated at the artwork's resolution and rebuilt at up to 4x of it for
    # previews, retouching and export, but never above this working size.
    separation_max_working_megapixels: float = Field(default=12.0, ge=1.0, le=64.0)
    edit_max_morph_radius_px: int = Field(default=5, ge=1, le=20)
    edit_snapshot_interval: int = Field(default=5, ge=1, le=50)

    # Phase 10/11+ Preflight & Export settings (SRS FR-PF-005, FR-EXP-002/009/012, CONF-05)
    preflight_target_dpi: float | None = Field(default=None, ge=36.0, le=2400.0)
    preflight_strict_dpi_blocking: bool = False
    preflight_screen_circumference_mm: float | None = Field(default=None, ge=300.0, le=2000.0)
    preflight_check_repeat_seams: bool = False
    enable_tiff_export: bool = True  # 1-bit engraving screens (rotary production)
    # Production resolution of exported screens (dpi at the artwork's print size).
    export_default_output_dpi: float = Field(default=300.0, ge=72.0, le=2540.0)
    export_max_output_megapixels: float = Field(default=200.0, ge=1.0, le=2000.0)
    export_max_output_bytes: int = Field(default=2_000_000_000, ge=1_000_000, le=10_000_000_000)
    export_worker_memory_mb: int = Field(default=1024, ge=256, le=65536)
    export_enable_psb: bool = False
    enable_psd_export: bool = True
    enable_psd_multichannel_export: bool = True
    export_download_ttl_seconds: int = Field(default=300, ge=30, le=3600)

    # Background task execution & stall recovery (in_process for dev/tests, worker for prod)
    task_execution_mode: Literal["in_process", "worker"] = "in_process"
    worker_poll_interval_seconds: float = Field(default=1.0, ge=0.1, le=30.0)
    worker_heartbeat_interval_seconds: float = Field(default=15.0, ge=2.0, le=120.0)
    stale_task_timeout_seconds: int = Field(default=1800, ge=1, le=86400)
    # Exports write a progress heartbeat every few seconds while they run: one silent for
    # this long was lost (e.g. the server restarted) and is failed so it can be redone.
    export_stale_after_seconds: int = Field(default=600, ge=60, le=86400)
    # Optional cap on simultaneous FastAPI BackgroundTasks (0 = unlimited; set 1 on 1 GB VMs).
    max_concurrent_background_tasks: int = Field(default=0, ge=0, le=32)

    # Phase 15 Deployment, Proxy, Monitoring & Temp Cleanup settings
    trusted_hosts: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["*"])
    forwarded_allow_ips: str = "127.0.0.1"
    error_monitoring_webhook_url: SecretStr | None = None
    error_monitoring_timeout_seconds: float = Field(default=2.0, ge=0.2, le=10.0)
    sentry_dsn: SecretStr | None = None
    sentry_environment: str | None = None
    sentry_traces_sample_rate: float = Field(default=0.1, ge=0.0, le=1.0)
    sentry_release: str | None = None
    temp_file_max_age_hours: int = Field(default=24, ge=1, le=720)

    @property
    def max_upload_size_bytes(self) -> int:
        """Maximum single upload byte ceiling derived from MAX_UPLOAD_SIZE_MB."""
        return self.max_upload_size_mb * 1024 * 1024

    @field_validator("cors_origins", "trusted_hosts", mode="before")
    @classmethod
    def parse_csv_string_list(cls, value: object) -> list[str]:
        """Support comma-separated CORS origins and trusted hostnames in environment files."""
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        raise ValueError("Comma-separated list value must be a string or list of strings.")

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

    @field_validator("auth_email_redirect_url")
    @classmethod
    def normalize_auth_email_redirect_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
