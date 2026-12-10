"""Service workflows for artwork upload, immutable preservation, preview recovery, and streaming."""

import hashlib
import io
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Literal

from engines.palette import count_unique_colours_file
from fastapi import UploadFile
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.dependencies.auth import TenantContext
from app.core.config import Settings
from app.core.enums import (
    AssetType,
    AuditAction,
    JobStatus,
    PreviewStatus,
    ProjectStatus,
    RevisionStatus,
)
from app.core.errors import ConflictError, NotFoundError
from app.models.processing import Revision
from app.models.quality import Export
from app.models.workspace import ArtworkAsset, Job
from app.schemas.workspace import JobDetailRead, UploadConfigRead
from app.services.audit import record_audit_event
from app.services.storage.backend import (
    PrivateStorageBackend,
    build_private_storage_key,
)
from app.services.workspace.artwork_inspector import (
    generate_thumbnail_png_bytes,
    inspect_artwork_file,
)
from app.services.workspace.projects_service import serialize_job_detail
from app.services.workspace.revisions_service import allocate_next_revision

_UPLOAD_CHUNK_BYTES = 65_536

_EXT_MAP: dict[str, tuple[str, ...]] = {
    "png": (".png",),
    "jpeg": (".jpg", ".jpeg"),
}


def get_upload_config(settings: Settings) -> UploadConfigRead:
    """Return configured upload rules and provisional intake limits."""
    extensions: list[str] = []
    for fmt in settings.allowed_upload_formats:
        extensions.extend(_EXT_MAP.get(fmt, ()))
    return UploadConfigRead(
        allowed_formats=list(settings.allowed_upload_formats),
        allowed_extensions=extensions,
        max_upload_size_mb=settings.max_upload_size_mb,
        max_upload_size_bytes=settings.max_upload_size_bytes,
        max_image_pixels=settings.max_image_pixels,
        max_image_dimension_px=settings.max_image_dimension_px,
        thumbnail_max_size_px=settings.thumbnail_max_size_px,
        limits_provisional=True,
    )


async def _iter_upload_chunks(upload_file: UploadFile) -> AsyncIterator[bytes]:
    while True:
        chunk = await upload_file.read(_UPLOAD_CHUNK_BYTES)
        if not chunk:
            break
        yield chunk


def _get_job_for_artwork(
    db: Session,
    *,
    organization_id: uuid.UUID,
    job_id: uuid.UUID,
) -> Job:
    job = db.scalar(
        select(Job)
        .where(
            Job.id == job_id,
            Job.organization_id == organization_id,
        )
        .options(
            selectinload(Job.project),
            selectinload(Job.created_by),
            selectinload(Job.assigned_to),
        )
    )
    if job is None:
        raise NotFoundError(code="JOB_NOT_FOUND", message="Job was not found.")
    return job


def _get_asset_for_job(
    db: Session,
    *,
    organization_id: uuid.UUID,
    job_id: uuid.UUID,
    asset_id: uuid.UUID,
) -> ArtworkAsset:
    asset = db.scalar(
        select(ArtworkAsset).where(
            ArtworkAsset.id == asset_id,
            ArtworkAsset.organization_id == organization_id,
            ArtworkAsset.job_id == job_id,
        )
    )
    if asset is None:
        raise NotFoundError(code="ASSET_NOT_FOUND", message="Artwork asset was not found.")
    return asset


def _assert_job_allows_source_mutation(db: Session, *, job: Job) -> Revision | None:
    if job.project is not None and job.project.status == ProjectStatus.ARCHIVED:
        raise ConflictError(
            code="PROJECT_ARCHIVED",
            message="Restore the parent project before modifying artwork on this job.",
        )
    if job.status in (JobStatus.APPROVED, JobStatus.EXPORTED, JobStatus.ARCHIVED):
        raise ConflictError(
            code="JOB_LOCKED_FOR_UPLOAD",
            message=(
                f"Cannot modify source artwork while job is in '{job.status.value}' status. "
                "Return the job to Draft first."
            ),
        )
    current_rev: Revision | None = None
    if job.current_revision_id is not None:
        current_rev = db.scalar(
            select(Revision).where(
                Revision.id == job.current_revision_id,
                Revision.organization_id == job.organization_id,
            )
        )
        if current_rev is not None and (
            current_rev.is_locked or current_rev.status == RevisionStatus.APPROVED
        ):
            raise ConflictError(
                code="REVISION_LOCKED",
                message="Cannot modify source artwork on a locked or approved revision.",
            )
    return current_rev


def _derive_and_attach_preview(
    db: Session,
    *,
    storage: PrivateStorageBackend,
    settings: Settings,
    source_asset: ArtworkAsset,
    source_path: Path,
    actor_user_id: uuid.UUID,
) -> None:
    """Generate a derived PNG thumbnail without touching or rewriting the original file."""
    preview_id = uuid.uuid4()
    preview_key = build_private_storage_key(
        organization_id=source_asset.organization_id,
        job_id=source_asset.job_id,
        folder="previews",
        asset_uuid=preview_id,
        extension="png",
    )
    stored_preview = False
    try:
        png_bytes = generate_thumbnail_png_bytes(source_path, settings=settings)
        storage.put_bytes(preview_key, png_bytes)
        stored_preview = True

        with Image.open(io.BytesIO(png_bytes)) as prev_img:
            prev_w, prev_h = prev_img.size
            prev_mode = str(prev_img.mode)
            prev_alpha = "A" in prev_mode

        prev_sha256 = hashlib.sha256(png_bytes).hexdigest()

        old_preview_id = source_asset.preview_asset_id
        preview_asset = ArtworkAsset(
            id=preview_id,
            organization_id=source_asset.organization_id,
            job_id=source_asset.job_id,
            asset_type=AssetType.SOURCE_PREVIEW,
            storage_backend=storage.backend_type,
            storage_key=preview_key,
            original_filename=f"preview_{source_asset.id}.png",
            mime_type="image/png",
            file_size_bytes=len(png_bytes),
            width=prev_w,
            height=prev_h,
            colour_mode=prev_mode,
            has_alpha=prev_alpha,
            checksum_sha256=prev_sha256,
            is_immutable=False,
            preview_status=PreviewStatus.NOT_APPLICABLE,
            is_active=True,
            created_by_id=actor_user_id,
        )
        db.add(preview_asset)
        db.flush()

        source_asset.preview_asset_id = preview_asset.id
        source_asset.preview_status = PreviewStatus.READY
        source_asset.preview_error = None

        if old_preview_id is not None:
            old_prev = db.scalar(
                select(ArtworkAsset).where(
                    ArtworkAsset.id == old_preview_id,
                    ArtworkAsset.organization_id == source_asset.organization_id,
                )
            )
            if old_prev is not None:
                old_prev.is_active = False
    except Exception:
        if stored_preview:
            try:
                storage.delete_object(preview_key)
            except Exception:
                pass
        source_asset.preview_status = PreviewStatus.FAILED
        source_asset.preview_error = (
            "Preview thumbnail generation failed. Use Retry preview to regenerate."
        )


async def upload_job_artwork(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    storage: PrivateStorageBackend,
    job_id: uuid.UUID,
    upload_file: UploadFile,
    replace: bool = False,
) -> JobDetailRead:
    """Stream, validate, store immutably, inspect, and preview artwork for a job."""
    job = _get_job_for_artwork(db, organization_id=tenant.organization.id, job_id=job_id)
    _ = _assert_job_allows_source_mutation(db, job=job)

    existing_active_sources = list(
        db.scalars(
            select(ArtworkAsset).where(
                ArtworkAsset.organization_id == tenant.organization.id,
                ArtworkAsset.job_id == job.id,
                ArtworkAsset.asset_type == AssetType.SOURCE_ORIGINAL,
                ArtworkAsset.is_active.is_(True),
            )
        ).all()
    )
    if existing_active_sources and not replace:
        raise ConflictError(
            code="SOURCE_ASSET_EXISTS",
            message=(
                "This job already has active source artwork. "
                "Use Replace Artwork to preserve the previous original and upload a new file."
            ),
        )

    temp_file = await storage.stream_to_temp_and_hash(
        _iter_upload_chunks(upload_file),
        max_bytes=settings.max_upload_size_bytes,
    )
    committed_key: str | None = None
    try:
        inspected = inspect_artwork_file(
            temp_file.path,
            raw_filename=upload_file.filename,
            settings=settings,
        )
        asset_id = uuid.uuid4()
        storage_key = build_private_storage_key(
            organization_id=tenant.organization.id,
            job_id=job.id,
            folder="originals",
            asset_uuid=asset_id,
            extension=inspected.canonical_extension,
        )
        storage.commit_temp_file(temp_file.path, storage_key)
        committed_key = storage_key

        # Mark replaced sources inactive without altering or deleting their immutable files.
        replaced_asset_ids: list[str] = []
        for prev in existing_active_sources:
            prev.is_active = False
            replaced_asset_ids.append(str(prev.id))

        source_asset = ArtworkAsset(
            id=asset_id,
            organization_id=tenant.organization.id,
            job_id=job.id,
            asset_type=AssetType.SOURCE_ORIGINAL,
            storage_backend=storage.backend_type,
            storage_key=storage_key,
            original_filename=inspected.normalized_filename,
            mime_type=inspected.mime_type,
            file_size_bytes=temp_file.byte_size,
            width=inspected.width,
            height=inspected.height,
            colour_mode=inspected.colour_mode,
            has_alpha=inspected.has_alpha,
            embedded_dpi_x=inspected.embedded_dpi_x,
            embedded_dpi_y=inspected.embedded_dpi_y,
            embedded_metadata_json=inspected.embedded_metadata,
            checksum_sha256=temp_file.sha256_hex,
            is_immutable=True,
            preview_status=PreviewStatus.PENDING,
            is_active=True,
            created_by_id=tenant.auth.user.id,
        )
        db.add(source_asset)
        db.flush()

        job.source_asset_id = source_asset.id
        summary_verb = "Replaced" if existing_active_sources else "Uploaded"
        new_rev = allocate_next_revision(
            db,
            job=job,
            actor_user_id=tenant.auth.user.id,
            change_type="artwork_replaced" if existing_active_sources else "artwork_uploaded",
            change_summary=f"{summary_verb} source artwork '{source_asset.original_filename}'",
            source_asset_id=source_asset.id,
            source_checksum_sha256=source_asset.checksum_sha256,
            settings_json={
                "asset_id": str(source_asset.id),
                "original_filename": source_asset.original_filename,
            },
        )

        with storage.open_local_copy(storage_key) as readable_path:
            _derive_and_attach_preview(
                db,
                storage=storage,
                settings=settings,
                source_asset=source_asset,
                source_path=readable_path,
                actor_user_id=tenant.auth.user.id,
            )
            if (source_asset.width or 0) * (source_asset.height or 0) <= 25_000_000:
                try:
                    source_asset.detected_unique_colours = count_unique_colours_file(
                        readable_path,
                        ignore_transparent=settings.analysis_default_ignore_transparent,
                        alpha_threshold=settings.analysis_alpha_threshold,
                        max_image_pixels=settings.max_image_pixels,
                    )
                except Exception:
                    source_asset.detected_unique_colours = None

        action = (
            AuditAction.ARTWORK_REPLACED
            if existing_active_sources
            else AuditAction.ARTWORK_UPLOADED
        )
        record_audit_event(
            db,
            organization_id=tenant.organization.id,
            actor_user_id=tenant.auth.user.id,
            action=action,
            entity_type="job",
            entity_id=job.id,
            metadata={
                "project_id": str(job.project_id),
                "project_name": job.project.name if job.project else None,
                "job_name": job.name,
                "asset_id": str(source_asset.id),
                "original_filename": source_asset.original_filename,
                "mime_type": source_asset.mime_type,
                "width": source_asset.width,
                "height": source_asset.height,
                "file_size_bytes": source_asset.file_size_bytes,
                "checksum_sha256": source_asset.checksum_sha256,
                "preview_status": source_asset.preview_status.value,
                "replaced_asset_ids": replaced_asset_ids,
                "revision_id": str(new_rev.id),
                "revision_number": new_rev.revision_number,
            },
        )
        db.commit()
    except BaseException:
        db.rollback()
        if temp_file.path.exists():
            temp_file.path.unlink(missing_ok=True)
        if committed_key is not None:
            try:
                storage.delete_object(committed_key)
            except Exception:
                pass
        raise

    reloaded_job = _get_job_for_artwork(db, organization_id=tenant.organization.id, job_id=job_id)
    return serialize_job_detail(db, job=reloaded_job, permissions=tenant.permissions)


def retry_asset_preview(
    db: Session,
    *,
    tenant: TenantContext,
    settings: Settings,
    storage: PrivateStorageBackend,
    job_id: uuid.UUID,
    asset_id: uuid.UUID,
) -> JobDetailRead:
    """Regenerate a missing or failed thumbnail preview from the preserved source original."""
    job = _get_job_for_artwork(db, organization_id=tenant.organization.id, job_id=job_id)
    asset = _get_asset_for_job(
        db,
        organization_id=tenant.organization.id,
        job_id=job.id,
        asset_id=asset_id,
    )
    with storage.open_local_copy(asset.storage_key) as readable_path:
        _derive_and_attach_preview(
            db,
            storage=storage,
            settings=settings,
            source_asset=asset,
            source_path=readable_path,
            actor_user_id=tenant.auth.user.id,
        )

    record_audit_event(
        db,
        organization_id=tenant.organization.id,
        actor_user_id=tenant.auth.user.id,
        action=AuditAction.ARTWORK_PREVIEW_REGENERATED,
        entity_type="job",
        entity_id=job.id,
        metadata={
            "project_id": str(job.project_id),
            "job_name": job.name,
            "asset_id": str(asset.id),
            "preview_status": asset.preview_status.value,
        },
    )
    db.commit()
    reloaded_job = _get_job_for_artwork(db, organization_id=tenant.organization.id, job_id=job_id)
    return serialize_job_detail(db, job=reloaded_job, permissions=tenant.permissions)


def remove_job_artwork(
    db: Session,
    *,
    tenant: TenantContext,
    job_id: uuid.UUID,
    asset_id: uuid.UUID,
) -> JobDetailRead:
    """Detach source artwork from the active job while preserving immutable source history."""
    job = _get_job_for_artwork(db, organization_id=tenant.organization.id, job_id=job_id)
    _ = _assert_job_allows_source_mutation(db, job=job)
    asset = _get_asset_for_job(
        db,
        organization_id=tenant.organization.id,
        job_id=job.id,
        asset_id=asset_id,
    )

    # Never detach a source referenced by locked/approved revisions or exports.
    locked_rev = db.scalar(
        select(Revision).where(
            Revision.organization_id == tenant.organization.id,
            Revision.source_asset_id == asset.id,
            (Revision.is_locked.is_(True)) | (Revision.status == RevisionStatus.APPROVED),
        )
    )
    if locked_rev is not None:
        raise ConflictError(
            code="ASSET_IMMUTABLE_LINEAGE",
            message="This source artwork is linked to an approved or locked revision.",
        )

    linked_export = db.scalar(
        select(Export)
        .join(Revision, Export.revision_id == Revision.id)
        .where(
            Export.organization_id == tenant.organization.id,
            Revision.source_asset_id == asset.id,
        )
    )
    if linked_export is not None:
        raise ConflictError(
            code="ASSET_IMMUTABLE_LINEAGE",
            message="This source artwork is linked to an exported revision package.",
        )

    asset.is_active = False
    if job.source_asset_id == asset.id:
        job.source_asset_id = None
    new_rev = allocate_next_revision(
        db,
        job=job,
        actor_user_id=tenant.auth.user.id,
        change_type="artwork_removed",
        change_summary=f"Detached active source artwork '{asset.original_filename}'",
        source_asset_id=None,
        source_checksum_sha256=None,
        settings_json={"detached_asset_id": str(asset.id)},
    )

    record_audit_event(
        db,
        organization_id=tenant.organization.id,
        actor_user_id=tenant.auth.user.id,
        action=AuditAction.ARTWORK_REMOVED,
        entity_type="job",
        entity_id=job.id,
        metadata={
            "project_id": str(job.project_id),
            "project_name": job.project.name if job.project else None,
            "job_name": job.name,
            "asset_id": str(asset.id),
            "original_filename": asset.original_filename,
            "original_preserved": True,
            "revision_id": str(new_rev.id),
            "revision_number": new_rev.revision_number,
        },
    )
    db.commit()
    reloaded_job = _get_job_for_artwork(db, organization_id=tenant.organization.id, job_id=job_id)
    return serialize_job_detail(db, job=reloaded_job, permissions=tenant.permissions)


def prepare_asset_download(
    db: Session,
    *,
    tenant: TenantContext,
    storage: PrivateStorageBackend,
    job_id: uuid.UUID,
    asset_id: uuid.UUID,
    variant: Literal["source", "preview"],
) -> tuple[Iterator[bytes], str, str]:
    """Authorize organization ownership and return stream + safe filename + MIME type."""
    job = _get_job_for_artwork(db, organization_id=tenant.organization.id, job_id=job_id)
    asset = _get_asset_for_job(
        db,
        organization_id=tenant.organization.id,
        job_id=job_id,
        asset_id=asset_id,
    )

    target_asset = asset
    if variant == "preview":
        if asset.asset_type != AssetType.SOURCE_PREVIEW:
            if asset.preview_status != PreviewStatus.READY or asset.preview_asset_id is None:
                raise NotFoundError(
                    code="PREVIEW_NOT_READY",
                    message="Preview thumbnail is not available for this artwork.",
                )
            target_asset = _get_asset_for_job(
                db,
                organization_id=tenant.organization.id,
                job_id=job_id,
                asset_id=asset.preview_asset_id,
            )

    # Opened before the download is recorded: a lost file is a 404, not a logged download.
    stream = storage.iter_chunks(target_asset.storage_key)
    if variant != "preview":
        record_audit_event(
            db,
            organization_id=tenant.organization.id,
            actor_user_id=tenant.auth.user.id,
            action=AuditAction.ARTWORK_DOWNLOADED,
            entity_type="artwork_asset",
            entity_id=target_asset.id,
            metadata={
                "project_id": str(job.project_id),
                "job_id": str(job_id),
                "asset_id": str(target_asset.id),
                "original_filename": target_asset.original_filename,
            },
        )
        db.commit()

    safe_download_name = (
        target_asset.original_filename.replace('"', "")
        .replace("\r", "")
        .replace("\n", "")
        .replace("/", "_")
        .replace("\\", "_")
    )
    return stream, target_asset.mime_type, safe_download_name
