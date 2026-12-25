"""Comprehensive Pure-Domain Tests for Phase 5.5.2a Remediation Strategy Engine."""

import builtins
from pathlib import Path
import uuid

import pytest
from pydantic import ValidationError

from backend.app.services.intelligence import (
    DEFAULT_STRATEGY_POLICY_ID,
    DEFAULT_STRATEGY_POLICY_VERSION,
    DEFAULT_STRATEGY_TAXONOMY_CATALOG,
    DEFAULT_STRATEGY_TAXONOMY_VERSION,
    DecisionOutcome,
    ExistingRemediationContext,
    ImplementationComplexityTier,
    RegressionRiskTier,
    RemediationStrategyDraft,
    ReversibilityTier,
    RootCauseCandidateType,
    StrategyActorContext,
    StrategyAlternativeRecord,
    StrategyCategory,
    StrategyConfidenceTier,
    StrategyEligibilityTier,
    StrategyEvaluationInput,
    StrategyEvaluator,
    StrategyPhase7Compatibility,
    StrategyScopeTier,
    StrategySelectionStatus,
    StrategyStatus,
    StrategyTaxonomyCatalog,
    StrategyTaxonomyEntry,
    StrategyValidationRequirement,
    TechnicalSuitabilityTier,
    VerificationStatus,
    build_strategy_key,
    derive_strategy_id,
)
from backend.app.services.remediation.applier import SafePatchApplier
from backend.app.services.remediation.rules.registry import default_remediation_registry
from backend.app.services.remediation.service import RemediationService
from backend.app.services.remediation.validator import PatchValidator


def _mk_input(**overrides) -> StrategyEvaluationInput:
    defaults = dict(
        repository_id="repo-1",
        snapshot_id="snap-1",
        intelligence_run_id="run-1",
        engineering_decision_id="dec-1",
        decision_outcome=DecisionOutcome.ACTION_REQUIRED.value,
        decision_confidence_score=0.88,
        decision_confidence_tier="high",
        decision_missing_information=(),
        decision_uncertainty_factors=(),
        root_cause_candidate_id="cand-1",
        candidate_type=RootCauseCandidateType.DEPENDENCY_ORIGIN.value,
        candidate_title="Critical urllib3 advisory",
        verification_status=VerificationStatus.INDEPENDENTLY_VERIFIED.value,
        rca_confidence_score=0.90,
        competing_hypotheses_count=1,
        has_strong_or_plausible_alternative=False,
        supporting_evidence_ids=("ev-1", "ev-2"),
        contradicting_evidence_ids=(),
        provenance_verified_count=2,
        provenance_total_count=2,
        risk_assessment_id="risk-1",
        risk_tier="critical",
        risk_magnitude_score=0.86,
        risk_confidence_score=0.85,
        source_max_severity="critical",
        unknown_risk_factors=(),
        has_impact_assessment=True,
        impact_analysis_id="imp-1",
        verified_direct_components=("requirements.txt",),
        verified_indirect_components=("src/client.py",),
        inferred_or_unverified_reach_components=(),
        contextual_components=(),
        affected_files=("requirements.txt", "src/client.py"),
        affected_modules=("src/client.py",),
        affected_symbols=(),
        affected_packages=("urllib3",),
        finding_rule_ids=("DEP_VULN",),
        has_advisory_fixed_version=True,
        advisory_fixed_version_hint=">=1.26.18",
        has_breaking_major_upgrade_signal=False,
        has_verified_architecture_cycle=False,
        has_verified_architecture_edges=False,
        has_multi_site_defect_cluster=False,
        has_config_signal=False,
        has_performance_signal=False,
        has_test_coverage_data=True,
        remediation_context=ExistingRemediationContext(),
    )
    defaults.update(overrides)
    return StrategyEvaluationInput(**defaults)


# ======================================================================
# 1. Identity Tests
# ======================================================================


def test_strategy_identity_determinism_normalization_and_isolation():
    base = dict(
        repository_id="repo-A",
        snapshot_id="snap-1",
        engineering_decision_id="dec-1",
        strategy_code="STRAT-DEP-TARGETED-UPGRADE",
        policy_id=DEFAULT_STRATEGY_POLICY_ID,
        policy_version=DEFAULT_STRATEGY_POLICY_VERSION,
    )
    k1 = build_strategy_key(**base)
    id1 = derive_strategy_id(**base)
    assert len(k1) == 64
    assert uuid.UUID(id1).version == 5

    # Explicit normalization: whitespace & case normalization on code/policy_id
    normalized = build_strategy_key(
        repository_id="  repo-A ",
        snapshot_id=" snap-1 ",
        engineering_decision_id=" dec-1 ",
        strategy_code="  strat-dep-targeted-upgrade ",
        policy_id="STRATEGY_POLICY",
        policy_version=" 1.0.0 ",
    )
    assert normalized == k1
    assert derive_strategy_id(
        repository_id="  repo-A ",
        snapshot_id=" snap-1 ",
        engineering_decision_id=" dec-1 ",
        strategy_code="strat-dep-targeted-upgrade",
        policy_id="STRATEGY_POLICY",
        policy_version="1.0.0",
    ) == id1

    # Strict isolation across every semantic axis
    assert build_strategy_key(**{**base, "repository_id": "repo-B"}) != k1
    assert build_strategy_key(**{**base, "snapshot_id": "snap-2"}) != k1
    assert build_strategy_key(**{**base, "engineering_decision_id": "dec-2"}) != k1
    assert build_strategy_key(**{**base, "strategy_code": "STRAT-DEP-REPLACEMENT"}) != k1
    assert build_strategy_key(**{**base, "policy_version": "2.0.0"}) != k1
    assert derive_strategy_id(**{**base, "policy_version": "2.0.0"}) != id1

    with pytest.raises(ValueError):
        build_strategy_key(**{**base, "strategy_code": "   "})


def test_strategy_identity_unaffected_by_explanations_ranks_or_metadata():
    res1 = StrategyEvaluator.evaluate(
        _mk_input(decision_uncertainty_factors=("uncertainty alpha",))
    )
    res2 = StrategyEvaluator.evaluate(
        _mk_input(decision_uncertainty_factors=("completely different prose",))
    )
    assert res1.viable_strategies[0].strategy_key == res2.viable_strategies[0].strategy_key
    assert res1.viable_strategies[0].id == res2.viable_strategies[0].id


# ======================================================================
# 2. Contract Validation & Serialization Tests
# ======================================================================


def test_strategy_contracts_enums_bounds_and_immutability():
    cat_values = {c.value for c in StrategyCategory}
    assert "extensible" not in cat_values
    assert len(cat_values) == 13
    assert StrategyEligibilityTier.EVIDENCE_SUPPORTED.value == "evidence_supported"
    assert StrategySelectionStatus.RECOMMENDED.value == "recommended"
    assert StrategyStatus.SUPERSEDED.value == "superseded"
    assert TechnicalSuitabilityTier.UNSUITABLE.value == "unsuitable"
    assert ImplementationComplexityTier.VERY_HIGH.value == "very_high"
    assert RegressionRiskTier.MODERATE.value == "moderate"
    assert ReversibilityTier.HARD_TO_REVERSE.value == "hard_to_reverse"
    assert StrategyConfidenceTier.HIGH.value == "high"
    assert StrategyScopeTier.SUBSYSTEM.value == "subsystem"

    # Actor defaults cleanly & is immutable
    actor = StrategyActorContext.system_default()
    assert actor.actor_id == "system:strategy_engine"
    with pytest.raises(ValidationError):
        actor.actor_id = "spoofed"  # type: ignore[misc]

    # Confidence bounds & literal safety locks
    with pytest.raises(ValidationError):
        _mk_input(decision_confidence_score=1.2)
    with pytest.raises(ValidationError):
        StrategyPhase7Compatibility(execution_authorized=True)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        StrategyValidationRequirement(
            requirement_id="VAL-1",
            check_category="unit_test",
            title="Unit test",
            description="Must run unit tests",
            validation_completed=True,  # type: ignore[arg-type]
        )

    res = StrategyEvaluator.evaluate(_mk_input())
    draft = res.viable_strategies[0]
    with pytest.raises(ValidationError):
        draft.title = "Mutated"  # type: ignore[misc]
    dumped = draft.model_dump(mode="json")
    assert dumped["execution_authorized"] is False
    assert dumped["evaluation_context"]["phase7_compatibility"]["execution_authorized"] is False
    assert dumped["evaluation_context"]["phase7_compatibility"]["requires_human_approval"] is True


# ======================================================================
# 3. Taxonomy Catalog Tests
# ======================================================================


def test_taxonomy_catalog_uniqueness_lookup_immutability_and_phase7_metadata():
    entries = DEFAULT_STRATEGY_TAXONOMY_CATALOG.list_entries()
    assert isinstance(entries, tuple)
    assert len(entries) >= 20
    assert DEFAULT_STRATEGY_TAXONOMY_CATALOG.taxonomy_version == DEFAULT_STRATEGY_TAXONOMY_VERSION

    codes = [e.strategy_code for e in entries]
    assert len(codes) == len(set(codes))

    dep_entries = DEFAULT_STRATEGY_TAXONOMY_CATALOG.by_category(
        StrategyCategory.DEPENDENCY_UPGRADE_OR_REPLACEMENT
    )
    assert len(dep_entries) == 4
    assert isinstance(dep_entries, tuple)

    assert DEFAULT_STRATEGY_TAXONOMY_CATALOG.get("NOT-A-REAL-CODE") is None
    with pytest.raises(KeyError):
        DEFAULT_STRATEGY_TAXONOMY_CATALOG.require("NOT-A-REAL-CODE")

    # Phase 7 metadata lookup works strictly read-only without file/patch ops
    p7_meta = DEFAULT_STRATEGY_TAXONOMY_CATALOG.get_compatible_phase7_metadata(
        "STRAT-DEF-LOCALIZED-FIX", finding_rule_ids=("PYSEC001",)
    )
    assert len(p7_meta) == 1
    assert p7_meta[0]["remediation_rule_id"] == "FIX-PYSEC001-LITERAL-EVAL"
    assert p7_meta[0]["execution_authorized"] is False

    # Duplicate codes rejected at catalog construction
    e1 = entries[0]
    with pytest.raises(ValueError):
        StrategyTaxonomyCatalog([e1, e1])

    # Version mismatch rejected
    bad_entry = StrategyTaxonomyEntry(**{**e1.model_dump(), "taxonomy_version": "9.9.9"})
    with pytest.raises(ValueError):
        StrategyTaxonomyCatalog([bad_entry])


# ======================================================================
# 4. Evaluator Outcome Policy & Root-Cause Generation Tests
# ======================================================================


def test_evaluator_decision_outcome_eligibility_rules():
    # no_action -> zero strategies
    res_no = StrategyEvaluator.evaluate(
        _mk_input(decision_outcome=DecisionOutcome.NO_ACTION.value)
    )
    assert res_no.viable_strategies == ()
    assert res_no.rejected_strategies == ()

    # monitor with APPLIED Phase 7 remediation -> 1 non-invasive monitoring posture
    res_mon = StrategyEvaluator.evaluate(
        _mk_input(
            decision_outcome=DecisionOutcome.MONITOR.value,
            remediation_context=ExistingRemediationContext(proposals_found=1, applied_count=1, proposal_ids=["p1"]),
        )
    )
    assert len(res_mon.viable_strategies) == 1
    assert res_mon.viable_strategies[0].strategy_category == StrategyCategory.MONITORING_POSTURE
    assert res_mon.viable_strategies[0].requires_code_modification is False

    # monitor without applied proposals or monitored entities -> zero strategies
    res_mon_empty = StrategyEvaluator.evaluate(
        _mk_input(
            decision_outcome=DecisionOutcome.MONITOR.value,
            verified_direct_components=(),
            verified_indirect_components=(),
            affected_modules=(),
            affected_packages=(),
        )
    )
    assert res_mon_empty.viable_strategies == ()

    # insufficient_evidence with concrete gap -> bounded 1 collection strategy, zero code modification
    res_ins_concrete = StrategyEvaluator.evaluate(
        _mk_input(
            decision_outcome=DecisionOutcome.INSUFFICIENT_EVIDENCE.value,
            decision_missing_information=("Lockfile manifest dependency versions missing.",),
        )
    )
    assert len(res_ins_concrete.viable_strategies) == 1
    assert res_ins_concrete.viable_strategies[0].eligibility_tier == StrategyEligibilityTier.INVESTIGATION_FIRST
    assert res_ins_concrete.viable_strategies[0].requires_code_modification is False

    # insufficient_evidence with vague gap -> zero strategies
    res_ins_vague = StrategyEvaluator.evaluate(
        _mk_input(
            decision_outcome=DecisionOutcome.INSUFFICIENT_EVIDENCE.value,
            decision_missing_information=("General uncertainty.",),
        )
    )
    assert res_ins_vague.viable_strategies == ()

    # investigation_required with contradiction & Phase 7 rule -> investigation-first + explicit rejected patch strategy
    res_inv = StrategyEvaluator.evaluate(
        _mk_input(
            decision_outcome=DecisionOutcome.INVESTIGATION_REQUIRED.value,
            candidate_type=RootCauseCandidateType.SHARED_SYMBOL_DEFECT_CLUSTER.value,
            verification_status=VerificationStatus.CONTRADICTED.value,
            contradicting_evidence_ids=("ev-contra-1",),
            finding_rule_ids=("PYSEC001",),
            has_impact_assessment=False,
        )
    )
    assert all(
        s.eligibility_tier == StrategyEligibilityTier.INVESTIGATION_FIRST
        for s in res_inv.viable_strategies
    )
    assert res_inv.viable_strategies[0].strategy_code == "STRAT-INV-CONTRADICTION-AUDIT"
    assert len(res_inv.rejected_strategies) == 1
    assert res_inv.rejected_strategies[0].strategy_code == "STRAT-DEF-LOCALIZED-FIX"
    assert res_inv.rejected_strategies[0].eligibility_tier == StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED


def test_evaluator_dependency_scenarios_alternatives_and_grouping():
    # Case 1: Compatible upgrade + mutually exclusive replacement + complementary regression test
    res_compat = StrategyEvaluator.evaluate(
        _mk_input(
            candidate_type=RootCauseCandidateType.DEPENDENCY_ORIGIN.value,
            has_advisory_fixed_version=True,
            has_breaking_major_upgrade_signal=False,
            risk_tier="high",
            verified_indirect_components=("src/a.py", "src/b.py"),
        )
    )
    codes = [s.strategy_code for s in res_compat.viable_strategies]
    assert "STRAT-DEP-TARGETED-UPGRADE" in codes
    assert "STRAT-DEP-REPLACEMENT" in codes
    assert "STRAT-MIT-TEMP-CONTAINMENT" in codes
    assert "STRAT-TEST-REGRESSION-EXPANSION" in codes

    by_code = {s.strategy_code: s for s in res_compat.viable_strategies}
    # Mutually exclusive dependency options share a selection group; complementary do not
    assert by_code["STRAT-DEP-TARGETED-UPGRADE"].selection_group_key == by_code["STRAT-DEP-REPLACEMENT"].selection_group_key
    assert by_code["STRAT-MIT-TEMP-CONTAINMENT"].selection_group_key != by_code["STRAT-DEP-TARGETED-UPGRADE"].selection_group_key
    assert by_code["STRAT-TEST-REGRESSION-EXPANSION"].selection_group_key != by_code["STRAT-DEP-TARGETED-UPGRADE"].selection_group_key
    assert by_code["STRAT-DEP-TARGETED-UPGRADE"].evaluation_context.phase7_compatibility.compatible_rule_ids == (
        "FIX-DEP-UPGRADE-VERSION",
    )

    # Case 2: Breaking major upgrade rejects targeted upgrade cleanly and ties migration/replacement when coverage missing
    res_major = StrategyEvaluator.evaluate(
        _mk_input(
            candidate_type=RootCauseCandidateType.DEPENDENCY_ORIGIN.value,
            has_advisory_fixed_version=False,
            has_breaking_major_upgrade_signal=True,
            has_test_coverage_data=False,
        )
    )
    assert any(r.strategy_code == "STRAT-DEP-TARGETED-UPGRADE" for r in res_major.rejected_strategies)
    maj_by_code = {s.strategy_code: s for s in res_major.viable_strategies}
    assert maj_by_code["STRAT-DEP-MAJOR-MIGRATION"].recommendation_rank == maj_by_code["STRAT-DEP-REPLACEMENT"].recommendation_rank == 1

    # Case 3: Missing fixed version never invents version -> rejects targeted upgrade, emits plausible_unverified transitive
    res_unknown_ver = StrategyEvaluator.evaluate(
        _mk_input(
            candidate_type=RootCauseCandidateType.DEPENDENCY_ORIGIN.value,
            has_advisory_fixed_version=False,
            advisory_fixed_version_hint=None,
            has_breaking_major_upgrade_signal=False,
        )
    )
    assert any(r.strategy_code == "STRAT-DEP-TARGETED-UPGRADE" for r in res_unknown_ver.rejected_strategies)
    assert res_unknown_ver.viable_strategies[0].strategy_code == "STRAT-DEP-TRANSITIVE-CONSTRAINT"
    assert res_unknown_ver.viable_strategies[0].eligibility_tier == StrategyEligibilityTier.PLAUSIBLE_UNVERIFIED


def test_evaluator_architecture_symbol_cross_engine_and_guardrails():
    # Architecture contextual-only -> refuses broad refactoring!
    res_arch_ctx = StrategyEvaluator.evaluate(
        _mk_input(
            candidate_type=RootCauseCandidateType.ARCHITECTURAL_DEPENDENCY.value,
            has_verified_architecture_cycle=False,
            has_verified_architecture_edges=False,
            verified_direct_components=(),
            verified_indirect_components=(),
            contextual_components=("src/maybe.py",),
            finding_rule_ids=("ARCH-1",),
        )
    )
    assert res_arch_ctx.rejected_strategies[0].strategy_code == "STRAT-ARCH-CYCLE-ELIMINATION"
    assert res_arch_ctx.viable_strategies[0].strategy_code == "STRAT-INV-COLLECT-EVIDENCE"
    assert res_arch_ctx.viable_strategies[0].evaluation_context.verified_direct_components == ()
    assert res_arch_ctx.viable_strategies[0].evaluation_context.contextual_components == ("src/maybe.py",)

    # Architecture verified cycle with missing coverage -> equal ranks for inversion vs contract extraction
    res_arch_cyc = StrategyEvaluator.evaluate(
        _mk_input(
            candidate_type=RootCauseCandidateType.ARCHITECTURAL_DEPENDENCY.value,
            has_verified_architecture_cycle=True,
            has_test_coverage_data=False,
            verified_direct_components=("src/a.py", "src/b.py"),
            inferred_or_unverified_reach_components=("src/speculative.py",),
        )
    )
    arch_by_code = {s.strategy_code: s for s in res_arch_cyc.viable_strategies}
    assert arch_by_code["STRAT-ARCH-INTERFACE-INVERSION"].recommendation_rank == 1
    assert arch_by_code["STRAT-ARCH-CONTRACT-EXTRACTION"].recommendation_rank == 1
    assert arch_by_code["STRAT-ARCH-INTERFACE-INVERSION"].evaluation_context.inferred_or_unverified_reach_components == (
        "src/speculative.py",
    )
    assert "src/speculative.py" not in arch_by_code["STRAT-ARCH-INTERFACE-INVERSION"].evaluation_context.verified_direct_components

    # CRITICAL single-line symbol defect with Phase 7 rule -> localized fix (NEVER broad arch refactor from severity alone!)
    res_sym = StrategyEvaluator.evaluate(
        _mk_input(
            candidate_type=RootCauseCandidateType.SHARED_SYMBOL_DEFECT_CLUSTER.value,
            risk_tier="critical",
            finding_rule_ids=("PYSEC001",),
            has_multi_site_defect_cluster=False,
        )
    )
    assert res_sym.viable_strategies[0].strategy_code == "STRAT-DEF-LOCALIZED-FIX"
    assert res_sym.viable_strategies[0].strategy_category == StrategyCategory.DIRECT_DEFECT_CORRECTION
    assert res_sym.viable_strategies[0].evaluation_context.phase7_compatibility.compatible_rule_ids == (
        "FIX-PYSEC001-LITERAL-EVAL",
    )

    # Prior Phase 7 validation failure rejects localized rule automatically
    res_sym_fail = StrategyEvaluator.evaluate(
        _mk_input(
            candidate_type=RootCauseCandidateType.SHARED_SYMBOL_DEFECT_CLUSTER.value,
            finding_rule_ids=("PYSEC001",),
            remediation_context=ExistingRemediationContext(proposals_found=1, validation_failed_count=1, proposal_ids=["p-fail"]),
        )
    )
    assert any(r.strategy_code == "STRAT-DEF-LOCALIZED-FIX" for r in res_sym_fail.rejected_strategies)
    assert res_sym_fail.viable_strategies[0].strategy_code == "STRAT-SEC-HARDENING"

    # Cross-engine failure chain
    res_cross = StrategyEvaluator.evaluate(
        _mk_input(
            candidate_type=RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN.value,
            has_config_signal=True,
        )
    )
    assert res_cross.viable_strategies[0].strategy_code == "STRAT-CFG-CORRECTION"
    assert res_cross.viable_strategies[1].strategy_code == "STRAT-OPS-OBSERVABILITY"

    # Unsupported root cause type -> 0 strategies + explicit taxonomy gap
    res_unsupported = StrategyEvaluator.evaluate(
        _mk_input(candidate_type="completely_unknown_rca_type")
    )
    assert res_unsupported.viable_strategies == ()
    assert len(res_unsupported.unsupported_taxonomy_gaps) == 1

    # Repeated deterministic evaluations produce byte-identical outputs
    assert StrategyEvaluator.evaluate(_mk_input()) == StrategyEvaluator.evaluate(_mk_input())


# ======================================================================
# 5. Phase 7 & Infrastructure Safety Boundary Tests
# ======================================================================


def test_evaluator_never_touches_filesystem_database_or_phase7_execution(monkeypatch):
    def _forbidden(*args, **kwargs):
        raise AssertionError("Forbidden I/O or Phase 7 execution method invoked during StrategyEvaluator.evaluate!")

    monkeypatch.setattr(builtins, "open", _forbidden)
    monkeypatch.setattr(Path, "read_text", _forbidden)
    monkeypatch.setattr(PatchValidator, "validate", _forbidden)
    monkeypatch.setattr(SafePatchApplier, "apply_patch", _forbidden)
    monkeypatch.setattr(RemediationService, "create_proposal", _forbidden)
    monkeypatch.setattr(RemediationService, "approve_proposal", _forbidden)
    monkeypatch.setattr(RemediationService, "apply_proposal", _forbidden)
    monkeypatch.setattr(default_remediation_registry, "assess_finding", _forbidden)

    for ctype in (
        RootCauseCandidateType.DEPENDENCY_ORIGIN.value,
        RootCauseCandidateType.ARCHITECTURAL_DEPENDENCY.value,
        RootCauseCandidateType.SHARED_SYMBOL_DEFECT_CLUSTER.value,
        RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN.value,
    ):
        res = StrategyEvaluator.evaluate(_mk_input(candidate_type=ctype, finding_rule_ids=("PYSEC001", "DEP_VULN")))
        for draft in res.viable_strategies + res.rejected_strategies:
            assert draft.execution_authorized is False
            assert draft.evaluation_context.phase7_compatibility.execution_authorized is False
            assert all(req.validation_completed is False for req in draft.validation_requirements)
