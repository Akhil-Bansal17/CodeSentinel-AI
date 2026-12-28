"""Controlled, Immutable Plan Task Template Catalog for Phase 5.5.3a."""

from types import MappingProxyType
from typing import Dict, Iterable, List, Optional, Tuple

from backend.app.services.intelligence.plan_contracts import (
    DEFAULT_PLAN_TASK_CATALOG_VERSION,
    PLAN_TASK_TYPE_PRIORITY,
    PlanGateCategory,
    PlanTaskTemplate,
    PlanTaskType,
    TaskRollbackMode,
)
from backend.app.services.intelligence.strategy_catalog import (
    DEFAULT_STRATEGY_TAXONOMY_CATALOG,
    StrategyTaxonomyCatalog,
)
from backend.app.services.intelligence.strategy_contracts import (
    ImplementationComplexityTier,
    RegressionRiskTier,
    ReversibilityTier,
)


class PlanUnsupportedStrategyError(KeyError):
    """Raised when a strategy_code has no verified task template mapping."""


class PlanUnsupportedTemplateError(KeyError):
    """Raised when a template_code is unknown in the PlanTaskCatalog."""


def _build_default_templates() -> Tuple[PlanTaskTemplate, ...]:
    """Conservative task-template mappings grounded in actual Phase 5.5.2 strategy codes."""
    v = DEFAULT_PLAN_TASK_CATALOG_VERSION
    return (
        # ------------------------------------------------------------------
        # 1. Investigation & Evidence Collection (Blocking Prerequisites)
        # ------------------------------------------------------------------
        PlanTaskTemplate(
            template_code="TPL-INV-CONTRADICTION-AUDIT",
            strategy_code="STRAT-INV-CONTRADICTION-AUDIT",
            task_type=PlanTaskType.INVESTIGATION,
            title_template="Audit contradicting evidence on {target}",
            description_template=(
                "Compare supporting and contradicting cross-engine evidence on {target} to resolve "
                "whether the hypothesized failure path is valid or benign."
            ),
            preconditions=("Contradicting evidence records exist on snapshot.",),
            required_evidence=("Supporting and contradicting IntelligenceEvidence IDs",),
            expected_output="Verified written adjudication confirming or refuting causal validity.",
            completion_criteria=(
                "All contradicting evidence records inspected side by side.",
                "Manual verification gate recorded prior to any code modification.",
            ),
            skip_consequence_template="Skipping risks patching false positives or missing true defects.",
            complexity_tier=ImplementationComplexityTier.LOW,
            regression_risk_tier=RegressionRiskTier.LOW,
            reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.NOT_APPLICABLE,
            rollback_instructions_template="No source modifications occur during read-only investigation.",
            rollback_verification_template="Confirm working tree contains zero unapproved edits.",
            validation_gate_categories=(
                PlanGateCategory.MANUAL_VERIFICATION,
                PlanGateCategory.STATIC_ANALYSIS,
            ),
            default_dependency_hints=(),
            is_blocking=True,
            requires_code_modification=False,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-INV-TARGETED-REPRO",
            strategy_code="STRAT-INV-TARGETED-REPRO",
            task_type=PlanTaskType.INVESTIGATION,
            title_template="Construct isolated reproduction check for {target}",
            description_template=(
                "Build a non-mutating reproduction case confirming trigger conditions and distinguishing "
                "competing hypotheses for {target}."
            ),
            preconditions=("Unverified or partially verified root cause candidate exists.",),
            required_evidence=("RootCauseCandidate reasoning chain",),
            expected_output="Deterministic reproduction check confirming failure conditions.",
            completion_criteria=(
                "Reproduction scenario passes or cleanly refutes hypothesis.",
                "Outcome recorded for downstream decision/strategy re-evaluation.",
            ),
            skip_consequence_template="Unverified assumptions may misdirect subsequent engineering work.",
            complexity_tier=ImplementationComplexityTier.LOW,
            regression_risk_tier=RegressionRiskTier.LOW,
            reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.NOT_APPLICABLE,
            rollback_instructions_template="No production code altered; discard isolated reproduction harness if unused.",
            rollback_verification_template="Verify production behavior remains unchanged.",
            validation_gate_categories=(
                PlanGateCategory.UNIT_TEST,
                PlanGateCategory.MANUAL_VERIFICATION,
            ),
            default_dependency_hints=(),
            is_blocking=True,
            requires_code_modification=False,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-EV-COLLECT-ARTIFACTS",
            strategy_code="STRAT-INV-COLLECT-EVIDENCE",
            task_type=PlanTaskType.EVIDENCE_COLLECTION,
            title_template="Collect missing analyzer and provenance artifacts for {target}",
            description_template=(
                "Acquire concrete missing static, AST import, lockfile, or advisory artifacts on {target} "
                "before evaluating code edits."
            ),
            preconditions=("Actionable missing analyzer gaps recorded on snapshot.",),
            required_evidence=("Concrete missing_information gap list",),
            expected_output="Complete snapshot analyzer outputs with verified provenance links.",
            completion_criteria=(
                "Missing analyzer/provenance artifact regenerated cleanly.",
                "Static/dependency verification checks succeed on current snapshot.",
            ),
            skip_consequence_template="Acting without missing evidence causes blind or unsafe changes.",
            complexity_tier=ImplementationComplexityTier.LOW,
            regression_risk_tier=RegressionRiskTier.LOW,
            reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.NOT_APPLICABLE,
            rollback_instructions_template="Read-only evidence collection leaves repository sources untouched.",
            rollback_verification_template="No source file rollback necessary.",
            validation_gate_categories=(
                PlanGateCategory.STATIC_ANALYSIS,
                PlanGateCategory.DEPENDENCY_SCAN,
            ),
            default_dependency_hints=(),
            is_blocking=True,
            requires_code_modification=False,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        # ------------------------------------------------------------------
        # 2. Characterization & Regression Testing
        # ------------------------------------------------------------------
        PlanTaskTemplate(
            template_code="TPL-TEST-CHARACTERIZATION",
            strategy_code="STRAT-TEST-CHARACTERIZATION",
            task_type=PlanTaskType.TESTING,
            title_template="Add behavioral characterization tests for {target}",
            description_template=(
                "Establish deterministic characterization unit/integration tests capturing baseline contracts "
                "on {target} before structural or dependency changes."
            ),
            preconditions=("Target component coordinates verified in snapshot.",),
            required_evidence=("Affected module or file entity reference",),
            expected_output="Passing characterization test suite locking baseline behavior.",
            completion_criteria=(
                "Characterization tests run deterministically with zero network dependencies.",
                "Unit and integration gates pass prior to downstream code edits.",
            ),
            skip_consequence_template="Removing baseline safety net increases silent regression risk.",
            complexity_tier=ImplementationComplexityTier.LOW,
            regression_risk_tier=RegressionRiskTier.LOW,
            reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.REVERT_CHANGE,
            rollback_instructions_template="Revert newly added characterization test file commit.",
            rollback_verification_template="Verify existing test suite passes after removing new test artifact.",
            validation_gate_categories=(
                PlanGateCategory.UNIT_TEST,
                PlanGateCategory.INTEGRATION_TEST,
            ),
            default_dependency_hints=(),
            is_blocking=True,
            requires_code_modification=True,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-TEST-REGRESSION-EXPANSION",
            strategy_code="STRAT-TEST-REGRESSION-EXPANSION",
            task_type=PlanTaskType.TESTING,
            title_template="Expand downstream caller regression coverage for {target}",
            description_template=(
                "Add regression tests verifying verified direct and indirect dependent callers on {target} "
                "retain expected contracts after remediation."
            ),
            preconditions=("Verified direct or indirect impact callers identified.",),
            required_evidence=("Verified ImpactNode dependency edges",),
            expected_output="Passing regression suite spanning affected caller paths.",
            completion_criteria=(
                "Regression tests cover verified caller boundaries on {target}.",
                "Unit, integration, and regression validation gates pass.",
            ),
            skip_consequence_template="Downstream breakage across callers may go undetected until release.",
            complexity_tier=ImplementationComplexityTier.MODERATE,
            regression_risk_tier=RegressionRiskTier.LOW,
            reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.REVERT_CHANGE,
            rollback_instructions_template="Revert added regression test changeset.",
            rollback_verification_template="Run baseline test suite.",
            validation_gate_categories=(
                PlanGateCategory.REGRESSION_TEST,
                PlanGateCategory.INTEGRATION_TEST,
            ),
            default_dependency_hints=(
                PlanTaskType.IMPLEMENTATION,
                PlanTaskType.DEPENDENCY_PREPARATION,
                PlanTaskType.CONFIGURATION,
            ),
            is_blocking=True,
            requires_code_modification=True,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        # ------------------------------------------------------------------
        # 3. Dependency Preparation & Verification
        # ------------------------------------------------------------------
        PlanTaskTemplate(
            template_code="TPL-DEP-TARGETED-UPGRADE",
            strategy_code="STRAT-DEP-TARGETED-UPGRADE",
            task_type=PlanTaskType.DEPENDENCY_PREPARATION,
            title_template="Upgrade vulnerable dependency constraint in {target}",
            description_template=(
                "Update manifest version constraint on {target} to authoritative non-breaking patched version "
                "and refresh lockfile resolution deterministically."
            ),
            preconditions=("Authoritative advisory fixed version verified.",),
            required_evidence=("Verified DependencyVulnerability advisory and manifest path",),
            expected_output="Updated manifest/lockfile pinning compatible non-vulnerable release.",
            completion_criteria=(
                "Manifest update applied cleanly (via Phase 7 proposal or reviewed manual change).",
                "Dependency security rescan confirms advisory no longer matches.",
            ),
            skip_consequence_template="Vulnerable dependency version remains active in build artifacts.",
            complexity_tier=ImplementationComplexityTier.LOW,
            regression_risk_tier=RegressionRiskTier.LOW,
            reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.RESTORE_PREVIOUS_STATE,
            rollback_instructions_template="Restore prior manifest and lockfile dependency constraint pin.",
            rollback_verification_template="Verify dependency resolution returns cleanly to prior resolved tree.",
            validation_gate_categories=(
                PlanGateCategory.DEPENDENCY_SCAN,
                PlanGateCategory.REGRESSION_TEST,
            ),
            default_dependency_hints=(PlanTaskType.TESTING,),
            is_blocking=True,
            requires_code_modification=True,
            supports_phase7_proposal=True,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-DEP-MAJOR-PREP",
            strategy_code="STRAT-DEP-MAJOR-MIGRATION",
            task_type=PlanTaskType.DEPENDENCY_PREPARATION,
            title_template="Bump major dependency specification for {target}",
            description_template=(
                "Prepare manifest and resolver constraints on {target} for major-version dependency upgrade."
            ),
            preconditions=("Breaking major upgrade path documented in advisory/release notes.",),
            required_evidence=("DependencyVulnerability advisory record",),
            expected_output="Updated dependency manifest ready for caller API adaptation.",
            completion_criteria=("Manifest constraint updated cleanly with lockfile parity.",),
            skip_consequence_template="Major security fix cannot resolve cleanly.",
            complexity_tier=ImplementationComplexityTier.MODERATE,
            regression_risk_tier=RegressionRiskTier.HIGH,
            reversibility_tier=ReversibilityTier.MODERATELY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.RESTORE_PREVIOUS_STATE,
            rollback_instructions_template="Revert major manifest/lockfile bump together with caller API changes.",
            rollback_verification_template="Re-run lockfile check and unit tests on reverted baseline.",
            requires_elevated_human_review=True,
            validation_gate_categories=(PlanGateCategory.DEPENDENCY_SCAN,),
            default_dependency_hints=(PlanTaskType.DESIGN,),
            is_blocking=True,
            requires_code_modification=True,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-DEP-MAJOR-CALLER-ADAPT",
            strategy_code="STRAT-DEP-MAJOR-MIGRATION",
            task_type=PlanTaskType.IMPLEMENTATION,
            title_template="Adapt internal caller APIs for major upgrade on {target}",
            description_template=(
                "Update verified importing modules on {target} to conform to breaking major API signatures."
            ),
            preconditions=("Major dependency constraint prepared.",),
            required_evidence=("Verified internal import footprint",),
            expected_output="Updated internal caller code compatible with major release.",
            completion_criteria=("All internal callers compile and pass integration/regression gates.",),
            skip_consequence_template="Runtime TypeErrors/AttributeErrors across caller modules.",
            complexity_tier=ImplementationComplexityTier.HIGH,
            regression_risk_tier=RegressionRiskTier.HIGH,
            reversibility_tier=ReversibilityTier.MODERATELY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.REVERT_CHANGE,
            rollback_instructions_template="Revert caller adaptation diff alongside manifest revert.",
            rollback_verification_template="Verify caller test suite passes on prior version.",
            requires_elevated_human_review=True,
            validation_gate_categories=(
                PlanGateCategory.STATIC_ANALYSIS,
                PlanGateCategory.INTEGRATION_TEST,
                PlanGateCategory.REGRESSION_TEST,
            ),
            default_dependency_hints=(PlanTaskType.DEPENDENCY_PREPARATION,),
            is_blocking=True,
            requires_code_modification=True,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-DEP-ADAPTER-DESIGN",
            strategy_code="STRAT-DEP-REPLACEMENT",
            task_type=PlanTaskType.DESIGN,
            title_template="Design internal adapter boundary replacing {target}",
            description_template=(
                "Define thin internal interface isolating repository callers from third-party dependency {target}."
            ),
            preconditions=("Verified caller usage surface documented.",),
            required_evidence=("Dependency and import surface evidence",),
            expected_output="Reviewed adapter contract specification isolating replacement types.",
            completion_criteria=("Adapter boundary approved without leaking external library types.",),
            skip_consequence_template="Replacing dependency inline scatters incompatible APIs across codebase.",
            complexity_tier=ImplementationComplexityTier.MODERATE,
            regression_risk_tier=RegressionRiskTier.MODERATE,
            reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.NOT_APPLICABLE,
            rollback_instructions_template="Discard design specification prior to implementation.",
            rollback_verification_template="Zero code impact.",
            validation_gate_categories=(PlanGateCategory.ARCHITECTURE_CHECK,),
            default_dependency_hints=(),
            is_blocking=True,
            requires_code_modification=False,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-DEP-SWAP-PACKAGE",
            strategy_code="STRAT-DEP-REPLACEMENT",
            task_type=PlanTaskType.DEPENDENCY_PREPARATION,
            title_template="Replace compromised package in manifest for {target}",
            description_template=(
                "Substitute compromised package with maintained replacement dependency in manifest/lockfile."
            ),
            preconditions=("Adapter boundary designed and replacement package vetted.",),
            required_evidence=("DependencyVulnerability advisory",),
            expected_output="Clean manifest referencing replacement dependency.",
            completion_criteria=("Old vulnerable dependency removed; SCA rescan green.",),
            skip_consequence_template="Vulnerable dependency remains packaged in builds.",
            complexity_tier=ImplementationComplexityTier.HIGH,
            regression_risk_tier=RegressionRiskTier.HIGH,
            reversibility_tier=ReversibilityTier.HARD_TO_REVERSE,
            rollback_mode=TaskRollbackMode.IRREVERSIBLE,
            rollback_instructions_template="Restore manifest lockfile and caller adapter bindings manually.",
            rollback_verification_template="Verify old dependency resolution and caller contracts.",
            requires_elevated_human_review=True,
            validation_gate_categories=(
                PlanGateCategory.DEPENDENCY_SCAN,
                PlanGateCategory.SECURITY_SCAN,
            ),
            default_dependency_hints=(PlanTaskType.DESIGN,),
            is_blocking=True,
            requires_code_modification=True,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-DEP-CALLER-MIGRATION",
            strategy_code="STRAT-DEP-REPLACEMENT",
            task_type=PlanTaskType.IMPLEMENTATION,
            title_template="Migrate callers onto replacement adapter for {target}",
            description_template="Implement adapter backing and route callers away from deprecated dependency.",
            preconditions=("Replacement dependency installed cleanly in manifest.",),
            required_evidence=("Verified module dependency footprint",),
            expected_output="Callers migrated cleanly behind internal adapter.",
            completion_criteria=("Static, integration, and security checks pass.",),
            skip_consequence_template="Callers remain broken against removed dependency.",
            complexity_tier=ImplementationComplexityTier.VERY_HIGH,
            regression_risk_tier=RegressionRiskTier.HIGH,
            reversibility_tier=ReversibilityTier.HARD_TO_REVERSE,
            rollback_mode=TaskRollbackMode.IRREVERSIBLE,
            rollback_instructions_template="Revert adapter implementation and manifest swap together under human review.",
            rollback_verification_template="Run full integration suite.",
            requires_elevated_human_review=True,
            validation_gate_categories=(
                PlanGateCategory.STATIC_ANALYSIS,
                PlanGateCategory.INTEGRATION_TEST,
                PlanGateCategory.REGRESSION_TEST,
            ),
            default_dependency_hints=(PlanTaskType.DEPENDENCY_PREPARATION,),
            is_blocking=True,
            requires_code_modification=True,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-DEP-TRANSITIVE-PIN",
            strategy_code="STRAT-DEP-TRANSITIVE-CONSTRAINT",
            task_type=PlanTaskType.DEPENDENCY_PREPARATION,
            title_template="Apply transitive resolver constraint on {target}",
            description_template=(
                "Tighten transitive lockfile/override bounds on {target} until direct advisory patch ships."
            ),
            preconditions=("Parent dependency bounds permit constrained transitive release.",),
            required_evidence=("Verified DependencyVulnerability record",),
            expected_output="Updated lockfile constraint resolving non-vulnerable transitive version.",
            completion_criteria=("Dependency rescan and regression suite verify compatibility.",),
            skip_consequence_template="Vulnerable transitive version remains resolved in environment.",
            complexity_tier=ImplementationComplexityTier.MODERATE,
            regression_risk_tier=RegressionRiskTier.MODERATE,
            reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.RESTORE_PREVIOUS_STATE,
            rollback_instructions_template="Remove transitive override constraint and regenerate previous lockfile.",
            rollback_verification_template="Verify dependency resolution parity.",
            validation_gate_categories=(
                PlanGateCategory.DEPENDENCY_SCAN,
                PlanGateCategory.INTEGRATION_TEST,
            ),
            default_dependency_hints=(),
            is_blocking=True,
            requires_code_modification=True,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        # ------------------------------------------------------------------
        # 4. Localized Implementation, Security Hardening & Refactoring
        # ------------------------------------------------------------------
        PlanTaskTemplate(
            template_code="TPL-IMPL-LOCALIZED-FIX",
            strategy_code="STRAT-DEF-LOCALIZED-FIX",
            task_type=PlanTaskType.IMPLEMENTATION,
            title_template="Apply localized defect correction at {target}",
            description_template=(
                "Replace unsafe construct at verified location {target} with safe deterministic equivalent "
                "(eligible for explicit Phase 7 proposal workflow subject to human approval)."
            ),
            preconditions=("Exact file/line defect coordinates verified.",),
            required_evidence=("Verified static AnalysisFinding coordinate",),
            expected_output="Safely patched localized expression preserving public API semantics.",
            completion_criteria=(
                "Change verified via Phase 7 validation/human approval or manual review.",
                "Static analysis rule no longer triggers and unit tests pass.",
            ),
            skip_consequence_template="Verified defect remains exploitable in production paths.",
            complexity_tier=ImplementationComplexityTier.LOW,
            regression_risk_tier=RegressionRiskTier.LOW,
            reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.REVERT_CHANGE,
            rollback_instructions_template="Revert localized patch using stored pre-patch SHA-256 baseline diff.",
            rollback_verification_template="Verify file hash matches pre-patch baseline.",
            validation_gate_categories=(
                PlanGateCategory.STATIC_ANALYSIS,
                PlanGateCategory.UNIT_TEST,
                PlanGateCategory.REGRESSION_TEST,
            ),
            default_dependency_hints=(),
            is_blocking=True,
            requires_code_modification=True,
            supports_phase7_proposal=True,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-IMPL-SEC-HARDENING",
            strategy_code="STRAT-SEC-HARDENING",
            task_type=PlanTaskType.IMPLEMENTATION,
            title_template="Harden unsafe security primitives on {target}",
            description_template=(
                "Replace insecure cryptographic, TLS, or execution primitives across verified call-sites on {target}."
            ),
            preconditions=("Verified security findings documented on target boundary.",),
            required_evidence=("Verified security AnalysisFinding records",),
            expected_output="Hardened implementation using safe cryptographic/execution defaults.",
            completion_criteria=("Security verification gate and integration tests pass.",),
            skip_consequence_template="Insecure primitives remain exposed across execution flows.",
            complexity_tier=ImplementationComplexityTier.MODERATE,
            regression_risk_tier=RegressionRiskTier.MODERATE,
            reversibility_tier=ReversibilityTier.MODERATELY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.REVERT_CHANGE,
            rollback_instructions_template="Revert security primitive changeset if legacy clients require compatibility.",
            rollback_verification_template="Confirm caller tests pass on reverted code.",
            requires_elevated_human_review=True,
            validation_gate_categories=(
                PlanGateCategory.STATIC_ANALYSIS,
                PlanGateCategory.INTEGRATION_TEST,
            ),
            default_dependency_hints=(),
            is_blocking=True,
            requires_code_modification=True,
            supports_phase7_proposal=True,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-VER-SECURITY-RECHECK",
            strategy_code="STRAT-SEC-HARDENING",
            task_type=PlanTaskType.SECURITY_VERIFICATION,
            title_template="Execute security verification scan for {target}",
            description_template=(
                "Re-scan modified paths on {target} with security static rules and verify safe defaults hold."
            ),
            preconditions=("Security hardening implementation completed.",),
            required_evidence=("Updated snapshot static analysis verification",),
            expected_output="Clean security scan verification with zero remaining offending findings.",
            completion_criteria=("Security scan and static analysis gates pass cleanly.",),
            skip_consequence_template="Partial or bypassed security fix could ship undetected.",
            complexity_tier=ImplementationComplexityTier.LOW,
            regression_risk_tier=RegressionRiskTier.LOW,
            reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.NOT_APPLICABLE,
            rollback_instructions_template="Read-only security verification requires no rollback.",
            rollback_verification_template="Read-only verification step; no rollback needed.",
            validation_gate_categories=(
                PlanGateCategory.SECURITY_SCAN,
                PlanGateCategory.STATIC_ANALYSIS,
            ),
            default_dependency_hints=(PlanTaskType.IMPLEMENTATION,),
            is_blocking=True,
            requires_code_modification=False,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-IMPL-BOUNDARY-VALIDATION",
            strategy_code="STRAT-SEC-INPUT-VALIDATION",
            task_type=PlanTaskType.IMPLEMENTATION,
            title_template="Enforce schema and allowlist validation at boundary {target}",
            description_template="Validate untrusted payloads strictly before passing data to inner symbols on {target}.",
            preconditions=("Verified caller entry point documented.",),
            required_evidence=("Verified finding and module caller chain",),
            expected_output="Fail-closed input validation guard at module boundary.",
            completion_criteria=("Invalid payloads rejected cleanly; valid unit/integration flows pass.",),
            skip_consequence_template="Untrusted inputs continue reaching vulnerable execution paths.",
            complexity_tier=ImplementationComplexityTier.MODERATE,
            regression_risk_tier=RegressionRiskTier.LOW,
            reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.REVERT_CHANGE,
            rollback_instructions_template="Revert boundary validation change.",
            rollback_verification_template="Run boundary caller unit tests.",
            validation_gate_categories=(
                PlanGateCategory.SECURITY_SCAN,
                PlanGateCategory.UNIT_TEST,
                PlanGateCategory.INTEGRATION_TEST,
            ),
            default_dependency_hints=(),
            is_blocking=True,
            requires_code_modification=True,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-IMPL-CONTAINMENT-SAFE",
            strategy_code="STRAT-SEC-SAFE-CONTAINMENT",
            task_type=PlanTaskType.IMPLEMENTATION,
            title_template="Add fail-closed caller guard containment on {target}",
            description_template="Enforce immediate runtime containment check isolating dangerous call paths on {target}.",
            preconditions=("Verified caller guard point identified.",),
            required_evidence=("High/critical risk exposure record",),
            expected_output="Reversible fail-closed guard reducing immediate exposure.",
            completion_criteria=("Integration and regression tests confirm fail-closed path.",),
            skip_consequence_template="Exposure remains unguarded until long-term refactor completes.",
            complexity_tier=ImplementationComplexityTier.LOW,
            regression_risk_tier=RegressionRiskTier.LOW,
            reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.REVERT_CHANGE,
            rollback_instructions_template="Remove guard diff or disable temporary containment toggle.",
            rollback_verification_template="Run caller integration tests.",
            validation_gate_categories=(
                PlanGateCategory.UNIT_TEST,
                PlanGateCategory.INTEGRATION_TEST,
            ),
            default_dependency_hints=(),
            is_blocking=False,
            requires_code_modification=True,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-IMPL-CONTAINMENT-TEMP",
            strategy_code="STRAT-MIT-TEMP-CONTAINMENT",
            task_type=PlanTaskType.CONFIGURATION,
            title_template="Configure temporary runtime mitigation guardrail for {target}",
            description_template="Apply temporary rate/allowlist/feature containment limiting exposure around {target}.",
            preconditions=("Urgent risk requires immediate boundary exposure reduction.",),
            required_evidence=("High/critical risk and downstream exposure",),
            expected_output="Configured temporary mitigation with documented expiry.",
            completion_criteria=("Mitigation config validated and integration tests pass.",),
            skip_consequence_template="Full exposure persists while permanent upgrade completes.",
            complexity_tier=ImplementationComplexityTier.LOW,
            regression_risk_tier=RegressionRiskTier.LOW,
            reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.RESTORE_PREVIOUS_STATE,
            rollback_instructions_template="Restore prior configuration guardrail state once permanent fix ships.",
            rollback_verification_template="Validate configuration parity.",
            validation_gate_categories=(
                PlanGateCategory.CONFIGURATION_VALIDATION,
                PlanGateCategory.INTEGRATION_TEST,
            ),
            default_dependency_hints=(),
            is_blocking=False,
            requires_code_modification=True,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-DES-MODULAR-SPLIT",
            strategy_code="STRAT-REFAC-MODULAR-DECOMPOSITION",
            task_type=PlanTaskType.DESIGN,
            title_template="Design cohesive helper split for {target}",
            description_template="Plan separation of overloaded multi-defect symbol on {target} into focused units.",
            preconditions=("Multi-site defect cluster verified on target symbol.",),
            required_evidence=("Verified multi-finding cluster evidence",),
            expected_output="Cohesive decomposition blueprint preserving caller interface.",
            completion_criteria=("Unit contracts verified before refactoring code.",),
            skip_consequence_template="Ad-hoc edits risk breaking shared control flow.",
            complexity_tier=ImplementationComplexityTier.MODERATE,
            regression_risk_tier=RegressionRiskTier.LOW,
            reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.NOT_APPLICABLE,
            rollback_instructions_template="Discard design note before code changes.",
            rollback_verification_template="Zero code change.",
            validation_gate_categories=(PlanGateCategory.ARCHITECTURE_CHECK,),
            default_dependency_hints=(),
            is_blocking=True,
            requires_code_modification=False,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-IMPL-REFAC-SPLIT",
            strategy_code="STRAT-REFAC-MODULAR-DECOMPOSITION",
            task_type=PlanTaskType.IMPLEMENTATION,
            title_template="Refactor overloaded symbol and remediate cluster on {target}",
            description_template="Decompose high-complexity symbol on {target} and remediate co-located defects.",
            preconditions=("Decomposition design and baseline characterization tests complete.",),
            required_evidence=("Multi-finding symbol cluster",),
            expected_output="Modular, remediated implementation passing static & regression gates.",
            completion_criteria=("Static rules, unit tests, and regression tests pass.",),
            skip_consequence_template="Structural complexity and defect cluster persist.",
            complexity_tier=ImplementationComplexityTier.HIGH,
            regression_risk_tier=RegressionRiskTier.MODERATE,
            reversibility_tier=ReversibilityTier.MODERATELY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.REVERT_CHANGE,
            rollback_instructions_template="Revert refactored module diff to pre-refactor commit.",
            rollback_verification_template="Run baseline test suite.",
            requires_elevated_human_review=True,
            validation_gate_categories=(
                PlanGateCategory.STATIC_ANALYSIS,
                PlanGateCategory.UNIT_TEST,
                PlanGateCategory.REGRESSION_TEST,
            ),
            default_dependency_hints=(PlanTaskType.DESIGN, PlanTaskType.TESTING),
            is_blocking=True,
            requires_code_modification=True,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        # ------------------------------------------------------------------
        # 5. Architectural Design & Correction
        # ------------------------------------------------------------------
        PlanTaskTemplate(
            template_code="TPL-DES-ARCH-INVERSION",
            strategy_code="STRAT-ARCH-INTERFACE-INVERSION",
            task_type=PlanTaskType.DESIGN,
            title_template="Define inverted consumer Protocol interface for {target}",
            description_template="Specify abstract interface owned by consumer layer to invert backward dependency on {target}.",
            preconditions=("Verified directional dependency violation or cycle exists.",),
            required_evidence=("Verified ArchitectureViolation or cycle edge evidence",),
            expected_output="Approved Protocol/ABC interface contract.",
            completion_criteria=("Consumer layer imports zero provider internals.",),
            skip_consequence_template="Coupling cycle persists across layers.",
            complexity_tier=ImplementationComplexityTier.MODERATE,
            regression_risk_tier=RegressionRiskTier.LOW,
            reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.NOT_APPLICABLE,
            rollback_instructions_template="Discard interface design artifact.",
            rollback_verification_template="Zero code change.",
            validation_gate_categories=(PlanGateCategory.ARCHITECTURE_CHECK,),
            default_dependency_hints=(),
            is_blocking=True,
            requires_code_modification=False,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-IMPL-ARCH-INVERSION",
            strategy_code="STRAT-ARCH-INTERFACE-INVERSION",
            task_type=PlanTaskType.IMPLEMENTATION,
            title_template="Implement dependency inversion and wire composition root for {target}",
            description_template="Introduce inverted Protocol interface and inject provider implementation on {target}.",
            preconditions=("Interface design approved and baseline tests passing.",),
            required_evidence=("Verified import edge evidence",),
            expected_output="Acyclic inverted dependency boundary.",
            completion_criteria=("Architecture check, static analysis, and integration tests pass.",),
            skip_consequence_template="Layer boundary violation remains active.",
            complexity_tier=ImplementationComplexityTier.MODERATE,
            regression_risk_tier=RegressionRiskTier.MODERATE,
            reversibility_tier=ReversibilityTier.MODERATELY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.REVERT_CHANGE,
            rollback_instructions_template="Revert Protocol introduction and restore direct imports cleanly.",
            rollback_verification_template="Verify application startup and tests pass.",
            requires_elevated_human_review=True,
            validation_gate_categories=(
                PlanGateCategory.ARCHITECTURE_CHECK,
                PlanGateCategory.STATIC_ANALYSIS,
                PlanGateCategory.INTEGRATION_TEST,
            ),
            default_dependency_hints=(PlanTaskType.DESIGN, PlanTaskType.TESTING),
            is_blocking=True,
            requires_code_modification=True,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-IMPL-CONTRACT-EXTRACT",
            strategy_code="STRAT-ARCH-CONTRACT-EXTRACTION",
            task_type=PlanTaskType.IMPLEMENTATION,
            title_template="Extract shared leaf contracts from coupled modules {target}",
            description_template="Move mutually imported DTOs/types on {target} into an acyclic shared contract module.",
            preconditions=("Verified bidirectional DTO/type coupling.",),
            required_evidence=("Verified module cycle evidence",),
            expected_output="Acyclic leaf contract module cleanly imported by peers.",
            completion_criteria=("Architecture cycle eliminated and caller tests pass.",),
            skip_consequence_template="Mutual module imports keep coupling cycle intact.",
            complexity_tier=ImplementationComplexityTier.MODERATE,
            regression_risk_tier=RegressionRiskTier.LOW,
            reversibility_tier=ReversibilityTier.MODERATELY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.REVERT_CHANGE,
            rollback_instructions_template="Inline extracted contracts back into original module.",
            rollback_verification_template="Verify imports and unit tests.",
            validation_gate_categories=(
                PlanGateCategory.ARCHITECTURE_CHECK,
                PlanGateCategory.UNIT_TEST,
                PlanGateCategory.REGRESSION_TEST,
            ),
            default_dependency_hints=(PlanTaskType.TESTING,),
            is_blocking=True,
            requires_code_modification=True,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-DES-CYCLE-DECOMPOSITION",
            strategy_code="STRAT-ARCH-CYCLE-ELIMINATION",
            task_type=PlanTaskType.DESIGN,
            title_template="Map acyclic import ordering for cycle cluster {target}",
            description_template="Identify backward import edges across cycle members in {target} to plan DAG separation.",
            preconditions=("Verified strongly connected cycle involving >= 2 modules.",),
            required_evidence=("Verified architecture cycle graph",),
            expected_output="Acyclic dependency blueprint covering cycle participants.",
            completion_criteria=("Zero backward edges remain in target import plan.",),
            skip_consequence_template="Blind file moves risk creating new transitive cycles.",
            complexity_tier=ImplementationComplexityTier.MODERATE,
            regression_risk_tier=RegressionRiskTier.LOW,
            reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.NOT_APPLICABLE,
            rollback_instructions_template="Discard architecture plan note.",
            rollback_verification_template="Read-only verification step; no rollback needed.",
            validation_gate_categories=(PlanGateCategory.ARCHITECTURE_CHECK,),
            default_dependency_hints=(),
            is_blocking=True,
            requires_code_modification=False,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-IMPL-CYCLE-ELIMINATION",
            strategy_code="STRAT-ARCH-CYCLE-ELIMINATION",
            task_type=PlanTaskType.IMPLEMENTATION,
            title_template="Refactor cycle cluster into unidirectional DAG on {target}",
            description_template="Decouple mutual module dependencies on {target} per approved DAG separation design.",
            preconditions=("DAG blueprint and characterization coverage ready.",),
            required_evidence=("Verified cycle evidence",),
            expected_output="Cycle-free module import structure.",
            completion_criteria=("Architecture analyzer confirms zero cycles across participants.",),
            skip_consequence_template="Cyclic coupling impedes modular testing and deployment.",
            complexity_tier=ImplementationComplexityTier.HIGH,
            regression_risk_tier=RegressionRiskTier.MODERATE,
            reversibility_tier=ReversibilityTier.MODERATELY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.REVERT_CHANGE,
            rollback_instructions_template="Revert module decoupling diff atomically.",
            rollback_verification_template="Verify integration tests on prior import layout.",
            requires_elevated_human_review=True,
            validation_gate_categories=(
                PlanGateCategory.ARCHITECTURE_CHECK,
                PlanGateCategory.INTEGRATION_TEST,
                PlanGateCategory.REGRESSION_TEST,
            ),
            default_dependency_hints=(PlanTaskType.DESIGN, PlanTaskType.TESTING),
            is_blocking=True,
            requires_code_modification=True,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-IMPL-BOUNDARY-SEPARATION",
            strategy_code="STRAT-ARCH-BOUNDARY-SEPARATION",
            task_type=PlanTaskType.IMPLEMENTATION,
            title_template="Route cross-layer callers through boundary facade on {target}",
            description_template="Enforce explicit layer facade access in place of direct internal imports on {target}.",
            preconditions=("Verified layer violation edge documented.",),
            required_evidence=("Verified ArchitectureViolation evidence",),
            expected_output="Layer boundary callers mediated via explicit facade.",
            completion_criteria=("Architecture boundary check passes with zero violations.",),
            skip_consequence_template="Direct internal imports continue bypassing layer policies.",
            complexity_tier=ImplementationComplexityTier.HIGH,
            regression_risk_tier=RegressionRiskTier.MODERATE,
            reversibility_tier=ReversibilityTier.MODERATELY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.REVERT_CHANGE,
            rollback_instructions_template="Revert caller facade routing changeset.",
            rollback_verification_template="Verify integration tests.",
            requires_elevated_human_review=True,
            validation_gate_categories=(
                PlanGateCategory.ARCHITECTURE_CHECK,
                PlanGateCategory.INTEGRATION_TEST,
                PlanGateCategory.REGRESSION_TEST,
            ),
            default_dependency_hints=(PlanTaskType.TESTING,),
            is_blocking=True,
            requires_code_modification=True,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        # ------------------------------------------------------------------
        # 6. Configuration, Performance, Documentation, Deployment & Monitoring
        # ------------------------------------------------------------------
        PlanTaskTemplate(
            template_code="TPL-CFG-CORRECTION",
            strategy_code="STRAT-CFG-CORRECTION",
            task_type=PlanTaskType.CONFIGURATION,
            title_template="Correct declarative configuration policy in {target}",
            description_template="Update misconfigured declarative security or CI/CD policy settings in {target}.",
            preconditions=("Verified configuration or CI/CD audit finding.",),
            required_evidence=("Verified configuration/CI finding evidence",),
            expected_output="Schema-valid hardened declarative configuration.",
            completion_criteria=("Configuration validation and integration parity checks pass.",),
            skip_consequence_template="Misconfiguration leaves deployment or security policy exposed.",
            complexity_tier=ImplementationComplexityTier.LOW,
            regression_risk_tier=RegressionRiskTier.LOW,
            reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.RESTORE_PREVIOUS_STATE,
            rollback_instructions_template="Restore prior configuration file revision.",
            rollback_verification_template="Run config schema check on restored file.",
            validation_gate_categories=(
                PlanGateCategory.CONFIGURATION_VALIDATION,
                PlanGateCategory.INTEGRATION_TEST,
            ),
            default_dependency_hints=(),
            is_blocking=True,
            requires_code_modification=True,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-IMPL-PERF-OPT",
            strategy_code="STRAT-PERF-OPTIMIZATION",
            task_type=PlanTaskType.IMPLEMENTATION,
            title_template="Optimize verified query/execution bottleneck in {target}",
            description_template="Replace N+1 or algorithmic hot path on {target} preserving exact output semantics.",
            preconditions=("Verified performance or complexity hotspot on target.",),
            required_evidence=("Verified hotspot evidence",),
            expected_output="Optimized implementation preserving deterministic behavior.",
            completion_criteria=("Unit and performance benchmark verification gates pass.",),
            skip_consequence_template="Bottleneck continues degrading latency/resource limits.",
            complexity_tier=ImplementationComplexityTier.MODERATE,
            regression_risk_tier=RegressionRiskTier.MODERATE,
            reversibility_tier=ReversibilityTier.MODERATELY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.REVERT_CHANGE,
            rollback_instructions_template="Revert optimization diff cleanly.",
            rollback_verification_template="Confirm output parity on regression tests.",
            validation_gate_categories=(
                PlanGateCategory.UNIT_TEST,
                PlanGateCategory.REGRESSION_TEST,
            ),
            default_dependency_hints=(PlanTaskType.TESTING,),
            is_blocking=True,
            requires_code_modification=True,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-VER-PERF-BENCHMARK",
            strategy_code="STRAT-PERF-OPTIMIZATION",
            task_type=PlanTaskType.PERFORMANCE_VERIFICATION,
            title_template="Verify latency and resource benchmark on {target}",
            description_template="Measure workload throughput and latency improvement after optimizing {target}.",
            preconditions=("Performance optimization task completed.",),
            required_evidence=("Baseline vs optimized benchmark measurement",),
            expected_output="Recorded latency/memory parity report.",
            completion_criteria=("Performance benchmark gate passes within regression bounds.",),
            skip_consequence_template="Optimization impact remains unmeasured.",
            complexity_tier=ImplementationComplexityTier.LOW,
            regression_risk_tier=RegressionRiskTier.LOW,
            reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.NOT_APPLICABLE,
            rollback_instructions_template="Read-only benchmark run needs no rollback.",
            rollback_verification_template="Read-only verification step; no rollback needed.",
            validation_gate_categories=(PlanGateCategory.PERFORMANCE_BENCHMARK,),
            default_dependency_hints=(PlanTaskType.IMPLEMENTATION,),
            is_blocking=True,
            requires_code_modification=False,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-IMPL-OBSERVABILITY",
            strategy_code="STRAT-OPS-OBSERVABILITY",
            task_type=PlanTaskType.IMPLEMENTATION,
            title_template="Instrument redacted boundary telemetry on {target}",
            description_template="Add structured error classification and health telemetry across {target} boundaries.",
            preconditions=("Observability gaps identified across cross-engine boundary.",),
            required_evidence=("Verified cross-engine or architectural chain evidence",),
            expected_output="Redacted structured diagnostics around failing boundaries.",
            completion_criteria=("Integration tests verify telemetry emits without secret leaks.",),
            skip_consequence_template="Runtime diagnostic blind spots persist.",
            complexity_tier=ImplementationComplexityTier.LOW,
            regression_risk_tier=RegressionRiskTier.LOW,
            reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.REVERT_CHANGE,
            rollback_instructions_template="Remove telemetry hooks cleanly.",
            rollback_verification_template="Run integration smoke check.",
            validation_gate_categories=(PlanGateCategory.INTEGRATION_TEST,),
            default_dependency_hints=(),
            is_blocking=False,
            requires_code_modification=True,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-OPS-MONITORING-WATCH",
            strategy_code="STRAT-OPS-MONITORING-POSTURE",
            task_type=PlanTaskType.POST_DEPLOYMENT_MONITORING,
            title_template="Monitor post-remediation snapshots and advisories on {target}",
            description_template=(
                "Verify subsequent repository snapshots confirm remediation resolution or alert on "
                "escalating severity/coupling for {target}."
            ),
            preconditions=("Monitoring posture established from prior decision/applied fix.",),
            required_evidence=("Applied proposal or bounded low-risk context",),
            expected_output="Clean subsequent snapshot rescan verification.",
            completion_criteria=(
                "Next ingested snapshot confirms zero recurrence on {target}.",
            ),
            skip_consequence_template="Silent regression or new CVE matches could go unnoticed.",
            complexity_tier=ImplementationComplexityTier.LOW,
            regression_risk_tier=RegressionRiskTier.LOW,
            reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.NOT_APPLICABLE,
            rollback_instructions_template="Read-only monitoring task requires no code rollback.",
            rollback_verification_template="Read-only verification step; no rollback needed.",
            validation_gate_categories=(
                PlanGateCategory.DEPLOYMENT_VERIFICATION,
                PlanGateCategory.STATIC_ANALYSIS,
            ),
            default_dependency_hints=(),
            is_blocking=False,
            requires_code_modification=False,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-DOC-GUIDELINE-ALIGNMENT",
            strategy_code="STRAT-DOC-PROCESS-CORRECTION",
            task_type=PlanTaskType.DOCUMENTATION,
            title_template="Update module contract and boundary docs for {target}",
            description_template="Document verified boundary invariants and review checklist notes for {target}.",
            preconditions=("Architectural or process gap documented alongside fix.",),
            required_evidence=("Verified boundary violation context",),
            expected_output="Updated developer documentation matching current invariants.",
            completion_criteria=("Manual documentation review confirms clarity.",),
            skip_consequence_template="Contributors may repeat undocumented boundary violations.",
            complexity_tier=ImplementationComplexityTier.LOW,
            regression_risk_tier=RegressionRiskTier.LOW,
            reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.REVERT_CHANGE,
            rollback_instructions_template="Revert documentation diff.",
            rollback_verification_template="Confirm docs build/render cleanly.",
            validation_gate_categories=(PlanGateCategory.MANUAL_VERIFICATION,),
            default_dependency_hints=(PlanTaskType.IMPLEMENTATION,),
            is_blocking=False,
            requires_code_modification=False,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
        PlanTaskTemplate(
            template_code="TPL-DEP-SAFE-ROLLOUT",
            strategy_code="STRAT-MIT-TEMP-CONTAINMENT",
            task_type=PlanTaskType.DEPLOYMENT_PREPARATION,
            title_template="Prepare controlled rollout and verification checklist for {target}",
            description_template="Document rollout sequence, feature-flag toggles, and rollback checks before deploying {target}.",
            preconditions=("Containment or remediation verification gates satisfied.",),
            required_evidence=("Validated mitigation and impact summary",),
            expected_output="Approved deployment checklist ready for release gate.",
            completion_criteria=("Deployment verification gate approved by human reviewer.",),
            skip_consequence_template="Uncoordinated rollout could impact production traffic.",
            complexity_tier=ImplementationComplexityTier.LOW,
            regression_risk_tier=RegressionRiskTier.LOW,
            reversibility_tier=ReversibilityTier.EASILY_REVERSIBLE,
            rollback_mode=TaskRollbackMode.COMPENSATING_ACTION,
            rollback_instructions_template="Execute rollout toggle disablement or staged traffic revert.",
            rollback_verification_template="Verify healthcheck and error-rate recovery.",
            requires_elevated_human_review=True,
            validation_gate_categories=(PlanGateCategory.DEPLOYMENT_VERIFICATION,),
            default_dependency_hints=(
                PlanTaskType.CONFIGURATION,
                PlanTaskType.SECURITY_VERIFICATION,
                PlanTaskType.TESTING,
            ),
            is_blocking=True,
            requires_code_modification=False,
            supports_phase7_proposal=False,
            taxonomy_version=v,
        ),
    )


class PlanTaskCatalog:
    """Immutable, versioned mapping from Phase 5.5.2 strategy codes to PlanTaskTemplates."""

    def __init__(
        self,
        templates: Iterable[PlanTaskTemplate],
        *,
        strategy_catalog: StrategyTaxonomyCatalog = DEFAULT_STRATEGY_TAXONOMY_CATALOG,
        taxonomy_version: str = DEFAULT_PLAN_TASK_CATALOG_VERSION,
    ) -> None:
        by_template: Dict[str, PlanTaskTemplate] = {}
        by_strategy: Dict[str, List[PlanTaskTemplate]] = {}
        ordered: List[PlanTaskTemplate] = []

        for tpl in sorted(
            templates,
            key=lambda t: (
                t.strategy_code,
                PLAN_TASK_TYPE_PRIORITY.get(t.task_type, 999),
                t.template_code,
            ),
        ):
            if tpl.template_code in by_template:
                raise ValueError(
                    f"Duplicate template_code '{tpl.template_code}' in PlanTaskCatalog."
                )
            if tpl.taxonomy_version != taxonomy_version:
                raise ValueError(
                    f"Template '{tpl.template_code}' version '{tpl.taxonomy_version}' "
                    f"does not match catalog version '{taxonomy_version}'."
                )
            if strategy_catalog.get(tpl.strategy_code) is None:
                raise PlanUnsupportedStrategyError(
                    f"Template '{tpl.template_code}' references unknown strategy_code '{tpl.strategy_code}'."
                )
            by_template[tpl.template_code] = tpl
            by_strategy.setdefault(tpl.strategy_code, []).append(tpl)
            ordered.append(tpl)

        self._taxonomy_version = taxonomy_version
        self._templates: Tuple[PlanTaskTemplate, ...] = tuple(ordered)
        self._by_template = MappingProxyType(by_template)
        self._by_strategy = MappingProxyType(
            {code: tuple(items) for code, items in by_strategy.items()}
        )

    @property
    def taxonomy_version(self) -> str:
        return self._taxonomy_version

    def list_templates(self) -> Tuple[PlanTaskTemplate, ...]:
        return self._templates

    def get_template(self, template_code: str) -> Optional[PlanTaskTemplate]:
        if not isinstance(template_code, str):
            return None
        return self._by_template.get(template_code.strip().upper())

    def require_template(self, template_code: str) -> PlanTaskTemplate:
        tpl = self.get_template(template_code)
        if tpl is None:
            raise PlanUnsupportedTemplateError(
                f"Unknown template_code '{template_code}' in PlanTaskCatalog v{self._taxonomy_version}."
            )
        return tpl

    def get_for_strategy(self, strategy_code: str) -> Tuple[PlanTaskTemplate, ...]:
        if not isinstance(strategy_code, str):
            return ()
        return self._by_strategy.get(strategy_code.strip().upper(), ())

    def require_for_strategy(self, strategy_code: str) -> Tuple[PlanTaskTemplate, ...]:
        items = self.get_for_strategy(strategy_code)
        if not items:
            raise PlanUnsupportedStrategyError(
                f"Unsupported strategy_code '{strategy_code}' in PlanTaskCatalog v{self._taxonomy_version}."
            )
        return items


DEFAULT_PLAN_TASK_CATALOG = PlanTaskCatalog(_build_default_templates())
