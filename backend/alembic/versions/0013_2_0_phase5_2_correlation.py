"""0013_2_0_phase5_2_correlation

Revision ID: 0013_2_0_phase5_2
Revises: 0012_2_0_phase5_1
Create Date: 2026-12-21 22:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0013_2_0_phase5_2"
down_revision: Union[str, None] = "0012_2_0_phase5_1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_JSONB = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "correlation_groups",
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
            nullable=False,
        ),
        sa.Column(
            "intelligence_run_id",
            sa.String(length=36),
            sa.ForeignKey("repository_intelligence_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("correlation_key", sa.String(length=64), nullable=False),
        sa.Column("correlation_type", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("is_contextual", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("confidence_tier", sa.String(length=16), nullable=False),
        sa.Column("confidence_method", sa.String(length=64), nullable=False),
        sa.Column("confidence_factors_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("limitations", sa.Text(), nullable=False),
        sa.Column("rule_id", sa.String(length=64), nullable=False),
        sa.Column("rule_version", sa.String(length=32), nullable=False),
        sa.Column("source_engines_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("evidence_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("entity_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("metadata_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("last_evaluated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "repository_id",
            "snapshot_id",
            "correlation_key",
            name="uq_corr_group_identity",
        ),
    )
    op.create_index(
        "ix_corr_groups_repo_snap_status",
        "correlation_groups",
        ["repository_id", "snapshot_id", "status"],
    )
    op.create_index(
        "ix_corr_groups_repo_snap_type",
        "correlation_groups",
        ["repository_id", "snapshot_id", "correlation_type"],
    )
    op.create_index(
        "ix_corr_groups_rule",
        "correlation_groups",
        ["rule_id", "rule_version"],
    )
    op.create_index(
        "ix_corr_groups_intel_run",
        "correlation_groups",
        ["intelligence_run_id"],
    )

    op.create_table(
        "correlation_memberships",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "correlation_group_id",
            sa.String(length=36),
            sa.ForeignKey("correlation_groups.id", ondelete="CASCADE"),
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
        sa.Column("relationship_role", sa.String(length=64), nullable=False),
        sa.Column("relationship_explanation", sa.Text(), nullable=False),
        sa.Column("provenance_reference_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "correlation_group_id",
            "evidence_id",
            "entity_id",
            "relationship_role",
            name="uq_corr_membership_edge",
        ),
    )
    op.create_index(
        "ix_corr_memberships_group",
        "correlation_memberships",
        ["correlation_group_id"],
    )
    op.create_index(
        "ix_corr_memberships_evidence",
        "correlation_memberships",
        ["evidence_id"],
    )
    op.create_index(
        "ix_corr_memberships_entity",
        "correlation_memberships",
        ["entity_id"],
    )
    op.create_index(
        "ix_corr_memberships_repo_snap",
        "correlation_memberships",
        ["repository_id", "snapshot_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_corr_memberships_repo_snap", table_name="correlation_memberships")
    op.drop_index("ix_corr_memberships_entity", table_name="correlation_memberships")
    op.drop_index("ix_corr_memberships_evidence", table_name="correlation_memberships")
    op.drop_index("ix_corr_memberships_group", table_name="correlation_memberships")
    op.drop_table("correlation_memberships")

    op.drop_index("ix_corr_groups_intel_run", table_name="correlation_groups")
    op.drop_index("ix_corr_groups_rule", table_name="correlation_groups")
    op.drop_index("ix_corr_groups_repo_snap_type", table_name="correlation_groups")
    op.drop_index("ix_corr_groups_repo_snap_status", table_name="correlation_groups")
    op.drop_table("correlation_groups")
