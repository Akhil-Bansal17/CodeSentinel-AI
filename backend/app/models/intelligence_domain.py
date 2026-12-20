"""Persistent Intelligence Domain ORM models: Entities, Evidence & Provenance Links (Phase 5.1)."""

from datetime import datetime
from typing import TYPE_CHECKING, Any, Dict, List, Optional
import uuid

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Index,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.models.base import Base, TimestampMixin

if TYPE_CHECKING:
    from backend.app.models.base import Repository, RepositorySnapshot
    from backend.app.models.intelligence import RepositoryIntelligenceRun
    from backend.app.models.job import Job

JSONB_VARIANT = JSON().with_variant(postgresql.JSONB(astext_type=Text()), "postgresql")
REPOSITORY_SCOPE_SENTINEL = "__repository__"


class IntelligenceEntity(Base, TimestampMixin):
    """Persistent normalized engineering entity grounded in repository snapshot data."""

    __tablename__ = "intelligence_entities"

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
        ForeignKey("repository_snapshots.id", ondelete="CASCADE"),
        nullable=True,
    )
    # Non-null scope key ensures SQL uniqueness even when snapshot_id IS NULL (repository entity)
    snapshot_scope_key: Mapped[str] = mapped_column(
        String(36),
        default=REPOSITORY_SCOPE_SENTINEL,
        nullable=False,
    )
    entity_type: Mapped[str] = mapped_column(String(48), nullable=False)
    canonical_key: Mapped[str] = mapped_column(String(512), nullable=False)
    display_name: Mapped[str] = mapped_column(String(512), nullable=False)
    normalized_path: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)
    language: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    metadata_json: Mapped[Dict[str, Any]] = mapped_column(JSONB_VARIANT, default=dict, nullable=False)
    source_reference_json: Mapped[Dict[str, Any]] = mapped_column(JSONB_VARIANT, default=dict, nullable=False)

    # Relationships
    repository: Mapped["Repository"] = relationship("Repository")
    snapshot: Mapped[Optional["RepositorySnapshot"]] = relationship("RepositorySnapshot")
    evidence_links: Mapped[List["IntelligenceEvidenceEntity"]] = relationship(
        "IntelligenceEvidenceEntity",
        back_populates="entity",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        UniqueConstraint(
            "repository_id",
            "snapshot_scope_key",
            "entity_type",
            "canonical_key",
            name="uq_intel_entity_identity",
        ),
        Index("ix_intel_entities_repo_snap", "repository_id", "snapshot_id"),
        Index("ix_intel_entities_repo_snap_type", "repository_id", "snapshot_id", "entity_type"),
        Index("ix_intel_entities_repo_path", "repository_id", "normalized_path"),
    )


class IntelligenceEvidence(Base, TimestampMixin):
    """Persistent normalized engineering evidence record with full source provenance."""

    __tablename__ = "intelligence_evidence"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    evidence_key: Mapped[str] = mapped_column(String(64), nullable=False)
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
    source_engine: Mapped[str] = mapped_column(String(64), nullable=False)
    source_record_type: Mapped[str] = mapped_column(String(64), nullable=False)
    source_record_id: Mapped[str] = mapped_column(String(128), nullable=False)
    source_run_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True)
    intelligence_run_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("repository_intelligence_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    child_job_id: Mapped[Optional[str]] = mapped_column(
        String(36),
        ForeignKey("jobs.id", ondelete="SET NULL"),
        nullable=True,
    )
    evidence_category: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    original_severity: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    severity_mapping_rule: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    location_json: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONB_VARIANT, nullable=True)
    metadata_json: Mapped[Dict[str, Any]] = mapped_column(JSONB_VARIANT, default=dict, nullable=False)
    provenance_json: Mapped[Dict[str, Any]] = mapped_column(JSONB_VARIANT, default=dict, nullable=False)
    source_created_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    normalized_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    normalizer_version: Mapped[str] = mapped_column(String(32), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(32), nullable=False)

    # Relationships
    repository: Mapped["Repository"] = relationship("Repository")
    snapshot: Mapped["RepositorySnapshot"] = relationship("RepositorySnapshot")
    intelligence_run: Mapped[Optional["RepositoryIntelligenceRun"]] = relationship("RepositoryIntelligenceRun")
    child_job: Mapped[Optional["Job"]] = relationship("Job")
    entity_links: Mapped[List["IntelligenceEvidenceEntity"]] = relationship(
        "IntelligenceEvidenceEntity",
        back_populates="evidence",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        UniqueConstraint("evidence_key", name="uq_intel_evidence_key"),
        Index("ix_intel_evidence_repo_snap", "repository_id", "snapshot_id"),
        Index("ix_intel_evidence_repo_snap_engine", "repository_id", "snapshot_id", "source_engine"),
        Index("ix_intel_evidence_repo_snap_cat", "repository_id", "snapshot_id", "evidence_category"),
        Index("ix_intel_evidence_source", "source_engine", "source_record_id"),
        Index("ix_intel_evidence_intel_run", "intelligence_run_id"),
    )


class IntelligenceEvidenceEntity(Base, TimestampMixin):
    """Many-to-many association binding normalized evidence to affected engineering entities."""

    __tablename__ = "intelligence_evidence_entities"

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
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
    relationship_type: Mapped[str] = mapped_column(String(64), nullable=False)
    source_reference_json: Mapped[Dict[str, Any]] = mapped_column(JSONB_VARIANT, default=dict, nullable=False)
    confidence: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    metadata_json: Mapped[Dict[str, Any]] = mapped_column(JSONB_VARIANT, default=dict, nullable=False)

    # Relationships
    evidence: Mapped["IntelligenceEvidence"] = relationship("IntelligenceEvidence", back_populates="entity_links")
    entity: Mapped["IntelligenceEntity"] = relationship("IntelligenceEntity", back_populates="evidence_links")

    __table_args__ = (
        UniqueConstraint(
            "evidence_id",
            "entity_id",
            "relationship_type",
            name="uq_intel_ev_entity_rel",
        ),
        Index("ix_intel_ev_ent_entity_rel", "entity_id", "relationship_type"),
        Index("ix_intel_ev_ent_evidence", "evidence_id"),
        Index("ix_intel_ev_ent_repo_snap", "repository_id", "snapshot_id"),
    )
