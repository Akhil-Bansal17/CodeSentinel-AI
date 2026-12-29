"""Deterministic Plan Conflict Detector for Phase 5.5.3b (Pure Domain Logic)."""

from collections import defaultdict
import hashlib
from typing import Dict, List, Optional, Sequence, Set, Tuple

from backend.app.services.intelligence.decision_contracts import DecisionOutcome
from backend.app.services.intelligence.plan_contracts import (
    CODE_MODIFYING_TASK_TYPES,
    GateRequirementLevel,
    PlanConflictRecord,
    PlanConflictSeverity,
    PlanDependencyEdge,
    PlanDependencyType,
    PlanGateStatus,
    PlanScope,
    PlanStrategyInputRef,
    PlanTaskDraft,
    PlanTaskType,
    PlanValidationGateDraft,
    RemediationPlanDraft,
)
from backend.app.services.intelligence.plan_dependency_graph import (
    PlanDependencyGraph,
    PlanGraphCycleError,
    PlanGraphReferenceError,
)
from backend.app.services.intelligence.strategy_contracts import StrategyCategory

_SEVERITY_ORDER: Dict[PlanConflictSeverity, int] = {
    PlanConflictSeverity.BLOCKING: 0,
    PlanConflictSeverity.WARNING: 1,
    PlanConflictSeverity.INFORMATIONAL: 2,
}

_DEP_UPGRADE_CODES = frozenset(
    {
        "STRAT-DEP-TARGETED-UPGRADE",
        "STRAT-DEP-MAJOR-MIGRATION",
        "STRAT-DEP-TRANSITIVE-CONSTRAINT",
    }
)
_DEP_REPLACE_CODE = "STRAT-DEP-REPLACEMENT"

_ARCH_STRUCTURAL_CODES = frozenset(
    {
        "STRAT-ARCH-INTERFACE-INVERSION",
        "STRAT-ARCH-CONTRACT-EXTRACTION",
        "STRAT-ARCH-CYCLE-ELIMINATION",
        "STRAT-ARCH-BOUNDARY-SEPARATION",
        "STRAT-REFAC-MODULAR-DECOMPOSITION",
    }
)


def build_conflict_key(
    *,
    conflict_category: str,
    conflict_code: str,
    severity: PlanConflictSeverity,
    involved_strategy_ids: Sequence[str],
    involved_task_keys: Sequence[str] = (),
    involved_gate_keys: Sequence[str] = (),
    target_component: Optional[str] = None,
) -> str:
    """Build deterministic SHA-256 identity key for a PlanConflictRecord."""
    payload = "|".join(
        [
            "plan-conflict-v1",
            conflict_category.strip().lower(),
            conflict_code.strip().upper(),
            severity.value,
            ",".join(sorted({s.strip() for s in involved_strategy_ids if s and s.strip()})),
            ",".join(sorted({t.strip() for t in involved_task_keys if t and t.strip()})),
            ",".join(sorted({g.strip() for g in involved_gate_keys if g and g.strip()})),
            (target_component or "").strip().lower(),
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _make_conflict(
    *,
    conflict_category: str,
    conflict_code: str,
    severity: PlanConflictSeverity,
    involved_strategy_ids: Sequence[str],
    involved_decision_ids: Sequence[str] = (),
    involved_task_keys: Sequence[str] = (),
    involved_gate_keys: Sequence[str] = (),
    target_component: Optional[str] = None,
    explanation: str,
    evidence_ids: Sequence[str] = (),
    suggested_resolution: str,
) -> PlanConflictRecord:
    strats = tuple(sorted({s for s in involved_strategy_ids if s}))
    decs = tuple(sorted({d for d in involved_decision_ids if d}))
    tasks = tuple(sorted({t for t in involved_task_keys if t}))
    gates = tuple(sorted({g for g in involved_gate_keys if g}))
    evs = tuple(sorted({e for e in evidence_ids if e}))
    ckey = build_conflict_key(
        conflict_category=conflict_category,
        conflict_code=conflict_code,
        severity=severity,
        involved_strategy_ids=strats,
        involved_task_keys=tasks,
        involved_gate_keys=gates,
        target_component=target_component,
    )
    return PlanConflictRecord(
        conflict_key=ckey,
        conflict_category=conflict_category,
        conflict_code=conflict_code,
        severity=severity,
        involved_strategy_ids=strats,
        involved_decision_ids=decs,
        involved_task_keys=tasks,
        involved_gate_keys=gates,
        target_component=target_component,
        explanation=explanation,
        evidence_ids=evs,
        suggested_resolution=suggested_resolution,
    )


class PlanConflictDetector:
    """Pure, deterministic conflict detector covering strategy, task, dependency, and validation conflicts."""

    @classmethod
    def detect_strategy_conflicts(
        cls,
        strategies: Sequence[PlanStrategyInputRef],
        *,
        plan_scope: PlanScope = PlanScope.SINGLE_DECISION,
    ) -> Tuple[PlanConflictRecord, ...]:
        """Inspect selected strategies for mutual exclusions, contradictory approaches, and overlapping edits."""
        conflicts: List[PlanConflictRecord] = []
        if not strategies:
            return ()

        # 1. Mutually exclusive group collisions: >= 2 strategies sharing (decision_id, selection_group_key)
        by_group: Dict[Tuple[str, str], List[PlanStrategyInputRef]] = defaultdict(list)
        for s in strategies:
            by_group[(s.engineering_decision_id, s.selection_group_key)].append(s)

        for (dec_id, grp_key), group_strats in sorted(by_group.items()):
            if len(group_strats) > 1:
                conflicts.append(
                    _make_conflict(
                        conflict_category="strategy",
                        conflict_code="CONFLICT_MUTUALLY_EXCLUSIVE_STRATEGIES",
                        severity=PlanConflictSeverity.BLOCKING,
                        involved_strategy_ids=[s.strategy_id for s in group_strats],
                        involved_decision_ids=[dec_id],
                        explanation=(
                            f"Multiple strategies ({', '.join(sorted(s.strategy_code for s in group_strats))}) share "
                            f"mutually exclusive selection group '{grp_key}' on decision '{dec_id}'."
                        ),
                        evidence_ids=[ev for s in group_strats for ev in s.supporting_evidence_ids],
                        suggested_resolution="Supersede or reject all but one strategy within this selection group.",
                    )
                )

        # 2. Cross-strategy pairwise compatibility checks
        ordered = sorted(strategies, key=lambda s: s.strategy_id)
        for i in range(len(ordered)):
            for j in range(i + 1, len(ordered)):
                s1, s2 = ordered[i], ordered[j]
                shared_pkgs = sorted(set(s1.affected_packages) & set(s2.affected_packages))
                shared_files = sorted(set(s1.affected_files) & set(s2.affected_files))
                shared_decs = sorted({s1.engineering_decision_id, s2.engineering_decision_id})
                shared_evs = sorted(set(s1.supporting_evidence_ids) | set(s2.supporting_evidence_ids))

                # 2a. Package-level incompatibility: upgrading vs replacing the same dependency
                codes = {s1.strategy_code, s2.strategy_code}
                if (
                    (_DEP_REPLACE_CODE in codes)
                    and (codes & _DEP_UPGRADE_CODES)
                    and (shared_pkgs or s1.engineering_decision_id == s2.engineering_decision_id)
                ):
                    pkg_label = ", ".join(shared_pkgs) if shared_pkgs else "shared dependency surface"
                    conflicts.append(
                        _make_conflict(
                            conflict_category="strategy",
                            conflict_code="CONFLICT_PACKAGE_STRATEGY_INCOMPATIBLE",
                            severity=PlanConflictSeverity.BLOCKING,
                            involved_strategy_ids=[s1.strategy_id, s2.strategy_id],
                            involved_decision_ids=shared_decs,
                            target_component=pkg_label,
                            explanation=(
                                f"Strategies '{s1.strategy_code}' and '{s2.strategy_code}' specify contradictory "
                                f"dependency approaches (upgrade/pin vs replacement) on {pkg_label}."
                            ),
                            evidence_ids=shared_evs,
                            suggested_resolution=(
                                "Keep only one dependency resolution path for the affected package(s)."
                            ),
                        )
                    )

                # 2b. Incompatible posture on same decision or overlapping target: monitoring/no-action vs mutating change
                non_mut_postures = {
                    DecisionOutcome.MONITOR.value,
                    DecisionOutcome.NO_ACTION.value,
                    DecisionOutcome.INSUFFICIENT_EVIDENCE.value,
                }
                if (
                    s1.engineering_decision_id == s2.engineering_decision_id
                    or shared_files
                    or shared_pkgs
                ) and (
                    (s1.decision_outcome in non_mut_postures and s2.requires_code_modification)
                    or (s2.decision_outcome in non_mut_postures and s1.requires_code_modification)
                    or (
                        {s1.strategy_category, s2.strategy_category}
                        & {StrategyCategory.MONITORING_POSTURE}
                        and (s1.requires_code_modification or s2.requires_code_modification)
                    )
                ):
                    conflicts.append(
                        _make_conflict(
                            conflict_category="strategy",
                            conflict_code="CONFLICT_CONTRADICTORY_POSTURE",
                            severity=PlanConflictSeverity.BLOCKING,
                            involved_strategy_ids=[s1.strategy_id, s2.strategy_id],
                            involved_decision_ids=shared_decs,
                            explanation=(
                                f"Non-invasive posture/strategy '{s1.strategy_code}' conflicts with code-modifying "
                                f"strategy '{s2.strategy_code}' on decision '{s1.engineering_decision_id}'."
                            ),
                            evidence_ids=shared_evs,
                            suggested_resolution="Align both strategies to either monitoring-only or verified corrective remediation.",
                        )
                    )

                # 2c. Contradictory target state: localized direct patch vs structural file refactor on same file
                if (
                    shared_files
                    and "STRAT-DEF-LOCALIZED-FIX" in codes
                    and (codes & _ARCH_STRUCTURAL_CODES)
                ):
                    conflicts.append(
                        _make_conflict(
                            conflict_category="strategy",
                            conflict_code="CONFLICT_OVERLAPPING_FILE_SCOPE",
                            severity=PlanConflictSeverity.WARNING,
                            involved_strategy_ids=[s1.strategy_id, s2.strategy_id],
                            involved_decision_ids=shared_decs,
                            target_component=", ".join(shared_files),
                            explanation=(
                                f"Localized patch ('STRAT-DEF-LOCALIZED-FIX') and structural refactor target overlapping "
                                f"file(s) ({', '.join(shared_files)}); tasks must be sequenced with refactoring first."
                            ),
                            evidence_ids=shared_evs,
                            suggested_resolution=(
                                "Sequence structural refactoring before localized line-level patching and re-validate coordinates."
                            ),
                        )
                    )

                # 2d. Informational note when composing across multiple decisions in snapshot_bundle scope
                if (
                    plan_scope == PlanScope.SNAPSHOT_BUNDLE
                    and s1.engineering_decision_id != s2.engineering_decision_id
                    and (shared_files or shared_pkgs)
                ):
                    overlap_lbl = ", ".join(shared_files or shared_pkgs)
                    conflicts.append(
                        _make_conflict(
                            conflict_category="strategy",
                            conflict_code="INFO_CROSS_DECISION_SHARED_COMPONENT",
                            severity=PlanConflictSeverity.INFORMATIONAL,
                            involved_strategy_ids=[s1.strategy_id, s2.strategy_id],
                            involved_decision_ids=shared_decs,
                            target_component=overlap_lbl,
                            explanation=(
                                f"Snapshot bundle combines strategies from multiple decisions targeting shared "
                                f"component(s) ({overlap_lbl}); ordering and regression consolidation applied."
                            ),
                            evidence_ids=shared_evs,
                            suggested_resolution="Review consolidated cross-decision waves before plan approval.",
                        )
                    )

        return cls._dedup_and_sort(conflicts)

    @classmethod
    def detect_plan_conflicts(
        cls,
        plan: RemediationPlanDraft,
        *,
        strategies: Sequence[PlanStrategyInputRef] = (),
        pre_existing_conflicts: Sequence[PlanConflictRecord] = (),
    ) -> Tuple[PlanConflictRecord, ...]:
        """Run full deterministic conflict analysis across strategies, tasks, DAG edges, and gates."""
        conflicts: List[PlanConflictRecord] = list(pre_existing_conflicts)
        if strategies:
            conflicts.extend(
                cls.detect_strategy_conflicts(strategies, plan_scope=plan.plan_scope)
            )

        task_map: Dict[str, PlanTaskDraft] = {t.task_key: t for t in plan.tasks}
        all_strat_ids = tuple(plan.selected_strategy_ids)

        # ------------------------------------------------------------------
        # Task-level conflicts (4.2)
        # ------------------------------------------------------------------
        seen_cons_keys: Dict[Tuple[PlanTaskType, str], List[PlanTaskDraft]] = defaultdict(list)
        target_actions: Dict[str, Set[str]] = defaultdict(set)
        target_tasks: Dict[str, List[PlanTaskDraft]] = defaultdict(list)

        for task in plan.tasks:
            seen_cons_keys[(task.task_type, task.consolidation_key.strip().lower())].append(task)
            norm_target = (task.target_file_path or task.target_component).strip().lower()
            target_tasks[norm_target].append(task)
            if task.task_type == PlanTaskType.DEPENDENCY_PREPARATION:
                if task.template_code in ("TPL-DEP-SWAP-PACKAGE",):
                    target_actions[norm_target].add("dep_replace")
                else:
                    target_actions[norm_target].add("dep_upgrade_or_pin")

            # Incompatible target repository/snapshot scope check
            if task.repository_id != plan.repository_id or task.snapshot_id != plan.snapshot_id:
                conflicts.append(
                    _make_conflict(
                        conflict_category="task",
                        conflict_code="CONFLICT_INCOMPATIBLE_TARGET_SCOPE",
                        severity=PlanConflictSeverity.BLOCKING,
                        involved_strategy_ids=task.linked_strategy_ids or all_strat_ids,
                        involved_decision_ids=task.engineering_decision_ids,
                        involved_task_keys=[task.task_key],
                        target_component=task.target_component,
                        explanation=(
                            f"Task '{task.title}' belongs to ({task.repository_id}/{task.snapshot_id}), "
                            f"violating plan scope ({plan.repository_id}/{plan.snapshot_id})."
                        ),
                        suggested_resolution="Remove cross-scope tasks before plan composition.",
                    )
                )

        # Unconsolidated duplicate task check
        for (ttype, ckey), dup_list in sorted(seen_cons_keys.items(), key=lambda x: (x[0][0].value, x[0][1])):
            if len(dup_list) > 1:
                conflicts.append(
                    _make_conflict(
                        conflict_category="task",
                        conflict_code="CONFLICT_DUPLICATE_UNCONSOLIDATED_TASK",
                        severity=PlanConflictSeverity.BLOCKING,
                        involved_strategy_ids=[sid for t in dup_list for sid in t.linked_strategy_ids] or all_strat_ids,
                        involved_task_keys=[t.task_key for t in dup_list],
                        target_component=dup_list[0].target_component,
                        explanation=(
                            f"Detected {len(dup_list)} unconsolidated duplicate '{ttype.value}' tasks sharing "
                            f"consolidation key '{ckey}'."
                        ),
                        suggested_resolution="Consolidate equivalent tasks cleanly or assign distinct target scopes.",
                    )
                )

        # Contradictory task outcomes on same target (e.g., dep_replace + dep_upgrade_or_pin)
        for tgt, acts in sorted(target_actions.items()):
            if "dep_replace" in acts and "dep_upgrade_or_pin" in acts:
                rel_tasks = target_tasks[tgt]
                conflicts.append(
                    _make_conflict(
                        conflict_category="task",
                        conflict_code="CONFLICT_CONTRADICTORY_TASK_OUTCOME",
                        severity=PlanConflictSeverity.BLOCKING,
                        involved_strategy_ids=[sid for t in rel_tasks for sid in t.linked_strategy_ids] or all_strat_ids,
                        involved_task_keys=[t.task_key for t in rel_tasks],
                        target_component=tgt,
                        explanation=(
                            f"Tasks on target '{tgt}' demand mutually exclusive outcomes: replacing vs upgrading the same target."
                        ),
                        suggested_resolution="Remove conflicting strategy or isolate each change to non-overlapping targets.",
                    )
                )

        # ------------------------------------------------------------------
        # Dependency-level conflicts (4.3)
        # ------------------------------------------------------------------
        for edge in plan.dependency_edges:
            if edge.upstream_task_key not in task_map or edge.downstream_task_key not in task_map:
                conflicts.append(
                    _make_conflict(
                        conflict_category="dependency",
                        conflict_code="CONFLICT_INVALID_DEPENDENCY_REF",
                        severity=PlanConflictSeverity.BLOCKING,
                        involved_strategy_ids=all_strat_ids,
                        involved_task_keys=[k for k in (edge.upstream_task_key, edge.downstream_task_key) if k in task_map],
                        explanation=(
                            f"Dependency edge references unresolved task key(s): "
                            f"upstream='{edge.upstream_task_key[:12]}', downstream='{edge.downstream_task_key[:12]}'."
                        ),
                        suggested_resolution="Ensure every dependency edge references active task keys within the same plan.",
                    )
                )
            elif (
                edge.dependency_type == PlanDependencyType.CONDITIONAL
                and len(edge.rationale.strip()) < 10
            ):
                conflicts.append(
                    _make_conflict(
                        conflict_category="dependency",
                        conflict_code="CONFLICT_CONDITIONAL_DEPENDENCY_UNSPECIFIED",
                        severity=PlanConflictSeverity.BLOCKING,
                        involved_strategy_ids=all_strat_ids,
                        involved_task_keys=[edge.upstream_task_key, edge.downstream_task_key],
                        explanation="Conditional dependency lacks explicit triggering condition rationale.",
                        suggested_resolution="Document exact gating condition on the conditional edge.",
                    )
                )
            elif edge.upstream_task_key in task_map and edge.downstream_task_key in task_map:
                up_t = task_map[edge.upstream_task_key]
                dn_t = task_map[edge.downstream_task_key]
                # Contradictory order: post-verification/monitoring before code change, OR code change before investigation
                if (
                    up_t.task_type
                    in (
                        PlanTaskType.SECURITY_VERIFICATION,
                        PlanTaskType.PERFORMANCE_VERIFICATION,
                        PlanTaskType.POST_DEPLOYMENT_MONITORING,
                    )
                    and dn_t.task_type in CODE_MODIFYING_TASK_TYPES
                ) or (
                    up_t.task_type in CODE_MODIFYING_TASK_TYPES
                    and dn_t.task_type in (PlanTaskType.INVESTIGATION, PlanTaskType.EVIDENCE_COLLECTION)
                ):
                    conflicts.append(
                        _make_conflict(
                            conflict_category="dependency",
                            conflict_code="CONFLICT_CONTRADICTORY_DEPENDENCY_ORDER",
                            severity=PlanConflictSeverity.BLOCKING,
                            involved_strategy_ids=tuple(set(up_t.linked_strategy_ids) | set(dn_t.linked_strategy_ids)),
                            involved_task_keys=[up_t.task_key, dn_t.task_key],
                            target_component=dn_t.target_component,
                            explanation=(
                                f"Task '{up_t.title}' ({up_t.task_type.value}) cannot depend ahead of "
                                f"'{dn_t.title}' ({dn_t.task_type.value})."
                            ),
                            suggested_resolution="Order investigation before code modification, and verification after modification.",
                        )
                    )

        # Missing investigation prerequisite if decision posture is investigation_required alongside implementation
        if any(o == DecisionOutcome.INVESTIGATION_REQUIRED.value for o in plan.decision_outcomes):
            has_inv = any(
                t.task_type in (PlanTaskType.INVESTIGATION, PlanTaskType.EVIDENCE_COLLECTION)
                for t in plan.tasks
            )
            has_code_mod = any(t.task_type in CODE_MODIFYING_TASK_TYPES for t in plan.tasks)
            if has_code_mod and not has_inv:
                conflicts.append(
                    _make_conflict(
                        conflict_category="dependency",
                        conflict_code="CONFLICT_MISSING_PREREQUISITE_INVESTIGATION",
                        severity=PlanConflictSeverity.BLOCKING,
                        involved_strategy_ids=all_strat_ids,
                        involved_decision_ids=plan.engineering_decision_ids,
                        explanation="Code modification planned without required prerequisite investigation task.",
                        suggested_resolution="Add blocking investigation prerequisite before implementation tasks.",
                    )
                )

        # Full DAG cycle & cross-plan validation check
        try:
            PlanDependencyGraph.validate_and_order(
                plan.tasks,
                plan.dependency_edges,
                expected_plan_key=plan.plan_key,
            )
        except PlanGraphCycleError as exc:
            conflicts.append(
                _make_conflict(
                    conflict_category="dependency",
                    conflict_code="CONFLICT_DEPENDENCY_CYCLE",
                    severity=PlanConflictSeverity.BLOCKING,
                    involved_strategy_ids=all_strat_ids,
                    involved_task_keys=exc.cycle_path,
                    explanation=str(exc),
                    suggested_resolution="Break the cyclic dependency edge between tasks.",
                )
            )
        except PlanGraphReferenceError as exc:
            conflicts.append(
                _make_conflict(
                    conflict_category="dependency",
                    conflict_code="CONFLICT_INVALID_DEPENDENCY_REF",
                    severity=PlanConflictSeverity.BLOCKING,
                    involved_strategy_ids=all_strat_ids,
                    explanation=str(exc),
                    suggested_resolution="Repair invalid cross-plan, duplicate, or dangling dependency references.",
                )
            )

        # ------------------------------------------------------------------
        # Validation-gate conflicts (4.4)
        # ------------------------------------------------------------------
        gate_map: Dict[str, PlanValidationGateDraft] = {}
        gates_by_sig: Dict[Tuple[str, str, Tuple[str, ...]], List[PlanValidationGateDraft]] = defaultdict(list)

        for gate in plan.validation_gates:
            gate_map[gate.gate_key] = gate
            sig = (
                gate.gate_category.value,
                gate.check_target.strip().lower(),
                tuple(sorted(gate.associated_task_keys)),
            )
            gates_by_sig[sig].append(gate)

            # Dangling task references in gates
            missing_trefs = [tk for tk in gate.associated_task_keys if tk not in task_map]
            if missing_trefs:
                conflicts.append(
                    _make_conflict(
                        conflict_category="validation",
                        conflict_code="CONFLICT_GATE_DANGLING_TASK_REF",
                        severity=PlanConflictSeverity.BLOCKING,
                        involved_strategy_ids=all_strat_ids,
                        involved_gate_keys=[gate.gate_key],
                        target_component=gate.check_target,
                        explanation=(
                            f"Validation gate '{gate.title}' references nonexistent task key(s): "
                            f"{', '.join(k[:12] for k in missing_trefs)}."
                        ),
                        suggested_resolution="Bind gate exclusively to existing tasks in this plan.",
                    )
                )

            # Unavailable gates must include an explicit explanation
            if (
                (gate.requirement_level == GateRequirementLevel.UNAVAILABLE or gate.initial_status == PlanGateStatus.UNAVAILABLE)
                and not (gate.unavailable_reason and gate.unavailable_reason.strip())
            ):
                conflicts.append(
                    _make_conflict(
                        conflict_category="validation",
                        conflict_code="CONFLICT_UNAVAILABLE_GATE_UNEXPLAINED",
                        severity=PlanConflictSeverity.BLOCKING,
                        involved_strategy_ids=all_strat_ids,
                        involved_task_keys=gate.associated_task_keys,
                        involved_gate_keys=[gate.gate_key],
                        target_component=gate.check_target,
                        explanation=(
                            f"Validation gate '{gate.title}' is marked unavailable without an explicit unavailable_reason."
                        ),
                        suggested_resolution="Document why tooling/data is unavailable or mark gate required/pending.",
                    )
                )

            # Conditional gates require triggering_conditions
            if (
                gate.requirement_level == GateRequirementLevel.CONDITIONAL
                and not gate.triggering_conditions
            ):
                conflicts.append(
                    _make_conflict(
                        conflict_category="validation",
                        conflict_code="CONFLICT_CONDITIONAL_GATE_UNSPECIFIED",
                        severity=PlanConflictSeverity.BLOCKING,
                        involved_strategy_ids=all_strat_ids,
                        involved_task_keys=gate.associated_task_keys,
                        involved_gate_keys=[gate.gate_key],
                        target_component=gate.check_target,
                        explanation=(
                            f"Conditional validation gate '{gate.title}' lacks explicit triggering_conditions."
                        ),
                        suggested_resolution="Specify when the conditional gate becomes mandatory.",
                    )
                )

        for sig, g_list in sorted(gates_by_sig.items()):
            if len(g_list) > 1 and len({g.requirement_level for g in g_list}) > 1:
                conflicts.append(
                    _make_conflict(
                        conflict_category="validation",
                        conflict_code="CONFLICT_CONTRADICTORY_GATE_REQUIREMENTS",
                        severity=PlanConflictSeverity.BLOCKING,
                        involved_strategy_ids=all_strat_ids,
                        involved_gate_keys=[g.gate_key for g in g_list],
                        target_component=sig[1],
                        explanation=(
                            f"Contradictory gate requirement levels for '{sig[0]}' on '{sig[1]}': "
                            f"{', '.join(sorted(g.requirement_level.value for g in g_list))}."
                        ),
                        suggested_resolution="Consolidate duplicate gates preserving the strongest requirement level.",
                    )
                )

        # Ensure every code-modifying or verification task has valid gates referencing it
        for task in plan.tasks:
            attached_gates = [
                g for g in plan.validation_gates if task.task_key in g.associated_task_keys
            ]
            declared_missing = [gk for gk in task.validation_gate_keys if gk not in gate_map]
            if declared_missing:
                conflicts.append(
                    _make_conflict(
                        conflict_category="validation",
                        conflict_code="CONFLICT_MISSING_DECLARED_GATE",
                        severity=PlanConflictSeverity.BLOCKING,
                        involved_strategy_ids=task.linked_strategy_ids,
                        involved_task_keys=[task.task_key],
                        involved_gate_keys=declared_missing,
                        target_component=task.target_component,
                        explanation=(
                            f"Task '{task.title}' references gate key(s) absent from plan.validation_gates."
                        ),
                        suggested_resolution="Include all task-declared validation gates in the plan.",
                    )
                )
            if task.task_type in (
                PlanTaskType.TESTING,
                PlanTaskType.SECURITY_VERIFICATION,
                PlanTaskType.PERFORMANCE_VERIFICATION,
            ) and not attached_gates:
                conflicts.append(
                    _make_conflict(
                        conflict_category="validation",
                        conflict_code="CONFLICT_VERIFICATION_TASK_MISSING_GATE",
                        severity=PlanConflictSeverity.BLOCKING,
                        involved_strategy_ids=task.linked_strategy_ids,
                        involved_task_keys=[task.task_key],
                        target_component=task.target_component,
                        explanation=(
                            f"Verification task '{task.title}' ({task.task_type.value}) has no validation gate definition."
                        ),
                        suggested_resolution="Attach at least one concrete validation gate to every verification task.",
                    )
                )
            elif task.task_type in CODE_MODIFYING_TASK_TYPES and not any(
                g.requirement_level == GateRequirementLevel.REQUIRED for g in attached_gates
            ):
                conflicts.append(
                    _make_conflict(
                        conflict_category="validation",
                        conflict_code="CONFLICT_MISSING_REQUIRED_GATE",
                        severity=PlanConflictSeverity.BLOCKING,
                        involved_strategy_ids=task.linked_strategy_ids,
                        involved_task_keys=[task.task_key],
                        target_component=task.target_component,
                        explanation=(
                            f"Code-modifying task '{task.title}' lacks a 'required' validation gate."
                        ),
                        suggested_resolution="Attach at least one required validation gate to verify safe execution.",
                    )
                )

        return cls._dedup_and_sort(conflicts)

    @staticmethod
    def _dedup_and_sort(
        conflicts: Sequence[PlanConflictRecord],
    ) -> Tuple[PlanConflictRecord, ...]:
        seen: Dict[str, PlanConflictRecord] = {}
        for c in conflicts:
            key = c.conflict_key or build_conflict_key(
                conflict_category=c.conflict_category,
                conflict_code=c.conflict_code,
                severity=c.severity,
                involved_strategy_ids=c.involved_strategy_ids,
                involved_task_keys=c.involved_task_keys,
                involved_gate_keys=c.involved_gate_keys,
                target_component=c.target_component,
            )
            if key not in seen:
                seen[key] = c if c.conflict_key else c.model_copy(update={"conflict_key": key})

        return tuple(
            sorted(
                seen.values(),
                key=lambda c: (
                    _SEVERITY_ORDER.get(c.severity, 99),
                    c.conflict_category,
                    c.conflict_code,
                    c.conflict_key or "",
                ),
            )
        )
