"""Persistent Impact Analysis & Risk Prioritization ORM models (Phase 5.4)."""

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
    from backend.app.models.intelligence import RepositoryIntelligenceRun
    from backend.app.models.intelligence_domain import IntelligenceEntity
    from backend.app.models.root_cause import RootCauseCandidate


class ImpactAnalysis(Base, TimestampMixin):
    """Persistent bounded blast-radius and impact-path analysis for a RootCauseCandidate."""

    __tablename__ = "impact_analyses"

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
    intelligence_run_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("repository_intelligence_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    impact_key: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False)
    primary_classification: Mapped[str] = mapped_column(String(32), nullable=False)

    # Bounded blast-radius metrics
    direct_entity_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    indirect_entity_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    contextual_entity_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    unknown_entity_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    affected_files_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    affected_symbols_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    affected_modules_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    affected_packages_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    affected_dependencies_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_propagation_depth: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    evidence_coverage_ratio: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    path_reliability_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    blast_radius_summary_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    impact_paths_json: Mapped[List[Dict[str, Any]]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    limitations: Mapped[str] = mapped_column(Text, nullable=False)
    methodology_version: Mapped[str] = mapped_column(String(64), nullable=False)
    metadata_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    last_evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    # Relationships
    repository: Mapped["Repository"] = relationship("Repository")
    snapshot: Mapped["RepositorySnapshot"] = relationship("RepositorySnapshot")
    root_cause_candidate: Mapped["RootCauseCandidate"] = relationship("RootCauseCandidate")
    intelligence_run: Mapped[Optional["RepositoryIntelligenceRun"]] = relationship(
        "RepositoryIntelligenceRun"
    )
    nodes: Mapped[List["ImpactNode"]] = relationship(
        "ImpactNode",
        back_populates="impact_analysis",
        cascade="all, delete-orphan",
        order_by="ImpactNode.propagation_depth, ImpactNode.entity_canonical_key",
    )

    __table_args__ = (
        UniqueConstraint(
            "repository_id",
            "snapshot_id",
            "impact_key",
            name="uq_impact_analysis_identity",
        ),
        Index("ix_impact_repo_snap_status", "repository_id", "snapshot_id", "status"),
        Index("ix_impact_repo_snap_class", "repository_id", "snapshot_id", "primary_classification"),
        Index("ix_impact_root_cause", "root_cause_candidate_id"),
        Index("ix_impact_intel_run", "intelligence_run_id"),
    )


class ImpactNode(Base, TimestampMixin):
    """Normalized affected or reachable entity node within a bounded ImpactAnalysis."""

    __tablename__ = "impact_nodes"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    impact_analysis_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("impact_analyses.id", ondelete="CASCADE"),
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
    entity_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("intelligence_entities.id", ondelete="SET NULL"),
        nullable=True,
    )
    node_key: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(48), nullable=False)
    entity_display_name: Mapped[str] = mapped_column(String(512), nullable=False)
    entity_canonical_key: Mapped[str] = mapped_column(String(512), nullable=False)
    normalized_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    impact_classification: Mapped[str] = mapped_column(String(32), nullable=False)
    relationship_classification: Mapped[str] = mapped_column(String(32), nullable=False)
    propagation_depth: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_verified_reach: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    path_reliability: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    supporting_evidence_ids_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    propagation_path_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False)

    # Relationships
    impact_analysis: Mapped["ImpactAnalysis"] = relationship(
        "ImpactAnalysis", back_populates="nodes"
    )
    entity: Mapped[Optional["IntelligenceEntity"]] = relationship("IntelligenceEntity")

    __table_args__ = (
        UniqueConstraint(
            "impact_analysis_id",
            "node_key",
            name="uq_impact_node_identity",
        ),
        Index("ix_impact_nodes_analysis", "impact_analysis_id"),
        Index("ix_impact_nodes_repo_snap_type", "repository_id", "snapshot_id", "entity_type"),
        Index(
            "ix_impact_nodes_repo_snap_class",
            "repository_id",
            "snapshot_id",
            "impact_classification",
        ),
        Index("ix_impact_nodes_entity", "entity_id"),
    )


class RiskAssessment(Base, TimestampMixin):
    """Persistent transparent engineering risk assessment & deterministic prioritization."""

    __tablename__ = "risk_assessments"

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
    intelligence_run_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("repository_intelligence_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    risk_key: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False)

    # Tier & separated magnitude vs confidence
    risk_tier: Mapped[str] = mapped_column(String(16), nullable=False)
    risk_magnitude_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    risk_confidence_score: Mapped[float] = mapped_column(Float, nullable=False)
    confidence_tier: Mapped[str] = mapped_column(String(16), nullable=False)

    # Deterministic priority ordering
    priority_rank: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    priority_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)

    # Source metadata snapshots (avoid N+1 joins while preserving FKs)
    candidate_type: Mapped[str] = mapped_column(String(64), nullable=False)
    verification_status: Mapped[str] = mapped_column(String(32), nullable=False)
    source_max_severity: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    competing_hypotheses_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # Full explainability
    contributing_factors_json: Mapped[List[Dict[str, Any]]] = mapped_column(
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
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    limitations: Mapped[str] = mapped_column(Text, nullable=False)
    methodology_version: Mapped[str] = mapped_column(String(64), nullable=False)
    metadata_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    last_evaluated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    # Relationships
    repository: Mapped["Repository"] = relationship("Repository")
    snapshot: Mapped["RepositorySnapshot"] = relationship("RepositorySnapshot")
    root_cause_candidate: Mapped["RootCauseCandidate"] = relationship("RootCauseCandidate")
    impact_analysis: Mapped[Optional["ImpactAnalysis"]] = relationship("ImpactAnalysis")
    intelligence_run: Mapped[Optional["RepositoryIntelligenceRun"]] = relationship(
        "RepositoryIntelligenceRun"
    )

    __table_args__ = (
        UniqueConstraint(
            "repository_id",
            "snapshot_id",
            "risk_key",
            name="uq_risk_assessment_identity",
        ),
        Index("ix_risk_repo_snap_status", "repository_id", "snapshot_id", "status"),
        Index("ix_risk_repo_snap_tier", "repository_id", "snapshot_id", "risk_tier"),
        Index("ix_risk_repo_snap_priority", "repository_id", "snapshot_id", "priority_score"),
        Index("ix_risk_repo_snap_verif", "repository_id", "snapshot_id", "verification_status"),
        Index("ix_risk_root_cause", "root_cause_candidate_id"),
        Index("ix_risk_impact", "impact_analysis_id"),
        Index("ix_risk_intel_run", "intelligence_run_id"),
    )
