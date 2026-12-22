"""Dedicated reproducible Root Cause Analysis confidence & verification service (Phase 5.3)."""

from typing import Dict, Sequence, Tuple

from backend.app.services.intelligence.contracts import (
    NormalizedEvidenceContract,
    ProvenanceLinkStatus,
)
from backend.app.services.intelligence.rca_contracts import (
    RCAConfidenceAssessment,
    RCAConfidenceTier,
    RootCauseRuleDefinition,
    VerificationStatus,
)
from backend.app.services.intelligence.rca_identity import dedup_evidence_signature


class RootCauseConfidenceService:
    """Calculates deterministic RCA confidence distinct from Phase 5.2 correlation confidence.

    Factors (positive contribution up to 1.00, before rule caps and penalties):
      - directness_of_support (0.00 - 0.25): verified direct code/symbol/advisory link.
      - relationship_strength (0.00 - 0.25): verified structural/import/cycle proof vs weak co-location.
      - provenance_reliability (0.00 - 0.15): fraction of verified evidence provenance records.
      - evidence_specificity (0.00 - 0.15): concrete coordinates/CVE/rule specificity.
      - independent_corroboration (0.00 - 0.10): strictly deduplicated distinct evidence signals (duplicates add 0.0).
      - snapshot_consistency (0.00 - 0.10): repository & snapshot scope integrity.

    Penalties applied deterministically:
      - missing_evidence_penalty: 0.06 per missing verification gap (capped at 0.30).
      - contradiction_penalty: 0.15 per independent contradicting signal (capped at 0.45).
      - strong_alternative_penalty: 0.08 when an equally strong alternative explanation exists.
    """

    METHOD_NAME = "rca_evidence_weighted_v1"

    @classmethod
    def deduplicate_independent_evidence(
        cls, evidence_items: Sequence[NormalizedEvidenceContract]
    ) -> Tuple[int, int]:
        """Count unique independent corroborating records, ignoring duplicate findings."""
        seen = set()
        independent = 0
        duplicates = 0
        for ev in evidence_items:
            sig = dedup_evidence_signature(
                source_engine=ev.source_engine.value,
                source_record_type=ev.source_record_type,
                metadata=ev.metadata,
                file_path=ev.location.file_path if ev.location else None,
                start_line=ev.location.start_line if ev.location else None,
                evidence_id=ev.id,
            )
            if sig in seen:
                duplicates += 1
            else:
                seen.add(sig)
                independent += 1
        return independent, duplicates

    @classmethod
    def evaluate(
        cls,
        *,
        rule: RootCauseRuleDefinition,
        supporting_evidence: Sequence[NormalizedEvidenceContract],
        contradicting_evidence: Sequence[NormalizedEvidenceContract],
        relationship_tier: str,
        missing_evidence_count: int,
        has_competing_strong_alternative: bool,
        repository_id: str,
        snapshot_id: str,
    ) -> Tuple[RCAConfidenceAssessment, VerificationStatus]:
        """Compute reproducible confidence score and separate epistemic verification_status."""
        if not supporting_evidence:
            verif = (
                VerificationStatus.CONTRADICTED
                if contradicting_evidence
                else VerificationStatus.UNVERIFIED
            )
            assessment = RCAConfidenceAssessment(
                confidence_score=0.10,
                confidence_tier=RCAConfidenceTier.LOW,
                confidence_method=rule.confidence_method,
                factors={"missing_evidence_penalty": -0.30},
                independent_support_count=0,
                duplicate_support_ignored=0,
                contradicting_count=len(contradicting_evidence),
                missing_evidence_penalty=0.30,
                contradiction_penalty=0.0,
                rationale="Insufficient supporting evidence; explicitly marked as evidence gap.",
            )
            return assessment, verif

        independent_count, duplicate_count = cls.deduplicate_independent_evidence(supporting_evidence)
        indep_contra, _ = cls.deduplicate_independent_evidence(contradicting_evidence)

        # 1. Directness of supporting evidence (max 0.25)
        directness_map = {
            "verified_symbol_and_structure": 0.25,
            "verified_import_edge": 0.22,
            "verified_cycle_structure": 0.20,
            "verified_manifest_only": 0.12,
            "verified_provenance_run": 0.16,
            "insufficient_gap": 0.05,
        }
        directness = directness_map.get(relationship_tier, 0.10)

        # 2. Structural relationship strength (max 0.25)
        rel_strength_map = {
            "verified_symbol_and_structure": 0.24,
            "verified_import_edge": 0.23,
            "verified_cycle_structure": 0.21,
            "verified_manifest_only": 0.10,
            "verified_provenance_run": 0.17,
            "insufficient_gap": 0.04,
        }
        rel_strength = rel_strength_map.get(relationship_tier, 0.08)

        # 3. Provenance reliability (max 0.15)
        verified_ratio = sum(
            1
            for ev in supporting_evidence
            if ev.provenance.link_status == ProvenanceLinkStatus.VERIFIED
            and bool(ev.provenance.source_record_id)
        ) / len(supporting_evidence)
        prov_score = round(0.15 * verified_ratio, 4)

        # 4. Evidence specificity (max 0.15)
        spec_count = sum(
            1
            for ev in supporting_evidence
            if (
                (ev.location is not None and (ev.location.start_line is not None or ev.location.symbol_name is not None))
                or "advisory_id" in (ev.metadata or {})
                or "cycle_id" in (ev.metadata or {})
            )
        )
        spec_score = round(0.15 * (spec_count / len(supporting_evidence)), 4)

        # 5. Independent corroboration (max 0.10) — strictly deduplicated!
        # Needs >= 2 independent signals; 3+ independent distinct signals hits full 0.10.
        if independent_count >= 3:
            corrob_score = 0.10
        elif independent_count == 2:
            corrob_score = 0.07
        else:
            corrob_score = 0.02

        # 6. Snapshot consistency (max 0.10)
        same_scope = all(
            ev.repository_id == repository_id and ev.snapshot_id == snapshot_id
            for ev in supporting_evidence
        )
        snap_score = 0.10 if same_scope else 0.0

        # Penalties
        missing_pen = round(min(0.30, max(0, missing_evidence_count) * 0.06), 4)
        contra_pen = round(min(0.45, indep_contra * 0.15), 4)
        alt_pen = 0.08 if has_competing_strong_alternative else 0.0

        raw_score = (
            directness
            + rel_strength
            + prov_score
            + spec_score
            + corrob_score
            + snap_score
            - missing_pen
            - contra_pen
            - alt_pen
        )
        bounded_score = round(min(rule.max_confidence, max(0.05, raw_score)), 4)

        if bounded_score >= 0.72:
            tier = RCAConfidenceTier.HIGH
        elif bounded_score >= 0.48:
            tier = RCAConfidenceTier.MODERATE
        else:
            tier = RCAConfidenceTier.LOW

        # Separate verification_status: never auto-promotes to INDEPENDENTLY_VERIFIED
        if indep_contra > 0 and indep_contra >= independent_count:
            verif_status = VerificationStatus.CONTRADICTED
        elif relationship_tier == "insufficient_gap" or verified_ratio < 1.0 or independent_count < 2:
            verif_status = VerificationStatus.UNVERIFIED
        elif indep_contra > 0 or relationship_tier == "verified_manifest_only" or missing_evidence_count > 1:
            verif_status = VerificationStatus.PARTIALLY_VERIFIED
        else:
            verif_status = VerificationStatus.EVIDENCE_SUPPORTED

        factors: Dict[str, float] = {
            "directness_of_support": directness,
            "relationship_strength": rel_strength,
            "provenance_reliability": prov_score,
            "evidence_specificity": spec_score,
            "independent_corroboration": corrob_score,
            "snapshot_consistency": snap_score,
            "missing_evidence_penalty": -missing_pen,
            "contradiction_penalty": -contra_pen,
            "competing_alternative_penalty": -alt_pen,
        }
        rationale = (
            f"RCA score {bounded_score:.2f} ({tier.value}) via {rule.confidence_method}: "
            f"{independent_count} independent support signal(s) ({duplicate_count} duplicate ignored), "
            f"{indep_contra} contradicting signal(s), missing-gap penalty {missing_pen:.2f}."
        )
        assessment = RCAConfidenceAssessment(
            confidence_score=bounded_score,
            confidence_tier=tier,
            confidence_method=rule.confidence_method,
            factors=factors,
            independent_support_count=independent_count,
            duplicate_support_ignored=duplicate_count,
            contradicting_count=indep_contra,
            missing_evidence_penalty=missing_pen,
            contradiction_penalty=contra_pen,
            rationale=rationale,
        )
        return assessment, verif_status
