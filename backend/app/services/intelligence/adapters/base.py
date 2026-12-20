"""Base interface and bundle helpers for Intelligence Domain engine adapters (Phase 5.1)."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, Optional

from sqlalchemy.orm import Session

from backend.app.services.intelligence.contracts import (
    AdapterExtractionResult,
    EvidenceEntityLinkContract,
    NormalizedEntityContract,
    NormalizedEvidenceContract,
    RejectedRecordDetail,
    SourceEngine,
)


@dataclass(frozen=True)
class AdapterContext:
    """Validated repository & snapshot context passed into engine adapters."""

    db: Session
    repository_id: str
    snapshot_id: str
    intelligence_run_id: Optional[str] = None
    child_job_id: Optional[str] = None
    source_run_id: Optional[str] = None
    max_records: int = 2000


class AdapterBundleAccumulator:
    """Deduplicates entities, evidence, and entity-links inside a single adapter run."""

    def __init__(self, source_engine: SourceEngine) -> None:
        self.source_engine = source_engine
        self.entities: Dict[str, NormalizedEntityContract] = {}
        self.evidence: Dict[str, NormalizedEvidenceContract] = {}
        self.evidence_links_map: Dict[str, Dict[str, EvidenceEntityLinkContract]] = {}
        self.links: Dict[str, EvidenceEntityLinkContract] = {}
        self.rejected: list[RejectedRecordDetail] = []

    def add_entity(self, entity: NormalizedEntityContract) -> NormalizedEntityContract:
        existing = self.entities.get(entity.id)
        if existing is None:
            self.entities[entity.id] = entity
            return entity
        return existing

    def add_evidence(self, ev: NormalizedEvidenceContract) -> NormalizedEvidenceContract:
        if ev.id not in self.evidence:
            self.evidence[ev.id] = ev
            self.evidence_links_map[ev.id] = {}
        for link in ev.entity_references:
            self.add_link(ev.id, link)
        return self.evidence[ev.id]

    def add_link(self, evidence_id: str, link: EvidenceEntityLinkContract) -> None:
        self.links[link.id] = link
        if evidence_id not in self.evidence_links_map:
            self.evidence_links_map[evidence_id] = {}
        self.evidence_links_map[evidence_id][link.id] = link

    def reject(
        self,
        *,
        source_record_type: str,
        source_record_id: Optional[str],
        reason_code: str,
        message: str,
    ) -> None:
        self.rejected.append(
            RejectedRecordDetail(
                source_engine=self.source_engine.value,
                source_record_type=source_record_type,
                source_record_id=source_record_id,
                reason_code=reason_code,
                message=message,
            )
        )

    def build(self) -> AdapterExtractionResult:
        final_evidence: list[NormalizedEvidenceContract] = []
        for ev_id, ev in self.evidence.items():
            linked = list(self.evidence_links_map.get(ev_id, {}).values())
            final_evidence.append(ev.model_copy(update={"entity_references": linked}))
        return AdapterExtractionResult(
            source_engine=self.source_engine,
            entities=list(self.entities.values()),
            evidence=final_evidence,
            links=list(self.links.values()),
            rejected_records=list(self.rejected),
        )


class EngineNormalizationAdapter(ABC):
    """Contract for per-engine adapters translating persisted rows into domain records."""

    source_engine: SourceEngine

    @abstractmethod
    def extract(self, ctx: AdapterContext) -> AdapterExtractionResult:
        """Read persisted engine records for ctx.snapshot_id and normalize them safely."""


def utc_now() -> datetime:
    """Shared UTC timestamp helper for adapters."""
    return datetime.now(timezone.utc)
