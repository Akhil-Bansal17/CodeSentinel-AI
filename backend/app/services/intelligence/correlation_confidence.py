"""Centralized, reproducible confidence scoring for Cross-Engine Correlations (Phase 5.2)."""

from typing import Dict, Sequence

from backend.app.services.intelligence.contracts import (
    EntityType,
    NormalizedEntityContract,
    NormalizedEvidenceContract,
    ProvenanceLinkStatus,
)
from backend.app.services.intelligence.correlation_contracts import (
    ConfidenceAssessment,
    ConfidenceTier,
    CorrelationRuleDefinition,
)


class CorrelationConfidenceService:
    """Computes explainable deterministic confidence scores from verified correlation inputs.

    Methodology (sum of 6 bounded factors, capped per rule):
      1. entity_identity_strength (0.00 - 0.25): specificity of anchor entities.
      2. relationship_verification (0.00 - 0.25): strength of verified graph/FK/span linkage.
      3. provenance_reliability (0.00 - 0.15): fraction of verified evidence records.
      4. evidence_specificity (0.00 - 0.15): ratio of evidence with coordinates, CVEs, or rule IDs.
      5. cross_engine_agreement (0.00 - 0.10): presence of >= 2 distinct engines.
      6. snapshot_consistency (0.00 - 0.10): strict repository + snapshot alignment.

    Missing or contextual evidence never inflates confidence, and Rule E contextual
    associations are hard-capped at <= 0.45 so they remain distinct from strong evidence.
    """

    METHOD_NAME = "deterministic_weighted_factors_v1"

    @classmethod
    def score(
        cls,
        *,
        rule: CorrelationRuleDefinition,
        evidence_items: Sequence[NormalizedEvidenceContract],
        entities: Sequence[NormalizedEntityContract],
        relationship_strength: str,
        repository_id: str,
        snapshot_id: str,
    ) -> ConfidenceAssessment:
        """Calculate deterministic ConfidenceAssessment for a correlation group candidate."""
        if not evidence_items:
            return ConfidenceAssessment(
                confidence=0.0,
                confidence_tier=ConfidenceTier.LOW,
                confidence_method=rule.confidence_method,
                factors={},
                max_cap_applied=rule.max_confidence,
                rationale="No verified evidence items supplied.",
            )

        # 1. Entity identity strength (max 0.25)
        ent_types = {e.entity_type for e in entities}
        if ent_types.intersection({EntityType.FUNCTION, EntityType.CLASS, EntityType.SYMBOL, EntityType.DEPENDENCY}):
            id_strength = 0.25
        elif EntityType.MODULE in ent_types:
            id_strength = 0.18
        elif EntityType.FILE in ent_types:
            id_strength = 0.08
        else:
            id_strength = 0.05

        # 2. Relationship verification strength (max 0.25)
        rel_map = {
            "exact_entity_or_edge": 0.25,
            "verified_import_edge": 0.24,
            "verified_span_containment": 0.22,
            "verified_graph_cycle_or_violation": 0.20,
            "verified_contributing_run": 0.20,
            "contextual_colocation": 0.06,
        }
        rel_score = rel_map.get(relationship_strength, 0.06)

        # 3. Provenance reliability (max 0.15)
        verified_count = sum(
            1
            for ev in evidence_items
            if ev.provenance.link_status == ProvenanceLinkStatus.VERIFIED
            and bool(ev.provenance.source_record_id)
        )
        verified_ratio = verified_count / len(evidence_items)
        prov_score = round(0.15 * verified_ratio, 4)

        # 4. Evidence specificity (max 0.15)
        specific_count = sum(
            1
            for ev in evidence_items
            if (
                (ev.location is not None and (ev.location.start_line is not None or ev.location.symbol_name is not None))
                or "advisory_id" in (ev.metadata or {})
                or "rule_id" in (ev.metadata or {})
                or "cycle_id" in (ev.metadata or {})
            )
        )
        spec_score = round(0.15 * (specific_count / len(evidence_items)), 4)

        # 5. Cross-engine agreement (max 0.10)
        distinct_engines = {ev.source_engine for ev in evidence_items}
        engine_score = 0.10 if len(distinct_engines) >= 2 else 0.04

        # 6. Snapshot consistency (max 0.10)
        same_scope = all(
            ev.repository_id == repository_id and ev.snapshot_id == snapshot_id
            for ev in evidence_items
        ) and all(
            e.repository_id == repository_id
            and (e.snapshot_id is None or e.snapshot_id == snapshot_id)
            for e in entities
        )
        snap_score = 0.10 if same_scope else 0.0

        factors: Dict[str, float] = {
            "entity_identity_strength": id_strength,
            "relationship_verification": rel_score,
            "provenance_reliability": prov_score,
            "evidence_specificity": spec_score,
            "cross_engine_agreement": engine_score,
            "snapshot_consistency": snap_score,
        }

        raw_total = sum(factors.values())
        capped = round(min(rule.max_confidence, max(0.0, raw_total)), 4)
        if rule.is_contextual:
            capped = min(capped, 0.45)

        if capped >= 0.75:
            tier = ConfidenceTier.HIGH
        elif capped >= 0.50:
            tier = ConfidenceTier.MEDIUM
        else:
            tier = ConfidenceTier.LOW

        rationale = (
            f"Computed via {rule.confidence_method} from verified factors "
            f"(entity={id_strength:.2f}, rel={rel_score:.2f}, prov={prov_score:.2f}, "
            f"spec={spec_score:.2f}, engines={engine_score:.2f}, snap={snap_score:.2f}; cap={rule.max_confidence:.2f})."
        )
        return ConfidenceAssessment(
            confidence=capped,
            confidence_tier=tier,
            confidence_method=rule.confidence_method,
            factors=factors,
            max_cap_applied=rule.max_confidence,
            rationale=rationale,
        )
