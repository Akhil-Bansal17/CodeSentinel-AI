"""Persistent Repository Intelligence Run & Step domain models for CodeSentinel AI 2.0 Phase 4."""

from datetime import datetime
from enum import Enum
from typing import TYPE_CHECKING, Any, Dict, FrozenSet, List, Optional
import uuid

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.models.base import Base, TimestampMixin

if TYPE_CHECKING:
    from backend.app.models.base import Repository, RepositorySnapshot
    from backend.app.models.job import Job


class IntelligenceRunStatus(str, Enum):
    """Explicit persistent lifecycle states for coordinated repository intelligence runs."""

    QUEUED = "queued"
    RUNNING = "running"
    PARTIALLY_SUCCEEDED = "partially_succeeded"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"


class IntelligenceStepStatus(str, Enum):
    """Execution states for individual orchestrated capability steps within a run."""

    PENDING_DEPENDENCY = "pending_dependency"
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    BLOCKED = "blocked_by_upstream"


TERMINAL_INTELLIGENCE_STATUSES: FrozenSet[IntelligenceRunStatus] = frozenset(
    {
        IntelligenceRunStatus.PARTIALLY_SUCCEEDED,
        IntelligenceRunStatus.SUCCEEDED,
        IntelligenceRunStatus.FAILED,
        IntelligenceRunStatus.CANCELLED,
    }
)

TERMINAL_STEP_STATUSES: FrozenSet[IntelligenceStepStatus] = frozenset(
    {
        IntelligenceStepStatus.SUCCEEDED,
        IntelligenceStepStatus.FAILED,
        IntelligenceStepStatus.CANCELLED,
        IntelligenceStepStatus.BLOCKED,
    }
)

VALID_INTELLIGENCE_TRANSITIONS: Dict[IntelligenceRunStatus, FrozenSet[IntelligenceRunStatus]] = {
    IntelligenceRunStatus.QUEUED: frozenset(
        {
            IntelligenceRunStatus.RUNNING,
            IntelligenceRunStatus.CANCELLING,
            IntelligenceRunStatus.CANCELLED,
            IntelligenceRunStatus.FAILED,
        }
    ),
    IntelligenceRunStatus.RUNNING: frozenset(
        {
            IntelligenceRunStatus.SUCCEEDED,
            IntelligenceRunStatus.PARTIALLY_SUCCEEDED,
            IntelligenceRunStatus.FAILED,
            IntelligenceRunStatus.CANCELLING,
            IntelligenceRunStatus.CANCELLED,
        }
    ),
    IntelligenceRunStatus.CANCELLING: frozenset(
        {
            IntelligenceRunStatus.CANCELLED,
            IntelligenceRunStatus.PARTIALLY_SUCCEEDED,
            IntelligenceRunStatus.SUCCEEDED,
            IntelligenceRunStatus.FAILED,
        }
    ),
    # Failed / partial runs may resume by retrying failed steps -> RUNNING
    IntelligenceRunStatus.PARTIALLY_SUCCEEDED: frozenset({IntelligenceRunStatus.RUNNING}),
    IntelligenceRunStatus.FAILED: frozenset({IntelligenceRunStatus.RUNNING}),
    IntelligenceRunStatus.SUCCEEDED: frozenset(),
    IntelligenceRunStatus.CANCELLED: frozenset(),
}


class RepositoryIntelligenceRun(Base, TimestampMixin):
    """Persistent aggregate representing a coordinated multi-engine repository intelligence assessment."""

    __tablename__ = "repository_intelligence_runs"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    repository_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
    )
    snapshot_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("repository_snapshots.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(32),
        default=IntelligenceRunStatus.QUEUED.value,
        nullable=False,
    )
    progress_percent: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    current_stage: Mapped[Optional[str]] = mapped_column(
        String(64),
        default="queued",
        nullable=True,
    )
    requested_capabilities_json: Mapped[List[str]] = mapped_column(
        JSON,
        default=list,
        nullable=False,
    )
    options_json: Mapped[Dict[str, Any]] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    error_code: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    error_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(128), unique=True, nullable=True)
    # Non-null only while active (queued/running/cancelling); cleared on terminal transition so DB enforces
    # one active assessment per (repository, snapshot, capability-set) across concurrent requests.
    active_dedup_key: Mapped[Optional[str]] = mapped_column(String(128), unique=True, nullable=True)
    initiated_by: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    summary_json: Mapped[Dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)

    # Relationships
    repository: Mapped["Repository"] = relationship("Repository", back_populates="intelligence_runs")
    snapshot: Mapped[Optional["RepositorySnapshot"]] = relationship("RepositorySnapshot")
    steps: Mapped[List["IntelligenceRunStep"]] = relationship(
        "IntelligenceRunStep",
        back_populates="intelligence_run",
        cascade="all, delete-orphan",
        order_by="IntelligenceRunStep.execution_order",
    )

    __table_args__ = (
        Index("ix_intel_runs_repo_created", "repository_id", "created_at"),
        Index("ix_intel_runs_repo_status", "repository_id", "status"),
        Index("ix_intel_runs_snapshot", "snapshot_id"),
    )


class IntelligenceRunStep(Base, TimestampMixin):
    """Links an orchestrated RepositoryIntelligenceRun capability step to its persistent child Job."""

    __tablename__ = "intelligence_run_steps"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    intelligence_run_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("repository_intelligence_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    job_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("jobs.id", ondelete="SET NULL"),
        nullable=True,
    )
    capability: Mapped[str] = mapped_column(String(64), nullable=False)
    stage_group: Mapped[str] = mapped_column(String(32), nullable=False)
    execution_order: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        default=IntelligenceStepStatus.PENDING_DEPENDENCY.value,
        nullable=False,
    )
    depends_on_json: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)
    wait_for_completion_json: Mapped[List[str]] = mapped_column(JSON, default=list, nullable=False)
    result_ref_json: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON, nullable=True)

    # Relationships
    intelligence_run: Mapped["RepositoryIntelligenceRun"] = relationship(
        "RepositoryIntelligenceRun",
        back_populates="steps",
    )
    job: Mapped[Optional["Job"]] = relationship("Job")

    __table_args__ = (
        UniqueConstraint("intelligence_run_id", "capability", name="uq_intel_step_run_capability"),
        Index("ix_intel_steps_run_order", "intelligence_run_id", "execution_order"),
        Index("ix_intel_steps_job_id", "job_id"),
        Index("ix_intel_steps_status", "status"),
    )
