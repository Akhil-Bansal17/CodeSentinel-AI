"""Persistent Root Cause Analysis (RCA) ORM models for CodeSentinel AI 2.0 Phase 5.3."""

from datetime import datetime
from typing import TYPE_CHECKING, Any, Dict, List, Optional
import uuid

from sqlalchemy import (
    Boolean,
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
    from backend.app.models.correlation import CorrelationGroup
    from backend.app.models.intelligence import RepositoryIntelligenceRun
    from backend.app.models.intelligence_domain import IntelligenceEntity, IntelligenceEvidence


class RootCauseCandidate(Base, TimestampMixin):
    """Persistent evidence-backed Root Cause Candidate scoped strictly to a snapshot."""

    __tablename__ = "root_cause_candidates"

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
    intelligence_run_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("repository_intelligence_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    correlation_group_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("correlation_groups.id", ondelete="SET NULL"),
        nullable=True,
    )
    candidate_key: Mapped[str] = mapped_column(String(64), nullable=False)
    candidate_type: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="proposed", nullable=False)
    verification_status: Mapped[str] = mapped_column(
        String(32), default="unverified", nullable=False
    )
    confidence_score: Mapped[float] = mapped_column(Float, nullable=False)
    confidence_tier: Mapped[str] = mapped_column(String(16), nullable=False)
    confidence_method: Mapped[str] = mapped_column(String(64), nullable=False)
    confidence_factors_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    reasoning_summary: Mapped[str] = mapped_column(Text, nullable=False)
    evidence_chain_json: Mapped[List[Dict[str, Any]]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    alternative_hypotheses_json: Mapped[List[Dict[str, Any]]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    causal_graph_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    missing_evidence_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    limitations: Mapped[str] = mapped_column(Text, nullable=False)
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_version: Mapped[str] = mapped_column(String(32), nullable=False)
    correlation_group_ids_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    supporting_evidence_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    contradicting_evidence_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    metadata_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    last_evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    # Relationships
    repository: Mapped["Repository"] = relationship("Repository")
    snapshot: Mapped["RepositorySnapshot"] = relationship("RepositorySnapshot")
    intelligence_run: Mapped[Optional["RepositoryIntelligenceRun"]] = relationship(
        "RepositoryIntelligenceRun"
    )
    correlation_group: Mapped[Optional["CorrelationGroup"]] = relationship("CorrelationGroup")
    evidence_links: Mapped[List["RootCauseEvidence"]] = relationship(
        "RootCauseEvidence",
        back_populates="candidate",
        cascade="all, delete-orphan",
        order_by="RootCauseEvidence.evidence_role, RootCauseEvidence.evidence_id",
    )

    __table_args__ = (
        UniqueConstraint(
            "repository_id",
            "snapshot_id",
            "candidate_key",
            name="uq_rca_candidate_identity",
        ),
        Index("ix_rca_cand_repo_snap_status", "repository_id", "snapshot_id", "status"),
        Index("ix_rca_cand_repo_snap_type", "repository_id", "snapshot_id", "candidate_type"),
        Index("ix_rca_cand_repo_snap_verif", "repository_id", "snapshot_id", "verification_status"),
        Index("ix_rca_cand_corr_group", "correlation_group_id"),
        Index("ix_rca_cand_intel_run", "intelligence_run_id"),
    )


class RootCauseEvidence(Base, TimestampMixin):
    """Links a RootCauseCandidate to supporting, symptom, contradicting, or gap evidence."""

    __tablename__ = "root_cause_evidence"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    root_cause_candidate_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("root_cause_candidates.id", ondelete="CASCADE"),
        nullable=False,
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
    evidence_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("intelligence_evidence.id", ondelete="CASCADE"),
        nullable=False,
    )
    entity_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("intelligence_entities.id", ondelete="SET NULL"),
        nullable=True,
    )
    evidence_role: Mapped[str] = mapped_column(String(32), nullable=False)
    support_strength: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    is_independent: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    provenance_reference_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False)

    # Relationships
    candidate: Mapped["RootCauseCandidate"] = relationship(
        "RootCauseCandidate", back_populates="evidence_links"
    )
    evidence: Mapped["IntelligenceEvidence"] = relationship("IntelligenceEvidence")
    entity: Mapped[Optional["IntelligenceEntity"]] = relationship("IntelligenceEntity")

    __table_args__ = (
        UniqueConstraint(
            "root_cause_candidate_id",
            "evidence_id",
            "evidence_role",
            name="uq_rca_cand_evidence_role",
        ),
        Index("ix_rca_ev_candidate", "root_cause_candidate_id"),
        Index("ix_rca_ev_evidence", "evidence_id"),
        Index("ix_rca_ev_entity", "entity_id"),
        Index("ix_rca_ev_repo_snap", "repository_id", "snapshot_id"),
    )
