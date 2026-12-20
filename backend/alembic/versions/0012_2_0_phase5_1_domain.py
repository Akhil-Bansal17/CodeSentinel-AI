"""0012_2_0_phase5_1_domain

Revision ID: 0012_2_0_phase5_1
Revises: 0011_2_0_phase4
Create Date: 2026-12-20 20:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0012_2_0_phase5_1"
down_revision: Union[str, None] = "0011_2_0_phase4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_JSONB = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "intelligence_entities",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "repository_id",
            sa.String(length=36),
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "snapshot_id",
            sa.String(length=36),
            sa.ForeignKey("repository_snapshots.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "snapshot_scope_key",
            sa.String(length=36),
            nullable=False,
            server_default="__repository__",
        ),
        sa.Column("entity_type", sa.String(length=48), nullable=False),
        sa.Column("canonical_key", sa.String(length=512), nullable=False),
        sa.Column("display_name", sa.String(length=512), nullable=False),
        sa.Column("normalized_path", sa.String(length=1024), nullable=True),
        sa.Column("language", sa.String(length=64), nullable=True),
        sa.Column("metadata_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("source_reference_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "repository_id",
            "snapshot_scope_key",
            "entity_type",
            "canonical_key",
            name="uq_intel_entity_identity",
        ),
    )
    op.create_index(
        "ix_intel_entities_repo_snap",
        "intelligence_entities",
        ["repository_id", "snapshot_id"],
    )
    op.create_index(
        "ix_intel_entities_repo_snap_type",
        "intelligence_entities",
        ["repository_id", "snapshot_id", "entity_type"],
    )
    op.create_index(
        "ix_intel_entities_repo_path",
        "intelligence_entities",
        ["repository_id", "normalized_path"],
    )

    op.create_table(
        "intelligence_evidence",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("evidence_key", sa.String(length=64), nullable=False),
        sa.Column(
            "repository_id",
            sa.String(length=36),
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "snapshot_id",
            sa.String(length=36),
            sa.ForeignKey("repository_snapshots.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source_engine", sa.String(length=64), nullable=False),
        sa.Column("source_record_type", sa.String(length=64), nullable=False),
        sa.Column("source_record_id", sa.String(length=128), nullable=False),
        sa.Column("source_run_id", sa.String(length=36), nullable=True),
        sa.Column(
            "intelligence_run_id",
            sa.String(length=36),
            sa.ForeignKey("repository_intelligence_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "child_job_id",
            sa.String(length=36),
            sa.ForeignKey("jobs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("evidence_category", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("severity", sa.String(length=32), nullable=True),
        sa.Column("original_severity", sa.String(length=64), nullable=True),
        sa.Column("severity_mapping_rule", sa.String(length=64), nullable=True),
        sa.Column("location_json", _JSONB, nullable=True),
        sa.Column("metadata_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("provenance_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("source_created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("normalized_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("normalizer_version", sa.String(length=32), nullable=False),
        sa.Column("schema_version", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("evidence_key", name="uq_intel_evidence_key"),
    )
    op.create_index(
        "ix_intel_evidence_repo_snap",
        "intelligence_evidence",
        ["repository_id", "snapshot_id"],
    )
    op.create_index(
        "ix_intel_evidence_repo_snap_engine",
        "intelligence_evidence",
        ["repository_id", "snapshot_id", "source_engine"],
    )
    op.create_index(
        "ix_intel_evidence_repo_snap_cat",
        "intelligence_evidence",
        ["repository_id", "snapshot_id", "evidence_category"],
    )
    op.create_index(
        "ix_intel_evidence_source",
        "intelligence_evidence",
        ["source_engine", "source_record_id"],
    )
    op.create_index(
        "ix_intel_evidence_intel_run",
        "intelligence_evidence",
        ["intelligence_run_id"],
    )

    op.create_table(
        "intelligence_evidence_entities",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "evidence_id",
            sa.String(length=36),
            sa.ForeignKey("intelligence_evidence.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "entity_id",
            sa.String(length=36),
            sa.ForeignKey("intelligence_entities.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "repository_id",
            sa.String(length=36),
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "snapshot_id",
            sa.String(length=36),
            sa.ForeignKey("repository_snapshots.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("relationship_type", sa.String(length=64), nullable=False),
        sa.Column("source_reference_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("confidence", sa.String(length=32), nullable=True),
        sa.Column("metadata_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "evidence_id",
            "entity_id",
            "relationship_type",
            name="uq_intel_ev_entity_rel",
        ),
    )
    op.create_index(
        "ix_intel_ev_ent_entity_rel",
        "intelligence_evidence_entities",
        ["entity_id", "relationship_type"],
    )
    op.create_index(
        "ix_intel_ev_ent_evidence",
        "intelligence_evidence_entities",
        ["evidence_id"],
    )
    op.create_index(
        "ix_intel_ev_ent_repo_snap",
        "intelligence_evidence_entities",
        ["repository_id", "snapshot_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_intel_ev_ent_repo_snap", table_name="intelligence_evidence_entities")
    op.drop_index("ix_intel_ev_ent_evidence", table_name="intelligence_evidence_entities")
    op.drop_index("ix_intel_ev_ent_entity_rel", table_name="intelligence_evidence_entities")
    op.drop_table("intelligence_evidence_entities")

    op.drop_index("ix_intel_evidence_intel_run", table_name="intelligence_evidence")
    op.drop_index("ix_intel_evidence_source", table_name="intelligence_evidence")
    op.drop_index("ix_intel_evidence_repo_snap_cat", table_name="intelligence_evidence")
    op.drop_index("ix_intel_evidence_repo_snap_engine", table_name="intelligence_evidence")
    op.drop_index("ix_intel_evidence_repo_snap", table_name="intelligence_evidence")
    op.drop_table("intelligence_evidence")

    op.drop_index("ix_intel_entities_repo_path", table_name="intelligence_entities")
    op.drop_index("ix_intel_entities_repo_snap_type", table_name="intelligence_entities")
    op.drop_index("ix_intel_entities_repo_snap", table_name="intelligence_entities")
    op.drop_table("intelligence_entities")
