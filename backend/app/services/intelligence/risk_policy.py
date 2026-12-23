"""Deterministic, auditable Risk Assessment & Prioritization Policy (Phase 5.4)."""

from typing import Any, Dict, List, Optional, Sequence, Tuple

from backend.app.services.intelligence.contracts import EvidenceCategory
from backend.app.services.intelligence.rca_contracts import (
    RootCauseCandidateType,
    RootCauseEvidenceRole,
    VerificationStatus,
)
from backend.app.services.intelligence.rca_identity import dedup_evidence_signature
from backend.app.services.intelligence.risk_contracts import (
    RISK_METHODOLOGY_VERSION,
    RiskAssessmentDraft,
    RiskConfidenceTier,
    RiskContributingFactor,
    RiskStatus,
    RiskTier,
)
from backend.app.services.intelligence.risk_identity import build_risk_key

_SEVERITY_VALUES = {
    "critical": 1.00,
    "high": 0.78,
    "medium": 0.52,
    "low": 0.25,
    "info": 0.10,
}

_VERIF_STRENGTH = {
    VerificationStatus.INDEPENDENTLY_VERIFIED.value: 1.00,
    VerificationStatus.EVIDENCE_SUPPORTED.value: 0.80,
    VerificationStatus.PARTIALLY_VERIFIED.value: 0.55,
    VerificationStatus.UNVERIFIED.value: 0.30,
    VerificationStatus.CONTRADICTED.value: 0.10,
}

_TIER_ORDER = {
    RiskTier.CRITICAL.value: 5,
    RiskTier.HIGH.value: 4,
    RiskTier.MEDIUM.value: 3,
    RiskTier.LOW.value: 2,
    RiskTier.UNASSESSED.value: 1,
}

_VERIF_PRIORITY = {
    VerificationStatus.INDEPENDENTLY_VERIFIED.value: 5,
    VerificationStatus.EVIDENCE_SUPPORTED.value: 4,
    VerificationStatus.PARTIALLY_VERIFIED.value: 3,
    VerificationStatus.UNVERIFIED.value: 2,
    VerificationStatus.CONTRADICTED.value: 1,
}


class RiskEvidenceInput:
    """Normalized minimal evidence record input for risk assessment deduplication."""

    __slots__ = (
        "evidence_id",
        "evidence_role",
        "source_engine",
        "source_record_type",
        "evidence_category",
        "severity",
        "metadata",
        "file_path",
        "start_line",
        "is_independent",
    )

    def __init__(
        self,
        *,
        evidence_id: str,
        evidence_role: str,
        source_engine: str,
        source_record_type: str,
        evidence_category: str,
        severity: Optional[str],
        metadata: Optional[Dict[str, Any]] = None,
        file_path: Optional[str] = None,
        start_line: Optional[int] = None,
        is_independent: bool = True,
    ) -> None:
        self.evidence_id = evidence_id
        self.evidence_role = evidence_role
        self.source_engine = source_engine
        self.source_record_type = source_record_type
        self.evidence_category = evidence_category
        self.severity = severity
        self.metadata = metadata or {}
        self.file_path = file_path
        self.start_line = start_line
        self.is_independent = is_independent


class RiskScoringPolicy:
    """Transparent scoring policy separating Risk Magnitude & Tier from Epistemic Confidence."""

    METHODOLOGY_VERSION = RISK_METHODOLOGY_VERSION

    @classmethod
    def deduplicate_evidence(
        cls, items: Sequence[RiskEvidenceInput]
    ) -> Tuple[List[RiskEvidenceInput], List[RiskEvidenceInput], int]:
        """Deduplicate supporting and contradicting signals so correlated noise never inflates risk."""
        seen_supp = set()
        seen_contra = set()
        dedup_supp: List[RiskEvidenceInput] = []
        dedup_contra: List[RiskEvidenceInput] = []
        duplicates_removed = 0

        for item in sorted(items, key=lambda x: (x.evidence_role, x.evidence_id)):
            sig = dedup_evidence_signature(
                source_engine=item.source_engine,
                source_record_type=item.source_record_type,
                metadata=item.metadata,
                file_path=item.file_path,
                start_line=item.start_line,
                evidence_id=item.evidence_id,
            )
            if item.evidence_role == RootCauseEvidenceRole.CONTRADICTING.value:
                if sig in seen_contra:
                    duplicates_removed += 1
                    continue
                seen_contra.add(sig)
                dedup_contra.append(item)
            else:
                if not item.is_independent or sig in seen_supp:
                    duplicates_removed += 1
                    continue
                seen_supp.add(sig)
                dedup_supp.append(item)

        return dedup_supp, dedup_contra, duplicates_removed

    @classmethod
    def assess_candidate(
        cls,
        *,
        repository_id: str,
        snapshot_id: str,
        intelligence_run_id: Optional[str],
        candidate_id: str,
        candidate_type: str,
        candidate_title: str,
        verification_status: str,
        rca_confidence_score: float,
        missing_evidence: List[str],
        alternative_hypotheses: List[Dict[str, Any]],
        evidence_inputs: Sequence[RiskEvidenceInput],
        impact_summary: Optional[Dict[str, Any]],
        has_verified_import_edge: bool,
    ) -> RiskAssessmentDraft:
        """Compute deterministic risk assessment with full factor breakdown and uncertainty penalties."""
        dedup_supp, dedup_contra, dup_removed = cls.deduplicate_evidence(evidence_inputs)

        factors: List[RiskContributingFactor] = []
        missing_info: List[str] = list(missing_evidence)
        known_weight_sum = 0.0
        weighted_score_sum = 0.0

        # 1. Source finding severity (weight 0.30) — unknown if no scored findings
        sev_candidates = [
            (_SEVERITY_VALUES[s.severity.lower()], s.severity.lower())
            for s in dedup_supp
            if s.severity and s.severity.lower() in _SEVERITY_VALUES
        ]
        max_sev_val: Optional[float] = None
        max_sev_label: Optional[str] = None
        if sev_candidates:
            max_sev_val, max_sev_label = max(sev_candidates, key=lambda x: x[0])
            known_weight_sum += 0.30
            contrib = round(max_sev_val * 0.30, 4)
            weighted_score_sum += contrib
            factors.append(
                RiskContributingFactor(
                    factor_id="source_severity",
                    label="Maximum Source Severity",
                    raw_value=max_sev_label,
                    normalized_value=max_sev_val,
                    weight=0.30,
                    contribution=contrib,
                    source="intelligence_evidence (deduplicated)",
                    is_known=True,
                    explanation=f"Highest severity across deduplicated supporting evidence is '{max_sev_label}'.",
                )
            )
        else:
            missing_info.append("Source severity is unknown or unrecorded for supporting evidence.")
            factors.append(
                RiskContributingFactor(
                    factor_id="source_severity",
                    label="Maximum Source Severity",
                    raw_value="unknown",
                    normalized_value=None,
                    weight=0.30,
                    contribution=0.0,
                    source="intelligence_evidence",
                    is_known=False,
                    explanation="Unknown factor: treated as unknown without assuming low or critical severity.",
                )
            )

        # 2. Impact magnitude (weight 0.25) — unknown if impact missing or only unknown/contextual reach
        impact_id: Optional[str] = None
        impact_known = False
        impact_norm: Optional[float] = None
        if impact_summary is not None:
            impact_id = str(impact_summary.get("id") or "") or None
            direct_c = int(impact_summary.get("direct_entity_count") or 0)
            indirect_c = int(impact_summary.get("indirect_entity_count") or 0)
            prim_class = str(impact_summary.get("primary_classification") or "unknown")
            if direct_c > 0 or indirect_c > 0:
                impact_known = True
                # Bounded logarithmic/saturating magnitude across direct (full) + indirect (0.5 weight)
                effective_span = direct_c + 0.5 * indirect_c
                impact_norm = round(min(1.0, effective_span / 6.0), 4)
                known_weight_sum += 0.25
                contrib = round(impact_norm * 0.25, 4)
                weighted_score_sum += contrib
                factors.append(
                    RiskContributingFactor(
                        factor_id="impact_magnitude",
                        label="Verified Blast Radius Magnitude",
                        raw_value=f"direct={direct_c}, indirect={indirect_c}",
                        normalized_value=impact_norm,
                        weight=0.25,
                        contribution=contrib,
                        source=f"impact_analyses ({prim_class})",
                        is_known=True,
                        explanation=(
                            f"Blast radius spans {direct_c} directly affected and {indirect_c} indirectly reachable entity node(s)."
                        ),
                    )
                )
            else:
                missing_info.append(
                    "Impact analysis found no verified direct or indirect propagation targets (contextual/unknown only)."
                )
        else:
            missing_info.append("Impact analysis result was unavailable at time of risk evaluation.")

        if not impact_known:
            factors.append(
                RiskContributingFactor(
                    factor_id="impact_magnitude",
                    label="Verified Blast Radius Magnitude",
                    raw_value="unknown",
                    normalized_value=None,
                    weight=0.25,
                    contribution=0.0,
                    source="impact_analyses",
                    is_known=False,
                    explanation="Impact propagation is unverified or unavailable; excluded from positive inflation.",
                )
            )

        # 3. Dependency reachability (weight 0.15)
        reach_known = False
        reach_val: Optional[float] = None
        reach_raw = "unknown"
        if candidate_type == RootCauseCandidateType.DEPENDENCY_ORIGIN.value:
            reach_known = True
            if has_verified_import_edge:
                reach_val = 0.85
                reach_raw = "verified_import_edge"
            else:
                reach_val = 0.35
                reach_raw = "manifest_only_no_import"
        elif candidate_type == RootCauseCandidateType.ARCHITECTURAL_DEPENDENCY.value:
            reach_known = True
            reach_val = 0.65
            reach_raw = "verified_structural_cycle_or_edge"
        elif candidate_type == RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN.value:
            reach_known = True
            reach_val = 0.75 if has_verified_import_edge else 0.55
            reach_raw = "cross_engine_structural_chain"
        elif candidate_type == RootCauseCandidateType.SHARED_SYMBOL_DEFECT_CLUSTER.value:
            reach_known = True
            reach_val = 0.50
            reach_raw = "shared_symbol_containment"

        if reach_known and reach_val is not None:
            known_weight_sum += 0.15
            contrib = round(reach_val * 0.15, 4)
            weighted_score_sum += contrib
            factors.append(
                RiskContributingFactor(
                    factor_id="dependency_reachability",
                    label="Structural & Dependency Reachability",
                    raw_value=reach_raw,
                    normalized_value=reach_val,
                    weight=0.15,
                    contribution=contrib,
                    source="architecture_graph / normalized_links",
                    is_known=True,
                    explanation=f"Reachability backed by '{reach_raw}'.",
                )
            )
        else:
            missing_info.append("No verified structural or dependency reachability path exists.")
            factors.append(
                RiskContributingFactor(
                    factor_id="dependency_reachability",
                    label="Structural & Dependency Reachability",
                    raw_value="unknown",
                    normalized_value=None,
                    weight=0.15,
                    contribution=0.0,
                    source="architecture_graph",
                    is_known=False,
                    explanation="Reachability is unknown (contextual co-location never implies reachability).",
                )
            )

        # 4. Explicit security/advisory exposure (weight 0.10) — NEVER assume runtime exposure
        has_security_signal = any(
            s.evidence_category in (
                EvidenceCategory.DEPENDENCY_VULNERABILITY.value,
                EvidenceCategory.STATIC_FINDING.value,
            )
            and (s.metadata.get("advisory_id") or str(s.metadata.get("category") or "").upper() == "SECURITY")
            for s in dedup_supp
        )
        if has_security_signal:
            known_weight_sum += 0.10
            exp_val = 0.55
            contrib = round(exp_val * 0.10, 4)
            weighted_score_sum += contrib
            factors.append(
                RiskContributingFactor(
                    factor_id="security_exposure_signal",
                    label="Advisory / Security Signal (Bounded)",
                    raw_value="advisory_or_security_finding_present",
                    normalized_value=exp_val,
                    weight=0.10,
                    contribution=contrib,
                    source="sca_or_static_security",
                    is_known=True,
                    explanation="Explicit security/advisory evidence exists; runtime public exploitability remains unverified.",
                )
            )
        else:
            factors.append(
                RiskContributingFactor(
                    factor_id="security_exposure_signal",
                    label="Advisory / Security Signal (Bounded)",
                    raw_value="unknown",
                    normalized_value=None,
                    weight=0.10,
                    contribution=0.0,
                    source="sca_or_static_security",
                    is_known=False,
                    explanation="No verified exploitability or runtime exposure telemetry exists; treated as unknown.",
                )
            )

        # 5. Root cause evidence & verification strength (weight 0.20)
        verif_norm = _VERIF_STRENGTH.get(verification_status, 0.30)
        rca_ev_norm = round(0.5 * verif_norm + 0.5 * max(0.0, min(1.0, rca_confidence_score)), 4)
        known_weight_sum += 0.20
        contrib_rca = round(rca_ev_norm * 0.20, 4)
        weighted_score_sum += contrib_rca
        factors.append(
            RiskContributingFactor(
                factor_id="rca_evidence_strength",
                label="Root Cause Verification & Support",
                raw_value=f"{verification_status} (rca_conf={rca_confidence_score:.2f})",
                normalized_value=rca_ev_norm,
                weight=0.20,
                contribution=contrib_rca,
                source="root_cause_candidates",
                is_known=True,
                explanation=f"Verification posture is '{verification_status}' with RCA confidence {rca_confidence_score:.2f}.",
            )
        )

        # Penalties for contradictions & competing hypotheses
        contra_count = len(dedup_contra)
        contra_pen = round(min(0.36, contra_count * 0.12), 4)
        if contra_pen > 0.0:
            factors.append(
                RiskContributingFactor(
                    factor_id="contradiction_penalty",
                    label="Contradicting Evidence Penalty",
                    raw_value=f"{contra_count} contradicting signal(s)",
                    normalized_value=1.0,
                    weight=0.0,
                    contribution=-contra_pen,
                    source="root_cause_evidence",
                    is_known=True,
                    explanation=f"{contra_count} independent contradicting signal(s) reduced certainty and priority.",
                )
            )

        strong_alts = sum(
            1
            for a in alternative_hypotheses
            if str(a.get("relative_support") or "").lower() in ("stronger", "plausible")
        )
        alt_pen = 0.05 if strong_alts > 0 else 0.0
        if alt_pen > 0.0:
            factors.append(
                RiskContributingFactor(
                    factor_id="competing_hypotheses_penalty",
                    label="Competing Root Cause Penalty",
                    raw_value=f"{strong_alts} plausible alternative(s)",
                    normalized_value=1.0,
                    weight=0.0,
                    contribution=-alt_pen,
                    source="alternative_hypotheses",
                    is_known=True,
                    explanation="Plausible competing hypotheses require distinguishing evidence.",
                )
            )

        # Unassessed vs assessed determination
        missing_info_dedup = list(dict.fromkeys(m for m in missing_info if m))
        is_insufficient = (
            candidate_type == RootCauseCandidateType.EVIDENCE_GAP.value
            and (max_sev_val is None or max_sev_val < 0.78)
            and not impact_known
        ) or (max_sev_val is None and not impact_known)

        if is_insufficient:
            risk_tier = RiskTier.UNASSESSED
            magnitude_score: Optional[float] = None
        else:
            # Normalize by known_weight_sum while preventing tiny partial knowledge from hitting Critical easily
            coverage_dampener = 0.75 + 0.25 * min(1.0, known_weight_sum)
            base_mag = (weighted_score_sum / max(0.20, known_weight_sum)) * coverage_dampener
            magnitude_score = round(max(0.05, min(0.98, base_mag - contra_pen * 0.5 - alt_pen)), 4)

            if (
                magnitude_score >= 0.76
                and verification_status != VerificationStatus.CONTRADICTED.value
                and (max_sev_val or 0.0) >= 0.78
                and verification_status in (
                    VerificationStatus.INDEPENDENTLY_VERIFIED.value,
                    VerificationStatus.EVIDENCE_SUPPORTED.value,
                )
            ):
                risk_tier = RiskTier.CRITICAL
            elif magnitude_score >= 0.58:
                risk_tier = RiskTier.HIGH
            elif magnitude_score >= 0.36:
                risk_tier = RiskTier.MEDIUM
            else:
                risk_tier = RiskTier.LOW

        # Separate epistemic Risk Confidence (strictly independent of high/critical severity)
        completeness = min(1.0, known_weight_sum)
        gap_uncertainty = min(0.25, len(missing_info_dedup) * 0.05)
        raw_conf = (
            0.40 * completeness
            + 0.35 * max(0.0, min(1.0, rca_confidence_score))
            + 0.25 * verif_norm
            - contra_pen
            - gap_uncertainty
        )
        risk_conf = round(max(0.05, min(0.95, raw_conf)), 4)
        if risk_conf >= 0.70:
            conf_tier = RiskConfidenceTier.HIGH
        elif risk_conf >= 0.45:
            conf_tier = RiskConfidenceTier.MODERATE
        else:
            conf_tier = RiskConfidenceTier.LOW

        # Composite deterministic priority score encoding tier -> verification -> magnitude -> confidence
        tier_w = _TIER_ORDER[risk_tier.value] * 100.0
        verif_w = _VERIF_PRIORITY.get(verification_status, 1) * 10.0
        mag_w = (magnitude_score if magnitude_score is not None else 0.0) * 5.0
        conf_w = risk_conf * 2.0
        priority_score = round(tier_w + verif_w + mag_w + conf_w, 4)

        supp_ids = sorted({s.evidence_id for s in dedup_supp})
        contra_ids = sorted({c.evidence_id for c in dedup_contra})

        if risk_tier == RiskTier.UNASSESSED:
            explanation = (
                f"Risk marked UNASSESSED ({RISK_METHODOLOGY_VERSION}): insufficient verified severity/impact signals "
                f"({len(missing_info_dedup)} missing-evidence gap(s)). Epistemic confidence is {risk_conf:.2f} ({conf_tier.value})."
            )
        else:
            explanation = (
                f"Classified as {risk_tier.value.upper()} risk (magnitude={magnitude_score:.2f}, confidence={risk_conf:.2f} [{conf_tier.value}], "
                f"verification={verification_status}) under {RISK_METHODOLOGY_VERSION}. "
                f"Evaluated {len(supp_ids)} deduplicated supporting signal(s) ({dup_removed} duplicate ignored) and {len(contra_ids)} contradicting signal(s)."
            )

        limitations = (
            "Prioritization reflects deterministic evidence severity, structural reachability, and epistemic verification status; "
            "it is not a prediction of runtime production incidents or confirmed exploitability without dynamic telemetry."
        )

        risk_key = build_risk_key(
            repository_id=repository_id,
            snapshot_id=snapshot_id,
            root_cause_candidate_id=candidate_id,
            methodology_version=RISK_METHODOLOGY_VERSION,
        )

        return RiskAssessmentDraft(
            repository_id=repository_id,
            snapshot_id=snapshot_id,
            root_cause_candidate_id=candidate_id,
            impact_analysis_id=impact_id,
            intelligence_run_id=intelligence_run_id,
            risk_key=risk_key,
            title=f"Risk Profile: {candidate_title}",
            status=RiskStatus.ACTIVE,
            risk_tier=risk_tier,
            risk_magnitude_score=magnitude_score,
            risk_confidence_score=risk_conf,
            confidence_tier=conf_tier,
            priority_rank=0,
            priority_score=priority_score,
            candidate_type=candidate_type,
            verification_status=verification_status,
            source_max_severity=max_sev_label,
            competing_hypotheses_count=len(alternative_hypotheses),
            contributing_factors=factors,
            supporting_evidence_ids=supp_ids,
            contradicting_evidence_ids=contra_ids,
            missing_information=missing_info_dedup,
            explanation=explanation,
            limitations=limitations,
            methodology_version=RISK_METHODOLOGY_VERSION,
            metadata={
                "duplicates_removed": dup_removed,
                "known_factor_weight": round(known_weight_sum, 4),
            },
        )
