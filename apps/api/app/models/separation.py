"""Separation set, plate metadata, and authoritative edit operation models."""

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.enums import EditOperationType, MaskRepresentation
from app.db.base import Base, JSONDict, TimestampMixin, UUIDPrimaryKeyMixin, str_enum

if TYPE_CHECKING:
    from app.models.identity import User
    from app.models.processing import Palette, PaletteEntry, ProcessingRun, Revision
    from app.models.workspace import ArtworkAsset, Job


class SeparationSet(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Collection of aligned colour masks/plates generated together for a revision."""

    __tablename__ = "separation_sets"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "job_id"],
            ["jobs.organization_id", "jobs.id"],
            name="fk_separation_sets_org_job",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["organization_id", "revision_id"],
            ["revisions.organization_id", "revisions.id"],
            name="fk_separation_sets_org_revision",
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "id", name="uq_separation_sets_org_id_id"),
        CheckConstraint("canvas_width > 0", name="canvas_width_positive"),
        CheckConstraint("canvas_height > 0", name="canvas_height_positive"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    job_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
        index=True,
    )
    revision_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
        index=True,
    )
    palette_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("palettes.id", ondelete="SET NULL"),
        nullable=True,
    )
    processing_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("processing_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    composite_preview_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("artwork_assets.id", ondelete="SET NULL"),
        nullable=True,
    )
    canvas_width: Mapped[int] = mapped_column(Integer, nullable=False)
    canvas_height: Mapped[int] = mapped_column(Integer, nullable=False)
    origin_x: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    origin_y: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    mask_representation: Mapped[MaskRepresentation] = mapped_column(
        str_enum(MaskRepresentation, length=32),
        nullable=False,
        default=MaskRepresentation.BINARY,
    )
    algorithm_name: Mapped[str] = mapped_column(String(128), nullable=False)
    algorithm_version: Mapped[str] = mapped_column(String(64), nullable=False)
    settings_json: Mapped[dict[str, Any]] = mapped_column(JSONDict, nullable=False, default=dict)

    job: Mapped["Job"] = relationship(
        back_populates="separation_sets",
        foreign_keys=[organization_id, job_id],
        overlaps="assets,revisions,processing_runs,palettes,preflight_reports,exports,revision,separation_sets",
    )
    revision: Mapped["Revision"] = relationship(
        back_populates="separation_sets",
        foreign_keys=[organization_id, revision_id],
        overlaps="job,separation_sets,edit_operations,preflight_reports,exports,approvals",
    )
    palette: Mapped["Palette | None"] = relationship(foreign_keys=[palette_id])
    processing_run: Mapped["ProcessingRun | None"] = relationship(foreign_keys=[processing_run_id])
    composite_preview_asset: Mapped["ArtworkAsset | None"] = relationship(
        foreign_keys=[composite_preview_asset_id]
    )
    plates: Mapped[list["Plate"]] = relationship(
        back_populates="separation_set",
        foreign_keys="[Plate.organization_id, Plate.separation_set_id]",
        cascade="all, delete-orphan",
    )


class Plate(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Per-colour/channel plate metadata linking to an aligned mask asset in object storage."""

    __tablename__ = "plates"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "separation_set_id"],
            ["separation_sets.organization_id", "separation_sets.id"],
            name="fk_plates_org_sep_set",
            ondelete="CASCADE",
        ),
        UniqueConstraint("organization_id", "id", name="uq_plates_org_id_id"),
        CheckConstraint("canvas_width > 0", name="canvas_width_positive"),
        CheckConstraint("canvas_height > 0", name="canvas_height_positive"),
        CheckConstraint("rgb_r >= 0 AND rgb_r <= 255", name="rgb_r_range"),
        CheckConstraint("rgb_g >= 0 AND rgb_g <= 255", name="rgb_g_range"),
        CheckConstraint("rgb_b >= 0 AND rgb_b <= 255", name="rgb_b_range"),
        Index("ix_plates_set_order", "separation_set_id", "sort_order"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    separation_set_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
        index=True,
    )
    palette_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("palette_entries.id", ondelete="SET NULL"),
        nullable=True,
    )
    mask_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("artwork_assets.id", ondelete="SET NULL"),
        nullable=True,
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    colour_hex: Mapped[str] = mapped_column(String(7), nullable=False)
    rgb_r: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    rgb_g: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    rgb_b: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    canvas_width: Mapped[int] = mapped_column(Integer, nullable=False)
    canvas_height: Mapped[int] = mapped_column(Integer, nullable=False)
    origin_x: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    origin_y: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_visible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    swatch_metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONDict, nullable=False, default=dict
    )

    separation_set: Mapped["SeparationSet"] = relationship(
        back_populates="plates",
        foreign_keys=[organization_id, separation_set_id],
    )
    palette_entry: Mapped["PaletteEntry | None"] = relationship(foreign_keys=[palette_entry_id])
    mask_asset: Mapped["ArtworkAsset | None"] = relationship(foreign_keys=[mask_asset_id])


class EditOperation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Ordered authoritative edit operation for revision history and undo/redo."""

    __tablename__ = "edit_operations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["organization_id", "revision_id"],
            ["revisions.organization_id", "revisions.id"],
            name="fk_edit_operations_org_revision",
            ondelete="CASCADE",
        ),
        UniqueConstraint("revision_id", "sequence_number", name="uq_edit_ops_rev_seq"),
        CheckConstraint("sequence_number >= 1", name="sequence_number_positive"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    revision_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
        index=True,
    )
    plate_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("plates.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    operation_type: Mapped[EditOperationType] = mapped_column(
        str_enum(EditOperationType, length=64),
        nullable=False,
    )
    sequence_number: Mapped[int] = mapped_column(Integer, nullable=False)
    is_undone: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    parameters_json: Mapped[dict[str, Any]] = mapped_column(JSONDict, nullable=False, default=dict)
    snapshot_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("artwork_assets.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    revision: Mapped["Revision"] = relationship(
        back_populates="edit_operations",
        foreign_keys=[organization_id, revision_id],
        overlaps="separation_sets,preflight_reports,exports,approvals",
    )
    plate: Mapped["Plate | None"] = relationship(foreign_keys=[plate_id])
    snapshot_asset: Mapped["ArtworkAsset | None"] = relationship(foreign_keys=[snapshot_asset_id])
    created_by: Mapped["User | None"] = relationship(foreign_keys=[created_by_id])
