"""Safe retention cleanup for stale temporary staging files (`TAD §14.3`, `Security §11.1`).

Strict invariant: never deletes immutable `source_original` artwork, saved or approved
`Revision` assets, `Export` packages/manifests, or in-flight temporary uploads newer
than the configured retention age.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.enums import AssetType
from app.db.session import build_session_factory, get_cached_engine
from app.models import ArtworkAsset, Export, Plate, Revision, SeparationSet
from app.services.storage.backend import LocalStorageBackend, SupabaseS3StorageBackend

_CLEANABLE_TEMP_PREFIXES = ("upload_", "derived_", "fetch_", "ready_")


@dataclass(frozen=True)
class CleanupSummary:
    """Auditable summary of temporary storage cleanup execution."""

    dry_run: bool
    temp_dir: str
    temp_max_age_hours: int
    temp_files_scanned: int
    temp_files_removed: int
    temp_bytes_reclaimed: int
    preserved_recent_temp_files: int
    protected_db_assets_count: int


def count_protected_db_assets(db: Session) -> int:
    """Count immutable originals, active previews, plates, revisions, and exports."""
    protected_ids: set[object] = set()
    for asset_id in db.scalars(
        select(ArtworkAsset.id).where(
            ArtworkAsset.asset_type.in_(
                [
                    AssetType.SOURCE_ORIGINAL,
                    AssetType.EXPORT_PACKAGE,
                    AssetType.EXPORT_MANIFEST,
                    AssetType.PLATE_MASK,
                    AssetType.COMPOSITE_PREVIEW,
                ]
            )
            | ArtworkAsset.is_immutable.is_(True)
            | ArtworkAsset.is_active.is_(True)
        )
    ):
        protected_ids.add(asset_id)

    for col in (
        select(Revision.source_asset_id).where(Revision.source_asset_id.is_not(None)),
        select(Export.package_asset_id).where(Export.package_asset_id.is_not(None)),
        select(Export.manifest_asset_id).where(Export.manifest_asset_id.is_not(None)),
        select(Plate.mask_asset_id).where(Plate.mask_asset_id.is_not(None)),
        select(SeparationSet.composite_preview_asset_id).where(
            SeparationSet.composite_preview_asset_id.is_not(None)
        ),
    ):
        for ref_id in db.scalars(col):
            protected_ids.add(ref_id)

    total_assets = db.scalar(select(func.count()).select_from(ArtworkAsset)) or 0
    return max(len(protected_ids), int(total_assets) if len(protected_ids) > total_assets else 0)


def run_storage_retention_cleanup(
    db: Session | None,
    *,
    settings: Settings,
    storage: LocalStorageBackend | SupabaseS3StorageBackend,
    dry_run: bool = True,
    temp_max_age_hours: int | None = None,
    now_epoch: float | None = None,
) -> CleanupSummary:
    """
    Scan and remove expired temporary staging files without touching persisted job assets.

    Runs in `dry_run=True` mode unless explicitly applied.
    """
    max_age_h = (
        max(1, int(temp_max_age_hours))
        if temp_max_age_hours is not None
        else settings.temp_file_max_age_hours
    )
    cutoff_epoch = (now_epoch if now_epoch is not None else time.time()) - (max_age_h * 3600.0)
    temp_dir: Path = storage.temp_dir

    scanned = 0
    removed = 0
    reclaimed = 0
    preserved_recent = 0

    if temp_dir.is_dir():
        for entry in sorted(temp_dir.iterdir(), key=lambda p: p.name):
            if not entry.is_file():
                continue
            if not entry.name.startswith(_CLEANABLE_TEMP_PREFIXES):
                continue
            scanned += 1
            try:
                stat = entry.stat()
            except OSError:
                continue
            if stat.st_mtime <= cutoff_epoch:
                removed += 1
                reclaimed += int(stat.st_size)
                if not dry_run:
                    entry.unlink(missing_ok=True)
            else:
                preserved_recent += 1

    protected_count = count_protected_db_assets(db) if db is not None else 0
    return CleanupSummary(
        dry_run=dry_run,
        temp_dir=str(temp_dir),
        temp_max_age_hours=max_age_h,
        temp_files_scanned=scanned,
        temp_files_removed=removed,
        temp_bytes_reclaimed=reclaimed,
        preserved_recent_temp_files=preserved_recent,
        protected_db_assets_count=protected_count,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Safely inspect or clean expired Textile Studio temporary staging files."
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Delete expired temporary files. Without --apply, executes dry-run only.",
    )
    parser.add_argument(
        "--temp-max-age-hours",
        type=int,
        default=None,
        help="Override TEMP_FILE_MAX_AGE_HOURS threshold for expired staging files.",
    )
    args = parser.parse_args(argv)
    settings = get_settings()
    storage = LocalStorageBackend(settings.local_storage_path)

    db: Session | None = None
    try:
        if settings.database_url and settings.database_url.strip():
            engine = get_cached_engine(settings.database_url.strip())
            db = build_session_factory(engine)()
        summary = run_storage_retention_cleanup(
            db,
            settings=settings,
            storage=storage,
            dry_run=not args.apply,
            temp_max_age_hours=args.temp_max_age_hours,
        )
    finally:
        if db is not None:
            db.close()

    print(json.dumps(asdict(summary), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
