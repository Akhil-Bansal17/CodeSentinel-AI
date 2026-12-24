"""Deterministic, pure Engineering Decision Policy & Explanation Builder (Phase 5.5.1)."""

from typing import List, Tuple

from backend.app.services.intelligence.decision_contracts import (
    DEFAULT_DECISION_POLICY_ID,
    DEFAULT_DECISION_POLICY_VERSION,
    DecisionActorContext,
    DecisionConfidenceTier,
    DecisionEvaluationInput,
    DecisionOutcome,
    DecisionReasonItem,
    DecisionStatus,
    EngineeringDecisionDraft,
)
from backend.app.services.intelligence.decision_identity import build_decision_key
from backend.app.services.intelligence.rca_contracts import (
    RootCauseCandidateType,
    RootCauseStatus,
    VerificationStatus,
)
from backend.app.services.intelligence.risk_contracts import RiskTier


class DecisionPolicy:
    """Evaluates Phases 5.1-5.4 intelligence into explainable engineering decisions.

    Pure domain logic with zero database dependencies so policy rules are
    deterministically testable and reproducible across versions.
    """

    POLICY_ID = DEFAULT_DECISION_POLICY_ID
    POLICY_VERSION = DEFAULT_DECISION_POLICY_VERSION

    @classmethod
    def evaluate(
        cls,
        inp: DecisionEvaluationInput,
        *,
        policy_id: str = POLICY_ID,
        policy_version: str = POLICY_VERSION,
        actor: DecisionActorContext | None = None,
    ) -> EngineeringDecisionDraft:
        """Evaluate normalized intelligence into an EngineeringDecisionDraft."""
        resolved_actor = actor or DecisionActorContext.system_default()
        reasons: List[DecisionReasonItem] = []
        uncertainty: List[str] = []
        change_triggers: List[str] = []
        missing_info = list(dict.fromkeys(m for m in inp.missing_information if m))

        verif = inp.verification_status
        risk_tier = inp.risk_tier or ""
        is_rejected_non_contra = (
            inp.candidate_status == RootCauseStatus.REJECTED.value
            and verif != VerificationStatus.CONTRADICTED.value
        )
        is_gap = inp.candidate_type == RootCauseCandidateType.EVIDENCE_GAP.value
        verified_impact_count = (
            inp.impact.verified_direct_components + inp.impact.verified_indirect_components
        )
        inferred_reach = inp.impact.inferred_or_unverified_reach

        # Collect structured uncertainty notes from missing evidence & impact gaps
        if not inp.impact.has_impact_assessment:
            msg = "Impact analysis record is unavailable for this root cause candidate."
            if msg not in missing_info:
                missing_info.append(msg)
            uncertainty.append(msg)
        if inferred_reach > 0:
            uncertainty.append(
                f"{inferred_reach} potentially affected entity node(s) rely on inferred or unverified reachability rather than verified AST/dependency edges."
            )
        if inp.unknown_risk_factors:
            uncertainty.append(
                f"Risk assessment contains unknown factor(s): {', '.join(inp.unknown_risk_factors)}."
            )
        if inp.has_strong_or_plausible_alternative:
            uncertainty.append(
                f"{inp.competing_hypotheses_count} alternative hypothesis(es) remain plausible and lack distinguishing proof."
            )
        if inp.remediation_context.validation_failed_count > 0:
            uncertainty.append(
                f"{inp.remediation_context.validation_failed_count} existing Phase 7 patch proposal(s) failed validation."
            )
        if inp.remediation_context.stale_count > 0:
            uncertainty.append(
                f"{inp.remediation_context.stale_count} existing Phase 7 patch proposal(s) are marked STALE."
            )

        # Compute transparent epistemic confidence separated strictly from risk magnitude
        conf_score, conf_tier = cls._compute_confidence(inp, missing_info)

        # ------------------------------------------------------------------
        # Deterministic Decision Rule Evaluation (D0 -> D5)
        # ------------------------------------------------------------------
        outcome: DecisionOutcome

        # D0: Historical manually rejected candidate (not merely contradicted active findings)
        if is_rejected_non_contra:
            outcome = DecisionOutcome.NO_ACTION
            reasons.append(
                DecisionReasonItem(
                    rule_id="DEC-RULE-D0-REJECTED-RCA",
                    dimension="root_cause",
                    statement="Root cause candidate has status 'rejected' without overriding contradiction; no remediation action is warranted.",
                    weight_role="decisive",
                )
            )
            change_triggers.append(
                "Re-evaluate only if a newer repository snapshot produces fresh verified evidence contradicting the prior rejection."
            )

        # D1: Evidence completeness & provenance verification gate
        elif (
            len(inp.supporting_evidence_ids) == 0
            or inp.provenance_verified_count == 0
            or inp.provenance_verified_count < inp.provenance_total_count
        ):
            outcome = DecisionOutcome.INSUFFICIENT_EVIDENCE
            reasons.append(
                DecisionReasonItem(
                    rule_id="DEC-RULE-D1-PROVENANCE-GAP",
                    dimension="completeness",
                    statement=(
                        f"Supporting evidence provenance is missing or incomplete "
                        f"({inp.provenance_verified_count}/{inp.provenance_total_count} verified records); refusing to guess actionability."
                    ),
                    weight_role="blocking",
                )
            )
            change_triggers.append(
                "Re-run Phase 5.1 normalization and Phase 5.3 root-cause analysis with complete snapshot provenance."
            )

        # D1b: Explicit contextual evidence gap or unassessed risk
        elif is_gap or risk_tier == RiskTier.UNASSESSED.value or not inp.risk_assessment_id:
            outcome = DecisionOutcome.INSUFFICIENT_EVIDENCE
            reasons.append(
                DecisionReasonItem(
                    rule_id="DEC-RULE-D1-UNASSESSED-GAP",
                    dimension="completeness",
                    statement=(
                        "Available intelligence is insufficient (contextual gap or unassessed risk tier) to classify action safely; "
                        "missing information is never assumed harmless."
                    ),
                    weight_role="blocking",
                )
            )
            change_triggers.append(
                "Provide missing severity, symbol containment, or structural import edges so Risk and Impact can be assessed."
            )

        # D2: Contradictory evidence or unverified root cause overrides even high/critical risk
        elif (
            verif == VerificationStatus.CONTRADICTED.value
            or (
                len(inp.contradicting_evidence_ids) > 0
                and len(inp.contradicting_evidence_ids) >= len(inp.supporting_evidence_ids)
            )
        ):
            outcome = DecisionOutcome.INVESTIGATION_REQUIRED
            reasons.append(
                DecisionReasonItem(
                    rule_id="DEC-RULE-D2-CONTRADICTION",
                    dimension="root_cause",
                    statement=(
                        f"{len(inp.contradicting_evidence_ids)} contradicting evidence record(s) conflict with supporting signals; "
                        "human investigation is required before taking action."
                    ),
                    weight_role="decisive",
                )
            )
            change_triggers.append(
                "Inspect contradicting signals alongside primary evidence to confirm whether the root cause is valid or benign."
            )

        elif verif == VerificationStatus.UNVERIFIED.value:
            outcome = DecisionOutcome.INVESTIGATION_REQUIRED
            reasons.append(
                DecisionReasonItem(
                    rule_id="DEC-RULE-D2-UNVERIFIED-RCA",
                    dimension="root_cause",
                    statement=(
                        f"Root cause verification status is 'unverified' (risk tier '{risk_tier}' does not override unverified evidence); "
                        "investigation is required prior to remediation."
                    ),
                    weight_role="decisive",
                )
            )
            change_triggers.append(
                "Corroborate the root cause with independent structural or cross-engine evidence."
            )

        # D3: Verified benign/informational finding with zero blast radius -> No Action
        elif (
            risk_tier == RiskTier.LOW.value
            and inp.source_max_severity in (None, "info")
            and verified_impact_count == 0
            and inferred_reach == 0
            and verif in (VerificationStatus.INDEPENDENTLY_VERIFIED.value, VerificationStatus.EVIDENCE_SUPPORTED.value)
            and len(inp.contradicting_evidence_ids) == 0
            and len(missing_info) == 0
        ):
            outcome = DecisionOutcome.NO_ACTION
            reasons.append(
                DecisionReasonItem(
                    rule_id="DEC-RULE-D3-VERIFIED-BENIGN",
                    dimension="risk",
                    statement=(
                        "Verified evidence establishes informational/benign scope with zero direct or indirect blast radius; no action required."
                    ),
                    weight_role="decisive",
                )
            )
            change_triggers.append(
                "Escalate if future changes introduce security/dependency severity >= LOW or downstream module coupling."
            )

        # D4: Existing Phase 7 APPLIED remediation on same snapshot -> Monitor & verify via rescan
        elif (
            inp.remediation_context.applied_count > 0
            and inp.remediation_context.stale_count == 0
        ):
            outcome = DecisionOutcome.MONITOR
            reasons.append(
                DecisionReasonItem(
                    rule_id="DEC-RULE-D4-REMEDIATION-APPLIED",
                    dimension="remediation_context",
                    statement=(
                        f"{inp.remediation_context.applied_count} Phase 7 remediation proposal(s) are marked APPLIED on this snapshot; "
                        "monitor and ingest a fresh snapshot to verify resolution."
                    ),
                    weight_role="decisive",
                )
            )
            change_triggers.append(
                "Trigger repository re-ingestion and intelligence re-evaluation on the updated commit to confirm the issue no longer reproduces."
            )

        # D5a: Critical or High Risk evaluated against verification, impact & alternatives
        elif risk_tier in (RiskTier.CRITICAL.value, RiskTier.HIGH.value):
            if not inp.impact.has_impact_assessment:
                outcome = DecisionOutcome.INVESTIGATION_REQUIRED
                reasons.append(
                    DecisionReasonItem(
                        rule_id="DEC-RULE-D5-HIGH-RISK-MISSING-IMPACT",
                        dimension="impact",
                        statement=(
                            f"Risk tier is '{risk_tier}', but ImpactAnalysis is missing; investigate affected boundaries before acting."
                        ),
                        weight_role="decisive",
                    )
                )
                change_triggers.append(
                    "Complete Phase 5.4 Impact Analysis on this snapshot to verify affected modules and dependencies."
                )
            elif (
                verif in (VerificationStatus.INDEPENDENTLY_VERIFIED.value, VerificationStatus.EVIDENCE_SUPPORTED.value)
                and len(inp.contradicting_evidence_ids) == 0
            ):
                outcome = DecisionOutcome.ACTION_REQUIRED
                reasons.append(
                    DecisionReasonItem(
                        rule_id="DEC-RULE-D5-VERIFIED-HIGH-RISK",
                        dimension="risk",
                        statement=(
                            f"Verified root cause ('{verif}') with '{risk_tier}' risk and "
                            f"{verified_impact_count} verified affected component(s) requires engineering remediation action."
                        ),
                        weight_role="decisive",
                    )
                )
                change_triggers.append(
                    "Decision shifts to 'monitor' once a validated remediation patch is applied and confirmed by a clean subsequent snapshot."
                )
            else:
                outcome = DecisionOutcome.INVESTIGATION_REQUIRED
                reasons.append(
                    DecisionReasonItem(
                        rule_id="DEC-RULE-D5-PARTIAL-HIGH-RISK",
                        dimension="root_cause",
                        statement=(
                            f"Risk tier is '{risk_tier}', but verification posture ('{verif}') or contradicting signals limit certainty; "
                            "investigate before applying changes."
                        ),
                        weight_role="decisive",
                    )
                )
                change_triggers.append(
                    "Resolve partial verification gaps or contradicting signals to confirm whether engineering action is needed."
                )

        # D5b: Medium Risk evaluated against verification, verified impact & competing hypotheses
        elif risk_tier == RiskTier.MEDIUM.value:
            if (
                verif in (VerificationStatus.INDEPENDENTLY_VERIFIED.value, VerificationStatus.EVIDENCE_SUPPORTED.value)
                and verified_impact_count > 0
                and len(inp.contradicting_evidence_ids) == 0
                and not inp.has_strong_or_plausible_alternative
            ):
                outcome = DecisionOutcome.ACTION_REQUIRED
                reasons.append(
                    DecisionReasonItem(
                        rule_id="DEC-RULE-D5-VERIFIED-MEDIUM-RISK",
                        dimension="impact",
                        statement=(
                            f"Medium risk backed by '{verif}' evidence and {verified_impact_count} verified affected component(s) warrants remediation action."
                        ),
                        weight_role="decisive",
                    )
                )
                change_triggers.append(
                    "Reassess priority if downstream usage is removed or patched in a newer snapshot."
                )
            elif (
                inp.has_strong_or_plausible_alternative
                or verif == VerificationStatus.PARTIALLY_VERIFIED.value
                or len(inp.contradicting_evidence_ids) > 0
                or not inp.impact.has_impact_assessment
            ):
                outcome = DecisionOutcome.INVESTIGATION_REQUIRED
                reasons.append(
                    DecisionReasonItem(
                        rule_id="DEC-RULE-D5-UNCERTAIN-MEDIUM-RISK",
                        dimension="root_cause",
                        statement=(
                            "Medium risk carries partial verification, missing impact coverage, or competing hypotheses; investigate prior to modification."
                        ),
                        weight_role="decisive",
                    )
                )
                change_triggers.append(
                    "Gather distinguishing evidence to rule out alternative hypotheses and verify impact reach."
                )
            else:
                outcome = DecisionOutcome.MONITOR
                reasons.append(
                    DecisionReasonItem(
                        rule_id="DEC-RULE-D5-CONTAINED-MEDIUM-RISK",
                        dimension="impact",
                        statement="Medium risk has zero verified direct/indirect propagation impact; monitor during upcoming maintenance.",
                        weight_role="decisive",
                    )
                )
                change_triggers.append(
                    "Escalate to 'action_required' if new internal imports or runtime usage link to this entity."
                )

        # D5c: Low Risk evaluated against verified vs inferred blast radius
        else:
            if not inp.impact.has_impact_assessment:
                outcome = DecisionOutcome.INVESTIGATION_REQUIRED
                reasons.append(
                    DecisionReasonItem(
                        rule_id="DEC-RULE-D5-LOW-RISK-MISSING-IMPACT",
                        dimension="impact",
                        statement="Risk is low, but impact assessment data is missing; verify component scope before closing.",
                        weight_role="decisive",
                    )
                )
                change_triggers.append("Run Impact Analysis on this snapshot to confirm bounded scope.")
            elif verified_impact_count >= 2:
                outcome = DecisionOutcome.MONITOR
                reasons.append(
                    DecisionReasonItem(
                        rule_id="DEC-RULE-D5-LOW-RISK-MEANINGFUL-IMPACT",
                        dimension="impact",
                        statement=(
                            f"Risk tier is low, yet verified impact touches {verified_impact_count} component(s); "
                            "monitor closely and verify whether structural coupling increases."
                        ),
                        weight_role="decisive",
                    )
                )
                change_triggers.append(
                    "Escalate to 'action_required' if vulnerability severity increases or security findings appear on impacted modules."
                )
            elif inferred_reach > 0 and verified_impact_count == 0:
                outcome = DecisionOutcome.INVESTIGATION_REQUIRED
                reasons.append(
                    DecisionReasonItem(
                        rule_id="DEC-RULE-D5-LOW-RISK-INFERRED-REACH",
                        dimension="impact",
                        statement=(
                            f"Low risk has {inferred_reach} unverified/inferred reachability target(s) without verified structural impact; "
                            "investigate edges to confirm isolation."
                        ),
                        weight_role="decisive",
                    )
                )
                change_triggers.append("Inspect import edges to confirm inferred targets are decoupled.")
            else:
                outcome = DecisionOutcome.MONITOR
                reasons.append(
                    DecisionReasonItem(
                        rule_id="DEC-RULE-D5-LOW-RISK-MONITOR",
                        dimension="risk",
                        statement="Low urgency and bounded impact support monitoring without immediate engineering intervention.",
                        weight_role="decisive",
                    )
                )
                change_triggers.append(
                    "Re-evaluate if severity, advisories, or downstream consumer count rises in future snapshots."
                )

        # Attach contextual Phase 7 note without elevating it to approval
        if inp.remediation_context.proposals_found > 0 and outcome != DecisionOutcome.NO_ACTION:
            reasons.append(
                DecisionReasonItem(
                    rule_id="DEC-CTX-PHASE7-PROPOSALS",
                    dimension="remediation_context",
                    statement=inp.remediation_context.summary,
                    weight_role="supporting",
                )
            )

        # Always keep verified vs inferred impact distinction visible in reasons
        if inp.impact.has_impact_assessment:
            reasons.append(
                DecisionReasonItem(
                    rule_id="DEC-CTX-IMPACT-DISTINCTION",
                    dimension="impact",
                    statement=(
                        f"Impact context: verified_direct={inp.impact.verified_direct_components}, "
                        f"verified_indirect={inp.impact.verified_indirect_components}, "
                        f"inferred_or_unverified={inferred_reach}, contextual={inp.impact.contextual_associations}."
                    ),
                    weight_role="supporting",
                )
            )

        explanation = (
            f"Decision '{outcome.value}' ({policy_id} v{policy_version}, confidence={conf_score:.2f} [{conf_tier.value}]): "
            f"{reasons[0].statement}"
        )

        decision_key = build_decision_key(
            repository_id=inp.repository_id,
            snapshot_id=inp.snapshot_id,
            root_cause_candidate_id=inp.root_cause_candidate_id,
            policy_id=policy_id,
            policy_version=policy_version,
        )

        decision_factors = {
            "root_cause": {
                "candidate_type": inp.candidate_type,
                "candidate_status": inp.candidate_status,
                "verification_status": verif,
                "rca_confidence_score": inp.rca_confidence_score,
                "evidence_chain_steps": inp.evidence_chain_steps,
                "competing_hypotheses_count": inp.competing_hypotheses_count,
            },
            "risk": {
                "risk_tier": risk_tier or "unavailable",
                "risk_magnitude_score": inp.risk_magnitude_score,
                "risk_confidence_score": inp.risk_confidence_score,
                "source_max_severity": inp.source_max_severity,
                "unknown_risk_factors": inp.unknown_risk_factors,
            },
            "impact": {
                "has_impact_assessment": inp.impact.has_impact_assessment,
                "primary_classification": inp.impact.primary_classification,
                "verified_direct_components": inp.impact.verified_direct_components,
                "verified_indirect_components": inp.impact.verified_indirect_components,
                "inferred_or_unverified_reach": inferred_reach,
                "contextual_associations": inp.impact.contextual_associations,
                "max_propagation_depth": inp.impact.max_propagation_depth,
                "path_reliability_score": inp.impact.path_reliability_score,
            },
            "completeness": {
                "supporting_evidence_count": len(inp.supporting_evidence_ids),
                "contradicting_evidence_count": len(inp.contradicting_evidence_ids),
                "missing_information_count": len(missing_info),
                "provenance_verified_count": inp.provenance_verified_count,
                "provenance_total_count": inp.provenance_total_count,
            },
        }

        return EngineeringDecisionDraft(
            repository_id=inp.repository_id,
            snapshot_id=inp.snapshot_id,
            root_cause_candidate_id=inp.root_cause_candidate_id,
            impact_analysis_id=inp.impact.impact_analysis_id,
            risk_assessment_id=inp.risk_assessment_id,
            intelligence_run_id=inp.intelligence_run_id,
            decision_key=decision_key,
            decision_outcome=outcome,
            status=DecisionStatus.ACTIVE,
            title=f"Decision ({outcome.value}): {inp.candidate_title}",
            explanation=explanation,
            decision_reasons=reasons,
            supporting_evidence_ids=sorted(set(inp.supporting_evidence_ids)),
            contradicting_evidence_ids=sorted(set(inp.contradicting_evidence_ids)),
            missing_information=missing_info,
            uncertainty_factors=list(dict.fromkeys(uncertainty)),
            change_triggers=list(dict.fromkeys(change_triggers)),
            decision_factors=decision_factors,
            existing_remediation_context=inp.remediation_context,
            confidence_score=conf_score,
            confidence_tier=conf_tier,
            policy_id=policy_id,
            policy_version=policy_version,
            actor_id=resolved_actor.actor_id,
            actor_type=resolved_actor.actor_type,
            priority_rank=inp.priority_rank,
            metadata={
                "auto_authorization_granted": False,
                "requires_human_review": outcome == DecisionOutcome.ACTION_REQUIRED,
            },
        )

    @classmethod
    def _compute_confidence(
        cls,
        inp: DecisionEvaluationInput,
        missing_info: List[str],
    ) -> Tuple[float, DecisionConfidenceTier]:
        """Compute reproducible decision confidence strictly independent of risk magnitude."""
        if inp.provenance_total_count == 0 or inp.provenance_verified_count == 0:
            return 0.15, DecisionConfidenceTier.LOW

        prov_ratio = inp.provenance_verified_count / max(1, inp.provenance_total_count)
        verif_bonus = {
            VerificationStatus.INDEPENDENTLY_VERIFIED.value: 0.30,
            VerificationStatus.EVIDENCE_SUPPORTED.value: 0.25,
            VerificationStatus.PARTIALLY_VERIFIED.value: 0.15,
            VerificationStatus.UNVERIFIED.value: 0.05,
            VerificationStatus.CONTRADICTED.value: 0.05,
        }.get(inp.verification_status, 0.05)

        risk_conf = (
            inp.risk_confidence_score
            if inp.risk_confidence_score is not None
            else inp.rca_confidence_score * 0.7
        )
        impact_comp = 0.15 if inp.impact.has_impact_assessment else 0.0
        gap_pen = min(0.28, len(missing_info) * 0.06)
        contra_pen = min(0.30, len(inp.contradicting_evidence_ids) * 0.12)
        alt_pen = 0.06 if inp.has_strong_or_plausible_alternative else 0.0

        score = (
            0.20 * prov_ratio
            + verif_bonus
            + 0.35 * max(0.0, min(1.0, risk_conf))
            + impact_comp
            - gap_pen
            - contra_pen
            - alt_pen
        )
        bounded = round(max(0.05, min(0.95, score)), 4)
        if bounded >= 0.70:
            tier = DecisionConfidenceTier.HIGH
        elif bounded >= 0.45:
            tier = DecisionConfidenceTier.MODERATE
        else:
            tier = DecisionConfidenceTier.LOW
        return bounded, tier
