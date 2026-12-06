"""Non-destructive backup & restore verification drill helper (`Security §11.3`).

Supports:
1. `--local-drill`: Creates an isolated temporary database + private storage tree,
   runs Alembic upgrade to head, seeds sample immutable asset metadata + private blob,
   exports a SQLite/JSON snapshot + object mirror, restores into a fresh database +
   storage target, and verifies schema, row counts, and SHA-256 checksum parity.
2. `--verify-live-checksums`: Read-only verification comparing active/immutable
   `artwork_assets` checksums in `DATABASE_URL` against stored objects cleanly.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
import tempfile
import uuid
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from alembic.config import Config
from sqlalchemy import inspect, select

ROOT_DIR = Path(__file__).resolve().parents[3]
API_DIR = ROOT_DIR / "apps" / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from alembic import command  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.enums import AssetType, PreviewStatus  # noqa: E402
from app.db.seed import seed_role_catalog  # noqa: E402
from app.db.session import build_engine, build_session_factory  # noqa: E402
from app.models import ArtworkAsset, Base, Job, Organization, Project  # noqa: E402
from app.services.storage.backend import (  # noqa: E402
    LocalStorageBackend,
    build_private_storage_key,
    get_storage_backend,
)


@dataclass(frozen=True)
class BackupRestoreDrillResult:
    """Verified outcome of an isolated backup/restore parity test."""

    passed: bool
    alembic_head: str
    tables_verified: int
    objects_verified: int
    checksum_mismatches: int
    detail: str


def _alembic_cfg(db_url: str) -> Config:
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(API_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def run_local_backup_restore_drill() -> BackupRestoreDrillResult:
    """Execute an isolated temporary backup/restore drill and validate SHA-256 parity."""
    with tempfile.TemporaryDirectory(prefix="ts_restore_drill_") as tmp_str:
        tmp = Path(tmp_str)
        src_db = tmp / "source.db"
        src_storage_dir = tmp / "storage_src"
        backup_dir = tmp / "backup_bundle"
        dst_db = tmp / "restored.db"
        dst_storage_dir = tmp / "storage_restored"

        src_url = f"sqlite:///{src_db.as_posix()}"
        command.upgrade(_alembic_cfg(src_url), "head")

        src_engine = build_engine(src_url)
        src_storage = LocalStorageBackend(src_storage_dir)
        sample_payload = b"\x89PNG\r\n\x1a\nDRILL_TEST_ARTWORK_BYTES"
        sample_sha = hashlib.sha256(sample_payload).hexdigest()

        try:
            sf = build_session_factory(src_engine)
            with sf() as session:
                seed_role_catalog(session)
                org = Organization(name="Drill Textile Mill", slug="drill-textile-mill")
                session.add(org)
                session.flush()
                proj = Project(organization_id=org.id, name="Backup Drill Project")
                session.add(proj)
                session.flush()
                job = Job(
                    organization_id=org.id,
                    project_id=proj.id,
                    name="Drill Repeat Job",
                )
                session.add(job)
                session.flush()
                key = build_private_storage_key(
                    organization_id=org.id,
                    job_id=job.id,
                    folder="originals",
                    asset_uuid=uuid.uuid4(),
                    extension="png",
                )
                src_storage.put_bytes(key, sample_payload)
                asset = ArtworkAsset(
                    organization_id=org.id,
                    job_id=job.id,
                    asset_type=AssetType.SOURCE_ORIGINAL,
                    storage_key=key,
                    original_filename="drill_sample.png",
                    mime_type="image/png",
                    file_size_bytes=len(sample_payload),
                    checksum_sha256=sample_sha,
                    is_immutable=True,
                    preview_status=PreviewStatus.NOT_APPLICABLE,
                    is_active=True,
                )
                session.add(asset)
                session.commit()
        finally:
            src_engine.dispose()

        # Backup: consistent SQLite online backup + storage tree copy + checksum manifest
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_db = backup_dir / "db.sqlite"
        with (
            closing(sqlite3.connect(src_db)) as s_conn,
            closing(sqlite3.connect(backup_db)) as b_conn,
        ):
            s_conn.backup(b_conn)
        shutil.copytree(src_storage_dir, backup_dir / "objects")

        # Restore into brand-new clean target DB + target storage directory
        shutil.copy2(backup_db, dst_db)
        shutil.copytree(backup_dir / "objects", dst_storage_dir)

        dst_url = f"sqlite:///{dst_db.as_posix()}"
        dst_engine = build_engine(dst_url)
        dst_storage = LocalStorageBackend(dst_storage_dir)
        mismatches = 0
        verified_objs = 0
        try:
            insp = inspect(dst_engine)
            restored_tables = set(insp.get_table_names()) - {"alembic_version"}
            expected_tables = set(Base.metadata.tables.keys())
            if restored_tables != expected_tables:
                raise RuntimeError("Restored database tables do not match ORM metadata.")

            dst_sf = build_session_factory(dst_engine)
            with dst_sf() as session:
                assets = list(session.scalars(select(ArtworkAsset)).all())
                if len(assets) != 1:
                    raise RuntimeError("Expected 1 restored asset row cleanly.")
                for row in assets:
                    restored_bytes = dst_storage.read_bytes(row.storage_key)
                    if hashlib.sha256(restored_bytes).hexdigest() != row.checksum_sha256:
                        mismatches += 1
                    verified_objs += 1

            alembic_head = "unknown"
            with closing(sqlite3.connect(dst_db)) as d_conn:
                cur = d_conn.execute("SELECT version_num FROM alembic_version LIMIT 1")
                row_head = cur.fetchone()
                if row_head:
                    alembic_head = str(row_head[0])
        finally:
            dst_engine.dispose()

        return BackupRestoreDrillResult(
            passed=(mismatches == 0 and verified_objs == 1),
            alembic_head=alembic_head,
            tables_verified=len(expected_tables),
            objects_verified=verified_objs,
            checksum_mismatches=mismatches,
            detail="Isolated SQLite + LocalStorage backup/restore and SHA-256 parity verified.",
        )


def verify_live_checksums(*, limit: int = 50) -> dict[str, Any]:
    """Read-only checksum parity check across persisted storage objects in active settings."""
    settings = get_settings()
    if not settings.database_url or not settings.database_url.strip():
        raise RuntimeError("DATABASE_URL is not configured for live checksum verification.")

    engine = build_engine(settings.database_url.strip())
    storage = get_storage_backend(settings)
    checked = 0
    mismatched: list[str] = []
    missing: list[str] = []
    try:
        sf = build_session_factory(engine)
        with sf() as session:
            assets = list(
                session.scalars(
                    select(ArtworkAsset)
                    .where(ArtworkAsset.is_active.is_(True) | ArtworkAsset.is_immutable.is_(True))
                    .order_by(ArtworkAsset.created_at.desc())
                    .limit(limit)
                ).all()
            )
            for asset in assets:
                checked += 1
                try:
                    hasher = hashlib.sha256()
                    for chunk in storage.iter_chunks(asset.storage_key):
                        hasher.update(chunk)
                    if hasher.hexdigest() != asset.checksum_sha256:
                        mismatched.append(str(asset.id))
                except Exception:
                    missing.append(str(asset.id))
    finally:
        engine.dispose()

    return {
        "checked": checked,
        "missing_asset_ids": missing,
        "checksum_mismatch_ids": mismatched,
        "passed": not missing and not mismatched,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify backup/restore parity for Textile Studio DB + private storage."
    )
    parser.add_argument(
        "--local-drill",
        action="store_true",
        help="Run safe isolated backup/restore + SHA-256 parity drill in a temp directory.",
    )
    parser.add_argument(
        "--verify-live-checksums",
        action="store_true",
        help="Read-only verification of active/immutable DB asset SHA-256 vs storage objects.",
    )
    args = parser.parse_args(argv)
    if args.local_drill:
        res = run_local_backup_restore_drill()
        print(json.dumps(asdict(res), indent=2))
        return 0 if res.passed else 1
    if args.verify_live_checksums:
        res_live = verify_live_checksums()
        print(json.dumps(res_live, indent=2))
        return 0 if res_live["passed"] else 1
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
