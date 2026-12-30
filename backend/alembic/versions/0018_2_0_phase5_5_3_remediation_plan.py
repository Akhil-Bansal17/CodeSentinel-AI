"""0018_2_0_phase5_5_3_remediation_plan

Revision ID: 0018_2_0_phase5_5_3
Revises: 0017_2_0_phase5_5_2
Create Date: 2026-12-30 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0018_2_0_phase5_5_3"
down_revision: Union[str, None] = "0017_2_0_phase5_5_2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_JSONB = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")

_PLAN_STATUS_VALUES = (
    "'draft','blocked','ready_for_review','approved','in_progress',"
    "'stale','completed','failed','cancelled','superseded'"
)
_TASK_STATUS_VALUES = "'pending','in_progress','blocked','completed','cancelled','skipped'"
_GATE_STATUS_VALUES = "'pending','passed','failed','unavailable','skipped'"
_GATE_REQ_VALUES = "'required','conditional','recommended','unavailable'"
_DEP_TYPE_VALUES = "'blocking','conditional','soft_ordering'"
_PLAN_SCOPE_VALUES = "'single_decision','snapshot_bundle'"
_SEVERITY_VALUES = "'informational','warning','blocking'"


def upgrade() -> None:
    # 1. remediation_plans
    op.create_table(
        "remediation_plans",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "repository_id",
            sa.String(length=36),
            sa.ForeignKey("repositories.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "snapshot_id",
            sa.String(length=36),
            sa.ForeignKey("repository_snapshots.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("plan_family_key", sa.String(length=64), nullable=False),
        sa.Column("plan_identity_key", sa.String(length=64), nullable=False),
        sa.Column("plan_scope", sa.String(length=32), nullable=False),
        sa.Column("current_revision_number", sa.Integer(), nullable=False),
        sa.Column("current_revision_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("policy_id", sa.String(length=64), nullable=False),
        sa.Column("policy_version", sa.String(length=32), nullable=False),
        sa.Column("task_catalog_version", sa.String(length=32), nullable=False),
        sa.Column(
            "source_composition_metadata_json",
            _JSONB,
            nullable=False,
            server_default="{}",
        ),
        sa.Column(
            "actor_id",
            sa.String(length=128),
            nullable=False,
            server_default="system:plan_engine",
        ),
        sa.Column("actor_type", sa.String(length=32), nullable=False, server_default="system"),
        sa.Column(
            "execution_authorized",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "requires_human_approval",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column("version_number", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "superseded_by_plan_id",
            sa.String(length=36),
            sa.ForeignKey("remediation_plans.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("supersession_reason", sa.Text(), nullable=True),
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("repository_id", "snapshot_id", "plan_family_key", name="uq_rem_plan_family"),
        sa.UniqueConstraint("repository_id", "snapshot_id", "plan_identity_key", name="uq_rem_plan_identity"),
        sa.UniqueConstraint("id", "repository_id", "snapshot_id", name="uq_rem_plan_id_repo_snap"),
        sa.CheckConstraint(f"status IN ({_PLAN_STATUS_VALUES})", name="ck_rem_plan_status"),
        sa.CheckConstraint(f"plan_scope IN ({_PLAN_SCOPE_VALUES})", name="ck_rem_plan_scope"),
        sa.CheckConstraint("current_revision_number >= 1", name="ck_rem_plan_rev_pos"),
        sa.CheckConstraint("version_number >= 1", name="ck_rem_plan_ver_pos"),
        sa.CheckConstraint("execution_authorized = false", name="ck_rem_plan_no_auto_exec"),
    )
    op.create_index("ix_rem_plan_repo_snap_status", "remediation_plans", ["repository_id", "snapshot_id", "status"])
    op.create_index("ix_rem_plan_current_rev", "remediation_plans", ["current_revision_id"])

    # 2. remediation_plan_revisions
    op.create_table(
        "remediation_plan_revisions",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("plan_id", sa.String(length=36), nullable=False),
        sa.Column("repository_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("revision_number", sa.Integer(), nullable=False),
        sa.Column("revision_identity_key", sa.String(length=64), nullable=False),
        sa.Column("specification_digest", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "previous_revision_id",
            sa.String(length=36),
            sa.ForeignKey("remediation_plan_revisions.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("revision_reason", sa.Text(), nullable=False),
        sa.Column("composition_input_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("decision_refs_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("strategy_refs_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("task_spec_snapshot_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("dependency_spec_snapshot_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("validation_requirements_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("conflict_findings_snapshot_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("readiness_findings_snapshot_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("readiness_summary_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("dag_waves_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("policy_id", sa.String(length=64), nullable=False),
        sa.Column("policy_version", sa.String(length=32), nullable=False),
        sa.Column("task_catalog_version", sa.String(length=32), nullable=False),
        sa.Column("actor_id", sa.String(length=128), nullable=False),
        sa.Column("actor_type", sa.String(length=32), nullable=False),
        sa.Column(
            "superseded_by_revision_id",
            sa.String(length=36),
            sa.ForeignKey("remediation_plan_revisions.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version_number", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["plan_id", "repository_id", "snapshot_id"],
            [
                "remediation_plans.id",
                "remediation_plans.repository_id",
                "remediation_plans.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_rev_plan_scope",
        ),
        sa.UniqueConstraint("plan_id", "revision_number", name="uq_rem_plan_rev_num"),
        sa.UniqueConstraint("repository_id", "snapshot_id", "revision_identity_key", name="uq_rem_plan_rev_identity"),
        sa.UniqueConstraint("id", "repository_id", "snapshot_id", name="uq_rem_plan_rev_id_repo_snap"),
        sa.CheckConstraint("revision_number >= 1", name="ck_rem_plan_rev_num_pos"),
        sa.CheckConstraint("version_number >= 1", name="ck_rem_plan_rev_ver_pos"),
        sa.CheckConstraint(f"status IN ({_PLAN_STATUS_VALUES})", name="ck_rem_plan_rev_status"),
    )
    op.create_index(
        "uq_rem_plan_single_current_rev",
        "remediation_plan_revisions",
        ["plan_id"],
        unique=True,
        postgresql_where=sa.text("is_current = true"),
        sqlite_where=sa.text("is_current = 1"),
    )
    op.create_index("ix_rem_plan_rev_plan_cur", "remediation_plan_revisions", ["plan_id", "is_current"])

    # 3. remediation_plan_decisions
    op.create_table(
        "remediation_plan_decisions",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("plan_revision_id", sa.String(length=36), nullable=False),
        sa.Column("plan_id", sa.String(length=36), nullable=False),
        sa.Column("repository_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column(
            "engineering_decision_id",
            sa.String(length=36),
            sa.ForeignKey("engineering_decisions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("decision_outcome", sa.String(length=32), nullable=False),
        sa.Column("provenance_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["plan_revision_id", "repository_id", "snapshot_id"],
            [
                "remediation_plan_revisions.id",
                "remediation_plan_revisions.repository_id",
                "remediation_plan_revisions.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_dec_rev_scope",
        ),
        sa.ForeignKeyConstraint(
            ["plan_id", "repository_id", "snapshot_id"],
            [
                "remediation_plans.id",
                "remediation_plans.repository_id",
                "remediation_plans.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_dec_plan_scope",
        ),
        sa.UniqueConstraint("plan_revision_id", "engineering_decision_id", name="uq_rem_plan_rev_decision"),
    )
    op.create_index("ix_rem_plan_dec_eng_dec", "remediation_plan_decisions", ["engineering_decision_id"])

    # 4. remediation_plan_strategies
    op.create_table(
        "remediation_plan_strategies",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("plan_revision_id", sa.String(length=36), nullable=False),
        sa.Column("plan_id", sa.String(length=36), nullable=False),
        sa.Column("repository_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column(
            "remediation_strategy_id",
            sa.String(length=36),
            sa.ForeignKey("remediation_strategies.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "engineering_decision_id",
            sa.String(length=36),
            sa.ForeignKey("engineering_decisions.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("strategy_key", sa.String(length=64), nullable=False),
        sa.Column("strategy_code", sa.String(length=64), nullable=False),
        sa.Column("strategy_category", sa.String(length=48), nullable=False),
        sa.Column("strategy_policy_version", sa.String(length=32), nullable=False),
        sa.Column("provenance_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("contribution_metadata_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["plan_revision_id", "repository_id", "snapshot_id"],
            [
                "remediation_plan_revisions.id",
                "remediation_plan_revisions.repository_id",
                "remediation_plan_revisions.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_strat_rev_scope",
        ),
        sa.ForeignKeyConstraint(
            ["plan_id", "repository_id", "snapshot_id"],
            [
                "remediation_plans.id",
                "remediation_plans.repository_id",
                "remediation_plans.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_strat_plan_scope",
        ),
        sa.UniqueConstraint("plan_revision_id", "remediation_strategy_id", name="uq_rem_plan_rev_strategy"),
    )
    op.create_index("ix_rem_plan_strat_ref", "remediation_plan_strategies", ["remediation_strategy_id"])

    # 5. remediation_plan_tasks
    op.create_table(
        "remediation_plan_tasks",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("plan_revision_id", sa.String(length=36), nullable=False),
        sa.Column("plan_id", sa.String(length=36), nullable=False),
        sa.Column("repository_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("task_key", sa.String(length=64), nullable=False),
        sa.Column("task_type", sa.String(length=48), nullable=False),
        sa.Column("template_code", sa.String(length=64), nullable=False),
        sa.Column("consolidation_key", sa.String(length=256), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("target_component", sa.String(length=512), nullable=False),
        sa.Column("target_file_path", sa.String(length=1024), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("sequence_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("dag_wave", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_blocking", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("completion_criteria_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("completion_evidence_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("rollback_spec_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("consolidation_metadata_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("source_strategy_ids_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("source_decision_ids_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("evidence_refs_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("metadata_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column(
            "carried_over_from_revision_id",
            sa.String(length=36),
            sa.ForeignKey("remediation_plan_revisions.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column(
            "carried_over_from_task_id",
            sa.String(length=36),
            sa.ForeignKey("remediation_plan_tasks.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("carry_over_reason", sa.Text(), nullable=True),
        sa.Column("carry_over_evidence_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("execution_authorized", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("version_number", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["plan_revision_id", "repository_id", "snapshot_id"],
            [
                "remediation_plan_revisions.id",
                "remediation_plan_revisions.repository_id",
                "remediation_plan_revisions.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_task_rev_scope",
        ),
        sa.ForeignKeyConstraint(
            ["plan_id", "repository_id", "snapshot_id"],
            [
                "remediation_plans.id",
                "remediation_plans.repository_id",
                "remediation_plans.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_task_plan_scope",
        ),
        sa.UniqueConstraint("plan_revision_id", "task_key", name="uq_rem_plan_task_rev_key"),
        sa.UniqueConstraint("id", "plan_revision_id", name="uq_rem_plan_task_id_rev"),
        sa.UniqueConstraint("id", "repository_id", "snapshot_id", name="uq_rem_plan_task_id_scope"),
        sa.CheckConstraint(f"status IN ({_TASK_STATUS_VALUES})", name="ck_rem_plan_task_status"),
        sa.CheckConstraint("sequence_order >= 0", name="ck_rem_plan_task_seq_nn"),
        sa.CheckConstraint("dag_wave >= 0", name="ck_rem_plan_task_wave_nn"),
        sa.CheckConstraint("version_number >= 1", name="ck_rem_plan_task_ver_pos"),
        sa.CheckConstraint("execution_authorized = false", name="ck_rem_plan_task_no_auto_exec"),
    )
    op.create_index("ix_rem_plan_task_rev_order", "remediation_plan_tasks", ["plan_revision_id", "sequence_order"])
    op.create_index("ix_rem_plan_task_status", "remediation_plan_tasks", ["plan_revision_id", "status"])

    # 6. remediation_plan_task_dependencies
    op.create_table(
        "remediation_plan_task_dependencies",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("plan_revision_id", sa.String(length=36), nullable=False),
        sa.Column("plan_id", sa.String(length=36), nullable=False),
        sa.Column("repository_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("upstream_task_id", sa.String(length=36), nullable=False),
        sa.Column("downstream_task_id", sa.String(length=36), nullable=False),
        sa.Column("dependency_type", sa.String(length=32), nullable=False),
        sa.Column("dependency_rationale", sa.Text(), nullable=False),
        sa.Column("conditional_metadata_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["plan_revision_id", "repository_id", "snapshot_id"],
            [
                "remediation_plan_revisions.id",
                "remediation_plan_revisions.repository_id",
                "remediation_plan_revisions.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_dep_rev_scope",
        ),
        sa.ForeignKeyConstraint(
            ["upstream_task_id", "plan_revision_id"],
            ["remediation_plan_tasks.id", "remediation_plan_tasks.plan_revision_id"],
            ondelete="RESTRICT",
            name="fk_rem_plan_dep_upstream_rev",
        ),
        sa.ForeignKeyConstraint(
            ["downstream_task_id", "plan_revision_id"],
            ["remediation_plan_tasks.id", "remediation_plan_tasks.plan_revision_id"],
            ondelete="RESTRICT",
            name="fk_rem_plan_dep_downstream_rev",
        ),
        sa.UniqueConstraint("plan_revision_id", "upstream_task_id", "downstream_task_id", name="uq_rem_plan_dep_edge"),
        sa.CheckConstraint("upstream_task_id <> downstream_task_id", name="ck_rem_plan_dep_no_self"),
        sa.CheckConstraint(f"dependency_type IN ({_DEP_TYPE_VALUES})", name="ck_rem_plan_dep_type"),
    )
    op.create_index("ix_rem_plan_dep_rev", "remediation_plan_task_dependencies", ["plan_revision_id"])

    # 7. remediation_plan_validation_gates
    op.create_table(
        "remediation_plan_validation_gates",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("plan_revision_id", sa.String(length=36), nullable=False),
        sa.Column("plan_id", sa.String(length=36), nullable=False),
        sa.Column("repository_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("gate_key", sa.String(length=64), nullable=False),
        sa.Column("gate_category", sa.String(length=48), nullable=False),
        sa.Column("requirement_level", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("check_target", sa.String(length=256), nullable=False),
        sa.Column("failure_behavior", sa.String(length=64), nullable=False),
        sa.Column(
            "primary_task_id",
            sa.String(length=36),
            sa.ForeignKey("remediation_plan_tasks.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("associated_task_keys_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("validation_criteria_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("conditional_metadata_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("unavailable_reason", sa.Text(), nullable=True),
        sa.Column("provenance_refs_json", _JSONB, nullable=False, server_default="[]"),
        sa.Column("validation_evidence_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("version_number", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["plan_revision_id", "repository_id", "snapshot_id"],
            [
                "remediation_plan_revisions.id",
                "remediation_plan_revisions.repository_id",
                "remediation_plan_revisions.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_gate_rev_scope",
        ),
        sa.ForeignKeyConstraint(
            ["plan_id", "repository_id", "snapshot_id"],
            [
                "remediation_plans.id",
                "remediation_plans.repository_id",
                "remediation_plans.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_gate_plan_scope",
        ),
        sa.UniqueConstraint("plan_revision_id", "gate_key", name="uq_rem_plan_gate_rev_key"),
        sa.CheckConstraint(f"status IN ({_GATE_STATUS_VALUES})", name="ck_rem_plan_gate_status"),
        sa.CheckConstraint(f"requirement_level IN ({_GATE_REQ_VALUES})", name="ck_rem_plan_gate_req_lvl"),
        sa.CheckConstraint(
            "NOT (requirement_level = 'unavailable' AND status = 'passed')",
            name="ck_rem_plan_gate_unavail_not_passed",
        ),
        sa.CheckConstraint("version_number >= 1", name="ck_rem_plan_gate_ver_pos"),
    )
    op.create_index("ix_rem_plan_gate_rev_status", "remediation_plan_validation_gates", ["plan_revision_id", "status"])

    # 8. remediation_plan_conflicts
    op.create_table(
        "remediation_plan_conflicts",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("plan_revision_id", sa.String(length=36), nullable=False),
        sa.Column("plan_id", sa.String(length=36), nullable=False),
        sa.Column("repository_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("conflict_key", sa.String(length=64), nullable=False),
        sa.Column("conflict_category", sa.String(length=48), nullable=False),
        sa.Column("conflict_code", sa.String(length=64), nullable=False),
        sa.Column("severity", sa.String(length=32), nullable=False),
        sa.Column("target_component", sa.String(length=512), nullable=True),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("suggested_resolution", sa.Text(), nullable=False),
        sa.Column("affected_entities_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("provenance_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("resolution_status", sa.String(length=32), nullable=False, server_default="unresolved"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["plan_revision_id", "repository_id", "snapshot_id"],
            [
                "remediation_plan_revisions.id",
                "remediation_plan_revisions.repository_id",
                "remediation_plan_revisions.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_conf_rev_scope",
        ),
        sa.UniqueConstraint("plan_revision_id", "conflict_key", name="uq_rem_plan_conflict_rev_key"),
        sa.CheckConstraint(f"severity IN ({_SEVERITY_VALUES})", name="ck_rem_plan_conf_severity"),
    )
    op.create_index("ix_rem_plan_conf_rev_sev", "remediation_plan_conflicts", ["plan_revision_id", "severity"])

    # 9. remediation_plan_readiness_findings
    op.create_table(
        "remediation_plan_readiness_findings",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("plan_revision_id", sa.String(length=36), nullable=False),
        sa.Column("plan_id", sa.String(length=36), nullable=False),
        sa.Column("repository_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("finding_key", sa.String(length=64), nullable=False),
        sa.Column("dimension", sa.String(length=48), nullable=False),
        sa.Column("finding_code", sa.String(length=64), nullable=False),
        sa.Column("severity", sa.String(length=32), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("remediation_hint", sa.Text(), nullable=False),
        sa.Column("affected_entities_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("provenance_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("resolution_status", sa.String(length=32), nullable=False, server_default="open"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["plan_revision_id", "repository_id", "snapshot_id"],
            [
                "remediation_plan_revisions.id",
                "remediation_plan_revisions.repository_id",
                "remediation_plan_revisions.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_ready_rev_scope",
        ),
        sa.UniqueConstraint("plan_revision_id", "finding_key", name="uq_rem_plan_ready_rev_key"),
        sa.CheckConstraint(f"severity IN ({_SEVERITY_VALUES})", name="ck_rem_plan_ready_severity"),
    )
    op.create_index("ix_rem_plan_ready_rev_sev", "remediation_plan_readiness_findings", ["plan_revision_id", "severity"])

    # 10. remediation_plan_lifecycle_events
    op.create_table(
        "remediation_plan_lifecycle_events",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("plan_id", sa.String(length=36), nullable=False),
        sa.Column("plan_revision_id", sa.String(length=36), nullable=False),
        sa.Column("repository_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("sequence_no", sa.Integer(), nullable=False),
        sa.Column("previous_state", sa.String(length=32), nullable=True),
        sa.Column("new_state", sa.String(length=32), nullable=False),
        sa.Column("transition_reason", sa.Text(), nullable=False),
        sa.Column("actor_id", sa.String(length=128), nullable=False),
        sa.Column("actor_type", sa.String(length=32), nullable=False),
        sa.Column("metadata_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["plan_revision_id", "repository_id", "snapshot_id"],
            [
                "remediation_plan_revisions.id",
                "remediation_plan_revisions.repository_id",
                "remediation_plan_revisions.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_ev_rev_scope",
        ),
        sa.ForeignKeyConstraint(
            ["plan_id", "repository_id", "snapshot_id"],
            [
                "remediation_plans.id",
                "remediation_plans.repository_id",
                "remediation_plans.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_ev_plan_scope",
        ),
        sa.UniqueConstraint("plan_id", "sequence_no", name="uq_rem_plan_event_seq"),
        sa.CheckConstraint("sequence_no >= 1", name="ck_rem_plan_event_seq_pos"),
    )
    op.create_index("ix_rem_plan_ev_plan_rev", "remediation_plan_lifecycle_events", ["plan_id", "plan_revision_id", "sequence_no"])

    # 11. remediation_plan_task_lifecycle_events
    op.create_table(
        "remediation_plan_task_lifecycle_events",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "task_id",
            sa.String(length=36),
            sa.ForeignKey("remediation_plan_tasks.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("plan_revision_id", sa.String(length=36), nullable=False),
        sa.Column("plan_id", sa.String(length=36), nullable=False),
        sa.Column("repository_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("sequence_no", sa.Integer(), nullable=False),
        sa.Column("previous_state", sa.String(length=32), nullable=True),
        sa.Column("new_state", sa.String(length=32), nullable=False),
        sa.Column("transition_reason", sa.Text(), nullable=False),
        sa.Column("actor_id", sa.String(length=128), nullable=False),
        sa.Column("actor_type", sa.String(length=32), nullable=False),
        sa.Column("metadata_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["plan_revision_id", "repository_id", "snapshot_id"],
            [
                "remediation_plan_revisions.id",
                "remediation_plan_revisions.repository_id",
                "remediation_plan_revisions.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_tev_rev_scope",
        ),
        sa.UniqueConstraint("task_id", "sequence_no", name="uq_rem_plan_task_event_seq"),
        sa.CheckConstraint("sequence_no >= 1", name="ck_rem_plan_task_event_seq_pos"),
    )
    op.create_index("ix_rem_plan_tev_task_seq", "remediation_plan_task_lifecycle_events", ["task_id", "sequence_no"])

    # 12. remediation_plan_gate_events
    op.create_table(
        "remediation_plan_gate_events",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "gate_id",
            sa.String(length=36),
            sa.ForeignKey("remediation_plan_validation_gates.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("plan_revision_id", sa.String(length=36), nullable=False),
        sa.Column("plan_id", sa.String(length=36), nullable=False),
        sa.Column("repository_id", sa.String(length=36), nullable=False),
        sa.Column("snapshot_id", sa.String(length=36), nullable=False),
        sa.Column("sequence_no", sa.Integer(), nullable=False),
        sa.Column("previous_state", sa.String(length=32), nullable=True),
        sa.Column("new_state", sa.String(length=32), nullable=False),
        sa.Column("transition_reason", sa.Text(), nullable=False),
        sa.Column("actor_id", sa.String(length=128), nullable=False),
        sa.Column("actor_type", sa.String(length=32), nullable=False),
        sa.Column("validation_evidence_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("metadata_json", _JSONB, nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["plan_revision_id", "repository_id", "snapshot_id"],
            [
                "remediation_plan_revisions.id",
                "remediation_plan_revisions.repository_id",
                "remediation_plan_revisions.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_gev_rev_scope",
        ),
        sa.UniqueConstraint("gate_id", "sequence_no", name="uq_rem_plan_gate_event_seq"),
        sa.CheckConstraint("sequence_no >= 1", name="ck_rem_plan_gate_event_seq_pos"),
    )
    op.create_index("ix_rem_plan_gev_gate_seq", "remediation_plan_gate_events", ["gate_id", "sequence_no"])


def downgrade() -> None:
    op.drop_index("ix_rem_plan_gev_gate_seq", table_name="remediation_plan_gate_events")
    op.drop_table("remediation_plan_gate_events")

    op.drop_index("ix_rem_plan_tev_task_seq", table_name="remediation_plan_task_lifecycle_events")
    op.drop_table("remediation_plan_task_lifecycle_events")

    op.drop_index("ix_rem_plan_ev_plan_rev", table_name="remediation_plan_lifecycle_events")
    op.drop_table("remediation_plan_lifecycle_events")

    op.drop_index("ix_rem_plan_ready_rev_sev", table_name="remediation_plan_readiness_findings")
    op.drop_table("remediation_plan_readiness_findings")

    op.drop_index("ix_rem_plan_conf_rev_sev", table_name="remediation_plan_conflicts")
    op.drop_table("remediation_plan_conflicts")

    op.drop_index("ix_rem_plan_gate_rev_status", table_name="remediation_plan_validation_gates")
    op.drop_table("remediation_plan_validation_gates")

    op.drop_index("ix_rem_plan_dep_rev", table_name="remediation_plan_task_dependencies")
    op.drop_table("remediation_plan_task_dependencies")

    op.drop_index("ix_rem_plan_task_status", table_name="remediation_plan_tasks")
    op.drop_index("ix_rem_plan_task_rev_order", table_name="remediation_plan_tasks")
    op.drop_table("remediation_plan_tasks")

    op.drop_index("ix_rem_plan_strat_ref", table_name="remediation_plan_strategies")
    op.drop_table("remediation_plan_strategies")

    op.drop_index("ix_rem_plan_dec_eng_dec", table_name="remediation_plan_decisions")
    op.drop_table("remediation_plan_decisions")

    op.drop_index("ix_rem_plan_rev_plan_cur", table_name="remediation_plan_revisions")
    op.drop_index("uq_rem_plan_single_current_rev", table_name="remediation_plan_revisions")
    op.drop_table("remediation_plan_revisions")

    op.drop_index("ix_rem_plan_current_rev", table_name="remediation_plans")
    op.drop_index("ix_rem_plan_repo_snap_status", table_name="remediation_plans")
    op.drop_table("remediation_plans")
