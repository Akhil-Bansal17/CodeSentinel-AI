"""0016_2_0_phase5_5_decision

Revision ID: 0016_2_0_phase5_5
Revises: 0015_2_0_phase5_4
Create Date: 2026-12-24 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0016_2_0_phase5_5"
down_revision: Union[str, None] = "0015_2_0_phase5_4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_JSONB = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "engineering_decisions",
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
            "root_cause_candidate_id",
            sa.String(length=36),
            sa.ForeignKey("root_cause_candidates.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "impact_analysis_id",
            sa.String(length=36),
            sa.ForeignKey("impact_analyses.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "risk_assessment_id",
            sa.String(length=36),
            sa.ForeignKey("risk_assessments.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "intelligence_run_id",
            sa.String(length=36),
            sa.ForeignKey("repository_intelligence_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("decision_key", sa.String(length=64), nullable=False),
        sa.Column("decision_outcome", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("decision_reasons_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("supporting_evidence_ids_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("contradicting_evidence_ids_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("missing_information_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("uncertainty_factors_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("change_triggers_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("decision_factors_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("existing_remediation_context_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("confidence_score", sa.Float(), nullable=False),
        sa.Column("confidence_tier", sa.String(length=16), nullable=False),
        sa.Column("policy_id", sa.String(length=64), nullable=False),
        sa.Column("policy_version", sa.String(length=32), nullable=False),
        sa.Column(
            "actor_id",
            sa.String(length=128),
            nullable=False,
            server_default="system:decision_engine",
        ),
        sa.Column("actor_type", sa.String(length=32), nullable=False, server_default="system"),
        sa.Column("priority_rank", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("metadata_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("last_evaluated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "repository_id",
            "snapshot_id",
            "decision_key",
            name="uq_eng_decision_identity",
        ),
    )
    op.create_index(
        "ix_eng_dec_repo_snap_status",
        "engineering_decisions",
        ["repository_id", "snapshot_id", "status"],
    )
    op.create_index(
        "ix_eng_dec_repo_snap_outcome",
        "engineering_decisions",
        ["repository_id", "snapshot_id", "decision_outcome"],
    )
    op.create_index(
        "ix_eng_dec_repo_snap_policy",
        "engineering_decisions",
        ["repository_id", "snapshot_id", "policy_id", "policy_version"],
    )
    op.create_index(
        "ix_eng_dec_root_cause",
        "engineering_decisions",
        ["root_cause_candidate_id"],
    )
    op.create_index(
        "ix_eng_dec_risk",
        "engineering_decisions",
        ["risk_assessment_id"],
    )
    op.create_index(
        "ix_eng_dec_impact",
        "engineering_decisions",
        ["impact_analysis_id"],
    )
    op.create_index(
        "ix_eng_dec_intel_run",
        "engineering_decisions",
        ["intelligence_run_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_eng_dec_intel_run", table_name="engineering_decisions")
    op.drop_index("ix_eng_dec_impact", table_name="engineering_decisions")
    op.drop_index("ix_eng_dec_risk", table_name="engineering_decisions")
    op.drop_index("ix_eng_dec_root_cause", table_name="engineering_decisions")
    op.drop_index("ix_eng_dec_repo_snap_policy", table_name="engineering_decisions")
    op.drop_index("ix_eng_dec_repo_snap_outcome", table_name="engineering_decisions")
    op.drop_index("ix_eng_dec_repo_snap_status", table_name="engineering_decisions")
    op.drop_table("engineering_decisions")
