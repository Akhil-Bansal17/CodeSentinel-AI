"""0019_2_0_phase5_5_3d_plan_constraints

Revision ID: 0019_2_0_phase5_5_3d
Revises: 0018_2_0_phase5_5_3
Create Date: 2026-12-31 09:00:00.000000

"""
from typing import Dict, Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0019_2_0_phase5_5_3d"
down_revision: Union[str, None] = "0018_2_0_phase5_5_3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _offline_table_stubs() -> Dict[str, sa.Table]:
    """Minimal schema definitions used strictly when generating offline SQLite --sql DDL."""
    md = sa.MetaData()
    return {
        "remediation_plan_validation_gates": sa.Table(
            "remediation_plan_validation_gates",
            md,
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("plan_revision_id", sa.String(36), nullable=False),
            sa.Column("plan_id", sa.String(36), nullable=False),
            sa.Column("repository_id", sa.String(36), nullable=False),
            sa.Column("snapshot_id", sa.String(36), nullable=False),
            sa.Column("gate_key", sa.String(64), nullable=False),
            sa.Column("gate_category", sa.String(48), nullable=False),
            sa.Column("requirement_level", sa.String(32), nullable=False),
            sa.Column("status", sa.String(32), nullable=False),
            sa.Column("title", sa.String(256), nullable=False),
            sa.Column("description", sa.Text(), nullable=False),
            sa.Column("check_target", sa.String(256), nullable=False),
            sa.Column("failure_behavior", sa.String(64), nullable=False),
            sa.Column("primary_task_id", sa.String(36), nullable=True),
            sa.Column("associated_task_keys_json", sa.JSON(), nullable=False),
            sa.Column("validation_criteria_json", sa.JSON(), nullable=False),
            sa.Column("conditional_metadata_json", sa.JSON(), nullable=False),
            sa.Column("unavailable_reason", sa.Text(), nullable=True),
            sa.Column("provenance_refs_json", sa.JSON(), nullable=False),
            sa.Column("validation_evidence_json", sa.JSON(), nullable=False),
            sa.Column("version_number", sa.Integer(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        ),
        "remediation_plan_strategies": sa.Table(
            "remediation_plan_strategies",
            md,
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("plan_revision_id", sa.String(36), nullable=False),
            sa.Column("plan_id", sa.String(36), nullable=False),
            sa.Column("repository_id", sa.String(36), nullable=False),
            sa.Column("snapshot_id", sa.String(36), nullable=False),
            sa.Column("remediation_strategy_id", sa.String(36), nullable=False),
            sa.Column("engineering_decision_id", sa.String(36), nullable=False),
            sa.Column("strategy_key", sa.String(64), nullable=False),
            sa.Column("strategy_code", sa.String(64), nullable=False),
            sa.Column("strategy_category", sa.String(48), nullable=False),
            sa.Column("strategy_policy_version", sa.String(32), nullable=False),
            sa.Column("provenance_json", sa.JSON(), nullable=False),
            sa.Column("contribution_metadata_json", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        ),
        "remediation_plan_task_lifecycle_events": sa.Table(
            "remediation_plan_task_lifecycle_events",
            md,
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("task_id", sa.String(36), nullable=False),
            sa.Column("plan_revision_id", sa.String(36), nullable=False),
            sa.Column("plan_id", sa.String(36), nullable=False),
            sa.Column("repository_id", sa.String(36), nullable=False),
            sa.Column("snapshot_id", sa.String(36), nullable=False),
            sa.Column("sequence_no", sa.Integer(), nullable=False),
            sa.Column("previous_state", sa.String(32), nullable=True),
            sa.Column("new_state", sa.String(32), nullable=False),
            sa.Column("transition_reason", sa.Text(), nullable=False),
            sa.Column("actor_id", sa.String(128), nullable=False),
            sa.Column("actor_type", sa.String(32), nullable=False),
            sa.Column("metadata_json", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        ),
        "remediation_plan_gate_events": sa.Table(
            "remediation_plan_gate_events",
            md,
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("gate_id", sa.String(36), nullable=False),
            sa.Column("plan_revision_id", sa.String(36), nullable=False),
            sa.Column("plan_id", sa.String(36), nullable=False),
            sa.Column("repository_id", sa.String(36), nullable=False),
            sa.Column("snapshot_id", sa.String(36), nullable=False),
            sa.Column("sequence_no", sa.Integer(), nullable=False),
            sa.Column("previous_state", sa.String(32), nullable=True),
            sa.Column("new_state", sa.String(32), nullable=False),
            sa.Column("transition_reason", sa.Text(), nullable=False),
            sa.Column("actor_id", sa.String(128), nullable=False),
            sa.Column("actor_type", sa.String(32), nullable=False),
            sa.Column("validation_evidence_json", sa.JSON(), nullable=False),
            sa.Column("metadata_json", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        ),
    }


def upgrade() -> None:
    ctx = op.get_context()
    is_sqlite = ctx.dialect.name == "sqlite"
    stubs = _offline_table_stubs() if (is_sqlite and ctx.as_sql) else {}

    if not is_sqlite:
        op.create_unique_constraint(
            "uq_rem_plan_gate_id_rev",
            "remediation_plan_validation_gates",
            ["id", "plan_revision_id"],
        )
        op.create_foreign_key(
            "fk_rem_plan_gate_task_rev",
            "remediation_plan_validation_gates",
            "remediation_plan_tasks",
            ["primary_task_id", "plan_revision_id"],
            ["id", "plan_revision_id"],
            ondelete="RESTRICT",
        )
        op.create_foreign_key(
            "fk_rem_plan_strat_dec_rev",
            "remediation_plan_strategies",
            "remediation_plan_decisions",
            ["plan_revision_id", "engineering_decision_id"],
            ["plan_revision_id", "engineering_decision_id"],
            ondelete="RESTRICT",
        )
        op.create_foreign_key(
            "fk_rem_plan_tev_task_rev",
            "remediation_plan_task_lifecycle_events",
            "remediation_plan_tasks",
            ["task_id", "plan_revision_id"],
            ["id", "plan_revision_id"],
            ondelete="RESTRICT",
        )
        op.create_foreign_key(
            "fk_rem_plan_gev_gate_rev",
            "remediation_plan_gate_events",
            "remediation_plan_validation_gates",
            ["gate_id", "plan_revision_id"],
            ["id", "plan_revision_id"],
            ondelete="RESTRICT",
        )
        return

    with op.batch_alter_table(
        "remediation_plan_validation_gates",
        copy_from=stubs.get("remediation_plan_validation_gates"),
    ) as batch_op:
        batch_op.create_unique_constraint(
            "uq_rem_plan_gate_id_rev",
            ["id", "plan_revision_id"],
        )
        batch_op.create_foreign_key(
            "fk_rem_plan_gate_task_rev",
            "remediation_plan_tasks",
            ["primary_task_id", "plan_revision_id"],
            ["id", "plan_revision_id"],
            ondelete="RESTRICT",
        )

    with op.batch_alter_table(
        "remediation_plan_strategies",
        copy_from=stubs.get("remediation_plan_strategies"),
    ) as batch_op:
        batch_op.create_foreign_key(
            "fk_rem_plan_strat_dec_rev",
            "remediation_plan_decisions",
            ["plan_revision_id", "engineering_decision_id"],
            ["plan_revision_id", "engineering_decision_id"],
            ondelete="RESTRICT",
        )

    with op.batch_alter_table(
        "remediation_plan_task_lifecycle_events",
        copy_from=stubs.get("remediation_plan_task_lifecycle_events"),
    ) as batch_op:
        batch_op.create_foreign_key(
            "fk_rem_plan_tev_task_rev",
            "remediation_plan_tasks",
            ["task_id", "plan_revision_id"],
            ["id", "plan_revision_id"],
            ondelete="RESTRICT",
        )

    with op.batch_alter_table(
        "remediation_plan_gate_events",
        copy_from=stubs.get("remediation_plan_gate_events"),
    ) as batch_op:
        batch_op.create_foreign_key(
            "fk_rem_plan_gev_gate_rev",
            "remediation_plan_validation_gates",
            ["gate_id", "plan_revision_id"],
            ["id", "plan_revision_id"],
            ondelete="RESTRICT",
        )


def downgrade() -> None:
    ctx = op.get_context()
    is_sqlite = ctx.dialect.name == "sqlite"
    stubs = _offline_table_stubs() if (is_sqlite and ctx.as_sql) else {}

    if not is_sqlite:
        op.drop_constraint("fk_rem_plan_gev_gate_rev", "remediation_plan_gate_events", type_="foreignkey")
        op.drop_constraint("fk_rem_plan_tev_task_rev", "remediation_plan_task_lifecycle_events", type_="foreignkey")
        op.drop_constraint("fk_rem_plan_strat_dec_rev", "remediation_plan_strategies", type_="foreignkey")
        op.drop_constraint("fk_rem_plan_gate_task_rev", "remediation_plan_validation_gates", type_="foreignkey")
        op.drop_constraint("uq_rem_plan_gate_id_rev", "remediation_plan_validation_gates", type_="unique")
        return

    with op.batch_alter_table(
        "remediation_plan_gate_events",
        copy_from=stubs.get("remediation_plan_gate_events"),
    ) as batch_op:
        batch_op.drop_constraint("fk_rem_plan_gev_gate_rev", type_="foreignkey")

    with op.batch_alter_table(
        "remediation_plan_task_lifecycle_events",
        copy_from=stubs.get("remediation_plan_task_lifecycle_events"),
    ) as batch_op:
        batch_op.drop_constraint("fk_rem_plan_tev_task_rev", type_="foreignkey")

    with op.batch_alter_table(
        "remediation_plan_strategies",
        copy_from=stubs.get("remediation_plan_strategies"),
    ) as batch_op:
        batch_op.drop_constraint("fk_rem_plan_strat_dec_rev", type_="foreignkey")

    with op.batch_alter_table(
        "remediation_plan_validation_gates",
        copy_from=stubs.get("remediation_plan_validation_gates"),
    ) as batch_op:
        batch_op.drop_constraint("fk_rem_plan_gate_task_rev", type_="foreignkey")
        batch_op.drop_constraint("uq_rem_plan_gate_id_rev", type_="unique")
