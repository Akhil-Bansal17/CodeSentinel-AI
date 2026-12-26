"""Persistent Remediation Strategy ORM model (Phase 5.5.2b)."""

from datetime import datetime
from typing import TYPE_CHECKING, Any, Dict, List, Optional
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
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
    from backend.app.models.impact_risk import ImpactAnalysis, RiskAssessment
    from backend.app.models.intelligence import RepositoryIntelligenceRun
    from backend.app.models.root_cause import RootCauseCandidate


class RemediationStrategy(Base, TimestampMixin):
    """Persistent, snapshot-isolated remediation/investigation strategy linked to an EngineeringDecision."""

    __tablename__ = "remediation_strategies"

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
    snapshot_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("repository_snapshots.id", ondelete="CASCADE"),
        nullable=False,
    )
    engineering_decision_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("engineering_decisions.id", ondelete="CASCADE"),
        nullable=False,
    )
    root_cause_candidate_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("root_cause_candidates.id", ondelete="SET NULL"),
        nullable=True,
    )
    impact_analysis_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("impact_analyses.id", ondelete="SET NULL"),
        nullable=True,
    )
    risk_assessment_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("risk_assessments.id", ondelete="SET NULL"),
        nullable=True,
    )
    intelligence_run_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("repository_intelligence_runs.id", ondelete="SET NULL"),
        nullable=True,
    )

    # Deterministic identity & taxonomy classification
    strategy_key: Mapped[str] = mapped_column(String(64), nullable=False)
    strategy_code: Mapped[str] = mapped_column(String(64), nullable=False)
    strategy_category: Mapped[str] = mapped_column(String(48), nullable=False)

    # Lifecycle & selection group state
    eligibility_tier: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False)
    selection_status: Mapped[str] = mapped_column(String(32), default="candidate", nullable=False)
    selection_group_key: Mapped[str] = mapped_column(String(128), nullable=False)
    recommendation_rank: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_primary_recommendation: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    requires_code_modification: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    # Descriptive & ordinal evaluation characteristics
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    technical_description: Mapped[str] = mapped_column(Text, nullable=False)
    proposed_approach: Mapped[str] = mapped_column(Text, nullable=False)
    expected_outcome: Mapped[str] = mapped_column(Text, nullable=False)
    scope_tier: Mapped[str] = mapped_column(String(32), nullable=False)
    suitability_tier: Mapped[str] = mapped_column(String(32), nullable=False)
    complexity_tier: Mapped[str] = mapped_column(String(32), nullable=False)
    regression_risk_tier: Mapped[str] = mapped_column(String(32), nullable=False)
    reversibility_tier: Mapped[str] = mapped_column(String(32), nullable=False)
    confidence_score: Mapped[float] = mapped_column(Float, nullable=False)
    confidence_tier: Mapped[str] = mapped_column(String(16), nullable=False)

    # Structured evidence, evaluation dimensions & Phase 7 read-only metadata (JSONB on PostgreSQL)
    evaluation_dimensions_json: Mapped[List[Dict[str, Any]]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    evaluation_explanation_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    supporting_evidence_ids_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    contradicting_evidence_ids_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    affected_components_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    assumptions_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    preconditions_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    technical_risks_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    uncertainty_factors_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    missing_information_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    validation_requirements_json: Mapped[List[Dict[str, Any]]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    alternatives_comparison_json: Mapped[List[Dict[str, Any]]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    rejection_reasons_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    rejection_explanation: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    phase7_compatibility_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    metadata_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )

    # Policy, taxonomy & actor provenance
    policy_id: Mapped[str] = mapped_column(String(64), nullable=False)
    policy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    taxonomy_version: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_id: Mapped[str] = mapped_column(
        String(128), default="system:strategy_engine", nullable=False
    )
    actor_type: Mapped[str] = mapped_column(String(32), default="system", nullable=False)

    # Human / authorized actor selection lifecycle (never modified implicitly by reevaluation)
    selection_actor_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    selection_actor_type: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    selected_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    selection_rationale: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Human rejection preservation
    human_rejected_actor_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    human_rejected_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    human_rejection_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Explicit supersession chain (self-referential within same repo/snapshot scope)
    superseded_by_strategy_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("remediation_strategies.id", ondelete="SET NULL"),
        nullable=True,
    )
    supersession_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    superseded_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    last_evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    # Relationships
    repository: Mapped["Repository"] = relationship("Repository")
    snapshot: Mapped["RepositorySnapshot"] = relationship("RepositorySnapshot")
    engineering_decision: Mapped["EngineeringDecision"] = relationship("EngineeringDecision")
    root_cause_candidate: Mapped[Optional["RootCauseCandidate"]] = relationship(
        "RootCauseCandidate"
    )
    impact_analysis: Mapped[Optional["ImpactAnalysis"]] = relationship("ImpactAnalysis")
    risk_assessment: Mapped[Optional["RiskAssessment"]] = relationship("RiskAssessment")
    intelligence_run: Mapped[Optional["RepositoryIntelligenceRun"]] = relationship(
        "RepositoryIntelligenceRun"
    )
    superseded_by_strategy: Mapped[Optional["RemediationStrategy"]] = relationship(
        "RemediationStrategy",
        remote_side=[id],
        foreign_keys=[superseded_by_strategy_id],
    )

    __table_args__ = (
        UniqueConstraint(
            "repository_id",
            "snapshot_id",
            "strategy_key",
            name="uq_rem_strategy_identity",
        ),
        CheckConstraint(
            "NOT (eligibility_tier = 'rejected_unsafe_or_unsupported' AND selection_status = 'selected')",
            name="ck_rem_strat_no_select_rejected",
        ),
        Index(
            "uq_rem_strat_active_selected_group",
            "repository_id",
            "snapshot_id",
            "selection_group_key",
            unique=True,
            postgresql_where=text("selection_status = 'selected' AND status = 'active'"),
            sqlite_where=text("selection_status = 'selected' AND status = 'active'"),
        ),
        Index("ix_rem_strat_repo_snap", "repository_id", "snapshot_id"),
        Index("ix_rem_strat_decision", "engineering_decision_id"),
        Index("ix_rem_strat_root_cause", "root_cause_candidate_id"),
        Index("ix_rem_strat_code", "strategy_code"),
        Index(
            "ix_rem_strat_elig_status",
            "repository_id",
            "snapshot_id",
            "eligibility_tier",
            "status",
        ),
        Index(
            "ix_rem_strat_sel_group",
            "repository_id",
            "snapshot_id",
            "selection_group_key",
            "selection_status",
        ),
        Index(
            "ix_rem_strat_policy",
            "repository_id",
            "snapshot_id",
            "policy_id",
            "policy_version",
        ),
    )
