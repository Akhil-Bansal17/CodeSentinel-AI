"""Persistent Cross-Engine Correlation ORM models (Phase 5.2)."""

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
    from backend.app.models.intelligence_domain import IntelligenceEntity, IntelligenceEvidence


class CorrelationGroup(Base, TimestampMixin):
    """Persistent evidence-backed correlation group scoped strictly to a repository snapshot."""

    __tablename__ = "correlation_groups"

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
    correlation_key: Mapped[str] = mapped_column(String(64), nullable=False)
    correlation_type: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False)
    is_contextual: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    confidence_tier: Mapped[str] = mapped_column(String(16), nullable=False)
    confidence_method: Mapped[str] = mapped_column(String(64), nullable=False)
    confidence_factors_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    limitations: Mapped[str] = mapped_column(Text, nullable=False)
    rule_id: Mapped[str] = mapped_column(String(64), nullable=False)
    rule_version: Mapped[str] = mapped_column(String(32), nullable=False)
    source_engines_json: Mapped[List[str]] = mapped_column(
        JSONB_VARIANT, default=list, nullable=False
    )
    evidence_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    entity_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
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
    memberships: Mapped[List["CorrelationMembership"]] = relationship(
        "CorrelationMembership",
        back_populates="correlation_group",
        cascade="all, delete-orphan",
        order_by="CorrelationMembership.evidence_id, CorrelationMembership.entity_id",
    )

    __table_args__ = (
        UniqueConstraint(
            "repository_id",
            "snapshot_id",
            "correlation_key",
            name="uq_corr_group_identity",
        ),
        Index("ix_corr_groups_repo_snap_status", "repository_id", "snapshot_id", "status"),
        Index("ix_corr_groups_repo_snap_type", "repository_id", "snapshot_id", "correlation_type"),
        Index("ix_corr_groups_rule", "rule_id", "rule_version"),
        Index("ix_corr_groups_intel_run", "intelligence_run_id"),
    )


class CorrelationMembership(Base, TimestampMixin):
    """Associates normalized evidence and verified entities with a CorrelationGroup."""

    __tablename__ = "correlation_memberships"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    correlation_group_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("correlation_groups.id", ondelete="CASCADE"),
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
    entity_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("intelligence_entities.id", ondelete="CASCADE"),
        nullable=False,
    )
    relationship_role: Mapped[str] = mapped_column(String(64), nullable=False)
    relationship_explanation: Mapped[str] = mapped_column(Text, nullable=False)
    provenance_reference_json: Mapped[Dict[str, Any]] = mapped_column(
        JSONB_VARIANT, default=dict, nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False)

    # Relationships
    correlation_group: Mapped["CorrelationGroup"] = relationship(
        "CorrelationGroup", back_populates="memberships"
    )
    evidence: Mapped["IntelligenceEvidence"] = relationship("IntelligenceEvidence")
    entity: Mapped["IntelligenceEntity"] = relationship("IntelligenceEntity")

    __table_args__ = (
        UniqueConstraint(
            "correlation_group_id",
            "evidence_id",
            "entity_id",
            "relationship_role",
            name="uq_corr_membership_edge",
        ),
        Index("ix_corr_memberships_group", "correlation_group_id"),
        Index("ix_corr_memberships_evidence", "evidence_id"),
        Index("ix_corr_memberships_entity", "entity_id"),
        Index("ix_corr_memberships_repo_snap", "repository_id", "snapshot_id"),
    )
