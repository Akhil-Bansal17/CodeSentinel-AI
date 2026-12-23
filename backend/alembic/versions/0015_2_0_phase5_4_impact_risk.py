"""0015_2_0_phase5_4_impact_risk

Revision ID: 0015_2_0_phase5_4
Revises: 0014_2_0_phase5_3
Create Date: 2026-12-23 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0015_2_0_phase5_4"
down_revision: Union[str, None] = "0014_2_0_phase5_3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_JSONB = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")


def upgrade() -> None:
    op.create_table(
        "impact_analyses",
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
            "intelligence_run_id",
            sa.String(length=36),
            sa.ForeignKey("repository_intelligence_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("impact_key", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("primary_classification", sa.String(length=32), nullable=False),
        sa.Column("direct_entity_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("indirect_entity_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("contextual_entity_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("unknown_entity_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("affected_files_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("affected_symbols_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("affected_modules_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("affected_packages_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("affected_dependencies_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_propagation_depth", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("evidence_coverage_ratio", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("path_reliability_score", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("blast_radius_summary_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("impact_paths_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("limitations", sa.Text(), nullable=False),
        sa.Column("methodology_version", sa.String(length=64), nullable=False),
        sa.Column("metadata_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("last_evaluated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "repository_id",
            "snapshot_id",
            "impact_key",
            name="uq_impact_analysis_identity",
        ),
    )
    op.create_index("ix_impact_repo_snap_status", "impact_analyses", ["repository_id", "snapshot_id", "status"])
    op.create_index("ix_impact_repo_snap_class", "impact_analyses", ["repository_id", "snapshot_id", "primary_classification"])
    op.create_index("ix_impact_root_cause", "impact_analyses", ["root_cause_candidate_id"])
    op.create_index("ix_impact_intel_run", "impact_analyses", ["intelligence_run_id"])

    op.create_table(
        "impact_nodes",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "impact_analysis_id",
            sa.String(length=36),
            sa.ForeignKey("impact_analyses.id", ondelete="CASCADE"),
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
            "entity_id",
            sa.String(length=36),
            sa.ForeignKey("intelligence_entities.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("node_key", sa.String(length=64), nullable=False),
        sa.Column("entity_type", sa.String(length=48), nullable=False),
        sa.Column("entity_display_name", sa.String(length=512), nullable=False),
        sa.Column("entity_canonical_key", sa.String(length=512), nullable=False),
        sa.Column("normalized_path", sa.String(length=1024), nullable=True),
        sa.Column("impact_classification", sa.String(length=32), nullable=False),
        sa.Column("relationship_classification", sa.String(length=32), nullable=False),
        sa.Column("propagation_depth", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_verified_reach", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("path_reliability", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("supporting_evidence_ids_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("propagation_path_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("impact_analysis_id", "node_key", name="uq_impact_node_identity"),
    )
    op.create_index("ix_impact_nodes_analysis", "impact_nodes", ["impact_analysis_id"])
    op.create_index("ix_impact_nodes_repo_snap_type", "impact_nodes", ["repository_id", "snapshot_id", "entity_type"])
    op.create_index("ix_impact_nodes_repo_snap_class", "impact_nodes", ["repository_id", "snapshot_id", "impact_classification"])
    op.create_index("ix_impact_nodes_entity", "impact_nodes", ["entity_id"])

    op.create_table(
        "risk_assessments",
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
            "intelligence_run_id",
            sa.String(length=36),
            sa.ForeignKey("repository_intelligence_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("risk_key", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="active"),
        sa.Column("risk_tier", sa.String(length=16), nullable=False),
        sa.Column("risk_magnitude_score", sa.Float(), nullable=True),
        sa.Column("risk_confidence_score", sa.Float(), nullable=False),
        sa.Column("confidence_tier", sa.String(length=16), nullable=False),
        sa.Column("priority_rank", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("priority_score", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("candidate_type", sa.String(length=64), nullable=False),
        sa.Column("verification_status", sa.String(length=32), nullable=False),
        sa.Column("source_max_severity", sa.String(length=16), nullable=True),
        sa.Column("competing_hypotheses_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("contributing_factors_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("supporting_evidence_ids_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("contradicting_evidence_ids_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("missing_information_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("limitations", sa.Text(), nullable=False),
        sa.Column("methodology_version", sa.String(length=64), nullable=False),
        sa.Column("metadata_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("last_evaluated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "repository_id",
            "snapshot_id",
            "risk_key",
            name="uq_risk_assessment_identity",
        ),
    )
    op.create_index("ix_risk_repo_snap_status", "risk_assessments", ["repository_id", "snapshot_id", "status"])
    op.create_index("ix_risk_repo_snap_tier", "risk_assessments", ["repository_id", "snapshot_id", "risk_tier"])
    op.create_index("ix_risk_repo_snap_priority", "risk_assessments", ["repository_id", "snapshot_id", "priority_score"])
    op.create_index("ix_risk_repo_snap_verif", "risk_assessments", ["repository_id", "snapshot_id", "verification_status"])
    op.create_index("ix_risk_root_cause", "risk_assessments", ["root_cause_candidate_id"])
    op.create_index("ix_risk_impact", "risk_assessments", ["impact_analysis_id"])
    op.create_index("ix_risk_intel_run", "risk_assessments", ["intelligence_run_id"])


def downgrade() -> None:
    op.drop_index("ix_risk_intel_run", table_name="risk_assessments")
    op.drop_index("ix_risk_impact", table_name="risk_assessments")
    op.drop_index("ix_risk_root_cause", table_name="risk_assessments")
    op.drop_index("ix_risk_repo_snap_verif", table_name="risk_assessments")
    op.drop_index("ix_risk_repo_snap_priority", table_name="risk_assessments")
    op.drop_index("ix_risk_repo_snap_tier", table_name="risk_assessments")
    op.drop_index("ix_risk_repo_snap_status", table_name="risk_assessments")
    op.drop_table("risk_assessments")

    op.drop_index("ix_impact_nodes_entity", table_name="impact_nodes")
    op.drop_index("ix_impact_nodes_repo_snap_class", table_name="impact_nodes")
    op.drop_index("ix_impact_nodes_repo_snap_type", table_name="impact_nodes")
    op.drop_index("ix_impact_nodes_analysis", table_name="impact_nodes")
    op.drop_table("impact_nodes")

    op.drop_index("ix_impact_intel_run", table_name="impact_analyses")
    op.drop_index("ix_impact_root_cause", table_name="impact_analyses")
    op.drop_index("ix_impact_repo_snap_class", table_name="impact_analyses")
    op.drop_index("ix_impact_repo_snap_status", table_name="impact_analyses")
    op.drop_table("impact_analyses")
