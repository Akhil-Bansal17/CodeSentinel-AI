"""0017_2_0_phase5_5_2_remediation_strategy

Revision ID: 0017_2_0_phase5_5_2
Revises: 0016_2_0_phase5_5
Create Date: 2026-12-26 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0017_2_0_phase5_5_2"
down_revision: Union[str, None] = "0016_2_0_phase5_5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_JSONB = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "remediation_strategies",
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
            "engineering_decision_id",
            sa.String(length=36),
            sa.ForeignKey("engineering_decisions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "root_cause_candidate_id",
            sa.String(length=36),
            sa.ForeignKey("root_cause_candidates.id", ondelete="SET NULL"),
            nullable=True,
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
        sa.Column("strategy_key", sa.String(length=64), nullable=False),
        sa.Column("strategy_code", sa.String(length=64), nullable=False),
        sa.Column("strategy_category", sa.String(length=48), nullable=False),
        sa.Column("eligibility_tier", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column(
            "selection_status",
            sa.String(length=32),
            nullable=False,
            server_default="candidate",
        ),
        sa.Column("selection_group_key", sa.String(length=128), nullable=False),
        sa.Column("recommendation_rank", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "is_primary_recommendation",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "requires_code_modification",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("technical_description", sa.Text(), nullable=False),
        sa.Column("proposed_approach", sa.Text(), nullable=False),
        sa.Column("expected_outcome", sa.Text(), nullable=False),
        sa.Column("scope_tier", sa.String(length=32), nullable=False),
        sa.Column("suitability_tier", sa.String(length=32), nullable=False),
        sa.Column("complexity_tier", sa.String(length=32), nullable=False),
        sa.Column("regression_risk_tier", sa.String(length=32), nullable=False),
        sa.Column("reversibility_tier", sa.String(length=32), nullable=False),
        sa.Column("confidence_score", sa.Float(), nullable=False),
        sa.Column("confidence_tier", sa.String(length=16), nullable=False),
        sa.Column("evaluation_dimensions_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("evaluation_explanation_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("supporting_evidence_ids_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("contradicting_evidence_ids_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("affected_components_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("assumptions_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("preconditions_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("technical_risks_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("uncertainty_factors_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("missing_information_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("validation_requirements_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("alternatives_comparison_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("rejection_reasons_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("rejection_explanation", sa.Text(), nullable=True),
        sa.Column("phase7_compatibility_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("metadata_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("policy_id", sa.String(length=64), nullable=False),
        sa.Column("policy_version", sa.String(length=32), nullable=False),
        sa.Column("taxonomy_version", sa.String(length=32), nullable=False),
        sa.Column(
            "actor_id",
            sa.String(length=128),
            nullable=False,
            server_default="system:strategy_engine",
        ),
        sa.Column("actor_type", sa.String(length=32), nullable=False, server_default="system"),
        sa.Column("selection_actor_id", sa.String(length=128), nullable=True),
        sa.Column("selection_actor_type", sa.String(length=32), nullable=True),
        sa.Column("selected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("selection_rationale", sa.Text(), nullable=True),
        sa.Column("human_rejected_actor_id", sa.String(length=128), nullable=True),
        sa.Column("human_rejected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("human_rejection_reason", sa.Text(), nullable=True),
        sa.Column(
            "superseded_by_strategy_id",
            sa.String(length=36),
            sa.ForeignKey("remediation_strategies.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("supersession_reason", sa.Text(), nullable=True),
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_evaluated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "repository_id",
            "snapshot_id",
            "strategy_key",
            name="uq_rem_strategy_identity",
        ),
        sa.CheckConstraint(
            "NOT (eligibility_tier = 'rejected_unsafe_or_unsupported' AND selection_status = 'selected')",
            name="ck_rem_strat_no_select_rejected",
        ),
    )
    op.create_index(
        "uq_rem_strat_active_selected_group",
        "remediation_strategies",
        ["repository_id", "snapshot_id", "selection_group_key"],
        unique=True,
        postgresql_where=sa.text("selection_status = 'selected' AND status = 'active'"),
        sqlite_where=sa.text("selection_status = 'selected' AND status = 'active'"),
    )
    op.create_index(
        "ix_rem_strat_repo_snap",
        "remediation_strategies",
        ["repository_id", "snapshot_id"],
    )
    op.create_index(
        "ix_rem_strat_decision",
        "remediation_strategies",
        ["engineering_decision_id"],
    )
    op.create_index(
        "ix_rem_strat_root_cause",
        "remediation_strategies",
        ["root_cause_candidate_id"],
    )
    op.create_index(
        "ix_rem_strat_code",
        "remediation_strategies",
        ["strategy_code"],
    )
    op.create_index(
        "ix_rem_strat_elig_status",
        "remediation_strategies",
        ["repository_id", "snapshot_id", "eligibility_tier", "status"],
    )
    op.create_index(
        "ix_rem_strat_sel_group",
        "remediation_strategies",
        ["repository_id", "snapshot_id", "selection_group_key", "selection_status"],
    )
    op.create_index(
        "ix_rem_strat_policy",
        "remediation_strategies",
        ["repository_id", "snapshot_id", "policy_id", "policy_version"],
    )


def downgrade() -> None:
    op.drop_index("ix_rem_strat_policy", table_name="remediation_strategies")
    op.drop_index("ix_rem_strat_sel_group", table_name="remediation_strategies")
    op.drop_index("ix_rem_strat_elig_status", table_name="remediation_strategies")
    op.drop_index("ix_rem_strat_code", table_name="remediation_strategies")
    op.drop_index("ix_rem_strat_root_cause", table_name="remediation_strategies")
    op.drop_index("ix_rem_strat_decision", table_name="remediation_strategies")
    op.drop_index("ix_rem_strat_repo_snap", table_name="remediation_strategies")
    op.drop_index("uq_rem_strat_active_selected_group", table_name="remediation_strategies")
    op.drop_table("remediation_strategies")
