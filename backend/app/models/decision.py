"""Persistent Engineering Decision Domain ORM model (Phase 5.5.1)."""

from datetime import datetime
from typing import TYPE_CHECKING, Any, Dict, List, Optional
import uuid

from sqlalchemy import (
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.models.base import Base, TimestampMixin
from backend.app.models.intelligence_domain import JSONB_VARIANT

if TYPE_CHECKING:
    from backend.app.models.base import Repository, RepositorySnapshot
    from backend.app.models.impact_risk import ImpactAnalysis, RiskAssessment
    from backend.app.models.intelligence import RepositoryIntelligenceRun
    from backend.app.models.root_cause import RootCauseCandidate


class EngineeringDecision(Base, TimestampMixin):
    """Persistent, deterministic engineering decision derived from Phases 5.1-5.4 intelligence."""

    __tablename__ = "engineering_decisions"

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
    root_cause_candidate_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("root_cause_candidates.id", ondelete="CASCADE"),
        nullable=False,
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

    decision_key: Mapped[str] = mapped_column(String(64), nullable=False)
    decision_outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)

    # Structured evidence & reasoning artifacts (JSONB on PostgreSQL)
    decision_reasons_json: Mapped[List[Dict[str, Any]]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    supporting_evidence_ids_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    contradicting_evidence_ids_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    missing_information_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    uncertainty_factors_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    change_triggers_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    decision_factors_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    existing_remediation_context_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )

    # Epistemic certainty & policy provenance
    confidence_score: Mapped[float] = mapped_column(Float, nullable=False)
    confidence_tier: Mapped[str] = mapped_column(String(16), nullable=False)
    policy_id: Mapped[str] = mapped_column(String(64), nullable=False)
    policy_version: Mapped[str] = mapped_column(String(32), nullable=False)

    # Trusted internal actor context (extensible for future authenticated user contexts)
    actor_id: Mapped[str] = mapped_column(
        String(128), default="system:decision_engine", nullable=False
    )
    actor_type: Mapped[str] = mapped_column(
        String(32), default="system", nullable=False
    )

    priority_rank: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    metadata_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    last_evaluated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    # Relationships
    repository: Mapped["Repository"] = relationship("Repository")
    snapshot: Mapped["RepositorySnapshot"] = relationship("RepositorySnapshot")
    root_cause_candidate: Mapped["RootCauseCandidate"] = relationship(
        "RootCauseCandidate"
    )
    impact_analysis: Mapped[Optional["ImpactAnalysis"]] = relationship(
        "ImpactAnalysis"
    )
    risk_assessment: Mapped[Optional["RiskAssessment"]] = relationship(
        "RiskAssessment"
    )
    intelligence_run: Mapped[Optional["RepositoryIntelligenceRun"]] = relationship(
        "RepositoryIntelligenceRun"
    )

    __table_args__ = (
        UniqueConstraint(
            "repository_id",
            "snapshot_id",
            "decision_key",
            name="uq_eng_decision_identity",
        ),
        Index(
            "ix_eng_dec_repo_snap_status",
            "repository_id",
            "snapshot_id",
            "status",
        ),
        Index(
            "ix_eng_dec_repo_snap_outcome",
            "repository_id",
            "snapshot_id",
            "decision_outcome",
        ),
        Index(
            "ix_eng_dec_repo_snap_policy",
            "repository_id",
            "snapshot_id",
            "policy_id",
            "policy_version",
        ),
        Index("ix_eng_dec_root_cause", "root_cause_candidate_id"),
        Index("ix_eng_dec_risk", "risk_assessment_id"),
        Index("ix_eng_dec_impact", "impact_analysis_id"),
        Index("ix_eng_dec_intel_run", "intelligence_run_id"),
    )
