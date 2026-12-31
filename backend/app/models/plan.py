"""Persistent Remediation Plan ORM models & lifecycle constraints (Phase 5.5.3c)."""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Dict, FrozenSet, List, Optional
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.models.base import Base, TimestampMixin
from backend.app.models.intelligence_domain import JSONB_VARIANT

if TYPE_CHECKING:
    from backend.app.models.base import Repository, RepositorySnapshot
    from backend.app.models.decision import EngineeringDecision
    from backend.app.models.strategy import RemediationStrategy


# Controlled SQL constraint tuples (matching Phase 5.5.3a PlanStatus / PlanTaskStatus / PlanGateStatus enums)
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


VALID_PLAN_TRANSITIONS: Dict[str, FrozenSet[str]] = {
    "draft": frozenset({"blocked", "ready_for_review", "stale", "cancelled", "superseded"}),
    "blocked": frozenset({"ready_for_review", "stale", "cancelled", "superseded"}),
    "ready_for_review": frozenset({"blocked", "approved", "stale", "cancelled", "superseded"}),
    "approved": frozenset({"in_progress", "blocked", "stale", "cancelled", "superseded"}),
    "in_progress": frozenset({"completed", "failed", "blocked", "stale", "cancelled", "superseded"}),
    "failed": frozenset({"ready_for_review", "blocked", "stale", "cancelled", "superseded"}),
    "stale": frozenset({"superseded", "cancelled"}),
    "completed": frozenset(),
    "cancelled": frozenset(),
    "superseded": frozenset(),
}

TERMINAL_PLAN_STATUSES: FrozenSet[str] = frozenset({"completed", "cancelled", "superseded"})

VALID_TASK_TRANSITIONS: Dict[str, FrozenSet[str]] = {
    "pending": frozenset({"in_progress", "blocked", "skipped", "cancelled"}),
    "in_progress": frozenset({"completed", "blocked", "skipped", "cancelled", "pending"}),
    "blocked": frozenset({"pending", "in_progress", "skipped", "cancelled"}),
    "completed": frozenset(),
    "cancelled": frozenset(),
    "skipped": frozenset(),
}

TERMINAL_TASK_STATUSES: FrozenSet[str] = frozenset({"completed", "cancelled", "skipped"})

VALID_GATE_TRANSITIONS: Dict[str, FrozenSet[str]] = {
    "pending": frozenset({"passed", "failed", "unavailable", "skipped"}),
    "failed": frozenset({"pending", "passed", "unavailable", "skipped"}),
    "unavailable": frozenset({"pending", "skipped"}),
    "passed": frozenset(),
    "skipped": frozenset(),
}

TERMINAL_GATE_STATUSES: FrozenSet[str] = frozenset({"passed", "skipped"})


class RemediationPlan(Base, TimestampMixin):
    """Aggregate root for a deterministic, snapshot-isolated Remediation Plan family."""

    __tablename__ = "remediation_plans"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    repository_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("repositories.id", ondelete="RESTRICT"),
        nullable=False,
    )
    snapshot_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("repository_snapshots.id", ondelete="RESTRICT"),
        nullable=False,
    )
    plan_family_key: Mapped[str] = mapped_column(String(64), nullable=False)
    plan_identity_key: Mapped[str] = mapped_column(String(64), nullable=False)
    plan_scope: Mapped[str] = mapped_column(String(32), nullable=False)
    current_revision_number: Mapped[int] = mapped_column(Integer, nullable=False)
    current_revision_id: Mapped[str] = mapped_column(String(36), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)

    policy_id: Mapped[str] = mapped_column(String(64), nullable=False)
    policy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    task_catalog_version: Mapped[str] = mapped_column(String(32), nullable=False)
    source_composition_metadata_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )

    actor_id: Mapped[str] = mapped_column(
        String(128), default="system:plan_engine", nullable=False
    )
    actor_type: Mapped[str] = mapped_column(
        String(32), default="system", nullable=False
    )
    execution_authorized: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    requires_human_approval: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    superseded_by_plan_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("remediation_plans.id", ondelete="RESTRICT"),
        nullable=True,
    )
    supersession_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    superseded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    # Relationships
    repository: Mapped["Repository"] = relationship("Repository")
    snapshot: Mapped["RepositorySnapshot"] = relationship("RepositorySnapshot")
    revisions: Mapped[List["RemediationPlanRevision"]] = relationship(
        "RemediationPlanRevision",
        back_populates="plan",
        order_by="RemediationPlanRevision.revision_number",
    )
    superseded_by_plan: Mapped[Optional["RemediationPlan"]] = relationship(
        "RemediationPlan",
        remote_side=[id],
        foreign_keys=[superseded_by_plan_id],
    )

    __table_args__ = (
        UniqueConstraint(
            "repository_id",
            "snapshot_id",
            "plan_family_key",
            name="uq_rem_plan_family",
        ),
        UniqueConstraint(
            "repository_id",
            "snapshot_id",
            "plan_identity_key",
            name="uq_rem_plan_identity",
        ),
        UniqueConstraint(
            "id",
            "repository_id",
            "snapshot_id",
            name="uq_rem_plan_id_repo_snap",
        ),
        CheckConstraint(
            f"status IN ({_PLAN_STATUS_VALUES})",
            name="ck_rem_plan_status",
        ),
        CheckConstraint(
            f"plan_scope IN ({_PLAN_SCOPE_VALUES})",
            name="ck_rem_plan_scope",
        ),
        CheckConstraint("current_revision_number >= 1", name="ck_rem_plan_rev_pos"),
        CheckConstraint("version_number >= 1", name="ck_rem_plan_ver_pos"),
        CheckConstraint("execution_authorized = false", name="ck_rem_plan_no_auto_exec"),
        Index("ix_rem_plan_repo_snap_status", "repository_id", "snapshot_id", "status"),
        Index("ix_rem_plan_current_rev", "current_revision_id"),
    )


class RemediationPlanRevision(Base):
    """Immutable specification snapshot and revision lifecycle record for a RemediationPlan."""

    __tablename__ = "remediation_plan_revisions"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    plan_id: Mapped[str] = mapped_column(String(36), nullable=False)
    repository_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(String(36), nullable=False)

    revision_number: Mapped[int] = mapped_column(Integer, nullable=False)
    revision_identity_key: Mapped[str] = mapped_column(String(64), nullable=False)
    specification_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    previous_revision_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("remediation_plan_revisions.id", ondelete="RESTRICT"),
        nullable=True,
    )
    revision_reason: Mapped[str] = mapped_column(Text, nullable=False)

    composition_input_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    decision_refs_json: Mapped[List[Dict[str, Any]]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    strategy_refs_json: Mapped[List[Dict[str, Any]]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    task_spec_snapshot_json: Mapped[List[Dict[str, Any]]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    dependency_spec_snapshot_json: Mapped[List[Dict[str, Any]]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    validation_requirements_json: Mapped[List[Dict[str, Any]]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    conflict_findings_snapshot_json: Mapped[List[Dict[str, Any]]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    readiness_findings_snapshot_json: Mapped[List[Dict[str, Any]]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    readiness_summary_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    dag_waves_json: Mapped[List[List[str]]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )

    policy_id: Mapped[str] = mapped_column(String(64), nullable=False)
    policy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    task_catalog_version: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    actor_type: Mapped[str] = mapped_column(String(32), nullable=False)

    superseded_by_revision_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("remediation_plan_revisions.id", ondelete="RESTRICT"),
        nullable=True,
    )
    superseded_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    version_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    # Relationships
    plan: Mapped["RemediationPlan"] = relationship(
        "RemediationPlan",
        back_populates="revisions",
        foreign_keys=[plan_id],
    )
    previous_revision: Mapped[Optional["RemediationPlanRevision"]] = relationship(
        "RemediationPlanRevision",
        remote_side=[id],
        foreign_keys=[previous_revision_id],
    )
    superseded_by_revision: Mapped[Optional["RemediationPlanRevision"]] = relationship(
        "RemediationPlanRevision",
        remote_side=[id],
        foreign_keys=[superseded_by_revision_id],
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["plan_id", "repository_id", "snapshot_id"],
            [
                "remediation_plans.id",
                "remediation_plans.repository_id",
                "remediation_plans.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_rev_plan_scope",
        ),
        UniqueConstraint("plan_id", "revision_number", name="uq_rem_plan_rev_num"),
        UniqueConstraint(
            "repository_id",
            "snapshot_id",
            "revision_identity_key",
            name="uq_rem_plan_rev_identity",
        ),
        UniqueConstraint(
            "id",
            "repository_id",
            "snapshot_id",
            name="uq_rem_plan_rev_id_repo_snap",
        ),
        CheckConstraint("revision_number >= 1", name="ck_rem_plan_rev_num_pos"),
        CheckConstraint("version_number >= 1", name="ck_rem_plan_rev_ver_pos"),
        CheckConstraint(f"status IN ({_PLAN_STATUS_VALUES})", name="ck_rem_plan_rev_status"),
        Index(
            "uq_rem_plan_single_current_rev",
            "plan_id",
            unique=True,
            postgresql_where=text("is_current = true"),
            sqlite_where=text("is_current = 1"),
        ),
        Index("ix_rem_plan_rev_plan_cur", "plan_id", "is_current"),
    )


class RemediationPlanDecision(Base):
    """Normalized provenance mapping between a plan revision and contributing EngineeringDecisions."""

    __tablename__ = "remediation_plan_decisions"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    plan_revision_id: Mapped[str] = mapped_column(String(36), nullable=False)
    plan_id: Mapped[str] = mapped_column(String(36), nullable=False)
    repository_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(String(36), nullable=False)
    engineering_decision_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("engineering_decisions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    decision_outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    provenance_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    engineering_decision: Mapped["EngineeringDecision"] = relationship("EngineeringDecision")

    __table_args__ = (
        ForeignKeyConstraint(
            ["plan_revision_id", "repository_id", "snapshot_id"],
            [
                "remediation_plan_revisions.id",
                "remediation_plan_revisions.repository_id",
                "remediation_plan_revisions.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_dec_rev_scope",
        ),
        ForeignKeyConstraint(
            ["plan_id", "repository_id", "snapshot_id"],
            [
                "remediation_plans.id",
                "remediation_plans.repository_id",
                "remediation_plans.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_dec_plan_scope",
        ),
        UniqueConstraint(
            "plan_revision_id",
            "engineering_decision_id",
            name="uq_rem_plan_rev_decision",
        ),
        Index("ix_rem_plan_dec_eng_dec", "engineering_decision_id"),
    )


class RemediationPlanStrategy(Base):
    """Normalized provenance mapping between a plan revision and selected RemediationStrategies."""

    __tablename__ = "remediation_plan_strategies"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    plan_revision_id: Mapped[str] = mapped_column(String(36), nullable=False)
    plan_id: Mapped[str] = mapped_column(String(36), nullable=False)
    repository_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(String(36), nullable=False)
    remediation_strategy_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("remediation_strategies.id", ondelete="RESTRICT"),
        nullable=False,
    )
    engineering_decision_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("engineering_decisions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    strategy_key: Mapped[str] = mapped_column(String(64), nullable=False)
    strategy_code: Mapped[str] = mapped_column(String(64), nullable=False)
    strategy_category: Mapped[str] = mapped_column(String(48), nullable=False)
    strategy_policy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    provenance_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    contribution_metadata_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    remediation_strategy: Mapped["RemediationStrategy"] = relationship("RemediationStrategy")

    __table_args__ = (
        ForeignKeyConstraint(
            ["plan_revision_id", "repository_id", "snapshot_id"],
            [
                "remediation_plan_revisions.id",
                "remediation_plan_revisions.repository_id",
                "remediation_plan_revisions.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_strat_rev_scope",
        ),
        ForeignKeyConstraint(
            ["plan_id", "repository_id", "snapshot_id"],
            [
                "remediation_plans.id",
                "remediation_plans.repository_id",
                "remediation_plans.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_strat_plan_scope",
        ),
        ForeignKeyConstraint(
            ["plan_revision_id", "engineering_decision_id"],
            [
                "remediation_plan_decisions.plan_revision_id",
                "remediation_plan_decisions.engineering_decision_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_strat_dec_rev",
        ),
        UniqueConstraint(
            "plan_revision_id",
            "remediation_strategy_id",
            name="uq_rem_plan_rev_strategy",
        ),
        Index("ix_rem_plan_strat_ref", "remediation_strategy_id"),
    )


class RemediationPlanTask(Base, TimestampMixin):
    """Revision-scoped persistent task node within a RemediationPlanRevision."""

    __tablename__ = "remediation_plan_tasks"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    plan_revision_id: Mapped[str] = mapped_column(String(36), nullable=False)
    plan_id: Mapped[str] = mapped_column(String(36), nullable=False)
    repository_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(String(36), nullable=False)

    task_key: Mapped[str] = mapped_column(String(64), nullable=False)
    task_type: Mapped[str] = mapped_column(String(48), nullable=False)
    template_code: Mapped[str] = mapped_column(String(64), nullable=False)
    consolidation_key: Mapped[str] = mapped_column(String(256), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    target_component: Mapped[str] = mapped_column(String(512), nullable=False)
    target_file_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)

    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    sequence_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    dag_wave: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_blocking: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    completion_criteria_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    completion_evidence_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    rollback_spec_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    consolidation_metadata_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    source_strategy_ids_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    source_decision_ids_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    evidence_refs_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    metadata_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )

    carried_over_from_revision_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("remediation_plan_revisions.id", ondelete="RESTRICT"),
        nullable=True,
    )
    carried_over_from_task_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("remediation_plan_tasks.id", ondelete="RESTRICT"),
        nullable=True,
    )
    carry_over_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    carry_over_evidence_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )

    execution_authorized: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    __table_args__ = (
        ForeignKeyConstraint(
            ["plan_revision_id", "repository_id", "snapshot_id"],
            [
                "remediation_plan_revisions.id",
                "remediation_plan_revisions.repository_id",
                "remediation_plan_revisions.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_task_rev_scope",
        ),
        ForeignKeyConstraint(
            ["plan_id", "repository_id", "snapshot_id"],
            [
                "remediation_plans.id",
                "remediation_plans.repository_id",
                "remediation_plans.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_task_plan_scope",
        ),
        UniqueConstraint("plan_revision_id", "task_key", name="uq_rem_plan_task_rev_key"),
        UniqueConstraint("id", "plan_revision_id", name="uq_rem_plan_task_id_rev"),
        UniqueConstraint("id", "repository_id", "snapshot_id", name="uq_rem_plan_task_id_scope"),
        CheckConstraint(f"status IN ({_TASK_STATUS_VALUES})", name="ck_rem_plan_task_status"),
        CheckConstraint("sequence_order >= 0", name="ck_rem_plan_task_seq_nn"),
        CheckConstraint("dag_wave >= 0", name="ck_rem_plan_task_wave_nn"),
        CheckConstraint("version_number >= 1", name="ck_rem_plan_task_ver_pos"),
        CheckConstraint("execution_authorized = false", name="ck_rem_plan_task_no_auto_exec"),
        Index("ix_rem_plan_task_rev_order", "plan_revision_id", "sequence_order"),
        Index("ix_rem_plan_task_status", "plan_revision_id", "status"),
    )


class RemediationPlanTaskDependency(Base):
    """Revision-scoped DAG dependency edge between two tasks in the same plan revision."""

    __tablename__ = "remediation_plan_task_dependencies"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    plan_revision_id: Mapped[str] = mapped_column(String(36), nullable=False)
    plan_id: Mapped[str] = mapped_column(String(36), nullable=False)
    repository_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(String(36), nullable=False)

    upstream_task_id: Mapped[str] = mapped_column(String(36), nullable=False)
    downstream_task_id: Mapped[str] = mapped_column(String(36), nullable=False)
    dependency_type: Mapped[str] = mapped_column(String(32), nullable=False)
    dependency_rationale: Mapped[str] = mapped_column(Text, nullable=False)
    conditional_metadata_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["plan_revision_id", "repository_id", "snapshot_id"],
            [
                "remediation_plan_revisions.id",
                "remediation_plan_revisions.repository_id",
                "remediation_plan_revisions.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_dep_rev_scope",
        ),
        ForeignKeyConstraint(
            ["upstream_task_id", "plan_revision_id"],
            ["remediation_plan_tasks.id", "remediation_plan_tasks.plan_revision_id"],
            ondelete="RESTRICT",
            name="fk_rem_plan_dep_upstream_rev",
        ),
        ForeignKeyConstraint(
            ["downstream_task_id", "plan_revision_id"],
            ["remediation_plan_tasks.id", "remediation_plan_tasks.plan_revision_id"],
            ondelete="RESTRICT",
            name="fk_rem_plan_dep_downstream_rev",
        ),
        UniqueConstraint(
            "plan_revision_id",
            "upstream_task_id",
            "downstream_task_id",
            name="uq_rem_plan_dep_edge",
        ),
        CheckConstraint(
            "upstream_task_id <> downstream_task_id",
            name="ck_rem_plan_dep_no_self",
        ),
        CheckConstraint(
            f"dependency_type IN ({_DEP_TYPE_VALUES})",
            name="ck_rem_plan_dep_type",
        ),
        Index("ix_rem_plan_dep_rev", "plan_revision_id"),
    )


class RemediationPlanValidationGate(Base, TimestampMixin):
    """Revision-scoped validation gate enforcing trusted evidence before passage."""

    __tablename__ = "remediation_plan_validation_gates"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    plan_revision_id: Mapped[str] = mapped_column(String(36), nullable=False)
    plan_id: Mapped[str] = mapped_column(String(36), nullable=False)
    repository_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(String(36), nullable=False)

    gate_key: Mapped[str] = mapped_column(String(64), nullable=False)
    gate_category: Mapped[str] = mapped_column(String(48), nullable=False)
    requirement_level: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    check_target: Mapped[str] = mapped_column(String(256), nullable=False)
    failure_behavior: Mapped[str] = mapped_column(String(64), nullable=False)

    primary_task_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("remediation_plan_tasks.id", ondelete="RESTRICT"),
        nullable=True,
    )
    associated_task_keys_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    validation_criteria_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    conditional_metadata_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    unavailable_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    provenance_refs_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    validation_evidence_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    version_number: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    __table_args__ = (
        ForeignKeyConstraint(
            ["plan_revision_id", "repository_id", "snapshot_id"],
            [
                "remediation_plan_revisions.id",
                "remediation_plan_revisions.repository_id",
                "remediation_plan_revisions.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_gate_rev_scope",
        ),
        ForeignKeyConstraint(
            ["plan_id", "repository_id", "snapshot_id"],
            [
                "remediation_plans.id",
                "remediation_plans.repository_id",
                "remediation_plans.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_gate_plan_scope",
        ),
        ForeignKeyConstraint(
            ["primary_task_id", "plan_revision_id"],
            [
                "remediation_plan_tasks.id",
                "remediation_plan_tasks.plan_revision_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_gate_task_rev",
        ),
        UniqueConstraint("plan_revision_id", "gate_key", name="uq_rem_plan_gate_rev_key"),
        UniqueConstraint("id", "plan_revision_id", name="uq_rem_plan_gate_id_rev"),
        CheckConstraint(f"status IN ({_GATE_STATUS_VALUES})", name="ck_rem_plan_gate_status"),
        CheckConstraint(
            f"requirement_level IN ({_GATE_REQ_VALUES})",
            name="ck_rem_plan_gate_req_lvl",
        ),
        CheckConstraint(
            "NOT (requirement_level = 'unavailable' AND status = 'passed')",
            name="ck_rem_plan_gate_unavail_not_passed",
        ),
        CheckConstraint("version_number >= 1", name="ck_rem_plan_gate_ver_pos"),
        Index("ix_rem_plan_gate_rev_status", "plan_revision_id", "status"),
    )


class RemediationPlanConflict(Base):
    """Revision-scoped conflict disclosure persisted from Phase 5.5.3b PlanConflictDetector."""

    __tablename__ = "remediation_plan_conflicts"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    plan_revision_id: Mapped[str] = mapped_column(String(36), nullable=False)
    plan_id: Mapped[str] = mapped_column(String(36), nullable=False)
    repository_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(String(36), nullable=False)

    conflict_key: Mapped[str] = mapped_column(String(64), nullable=False)
    conflict_category: Mapped[str] = mapped_column(String(48), nullable=False)
    conflict_code: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str] = mapped_column(String(32), nullable=False)
    target_component: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    suggested_resolution: Mapped[str] = mapped_column(Text, nullable=False)
    affected_entities_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    provenance_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    resolution_status: Mapped[str] = mapped_column(String(32), default="unresolved", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["plan_revision_id", "repository_id", "snapshot_id"],
            [
                "remediation_plan_revisions.id",
                "remediation_plan_revisions.repository_id",
                "remediation_plan_revisions.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_conf_rev_scope",
        ),
        UniqueConstraint(
            "plan_revision_id",
            "conflict_key",
            name="uq_rem_plan_conflict_rev_key",
        ),
        CheckConstraint(f"severity IN ({_SEVERITY_VALUES})", name="ck_rem_plan_conf_severity"),
        Index("ix_rem_plan_conf_rev_sev", "plan_revision_id", "severity"),
    )


class RemediationPlanReadinessFinding(Base):
    """Revision-scoped readiness diagnostic persisted from Phase 5.5.3b PlanReadinessValidator."""

    __tablename__ = "remediation_plan_readiness_findings"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    plan_revision_id: Mapped[str] = mapped_column(String(36), nullable=False)
    plan_id: Mapped[str] = mapped_column(String(36), nullable=False)
    repository_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(String(36), nullable=False)

    finding_key: Mapped[str] = mapped_column(String(64), nullable=False)
    dimension: Mapped[str] = mapped_column(String(48), nullable=False)
    finding_code: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str] = mapped_column(String(32), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    remediation_hint: Mapped[str] = mapped_column(Text, nullable=False)
    affected_entities_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    provenance_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    resolution_status: Mapped[str] = mapped_column(String(32), default="open", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["plan_revision_id", "repository_id", "snapshot_id"],
            [
                "remediation_plan_revisions.id",
                "remediation_plan_revisions.repository_id",
                "remediation_plan_revisions.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_ready_rev_scope",
        ),
        UniqueConstraint(
            "plan_revision_id",
            "finding_key",
            name="uq_rem_plan_ready_rev_key",
        ),
        CheckConstraint(f"severity IN ({_SEVERITY_VALUES})", name="ck_rem_plan_ready_severity"),
        Index("ix_rem_plan_ready_rev_sev", "plan_revision_id", "severity"),
    )


class RemediationPlanLifecycleEvent(Base):
    """Append-only audit trail recording all plan & revision lifecycle transitions."""

    __tablename__ = "remediation_plan_lifecycle_events"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    plan_id: Mapped[str] = mapped_column(String(36), nullable=False)
    plan_revision_id: Mapped[str] = mapped_column(String(36), nullable=False)
    repository_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(String(36), nullable=False)
    sequence_no: Mapped[int] = mapped_column(Integer, nullable=False)

    previous_state: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    new_state: Mapped[str] = mapped_column(String(32), nullable=False)
    transition_reason: Mapped[str] = mapped_column(Text, nullable=False)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    actor_type: Mapped[str] = mapped_column(String(32), nullable=False)
    metadata_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["plan_revision_id", "repository_id", "snapshot_id"],
            [
                "remediation_plan_revisions.id",
                "remediation_plan_revisions.repository_id",
                "remediation_plan_revisions.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_ev_rev_scope",
        ),
        ForeignKeyConstraint(
            ["plan_id", "repository_id", "snapshot_id"],
            [
                "remediation_plans.id",
                "remediation_plans.repository_id",
                "remediation_plans.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_ev_plan_scope",
        ),
        UniqueConstraint("plan_id", "sequence_no", name="uq_rem_plan_event_seq"),
        CheckConstraint("sequence_no >= 1", name="ck_rem_plan_event_seq_pos"),
        Index("ix_rem_plan_ev_plan_rev", "plan_id", "plan_revision_id", "sequence_no"),
    )


class RemediationPlanTaskLifecycleEvent(Base):
    """Append-only audit trail recording all revision-scoped task lifecycle transitions."""

    __tablename__ = "remediation_plan_task_lifecycle_events"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    task_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("remediation_plan_tasks.id", ondelete="RESTRICT"),
        nullable=False,
    )
    plan_revision_id: Mapped[str] = mapped_column(String(36), nullable=False)
    plan_id: Mapped[str] = mapped_column(String(36), nullable=False)
    repository_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(String(36), nullable=False)
    sequence_no: Mapped[int] = mapped_column(Integer, nullable=False)

    previous_state: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    new_state: Mapped[str] = mapped_column(String(32), nullable=False)
    transition_reason: Mapped[str] = mapped_column(Text, nullable=False)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    actor_type: Mapped[str] = mapped_column(String(32), nullable=False)
    metadata_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["plan_revision_id", "repository_id", "snapshot_id"],
            [
                "remediation_plan_revisions.id",
                "remediation_plan_revisions.repository_id",
                "remediation_plan_revisions.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_tev_rev_scope",
        ),
        ForeignKeyConstraint(
            ["task_id", "plan_revision_id"],
            [
                "remediation_plan_tasks.id",
                "remediation_plan_tasks.plan_revision_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_tev_task_rev",
        ),
        UniqueConstraint("task_id", "sequence_no", name="uq_rem_plan_task_event_seq"),
        CheckConstraint("sequence_no >= 1", name="ck_rem_plan_task_event_seq_pos"),
        Index("ix_rem_plan_tev_task_seq", "task_id", "sequence_no"),
    )


class RemediationPlanGateEvent(Base):
    """Append-only audit trail recording all validation gate transitions & verification evidence."""

    __tablename__ = "remediation_plan_gate_events"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    gate_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("remediation_plan_validation_gates.id", ondelete="RESTRICT"),
        nullable=False,
    )
    plan_revision_id: Mapped[str] = mapped_column(String(36), nullable=False)
    plan_id: Mapped[str] = mapped_column(String(36), nullable=False)
    repository_id: Mapped[str] = mapped_column(String(36), nullable=False)
    snapshot_id: Mapped[str] = mapped_column(String(36), nullable=False)
    sequence_no: Mapped[int] = mapped_column(Integer, nullable=False)

    previous_state: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    new_state: Mapped[str] = mapped_column(String(32), nullable=False)
    transition_reason: Mapped[str] = mapped_column(Text, nullable=False)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False)
    actor_type: Mapped[str] = mapped_column(String(32), nullable=False)
    validation_evidence_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    metadata_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["plan_revision_id", "repository_id", "snapshot_id"],
            [
                "remediation_plan_revisions.id",
                "remediation_plan_revisions.repository_id",
                "remediation_plan_revisions.snapshot_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_gev_rev_scope",
        ),
        ForeignKeyConstraint(
            ["gate_id", "plan_revision_id"],
            [
                "remediation_plan_validation_gates.id",
                "remediation_plan_validation_gates.plan_revision_id",
            ],
            ondelete="RESTRICT",
            name="fk_rem_plan_gev_gate_rev",
        ),
        UniqueConstraint("gate_id", "sequence_no", name="uq_rem_plan_gate_event_seq"),
        CheckConstraint("sequence_no >= 1", name="ck_rem_plan_gate_event_seq_pos"),
        Index("ix_rem_plan_gev_gate_seq", "gate_id", "sequence_no"),
    )
