"""0014_2_0_phase5_3_root_cause

Revision ID: 0014_2_0_phase5_3
Revises: 0013_2_0_phase5_2
Create Date: 2026-12-22 22:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0014_2_0_phase5_3"
down_revision: Union[str, None] = "0013_2_0_phase5_2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_JSONB = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "root_cause_candidates",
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
        sa.Column(
            "correlation_group_id",
            sa.String(length=36),
            sa.ForeignKey("correlation_groups.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("candidate_key", sa.String(length=64), nullable=False),
        sa.Column("candidate_type", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="proposed"),
        sa.Column(
            "verification_status",
            sa.String(length=32),
            nullable=False,
            server_default="unverified",
        ),
        sa.Column("confidence_score", sa.Float(), nullable=False),
        sa.Column("confidence_tier", sa.String(length=16), nullable=False),
        sa.Column("confidence_method", sa.String(length=64), nullable=False),
        sa.Column("confidence_factors_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("reasoning_summary", sa.Text(), nullable=False),
        sa.Column("evidence_chain_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("alternative_hypotheses_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("causal_graph_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("missing_evidence_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("limitations", sa.Text(), nullable=False),
        sa.Column("rule_id", sa.String(length=64), nullable=False),
        sa.Column("rule_version", sa.String(length=32), nullable=False),
        sa.Column("correlation_group_ids_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("supporting_evidence_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("contradicting_evidence_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("metadata_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("last_evaluated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "repository_id",
            "snapshot_id",
            "candidate_key",
            name="uq_rca_candidate_identity",
        ),
    )
    op.create_index(
        "ix_rca_cand_repo_snap_status",
        "root_cause_candidates",
        ["repository_id", "snapshot_id", "status"],
    )
    op.create_index(
        "ix_rca_cand_repo_snap_type",
        "root_cause_candidates",
        ["repository_id", "snapshot_id", "candidate_type"],
    )
    op.create_index(
        "ix_rca_cand_repo_snap_verif",
        "root_cause_candidates",
        ["repository_id", "snapshot_id", "verification_status"],
    )
    op.create_index(
        "ix_rca_cand_corr_group",
        "root_cause_candidates",
        ["correlation_group_id"],
    )
    op.create_index(
        "ix_rca_cand_intel_run",
        "root_cause_candidates",
        ["intelligence_run_id"],
    )

    op.create_table(
        "root_cause_evidence",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "root_cause_candidate_id",
            sa.String(length=36),
            sa.ForeignKey("root_cause_candidates.id", ondelete="CASCADE"),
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
            sa.ForeignKey("intelligence_entities.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("evidence_role", sa.String(length=32), nullable=False),
        sa.Column("support_strength", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("is_independent", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("provenance_reference_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "root_cause_candidate_id",
            "evidence_id",
            "evidence_role",
            name="uq_rca_cand_evidence_role",
        ),
    )
    op.create_index(
        "ix_rca_ev_candidate",
        "root_cause_evidence",
        ["root_cause_candidate_id"],
    )
    op.create_index(
        "ix_rca_ev_evidence",
        "root_cause_evidence",
        ["evidence_id"],
    )
    op.create_index(
        "ix_rca_ev_entity",
        "root_cause_evidence",
        ["entity_id"],
    )
    op.create_index(
        "ix_rca_ev_repo_snap",
        "root_cause_evidence",
        ["repository_id", "snapshot_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_rca_ev_repo_snap", table_name="root_cause_evidence")
    op.drop_index("ix_rca_ev_entity", table_name="root_cause_evidence")
    op.drop_index("ix_rca_ev_evidence", table_name="root_cause_evidence")
    op.drop_index("ix_rca_ev_candidate", table_name="root_cause_evidence")
    op.drop_table("root_cause_evidence")

    op.drop_index("ix_rca_cand_intel_run", table_name="root_cause_candidates")
    op.drop_index("ix_rca_cand_corr_group", table_name="root_cause_candidates")
    op.drop_index("ix_rca_cand_repo_snap_verif", table_name="root_cause_candidates")
    op.drop_index("ix_rca_cand_repo_snap_type", table_name="root_cause_candidates")
    op.drop_index("ix_rca_cand_repo_snap_status", table_name="root_cause_candidates")
    op.drop_table("root_cause_candidates")
