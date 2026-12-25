"""Pure, deterministic Remediation Strategy Evaluator (Phase 5.5.2a).

Zero database, filesystem, network, or Phase 7 execution dependencies.
"""

from typing import Dict, List, Optional, Sequence, Set, Tuple

from backend.app.services.intelligence.decision_contracts import DecisionOutcome
from backend.app.services.intelligence.rca_contracts import (
    RootCauseCandidateType,
    VerificationStatus,
)
from backend.app.services.intelligence.risk_contracts import RiskTier
from backend.app.services.intelligence.strategy_catalog import (
    DEFAULT_STRATEGY_TAXONOMY_CATALOG,
    StrategyTaxonomyCatalog,
)
from backend.app.services.intelligence.strategy_contracts import (
    ACTIONABLE_CONCRETE_GAP_PREFIXES,
    DEFAULT_STRATEGY_POLICY_ID,
    DEFAULT_STRATEGY_POLICY_VERSION,
    ImplementationComplexityTier,
    RegressionRiskTier,
    RemediationStrategyDraft,
    ReversibilityTier,
    StrategyActorContext,
    StrategyAlternativeRecord,
    StrategyCategory,
    StrategyConfidenceTier,
    StrategyEligibilityTier,
    StrategyEvaluationContext,
    StrategyEvaluationDimension,
    StrategyEvaluationExplanation,
    StrategyEvaluationInput,
    StrategyExecutionResult,
    StrategyPhase7Compatibility,
    StrategyScopeTier,
    StrategySelectionStatus,
    StrategyStatus,
    StrategyTaxonomyEntry,
    StrategyValidationRequirement,
    TechnicalSuitabilityTier,
)
from backend.app.services.intelligence.strategy_identity import (
    build_strategy_key,
    derive_strategy_id,
)

_VERIFIED_RCA_STATUSES = frozenset(
    {
        VerificationStatus.INDEPENDENTLY_VERIFIED.value,
        VerificationStatus.EVIDENCE_SUPPORTED.value,
    }
)

_VALIDATION_CHECK_TITLES: Dict[str, Tuple[str, str, str]] = {
    "unit_test": (
        "unit_test",
        "Targeted Unit Test Suite",
        "Execute unit tests covering modified symbols and edge cases; must confirm expected behavior.",
    ),
    "integration_test": (
        "integration_test",
        "Cross-Module Integration Verification",
        "Execute integration tests spanning verified interacting modules and boundary contracts.",
    ),
    "regression_test": (
        "regression_test",
        "Downstream Caller Regression Suite",
        "Verify verified direct and indirect dependent callers retain expected contracts without regressions.",
    ),
    "static_analysis": (
        "static_analysis",
        "Deterministic Static Analysis Re-check",
        "Re-run static analysis and architecture boundary checks on updated code snapshot.",
    ),
    "dependency_security_rescan": (
        "dependency_security_rescan",
        "Dependency & Advisory Security Rescan",
        "Re-scan package manifests and lockfiles to confirm advisory range no longer matches.",
    ),
    "performance_benchmark": (
        "performance_benchmark",
        "Latency & Resource Regression Check",
        "Measure execution latency and memory behavior against baseline workload expectations.",
    ),
    "configuration_validation": (
        "configuration_validation",
        "Configuration Schema & Policy Validation",
        "Validate modified configuration files against schema constraints and deployment defaults.",
    ),
    "manual_verification": (
        "manual_verification",
        "Engineering Evidence Review",
        "Inspect findings, contradicting signals, and reproduction evidence manually before code changes.",
    ),
}


class StrategyEvaluator:
    """Evaluates a Phase 5.5.1 EngineeringDecision + evidence snapshot into candidate strategies."""

    POLICY_ID = DEFAULT_STRATEGY_POLICY_ID
    POLICY_VERSION = DEFAULT_STRATEGY_POLICY_VERSION

    @classmethod
    def evaluate(
        cls,
        inp: StrategyEvaluationInput,
        *,
        catalog: StrategyTaxonomyCatalog = DEFAULT_STRATEGY_TAXONOMY_CATALOG,
        policy_id: str = POLICY_ID,
        policy_version: str = POLICY_VERSION,
        actor: Optional[StrategyActorContext] = None,
    ) -> StrategyExecutionResult:
        """Deterministically evaluate candidate, complementary, and rejected strategies."""
        resolved_actor = actor or StrategyActorContext.system_default()
        outcome = (inp.decision_outcome or "").strip()

        # 1. DecisionOutcome gating before generating any strategy candidates
        if outcome == DecisionOutcome.NO_ACTION.value:
            return StrategyExecutionResult(
                repository_id=inp.repository_id,
                snapshot_id=inp.snapshot_id,
                engineering_decision_id=inp.engineering_decision_id,
                decision_outcome=outcome,
                root_cause_candidate_id=inp.root_cause_candidate_id,
                policy_id=policy_id,
                policy_version=policy_version,
                taxonomy_version=catalog.taxonomy_version,
                viable_strategies=(),
                rejected_strategies=(),
                alternatives_considered=(),
                unsupported_taxonomy_gaps=(),
                selection_groups=(),
                summary_reason=(
                    "Decision outcome is 'no_action'; intentionally generated zero remediation strategies."
                ),
            )

        if outcome == DecisionOutcome.MONITOR.value:
            return cls._evaluate_monitor_outcome(
                inp=inp,
                catalog=catalog,
                policy_id=policy_id,
                policy_version=policy_version,
                actor=resolved_actor,
            )

        if outcome == DecisionOutcome.INSUFFICIENT_EVIDENCE.value:
            return cls._evaluate_insufficient_evidence_outcome(
                inp=inp,
                catalog=catalog,
                policy_id=policy_id,
                policy_version=policy_version,
                actor=resolved_actor,
            )

        if outcome == DecisionOutcome.INVESTIGATION_REQUIRED.value:
            return cls._evaluate_investigation_required_outcome(
                inp=inp,
                catalog=catalog,
                policy_id=policy_id,
                policy_version=policy_version,
                actor=resolved_actor,
            )

        if outcome == DecisionOutcome.ACTION_REQUIRED.value:
            return cls._evaluate_action_required_outcome(
                inp=inp,
                catalog=catalog,
                policy_id=policy_id,
                policy_version=policy_version,
                actor=resolved_actor,
            )

        # Unknown / unsupported decision outcome -> fail closed with 0 strategies
        return StrategyExecutionResult(
            repository_id=inp.repository_id,
            snapshot_id=inp.snapshot_id,
            engineering_decision_id=inp.engineering_decision_id,
            decision_outcome=outcome,
            root_cause_candidate_id=inp.root_cause_candidate_id,
            policy_id=policy_id,
            policy_version=policy_version,
            taxonomy_version=catalog.taxonomy_version,
            viable_strategies=(),
            rejected_strategies=(),
            alternatives_considered=(),
            unsupported_taxonomy_gaps=(f"Unsupported decision_outcome '{outcome}'.",),
            selection_groups=(),
            summary_reason=f"Unsupported decision outcome '{outcome}'; zero strategies generated.",
        )

    # ------------------------------------------------------------------
    # Outcome Branch Handlers
    # ------------------------------------------------------------------

    @classmethod
    def _evaluate_monitor_outcome(
        cls,
        *,
        inp: StrategyEvaluationInput,
        catalog: StrategyTaxonomyCatalog,
        policy_id: str,
        policy_version: str,
        actor: StrategyActorContext,
    ) -> StrategyExecutionResult:
        has_applied = inp.remediation_context.applied_count > 0
        has_monitored_surface = bool(
            inp.verified_direct_components
            or inp.verified_indirect_components
            or inp.affected_packages
            or inp.affected_modules
        )
        if not has_applied and not has_monitored_surface:
            return StrategyExecutionResult(
                repository_id=inp.repository_id,
                snapshot_id=inp.snapshot_id,
                engineering_decision_id=inp.engineering_decision_id,
                decision_outcome=inp.decision_outcome,
                root_cause_candidate_id=inp.root_cause_candidate_id,
                policy_id=policy_id,
                policy_version=policy_version,
                taxonomy_version=catalog.taxonomy_version,
                summary_reason=(
                    "Decision outcome is 'monitor' without applied remediation verification or monitored "
                    "component surface; zero active strategies required."
                ),
            )

        entry = catalog.require("STRAT-OPS-MONITORING-POSTURE")
        ctx = cls._build_context(inp, catalog=catalog, entry=entry)
        rationale = (
            f"{inp.remediation_context.applied_count} Phase 7 remediation proposal(s) are marked APPLIED; "
            "monitor post-remediation snapshots to confirm the finding no longer reproduces."
            if has_applied
            else "Decision warrants bounded monitoring posture across affected components without source edits."
        )
        draft = cls._build_draft(
            inp=inp,
            entry=entry,
            ctx=ctx,
            eligibility=StrategyEligibilityTier.EVIDENCE_SUPPORTED,
            selection_status=StrategySelectionStatus.RECOMMENDED,
            is_primary=True,
            rank=1,
            suitability=TechnicalSuitabilityTier.HIGH,
            complexity=ImplementationComplexityTier.LOW,
            regression_risk=RegressionRiskTier.LOW,
            reversibility=ReversibilityTier.EASILY_REVERSIBLE,
            scope=StrategyScopeTier.REPOSITORY,
            confidence_penalty=0.0,
            proposed_approach=(
                "Schedule snapshot rescan and advisory checks on subsequent repository commits to confirm "
                "remediation efficacy or detect severity escalation."
            ),
            expected_outcome="Verified non-invasive confirmation without unnecessary code churn.",
            rationale=rationale,
            tradeoff="Zero regression risk because no source files are modified; relies on snapshot cadence.",
            evaluation_classification="evaluated_monitoring_only",
            assumptions=("Subsequent commits will be ingested and scanned against current baseline.",),
            preconditions=entry.preconditions,
            technical_risks=("Escalation could be delayed if snapshot scans are skipped.",),
            alternatives=(),
            policy_id=policy_id,
            policy_version=policy_version,
            actor=actor,
        )
        return StrategyExecutionResult(
            repository_id=inp.repository_id,
            snapshot_id=inp.snapshot_id,
            engineering_decision_id=inp.engineering_decision_id,
            decision_outcome=inp.decision_outcome,
            root_cause_candidate_id=inp.root_cause_candidate_id,
            policy_id=policy_id,
            policy_version=policy_version,
            taxonomy_version=catalog.taxonomy_version,
            viable_strategies=(draft,),
            selection_groups=(draft.selection_group_key,),
            summary_reason="Generated one non-invasive monitoring posture strategy for 'monitor' decision.",
        )

    @classmethod
    def _evaluate_insufficient_evidence_outcome(
        cls,
        *,
        inp: StrategyEvaluationInput,
        catalog: StrategyTaxonomyCatalog,
        policy_id: str,
        policy_version: str,
        actor: StrategyActorContext,
    ) -> StrategyExecutionResult:
        concrete_gaps = cls._extract_concrete_gaps(inp)
        if not concrete_gaps:
            return StrategyExecutionResult(
                repository_id=inp.repository_id,
                snapshot_id=inp.snapshot_id,
                engineering_decision_id=inp.engineering_decision_id,
                decision_outcome=inp.decision_outcome,
                root_cause_candidate_id=inp.root_cause_candidate_id,
                policy_id=policy_id,
                policy_version=policy_version,
                taxonomy_version=catalog.taxonomy_version,
                summary_reason=(
                    "Decision outcome is 'insufficient_evidence' with no concrete actionable analyzer gaps; "
                    "generated zero strategies rather than speculating."
                ),
            )

        entry = catalog.require("STRAT-INV-COLLECT-EVIDENCE")
        ctx = cls._build_context(inp, catalog=catalog, entry=entry)
        gap_list_text = "; ".join(concrete_gaps[:3])
        draft = cls._build_draft(
            inp=inp,
            entry=entry,
            ctx=ctx,
            eligibility=StrategyEligibilityTier.INVESTIGATION_FIRST,
            selection_status=StrategySelectionStatus.RECOMMENDED,
            is_primary=True,
            rank=1,
            suitability=TechnicalSuitabilityTier.MODERATE,
            complexity=ImplementationComplexityTier.LOW,
            regression_risk=RegressionRiskTier.LOW,
            reversibility=ReversibilityTier.EASILY_REVERSIBLE,
            scope=StrategyScopeTier.REPOSITORY,
            confidence_penalty=0.05,
            proposed_approach=(
                f"Acquire missing intelligence artifacts ({gap_list_text}) and re-evaluate decision "
                "before considering any code modification."
            ),
            expected_outcome="Closes concrete evidence gaps so downstream decision becomes conclusive.",
            rationale=(
                "Evidence is insufficient for code modification; concrete analyzer gaps justify bounded "
                "evidence collection only."
            ),
            tradeoff="Defers remediation until missing provenance or analyzer coverage is restored.",
            evaluation_classification="evaluated_bounded_evidence_collection",
            assumptions=("Missing repository analyzers can execute on this snapshot.",),
            preconditions=concrete_gaps,
            technical_risks=("Collecting missing evidence may reveal previously hidden high-risk impact.",),
            alternatives=(),
            policy_id=policy_id,
            policy_version=policy_version,
            actor=actor,
        )
        return StrategyExecutionResult(
            repository_id=inp.repository_id,
            snapshot_id=inp.snapshot_id,
            engineering_decision_id=inp.engineering_decision_id,
            decision_outcome=inp.decision_outcome,
            root_cause_candidate_id=inp.root_cause_candidate_id,
            policy_id=policy_id,
            policy_version=policy_version,
            taxonomy_version=catalog.taxonomy_version,
            viable_strategies=(draft,),
            selection_groups=(draft.selection_group_key,),
            summary_reason=(
                "Generated one bounded missing-evidence collection strategy; zero correction strategies emitted."
            ),
        )

    @classmethod
    def _evaluate_investigation_required_outcome(
        cls,
        *,
        inp: StrategyEvaluationInput,
        catalog: StrategyTaxonomyCatalog,
        policy_id: str,
        policy_version: str,
        actor: StrategyActorContext,
    ) -> StrategyExecutionResult:
        viable: List[RemediationStrategyDraft] = []
        rejected: List[RemediationStrategyDraft] = []
        alternatives: List[StrategyAlternativeRecord] = []

        has_contradiction = (
            inp.verification_status == VerificationStatus.CONTRADICTED.value
            or len(inp.contradicting_evidence_ids) > 0
        )

        # Evaluate explicit rejection if a deterministic Phase 7 rule exists while evidence is unsafe/contradicted
        if inp.finding_rule_ids:
            loc_entry = catalog.require("STRAT-DEF-LOCALIZED-FIX")
            loc_ctx = cls._build_context(inp, catalog=catalog, entry=loc_entry)
            if loc_ctx.phase7_compatibility.has_compatible_rule:
                rej_reason = (
                    f"Direct deterministic correction is blocked under 'investigation_required' because "
                    f"verification_status='{inp.verification_status}' with {len(inp.contradicting_evidence_ids)} "
                    "contradicting signal(s)."
                )
                rej_draft = cls._build_draft(
                    inp=inp,
                    entry=loc_entry,
                    ctx=loc_ctx,
                    eligibility=StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED,
                    selection_status=StrategySelectionStatus.NOT_RECOMMENDED,
                    is_primary=False,
                    rank=0,
                    suitability=TechnicalSuitabilityTier.UNSUITABLE,
                    complexity=ImplementationComplexityTier.LOW,
                    regression_risk=RegressionRiskTier.HIGH,
                    reversibility=ReversibilityTier.EASILY_REVERSIBLE,
                    scope=StrategyScopeTier.SYMBOL,
                    confidence_penalty=0.25,
                    proposed_approach="Direct code patch suppressed pending investigation resolution.",
                    expected_outcome="Not eligible until root cause verification advances.",
                    rationale=rej_reason,
                    tradeoff="Applying unverified patches risks masking true defects or introducing regressions.",
                    evaluation_classification="evaluated_rejected",
                    assumptions=(),
                    preconditions=loc_entry.preconditions,
                    technical_risks=("Premature code edit while root cause remains unverified/contradicted.",),
                    alternatives=(),
                    rejection_explanation=rej_reason,
                    policy_id=policy_id,
                    policy_version=policy_version,
                    actor=actor,
                )
                rejected.append(rej_draft)
                alternatives.append(
                    StrategyAlternativeRecord(
                        candidate_strategy_code=loc_entry.strategy_code,
                        strategy_category=loc_entry.category,
                        rejection_classification=StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED.value,
                        is_viable_candidate=False,
                        selection_group_key=rej_draft.selection_group_key,
                        title=loc_entry.title,
                        reason=rej_reason,
                        supporting_evidence_ids=inp.supporting_evidence_ids,
                        contradicting_evidence_ids=inp.contradicting_evidence_ids,
                        unsatisfied_preconditions=(
                            f"Root cause must be verified (currently '{inp.verification_status}').",
                            "Zero unresolved contradicting evidence signals.",
                        ),
                        conditions_to_become_viable=(
                            "Reconcile contradictions and confirm root cause reaches 'evidence_supported' or 'independently_verified'.",
                        ),
                        relative_tradeoffs=("Faster patch synthesis vs unacceptable false-positive/regression risk.",),
                    )
                )

        if has_contradiction:
            audit_entry = catalog.require("STRAT-INV-CONTRADICTION-AUDIT")
            ctx = cls._build_context(inp, catalog=catalog, entry=audit_entry)
            viable.append(
                cls._build_draft(
                    inp=inp,
                    entry=audit_entry,
                    ctx=ctx,
                    eligibility=StrategyEligibilityTier.INVESTIGATION_FIRST,
                    selection_status=StrategySelectionStatus.RECOMMENDED,
                    is_primary=True,
                    rank=1,
                    suitability=TechnicalSuitabilityTier.HIGH,
                    complexity=ImplementationComplexityTier.LOW,
                    regression_risk=RegressionRiskTier.LOW,
                    reversibility=ReversibilityTier.EASILY_REVERSIBLE,
                    scope=StrategyScopeTier.MODULE,
                    confidence_penalty=0.05,
                    proposed_approach=(
                        f"Compare {len(inp.supporting_evidence_ids)} supporting vs {len(inp.contradicting_evidence_ids)} "
                        "contradicting evidence records to establish ground-truth reachability."
                    ),
                    expected_outcome="Resolves evidentiary conflict prior to any code or dependency modification.",
                    rationale="Contradictory signals override risk urgency until validity is confirmed.",
                    tradeoff="Requires focused engineer triage prior to code editing.",
                    evaluation_classification="evaluated_investigation_primary",
                    assumptions=("Referenced cross-engine records remain inspectable on this snapshot.",),
                    preconditions=audit_entry.preconditions,
                    technical_risks=("No code regression risk during read-only investigation.",),
                    alternatives=tuple(alternatives),
                    policy_id=policy_id,
                    policy_version=policy_version,
                    actor=actor,
                )
            )
        else:
            repro_entry = catalog.require("STRAT-INV-TARGETED-REPRO")
            ctx = cls._build_context(inp, catalog=catalog, entry=repro_entry)
            viable.append(
                cls._build_draft(
                    inp=inp,
                    entry=repro_entry,
                    ctx=ctx,
                    eligibility=StrategyEligibilityTier.INVESTIGATION_FIRST,
                    selection_status=StrategySelectionStatus.RECOMMENDED,
                    is_primary=True,
                    rank=1,
                    suitability=TechnicalSuitabilityTier.HIGH,
                    complexity=ImplementationComplexityTier.LOW,
                    regression_risk=RegressionRiskTier.LOW,
                    reversibility=ReversibilityTier.EASILY_REVERSIBLE,
                    scope=StrategyScopeTier.SYMBOL,
                    confidence_penalty=0.05,
                    proposed_approach=(
                        "Design an isolated reproduction test verifying the hypothesized causal path"
                        + (
                            f" and distinguishing among {inp.competing_hypotheses_count} competing hypotheses."
                            if inp.has_strong_or_plausible_alternative
                            else "."
                        )
                    ),
                    expected_outcome="Establishes verified truth of failure trigger before designing code edits.",
                    rationale=(
                        f"Root cause verification status '{inp.verification_status}' requires hypothesis validation first."
                    ),
                    tradeoff="Zero production mutation risk; short triage delay prior to fix design.",
                    evaluation_classification="evaluated_investigation_primary",
                    assumptions=("Target module behavior can be exercised in an isolated test harness.",),
                    preconditions=repro_entry.preconditions,
                    technical_risks=("Inconclusive test setup could still require manual trace inspection.",),
                    alternatives=tuple(alternatives),
                    policy_id=policy_id,
                    policy_version=policy_version,
                    actor=actor,
                )
            )

        if not inp.has_impact_assessment or not inp.has_test_coverage_data:
            char_entry = catalog.require("STRAT-TEST-CHARACTERIZATION")
            char_ctx = cls._build_context(inp, catalog=catalog, entry=char_entry)
            if inp.affected_files or inp.affected_modules:
                viable.append(
                    cls._build_draft(
                        inp=inp,
                        entry=char_entry,
                        ctx=char_ctx,
                        eligibility=StrategyEligibilityTier.INVESTIGATION_FIRST,
                        selection_status=StrategySelectionStatus.CANDIDATE,
                        is_primary=False,
                        rank=2,
                        suitability=TechnicalSuitabilityTier.MODERATE,
                        complexity=ImplementationComplexityTier.LOW,
                        regression_risk=RegressionRiskTier.LOW,
                        reversibility=ReversibilityTier.EASILY_REVERSIBLE,
                        scope=StrategyScopeTier.MODULE,
                        confidence_penalty=0.05,
                        proposed_approach=(
                            "Add non-invasive characterization tests on affected modules to establish behavioral "
                            "baseline before confirming remediation scope."
                        ),
                        expected_outcome="Improves behavioral baseline safety without altering production logic.",
                        rationale="Complementary investigation safety check where coverage or impact data is limited.",
                        tradeoff="Test authoring effort yields reusable regression safety for future fixes.",
                        evaluation_classification="evaluated_complementary_investigation",
                        assumptions=("Affected modules expose testable interfaces.",),
                        preconditions=char_entry.preconditions,
                        technical_risks=("Low risk; test-only additions.",),
                        alternatives=(),
                        policy_id=policy_id,
                        policy_version=policy_version,
                        actor=actor,
                    )
                )

        groups = tuple(dict.fromkeys(d.selection_group_key for d in viable))
        return StrategyExecutionResult(
            repository_id=inp.repository_id,
            snapshot_id=inp.snapshot_id,
            engineering_decision_id=inp.engineering_decision_id,
            decision_outcome=inp.decision_outcome,
            root_cause_candidate_id=inp.root_cause_candidate_id,
            policy_id=policy_id,
            policy_version=policy_version,
            taxonomy_version=catalog.taxonomy_version,
            viable_strategies=tuple(viable),
            rejected_strategies=tuple(rejected),
            alternatives_considered=tuple(alternatives),
            selection_groups=groups,
            summary_reason=(
                f"Decision is 'investigation_required'; generated {len(viable)} investigation-first strategy(ies) "
                f"and suppressed {len(rejected)} premature correction strategy(ies)."
            ),
        )

    @classmethod
    def _evaluate_action_required_outcome(
        cls,
        *,
        inp: StrategyEvaluationInput,
        catalog: StrategyTaxonomyCatalog,
        policy_id: str,
        policy_version: str,
        actor: StrategyActorContext,
    ) -> StrategyExecutionResult:
        ctype = (inp.candidate_type or "").strip()

        if ctype == RootCauseCandidateType.DEPENDENCY_ORIGIN.value:
            return cls._generate_dependency_strategies(
                inp=inp, catalog=catalog, policy_id=policy_id, policy_version=policy_version, actor=actor
            )
        if ctype == RootCauseCandidateType.ARCHITECTURAL_DEPENDENCY.value:
            return cls._generate_architectural_strategies(
                inp=inp, catalog=catalog, policy_id=policy_id, policy_version=policy_version, actor=actor
            )
        if ctype == RootCauseCandidateType.SHARED_SYMBOL_DEFECT_CLUSTER.value:
            return cls._generate_symbol_defect_strategies(
                inp=inp, catalog=catalog, policy_id=policy_id, policy_version=policy_version, actor=actor
            )
        if ctype == RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN.value:
            return cls._generate_cross_engine_strategies(
                inp=inp, catalog=catalog, policy_id=policy_id, policy_version=policy_version, actor=actor
            )

        # Unsupported or gap root cause type -> fail safely without fabricating strategies
        msg = (
            f"Root cause candidate_type '{ctype}' has no evidence-backed correction strategy taxonomy rule "
            "under 'action_required'; refusing to fabricate a correction approach."
        )
        return StrategyExecutionResult(
            repository_id=inp.repository_id,
            snapshot_id=inp.snapshot_id,
            engineering_decision_id=inp.engineering_decision_id,
            decision_outcome=inp.decision_outcome,
            root_cause_candidate_id=inp.root_cause_candidate_id,
            policy_id=policy_id,
            policy_version=policy_version,
            taxonomy_version=catalog.taxonomy_version,
            viable_strategies=(),
            rejected_strategies=(),
            alternatives_considered=(),
            unsupported_taxonomy_gaps=(msg,),
            selection_groups=(),
            summary_reason=msg,
        )

    # ------------------------------------------------------------------
    # Root-Cause-Specific Generators (`action_required`)
    # ------------------------------------------------------------------

    @classmethod
    def _generate_dependency_strategies(
        cls,
        *,
        inp: StrategyEvaluationInput,
        catalog: StrategyTaxonomyCatalog,
        policy_id: str,
        policy_version: str,
        actor: StrategyActorContext,
    ) -> StrategyExecutionResult:
        viable: List[RemediationStrategyDraft] = []
        rejected: List[RemediationStrategyDraft] = []
        alternatives: List[StrategyAlternativeRecord] = []

        verified_direct = len(inp.verified_direct_components)
        verified_indirect = len(inp.verified_indirect_components)
        is_verified = inp.verification_status in _VERIFIED_RCA_STATUSES

        if inp.has_advisory_fixed_version and not inp.has_breaking_major_upgrade_signal:
            upg_entry = catalog.require("STRAT-DEP-TARGETED-UPGRADE")
            upg_ctx = cls._build_context(inp, catalog=catalog, entry=upg_entry)
            hint = f" (advisory fix: {inp.advisory_fixed_version_hint})" if inp.advisory_fixed_version_hint else ""
            alt_trans_entry = catalog.require("STRAT-DEP-TRANSITIVE-CONSTRAINT")
            alt_rep_entry = catalog.require("STRAT-DEP-REPLACEMENT")

            alt_records = [
                StrategyAlternativeRecord(
                    candidate_strategy_code=alt_rep_entry.strategy_code,
                    strategy_category=alt_rep_entry.category,
                    rejection_classification="not_recommended",
                    is_viable_candidate=True,
                    selection_group_key=cls._selection_group(inp.engineering_decision_id, upg_entry),
                    title=alt_rep_entry.title,
                    reason=(
                        "Replacement requires adapter refactoring across callers whereas compatible minor/patch "
                        "upgrade resolves the advisory without API breaks."
                    ),
                    supporting_evidence_ids=inp.supporting_evidence_ids,
                    contradicting_evidence_ids=inp.contradicting_evidence_ids,
                    unsatisfied_preconditions=(),
                    conditions_to_become_viable=(
                        "Switch to replacement if upstream project becomes unmaintained or compatible upgrade introduces runtime incompatibilities.",
                    ),
                    relative_tradeoffs=("Much higher refactor scope vs decoupling from vendor dependency.",),
                )
            ]

            viable.append(
                cls._build_draft(
                    inp=inp,
                    entry=upg_entry,
                    ctx=upg_ctx,
                    eligibility=StrategyEligibilityTier.EVIDENCE_SUPPORTED if is_verified else StrategyEligibilityTier.PLAUSIBLE_UNVERIFIED,
                    selection_status=StrategySelectionStatus.RECOMMENDED,
                    is_primary=True,
                    rank=1,
                    suitability=TechnicalSuitabilityTier.HIGH,
                    complexity=ImplementationComplexityTier.LOW,
                    regression_risk=RegressionRiskTier.LOW if verified_indirect <= 2 else RegressionRiskTier.MODERATE,
                    reversibility=ReversibilityTier.EASILY_REVERSIBLE,
                    scope=StrategyScopeTier.MODULE if verified_indirect == 0 else StrategyScopeTier.SUBSYSTEM,
                    confidence_penalty=0.0 if is_verified else 0.12,
                    proposed_approach=(
                        f"Update manifest dependency constraint to verified non-breaking version{hint} and "
                        f"re-verify {verified_direct + verified_indirect} verified consumer module(s)."
                    ),
                    expected_outcome="Eliminates advisory vulnerability with minimal surface area disruption.",
                    rationale="Authoritative advisory specifies compatible patch without breaking major changes.",
                    tradeoff="Preserves existing APIs with low complexity; assumes upstream semantic versioning holds.",
                    evaluation_classification="evaluated_recommended",
                    assumptions=("Targeted version preserves runtime behavior relied upon by callers.",),
                    preconditions=upg_entry.preconditions,
                    technical_risks=(
                        "Transitive peer dependencies may require coordinated lockfile refresh.",
                    ),
                    alternatives=tuple(alt_records),
                    policy_id=policy_id,
                    policy_version=policy_version,
                    actor=actor,
                )
            )
            alternatives.extend(alt_records)

            # Genuine distinct viable alternative in same mutually exclusive group
            rep_ctx = cls._build_context(inp, catalog=catalog, entry=alt_rep_entry)
            viable.append(
                cls._build_draft(
                    inp=inp,
                    entry=alt_rep_entry,
                    ctx=rep_ctx,
                    eligibility=StrategyEligibilityTier.PLAUSIBLE_UNVERIFIED,
                    selection_status=StrategySelectionStatus.CANDIDATE,
                    is_primary=False,
                    rank=2,
                    suitability=TechnicalSuitabilityTier.MODERATE,
                    complexity=ImplementationComplexityTier.VERY_HIGH,
                    regression_risk=RegressionRiskTier.HIGH,
                    reversibility=ReversibilityTier.HARD_TO_REVERSE,
                    scope=StrategyScopeTier.SUBSYSTEM,
                    confidence_penalty=0.18,
                    proposed_approach=(
                        "Isolate callers behind an internal wrapper and migrate to an actively maintained replacement dependency."
                    ),
                    expected_outcome="Removes reliance on compromised dependency lineage permanently.",
                    rationale="Available mutually exclusive fallback if targeted upgrade proves incompatible.",
                    tradeoff="Significantly higher implementation and regression cost than targeted patch upgrade.",
                    evaluation_classification="evaluated_alternative",
                    assumptions=("A compatible maintained alternative library exists in the ecosystem.",),
                    preconditions=alt_rep_entry.preconditions,
                    technical_risks=("Behavioral drift across edge-case callers during library switch.",),
                    alternatives=(),
                    policy_id=policy_id,
                    policy_version=policy_version,
                    actor=actor,
                )
            )

        elif inp.has_breaking_major_upgrade_signal:
            upg_entry = catalog.require("STRAT-DEP-TARGETED-UPGRADE")
            upg_ctx = cls._build_context(inp, catalog=catalog, entry=upg_entry)
            rej_reason = (
                "Targeted non-breaking upgrade rejected: advisory requires a breaking major version change, "
                "violating backward-compatibility precondition."
            )
            rej_draft = cls._build_draft(
                inp=inp,
                entry=upg_entry,
                ctx=upg_ctx,
                eligibility=StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED,
                selection_status=StrategySelectionStatus.NOT_RECOMMENDED,
                is_primary=False,
                rank=0,
                suitability=TechnicalSuitabilityTier.UNSUITABLE,
                complexity=ImplementationComplexityTier.LOW,
                regression_risk=RegressionRiskTier.HIGH,
                reversibility=ReversibilityTier.EASILY_REVERSIBLE,
                scope=StrategyScopeTier.MODULE,
                confidence_penalty=0.25,
                proposed_approach="Direct manifest version bump rejected due to breaking API changes.",
                expected_outcome="Not suitable without caller migration.",
                rationale=rej_reason,
                tradeoff="Unadapted bump would break verified callers.",
                evaluation_classification="evaluated_rejected",
                assumptions=(),
                preconditions=upg_entry.preconditions,
                technical_risks=("Runtime API/signature breakage in caller modules.",),
                alternatives=(),
                rejection_explanation=rej_reason,
                policy_id=policy_id,
                policy_version=policy_version,
                actor=actor,
            )
            rejected.append(rej_draft)
            alternatives.append(
                StrategyAlternativeRecord(
                    candidate_strategy_code=upg_entry.strategy_code,
                    strategy_category=upg_entry.category,
                    rejection_classification=StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED.value,
                    is_viable_candidate=False,
                    selection_group_key=rej_draft.selection_group_key,
                    title=upg_entry.title,
                    reason=rej_reason,
                    supporting_evidence_ids=inp.supporting_evidence_ids,
                    contradicting_evidence_ids=inp.contradicting_evidence_ids,
                    unsatisfied_preconditions=("Non-breaking compatible advisory fixed version.",),
                    conditions_to_become_viable=("Vendor backports security fix to current major release.",),
                    relative_tradeoffs=("Lower edit scope vs broken API compatibility.",),
                )
            )

            maj_entry = catalog.require("STRAT-DEP-MAJOR-MIGRATION")
            rep_entry = catalog.require("STRAT-DEP-REPLACEMENT")
            maj_ctx = cls._build_context(inp, catalog=catalog, entry=maj_entry)
            rep_ctx = cls._build_context(inp, catalog=catalog, entry=rep_entry)

            # Equal rank tie if migration vs replacement both carry substantial unassessed breaking uncertainty
            tie_uncertainty = len(inp.inferred_or_unverified_reach_components) > 0 or not inp.has_test_coverage_data
            viable.append(
                cls._build_draft(
                    inp=inp,
                    entry=maj_entry,
                    ctx=maj_ctx,
                    eligibility=StrategyEligibilityTier.EVIDENCE_SUPPORTED if is_verified else StrategyEligibilityTier.PLAUSIBLE_UNVERIFIED,
                    selection_status=StrategySelectionStatus.RECOMMENDED,
                    is_primary=True,
                    rank=1,
                    suitability=TechnicalSuitabilityTier.MODERATE,
                    complexity=ImplementationComplexityTier.HIGH,
                    regression_risk=RegressionRiskTier.HIGH,
                    reversibility=ReversibilityTier.MODERATELY_REVERSIBLE,
                    scope=StrategyScopeTier.SUBSYSTEM,
                    confidence_penalty=0.10,
                    proposed_approach=(
                        "Upgrade dependency across major version boundary and update all verified importing "
                        "modules to conform to updated API contracts."
                    ),
                    expected_outcome="Resolves advisory vulnerability via supported major upgrade lineage.",
                    rationale="No non-breaking patch exists; major migration retains ecosystem lineage.",
                    tradeoff="High regression risk unless coupled with caller regression coverage."
                    + (" Tied in preference with replacement pending breaking-diff sizing." if tie_uncertainty else ""),
                    evaluation_classification="evaluated_recommended",
                    assumptions=("Upstream migration guide covers breaking surface used by repository.",),
                    preconditions=maj_entry.preconditions,
                    technical_risks=("Breaking API behavioral changes across caller paths.",),
                    alternatives=tuple(alternatives),
                    policy_id=policy_id,
                    policy_version=policy_version,
                    actor=actor,
                )
            )
            viable.append(
                cls._build_draft(
                    inp=inp,
                    entry=rep_entry,
                    ctx=rep_ctx,
                    eligibility=StrategyEligibilityTier.PLAUSIBLE_UNVERIFIED,
                    selection_status=StrategySelectionStatus.CANDIDATE,
                    is_primary=False,
                    rank=1 if tie_uncertainty else 2,
                    suitability=TechnicalSuitabilityTier.MODERATE,
                    complexity=ImplementationComplexityTier.VERY_HIGH,
                    regression_risk=RegressionRiskTier.HIGH,
                    reversibility=ReversibilityTier.HARD_TO_REVERSE,
                    scope=StrategyScopeTier.SUBSYSTEM,
                    confidence_penalty=0.15,
                    proposed_approach="Introduce internal facade and migrate callers to an alternative maintained package.",
                    expected_outcome="Eliminates dependency risk while isolating future vendor upgrades.",
                    rationale="Viable mutually exclusive alternative when major migration cost rivals library replacement.",
                    tradeoff="Higher initial effort; reduces future breaking migration exposure."
                    + (" Ranked equally with major migration due to missing breaking-change coverage data." if tie_uncertainty else ""),
                    evaluation_classification="evaluated_alternative",
                    assumptions=("Suitable maintained alternative satisfies required functional contracts.",),
                    preconditions=rep_entry.preconditions,
                    technical_risks=("Semantic differences between old and replacement packages.",),
                    alternatives=(),
                    policy_id=policy_id,
                    policy_version=policy_version,
                    actor=actor,
                )
            )
        else:
            # Advisory exists without known fixed version -> never invent a version; emit containment/transitive + reject blind bump
            upg_entry = catalog.require("STRAT-DEP-TARGETED-UPGRADE")
            upg_ctx = cls._build_context(inp, catalog=catalog, entry=upg_entry)
            rej_reason = (
                "Targeted dependency upgrade rejected because no authoritative compatible fixed version is present "
                "in verified advisory evidence; refusing to invent package versions."
            )
            rej_draft = cls._build_draft(
                inp=inp,
                entry=upg_entry,
                ctx=upg_ctx,
                eligibility=StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED,
                selection_status=StrategySelectionStatus.NOT_RECOMMENDED,
                is_primary=False,
                rank=0,
                suitability=TechnicalSuitabilityTier.UNSUITABLE,
                complexity=ImplementationComplexityTier.LOW,
                regression_risk=RegressionRiskTier.HIGH,
                reversibility=ReversibilityTier.EASILY_REVERSIBLE,
                scope=StrategyScopeTier.FILE,
                confidence_penalty=0.30,
                proposed_approach="Version bump suppressed because safe target version metadata is unavailable.",
                expected_outcome="Blocked until advisory metadata provides verified fixed version.",
                rationale=rej_reason,
                tradeoff="Refusing speculative bumps prevents pinning still-vulnerable or incompatible releases.",
                evaluation_classification="evaluated_rejected",
                assumptions=(),
                preconditions=upg_entry.preconditions,
                technical_risks=("Speculative package versions could break builds or fail to patch CVE.",),
                alternatives=(),
                rejection_explanation=rej_reason,
                policy_id=policy_id,
                policy_version=policy_version,
                actor=actor,
            )
            rejected.append(rej_draft)
            alternatives.append(
                StrategyAlternativeRecord(
                    candidate_strategy_code=upg_entry.strategy_code,
                    strategy_category=upg_entry.category,
                    rejection_classification=StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED.value,
                    is_viable_candidate=False,
                    selection_group_key=rej_draft.selection_group_key,
                    title=upg_entry.title,
                    reason=rej_reason,
                    supporting_evidence_ids=inp.supporting_evidence_ids,
                    contradicting_evidence_ids=inp.contradicting_evidence_ids,
                    unsatisfied_preconditions=("Authoritative advisory fixed version metadata.",),
                    conditions_to_become_viable=("Refresh vulnerability feed with verified patched release.",),
                    relative_tradeoffs=("Speculative guess vs verified safety.",),
                )
            )

            trans_entry = catalog.require("STRAT-DEP-TRANSITIVE-CONSTRAINT")
            trans_ctx = cls._build_context(inp, catalog=catalog, entry=trans_entry)
            viable.append(
                cls._build_draft(
                    inp=inp,
                    entry=trans_entry,
                    ctx=trans_ctx,
                    eligibility=StrategyEligibilityTier.PLAUSIBLE_UNVERIFIED,
                    selection_status=StrategySelectionStatus.CANDIDATE,
                    is_primary=True,
                    rank=1,
                    suitability=TechnicalSuitabilityTier.LOW,
                    complexity=ImplementationComplexityTier.MODERATE,
                    regression_risk=RegressionRiskTier.MODERATE,
                    reversibility=ReversibilityTier.EASILY_REVERSIBLE,
                    scope=StrategyScopeTier.FILE,
                    confidence_penalty=0.20,
                    proposed_approach=(
                        "Audit lockfile resolution constraints and isolate reachable callers until vendor "
                        "advisory specifies a verified patched release."
                    ),
                    expected_outcome="Reduces transitive exposure without fabricating unverified version pins.",
                    rationale="Advisory lacks fixed version hint; transitive/lockfile constraint or replacement is plausible.",
                    tradeoff="Requires resolver verification before applying permanent manifest change.",
                    evaluation_classification="evaluated_plausible_unverified",
                    assumptions=("Transitive constraint override does not conflict with parent dependencies.",),
                    preconditions=trans_entry.preconditions,
                    technical_risks=("Advisory may still lack any patched upstream release.",),
                    alternatives=tuple(alternatives),
                    policy_id=policy_id,
                    policy_version=policy_version,
                    actor=actor,
                )
            )

        # Complementary containment or regression tests (separate selection groups!)
        if inp.risk_tier in (RiskTier.CRITICAL.value, RiskTier.HIGH.value) and (
            verified_indirect >= 2 or not inp.has_advisory_fixed_version
        ):
            mit_entry = catalog.require("STRAT-MIT-TEMP-CONTAINMENT")
            mit_ctx = cls._build_context(inp, catalog=catalog, entry=mit_entry)
            viable.append(
                cls._build_draft(
                    inp=inp,
                    entry=mit_entry,
                    ctx=mit_ctx,
                    eligibility=StrategyEligibilityTier.EVIDENCE_SUPPORTED,
                    selection_status=StrategySelectionStatus.CANDIDATE,
                    is_primary=False,
                    rank=len(viable) + 1,
                    suitability=TechnicalSuitabilityTier.MODERATE,
                    complexity=ImplementationComplexityTier.LOW,
                    regression_risk=RegressionRiskTier.LOW,
                    reversibility=ReversibilityTier.EASILY_REVERSIBLE,
                    scope=StrategyScopeTier.MODULE,
                    confidence_penalty=0.05,
                    proposed_approach="Guard exposed dependency invocation boundaries while upgrade rollout is verified.",
                    expected_outcome="Complementary risk reduction alongside long-term dependency update.",
                    rationale="High/critical exposure across multiple verified callers justifies layered containment.",
                    tradeoff="Complementary short-term guard; does not remove vulnerable artifact from manifest.",
                    evaluation_classification="evaluated_complementary",
                    assumptions=("Caller invocation boundary allows defensive validation.",),
                    preconditions=mit_entry.preconditions,
                    technical_risks=("Temporary guard must not mask permanent upgrade completion.",),
                    alternatives=(),
                    policy_id=policy_id,
                    policy_version=policy_version,
                    actor=actor,
                )
            )

        if verified_direct + verified_indirect > 0:
            test_entry = catalog.require("STRAT-TEST-REGRESSION-EXPANSION")
            test_ctx = cls._build_context(inp, catalog=catalog, entry=test_entry)
            viable.append(
                cls._build_draft(
                    inp=inp,
                    entry=test_entry,
                    ctx=test_ctx,
                    eligibility=StrategyEligibilityTier.EVIDENCE_SUPPORTED,
                    selection_status=StrategySelectionStatus.CANDIDATE,
                    is_primary=False,
                    rank=len(viable) + 1,
                    suitability=TechnicalSuitabilityTier.HIGH,
                    complexity=ImplementationComplexityTier.LOW,
                    regression_risk=RegressionRiskTier.LOW,
                    reversibility=ReversibilityTier.EASILY_REVERSIBLE,
                    scope=StrategyScopeTier.MODULE,
                    confidence_penalty=0.0,
                    proposed_approach=(
                        f"Add regression tests verifying contract behavior across {verified_direct + verified_indirect} "
                        "verified downstream caller component(s)."
                    ),
                    expected_outcome="Complementary verification catching subtle library upgrade side effects.",
                    rationale="Verified downstream callers warrant regression validation regardless of chosen upgrade path.",
                    tradeoff="Complementary testing investment with zero production regression risk.",
                    evaluation_classification="evaluated_complementary",
                    assumptions=("Verified caller symbols are unit/integration testable.",),
                    preconditions=test_entry.preconditions,
                    technical_risks=("Low risk; additive test coverage.",),
                    alternatives=(),
                    policy_id=policy_id,
                    policy_version=policy_version,
                    actor=actor,
                )
            )

        groups = tuple(dict.fromkeys(d.selection_group_key for d in viable))
        return StrategyExecutionResult(
            repository_id=inp.repository_id,
            snapshot_id=inp.snapshot_id,
            engineering_decision_id=inp.engineering_decision_id,
            decision_outcome=inp.decision_outcome,
            root_cause_candidate_id=inp.root_cause_candidate_id,
            policy_id=policy_id,
            policy_version=policy_version,
            taxonomy_version=catalog.taxonomy_version,
            viable_strategies=tuple(viable[:5]),
            rejected_strategies=tuple(rejected[:5]),
            alternatives_considered=tuple(alternatives[:10]),
            selection_groups=groups,
            summary_reason=(
                f"Evaluated dependency_origin decision into {len(viable)} viable strategy(ies) "
                f"and {len(rejected)} explicitly rejected candidate(s)."
            ),
        )

    @classmethod
    def _generate_architectural_strategies(
        cls,
        *,
        inp: StrategyEvaluationInput,
        catalog: StrategyTaxonomyCatalog,
        policy_id: str,
        policy_version: str,
        actor: StrategyActorContext,
    ) -> StrategyExecutionResult:
        viable: List[RemediationStrategyDraft] = []
        rejected: List[RemediationStrategyDraft] = []
        alternatives: List[StrategyAlternativeRecord] = []

        has_verified_structure = (
            inp.has_verified_architecture_cycle
            or inp.has_verified_architecture_edges
            or len(inp.verified_direct_components) > 0
        )

        # Strict safety rule: never infer broad architectural refactoring solely from contextual file associations!
        if not has_verified_structure:
            cyc_entry = catalog.require("STRAT-ARCH-CYCLE-ELIMINATION")
            cyc_ctx = cls._build_context(inp, catalog=catalog, entry=cyc_entry)
            rej_reason = (
                "Architectural refactoring rejected: only contextual/inferred associations exist without "
                "verified AST import edges or cycle relationships."
            )
            rej_draft = cls._build_draft(
                inp=inp,
                entry=cyc_entry,
                ctx=cyc_ctx,
                eligibility=StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED,
                selection_status=StrategySelectionStatus.NOT_RECOMMENDED,
                is_primary=False,
                rank=0,
                suitability=TechnicalSuitabilityTier.UNSUITABLE,
                complexity=ImplementationComplexityTier.HIGH,
                regression_risk=RegressionRiskTier.HIGH,
                reversibility=ReversibilityTier.MODERATELY_REVERSIBLE,
                scope=StrategyScopeTier.SUBSYSTEM,
                confidence_penalty=0.30,
                proposed_approach="Broad architectural refactoring suppressed pending verified import graph.",
                expected_outcome="Refused until structural edges are verified.",
                rationale=rej_reason,
                tradeoff="Prevents speculative restructuring of uncoupled modules.",
                evaluation_classification="evaluated_rejected",
                assumptions=(),
                preconditions=cyc_entry.preconditions,
                technical_risks=("High churn on modules with unverified structural coupling.",),
                alternatives=(),
                rejection_explanation=rej_reason,
                policy_id=policy_id,
                policy_version=policy_version,
                actor=actor,
            )
            rejected.append(rej_draft)
            alternatives.append(
                StrategyAlternativeRecord(
                    candidate_strategy_code=cyc_entry.strategy_code,
                    strategy_category=cyc_entry.category,
                    rejection_classification=StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED.value,
                    is_viable_candidate=False,
                    selection_group_key=rej_draft.selection_group_key,
                    title=cyc_entry.title,
                    reason=rej_reason,
                    supporting_evidence_ids=inp.supporting_evidence_ids,
                    contradicting_evidence_ids=inp.contradicting_evidence_ids,
                    unsatisfied_preconditions=("Verified architectural cycle or AST dependency edges.",),
                    conditions_to_become_viable=("Re-run architecture analyzer with complete AST edge resolution.",),
                    relative_tradeoffs=("Speculative refactor vs verified evidence collection.",),
                )
            )
            inv_entry = catalog.require("STRAT-INV-COLLECT-EVIDENCE")
            inv_ctx = cls._build_context(inp, catalog=catalog, entry=inv_entry)
            viable.append(
                cls._build_draft(
                    inp=inp,
                    entry=inv_entry,
                    ctx=inv_ctx,
                    eligibility=StrategyEligibilityTier.INVESTIGATION_FIRST,
                    selection_status=StrategySelectionStatus.RECOMMENDED,
                    is_primary=True,
                    rank=1,
                    suitability=TechnicalSuitabilityTier.MODERATE,
                    complexity=ImplementationComplexityTier.LOW,
                    regression_risk=RegressionRiskTier.LOW,
                    reversibility=ReversibilityTier.EASILY_REVERSIBLE,
                    scope=StrategyScopeTier.MODULE,
                    confidence_penalty=0.15,
                    proposed_approach="Verify actual module import edges before selecting an architectural restructure.",
                    expected_outcome="Confirms structural coupling prior to modifying module boundaries.",
                    rationale="Contextual associations alone cannot justify broad architectural refactoring.",
                    tradeoff="Safely defers structural refactoring until verified dependency graph is complete.",
                    evaluation_classification="evaluated_investigation_fallback",
                    assumptions=("Source modules are parseable by architecture analyzer.",),
                    preconditions=("Unverified structural edges on architectural candidate.",),
                    technical_risks=("Minimal; read-only verification.",),
                    alternatives=tuple(alternatives),
                    policy_id=policy_id,
                    policy_version=policy_version,
                    actor=actor,
                )
            )
            return StrategyExecutionResult(
                repository_id=inp.repository_id,
                snapshot_id=inp.snapshot_id,
                engineering_decision_id=inp.engineering_decision_id,
                decision_outcome=inp.decision_outcome,
                root_cause_candidate_id=inp.root_cause_candidate_id,
                policy_id=policy_id,
                policy_version=policy_version,
                taxonomy_version=catalog.taxonomy_version,
                viable_strategies=tuple(viable),
                rejected_strategies=tuple(rejected),
                alternatives_considered=tuple(alternatives),
                selection_groups=(viable[0].selection_group_key,),
                summary_reason=(
                    "Contextual-only evidence rejected broad architectural refactoring and deferred to structural verification."
                ),
            )

        if inp.has_verified_architecture_cycle:
            inv_entry = catalog.require("STRAT-ARCH-INTERFACE-INVERSION")
            ext_entry = catalog.require("STRAT-ARCH-CONTRACT-EXTRACTION")
            cyc_entry = catalog.require("STRAT-ARCH-CYCLE-ELIMINATION")

            tie = not inp.has_test_coverage_data and len(inp.verified_direct_components) <= 2
            inv_ctx = cls._build_context(inp, catalog=catalog, entry=inv_entry)
            ext_ctx = cls._build_context(inp, catalog=catalog, entry=ext_entry)

            viable.append(
                cls._build_draft(
                    inp=inp,
                    entry=inv_entry,
                    ctx=inv_ctx,
                    eligibility=StrategyEligibilityTier.EVIDENCE_SUPPORTED,
                    selection_status=StrategySelectionStatus.RECOMMENDED,
                    is_primary=True,
                    rank=1,
                    suitability=TechnicalSuitabilityTier.HIGH,
                    complexity=ImplementationComplexityTier.MODERATE,
                    regression_risk=RegressionRiskTier.MODERATE,
                    reversibility=ReversibilityTier.MODERATELY_REVERSIBLE,
                    scope=StrategyScopeTier.SUBSYSTEM,
                    confidence_penalty=0.05 if not tie else 0.10,
                    proposed_approach=(
                        "Invert backward import edge inside the verified cycle by introducing a Protocol/ABC "
                        "owned by the higher-level module."
                    ),
                    expected_outcome="Eliminates cyclic import graph while preserving runtime collaborations.",
                    rationale="Verified cycle between modules warrants targeted interface inversion.",
                    tradeoff=(
                        "Minimal code movement compared to full package reorganization; ties with shared contract "
                        "extraction when bidirectional DTO sharing is indistinguishable."
                        if tie
                        else "Preserves existing module responsibilities while inverting dependency direction."
                    ),
                    evaluation_classification="evaluated_recommended",
                    assumptions=("Runtime dependencies can be injected at composition boundary.",),
                    preconditions=inv_entry.preconditions,
                    technical_risks=("May expose circular initialization order if singletons remain.",),
                    alternatives=(),
                    policy_id=policy_id,
                    policy_version=policy_version,
                    actor=actor,
                )
            )
            viable.append(
                cls._build_draft(
                    inp=inp,
                    entry=ext_entry,
                    ctx=ext_ctx,
                    eligibility=StrategyEligibilityTier.EVIDENCE_SUPPORTED,
                    selection_status=StrategySelectionStatus.CANDIDATE,
                    is_primary=False,
                    rank=1 if tie else 2,
                    suitability=TechnicalSuitabilityTier.HIGH if tie else TechnicalSuitabilityTier.MODERATE,
                    complexity=ImplementationComplexityTier.MODERATE,
                    regression_risk=RegressionRiskTier.LOW,
                    reversibility=ReversibilityTier.MODERATELY_REVERSIBLE,
                    scope=StrategyScopeTier.SUBSYSTEM,
                    confidence_penalty=0.08 if not tie else 0.10,
                    proposed_approach=(
                        "Extract shared domain DTOs/types imported mutually across cycle members into a leaf contract module."
                    ),
                    expected_outcome="Removes mutual module imports cleanly when shared types cause the cycle.",
                    rationale="Equal-rank mutually exclusive alternative when shared models drive bidirectional imports.",
                    tradeoff="Requires updating import paths across both modules; avoids runtime indirection."
                    + (" Tied in rank pending inspection of whether cycle carries behavior vs pure types." if tie else ""),
                    evaluation_classification="evaluated_alternative",
                    assumptions=("Cycle stems primarily from shared types/constants rather than mutual service calls.",),
                    preconditions=ext_entry.preconditions,
                    technical_risks=("Import churn across caller test suites.",),
                    alternatives=(),
                    policy_id=policy_id,
                    policy_version=policy_version,
                    actor=actor,
                )
            )
            alternatives.append(
                StrategyAlternativeRecord(
                    candidate_strategy_code=cyc_entry.strategy_code,
                    strategy_category=cyc_entry.category,
                    rejection_classification="plausible_alternative",
                    is_viable_candidate=False,
                    selection_group_key=viable[0].selection_group_key,
                    title=cyc_entry.title,
                    reason="Broader full-cluster decomposition unnecessary unless localized inversion/extraction fails.",
                    supporting_evidence_ids=inp.supporting_evidence_ids,
                    contradicting_evidence_ids=inp.contradicting_evidence_ids,
                    unsatisfied_preconditions=(),
                    conditions_to_become_viable=("Cycle spans >= 3 interdependent stateful subsystems.",),
                    relative_tradeoffs=("Higher structural churn vs cleaner subsystem separation.",),
                )
            )
        else:
            bnd_entry = catalog.require("STRAT-ARCH-BOUNDARY-SEPARATION")
            bnd_ctx = cls._build_context(inp, catalog=catalog, entry=bnd_entry)
            viable.append(
                cls._build_draft(
                    inp=inp,
                    entry=bnd_entry,
                    ctx=bnd_ctx,
                    eligibility=StrategyEligibilityTier.EVIDENCE_SUPPORTED,
                    selection_status=StrategySelectionStatus.RECOMMENDED,
                    is_primary=True,
                    rank=1,
                    suitability=TechnicalSuitabilityTier.HIGH,
                    complexity=ImplementationComplexityTier.HIGH,
                    regression_risk=RegressionRiskTier.MODERATE,
                    reversibility=ReversibilityTier.MODERATELY_REVERSIBLE,
                    scope=StrategyScopeTier.SUBSYSTEM,
                    confidence_penalty=0.05,
                    proposed_approach="Route cross-layer accesses exclusively through verified boundary facade.",
                    expected_outcome="Restores strict architectural layering verified by architecture checks.",
                    rationale="Verified cross-layer violation without cycles fits boundary separation.",
                    tradeoff="Larger refactor footprint than single-file patch; prevents recurring layer leaks.",
                    evaluation_classification="evaluated_recommended",
                    assumptions=("Boundary facade exposes required read/write operations.",),
                    preconditions=bnd_entry.preconditions,
                    technical_risks=("Caller signature adaptation across violating modules.",),
                    alternatives=(),
                    policy_id=policy_id,
                    policy_version=policy_version,
                    actor=actor,
                )
            )

        # Complementary characterization / regression testing when coverage unknown or indirect reach >= 2
        if not inp.has_test_coverage_data or len(inp.verified_indirect_components) >= 2:
            test_entry = catalog.require(
                "STRAT-TEST-CHARACTERIZATION" if not inp.has_test_coverage_data else "STRAT-TEST-REGRESSION-EXPANSION"
            )
            test_ctx = cls._build_context(inp, catalog=catalog, entry=test_entry)
            viable.append(
                cls._build_draft(
                    inp=inp,
                    entry=test_entry,
                    ctx=test_ctx,
                    eligibility=StrategyEligibilityTier.EVIDENCE_SUPPORTED,
                    selection_status=StrategySelectionStatus.CANDIDATE,
                    is_primary=False,
                    rank=len(viable) + 1,
                    suitability=TechnicalSuitabilityTier.HIGH,
                    complexity=ImplementationComplexityTier.LOW,
                    regression_risk=RegressionRiskTier.LOW,
                    reversibility=ReversibilityTier.EASILY_REVERSIBLE,
                    scope=StrategyScopeTier.MODULE,
                    confidence_penalty=0.0,
                    proposed_approach="Add behavioral tests before moving module symbols across architectural boundaries.",
                    expected_outcome="Complementary safety harness protecting module contracts during decoupling.",
                    rationale="Architectural moves require regression safety when baseline coverage is unknown or blast radius is wide.",
                    tradeoff="Additive test investment with zero production side effects.",
                    evaluation_classification="evaluated_complementary",
                    assumptions=("Modules can be exercised via unit/integration tests.",),
                    preconditions=test_entry.preconditions,
                    technical_risks=("Low risk.",),
                    alternatives=(),
                    policy_id=policy_id,
                    policy_version=policy_version,
                    actor=actor,
                )
            )

        groups = tuple(dict.fromkeys(d.selection_group_key for d in viable))
        return StrategyExecutionResult(
            repository_id=inp.repository_id,
            snapshot_id=inp.snapshot_id,
            engineering_decision_id=inp.engineering_decision_id,
            decision_outcome=inp.decision_outcome,
            root_cause_candidate_id=inp.root_cause_candidate_id,
            policy_id=policy_id,
            policy_version=policy_version,
            taxonomy_version=catalog.taxonomy_version,
            viable_strategies=tuple(viable[:5]),
            rejected_strategies=tuple(rejected[:5]),
            alternatives_considered=tuple(alternatives[:10]),
            selection_groups=groups,
            summary_reason=f"Evaluated architectural_dependency decision into {len(viable)} viable strategy(ies).",
        )

    @classmethod
    def _generate_symbol_defect_strategies(
        cls,
        *,
        inp: StrategyEvaluationInput,
        catalog: StrategyTaxonomyCatalog,
        policy_id: str,
        policy_version: str,
        actor: StrategyActorContext,
    ) -> StrategyExecutionResult:
        viable: List[RemediationStrategyDraft] = []
        rejected: List[RemediationStrategyDraft] = []
        alternatives: List[StrategyAlternativeRecord] = []

        loc_entry = catalog.require("STRAT-DEF-LOCALIZED-FIX")
        loc_ctx = cls._build_context(inp, catalog=catalog, entry=loc_entry)
        has_failed_phase7 = inp.remediation_context.validation_failed_count > 0
        has_phase7_rule = loc_ctx.phase7_compatibility.has_compatible_rule

        if has_failed_phase7:
            rej_reason = (
                f"Localized automated defect fix rejected because {inp.remediation_context.validation_failed_count} "
                "prior Phase 7 patch proposal(s) failed validation checks."
            )
            rej_draft = cls._build_draft(
                inp=inp,
                entry=loc_entry,
                ctx=loc_ctx,
                eligibility=StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED,
                selection_status=StrategySelectionStatus.NOT_RECOMMENDED,
                is_primary=False,
                rank=0,
                suitability=TechnicalSuitabilityTier.UNSUITABLE,
                complexity=ImplementationComplexityTier.LOW,
                regression_risk=RegressionRiskTier.HIGH,
                reversibility=ReversibilityTier.EASILY_REVERSIBLE,
                scope=StrategyScopeTier.SYMBOL,
                confidence_penalty=0.25,
                proposed_approach="Localized Phase 7 rule path rejected after prior validation failure.",
                expected_outcome="Not eligible; requires manual hardening or refactoring.",
                rationale=rej_reason,
                tradeoff="Avoids re-proposing failing patch transformations.",
                evaluation_classification="evaluated_rejected",
                assumptions=(),
                preconditions=loc_entry.preconditions,
                technical_risks=("Repeated syntactic/semantic drift failure on target snippet.",),
                alternatives=(),
                rejection_explanation=rej_reason,
                policy_id=policy_id,
                policy_version=policy_version,
                actor=actor,
            )
            rejected.append(rej_draft)
            alternatives.append(
                StrategyAlternativeRecord(
                    candidate_strategy_code=loc_entry.strategy_code,
                    strategy_category=loc_entry.category,
                    rejection_classification=StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED.value,
                    is_viable_candidate=False,
                    selection_group_key=rej_draft.selection_group_key,
                    title=loc_entry.title,
                    reason=rej_reason,
                    supporting_evidence_ids=inp.supporting_evidence_ids,
                    contradicting_evidence_ids=inp.contradicting_evidence_ids,
                    unsatisfied_preconditions=("Clean Phase 7 validation posture without VALIDATION_FAILED history.",),
                    conditions_to_become_viable=("Target pattern refactored so deterministic AST preconditions hold.",),
                    relative_tradeoffs=("Automated single-line replacement vs safe manual hardening.",),
                )
            )

        # Notice: Even under CRITICAL risk, single-site Phase 7-compatible defect prefers narrow localized fix (never invasive arch refactor!)
        if has_phase7_rule and not has_failed_phase7 and not inp.has_multi_site_defect_cluster:
            viable.append(
                cls._build_draft(
                    inp=inp,
                    entry=loc_entry,
                    ctx=loc_ctx,
                    eligibility=StrategyEligibilityTier.EVIDENCE_SUPPORTED,
                    selection_status=StrategySelectionStatus.RECOMMENDED,
                    is_primary=True,
                    rank=1,
                    suitability=TechnicalSuitabilityTier.HIGH,
                    complexity=ImplementationComplexityTier.LOW,
                    regression_risk=RegressionRiskTier.LOW,
                    reversibility=ReversibilityTier.EASILY_REVERSIBLE,
                    scope=StrategyScopeTier.SYMBOL,
                    confidence_penalty=0.0,
                    proposed_approach=(
                        f"Apply narrowly scoped deterministic correction aligned with compatible Phase 7 rule(s) "
                        f"({', '.join(loc_ctx.phase7_compatibility.compatible_rule_ids)}), subject to normal "
                        "Phase 7 validation and human approval."
                    ),
                    expected_outcome="Eliminates localized symbol defect with minimal regression surface.",
                    rationale=(
                        "Phase 7 catalog exposes deterministic rule metadata matching verified finding(s); "
                        "narrow localized correction is superior to invasive architectural changes regardless of severity label."
                    ),
                    tradeoff="Preserves module structure with low complexity; assumes no unmodeled multi-site side effects.",
                    evaluation_classification="evaluated_recommended",
                    assumptions=("Affected symbol preserves semantics under deterministic safe transformation.",),
                    preconditions=loc_entry.preconditions,
                    technical_risks=("Minimal surface; verify caller inputs at symbol boundary.",),
                    alternatives=tuple(alternatives),
                    policy_id=policy_id,
                    policy_version=policy_version,
                    actor=actor,
                )
            )
            if inp.risk_tier in (RiskTier.CRITICAL.value, RiskTier.HIGH.value):
                val_entry = catalog.require("STRAT-SEC-INPUT-VALIDATION")
                val_ctx = cls._build_context(inp, catalog=catalog, entry=val_entry)
                viable.append(
                    cls._build_draft(
                        inp=inp,
                        entry=val_entry,
                        ctx=val_ctx,
                        eligibility=StrategyEligibilityTier.EVIDENCE_SUPPORTED,
                        selection_status=StrategySelectionStatus.CANDIDATE,
                        is_primary=False,
                        rank=2,
                        suitability=TechnicalSuitabilityTier.MODERATE,
                        complexity=ImplementationComplexityTier.MODERATE,
                        regression_risk=RegressionRiskTier.LOW,
                        reversibility=ReversibilityTier.EASILY_REVERSIBLE,
                        scope=StrategyScopeTier.MODULE,
                        confidence_penalty=0.05,
                        proposed_approach="Harden caller trust boundary with explicit allowlist/type validation.",
                        expected_outcome="Complementary defense-in-depth at caller entry points.",
                        rationale="High/critical security exposure supports complementary boundary input validation.",
                        tradeoff="Defense-in-depth complementary option; does not replace core symbol fix.",
                        evaluation_classification="evaluated_complementary",
                        assumptions=("Untrusted input enters through identifiable module boundary.",),
                        preconditions=val_entry.preconditions,
                        technical_risks=("Ensure error responses remain consistent for malformed payloads.",),
                        alternatives=(),
                        policy_id=policy_id,
                        policy_version=policy_version,
                        actor=actor,
                    )
                )
        else:
            # Multi-site cluster or no Phase 7 automated rule -> Security Hardening or Refactoring
            if inp.has_multi_site_defect_cluster:
                prim_entry = catalog.require("STRAT-REFAC-MODULAR-DECOMPOSITION")
                alt_entry = catalog.require("STRAT-SEC-HARDENING")
            else:
                prim_entry = catalog.require("STRAT-SEC-HARDENING")
                alt_entry = catalog.require("STRAT-REFAC-MODULAR-DECOMPOSITION")

            prim_ctx = cls._build_context(inp, catalog=catalog, entry=prim_entry)
            viable.append(
                cls._build_draft(
                    inp=inp,
                    entry=prim_entry,
                    ctx=prim_ctx,
                    eligibility=StrategyEligibilityTier.EVIDENCE_SUPPORTED,
                    selection_status=StrategySelectionStatus.RECOMMENDED,
                    is_primary=True,
                    rank=1,
                    suitability=TechnicalSuitabilityTier.HIGH,
                    complexity=prim_entry.typical_complexity,
                    regression_risk=prim_entry.typical_regression_risk,
                    reversibility=prim_entry.reversibility,
                    scope=prim_entry.expected_scope,
                    confidence_penalty=0.05,
                    proposed_approach=(
                        f"Execute {prim_entry.title.lower()} across verified affected file(s) and symbol(s)."
                    ),
                    expected_outcome="Addresses defect cluster holistically where automated single-line rules are insufficient.",
                    rationale=(
                        "Multi-site complexity cluster or lack of safe single-line Phase 7 rule requires structured manual hardening."
                    ),
                    tradeoff="Higher engineering effort than single-line patch; handles complex control flow safely.",
                    evaluation_classification="evaluated_recommended",
                    assumptions=("Targeted symbols retain clear caller boundaries.",),
                    preconditions=prim_entry.preconditions,
                    technical_risks=("Behavior change across clustered symbol helpers if untested.",),
                    alternatives=tuple(alternatives),
                    policy_id=policy_id,
                    policy_version=policy_version,
                    actor=actor,
                )
            )
            if not inp.has_multi_site_defect_cluster:
                # Provide refactoring as mutually exclusive deeper option if defect repeats structurally
                alt_ctx = cls._build_context(inp, catalog=catalog, entry=alt_entry)
                viable.append(
                    cls._build_draft(
                        inp=inp,
                        entry=alt_entry,
                        ctx=alt_ctx,
                        eligibility=StrategyEligibilityTier.PLAUSIBLE_UNVERIFIED,
                        selection_status=StrategySelectionStatus.CANDIDATE,
                        is_primary=False,
                        rank=2,
                        suitability=TechnicalSuitabilityTier.MODERATE,
                        complexity=alt_entry.typical_complexity,
                        regression_risk=alt_entry.typical_regression_risk,
                        reversibility=alt_entry.reversibility,
                        scope=alt_entry.expected_scope,
                        confidence_penalty=0.12,
                        proposed_approach="Decompose overloaded target symbol while hardening unsafe primitives.",
                        expected_outcome="Reduces future defect recurrence on complex modules.",
                        rationale="Alternative mutually exclusive structural improvement if hardening touches complex function.",
                        tradeoff="Higher refactor complexity vs improved maintainability.",
                        evaluation_classification="evaluated_alternative",
                        assumptions=("Function complexity contributes to repeated defects.",),
                        preconditions=alt_entry.preconditions,
                        technical_risks=("Broader diff footprint.",),
                        alternatives=(),
                        policy_id=policy_id,
                        policy_version=policy_version,
                        actor=actor,
                    )
                )

        if len(inp.verified_direct_components) + len(inp.verified_indirect_components) > 0:
            test_entry = catalog.require("STRAT-TEST-REGRESSION-EXPANSION")
            test_ctx = cls._build_context(inp, catalog=catalog, entry=test_entry)
            viable.append(
                cls._build_draft(
                    inp=inp,
                    entry=test_entry,
                    ctx=test_ctx,
                    eligibility=StrategyEligibilityTier.EVIDENCE_SUPPORTED,
                    selection_status=StrategySelectionStatus.CANDIDATE,
                    is_primary=False,
                    rank=len(viable) + 1,
                    suitability=TechnicalSuitabilityTier.HIGH,
                    complexity=ImplementationComplexityTier.LOW,
                    regression_risk=RegressionRiskTier.LOW,
                    reversibility=ReversibilityTier.EASILY_REVERSIBLE,
                    scope=StrategyScopeTier.MODULE,
                    confidence_penalty=0.0,
                    proposed_approach="Expand unit/regression coverage around verified symbol callers.",
                    expected_outcome="Complementary regression safety around corrected defect.",
                    rationale="Verified symbol callers benefit from regression assertions.",
                    tradeoff="Additive test safety.",
                    evaluation_classification="evaluated_complementary",
                    assumptions=("Symbol callers are testable.",),
                    preconditions=test_entry.preconditions,
                    technical_risks=("Low risk.",),
                    alternatives=(),
                    policy_id=policy_id,
                    policy_version=policy_version,
                    actor=actor,
                )
            )

        groups = tuple(dict.fromkeys(d.selection_group_key for d in viable))
        return StrategyExecutionResult(
            repository_id=inp.repository_id,
            snapshot_id=inp.snapshot_id,
            engineering_decision_id=inp.engineering_decision_id,
            decision_outcome=inp.decision_outcome,
            root_cause_candidate_id=inp.root_cause_candidate_id,
            policy_id=policy_id,
            policy_version=policy_version,
            taxonomy_version=catalog.taxonomy_version,
            viable_strategies=tuple(viable[:5]),
            rejected_strategies=tuple(rejected[:5]),
            alternatives_considered=tuple(alternatives[:10]),
            selection_groups=groups,
            summary_reason=f"Evaluated shared_symbol_defect_cluster into {len(viable)} viable strategy(ies).",
        )

    @classmethod
    def _generate_cross_engine_strategies(
        cls,
        *,
        inp: StrategyEvaluationInput,
        catalog: StrategyTaxonomyCatalog,
        policy_id: str,
        policy_version: str,
        actor: StrategyActorContext,
    ) -> StrategyExecutionResult:
        viable: List[RemediationStrategyDraft] = []

        if inp.has_config_signal:
            prim_code = "STRAT-CFG-CORRECTION"
        elif inp.has_performance_signal:
            prim_code = "STRAT-PERF-OPTIMIZATION"
        else:
            prim_code = "STRAT-SEC-HARDENING"

        prim_entry = catalog.require(prim_code)
        prim_ctx = cls._build_context(inp, catalog=catalog, entry=prim_entry)
        viable.append(
            cls._build_draft(
                inp=inp,
                entry=prim_entry,
                ctx=prim_ctx,
                eligibility=StrategyEligibilityTier.EVIDENCE_SUPPORTED,
                selection_status=StrategySelectionStatus.RECOMMENDED,
                is_primary=True,
                rank=1,
                suitability=TechnicalSuitabilityTier.HIGH,
                complexity=prim_entry.typical_complexity,
                regression_risk=prim_entry.typical_regression_risk,
                reversibility=prim_entry.reversibility,
                scope=prim_entry.expected_scope,
                confidence_penalty=0.05,
                proposed_approach=(
                    f"Remediate verified upstream origin boundary via {prim_entry.title.lower()} "
                    "across connected engine findings."
                ),
                expected_outcome="Breaks cross-engine failure chain at its originating causal boundary.",
                rationale="Cross-engine evidence chain traces failure propagation back to an actionable boundary.",
                tradeoff="Prioritizes root causal boundary over patching downstream symptoms individually.",
                evaluation_classification="evaluated_recommended",
                assumptions=("Upstream boundary fix cleanly resolves downstream chain findings.",),
                preconditions=prim_entry.preconditions,
                technical_risks=("Verify downstream modules tolerate stricter boundary defaults.",),
                alternatives=(),
                policy_id=policy_id,
                policy_version=policy_version,
                actor=actor,
            )
        )

        # Complementary observability & regression testing along the failure chain
        obs_entry = catalog.require("STRAT-OPS-OBSERVABILITY")
        obs_ctx = cls._build_context(inp, catalog=catalog, entry=obs_entry)
        viable.append(
            cls._build_draft(
                inp=inp,
                entry=obs_entry,
                ctx=obs_ctx,
                eligibility=StrategyEligibilityTier.EVIDENCE_SUPPORTED,
                selection_status=StrategySelectionStatus.CANDIDATE,
                is_primary=False,
                rank=2,
                suitability=TechnicalSuitabilityTier.MODERATE,
                complexity=ImplementationComplexityTier.LOW,
                regression_risk=RegressionRiskTier.LOW,
                reversibility=ReversibilityTier.EASILY_REVERSIBLE,
                scope=StrategyScopeTier.MODULE,
                confidence_penalty=0.0,
                proposed_approach="Instrument structured boundary diagnostics across participating cross-engine modules.",
                expected_outcome="Complementary telemetry confirming failure chain remains closed in runtime execution.",
                rationale="Multi-engine chains benefit from boundary observability alongside primary correction.",
                tradeoff="Additive telemetry overhead with low regression risk.",
                evaluation_classification="evaluated_complementary",
                assumptions=("Telemetry hooks avoid leaking sensitive secrets.",),
                preconditions=obs_entry.preconditions,
                technical_risks=("Ensure error redaction rules apply.",),
                alternatives=(),
                policy_id=policy_id,
                policy_version=policy_version,
                actor=actor,
            )
        )

        groups = tuple(dict.fromkeys(d.selection_group_key for d in viable))
        return StrategyExecutionResult(
            repository_id=inp.repository_id,
            snapshot_id=inp.snapshot_id,
            engineering_decision_id=inp.engineering_decision_id,
            decision_outcome=inp.decision_outcome,
            root_cause_candidate_id=inp.root_cause_candidate_id,
            policy_id=policy_id,
            policy_version=policy_version,
            taxonomy_version=catalog.taxonomy_version,
            viable_strategies=tuple(viable),
            rejected_strategies=(),
            alternatives_considered=(),
            selection_groups=groups,
            summary_reason=f"Evaluated cross_engine_failure_chain into {len(viable)} complementary strategy(ies).",
        )

    # ------------------------------------------------------------------
    # Pure Helper Builders (Context, Validation, Dimensions, Epistemic Confidence)
    # ------------------------------------------------------------------

    @staticmethod
    def _selection_group(decision_id: str, entry: StrategyTaxonomyEntry) -> str:
        return f"selgrp:{decision_id}:{entry.mutually_exclusive_family}"

    @staticmethod
    def _extract_concrete_gaps(inp: StrategyEvaluationInput) -> Tuple[str, ...]:
        raw = list(inp.decision_missing_information) + list(inp.unknown_risk_factors)
        concrete: List[str] = []
        for item in raw:
            norm = (item or "").strip()
            low = norm.lower()
            if not norm:
                continue
            if any(prefix in low for prefix in ACTIONABLE_CONCRETE_GAP_PREFIXES):
                concrete.append(norm)
        return tuple(dict.fromkeys(concrete))

    @classmethod
    def _build_context(
        cls,
        inp: StrategyEvaluationInput,
        *,
        catalog: StrategyTaxonomyCatalog,
        entry: StrategyTaxonomyEntry,
    ) -> StrategyEvaluationContext:
        p7_matches = catalog.get_compatible_phase7_metadata(
            entry.strategy_code,
            finding_rule_ids=inp.finding_rule_ids,
        )
        # Note: if finding_rule_ids wasn't populated, only mark compatible if explicitly matched or generic rule
        compatible_ids = tuple(m["remediation_rule_id"] for m in p7_matches) if inp.finding_rule_ids else ()
        p7 = StrategyPhase7Compatibility(
            has_compatible_rule=bool(compatible_ids),
            compatible_rule_ids=compatible_ids,
            existing_proposal_count=inp.remediation_context.proposals_found,
            existing_proposal_ids=tuple(inp.remediation_context.proposal_ids[:50]),
            applied_proposal_count=inp.remediation_context.applied_count,
            validation_failed_count=inp.remediation_context.validation_failed_count,
            stale_count=inp.remediation_context.stale_count,
        )
        return StrategyEvaluationContext(
            verified_direct_components=inp.verified_direct_components,
            verified_indirect_components=inp.verified_indirect_components,
            inferred_or_unverified_reach_components=inp.inferred_or_unverified_reach_components,
            contextual_components=inp.contextual_components,
            affected_files=inp.affected_files,
            affected_modules=inp.affected_modules,
            affected_symbols=inp.affected_symbols,
            affected_packages=inp.affected_packages,
            dependency_context={
                "has_advisory_fixed_version": inp.has_advisory_fixed_version,
                "advisory_fixed_version_hint": inp.advisory_fixed_version_hint,
                "has_breaking_major_upgrade_signal": inp.has_breaking_major_upgrade_signal,
            },
            architecture_context={
                "has_verified_architecture_cycle": inp.has_verified_architecture_cycle,
                "has_verified_architecture_edges": inp.has_verified_architecture_edges,
            },
            phase7_compatibility=p7,
        )

    @classmethod
    def _build_draft(
        cls,
        *,
        inp: StrategyEvaluationInput,
        entry: StrategyTaxonomyEntry,
        ctx: StrategyEvaluationContext,
        eligibility: StrategyEligibilityTier,
        selection_status: StrategySelectionStatus,
        is_primary: bool,
        rank: int,
        suitability: TechnicalSuitabilityTier,
        complexity: ImplementationComplexityTier,
        regression_risk: RegressionRiskTier,
        reversibility: ReversibilityTier,
        scope: StrategyScopeTier,
        confidence_penalty: float,
        proposed_approach: str,
        expected_outcome: str,
        rationale: str,
        tradeoff: str,
        evaluation_classification: str,
        assumptions: Tuple[str, ...],
        preconditions: Tuple[str, ...],
        technical_risks: Tuple[str, ...],
        alternatives: Tuple[StrategyAlternativeRecord, ...],
        policy_id: str,
        policy_version: str,
        actor: StrategyActorContext,
        rejection_explanation: Optional[str] = None,
    ) -> RemediationStrategyDraft:
        strategy_key = build_strategy_key(
            repository_id=inp.repository_id,
            snapshot_id=inp.snapshot_id,
            engineering_decision_id=inp.engineering_decision_id,
            strategy_code=entry.strategy_code,
            policy_id=policy_id,
            policy_version=policy_version,
        )
        strategy_id = derive_strategy_id(
            repository_id=inp.repository_id,
            snapshot_id=inp.snapshot_id,
            engineering_decision_id=inp.engineering_decision_id,
            strategy_code=entry.strategy_code,
            policy_id=policy_id,
            policy_version=policy_version,
        )

        # Epistemic confidence strictly bounded by source decision & RCA confidence, independent of risk tier
        inferred_count = len(inp.inferred_or_unverified_reach_components)
        extra_pen = confidence_penalty
        if not inp.has_impact_assessment:
            extra_pen += 0.08
        if inferred_count > 0 and len(inp.verified_direct_components) + len(inp.verified_indirect_components) == 0:
            extra_pen += 0.10
        if not inp.has_test_coverage_data and entry.requires_code_modification:
            extra_pen += 0.05

        max_ceiling = min(inp.decision_confidence_score, inp.rca_confidence_score)
        conf_score = round(max(0.05, min(max_ceiling, max_ceiling - extra_pen)), 4)
        if conf_score >= 0.70:
            conf_tier = StrategyConfidenceTier.HIGH
        elif conf_score >= 0.45:
            conf_tier = StrategyConfidenceTier.MODERATE
        else:
            conf_tier = StrategyConfidenceTier.LOW

        uncertainty = list(inp.decision_uncertainty_factors)
        if inferred_count > 0:
            uncertainty.append(
                f"{inferred_count} reachability component(s) are inferred/unverified and excluded from verified impact."
            )
        if not inp.has_test_coverage_data and entry.requires_code_modification:
            uncertainty.append("Snapshot test coverage status is unavailable; regression risk requires validation.")

        val_reqs = tuple(
            StrategyValidationRequirement(
                requirement_id=f"VAL-{entry.strategy_code}-{idx + 1}",
                check_category=_VALIDATION_CHECK_TITLES.get(g, (g, g, g))[0],
                title=_VALIDATION_CHECK_TITLES.get(g, (g, g, f"Run {g} verification"))[1],
                description=_VALIDATION_CHECK_TITLES.get(g, (g, g, f"Run {g} verification before finalizing."))[2],
                mandatory=True,
                validation_completed=False,
            )
            for idx, g in enumerate(entry.expected_validation_gates)
        )

        dimensions = (
            StrategyEvaluationDimension(
                dimension_name="technical_suitability",
                tier=suitability.value,
                summary=rationale,
                factors=(
                    f"root_cause_type={inp.candidate_type}",
                    f"verification_status={inp.verification_status}",
                    f"phase7_compatible_rules={len(ctx.phase7_compatibility.compatible_rule_ids)}",
                ),
                limitations=tuple(inp.decision_missing_information[:5]),
            ),
            StrategyEvaluationDimension(
                dimension_name="engineering_impact",
                tier=scope.value,
                summary=(
                    f"Verified direct={len(inp.verified_direct_components)}, "
                    f"verified indirect={len(inp.verified_indirect_components)}, "
                    f"inferred/unverified={inferred_count}, contextual={len(inp.contextual_components)}."
                ),
                factors=(
                    f"affected_files={len(inp.affected_files)}",
                    f"affected_modules={len(inp.affected_modules)}",
                    f"affected_packages={len(inp.affected_packages)}",
                ),
                limitations=(
                    ("Inferred reachability is tracked separately and never treated as verified proof.",)
                    if inferred_count > 0
                    else ()
                ),
            ),
            StrategyEvaluationDimension(
                dimension_name="implementation_characteristics",
                tier=complexity.value,
                summary=f"Scope '{scope.value}' with '{complexity.value}' complexity.",
                factors=preconditions[:5],
                limitations=tuple(entry.architectural_constraints[:3]),
            ),
            StrategyEvaluationDimension(
                dimension_name="risk_and_reversibility",
                tier=regression_risk.value,
                summary=f"Regression risk '{regression_risk.value}', reversibility '{reversibility.value}'.",
                factors=technical_risks[:5],
                limitations=tuple(uncertainty[:5]),
            ),
            StrategyEvaluationDimension(
                dimension_name="validation_requirements",
                tier=f"{len(val_reqs)}_gates",
                summary=f"{len(val_reqs)} mandatory validation gate(s) required; none marked executed yet.",
                factors=tuple(v.requirement_id for v in val_reqs),
                limitations=("Validation checks are planning requirements and not completed executions.",),
            ),
        )

        explanation = StrategyEvaluationExplanation(
            primary_rationale=rationale,
            root_cause_alignment=(
                f"Evaluated for '{inp.candidate_title}' ({inp.candidate_type}, "
                f"verification={inp.verification_status}, risk_tier={inp.risk_tier or 'unassessed'})."
            ),
            tradeoff_summary=tradeoff,
            uncertainty_notes=tuple(dict.fromkeys(uncertainty)),
            evaluation_classification=evaluation_classification,
        )

        return RemediationStrategyDraft(
            id=strategy_id,
            strategy_key=strategy_key,
            repository_id=inp.repository_id,
            snapshot_id=inp.snapshot_id,
            engineering_decision_id=inp.engineering_decision_id,
            root_cause_candidate_id=inp.root_cause_candidate_id,
            impact_analysis_id=inp.impact_analysis_id,
            risk_assessment_id=inp.risk_assessment_id,
            intelligence_run_id=inp.intelligence_run_id,
            strategy_code=entry.strategy_code,
            strategy_category=entry.category,
            eligibility_tier=eligibility,
            status=StrategyStatus.ACTIVE,
            selection_status=selection_status,
            selection_group_key=cls._selection_group(inp.engineering_decision_id, entry),
            is_primary_recommendation=is_primary,
            recommendation_rank=rank,
            requires_code_modification=entry.requires_code_modification,
            scope_tier=scope,
            suitability_tier=suitability,
            complexity_tier=complexity,
            regression_risk_tier=regression_risk,
            reversibility_tier=reversibility,
            confidence_score=conf_score,
            confidence_tier=conf_tier,
            title=entry.title,
            technical_description=entry.technical_description,
            proposed_approach=proposed_approach,
            expected_outcome=expected_outcome,
            evaluation_dimensions=dimensions,
            evaluation_explanation=explanation,
            evaluation_context=ctx,
            supporting_evidence_ids=tuple(sorted(set(inp.supporting_evidence_ids))),
            contradicting_evidence_ids=tuple(sorted(set(inp.contradicting_evidence_ids))),
            assumptions=assumptions,
            preconditions=preconditions,
            technical_risks=technical_risks,
            uncertainty_factors=tuple(dict.fromkeys(uncertainty)),
            missing_information=inp.decision_missing_information,
            validation_requirements=val_reqs,
            alternative_strategies=alternatives,
            rejection_explanation=rejection_explanation,
            policy_id=policy_id,
            policy_version=policy_version,
            taxonomy_version=entry.taxonomy_version,
            actor_id=actor.actor_id,
            actor_type=actor.actor_type,
        )
