"""0011_2_0_phase4_intelligence

Revision ID: 0011_2_0_phase4
Revises: 0010_2_0_phase1
Create Date: 2026-12-19 18:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0011_2_0_phase4"
down_revision: Union[str, None] = "0010_2_0_phase1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "repository_intelligence_runs",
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
            sa.ForeignKey("repository_snapshots.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),
        sa.Column("progress_percent", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("current_stage", sa.String(length=64), nullable=True, server_default="queued"),
        sa.Column("requested_capabilities_json", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("options_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True, unique=True),
        sa.Column("active_dedup_key", sa.String(length=128), nullable=True, unique=True),
        sa.Column("initiated_by", sa.String(length=128), nullable=True),
        sa.Column("summary_json", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_intel_runs_repo_created",
        "repository_intelligence_runs",
        ["repository_id", "created_at"],
    )
    op.create_index(
        "ix_intel_runs_repo_status",
        "repository_intelligence_runs",
        ["repository_id", "status"],
    )
    op.create_index(
        "ix_intel_runs_snapshot",
        "repository_intelligence_runs",
        ["snapshot_id"],
    )

    op.create_table(
        "intelligence_run_steps",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "intelligence_run_id",
            sa.String(length=36),
            sa.ForeignKey("repository_intelligence_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "job_id",
            sa.String(length=36),
            sa.ForeignKey("jobs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("capability", sa.String(length=64), nullable=False),
        sa.Column("stage_group", sa.String(length=32), nullable=False),
        sa.Column("execution_order", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default="pending_dependency",
        ),
        sa.Column("depends_on_json", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("wait_for_completion_json", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("result_ref_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "intelligence_run_id",
            "capability",
            name="uq_intel_step_run_capability",
        ),
    )
    op.create_index(
        "ix_intel_steps_run_order",
        "intelligence_run_steps",
        ["intelligence_run_id", "execution_order"],
    )
    op.create_index(
        "ix_intel_steps_job_id",
        "intelligence_run_steps",
        ["job_id"],
    )
    op.create_index(
        "ix_intel_steps_status",
        "intelligence_run_steps",
        ["status"],
    )


def downgrade() -> None:
    op.drop_index("ix_intel_steps_status", table_name="intelligence_run_steps")
    op.drop_index("ix_intel_steps_job_id", table_name="intelligence_run_steps")
    op.drop_index("ix_intel_steps_run_order", table_name="intelligence_run_steps")
    op.drop_table("intelligence_run_steps")

    op.drop_index("ix_intel_runs_snapshot", table_name="repository_intelligence_runs")
    op.drop_index("ix_intel_runs_repo_status", table_name="repository_intelligence_runs")
    op.drop_index("ix_intel_runs_repo_created", table_name="repository_intelligence_runs")
    op.drop_table("repository_intelligence_runs")
