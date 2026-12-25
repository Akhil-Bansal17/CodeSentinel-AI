"""Pure domain contracts, enums, and immutable DTOs for Phase 5.5.2a Remediation Strategy."""

from enum import Enum
from typing import Any, Dict, FrozenSet, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.app.services.intelligence.decision_contracts import ExistingRemediationContext

DEFAULT_STRATEGY_POLICY_ID = "strategy_policy"
DEFAULT_STRATEGY_POLICY_VERSION = "1.0.0"
DEFAULT_STRATEGY_TAXONOMY_VERSION = "1.0.0"

MAX_EVIDENCE_REFS = 200
MAX_COMPONENT_REFS = 250
MAX_TEXT_ITEMS = 50
MAX_VALIDATION_REQS = 20
MAX_STRATEGY_CANDIDATES = 5
MAX_ALTERNATIVES_RECORDS = 10


class StrategyCategory(str, Enum):
    """Controlled classification of remediation, investigation, and operational strategies."""

    DIRECT_DEFECT_CORRECTION = "direct_defect_correction"
    ARCHITECTURAL_CORRECTION = "architectural_correction"
    DEPENDENCY_UPGRADE_OR_REPLACEMENT = "dependency_upgrade_or_replacement"
    SECURITY_HARDENING = "security_hardening"
    PERFORMANCE_OPTIMIZATION = "performance_optimization"
    CONFIGURATION_CORRECTION = "configuration_correction"
    REFACTORING = "refactoring"
    TEST_COVERAGE_IMPROVEMENT = "test_coverage_improvement"
    OBSERVABILITY_IMPROVEMENT = "observability_improvement"
    DOCUMENTATION_OR_PROCESS_CORRECTION = "documentation_or_process_correction"
    RISK_MITIGATION_OR_CONTAINMENT = "risk_mitigation_or_containment"
    INVESTIGATION_BEFORE_CORRECTION = "investigation_before_correction"
    MONITORING_POSTURE = "monitoring_posture"


class StrategyEligibilityTier(str, Enum):
    """Epistemic classification distinguishing supported approaches from unsafe or blocked ones."""

    EVIDENCE_SUPPORTED = "evidence_supported"
    PLAUSIBLE_UNVERIFIED = "plausible_unverified"
    INVESTIGATION_FIRST = "investigation_first"
    REJECTED_UNSAFE_OR_UNSUPPORTED = "rejected_unsafe_or_unsupported"


class StrategySelectionStatus(str, Enum):
    """Selection posture prepared for downstream Phase 5.5.2b/5.5.3 workflows."""

    RECOMMENDED = "recommended"
    CANDIDATE = "candidate"
    SELECTED = "selected"
    REJECTED_BY_ACTOR = "rejected_by_actor"
    NOT_RECOMMENDED = "not_recommended"


class StrategyStatus(str, Enum):
    """Persistence lifecycle state for stored strategies in later subphases."""

    ACTIVE = "active"
    SUPERSEDED = "superseded"
    OBSOLETE = "obsolete"


class TechnicalSuitabilityTier(str, Enum):
    """Qualitative technical fit assessment."""

    HIGH = "high"
    MODERATE = "moderate"
    LOW = "low"
    UNSUITABLE = "unsuitable"


class ImplementationComplexityTier(str, Enum):
    """Qualitative implementation effort and coordination complexity."""

    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"
    VERY_HIGH = "very_high"


class RegressionRiskTier(str, Enum):
    """Qualitative likelihood and breadth of unintended regressions."""

    LOW = "low"
    MODERATE = "moderate"
    HIGH = "high"


class ReversibilityTier(str, Enum):
    """Qualitative ease of reverting the remediation approach."""

    EASILY_REVERSIBLE = "easily_reversible"
    MODERATELY_REVERSIBLE = "moderately_reversible"
    HARD_TO_REVERSE = "hard_to_reverse"


class StrategyConfidenceTier(str, Enum):
    """Qualitative epistemic confidence band separated from risk magnitude."""

    HIGH = "high"
    MODERATE = "moderate"
    LOW = "low"


class StrategyScopeTier(str, Enum):
    """Expected engineering blast/change boundary of the strategy."""

    LINE = "line"
    SYMBOL = "symbol"
    FILE = "file"
    MODULE = "module"
    SUBSYSTEM = "subsystem"
    REPOSITORY = "repository"


class StrategyActorContext(BaseModel):
    """Trusted internal execution actor context compatible with future RBAC layers."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    actor_id: str = Field(default="system:strategy_engine", min_length=1, max_length=128)
    actor_type: str = Field(default="system", min_length=1, max_length=32)

    @classmethod
    def system_default(cls) -> "StrategyActorContext":
        return cls(actor_id="system:strategy_engine", actor_type="system")


class StrategyTaxonomyEntry(BaseModel):
    """Immutable versioned taxonomy definition describing a strategy pattern and its safety gates."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    strategy_code: str = Field(..., min_length=3, max_length=64)
    category: StrategyCategory
    title: str = Field(..., min_length=3, max_length=256)
    technical_description: str = Field(..., min_length=10, max_length=2000)
    preconditions: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_TEXT_ITEMS)
    applicable_root_cause_types: Tuple[str, ...] = Field(default_factory=tuple)
    applicable_decision_outcomes: Tuple[str, ...] = Field(default_factory=tuple)
    required_evidence: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_TEXT_ITEMS)
    architectural_constraints: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_TEXT_ITEMS)
    expected_validation_gates: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_VALIDATION_REQS)
    expected_scope: StrategyScopeTier
    typical_complexity: ImplementationComplexityTier
    typical_regression_risk: RegressionRiskTier
    reversibility: ReversibilityTier
    requires_code_modification: bool = True
    compatible_phase7_rule_ids: Tuple[str, ...] = Field(default_factory=tuple)
    mutually_exclusive_family: str = Field(default="general", min_length=1, max_length=64)
    taxonomy_version: str = Field(default=DEFAULT_STRATEGY_TAXONOMY_VERSION, min_length=1, max_length=32)

    @field_validator("strategy_code")
    @classmethod
    def _validate_code(cls, v: str) -> str:
        cleaned = v.strip().upper()
        if not cleaned or " " in cleaned:
            raise ValueError("strategy_code must be non-empty and contain no spaces.")
        return cleaned


class StrategyPhase7Compatibility(BaseModel):
    """Read-only Phase 7 capability summary; never grants execution or approval authority."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    has_compatible_rule: bool = False
    compatible_rule_ids: Tuple[str, ...] = Field(default_factory=tuple, max_length=20)
    existing_proposal_count: int = Field(default=0, ge=0)
    existing_proposal_ids: Tuple[str, ...] = Field(default_factory=tuple, max_length=50)
    applied_proposal_count: int = Field(default=0, ge=0)
    validation_failed_count: int = Field(default=0, ge=0)
    stale_count: int = Field(default=0, ge=0)
    execution_authorized: Literal[False] = False
    requires_human_approval: Literal[True] = True
    notes: str = (
        "Read-only Phase 7 rule compatibility metadata; strategy evaluation never creates, "
        "validates, approves, or applies code patches."
    )


class StrategyValidationRequirement(BaseModel):
    """Concrete verification gate required before and after applying a strategy."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    requirement_id: str = Field(..., min_length=1, max_length=64)
    check_category: str = Field(..., min_length=1, max_length=48)
    title: str = Field(..., min_length=3, max_length=256)
    description: str = Field(..., min_length=5, max_length=1000)
    mandatory: bool = True
    validation_completed: Literal[False] = False


class StrategyEvaluationDimension(BaseModel):
    """Structured ordinal evaluation across one engineering dimension."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    dimension_name: str = Field(..., min_length=1, max_length=64)
    tier: str = Field(..., min_length=1, max_length=32)
    summary: str = Field(..., min_length=5, max_length=1000)
    factors: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_TEXT_ITEMS)
    limitations: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_TEXT_ITEMS)


class StrategyEvaluationContext(BaseModel):
    """Compact snapshot of verified vs inferred impact and architectural context."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    verified_direct_components: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_COMPONENT_REFS)
    verified_indirect_components: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_COMPONENT_REFS)
    inferred_or_unverified_reach_components: Tuple[str, ...] = Field(
        default_factory=tuple, max_length=MAX_COMPONENT_REFS
    )
    contextual_components: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_COMPONENT_REFS)
    affected_files: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_COMPONENT_REFS)
    affected_modules: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_COMPONENT_REFS)
    affected_symbols: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_COMPONENT_REFS)
    affected_packages: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_COMPONENT_REFS)
    dependency_context: Dict[str, Any] = Field(default_factory=dict)
    architecture_context: Dict[str, Any] = Field(default_factory=dict)
    phase7_compatibility: StrategyPhase7Compatibility = Field(
        default_factory=StrategyPhase7Compatibility
    )


class StrategyEvaluationExplanation(BaseModel):
    """Structured explanation separating recommendation rationale, trade-offs, and gaps."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    primary_rationale: str = Field(..., min_length=5, max_length=2000)
    root_cause_alignment: str = Field(..., min_length=5, max_length=1500)
    tradeoff_summary: str = Field(..., min_length=5, max_length=1500)
    uncertainty_notes: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_TEXT_ITEMS)
    evaluation_classification: str = Field(..., min_length=1, max_length=64)


class StrategyAlternativeRecord(BaseModel):
    """JSON-compatible record for competing viable or explicitly rejected alternative approaches."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    candidate_strategy_code: str = Field(..., min_length=1, max_length=64)
    strategy_category: StrategyCategory
    rejection_classification: str = Field(..., min_length=1, max_length=64)
    is_viable_candidate: bool = False
    selection_group_key: str = Field(..., min_length=1, max_length=128)
    title: str = Field(..., min_length=1, max_length=256)
    reason: str = Field(..., min_length=5, max_length=1500)
    supporting_evidence_ids: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_EVIDENCE_REFS)
    contradicting_evidence_ids: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_EVIDENCE_REFS)
    unsatisfied_preconditions: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_TEXT_ITEMS)
    conditions_to_become_viable: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_TEXT_ITEMS)
    relative_tradeoffs: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_TEXT_ITEMS)


class StrategyEvaluationInput(BaseModel):
    """Pure, database-free input bundle mapping Phases 5.1-5.5.1 artifacts into StrategyEvaluator."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    repository_id: str = Field(..., min_length=1, max_length=36)
    snapshot_id: str = Field(..., min_length=1, max_length=36)
    intelligence_run_id: Optional[str] = Field(default=None, max_length=36)

    engineering_decision_id: str = Field(..., min_length=1, max_length=36)
    decision_outcome: str = Field(..., min_length=1, max_length=32)
    decision_confidence_score: float = Field(ge=0.0, le=1.0)
    decision_confidence_tier: str = Field(..., min_length=1, max_length=16)
    decision_missing_information: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_TEXT_ITEMS)
    decision_uncertainty_factors: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_TEXT_ITEMS)

    root_cause_candidate_id: str = Field(..., min_length=1, max_length=36)
    candidate_type: str = Field(..., min_length=1, max_length=64)
    candidate_title: str = Field(..., min_length=1, max_length=512)
    verification_status: str = Field(..., min_length=1, max_length=32)
    rca_confidence_score: float = Field(ge=0.0, le=1.0)
    competing_hypotheses_count: int = Field(default=0, ge=0)
    has_strong_or_plausible_alternative: bool = False

    supporting_evidence_ids: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_EVIDENCE_REFS)
    contradicting_evidence_ids: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_EVIDENCE_REFS)
    provenance_verified_count: int = Field(default=0, ge=0)
    provenance_total_count: int = Field(default=0, ge=0)

    risk_assessment_id: Optional[str] = Field(default=None, max_length=36)
    risk_tier: Optional[str] = Field(default=None, max_length=16)
    risk_magnitude_score: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    risk_confidence_score: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    source_max_severity: Optional[str] = Field(default=None, max_length=16)
    unknown_risk_factors: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_TEXT_ITEMS)

    has_impact_assessment: bool = False
    impact_analysis_id: Optional[str] = Field(default=None, max_length=36)
    verified_direct_components: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_COMPONENT_REFS)
    verified_indirect_components: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_COMPONENT_REFS)
    inferred_or_unverified_reach_components: Tuple[str, ...] = Field(
        default_factory=tuple, max_length=MAX_COMPONENT_REFS
    )
    contextual_components: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_COMPONENT_REFS)
    affected_files: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_COMPONENT_REFS)
    affected_modules: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_COMPONENT_REFS)
    affected_symbols: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_COMPONENT_REFS)
    affected_packages: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_COMPONENT_REFS)

    # Structured evidence flags derived from upstream engines (never fabricated in strategy layer)
    finding_rule_ids: Tuple[str, ...] = Field(default_factory=tuple, max_length=50)
    has_advisory_fixed_version: bool = False
    advisory_fixed_version_hint: Optional[str] = Field(default=None, max_length=128)
    has_breaking_major_upgrade_signal: bool = False
    has_verified_architecture_cycle: bool = False
    has_verified_architecture_edges: bool = False
    has_multi_site_defect_cluster: bool = False
    has_config_signal: bool = False
    has_performance_signal: bool = False
    has_test_coverage_data: bool = False

    remediation_context: ExistingRemediationContext = Field(
        default_factory=ExistingRemediationContext
    )


class RemediationStrategyDraft(BaseModel):
    """Immutable evaluated strategy candidate or rejected strategy record."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(..., min_length=1, max_length=36)
    strategy_key: str = Field(..., min_length=64, max_length=64)
    repository_id: str = Field(..., min_length=1, max_length=36)
    snapshot_id: str = Field(..., min_length=1, max_length=36)
    engineering_decision_id: str = Field(..., min_length=1, max_length=36)
    root_cause_candidate_id: str = Field(..., min_length=1, max_length=36)
    impact_analysis_id: Optional[str] = Field(default=None, max_length=36)
    risk_assessment_id: Optional[str] = Field(default=None, max_length=36)
    intelligence_run_id: Optional[str] = Field(default=None, max_length=36)

    strategy_code: str = Field(..., min_length=3, max_length=64)
    strategy_category: StrategyCategory
    eligibility_tier: StrategyEligibilityTier
    status: StrategyStatus = StrategyStatus.ACTIVE
    selection_status: StrategySelectionStatus = StrategySelectionStatus.CANDIDATE
    selection_group_key: str = Field(..., min_length=1, max_length=128)
    is_primary_recommendation: bool = False
    recommendation_rank: int = Field(default=0, ge=0)
    requires_code_modification: bool = True

    scope_tier: StrategyScopeTier
    suitability_tier: TechnicalSuitabilityTier
    complexity_tier: ImplementationComplexityTier
    regression_risk_tier: RegressionRiskTier
    reversibility_tier: ReversibilityTier
    confidence_score: float = Field(ge=0.0, le=1.0)
    confidence_tier: StrategyConfidenceTier

    title: str = Field(..., min_length=3, max_length=512)
    technical_description: str = Field(..., min_length=5, max_length=3000)
    proposed_approach: str = Field(..., min_length=5, max_length=3000)
    expected_outcome: str = Field(..., min_length=5, max_length=1500)

    evaluation_dimensions: Tuple[StrategyEvaluationDimension, ...] = Field(default_factory=tuple)
    evaluation_explanation: StrategyEvaluationExplanation
    evaluation_context: StrategyEvaluationContext

    supporting_evidence_ids: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_EVIDENCE_REFS)
    contradicting_evidence_ids: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_EVIDENCE_REFS)
    assumptions: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_TEXT_ITEMS)
    preconditions: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_TEXT_ITEMS)
    technical_risks: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_TEXT_ITEMS)
    uncertainty_factors: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_TEXT_ITEMS)
    missing_information: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_TEXT_ITEMS)
    validation_requirements: Tuple[StrategyValidationRequirement, ...] = Field(
        default_factory=tuple, max_length=MAX_VALIDATION_REQS
    )
    alternative_strategies: Tuple[StrategyAlternativeRecord, ...] = Field(
        default_factory=tuple, max_length=MAX_ALTERNATIVES_RECORDS
    )
    rejection_explanation: Optional[str] = Field(default=None, max_length=1500)

    policy_id: str = Field(default=DEFAULT_STRATEGY_POLICY_ID, min_length=1, max_length=64)
    policy_version: str = Field(default=DEFAULT_STRATEGY_POLICY_VERSION, min_length=1, max_length=32)
    taxonomy_version: str = Field(default=DEFAULT_STRATEGY_TAXONOMY_VERSION, min_length=1, max_length=32)
    actor_id: str = Field(default="system:strategy_engine", min_length=1, max_length=128)
    actor_type: str = Field(default="system", min_length=1, max_length=32)
    execution_authorized: Literal[False] = False

    @field_validator("id")
    @classmethod
    def _validate_id_non_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Strategy ID must not be blank.")
        return v


class StrategyExecutionResult(BaseModel):
    """Deterministic output returned by StrategyEvaluator.evaluate."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    repository_id: str = Field(..., min_length=1, max_length=36)
    snapshot_id: str = Field(..., min_length=1, max_length=36)
    engineering_decision_id: str = Field(..., min_length=1, max_length=36)
    decision_outcome: str = Field(..., min_length=1, max_length=32)
    root_cause_candidate_id: str = Field(..., min_length=1, max_length=36)
    policy_id: str
    policy_version: str
    taxonomy_version: str
    viable_strategies: Tuple[RemediationStrategyDraft, ...] = Field(
        default_factory=tuple, max_length=MAX_STRATEGY_CANDIDATES
    )
    rejected_strategies: Tuple[RemediationStrategyDraft, ...] = Field(
        default_factory=tuple, max_length=MAX_STRATEGY_CANDIDATES
    )
    alternatives_considered: Tuple[StrategyAlternativeRecord, ...] = Field(
        default_factory=tuple, max_length=MAX_ALTERNATIVES_RECORDS
    )
    unsupported_taxonomy_gaps: Tuple[str, ...] = Field(
        default_factory=tuple, max_length=MAX_TEXT_ITEMS
    )
    selection_groups: Tuple[str, ...] = Field(default_factory=tuple, max_length=MAX_STRATEGY_CANDIDATES)
    summary_reason: str = Field(..., min_length=5, max_length=1500)


ACTIONABLE_CONCRETE_GAP_PREFIXES: FrozenSet[str] = frozenset(
    {
        "impact analysis record is unavailable",
        "dependency",
        "lockfile",
        "manifest",
        "ast",
        "import",
        "severity",
        "advisory",
        "symbol",
        "parser",
        "snapshot",
        "coverage",
    }
)
