"""Deterministic Pure Remediation Plan Composer for Phase 5.5.3b.

Transforms selected Phase 5.5.2 RemediationStrategies into dependency-ordered tasks,
validation gates, conflict disclosures, and readiness-validated RemediationPlanDrafts.
Zero database, filesystem, network, or Phase 7 execution dependencies.
"""

from collections import defaultdict
from typing import Dict, List, Optional, Sequence, Set, Tuple

from backend.app.services.intelligence.decision_contracts import DecisionOutcome
from backend.app.services.intelligence.plan_conflict_detector import (
    PlanConflictDetector,
    _make_conflict,
)
from backend.app.services.intelligence.plan_contracts import (
    CODE_MODIFYING_TASK_TYPES,
    DEFAULT_PLAN_POLICY_ID,
    DEFAULT_PLAN_POLICY_VERSION,
    GateRequirementLevel,
    MAX_PLAN_EDGES,
    MAX_PLAN_GATES,
    MAX_PLAN_TASKS,
    PlanCompositionInput,
    PlanCompositionResult,
    PlanConflictRecord,
    PlanConflictSeverity,
    PlanDependencyEdge,
    PlanDependencyType,
    PlanGateCategory,
    PlanGateStatus,
    PlanScope,
    PlanStatus,
    PlanStrategyInputRef,
    PlanTaskDraft,
    PlanTaskStatus,
    PlanTaskTemplate,
    PlanTaskType,
    PlanValidationGateDraft,
    RemediationPlanDraft,
    TaskRollbackSpec,
)
from backend.app.services.intelligence.plan_dependency_graph import (
    PlanDependencyGraph,
    PlanGraphCycleError,
    PlanGraphReferenceError,
)
from backend.app.services.intelligence.plan_identity import (
    build_gate_key,
    build_plan_family_key,
    build_plan_key,
    build_task_key,
    derive_gate_id,
    derive_plan_id,
    derive_task_id,
)
from backend.app.services.intelligence.plan_readiness_validator import (
    PlanReadinessReport,
    PlanReadinessValidator,
)
from backend.app.services.intelligence.plan_task_catalog import (
    DEFAULT_PLAN_TASK_CATALOG,
    PlanTaskCatalog,
    PlanUnsupportedStrategyError,
)
from backend.app.services.intelligence.strategy_contracts import (
    ImplementationComplexityTier,
    RegressionRiskTier,
    ReversibilityTier,
    StrategyPhase7Compatibility,
)

_COMPLEXITY_ORDER = {
    ImplementationComplexityTier.LOW: 0,
    ImplementationComplexityTier.MODERATE: 1,
    ImplementationComplexityTier.HIGH: 2,
    ImplementationComplexityTier.VERY_HIGH: 3,
}
_RISK_ORDER = {
    RegressionRiskTier.LOW: 0,
    RegressionRiskTier.MODERATE: 1,
    RegressionRiskTier.HIGH: 2,
}
_REVERSIBILITY_STRONGER = {
    ReversibilityTier.EASILY_REVERSIBLE: 0,
    ReversibilityTier.MODERATELY_REVERSIBLE: 1,
    ReversibilityTier.HARD_TO_REVERSE: 2,
}
_GATE_LEVEL_STRONGER = {
    GateRequirementLevel.REQUIRED: 0,
    GateRequirementLevel.CONDITIONAL: 1,
    GateRequirementLevel.RECOMMENDED: 2,
    GateRequirementLevel.UNAVAILABLE: 3,
}

_GATE_TITLES: Dict[PlanGateCategory, Tuple[str, str]] = {
    PlanGateCategory.UNIT_TEST: (
        "Unit Test Verification",
        "Execute deterministic unit tests verifying targeted symbol behavior.",
    ),
    PlanGateCategory.INTEGRATION_TEST: (
        "Integration Contract Verification",
        "Execute cross-module integration tests covering affected callers.",
    ),
    PlanGateCategory.REGRESSION_TEST: (
        "Regression Suite Verification",
        "Confirm downstream callers exhibit zero behavioral regressions.",
    ),
    PlanGateCategory.STATIC_ANALYSIS: (
        "Static Analysis Re-check",
        "Re-run static analysis rules confirming offending defect no longer fires.",
    ),
    PlanGateCategory.SECURITY_SCAN: (
        "Security Rule & Hardening Verification",
        "Verify security findings and boundary protections cleanly pass.",
    ),
    PlanGateCategory.DEPENDENCY_SCAN: (
        "Dependency & Advisory Rescan",
        "Re-scan package manifests and lockfiles to confirm advisory resolution.",
    ),
    PlanGateCategory.PERFORMANCE_BENCHMARK: (
        "Performance Benchmark Verification",
        "Verify latency and resource usage remain within acceptable baseline bounds.",
    ),
    PlanGateCategory.ARCHITECTURE_CHECK: (
        "Architecture Boundary & Cycle Check",
        "Re-run architecture analyzer verifying cycle elimination and layer compliance.",
    ),
    PlanGateCategory.CONFIGURATION_VALIDATION: (
        "Configuration Schema Validation",
        "Validate modified configuration files against schema and policy rules.",
    ),
    PlanGateCategory.DEPLOYMENT_VERIFICATION: (
        "Deployment & Monitoring Verification",
        "Confirm post-change snapshots and health telemetry remain clean.",
    ),
    PlanGateCategory.MANUAL_VERIFICATION: (
        "Manual Engineering Sign-off",
        "Human reviewer inspects evidence, trade-offs, and rollback readiness.",
    ),
}


class _MutableTaskBucket:
    """Accumulator safely merging genuinely equivalent task expansions before freezing."""

    def __init__(
        self,
        *,
        task_key: str,
        task_id: str,
        template: PlanTaskTemplate,
        consolidation_key: str,
        target_component: str,
        target_file_path: Optional[str],
    ) -> None:
        self.task_key = task_key
        self.task_id = task_id
        self.template = template
        self.consolidation_key = consolidation_key
        self.target_component = target_component
        self.target_file_path = target_file_path
        self.linked_strategy_ids: List[str] = []
        self.strategy_codes: List[str] = []
        self.decision_ids: List[str] = []
        self.decision_outcomes: List[str] = []
        self.root_cause_ids: List[str] = []
        self.evidence_ids: List[str] = []
        self.preconditions: List[str] = list(template.preconditions)
        self.completion_criteria: List[str] = []
        self.risk_considerations: List[str] = []
        self.is_blocking = template.is_blocking
        self.complexity_tier = template.complexity_tier
        self.regression_risk_tier = template.regression_risk_tier
        self.reversibility_tier = template.reversibility_tier
        self.requires_elevated_review = template.requires_elevated_human_review
        self.compatible_p7_rules: List[str] = []
        self.existing_p7_prop_count = 0
        self.existing_p7_prop_ids: List[str] = []

    def add_contribution(
        self,
        *,
        strat: PlanStrategyInputRef,
        target_label: str,
    ) -> None:
        if strat.strategy_id not in self.linked_strategy_ids:
            self.linked_strategy_ids.append(strat.strategy_id)
        if strat.strategy_code not in self.strategy_codes:
            self.strategy_codes.append(strat.strategy_code)
        if strat.engineering_decision_id not in self.decision_ids:
            self.decision_ids.append(strat.engineering_decision_id)
        if strat.decision_outcome not in self.decision_outcomes:
            self.decision_outcomes.append(strat.decision_outcome)
        if strat.root_cause_candidate_id and strat.root_cause_candidate_id not in self.root_cause_ids:
            self.root_cause_ids.append(strat.root_cause_candidate_id)
        for ev in strat.supporting_evidence_ids:
            if ev not in self.evidence_ids:
                self.evidence_ids.append(ev)

        for cc in self.template.completion_criteria:
            rendered = cc.format(target=target_label)
            if rendered not in self.completion_criteria:
                self.completion_criteria.append(rendered)

        if strat.phase7_compatibility.has_compatible_rule:
            for r in strat.phase7_compatibility.compatible_rule_ids:
                if r not in self.compatible_p7_rules:
                    self.compatible_p7_rules.append(r)
        if strat.phase7_compatibility.existing_proposal_count > 0:
            self.existing_p7_prop_count += strat.phase7_compatibility.existing_proposal_count
            for pid in strat.phase7_compatibility.existing_proposal_ids:
                if pid not in self.existing_p7_prop_ids:
                    self.existing_p7_prop_ids.append(pid)

        self.is_blocking = self.is_blocking or self.template.is_blocking


class PlanComposer:
    """Pure, deterministic composition engine transforming selected strategies into a validated plan."""

    POLICY_ID = DEFAULT_PLAN_POLICY_ID
    POLICY_VERSION = DEFAULT_PLAN_POLICY_VERSION

    @classmethod
    def compose(
        cls,
        inp: PlanCompositionInput,
        *,
        task_catalog: PlanTaskCatalog = DEFAULT_PLAN_TASK_CATALOG,
    ) -> Tuple[PlanCompositionResult, PlanReadinessReport]:
        """Compose selected RemediationStrategies into a deterministic, readiness-evaluated RemediationPlanDraft."""
        plan_family_key = build_plan_family_key(
            repository_id=inp.repository_id,
            snapshot_id=inp.snapshot_id,
            plan_scope=inp.plan_scope,
            engineering_decision_ids=inp.engineering_decision_ids,
            selected_strategy_ids=inp.selected_strategy_ids,
            policy_id=inp.policy_id,
            policy_version=inp.policy_version,
        )
        plan_key = build_plan_key(
            plan_family_key=plan_family_key,
            plan_revision=inp.plan_revision,
        )
        plan_id = derive_plan_id(
            repository_id=inp.repository_id,
            snapshot_id=inp.snapshot_id,
            plan_key=plan_key,
        )

        ordered_strats = tuple(sorted(inp.strategies, key=lambda s: s.strategy_id))
        decision_outcomes = tuple(
            dict.fromkeys(s.decision_outcome for s in ordered_strats)
        )

        # 1. Pre-composition Strategy Conflict Detection
        strategy_conflicts = list(
            PlanConflictDetector.detect_strategy_conflicts(
                ordered_strats, plan_scope=inp.plan_scope
            )
        )

        # 2. Decision Posture Gate: 'no_action' never builds corrective tasks
        if all(o == DecisionOutcome.NO_ACTION.value for o in decision_outcomes):
            strategy_conflicts.append(
                _make_conflict(
                    conflict_category="strategy",
                    conflict_code="CONFLICT_NO_ACTION_POSTURE",
                    severity=PlanConflictSeverity.BLOCKING,
                    involved_strategy_ids=[s.strategy_id for s in ordered_strats],
                    involved_decision_ids=inp.engineering_decision_ids,
                    explanation="Upstream EngineeringDecision outcome is 'no_action'; corrective remediation planning is forbidden.",
                    suggested_resolution="Close or monitor the finding rather than creating a remediation plan.",
                )
            )
            blocked_draft = cls._build_blocked_draft(
                inp=inp,
                plan_id=plan_id,
                plan_family_key=plan_family_key,
                plan_key=plan_key,
                decision_outcomes=decision_outcomes,
                conflicts=tuple(strategy_conflicts),
                catalog_version=task_catalog.taxonomy_version,
                summary="Plan blocked: decision posture 'no_action' prohibits corrective planning.",
            )
            report = PlanReadinessValidator.validate(blocked_draft, strategies=ordered_strats)
            result = PlanCompositionResult(
                plan=blocked_draft,
                policy_id=inp.policy_id,
                policy_version=inp.policy_version,
                task_catalog_version=task_catalog.taxonomy_version,
                summary_reason=report.summary,
            )
            return result, report

        # 3. Expand strategies into safely consolidated task buckets
        buckets: Dict[str, _MutableTaskBucket] = {}
        extra_conflicts: List[PlanConflictRecord] = list(strategy_conflicts)
        contributing_strategies_by_task: Dict[str, List[PlanStrategyInputRef]] = defaultdict(list)

        for strat in ordered_strats:
            try:
                templates = task_catalog.require_for_strategy(strat.strategy_code)
            except PlanUnsupportedStrategyError as exc:
                extra_conflicts.append(
                    _make_conflict(
                        conflict_category="strategy",
                        conflict_code="CONFLICT_UNSUPPORTED_STRATEGY_CODE",
                        severity=PlanConflictSeverity.BLOCKING,
                        involved_strategy_ids=(strat.strategy_id,),
                        involved_decision_ids=(strat.engineering_decision_id,),
                        explanation=str(exc),
                        evidence_ids=strat.supporting_evidence_ids,
                        suggested_resolution="Register verified task template(s) for this strategy code or reject the strategy.",
                    )
                )
                continue

            filtered_templates = cls._filter_templates_by_decision_posture(
                templates=templates,
                decision_outcome=strat.decision_outcome,
            )
            if not filtered_templates:
                continue

            target_comp, target_file = cls._resolve_target_scope(strat)

            for tpl in filtered_templates:
                # Consolidation key binds exact template_code + normalized target scope + decision outcome posture
                # so genuinely equivalent tasks consolidate while distinct scopes/outcomes remain separate!
                cons_scope = f"{target_comp.lower()}|{tpl.template_code.lower()}|{(target_file or '').lower()}"
                tkey = build_task_key(
                    plan_key=plan_key,
                    task_type=tpl.task_type,
                    consolidation_key=cons_scope,
                )
                if tkey not in buckets:
                    tid = derive_task_id(plan_key=plan_key, task_key=tkey)
                    buckets[tkey] = _MutableTaskBucket(
                        task_key=tkey,
                        task_id=tid,
                        template=tpl,
                        consolidation_key=cons_scope,
                        target_component=target_comp,
                        target_file_path=target_file,
                    )
                buckets[tkey].add_contribution(strat=strat, target_label=target_comp)
                if strat not in contributing_strategies_by_task[tkey]:
                    contributing_strategies_by_task[tkey].append(strat)

        # 4. Strict Bounded Composition Limit (MAX_PLAN_TASKS = 40): NEVER silently truncate!
        if len(buckets) > MAX_PLAN_TASKS:
            responsible_strats = sorted({s.strategy_id for s in ordered_strats})
            extra_conflicts.append(
                _make_conflict(
                    conflict_category="task",
                    conflict_code="CONFLICT_TASK_LIMIT_EXCEEDED",
                    severity=PlanConflictSeverity.BLOCKING,
                    involved_strategy_ids=responsible_strats,
                    involved_decision_ids=inp.engineering_decision_ids,
                    explanation=(
                        f"Task expansion produced {len(buckets)} tasks across {len(responsible_strats)} strategies, "
                        f"exceeding MAX_PLAN_TASKS={MAX_PLAN_TASKS}. Refusing silent truncation."
                    ),
                    suggested_resolution=(
                        "Split this bundle into narrower single-decision or subsystem-scoped plans."
                    ),
                )
            )
            blocked_draft = cls._build_blocked_draft(
                inp=inp,
                plan_id=plan_id,
                plan_family_key=plan_family_key,
                plan_key=plan_key,
                decision_outcomes=decision_outcomes,
                conflicts=tuple(extra_conflicts),
                catalog_version=task_catalog.taxonomy_version,
                summary=(
                    f"Plan blocked: task count ({len(buckets)}) exceeded MAX_PLAN_TASKS={MAX_PLAN_TASKS}."
                ),
            )
            report = PlanReadinessValidator.validate(blocked_draft, strategies=ordered_strats)
            return (
                PlanCompositionResult(
                    plan=blocked_draft,
                    policy_id=inp.policy_id,
                    policy_version=inp.policy_version,
                    task_catalog_version=task_catalog.taxonomy_version,
                    summary_reason=report.summary,
                ),
                report,
            )

        # 5. Build Explicit Dependency Edges (intra-strategy + cross-strategy ordering rules)
        ordered_buckets = [buckets[k] for k in sorted(buckets.keys())]
        edges = cls._build_dependency_edges(
            buckets=ordered_buckets,
            strategies_by_task=contributing_strategies_by_task,
        )

        # Populate depends_on_task_keys directly from edges per task
        deps_by_downstream: Dict[str, List[str]] = defaultdict(list)
        for edge in edges:
            deps_by_downstream[edge.downstream_task_key].append(edge.upstream_task_key)

        # 6. Build Consolidated Validation Gates (never marked 'passed' on creation!)
        gates, gate_keys_by_task = cls._build_validation_gates(
            plan_key=plan_key,
            buckets=ordered_buckets,
            strategies_by_task=contributing_strategies_by_task,
            generation_context=inp.generation_context,
        )

        # Bounded edge / gate safeguards: NEVER crash with unhandled ValidationError or silently truncate!
        if len(edges) > MAX_PLAN_EDGES or len(gates) > MAX_PLAN_GATES:
            responsible_strats = sorted({s.strategy_id for s in ordered_strats})
            if len(edges) > MAX_PLAN_EDGES:
                extra_conflicts.append(
                    _make_conflict(
                        conflict_category="dependency",
                        conflict_code="CONFLICT_EDGE_LIMIT_EXCEEDED",
                        severity=PlanConflictSeverity.BLOCKING,
                        involved_strategy_ids=responsible_strats,
                        involved_decision_ids=inp.engineering_decision_ids,
                        explanation=(
                            f"Dependency expansion produced {len(edges)} edges, exceeding MAX_PLAN_EDGES={MAX_PLAN_EDGES}."
                        ),
                        suggested_resolution="Split selected strategies into smaller focused plans.",
                    )
                )
            if len(gates) > MAX_PLAN_GATES:
                extra_conflicts.append(
                    _make_conflict(
                        conflict_category="validation",
                        conflict_code="CONFLICT_GATE_LIMIT_EXCEEDED",
                        severity=PlanConflictSeverity.BLOCKING,
                        involved_strategy_ids=responsible_strats,
                        involved_decision_ids=inp.engineering_decision_ids,
                        explanation=(
                            f"Gate expansion produced {len(gates)} validation gates, exceeding MAX_PLAN_GATES={MAX_PLAN_GATES}."
                        ),
                        suggested_resolution="Split selected strategies into smaller focused plans.",
                    )
                )
            blocked_draft = cls._build_blocked_draft(
                inp=inp,
                plan_id=plan_id,
                plan_family_key=plan_family_key,
                plan_key=plan_key,
                decision_outcomes=decision_outcomes,
                conflicts=tuple(extra_conflicts),
                catalog_version=task_catalog.taxonomy_version,
                summary=(
                    f"Plan blocked: expanded edges ({len(edges)}) or gates ({len(gates)}) exceeded bounded limits."
                ),
            )
            report = PlanReadinessValidator.validate(blocked_draft, strategies=ordered_strats)
            return (
                PlanCompositionResult(
                    plan=blocked_draft,
                    policy_id=inp.policy_id,
                    policy_version=inp.policy_version,
                    task_catalog_version=task_catalog.taxonomy_version,
                    summary_reason=report.summary,
                ),
                report,
            )

        # 7. Freeze Pre-Graph Task Drafts
        pre_tasks: List[PlanTaskDraft] = []
        for b in ordered_buckets:
            tpl = b.template
            target_label = b.target_component
            consolidation_notes: Tuple[str, ...] = ()
            if len(b.linked_strategy_ids) > 1:
                consolidation_notes = (
                    f"Consolidated equivalent '{tpl.template_code}' for target '{target_label}' "
                    f"across {len(b.linked_strategy_ids)} strategies ({', '.join(sorted(b.strategy_codes))}).",
                )

            p7_compat = StrategyPhase7Compatibility(
                has_compatible_rule=tpl.supports_phase7_proposal and bool(b.compatible_p7_rules),
                compatible_rule_ids=tuple(sorted(b.compatible_p7_rules)) if tpl.supports_phase7_proposal else (),
                existing_proposal_count=b.existing_p7_prop_count,
                existing_proposal_ids=tuple(sorted(b.existing_p7_prop_ids)[:50]),
                notes=(
                    "Read-only Phase 7 compatibility metadata on task; explicit user invocation required for proposals."
                ),
            )

            rollback_spec = TaskRollbackSpec(
                reversibility_tier=b.reversibility_tier,
                rollback_mode=tpl.rollback_mode,
                recovery_instructions=tpl.rollback_instructions_template.format(target=target_label),
                verification_after_rollback=tpl.rollback_verification_template.format(target=target_label),
                irreversible_consequences=(
                    ("Structural or major API change may break external consumers if reverted independently.",)
                    if b.reversibility_tier == ReversibilityTier.HARD_TO_REVERSE
                    or tpl.rollback_mode.value == "irreversible"
                    else ()
                ),
                requires_elevated_human_review=b.requires_elevated_review
                or b.reversibility_tier == ReversibilityTier.HARD_TO_REVERSE,
            )

            risk_notes = list(b.risk_considerations)
            if not risk_notes:
                risk_notes.append(
                    f"Task regression_risk='{b.regression_risk_tier.value}', reversibility='{b.reversibility_tier.value}'."
                )

            pre_tasks.append(
                PlanTaskDraft(
                    id=b.task_id,
                    plan_key=plan_key,
                    task_key=b.task_key,
                    repository_id=inp.repository_id,
                    snapshot_id=inp.snapshot_id,
                    task_type=tpl.task_type,
                    status=PlanTaskStatus.PENDING,
                    template_code=tpl.template_code,
                    consolidation_key=b.consolidation_key,
                    title=tpl.title_template.format(target=target_label),
                    description=tpl.description_template.format(target=target_label),
                    target_component=target_label,
                    target_file_path=b.target_file_path,
                    linked_strategy_ids=tuple(sorted(b.linked_strategy_ids)),
                    engineering_decision_ids=tuple(sorted(b.decision_ids)),
                    root_cause_candidate_ids=tuple(sorted(b.root_cause_ids)),
                    supporting_evidence_ids=tuple(sorted(b.evidence_ids)),
                    preconditions=tuple(b.preconditions),
                    expected_output=tpl.expected_output,
                    completion_criteria=tuple(b.completion_criteria),
                    skip_consequence_explanation=tpl.skip_consequence_template.format(target=target_label),
                    risk_considerations=tuple(risk_notes),
                    complexity_tier=b.complexity_tier,
                    regression_risk_tier=b.regression_risk_tier,
                    reversibility_tier=b.reversibility_tier,
                    rollback_spec=rollback_spec,
                    validation_gate_keys=tuple(sorted(gate_keys_by_task.get(b.task_key, ()))),
                    depends_on_task_keys=tuple(sorted(deps_by_downstream.get(b.task_key, ()))),
                    consolidation_reasons=consolidation_notes,
                    is_blocking=b.is_blocking,
                    phase7_compatibility=p7_compat,
                )
            )

        # 8. DAG Validation & Topological Ordering via PlanDependencyGraph
        dag_waves: Tuple[Tuple[str, ...], ...] = ()
        ordered_tasks: Tuple[PlanTaskDraft, ...] = tuple(pre_tasks)
        validated_edges: Tuple[PlanDependencyEdge, ...] = tuple(edges)

        if pre_tasks:
            try:
                graph_res = PlanDependencyGraph.validate_and_order(
                    pre_tasks, edges, expected_plan_key=plan_key
                )
                task_lookup = {t.task_key: t for t in pre_tasks}
                reordered: List[PlanTaskDraft] = []
                for seq_idx, tk in enumerate(graph_res.ordered_task_keys):
                    t = task_lookup[tk]
                    reordered.append(
                        t.model_copy(
                            update={
                                "sequence_order": seq_idx,
                                "dag_wave": graph_res.task_waves[tk],
                            }
                        )
                    )
                ordered_tasks = tuple(reordered)
                dag_waves = graph_res.parallel_groups
                validated_edges = graph_res.validated_edges
            except (PlanGraphCycleError, PlanGraphReferenceError) as exc:
                extra_conflicts.append(
                    _make_conflict(
                        conflict_category="dependency",
                        conflict_code="CONFLICT_DEPENDENCY_CYCLE"
                        if isinstance(exc, PlanGraphCycleError)
                        else "CONFLICT_INVALID_DEPENDENCY_REF",
                        severity=PlanConflictSeverity.BLOCKING,
                        involved_strategy_ids=inp.selected_strategy_ids,
                        involved_decision_ids=inp.engineering_decision_ids,
                        involved_task_keys=getattr(exc, "cycle_path", ()),
                        explanation=str(exc),
                        suggested_resolution="Break cyclic task prerequisites cleanly.",
                    )
                )

        scope_label = "Single-Decision" if inp.plan_scope == PlanScope.SINGLE_DECISION else "Snapshot-Bundle"
        title = (
            f"{scope_label} Remediation Plan (rev {inp.plan_revision}): "
            f"{len(ordered_tasks)} task(s) from {len(ordered_strats)} strategy(ies)"
        )
        summary = (
            f"Composed deterministically across {len(ordered_strats)} selected strategy(ies) covering "
            f"{len(inp.engineering_decision_ids)} decision(s) into {len(ordered_tasks)} ordered task(s) "
            f"and {len(gates)} validation gate(s)."
        )

        # 9. Initial Draft -> Full Conflict Detection -> Readiness Validator
        initial_draft = RemediationPlanDraft(
            id=plan_id,
            plan_family_key=plan_family_key,
            plan_key=plan_key,
            plan_revision=inp.plan_revision,
            repository_id=inp.repository_id,
            snapshot_id=inp.snapshot_id,
            plan_scope=inp.plan_scope,
            engineering_decision_ids=tuple(sorted(set(inp.engineering_decision_ids))),
            selected_strategy_ids=tuple(sorted(set(inp.selected_strategy_ids))),
            decision_outcomes=decision_outcomes,
            status=PlanStatus.DRAFT,
            title=title,
            summary=summary,
            tasks=ordered_tasks,
            dependency_edges=validated_edges,
            validation_gates=gates,
            conflicts=tuple(extra_conflicts),
            dag_waves=dag_waves,
            policy_id=inp.policy_id,
            policy_version=inp.policy_version,
            task_catalog_version=task_catalog.taxonomy_version,
            actor_id=inp.actor.actor_id,
            actor_type=inp.actor.actor_type,
        )

        all_conflicts = PlanConflictDetector.detect_plan_conflicts(
            initial_draft,
            strategies=ordered_strats,
            pre_existing_conflicts=extra_conflicts,
        )
        draft_with_conflicts = initial_draft.model_copy(update={"conflicts": all_conflicts})
        readiness = PlanReadinessValidator.validate(draft_with_conflicts, strategies=ordered_strats)
        final_draft = draft_with_conflicts.model_copy(
            update={"status": readiness.recommended_status}
        )

        result = PlanCompositionResult(
            plan=final_draft,
            policy_id=inp.policy_id,
            policy_version=inp.policy_version,
            task_catalog_version=task_catalog.taxonomy_version,
            summary_reason=readiness.summary,
        )
        return result, readiness

    # ------------------------------------------------------------------
    # Composition Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _filter_templates_by_decision_posture(
        *,
        templates: Sequence[PlanTaskTemplate],
        decision_outcome: str,
    ) -> Tuple[PlanTaskTemplate, ...]:
        if decision_outcome == DecisionOutcome.NO_ACTION.value:
            return ()
        if decision_outcome == DecisionOutcome.INSUFFICIENT_EVIDENCE.value:
            return tuple(
                t
                for t in templates
                if t.task_type in (PlanTaskType.EVIDENCE_COLLECTION, PlanTaskType.INVESTIGATION)
            )
        if decision_outcome == DecisionOutcome.INVESTIGATION_REQUIRED.value:
            return tuple(
                t
                for t in templates
                if t.task_type
                in (
                    PlanTaskType.INVESTIGATION,
                    PlanTaskType.EVIDENCE_COLLECTION,
                    PlanTaskType.TESTING,
                )
                and t.task_type not in CODE_MODIFYING_TASK_TYPES
            )
        if decision_outcome == DecisionOutcome.MONITOR.value:
            return tuple(
                t
                for t in templates
                if t.task_type not in CODE_MODIFYING_TASK_TYPES
            )
        return tuple(templates)

    @staticmethod
    def _resolve_target_scope(strat: PlanStrategyInputRef) -> Tuple[str, Optional[str]]:
        if strat.affected_packages and strat.strategy_code.startswith("STRAT-DEP-"):
            pkg = ", ".join(sorted(set(strat.affected_packages)))
            manifest = strat.affected_files[0] if strat.affected_files else None
            return pkg, manifest
        if strat.affected_files:
            files_sorted = sorted(set(strat.affected_files))
            return (", ".join(files_sorted[:3]), files_sorted[0])
        if strat.affected_modules:
            mods_sorted = sorted(set(strat.affected_modules))
            return (", ".join(mods_sorted[:3]), None)
        if strat.affected_packages:
            return (", ".join(sorted(set(strat.affected_packages))[:3]), None)
        return ("repository-scope", None)

    @staticmethod
    def _build_dependency_edges(
        *,
        buckets: Sequence[_MutableTaskBucket],
        strategies_by_task: Dict[str, List[PlanStrategyInputRef]],
    ) -> List[PlanDependencyEdge]:
        edges_map: Dict[Tuple[str, str], PlanDependencyEdge] = {}

        def _add_edge(u_key: str, v_key: str, dtype: PlanDependencyType, rationale: str) -> None:
            if u_key == v_key:
                return
            pair = (u_key, v_key)
            if pair not in edges_map:
                edges_map[pair] = PlanDependencyEdge(
                    upstream_task_key=u_key,
                    downstream_task_key=v_key,
                    dependency_type=dtype,
                    rationale=rationale,
                )

        # Index buckets cleanly for prerequisite lookup
        for i, up_b in enumerate(buckets):
            for j, dn_b in enumerate(buckets):
                if i == j:
                    continue
                up_strats = set(up_b.linked_strategy_ids)
                dn_strats = set(dn_b.linked_strategy_ids)
                up_decs = set(up_b.decision_ids)
                dn_decs = set(dn_b.decision_ids)
                shared_scope = bool(up_strats & dn_strats) or bool(up_decs & dn_decs) or (
                    up_b.target_component == dn_b.target_component
                )
                if not shared_scope:
                    continue

                # Rule A: Intra/cross template default_dependency_hints (e.g. DESIGN -> IMPL, DEP_PREP -> CALLER_ADAPT)
                if up_b.template.task_type in dn_b.template.default_dependency_hints:
                    # Characterization tests precede changes; regression tests follow changes!
                    if up_b.template.template_code == "TPL-TEST-REGRESSION-EXPANSION" and dn_b.template.task_type in CODE_MODIFYING_TASK_TYPES:
                        continue
                    if dn_b.template.template_code == "TPL-TEST-CHARACTERIZATION" and up_b.template.task_type in CODE_MODIFYING_TASK_TYPES:
                        continue
                    _add_edge(
                        up_b.task_key,
                        dn_b.task_key,
                        PlanDependencyType.BLOCKING,
                        f"'{up_b.template.task_type.value}' prerequisite required before '{dn_b.template.task_type.value}'.",
                    )

                # Rule B: Investigation / Evidence Collection precedes any Design or Code-Modifying work
                if up_b.template.task_type in (
                    PlanTaskType.INVESTIGATION,
                    PlanTaskType.EVIDENCE_COLLECTION,
                ) and (
                    dn_b.template.task_type == PlanTaskType.DESIGN
                    or dn_b.template.task_type in CODE_MODIFYING_TASK_TYPES
                ):
                    _add_edge(
                        up_b.task_key,
                        dn_b.task_key,
                        PlanDependencyType.BLOCKING,
                        "Investigation/evidence gathering must complete before designing or changing code.",
                    )

                # Rule C: Characterization tests precede code modifications (except independent containment!)
                if (
                    up_b.template.template_code == "TPL-TEST-CHARACTERIZATION"
                    and dn_b.template.task_type in CODE_MODIFYING_TASK_TYPES
                    and dn_b.template.template_code not in ("TPL-IMPL-CONTAINMENT-SAFE", "TPL-IMPL-CONTAINMENT-TEMP")
                ):
                    _add_edge(
                        up_b.task_key,
                        dn_b.task_key,
                        PlanDependencyType.BLOCKING,
                        "Baseline characterization tests must establish contract parity prior to code modification.",
                    )

                # Rule D: Overlapping file coordinate ordering (structural refactoring before localized patch)
                if (
                    up_b.template.template_code
                    in (
                        "TPL-IMPL-REFAC-SPLIT",
                        "TPL-IMPL-ARCH-INVERSION",
                        "TPL-IMPL-CONTRACT-EXTRACT",
                        "TPL-IMPL-CYCLE-ELIMINATION",
                    )
                    and dn_b.template.template_code == "TPL-IMPL-LOCALIZED-FIX"
                    and up_b.target_file_path
                    and up_b.target_file_path == dn_b.target_file_path
                ):
                    _add_edge(
                        up_b.task_key,
                        dn_b.task_key,
                        PlanDependencyType.BLOCKING,
                        f"Structural refactor on '{up_b.target_file_path}' precedes localized line patching.",
                    )

                # Rule E: Code changes precede post-change verification, docs, deployment prep & monitoring
                if up_b.template.task_type in CODE_MODIFYING_TASK_TYPES and dn_b.template.task_type in (
                    PlanTaskType.SECURITY_VERIFICATION,
                    PlanTaskType.PERFORMANCE_VERIFICATION,
                    PlanTaskType.DOCUMENTATION,
                    PlanTaskType.DEPLOYMENT_PREPARATION,
                    PlanTaskType.POST_DEPLOYMENT_MONITORING,
                ):
                    if up_b.template.task_type == PlanTaskType.DEPLOYMENT_PREPARATION:
                        continue
                    _add_edge(
                        up_b.task_key,
                        dn_b.task_key,
                        PlanDependencyType.BLOCKING,
                        f"Modification '{up_b.template.template_code}' precedes '{dn_b.template.task_type.value}'.",
                    )

                # Rule F: Post-change Testing & Verification precede Deployment Preparation & Monitoring
                if up_b.template.task_type in (
                    PlanTaskType.TESTING,
                    PlanTaskType.SECURITY_VERIFICATION,
                    PlanTaskType.PERFORMANCE_VERIFICATION,
                ) and up_b.template.template_code != "TPL-TEST-CHARACTERIZATION" and dn_b.template.task_type in (
                    PlanTaskType.DEPLOYMENT_PREPARATION,
                    PlanTaskType.POST_DEPLOYMENT_MONITORING,
                ):
                    _add_edge(
                        up_b.task_key,
                        dn_b.task_key,
                        PlanDependencyType.BLOCKING,
                        f"Verification '{up_b.template.template_code}' precedes rollout/monitoring.",
                    )

        return sorted(
            edges_map.values(),
            key=lambda e: (e.upstream_task_key, e.downstream_task_key, e.dependency_type.value),
        )

    @staticmethod
    def _build_validation_gates(
        *,
        plan_key: str,
        buckets: Sequence[_MutableTaskBucket],
        strategies_by_task: Dict[str, List[PlanStrategyInputRef]],
        generation_context: Dict[str, object],
    ) -> Tuple[Tuple[PlanValidationGateDraft, ...], Dict[str, Tuple[str, ...]]]:
        unavailable_tools = {
            str(x).strip().lower()
            for x in (generation_context.get("unavailable_gate_categories") or ())
            if x
        }
        gate_acc: Dict[str, Dict[str, object]] = {}
        gate_keys_by_task: Dict[str, List[str]] = defaultdict(list)

        for b in buckets:
            check_target = b.target_file_path or b.target_component
            categories = list(b.template.validation_gate_categories)
            if not categories and b.template.requires_code_modification:
                categories.append(PlanGateCategory.UNIT_TEST)

            for cat in categories:
                req_level = (
                    GateRequirementLevel.REQUIRED
                    if (
                        b.template.requires_code_modification
                        or b.template.task_type in CODE_MODIFYING_TASK_TYPES
                        or b.template.task_type
                        in (
                            PlanTaskType.INVESTIGATION,
                            PlanTaskType.EVIDENCE_COLLECTION,
                            PlanTaskType.TESTING,
                            PlanTaskType.SECURITY_VERIFICATION,
                            PlanTaskType.PERFORMANCE_VERIFICATION,
                        )
                    )
                    else GateRequirementLevel.RECOMMENDED
                )
                init_status = PlanGateStatus.PENDING
                unavail_reason = None
                if cat.value in unavailable_tools:
                    req_level = GateRequirementLevel.UNAVAILABLE
                    init_status = PlanGateStatus.UNAVAILABLE
                    unavail_reason = f"Required toolchain for '{cat.value}' is unavailable in snapshot context."

                gkey = build_gate_key(
                    plan_key=plan_key,
                    gate_category=cat,
                    check_target=check_target,
                    task_key=b.task_key,
                )
                if gkey not in gate_keys_by_task[b.task_key]:
                    gate_keys_by_task[b.task_key].append(gkey)

                if gkey not in gate_acc:
                    title_base, desc_base = _GATE_TITLES.get(
                        cat, (cat.value.replace("_", " ").title(), f"Run {cat.value} checks.")
                    )
                    gate_acc[gkey] = {
                        "id": derive_gate_id(plan_key=plan_key, gate_key=gkey),
                        "gate_key": gkey,
                        "gate_category": cat,
                        "requirement_level": req_level,
                        "initial_status": init_status,
                        "title": f"{title_base} ({check_target})",
                        "description": f"{desc_base} Target: {check_target}.",
                        "check_target": check_target,
                        "failure_behavior": (
                            "block_downstream" if b.is_blocking else "block_completion"
                        ),
                        "associated_task_keys": [b.task_key],
                        "supporting_evidence_ids": list(b.evidence_ids),
                        "triggering_conditions": (),
                        "unavailable_reason": unavail_reason,
                    }
                else:
                    # Consolidate equivalent gate preserving strongest requirement_level & all evidence
                    rec = gate_acc[gkey]
                    existing_lvl = rec["requirement_level"]
                    if _GATE_LEVEL_STRONGER[req_level] < _GATE_LEVEL_STRONGER[existing_lvl]:  # type: ignore[index]
                        rec["requirement_level"] = req_level
                        rec["initial_status"] = init_status
                    ev_set = set(rec["supporting_evidence_ids"])  # type: ignore[arg-type]
                    ev_set.update(b.evidence_ids)
                    rec["supporting_evidence_ids"] = sorted(ev_set)

            # Attach conditional downstream integration gate when strategy touches multiple files
            strats_for_task = strategies_by_task.get(b.task_key, ())
            touches_multi_files = any(len(s.affected_files) > 1 or len(s.affected_modules) > 1 for s in strats_for_task)
            if (
                b.template.requires_code_modification
                and touches_multi_files
                and PlanGateCategory.INTEGRATION_TEST not in categories
            ):
                cond_cat = PlanGateCategory.INTEGRATION_TEST
                cgkey = build_gate_key(
                    plan_key=plan_key,
                    gate_category=cond_cat,
                    check_target=check_target,
                    task_key=b.task_key,
                )
                if cgkey not in gate_keys_by_task[b.task_key]:
                    gate_keys_by_task[b.task_key].append(cgkey)
                if cgkey not in gate_acc:
                    gate_acc[cgkey] = {
                        "id": derive_gate_id(plan_key=plan_key, gate_key=cgkey),
                        "gate_key": cgkey,
                        "gate_category": cond_cat,
                        "requirement_level": GateRequirementLevel.CONDITIONAL,
                        "initial_status": PlanGateStatus.PENDING,
                        "title": f"Conditional Integration Verification ({check_target})",
                        "description": f"Cross-module integration verification triggered by multi-file impact on {check_target}.",
                        "check_target": check_target,
                        "failure_behavior": "block_completion",
                        "associated_task_keys": [b.task_key],
                        "supporting_evidence_ids": list(b.evidence_ids),
                        "triggering_conditions": (
                            "Triggered because strategy spans multiple files or downstream modules.",
                        ),
                        "unavailable_reason": None,
                    }

        frozen_gates = tuple(
            PlanValidationGateDraft(
                id=str(v["id"]),
                gate_key=str(v["gate_key"]),
                gate_category=v["gate_category"],  # type: ignore[arg-type]
                requirement_level=v["requirement_level"],  # type: ignore[arg-type]
                initial_status=v["initial_status"],  # type: ignore[arg-type]
                title=str(v["title"]),
                description=str(v["description"]),
                check_target=str(v["check_target"]),
                failure_behavior=str(v["failure_behavior"]),
                associated_task_keys=tuple(sorted(v["associated_task_keys"])),  # type: ignore[arg-type]
                supporting_evidence_ids=tuple(sorted(set(v["supporting_evidence_ids"]))),  # type: ignore[arg-type]
                triggering_conditions=tuple(v["triggering_conditions"]),  # type: ignore[arg-type]
                unavailable_reason=v["unavailable_reason"],  # type: ignore[arg-type]
            )
            for _, v in sorted(gate_acc.items(), key=lambda kv: kv[0])
        )
        return frozen_gates, {k: tuple(v) for k, v in gate_keys_by_task.items()}

    @staticmethod
    def _build_blocked_draft(
        *,
        inp: PlanCompositionInput,
        plan_id: str,
        plan_family_key: str,
        plan_key: str,
        decision_outcomes: Tuple[str, ...],
        conflicts: Tuple[PlanConflictRecord, ...],
        catalog_version: str,
        summary: str,
    ) -> RemediationPlanDraft:
        return RemediationPlanDraft(
            id=plan_id,
            plan_family_key=plan_family_key,
            plan_key=plan_key,
            plan_revision=inp.plan_revision,
            repository_id=inp.repository_id,
            snapshot_id=inp.snapshot_id,
            plan_scope=inp.plan_scope,
            engineering_decision_ids=tuple(sorted(set(inp.engineering_decision_ids))),
            selected_strategy_ids=tuple(sorted(set(inp.selected_strategy_ids))),
            decision_outcomes=decision_outcomes,
            status=PlanStatus.BLOCKED,
            title=f"Blocked Remediation Plan (rev {inp.plan_revision})",
            summary=summary,
            tasks=(),
            dependency_edges=(),
            validation_gates=(),
            conflicts=conflicts,
            dag_waves=(),
            policy_id=inp.policy_id,
            policy_version=inp.policy_version,
            task_catalog_version=catalog_version,
            actor_id=inp.actor.actor_id,
            actor_type=inp.actor.actor_type,
        )
