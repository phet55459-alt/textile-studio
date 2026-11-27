"""Tests for Pydantic validation and non-leaky serialization schemas."""

import uuid
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.core.enums import (
    AnalysisMode,
    AssetType,
    AuditAction,
    AuditActorType,
    AuditOutcome,
    AuthProvider,
)
from app.models.identity import User
from app.models.workspace import ArtworkAsset
from app.schemas import (
    ArtworkAssetInternalCreate,
    ArtworkAssetRead,
    AuditEventCreate,
    PaletteEntryCreate,
    ProjectCreate,
    UserRead,
)


def test_user_read_omits_password_hash() -> None:
    now = datetime.now(UTC)
    user = User(
        id=uuid.uuid4(),
        email="designer@example.com",
        full_name="Test Designer",
        password_hash="scrypt$super_secret_hash",
        auth_provider=AuthProvider.LOCAL,
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    serialized = UserRead.model_validate(user).model_dump()
    assert "password_hash" not in serialized
    assert serialized["email"] == "designer@example.com"


def test_artwork_asset_read_omits_storage_key() -> None:
    now = datetime.now(UTC)
    asset = ArtworkAsset(
        id=uuid.uuid4(),
        organization_id=uuid.uuid4(),
        job_id=uuid.uuid4(),
        asset_type=AssetType.SOURCE_ORIGINAL,
        storage_key="organizations/secret/path/file.png",
        original_filename="design.png",
        mime_type="image/png",
        file_size_bytes=2048,
        width=500,
        height=400,
        colour_mode="RGBA",
        has_alpha=True,
        checksum_sha256="b" * 64,
        is_immutable=True,
        created_at=now,
        updated_at=now,
    )
    serialized = ArtworkAssetRead.model_validate(asset).model_dump()
    assert "storage_key" not in serialized
    assert "storage_backend" not in serialized
    assert serialized["original_filename"] == "design.png"


def test_asset_create_rejects_traversal_and_invalid_checksum() -> None:
    with pytest.raises(ValidationError):
        ArtworkAssetInternalCreate(
            job_id=uuid.uuid4(),
            asset_type=AssetType.SOURCE_ORIGINAL,
            storage_key="key",
            original_filename="../../etc/passwd",
            mime_type="image/png",
            file_size_bytes=100,
            checksum_sha256="a" * 64,
        )

    with pytest.raises(ValidationError):
        ArtworkAssetInternalCreate(
            job_id=uuid.uuid4(),
            asset_type=AssetType.SOURCE_ORIGINAL,
            storage_key="key",
            original_filename="valid.png",
            mime_type="image/png",
            file_size_bytes=100,
            checksum_sha256="not-a-sha256",
        )


def test_palette_entry_validates_hex_matches_rgb() -> None:
    entry = PaletteEntryCreate(
        entry_key="navy",
        display_name="Navy",
        hex_value="#18366f",
        rgb_r=24,
        rgb_g=54,
        rgb_b=111,
        pixel_count=10,
        coverage_percent=25.0,
        origin_mode=AnalysisMode.EXACT,
    )
    assert entry.hex_value == "#18366F"

    with pytest.raises(ValidationError):
        PaletteEntryCreate(
            entry_key="mismatch",
            display_name="Mismatch",
            hex_value="#FF0000",
            rgb_r=0,
            rgb_g=0,
            rgb_b=255,
        )


def test_audit_schema_blocks_sensitive_metadata_and_strict_extra_forbid() -> None:
    with pytest.raises(ValidationError):
        AuditEventCreate(
            actor_type=AuditActorType.USER,
            action=AuditAction.ARTWORK_DOWNLOADED,
            entity_type="artwork_asset",
            outcome=AuditOutcome.SUCCESS,
            metadata_json={"signed_url": "https://example.com?token=abc"},
        )

    with pytest.raises(ValidationError):
        ProjectCreate.model_validate({"name": "Valid", "organization_id": str(uuid.uuid4())})
