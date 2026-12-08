"""Tests for ORM relationships, tenant isolation constraints, cascades, and dev seed safety."""

from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import LargeBinary, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.enums import (
    AnalysisMode,
    ApprovalDecision,
    AssetType,
    AuditAction,
    AuditOutcome,
    EditOperationType,
    ExportFormat,
    JobStatus,
    MaskRepresentation,
    OrgRole,
    PreflightStatus,
    ProcessingStatus,
    ProcessingTaskType,
    RevisionStatus,
)
from app.db.seed import seed_development_workspace, seed_role_catalog
from app.db.session import build_engine, build_session_factory
from app.models import (
    Approval,
    ArtworkAsset,
    AuditEvent,
    Base,
    EditOperation,
    Export,
    Job,
    Organization,
    OrganizationMembership,
    Palette,
    PaletteEntry,
    Plate,
    PreflightReport,
    ProcessingRun,
    Project,
    Revision,
    Role,
    SeparationSet,
    User,
)

_DUMMY_SHA256 = "a" * 64


@pytest.fixture()
def db_session(tmp_path: Path) -> Session:
    db_file = tmp_path / "models_test.db"
    engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(engine)
    session_factory = build_session_factory(engine)
    with session_factory() as session:
        seed_role_catalog(session)
        session.commit()
        yield session
    engine.dispose()


def _create_org_with_user(
    session: Session, *, slug: str, email: str, role_key: OrgRole = OrgRole.OWNER_ADMIN
) -> tuple[Organization, User]:
    org = Organization(name=f"Org {slug}", slug=slug)
    user = User(email=email, full_name=f"User {slug}")
    role = session.scalar(select(Role).where(Role.key == role_key))
    assert role is not None
    session.add_all([org, user])
    session.flush()
    session.add(OrganizationMembership(organization_id=org.id, user_id=user.id, role_id=role.id))
    session.commit()
    return org, user


def test_full_domain_relationship_graph(db_session: Session) -> None:
    org, user = _create_org_with_user(db_session, slug="alpha", email="a@example.com")

    project = Project(organization_id=org.id, name="Floral Print", created_by_id=user.id)
    db_session.add(project)
    db_session.flush()

    job = Job(
        organization_id=org.id,
        project_id=project.id,
        name="Job 1",
        status=JobStatus.DRAFT,
        created_by_id=user.id,
    )
    db_session.add(job)
    db_session.flush()

    source_asset = ArtworkAsset(
        organization_id=org.id,
        job_id=job.id,
        asset_type=AssetType.SOURCE_ORIGINAL,
        storage_key=f"organizations/{org.id}/jobs/{job.id}/originals/src.png",
        original_filename="floral.png",
        mime_type="image/png",
        file_size_bytes=1024,
        width=100,
        height=100,
        colour_mode="RGB",
        has_alpha=False,
        checksum_sha256=_DUMMY_SHA256,
        created_by_id=user.id,
    )
    db_session.add(source_asset)
    db_session.flush()

    revision = Revision(
        organization_id=org.id,
        job_id=job.id,
        revision_number=1,
        source_asset_id=source_asset.id,
        source_checksum_sha256=_DUMMY_SHA256,
        status=RevisionStatus.DRAFT,
        created_by_id=user.id,
    )
    db_session.add(revision)
    db_session.flush()

    run = ProcessingRun(
        organization_id=org.id,
        job_id=job.id,
        revision_id=revision.id,
        task_type=ProcessingTaskType.ANALYZE_PALETTE,
        status=ProcessingStatus.SUCCEEDED,
        algorithm_name="exact_palette",
        algorithm_version="1.0.0",
        idempotency_key="run-1",
        created_by_id=user.id,
    )
    db_session.add(run)
    db_session.flush()

    palette = Palette(
        organization_id=org.id,
        job_id=job.id,
        revision_id=revision.id,
        processing_run_id=run.id,
        analysis_mode=AnalysisMode.EXACT,
        total_pixels=10000,
    )
    db_session.add(palette)
    db_session.flush()

    entry = PaletteEntry(
        organization_id=org.id,
        palette_id=palette.id,
        entry_key="c1",
        display_name="Navy",
        hex_value="#18366F",
        rgb_r=24,
        rgb_g=54,
        rgb_b=111,
        pixel_count=5000,
        coverage_percent=50.0,
        origin_mode=AnalysisMode.EXACT,
    )
    db_session.add(entry)
    db_session.flush()

    sep_set = SeparationSet(
        organization_id=org.id,
        job_id=job.id,
        revision_id=revision.id,
        palette_id=palette.id,
        processing_run_id=run.id,
        canvas_width=100,
        canvas_height=100,
        mask_representation=MaskRepresentation.BINARY,
        algorithm_name="exact_masks",
        algorithm_version="1.0.0",
    )
    db_session.add(sep_set)
    db_session.flush()

    plate = Plate(
        organization_id=org.id,
        separation_set_id=sep_set.id,
        palette_entry_id=entry.id,
        name="Navy Plate",
        colour_hex="#18366F",
        rgb_r=24,
        rgb_g=54,
        rgb_b=111,
        canvas_width=100,
        canvas_height=100,
    )
    db_session.add(plate)
    db_session.flush()

    edit_op = EditOperation(
        organization_id=org.id,
        revision_id=revision.id,
        plate_id=plate.id,
        operation_type=EditOperationType.BRUSH,
        sequence_number=1,
        parameters_json={"size": 4},
        created_by_id=user.id,
    )
    preflight = PreflightReport(
        organization_id=org.id,
        job_id=job.id,
        revision_id=revision.id,
        overall_status=PreflightStatus.PASS,
        error_count=0,
        warning_count=0,
        has_blocking_errors=False,
        checks_json={"checks": []},
        created_by_id=user.id,
    )
    db_session.add_all([edit_op, preflight])
    db_session.flush()

    export = Export(
        organization_id=org.id,
        job_id=job.id,
        revision_id=revision.id,
        preflight_report_id=preflight.id,
        export_format=ExportFormat.ZIP_BUNDLE,
        status=ProcessingStatus.SUCCEEDED,
        created_by_id=user.id,
    )
    approval = Approval(
        organization_id=org.id,
        revision_id=revision.id,
        submitted_by_id=user.id,
        decision=ApprovalDecision.PENDING,
    )
    audit = AuditEvent(
        organization_id=org.id,
        actor_user_id=user.id,
        action=AuditAction.ARTWORK_UPLOADED,
        entity_type="artwork_asset",
        entity_id=source_asset.id,
        outcome=AuditOutcome.SUCCESS,
    )
    db_session.add_all([export, approval, audit])
    db_session.commit()

    assert len(org.projects) == 1
    assert len(project.jobs) == 1
    assert len(job.revisions) == 1
    assert len(palette.entries) == 1
    assert len(sep_set.plates) == 1
    assert len(revision.exports) == 1
    assert len(revision.approvals) == 1
    assert len(org.audit_events) == 1


def test_cross_tenant_composite_foreign_keys_block_leakage(db_session: Session) -> None:
    org_a, user_a = _create_org_with_user(db_session, slug="org-a", email="a@org.com")
    org_b, _ = _create_org_with_user(db_session, slug="org-b", email="b@org.com")

    proj_b = Project(organization_id=org_b.id, name="Org B Project")
    db_session.add(proj_b)
    db_session.commit()

    # Cross-tenant Job pointing org_a -> proj_b must fail at DB constraint level.
    bad_job = Job(
        organization_id=org_a.id,
        project_id=proj_b.id,
        name="Injected Cross-Tenant Job",
        created_by_id=user_a.id,
    )
    db_session.add(bad_job)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    # Valid job in org_b, then attempt cross-tenant Revision from org_a.
    job_b = Job(organization_id=org_b.id, project_id=proj_b.id, name="Job B")
    db_session.add(job_b)
    db_session.commit()

    bad_revision = Revision(organization_id=org_a.id, job_id=job_b.id, revision_number=1)
    db_session.add(bad_revision)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_check_unique_and_delete_constraints(db_session: Session) -> None:
    org, user = _create_org_with_user(db_session, slug="constraints", email="c@example.com")
    proj = Project(organization_id=org.id, name="P1")
    db_session.add(proj)
    db_session.flush()
    job = Job(organization_id=org.id, project_id=proj.id, name="J1")
    db_session.add(job)
    db_session.commit()

    # Negative file_size_bytes must fail CHECK constraint.
    bad_asset = ArtworkAsset(
        organization_id=org.id,
        job_id=job.id,
        asset_type=AssetType.SOURCE_ORIGINAL,
        storage_key="k1",
        original_filename="bad.png",
        mime_type="image/png",
        file_size_bytes=0,
        checksum_sha256=_DUMMY_SHA256,
    )
    db_session.add(bad_asset)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    # Export restricts deletion of its referenced Revision.
    proj = Project(organization_id=org.id, name="P2")
    db_session.add(proj)
    db_session.flush()
    job = Job(organization_id=org.id, project_id=proj.id, name="J2")
    db_session.add(job)
    db_session.flush()
    rev = Revision(organization_id=org.id, job_id=job.id, revision_number=1)
    db_session.add(rev)
    db_session.flush()
    export = Export(
        organization_id=org.id,
        job_id=job.id,
        revision_id=rev.id,
        export_format=ExportFormat.PNG_PLATES,
        created_by_id=user.id,
    )
    db_session.add(export)
    db_session.commit()

    db_session.delete(rev)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_artwork_assets_table_has_no_binary_columns() -> None:
    for column in ArtworkAsset.__table__.columns:
        assert not isinstance(column.type, LargeBinary)


def test_development_seed_refuses_non_dev_and_is_idempotent(db_session: Session) -> None:
    with pytest.raises(PermissionError):
        seed_development_workspace(db_session, environment="production")
    with pytest.raises(PermissionError):
        seed_development_workspace(db_session, environment="staging")

    first = seed_development_workspace(db_session, environment="development")
    second = seed_development_workspace(db_session, environment="development")
    assert first == second

    orgs = db_session.scalars(select(Organization)).all()
    users = db_session.scalars(select(User)).all()
    assert len(orgs) == 1
    assert len(users) == 5


def test_timestamps_read_back_as_utc_aware_on_sqlite(db_session: Session) -> None:
    """SQLite drops the zone, so naive values would serialise as browser-local times."""
    org, user = _create_org_with_user(db_session, slug="tz-org", email="tz@example.com")
    db_session.expire_all()
    fresh = db_session.scalar(select(Organization).where(Organization.id == org.id))
    assert fresh is not None
    assert fresh.created_at.tzinfo is not None
    assert fresh.created_at.utcoffset() == timedelta(0)
    # A non-UTC aware value is stored as the same instant, not the same wall time.
    ist = timezone(timedelta(hours=5, minutes=30))
    fresh.created_at = datetime(2026, 12, 8, 19, 30, tzinfo=ist)
    db_session.commit()
    db_session.expire_all()
    again = db_session.scalar(select(Organization).where(Organization.id == org.id))
    assert again is not None
    assert again.created_at == datetime(2026, 12, 8, 14, 0, tzinfo=UTC)
    assert again.created_at.utcoffset() == timedelta(0)
