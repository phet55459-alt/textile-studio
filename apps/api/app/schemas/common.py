"""Shared Pydantic base schemas, field validators, and domain scalar types."""

import re
import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def _validate_email(value: str) -> str:
    normalized = value.strip().lower()
    if len(normalized) > 320 or not _EMAIL_RE.match(normalized):
        raise ValueError("Invalid email address format.")
    return normalized


def _validate_slug(value: str) -> str:
    normalized = value.strip().lower()
    if not (2 <= len(normalized) <= 120) or not _SLUG_RE.match(normalized):
        raise ValueError("Slug must contain lowercase letters, numbers, and single hyphens.")
    return normalized


def _validate_hex_color(value: str) -> str:
    normalized = value.strip().upper()
    if not _HEX_COLOR_RE.match(normalized):
        raise ValueError("Colour hex value must match #RRGGBB.")
    return normalized


def _validate_sha256(value: str) -> str:
    normalized = value.strip().lower()
    if not _SHA256_RE.match(normalized):
        raise ValueError("Checksum must be a 64-character SHA-256 hex digest.")
    return normalized


def validate_safe_filename(value: str) -> str:
    """Reject directory separators or path-traversal segments in filenames."""
    cleaned = value.strip()
    if not cleaned or len(cleaned) > 255:
        raise ValueError("Filename must be between 1 and 255 characters.")
    if "/" in cleaned or "\\" in cleaned or ".." in cleaned or "\x00" in cleaned:
        raise ValueError("Filename must not contain path separators or traversal sequences.")
    return cleaned


def validate_hex_matches_rgb(hex_value: str, r: int, g: int, b: int) -> None:
    """Ensure #RRGGBB hex representation matches RGB channel integers."""
    expected = f"#{r:02X}{g:02X}{b:02X}"
    if hex_value.upper() != expected:
        raise ValueError(f"Hex value {hex_value} does not match RGB ({r}, {g}, {b}).")


NormalizedEmail = Annotated[str, AfterValidator(_validate_email)]
SlugStr = Annotated[str, AfterValidator(_validate_slug)]
HexColor = Annotated[str, AfterValidator(_validate_hex_color)]
Sha256Hex = Annotated[str, AfterValidator(_validate_sha256)]
SafeFilename = Annotated[str, AfterValidator(validate_safe_filename)]
RgbChannel = Annotated[int, Field(ge=0, le=255)]


class StrictInputSchema(BaseModel):
    """Base schema for API write inputs rejecting unexpected properties."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class OrmReadSchema(BaseModel):
    """Base schema for serializing ORM entities cleanly."""

    model_config = ConfigDict(from_attributes=True)


class EntityReadMixin(OrmReadSchema):
    """Standard UUID + audit timestamp fields for serialized entities."""

    id: uuid.UUID
    created_at: datetime
    updated_at: datetime
