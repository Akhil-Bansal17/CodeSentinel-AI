"""Versioned, immutable Strategy Taxonomy Catalog for Phase 5.5.2a."""

from types import MappingProxyType
from typing import Any, Dict, Iterable, List, Optional, Tuple

from backend.app.services.intelligence.decision_contracts import DecisionOutcome
from backend.app.services.intelligence.rca_contracts import RootCauseCandidateType
from backend.app.services.intelligence.strategy_contracts import (
    DEFAULT_STRATEGY_TAXONOMY_VERSION,
    ImplementationComplexityTier,
    RegressionRiskTier,
    ReversibilityTier,
    StrategyCategory,
    StrategyScopeTier,
    StrategyTaxonomyEntry,
)
from backend.app.services.remediation.rules.registry import default_remediation_registry

_ACTION_REQ = (DecisionOutcome.ACTION_REQUIRED.value,)
_INVESTIGATION_REQ = (DecisionOutcome.INVESTIGATION_REQUIRED.value,)
_MONITOR_OUTCOME = (DecisionOutcome.MONITOR.value,)
_INSUFFICIENT_OUTCOME = (DecisionOutcome.INSUFFICIENT_EVIDENCE.value,)


def _build_default_entries() -> Tuple[StrategyTaxonomyEntry, ...]:
    """Build conservative, evidence-gated initial taxonomy catalog v1.0.0."""
    v = DEFAULT_STRATEGY_TAXONOMY_VERSION
    return (
        # ------------------------------------------------------------------
        # 1. Dependency Strategies
        # ------------------------------------------------------------------
        StrategyTaxonomyEntry(
            strategy_code="STRAT-DEP-TARGETED-UPGRADE",
            category=StrategyCategory.DEPENDENCY_UPGRADE_OR_REPLACEMENT,
            title="Targeted Compatible Dependency Upgrade",
            technical_description=(
                "Upgrade the vulnerable dependency within compatible minor/patch version bounds "
                "using authoritative advisory remediation constraints without altering public call contracts."
            ),
            preconditions=(
                "Authoritative advisory identifies a compatible non-breaking fixed version.",
                "Dependency manifest location and exact package coordinate are verified in snapshot.",
                "Transitive resolver constraints permit the target version.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.DEPENDENCY_ORIGIN.value,
                RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN.value,
            ),
            applicable_decision_outcomes=_ACTION_REQ,
            required_evidence=(
                "Verified dependency vulnerability advisory record",
                "Verified manifest file coordinate",
            ),
            architectural_constraints=(
                "Requires API backward compatibility across verified importing modules.",
            ),
            expected_validation_gates=(
                "dependency_security_rescan",
                "unit_test",
                "regression_test",
            ),
            expected_scope=StrategyScopeTier.MODULE,
            typical_complexity=ImplementationComplexityTier.LOW,
            typical_regression_risk=RegressionRiskTier.LOW,
            reversibility=ReversibilityTier.EASILY_REVERSIBLE,
            requires_code_modification=True,
            compatible_phase7_rule_ids=("FIX-DEP-UPGRADE-VERSION",),
            mutually_exclusive_family="dependency_resolution",
            taxonomy_version=v,
        ),
        StrategyTaxonomyEntry(
            strategy_code="STRAT-DEP-MAJOR-MIGRATION",
            category=StrategyCategory.DEPENDENCY_UPGRADE_OR_REPLACEMENT,
            title="Major Dependency Version Migration",
            technical_description=(
                "Migrate a vulnerable package across a breaking major version boundary and adapt "
                "verified internal caller call-sites to the upgraded API surface."
            ),
            preconditions=(
                "Advisory remediation requires a breaking major version jump or compatible patches are unavailable.",
                "Verified downstream callers within the repository are inventoried.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.DEPENDENCY_ORIGIN.value,
            ),
            applicable_decision_outcomes=_ACTION_REQ,
            required_evidence=(
                "Verified dependency vulnerability record",
                "Verified internal import or call-site footprint",
            ),
            architectural_constraints=(
                "Callers across affected modules must be updated atomically with the manifest bump.",
            ),
            expected_validation_gates=(
                "dependency_security_rescan",
                "unit_test",
                "integration_test",
                "regression_test",
            ),
            expected_scope=StrategyScopeTier.SUBSYSTEM,
            typical_complexity=ImplementationComplexityTier.HIGH,
            typical_regression_risk=RegressionRiskTier.HIGH,
            reversibility=ReversibilityTier.MODERATELY_REVERSIBLE,
            requires_code_modification=True,
            compatible_phase7_rule_ids=(),
            mutually_exclusive_family="dependency_resolution",
            taxonomy_version=v,
        ),
        StrategyTaxonomyEntry(
            strategy_code="STRAT-DEP-REPLACEMENT",
            category=StrategyCategory.DEPENDENCY_UPGRADE_OR_REPLACEMENT,
            title="Alternative Maintained Dependency Replacement",
            technical_description=(
                "Replace an unmaintained or structurally compromised third-party package behind a thin "
                "internal adapter interface with a maintained equivalent."
            ),
            preconditions=(
                "Existing package lacks a viable patched release or exhibits recurring systemic advisories.",
                "Internal usage can be isolated behind an adapter boundary.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.DEPENDENCY_ORIGIN.value,
            ),
            applicable_decision_outcomes=_ACTION_REQ,
            required_evidence=(
                "Verified dependency vulnerability and repository import surface",
            ),
            architectural_constraints=(
                "Avoid direct leak of replacement library types across subsystem boundaries.",
            ),
            expected_validation_gates=(
                "dependency_security_rescan",
                "static_analysis",
                "integration_test",
                "regression_test",
            ),
            expected_scope=StrategyScopeTier.SUBSYSTEM,
            typical_complexity=ImplementationComplexityTier.VERY_HIGH,
            typical_regression_risk=RegressionRiskTier.HIGH,
            reversibility=ReversibilityTier.HARD_TO_REVERSE,
            requires_code_modification=True,
            compatible_phase7_rule_ids=(),
            mutually_exclusive_family="dependency_resolution",
            taxonomy_version=v,
        ),
        StrategyTaxonomyEntry(
            strategy_code="STRAT-DEP-TRANSITIVE-CONSTRAINT",
            category=StrategyCategory.DEPENDENCY_UPGRADE_OR_REPLACEMENT,
            title="Transitive Dependency Constraint Pinning",
            technical_description=(
                "Constrain or override transitive dependency resolution bounds in lockfiles or "
                "manifest overrides while preserving top-level direct package compatibility."
            ),
            preconditions=(
                "Package vulnerability stems from lockfile/transitive resolution or missing direct upgrade guidance.",
                "Resolver dry-run confirms parent package satisfies tightened constraint.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.DEPENDENCY_ORIGIN.value,
            ),
            applicable_decision_outcomes=_ACTION_REQ,
            required_evidence=(
                "Verified dependency vulnerability record",
            ),
            architectural_constraints=(
                "Requires lockfile regeneration and compatibility check against direct dependents.",
            ),
            expected_validation_gates=(
                "dependency_security_rescan",
                "integration_test",
                "regression_test",
            ),
            expected_scope=StrategyScopeTier.FILE,
            typical_complexity=ImplementationComplexityTier.MODERATE,
            typical_regression_risk=RegressionRiskTier.MODERATE,
            reversibility=ReversibilityTier.EASILY_REVERSIBLE,
            requires_code_modification=True,
            compatible_phase7_rule_ids=(),
            mutually_exclusive_family="dependency_resolution",
            taxonomy_version=v,
        ),
        # ------------------------------------------------------------------
        # 2. Architectural Strategies
        # ------------------------------------------------------------------
        StrategyTaxonomyEntry(
            strategy_code="STRAT-ARCH-INTERFACE-INVERSION",
            category=StrategyCategory.ARCHITECTURAL_CORRECTION,
            title="Dependency Inversion via Explicit Protocol / Interface",
            technical_description=(
                "Invert a verified illegal or cyclic cross-layer dependency by introducing an abstract "
                "interface owned by the higher-level consumer and implemented by the provider layer."
            ),
            preconditions=(
                "Verified module dependency edges demonstrate directional boundary violation.",
                "Consumer relies only on an extractable subset of provider operations.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.ARCHITECTURAL_DEPENDENCY.value,
                RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN.value,
            ),
            applicable_decision_outcomes=_ACTION_REQ,
            required_evidence=(
                "Verified architecture violation or module dependency edge",
            ),
            architectural_constraints=(
                "Domain/consumer package must not import concrete infrastructure implementation.",
            ),
            expected_validation_gates=(
                "static_analysis",
                "unit_test",
                "integration_test",
            ),
            expected_scope=StrategyScopeTier.SUBSYSTEM,
            typical_complexity=ImplementationComplexityTier.MODERATE,
            typical_regression_risk=RegressionRiskTier.MODERATE,
            reversibility=ReversibilityTier.MODERATELY_REVERSIBLE,
            requires_code_modification=True,
            compatible_phase7_rule_ids=(),
            mutually_exclusive_family="architecture_restructure",
            taxonomy_version=v,
        ),
        StrategyTaxonomyEntry(
            strategy_code="STRAT-ARCH-CONTRACT-EXTRACTION",
            category=StrategyCategory.ARCHITECTURAL_CORRECTION,
            title="Shared Contract & Data Model Extraction",
            technical_description=(
                "Extract shared DTOs, types, or pure domain helpers referenced bidirectionally by coupled "
                "modules into a dedicated leaf contract module with acyclic dependencies."
            ),
            preconditions=(
                "Verified bidirectional coupling or shared model imports between two or more modules.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.ARCHITECTURAL_DEPENDENCY.value,
            ),
            applicable_decision_outcomes=_ACTION_REQ,
            required_evidence=(
                "Verified architecture cycle or bidirectional import edge",
            ),
            architectural_constraints=(
                "Extracted contract module must carry zero reverse imports back into callers.",
            ),
            expected_validation_gates=(
                "static_analysis",
                "unit_test",
                "regression_test",
            ),
            expected_scope=StrategyScopeTier.SUBSYSTEM,
            typical_complexity=ImplementationComplexityTier.MODERATE,
            typical_regression_risk=RegressionRiskTier.LOW,
            reversibility=ReversibilityTier.MODERATELY_REVERSIBLE,
            requires_code_modification=True,
            compatible_phase7_rule_ids=(),
            mutually_exclusive_family="architecture_restructure",
            taxonomy_version=v,
        ),
        StrategyTaxonomyEntry(
            strategy_code="STRAT-ARCH-CYCLE-ELIMINATION",
            category=StrategyCategory.ARCHITECTURAL_CORRECTION,
            title="Strongly Connected Dependency Cycle Elimination",
            technical_description=(
                "Break a verified cyclic module cluster by separating read/coordination paths from "
                "mutating collaborators and enforcing unidirectional DAG import order."
            ),
            preconditions=(
                "Verified architectural dependency cycle involving >= 2 repository modules.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.ARCHITECTURAL_DEPENDENCY.value,
            ),
            applicable_decision_outcomes=_ACTION_REQ,
            required_evidence=(
                "Verified architecture cycle evidence",
            ),
            architectural_constraints=(
                "Resulting module import graph must become acyclic across cycle participants.",
            ),
            expected_validation_gates=(
                "static_analysis",
                "unit_test",
                "integration_test",
                "regression_test",
            ),
            expected_scope=StrategyScopeTier.SUBSYSTEM,
            typical_complexity=ImplementationComplexityTier.HIGH,
            typical_regression_risk=RegressionRiskTier.MODERATE,
            reversibility=ReversibilityTier.MODERATELY_REVERSIBLE,
            requires_code_modification=True,
            compatible_phase7_rule_ids=(),
            mutually_exclusive_family="architecture_restructure",
            taxonomy_version=v,
        ),
        StrategyTaxonomyEntry(
            strategy_code="STRAT-ARCH-BOUNDARY-SEPARATION",
            category=StrategyCategory.ARCHITECTURAL_CORRECTION,
            title="Layer Boundary Enforcement & Facade Separation",
            technical_description=(
                "Isolate cross-layer calls behind a single verified service boundary to prevent callers "
                "from bypassing policy, validation, or persistence abstractions."
            ),
            preconditions=(
                "Verified architecture boundary violation across distinct layers or subsystems.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.ARCHITECTURAL_DEPENDENCY.value,
                RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN.value,
            ),
            applicable_decision_outcomes=_ACTION_REQ,
            required_evidence=(
                "Verified architecture violation or cross-boundary dependency evidence",
            ),
            architectural_constraints=(
                "Callers outside the owning layer interact exclusively via the boundary facade.",
            ),
            expected_validation_gates=(
                "static_analysis",
                "integration_test",
                "regression_test",
            ),
            expected_scope=StrategyScopeTier.SUBSYSTEM,
            typical_complexity=ImplementationComplexityTier.HIGH,
            typical_regression_risk=RegressionRiskTier.MODERATE,
            reversibility=ReversibilityTier.MODERATELY_REVERSIBLE,
            requires_code_modification=True,
            compatible_phase7_rule_ids=(),
            mutually_exclusive_family="architecture_restructure",
            taxonomy_version=v,
        ),
        # ------------------------------------------------------------------
        # 3. Security and Defect Correction Strategies
        # ------------------------------------------------------------------
        StrategyTaxonomyEntry(
            strategy_code="STRAT-DEF-LOCALIZED-FIX",
            category=StrategyCategory.DIRECT_DEFECT_CORRECTION,
            title="Localized Deterministic Defect Correction",
            technical_description=(
                "Apply a narrowly scoped semantic replacement at the verified defect location "
                "(optionally backed by a deterministic Phase 7 rule candidate after human validation and approval)."
            ),
            preconditions=(
                "Root cause maps directly to a verified defect pattern with unambiguous line/symbol locality.",
                "No unresolved validation failures or contradicting evidence exist for the pattern.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.SHARED_SYMBOL_DEFECT_CLUSTER.value,
                RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN.value,
            ),
            applicable_decision_outcomes=_ACTION_REQ,
            required_evidence=(
                "Verified static analysis finding at exact file/symbol coordinates",
            ),
            architectural_constraints=(
                "Replacement must preserve callers' public signatures and return types.",
            ),
            expected_validation_gates=(
                "static_analysis",
                "unit_test",
                "regression_test",
            ),
            expected_scope=StrategyScopeTier.SYMBOL,
            typical_complexity=ImplementationComplexityTier.LOW,
            typical_regression_risk=RegressionRiskTier.LOW,
            reversibility=ReversibilityTier.EASILY_REVERSIBLE,
            requires_code_modification=True,
            compatible_phase7_rule_ids=(
                "FIX-PYSEC001-LITERAL-EVAL",
                "FIX-PYSEC005-RESTORE-TLS",
                "FIX-PYSEC004-HASH-SHA256",
                "FIX-PYSEC004-NONSEC-FLAG",
                "FIX-PYSEC003-ARG-LIST",
                "FIX-JSSEC001-JSON-PARSE",
                "FIX-JSSEC002-TEXT-CONTENT",
            ),
            mutually_exclusive_family="symbol_correction",
            taxonomy_version=v,
        ),
        StrategyTaxonomyEntry(
            strategy_code="STRAT-SEC-HARDENING",
            category=StrategyCategory.SECURITY_HARDENING,
            title="Security Primitive & Execution Path Hardening",
            technical_description=(
                "Replace insecure cryptographic, subprocess, deserialization, or TLS primitives across "
                "verified call-sites and enforce safe defaults."
            ),
            preconditions=(
                "Verified security evidence implicates unsafe primitives or recurring symbol risk.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.SHARED_SYMBOL_DEFECT_CLUSTER.value,
                RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN.value,
            ),
            applicable_decision_outcomes=_ACTION_REQ,
            required_evidence=(
                "Verified security finding evidence",
            ),
            architectural_constraints=(
                "Verify data encoding/format compatibility before switching cryptographic or parsing primitives.",
            ),
            expected_validation_gates=(
                "static_analysis",
                "unit_test",
                "integration_test",
                "regression_test",
            ),
            expected_scope=StrategyScopeTier.MODULE,
            typical_complexity=ImplementationComplexityTier.MODERATE,
            typical_regression_risk=RegressionRiskTier.MODERATE,
            reversibility=ReversibilityTier.MODERATELY_REVERSIBLE,
            requires_code_modification=True,
            compatible_phase7_rule_ids=(
                "FIX-PYSEC005-RESTORE-TLS",
                "FIX-PYSEC004-HASH-SHA256",
                "FIX-PYSEC003-ARG-LIST",
                "FIX-PYSEC001-LITERAL-EVAL",
            ),
            mutually_exclusive_family="symbol_correction",
            taxonomy_version=v,
        ),
        StrategyTaxonomyEntry(
            strategy_code="STRAT-SEC-INPUT-VALIDATION",
            category=StrategyCategory.SECURITY_HARDENING,
            title="Strict Input Validation at Verified Trust Boundary",
            technical_description=(
                "Enforce explicit schema, allowlist, or structural sanitization on untrusted inputs "
                "entering the verified vulnerable module or symbol boundary."
            ),
            preconditions=(
                "Verified trust-boundary entry point or caller path feeds the affected symbol.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.SHARED_SYMBOL_DEFECT_CLUSTER.value,
                RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN.value,
            ),
            applicable_decision_outcomes=_ACTION_REQ,
            required_evidence=(
                "Verified finding plus caller/module dependency evidence",
            ),
            architectural_constraints=(
                "Validation must reject malformed payloads early without silently mutating valid inputs.",
            ),
            expected_validation_gates=(
                "static_analysis",
                "unit_test",
                "integration_test",
            ),
            expected_scope=StrategyScopeTier.MODULE,
            typical_complexity=ImplementationComplexityTier.MODERATE,
            typical_regression_risk=RegressionRiskTier.LOW,
            reversibility=ReversibilityTier.EASILY_REVERSIBLE,
            requires_code_modification=True,
            compatible_phase7_rule_ids=(),
            mutually_exclusive_family="boundary_defense",
            taxonomy_version=v,
        ),
        StrategyTaxonomyEntry(
            strategy_code="STRAT-SEC-SAFE-CONTAINMENT",
            category=StrategyCategory.RISK_MITIGATION_OR_CONTAINMENT,
            title="Defensive Runtime Guard & Safe Feature Containment",
            technical_description=(
                "Restrict reachability or guard dangerous execution paths at verified caller sites as a "
                "containment measure while full structural remediation is validated."
            ),
            preconditions=(
                "Verified caller or boundary modules exist where execution guards or feature gates can isolate exposure.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.DEPENDENCY_ORIGIN.value,
                RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN.value,
                RootCauseCandidateType.SHARED_SYMBOL_DEFECT_CLUSTER.value,
            ),
            applicable_decision_outcomes=_ACTION_REQ,
            required_evidence=(
                "Verified high/critical exposure with reachable caller components",
            ),
            architectural_constraints=(
                "Containment guard must fail closed on security paths.",
            ),
            expected_validation_gates=(
                "unit_test",
                "integration_test",
                "regression_test",
            ),
            expected_scope=StrategyScopeTier.MODULE,
            typical_complexity=ImplementationComplexityTier.LOW,
            typical_regression_risk=RegressionRiskTier.LOW,
            reversibility=ReversibilityTier.EASILY_REVERSIBLE,
            requires_code_modification=True,
            compatible_phase7_rule_ids=(),
            mutually_exclusive_family="containment",
            taxonomy_version=v,
        ),
        StrategyTaxonomyEntry(
            strategy_code="STRAT-REFAC-MODULAR-DECOMPOSITION",
            category=StrategyCategory.REFACTORING,
            title="High-Complexity Symbol Decomposition & Refactoring",
            technical_description=(
                "Decompose an overloaded or multi-defect symbol into cohesive, single-responsibility "
                "helpers so safety and correctness invariants can be verified independently."
            ),
            preconditions=(
                "Multi-site defects or co-located structural complexity cluster on the same symbol.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.SHARED_SYMBOL_DEFECT_CLUSTER.value,
                RootCauseCandidateType.ARCHITECTURAL_DEPENDENCY.value,
            ),
            applicable_decision_outcomes=_ACTION_REQ,
            required_evidence=(
                "Verified multi-finding defect cluster on target symbol/file",
            ),
            architectural_constraints=(
                "Establish characterization coverage first if baseline tests are absent.",
            ),
            expected_validation_gates=(
                "static_analysis",
                "unit_test",
                "regression_test",
            ),
            expected_scope=StrategyScopeTier.FILE,
            typical_complexity=ImplementationComplexityTier.HIGH,
            typical_regression_risk=RegressionRiskTier.MODERATE,
            reversibility=ReversibilityTier.MODERATELY_REVERSIBLE,
            requires_code_modification=True,
            compatible_phase7_rule_ids=(),
            mutually_exclusive_family="symbol_correction",
            taxonomy_version=v,
        ),
        # ------------------------------------------------------------------
        # 4. Testing and Investigation Strategies
        # ------------------------------------------------------------------
        StrategyTaxonomyEntry(
            strategy_code="STRAT-INV-TARGETED-REPRO",
            category=StrategyCategory.INVESTIGATION_BEFORE_CORRECTION,
            title="Targeted Hypothesis Reproduction & Verification",
            technical_description=(
                "Construct an isolated reproduction check or dry-run trace to confirm or refute an "
                "unverified root-cause hypothesis before modifying production logic."
            ),
            preconditions=(
                "Root cause verification status is unverified, partially verified, or has competing hypotheses.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.DEPENDENCY_ORIGIN.value,
                RootCauseCandidateType.ARCHITECTURAL_DEPENDENCY.value,
                RootCauseCandidateType.SHARED_SYMBOL_DEFECT_CLUSTER.value,
                RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN.value,
            ),
            applicable_decision_outcomes=_INVESTIGATION_REQ,
            required_evidence=(
                "Proposed or unverified root cause candidate",
            ),
            architectural_constraints=(
                "Must not mutate production execution paths during verification.",
            ),
            expected_validation_gates=(
                "unit_test",
                "manual_verification",
            ),
            expected_scope=StrategyScopeTier.SYMBOL,
            typical_complexity=ImplementationComplexityTier.LOW,
            typical_regression_risk=RegressionRiskTier.LOW,
            reversibility=ReversibilityTier.EASILY_REVERSIBLE,
            requires_code_modification=False,
            compatible_phase7_rule_ids=(),
            mutually_exclusive_family="investigation",
            taxonomy_version=v,
        ),
        StrategyTaxonomyEntry(
            strategy_code="STRAT-TEST-CHARACTERIZATION",
            category=StrategyCategory.TEST_COVERAGE_IMPROVEMENT,
            title="Behavioral Characterization Test Suite Creation",
            technical_description=(
                "Capture existing observable behavior of impacted modules with deterministic unit and "
                "integration characterization tests prior to structural or dependency modification."
            ),
            preconditions=(
                "Impacted modules lack verified test coverage or carry unverified indirect reachability.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.DEPENDENCY_ORIGIN.value,
                RootCauseCandidateType.ARCHITECTURAL_DEPENDENCY.value,
                RootCauseCandidateType.SHARED_SYMBOL_DEFECT_CLUSTER.value,
                RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN.value,
            ),
            applicable_decision_outcomes=(
                DecisionOutcome.ACTION_REQUIRED.value,
                DecisionOutcome.INVESTIGATION_REQUIRED.value,
            ),
            required_evidence=(
                "Verified target file or module coordinates",
            ),
            architectural_constraints=(
                "Tests must remain isolated and deterministic without external network side effects.",
            ),
            expected_validation_gates=(
                "unit_test",
                "integration_test",
            ),
            expected_scope=StrategyScopeTier.MODULE,
            typical_complexity=ImplementationComplexityTier.LOW,
            typical_regression_risk=RegressionRiskTier.LOW,
            reversibility=ReversibilityTier.EASILY_REVERSIBLE,
            requires_code_modification=True,
            compatible_phase7_rule_ids=(),
            mutually_exclusive_family="testing_precondition",
            taxonomy_version=v,
        ),
        StrategyTaxonomyEntry(
            strategy_code="STRAT-INV-COLLECT-EVIDENCE",
            category=StrategyCategory.INVESTIGATION_BEFORE_CORRECTION,
            title="Missing Analyzer & Provenance Artifact Collection",
            technical_description=(
                "Re-run missing repository analyzers (AST import extraction, manifest parsing, "
                "impact propagation, or security scan) to close concrete intelligence gaps."
            ),
            preconditions=(
                "Concrete, actionable missing analyzer or provenance gaps are explicitly documented.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.DEPENDENCY_ORIGIN.value,
                RootCauseCandidateType.ARCHITECTURAL_DEPENDENCY.value,
                RootCauseCandidateType.SHARED_SYMBOL_DEFECT_CLUSTER.value,
                RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN.value,
                RootCauseCandidateType.EVIDENCE_GAP.value,
            ),
            applicable_decision_outcomes=(
                DecisionOutcome.INVESTIGATION_REQUIRED.value,
                DecisionOutcome.INSUFFICIENT_EVIDENCE.value,
            ),
            required_evidence=(
                "Explicit missing analyzer or provenance gap description",
            ),
            architectural_constraints=(
                "Read-only intelligence acquisition; no production source edits allowed.",
            ),
            expected_validation_gates=(
                "static_analysis",
                "dependency_security_rescan",
            ),
            expected_scope=StrategyScopeTier.REPOSITORY,
            typical_complexity=ImplementationComplexityTier.LOW,
            typical_regression_risk=RegressionRiskTier.LOW,
            reversibility=ReversibilityTier.EASILY_REVERSIBLE,
            requires_code_modification=False,
            compatible_phase7_rule_ids=(),
            mutually_exclusive_family="evidence_acquisition",
            taxonomy_version=v,
        ),
        StrategyTaxonomyEntry(
            strategy_code="STRAT-TEST-REGRESSION-EXPANSION",
            category=StrategyCategory.TEST_COVERAGE_IMPROVEMENT,
            title="Downstream Blast-Radius Regression Coverage Expansion",
            technical_description=(
                "Add targeted regression tests covering verified direct and indirect downstream callers "
                "before finalizing remediation of the originating defect."
            ),
            preconditions=(
                "Verified direct or indirect downstream callers exist in ImpactAnalysis.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.DEPENDENCY_ORIGIN.value,
                RootCauseCandidateType.ARCHITECTURAL_DEPENDENCY.value,
                RootCauseCandidateType.SHARED_SYMBOL_DEFECT_CLUSTER.value,
                RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN.value,
            ),
            applicable_decision_outcomes=_ACTION_REQ,
            required_evidence=(
                "Verified direct or indirect impacted caller components",
            ),
            architectural_constraints=(
                "Focus tests on verified reachable components rather than speculative files.",
            ),
            expected_validation_gates=(
                "unit_test",
                "integration_test",
                "regression_test",
            ),
            expected_scope=StrategyScopeTier.MODULE,
            typical_complexity=ImplementationComplexityTier.MODERATE,
            typical_regression_risk=RegressionRiskTier.LOW,
            reversibility=ReversibilityTier.EASILY_REVERSIBLE,
            requires_code_modification=True,
            compatible_phase7_rule_ids=(),
            mutually_exclusive_family="testing_verification",
            taxonomy_version=v,
        ),
        StrategyTaxonomyEntry(
            strategy_code="STRAT-INV-CONTRADICTION-AUDIT",
            category=StrategyCategory.INVESTIGATION_BEFORE_CORRECTION,
            title="Contradictory Evidence & False-Positive Reconciliation Audit",
            technical_description=(
                "Audit conflicting cross-engine evidence records side by side to resolve whether "
                "findings represent a genuine failure path or an environmental false positive."
            ),
            preconditions=(
                "Contradicting evidence records or verification_status='contradicted' present.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.DEPENDENCY_ORIGIN.value,
                RootCauseCandidateType.ARCHITECTURAL_DEPENDENCY.value,
                RootCauseCandidateType.SHARED_SYMBOL_DEFECT_CLUSTER.value,
                RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN.value,
            ),
            applicable_decision_outcomes=_INVESTIGATION_REQ,
            required_evidence=(
                "Supporting and contradicting intelligence evidence records",
            ),
            architectural_constraints=(
                "No code modification until contradictory evidence is reconciled.",
            ),
            expected_validation_gates=(
                "manual_verification",
                "static_analysis",
            ),
            expected_scope=StrategyScopeTier.MODULE,
            typical_complexity=ImplementationComplexityTier.LOW,
            typical_regression_risk=RegressionRiskTier.LOW,
            reversibility=ReversibilityTier.EASILY_REVERSIBLE,
            requires_code_modification=False,
            compatible_phase7_rule_ids=(),
            mutually_exclusive_family="contradiction_audit",
            taxonomy_version=v,
        ),
        # ------------------------------------------------------------------
        # 5. Operational Strategies
        # ------------------------------------------------------------------
        StrategyTaxonomyEntry(
            strategy_code="STRAT-CFG-CORRECTION",
            category=StrategyCategory.CONFIGURATION_CORRECTION,
            title="Declarative Configuration & Deployment Policy Correction",
            technical_description=(
                "Correct insecure or misconfigured build, runtime, or security configuration settings "
                "at verified configuration files without altering core business code."
            ),
            preconditions=(
                "Verified evidence implicates declarative configuration, CI/CD settings, or manifest policy.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN.value,
                RootCauseCandidateType.SHARED_SYMBOL_DEFECT_CLUSTER.value,
            ),
            applicable_decision_outcomes=_ACTION_REQ,
            required_evidence=(
                "Verified configuration or audit finding evidence",
            ),
            architectural_constraints=(
                "Validate environment parity before modifying production configuration values.",
            ),
            expected_validation_gates=(
                "configuration_validation",
                "integration_test",
            ),
            expected_scope=StrategyScopeTier.FILE,
            typical_complexity=ImplementationComplexityTier.LOW,
            typical_regression_risk=RegressionRiskTier.LOW,
            reversibility=ReversibilityTier.EASILY_REVERSIBLE,
            requires_code_modification=True,
            compatible_phase7_rule_ids=(),
            mutually_exclusive_family="operational_config",
            taxonomy_version=v,
        ),
        StrategyTaxonomyEntry(
            strategy_code="STRAT-OPS-MONITORING-POSTURE",
            category=StrategyCategory.MONITORING_POSTURE,
            title="Post-Remediation Verification & Advisory Watch Posture",
            technical_description=(
                "Maintain non-invasive monitoring on subsequent repository snapshots and dependency "
                "advisories to confirm remediation persistence or detect escalation triggers."
            ),
            preconditions=(
                "Decision outcome is 'monitor' with applied remediation verification or bounded low risk.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.DEPENDENCY_ORIGIN.value,
                RootCauseCandidateType.ARCHITECTURAL_DEPENDENCY.value,
                RootCauseCandidateType.SHARED_SYMBOL_DEFECT_CLUSTER.value,
                RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN.value,
            ),
            applicable_decision_outcomes=_MONITOR_OUTCOME,
            required_evidence=(
                "Applied remediation record or verified bounded monitoring context",
            ),
            architectural_constraints=(
                "Read-only verification cadence; zero source-code edits permitted.",
            ),
            expected_validation_gates=(
                "static_analysis",
                "dependency_security_rescan",
            ),
            expected_scope=StrategyScopeTier.REPOSITORY,
            typical_complexity=ImplementationComplexityTier.LOW,
            typical_regression_risk=RegressionRiskTier.LOW,
            reversibility=ReversibilityTier.EASILY_REVERSIBLE,
            requires_code_modification=False,
            compatible_phase7_rule_ids=(),
            mutually_exclusive_family="monitoring",
            taxonomy_version=v,
        ),
        StrategyTaxonomyEntry(
            strategy_code="STRAT-OPS-OBSERVABILITY",
            category=StrategyCategory.OBSERVABILITY_IMPROVEMENT,
            title="Boundary Telemetry & Structural Diagnostic Instrumentation",
            technical_description=(
                "Add non-invasive structured telemetry, error classification, or boundary health checks "
                "to detect regressions and surface causal failure chains faster."
            ),
            preconditions=(
                "Failure chain crosses multiple subsystems or operational posture requires runtime visibility.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN.value,
                RootCauseCandidateType.ARCHITECTURAL_DEPENDENCY.value,
            ),
            applicable_decision_outcomes=(
                DecisionOutcome.ACTION_REQUIRED.value,
                DecisionOutcome.MONITOR.value,
            ),
            required_evidence=(
                "Verified cross-engine chain or multi-module failure surface",
            ),
            architectural_constraints=(
                "Must avoid logging secrets, tokens, or unredacted sensitive payloads.",
            ),
            expected_validation_gates=(
                "unit_test",
                "integration_test",
            ),
            expected_scope=StrategyScopeTier.MODULE,
            typical_complexity=ImplementationComplexityTier.LOW,
            typical_regression_risk=RegressionRiskTier.LOW,
            reversibility=ReversibilityTier.EASILY_REVERSIBLE,
            requires_code_modification=True,
            compatible_phase7_rule_ids=(),
            mutually_exclusive_family="observability",
            taxonomy_version=v,
        ),
        StrategyTaxonomyEntry(
            strategy_code="STRAT-MIT-TEMP-CONTAINMENT",
            category=StrategyCategory.RISK_MITIGATION_OR_CONTAINMENT,
            title="Temporary Risk Containment Pending Full Remediation",
            technical_description=(
                "Apply a reversible operational or boundary mitigation (rate limiting, strict allowlist, "
                "or temporary feature restriction) when urgent risk outpaces safe full refactoring."
            ),
            preconditions=(
                "High/Critical risk requires immediate exposure reduction while deeper correction proceeds.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.DEPENDENCY_ORIGIN.value,
                RootCauseCandidateType.ARCHITECTURAL_DEPENDENCY.value,
                RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN.value,
            ),
            applicable_decision_outcomes=_ACTION_REQ,
            required_evidence=(
                "Verified high/critical risk and downstream exposure",
            ),
            architectural_constraints=(
                "Track containment expiry so temporary mitigations do not mask permanent fixes.",
            ),
            expected_validation_gates=(
                "integration_test",
                "regression_test",
            ),
            expected_scope=StrategyScopeTier.MODULE,
            typical_complexity=ImplementationComplexityTier.LOW,
            typical_regression_risk=RegressionRiskTier.LOW,
            reversibility=ReversibilityTier.EASILY_REVERSIBLE,
            requires_code_modification=True,
            compatible_phase7_rule_ids=(),
            mutually_exclusive_family="containment",
            taxonomy_version=v,
        ),
        StrategyTaxonomyEntry(
            strategy_code="STRAT-PERF-OPTIMIZATION",
            category=StrategyCategory.PERFORMANCE_OPTIMIZATION,
            title="Targeted Algorithmic & Query Path Optimization",
            technical_description=(
                "Eliminate verified computational bottlenecks, N+1 query loops, or unbounded memory "
                "allocations along a verified execution chain."
            ),
            preconditions=(
                "Verified performance bottleneck or complexity evidence exists in upstream findings.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN.value,
                RootCauseCandidateType.SHARED_SYMBOL_DEFECT_CLUSTER.value,
            ),
            applicable_decision_outcomes=_ACTION_REQ,
            required_evidence=(
                "Verified performance or complexity signal at affected symbol/module",
            ),
            architectural_constraints=(
                "Preserve deterministic semantic outputs under latency/throughput optimizations.",
            ),
            expected_validation_gates=(
                "unit_test",
                "regression_test",
                "performance_benchmark",
            ),
            expected_scope=StrategyScopeTier.MODULE,
            typical_complexity=ImplementationComplexityTier.MODERATE,
            typical_regression_risk=RegressionRiskTier.MODERATE,
            reversibility=ReversibilityTier.MODERATELY_REVERSIBLE,
            requires_code_modification=True,
            compatible_phase7_rule_ids=(),
            mutually_exclusive_family="symbol_correction",
            taxonomy_version=v,
        ),
        StrategyTaxonomyEntry(
            strategy_code="STRAT-DOC-PROCESS-CORRECTION",
            category=StrategyCategory.DOCUMENTATION_OR_PROCESS_CORRECTION,
            title="Engineering Guideline & Guardrail Documentation Alignment",
            technical_description=(
                "Update module contracts, architectural boundary docs, and review checklists where "
                "misuse stemmed from undocumented invariants alongside technical fixes."
            ),
            preconditions=(
                "Recurring boundary violations indicate missing contract documentation or review gates.",
            ),
            applicable_root_cause_types=(
                RootCauseCandidateType.ARCHITECTURAL_DEPENDENCY.value,
                RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN.value,
            ),
            applicable_decision_outcomes=(
                DecisionOutcome.ACTION_REQUIRED.value,
                DecisionOutcome.MONITOR.value,
            ),
            required_evidence=(
                "Verified boundary or cross-engine pattern",
            ),
            architectural_constraints=(
                "Documentation updates complement but never substitute for technical enforcement.",
            ),
            expected_validation_gates=(
                "manual_verification",
            ),
            expected_scope=StrategyScopeTier.REPOSITORY,
            typical_complexity=ImplementationComplexityTier.LOW,
            typical_regression_risk=RegressionRiskTier.LOW,
            reversibility=ReversibilityTier.EASILY_REVERSIBLE,
            requires_code_modification=False,
            compatible_phase7_rule_ids=(),
            mutually_exclusive_family="process_docs",
            taxonomy_version=v,
        ),
    )


class StrategyTaxonomyCatalog:
    """Immutable, validated catalog of deterministic remediation strategy definitions."""

    def __init__(
        self,
        entries: Iterable[StrategyTaxonomyEntry],
        *,
        taxonomy_version: str = DEFAULT_STRATEGY_TAXONOMY_VERSION,
    ) -> None:
        by_code: Dict[str, StrategyTaxonomyEntry] = {}
        by_category: Dict[StrategyCategory, List[StrategyTaxonomyEntry]] = {
            cat: [] for cat in StrategyCategory
        }
        ordered_list: List[StrategyTaxonomyEntry] = []

        for entry in sorted(entries, key=lambda e: e.strategy_code):
            if entry.strategy_code in by_code:
                raise ValueError(
                    f"Duplicate strategy_code '{entry.strategy_code}' in StrategyTaxonomyCatalog."
                )
            if entry.taxonomy_version != taxonomy_version:
                raise ValueError(
                    f"Entry '{entry.strategy_code}' taxonomy_version '{entry.taxonomy_version}' "
                    f"does not match catalog version '{taxonomy_version}'."
                )
            by_code[entry.strategy_code] = entry
            by_category[entry.category].append(entry)
            ordered_list.append(entry)

        self._taxonomy_version = taxonomy_version
        self._entries: Tuple[StrategyTaxonomyEntry, ...] = tuple(ordered_list)
        self._by_code = MappingProxyType(by_code)
        self._by_category = MappingProxyType(
            {cat: tuple(items) for cat, items in by_category.items()}
        )

    @property
    def taxonomy_version(self) -> str:
        return self._taxonomy_version

    def list_entries(self) -> Tuple[StrategyTaxonomyEntry, ...]:
        return self._entries

    def get(self, strategy_code: str) -> Optional[StrategyTaxonomyEntry]:
        if not isinstance(strategy_code, str):
            return None
        return self._by_code.get(strategy_code.strip().upper())

    def require(self, strategy_code: str) -> StrategyTaxonomyEntry:
        entry = self.get(strategy_code)
        if entry is None:
            raise KeyError(
                f"Unknown strategy_code '{strategy_code}' in taxonomy v{self._taxonomy_version}."
            )
        return entry

    def by_category(self, category: StrategyCategory) -> Tuple[StrategyTaxonomyEntry, ...]:
        return self._by_category.get(category, ())

    def get_compatible_phase7_metadata(
        self,
        strategy_code: str,
        *,
        finding_rule_ids: Tuple[str, ...] = (),
    ) -> Tuple[Dict[str, Any], ...]:
        """Inspect Phase 7 rule registry read-only by metadata; never touches files or patches."""
        entry = self.get(strategy_code)
        if entry is None or not entry.compatible_phase7_rule_ids:
            return ()

        finding_set = {r.strip().upper() for r in finding_rule_ids if r and r.strip()}
        matches: List[Dict[str, Any]] = []
        for rule_id in entry.compatible_phase7_rule_ids:
            rule = default_remediation_registry.get_by_id(rule_id)
            if rule is None:
                continue
            target_rules = {t.upper() for t in rule.target_finding_rules}
            if finding_set and not (finding_set & target_rules):
                continue
            matches.append(
                {
                    "remediation_rule_id": rule.rule_id,
                    "name": rule.name,
                    "target_finding_rules": sorted(rule.target_finding_rules),
                    "applicable_languages": sorted(rule.applicable_languages),
                    "risk_level": rule.risk_level.value,
                    "default_confidence": rule.default_confidence.value,
                    "execution_authorized": False,
                }
            )
        return tuple(matches)


DEFAULT_STRATEGY_TAXONOMY_CATALOG = StrategyTaxonomyCatalog(_build_default_entries())
