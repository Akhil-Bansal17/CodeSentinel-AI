"""Coordinated Intelligence-to-Planning Pipeline Coordinator (Phase 5.5.4).

Connects Phases 5.1-5.4 (normalization, correlation, RCA, impact/risk),
Phase 5.5.1 (Engineering Decisions), Phase 5.5.2 (Remediation Strategies),
and Phase 5.5.3 (Remediation Plan composition, conflict detection, readiness
validation, and persistence) without collapsing domain boundaries or executing
Phase 7 remediation or repository mutations.
"""

from collections import defaultdict
from datetime import datetime, timezone
import time
from typing import Dict, List, Optional, Sequence, Tuple
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.core.exceptions import EntityValidationError, NotFoundError
from backend.app.core.logging import logger
from backend.app.models.base import Repository, RepositorySnapshot
from backend.app.models.decision import EngineeringDecision
from backend.app.models.impact_risk import ImpactAnalysis, RiskAssessment
from backend.app.models.intelligence import RepositoryIntelligenceRun
from backend.app.models.intelligence_domain import IntelligenceEvidence
from backend.app.models.root_cause import RootCauseCandidate
from backend.app.models.strategy import RemediationStrategy
from backend.app.services.intelligence.correlation_engine import CorrelationEngine
from backend.app.services.intelligence.decision_contracts import (
    DecisionActorContext,
    DecisionOutcome,
    DecisionStatus,
)
from backend.app.services.intelligence.decision_service import EngineeringDecisionService
from backend.app.services.intelligence.impact_analyzer import ImpactAnalysisService
from backend.app.services.intelligence.impact_contracts import ImpactStatus
from backend.app.services.intelligence.normalizer import IntelligenceNormalizationPipeline
from backend.app.services.intelligence.orchestration_contracts import (
    IntelligenceExecutionMode,
    OrchestrationStageResult,
    OrchestrationStageStatus,
    OverallOrchestrationStatus,
    PersistedDecisionRef,
    PersistedPlanRef,
    PersistedStrategyRef,
    PipelineExecutionOptions,
    PipelineOrchestrationResult,
    StageErrorRecord,
)
from backend.app.services.intelligence.plan_contracts import PlanScope, PlanStatus
from backend.app.services.intelligence.rca_analyzer import RootCauseAnalyzer
from backend.app.services.intelligence.rca_contracts import RootCauseStatus
from backend.app.services.intelligence.remediation_plan_service import RemediationPlanService
from backend.app.services.intelligence.risk_analyzer import RiskAssessmentService
from backend.app.services.intelligence.risk_contracts import RiskStatus
from backend.app.services.intelligence.strategy_contracts import (
    StrategyActorContext,
    StrategyEligibilityTier,
    StrategySelectionStatus,
    StrategyStatus,
)
from backend.app.services.intelligence.strategy_service import RemediationStrategyService
from backend.app.services.job_service import sanitize_error_summary


def _elapsed_ms(start_perf: float) -> float:
    return round((time.perf_counter() - start_perf) * 1000.0, 2)


def _skipped_stage(
    stage_name: str,
    *,
    warning: str,
    policy_id: Optional[str] = None,
    policy_version: Optional[str] = None,
) -> OrchestrationStageResult:
    return OrchestrationStageResult(
        stage_name=stage_name,
        status=OrchestrationStageStatus.SKIPPED,
        policy_id=policy_id,
        policy_version=policy_version,
        warnings=(warning,),
    )


class IntelligenceToPlanningCoordinator:
    """Executes Phases 5.1 -> 5.5.3 with isolated failure boundaries and provenance."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def execute_snapshot(
        self,
        repository_id: str,
        snapshot_id: str,
        *,
        options: Optional[PipelineExecutionOptions] = None,
        intelligence_run_id: Optional[str] = None,
        retry_count: int = 0,
        allow_reuse_in_planning_mode: bool = True,
    ) -> PipelineOrchestrationResult:
        """Run or reuse Phases 5.1-5.4 intelligence through Phase 5.5.3 planning cleanly."""
        repo = self.db.get(Repository, repository_id)
        if repo is None:
            raise NotFoundError("Repository", repository_id)
        snap = self.db.get(RepositorySnapshot, snapshot_id)
        if snap is None or snap.repository_id != repository_id:
            raise NotFoundError("RepositorySnapshot", snapshot_id)

        if intelligence_run_id is not None:
            irun = self.db.get(RepositoryIntelligenceRun, intelligence_run_id)
            if irun is None or irun.repository_id != repository_id:
                raise EntityValidationError(
                    "Intelligence run does not belong to the specified repository."
                )

        opts = options or PipelineExecutionOptions()
        started_at = datetime.now(timezone.utc)
        total_perf = time.perf_counter()

        mode = opts.execution_mode
        want_decisions = mode != IntelligenceExecutionMode.INTELLIGENCE_ONLY or bool(
            opts.include_decisions_in_intelligence_only
        )
        want_strategies = mode in (
            IntelligenceExecutionMode.STRATEGY_ENABLED,
            IntelligenceExecutionMode.PLANNING_ENABLED,
            IntelligenceExecutionMode.FULL_PIPELINE,
        )
        want_planning = mode in (
            IntelligenceExecutionMode.PLANNING_ENABLED,
            IntelligenceExecutionMode.FULL_PIPELINE,
        )

        # ------------------------------------------------------------------
        # Stage 1: Intelligence (Phases 5.1 -> 5.2 -> 5.3 -> 5.4)
        # ------------------------------------------------------------------
        intel_stage = self._run_intelligence_stage(
            repository_id=repository_id,
            snapshot_id=snapshot_id,
            intelligence_run_id=intelligence_run_id,
            can_reuse=(
                allow_reuse_in_planning_mode
                and opts.reuse_existing_upstream
                and mode == IntelligenceExecutionMode.PLANNING_ENABLED
            ),
        )

        all_warnings: List[str] = list(intel_stage.warnings)
        all_errors: List[StageErrorRecord] = list(intel_stage.errors)

        if intel_stage.status == OrchestrationStageStatus.FAILED:
            dec_stage = _skipped_stage(
                "engineering_decision",
                warning="Skipped because upstream intelligence stage failed.",
                policy_id=opts.decision_policy_id,
                policy_version=opts.decision_policy_version,
            )
            strat_stage = _skipped_stage(
                "remediation_strategy",
                warning="Skipped because upstream intelligence stage failed.",
                policy_id=opts.strategy_policy_id,
                policy_version=opts.strategy_policy_version,
            )
            plan_stage = _skipped_stage(
                "remediation_plan",
                warning="Skipped because upstream intelligence stage failed.",
                policy_id=opts.plan_policy_id,
                policy_version=opts.plan_policy_version,
            )
            all_warnings.extend(
                [w for st in (dec_stage, strat_stage, plan_stage) for w in st.warnings]
            )
            now = datetime.now(timezone.utc)
            return PipelineOrchestrationResult(
                orchestration_id=str(uuid.uuid4()),
                intelligence_run_id=intelligence_run_id,
                repository_id=repository_id,
                snapshot_id=snapshot_id,
                execution_mode=mode,
                overall_status=OverallOrchestrationStatus.FAILED,
                intelligence_stage=intel_stage,
                decision_stage=dec_stage,
                strategy_stage=strat_stage,
                planning_stage=plan_stage,
                warnings=tuple(all_warnings),
                errors=tuple(all_errors),
                partial_completion=False,
                retry_count=retry_count,
                started_at=started_at,
                completed_at=now,
                duration_ms=_elapsed_ms(total_perf),
            )

        # ------------------------------------------------------------------
        # Stage 2: Engineering Decision (Phase 5.5.1)
        # ------------------------------------------------------------------
        dec_refs: Tuple[PersistedDecisionRef, ...] = ()
        if not want_decisions:
            dec_stage = _skipped_stage(
                "engineering_decision",
                warning="Disabled under intelligence_only execution mode.",
                policy_id=opts.decision_policy_id,
                policy_version=opts.decision_policy_version,
            )
        else:
            dec_stage, dec_refs = self._run_decision_stage(
                repository_id=repository_id,
                snapshot_id=snapshot_id,
                intelligence_run_id=intelligence_run_id,
                opts=opts,
                can_reuse=(
                    allow_reuse_in_planning_mode
                    and opts.reuse_existing_upstream
                    and mode == IntelligenceExecutionMode.PLANNING_ENABLED
                ),
            )

        all_warnings.extend(dec_stage.warnings)
        all_errors.extend(dec_stage.errors)

        if dec_stage.status == OrchestrationStageStatus.FAILED or not want_strategies:
            reason = (
                "Skipped because upstream Engineering Decision stage failed."
                if dec_stage.status == OrchestrationStageStatus.FAILED
                else f"Disabled under '{mode.value}' execution mode."
            )
            strat_stage = _skipped_stage(
                "remediation_strategy",
                warning=reason,
                policy_id=opts.strategy_policy_id,
                policy_version=opts.strategy_policy_version,
            )
            plan_stage = _skipped_stage(
                "remediation_plan",
                warning=reason,
                policy_id=opts.plan_policy_id,
                policy_version=opts.plan_policy_version,
            )
            all_warnings.extend([w for st in (strat_stage, plan_stage) for w in st.warnings])
            now = datetime.now(timezone.utc)
            overall = (
                OverallOrchestrationStatus.PARTIALLY_COMPLETED
                if (dec_stage.status == OrchestrationStageStatus.FAILED or intel_stage.status == OrchestrationStageStatus.PARTIALLY_COMPLETED)
                else OverallOrchestrationStatus.COMPLETED
            )
            return PipelineOrchestrationResult(
                orchestration_id=str(uuid.uuid4()),
                intelligence_run_id=intelligence_run_id,
                repository_id=repository_id,
                snapshot_id=snapshot_id,
                execution_mode=mode,
                overall_status=overall,
                intelligence_stage=intel_stage,
                decision_stage=dec_stage,
                strategy_stage=strat_stage,
                planning_stage=plan_stage,
                decision_refs=dec_refs,
                warnings=tuple(all_warnings),
                errors=tuple(all_errors),
                partial_completion=overall == OverallOrchestrationStatus.PARTIALLY_COMPLETED,
                retry_count=retry_count,
                started_at=started_at,
                completed_at=now,
                duration_ms=_elapsed_ms(total_perf),
            )

        # ------------------------------------------------------------------
        # Stage 3: Remediation Strategy Evaluation & Persistence (Phase 5.5.2)
        # ------------------------------------------------------------------
        strat_refs: Tuple[PersistedStrategyRef, ...] = ()
        strat_stage, strat_refs = self._run_strategy_stage(
            repository_id=repository_id,
            snapshot_id=snapshot_id,
            intelligence_run_id=intelligence_run_id,
            opts=opts,
            can_reuse=(
                allow_reuse_in_planning_mode
                and opts.reuse_existing_upstream
                and mode == IntelligenceExecutionMode.PLANNING_ENABLED
            ),
        )
        all_warnings.extend(strat_stage.warnings)
        all_errors.extend(strat_stage.errors)

        if strat_stage.status == OrchestrationStageStatus.FAILED or not want_planning:
            reason = (
                "Skipped because upstream Remediation Strategy stage failed."
                if strat_stage.status == OrchestrationStageStatus.FAILED
                else f"Disabled under '{mode.value}' execution mode."
            )
            plan_stage = _skipped_stage(
                "remediation_plan",
                warning=reason,
                policy_id=opts.plan_policy_id,
                policy_version=opts.plan_policy_version,
            )
            all_warnings.extend(plan_stage.warnings)
            now = datetime.now(timezone.utc)
            has_failure = (
                strat_stage.status == OrchestrationStageStatus.FAILED
                or intel_stage.status == OrchestrationStageStatus.PARTIALLY_COMPLETED
            )
            overall = (
                OverallOrchestrationStatus.PARTIALLY_COMPLETED
                if has_failure
                else OverallOrchestrationStatus.COMPLETED
            )
            return PipelineOrchestrationResult(
                orchestration_id=str(uuid.uuid4()),
                intelligence_run_id=intelligence_run_id,
                repository_id=repository_id,
                snapshot_id=snapshot_id,
                execution_mode=mode,
                overall_status=overall,
                intelligence_stage=intel_stage,
                decision_stage=dec_stage,
                strategy_stage=strat_stage,
                planning_stage=plan_stage,
                decision_refs=dec_refs,
                strategy_refs=strat_refs,
                warnings=tuple(all_warnings),
                errors=tuple(all_errors),
                partial_completion=has_failure,
                retry_count=retry_count,
                started_at=started_at,
                completed_at=now,
                duration_ms=_elapsed_ms(total_perf),
            )

        # ------------------------------------------------------------------
        # Stage 4: Remediation Plan Composition, Validation & Persistence (Phase 5.5.3)
        # ------------------------------------------------------------------
        plan_stage, plan_refs = self._run_planning_stage(
            repository_id=repository_id,
            snapshot_id=snapshot_id,
            opts=opts,
            decision_refs=dec_refs,
            strategy_refs=strat_refs,
        )
        all_warnings.extend(plan_stage.warnings)
        all_errors.extend(plan_stage.errors)

        any_stage_partial_or_failed = any(
            st.status in (OrchestrationStageStatus.FAILED, OrchestrationStageStatus.PARTIALLY_COMPLETED)
            for st in (intel_stage, dec_stage, strat_stage, plan_stage)
        )
        overall = (
            OverallOrchestrationStatus.PARTIALLY_COMPLETED
            if any_stage_partial_or_failed
            else OverallOrchestrationStatus.COMPLETED
        )

        now = datetime.now(timezone.utc)
        return PipelineOrchestrationResult(
            orchestration_id=str(uuid.uuid4()),
            intelligence_run_id=intelligence_run_id,
            repository_id=repository_id,
            snapshot_id=snapshot_id,
            execution_mode=mode,
            overall_status=overall,
            intelligence_stage=intel_stage,
            decision_stage=dec_stage,
            strategy_stage=strat_stage,
            planning_stage=plan_stage,
            decision_refs=dec_refs,
            strategy_refs=strat_refs,
            plan_refs=plan_refs,
            warnings=tuple(all_warnings),
            errors=tuple(all_errors),
            partial_completion=any_stage_partial_or_failed,
            has_blocked_plans=any(p.is_blocked for p in plan_refs),
            has_ready_plans=any(p.status == PlanStatus.READY_FOR_REVIEW.value for p in plan_refs),
            retry_count=retry_count,
            started_at=started_at,
            completed_at=now,
            duration_ms=_elapsed_ms(total_perf),
        )

    # ------------------------------------------------------------------
    # Isolated Per-Stage Executors
    # ------------------------------------------------------------------

    def _run_intelligence_stage(
        self,
        *,
        repository_id: str,
        snapshot_id: str,
        intelligence_run_id: Optional[str],
        can_reuse: bool,
    ) -> OrchestrationStageResult:
        st_start = datetime.now(timezone.utc)
        p0 = time.perf_counter()
        warnings: List[str] = []
        errors: List[StageErrorRecord] = []

        if can_reuse:
            ev_cnt = int(
                self.db.scalar(
                    select(func.count(IntelligenceEvidence.id)).where(
                        IntelligenceEvidence.repository_id == repository_id,
                        IntelligenceEvidence.snapshot_id == snapshot_id,
                    )
                )
                or 0
            )
            rca_cnt = int(
                self.db.scalar(
                    select(func.count(RootCauseCandidate.id)).where(
                        RootCauseCandidate.repository_id == repository_id,
                        RootCauseCandidate.snapshot_id == snapshot_id,
                        RootCauseCandidate.status != RootCauseStatus.OBSOLETE.value,
                    )
                )
                or 0
            )
            imp_cnt = int(
                self.db.scalar(
                    select(func.count(ImpactAnalysis.id)).where(
                        ImpactAnalysis.repository_id == repository_id,
                        ImpactAnalysis.snapshot_id == snapshot_id,
                        ImpactAnalysis.status == ImpactStatus.ACTIVE.value,
                    )
                )
                or 0
            )
            risk_cnt = int(
                self.db.scalar(
                    select(func.count(RiskAssessment.id)).where(
                        RiskAssessment.repository_id == repository_id,
                        RiskAssessment.snapshot_id == snapshot_id,
                        RiskAssessment.status == RiskStatus.ACTIVE.value,
                    )
                )
                or 0
            )
            # Reuse persisted upstream intelligence only when complete across 5.1-5.4
            if ev_cnt > 0 and (rca_cnt == 0 or (imp_cnt > 0 and risk_cnt > 0)):
                return OrchestrationStageResult(
                    stage_name="intelligence",
                    status=OrchestrationStageStatus.COMPLETED,
                    started_at=st_start,
                    completed_at=datetime.now(timezone.utc),
                    duration_ms=_elapsed_ms(p0),
                    reused_existing=True,
                    metrics={
                        "evidence_count": ev_cnt,
                        "root_causes_count": rca_cnt,
                        "impact_analyses_count": imp_cnt,
                        "risk_assessments_count": risk_cnt,
                    },
                )

        # Execute Phases 5.1 -> 5.2 -> 5.3 with isolated rollback on failure
        metrics: Dict[str, object] = {}
        try:
            norm = IntelligenceNormalizationPipeline(self.db)
            corr = CorrelationEngine(self.db)
            rca = RootCauseAnalyzer(self.db)

            if intelligence_run_id:
                norm_res = norm.normalize_intelligence_run(intelligence_run_id, persist=True)
                corr_res = corr.correlate_intelligence_run(intelligence_run_id, persist=True)
                rca_res = rca.analyze_intelligence_run(intelligence_run_id, persist=True)
            else:
                norm_res = norm.normalize_snapshot(repository_id, snapshot_id, persist=True)
                corr_res = corr.correlate_snapshot(repository_id, snapshot_id, persist=True)
                rca_res = rca.analyze_snapshot(repository_id, snapshot_id, persist=True)

            metrics["normalized_evidence_count"] = getattr(norm_res, "evidence_count", 0)
            metrics["correlation_groups_count"] = getattr(corr_res, "groups_created", 0)
            metrics["root_causes_count"] = getattr(rca_res, "candidates_created", 0)
        except Exception as exc:
            logger.warning(
                "Phases 5.1-5.3 failed during orchestration on snapshot [%s]: %s",
                snapshot_id,
                exc,
            )
            try:
                self.db.rollback()
            except Exception:
                pass
            errors.append(
                StageErrorRecord(
                    stage_name="intelligence",
                    error_code="INTELLIGENCE_5_1_5_3_FAILED",
                    message=sanitize_error_summary(str(exc)),
                )
            )
            return OrchestrationStageResult(
                stage_name="intelligence",
                status=OrchestrationStageStatus.FAILED,
                started_at=st_start,
                completed_at=datetime.now(timezone.utc),
                duration_ms=_elapsed_ms(p0),
                errors=tuple(errors),
                metrics=metrics,
            )

        # Execute Phase 5.4 (Impact & Risk) preserving Phases 5.1-5.3 if 5.4 fails
        try:
            imp = ImpactAnalysisService(self.db)
            risk = RiskAssessmentService(self.db)
            if intelligence_run_id:
                imp_res = imp.analyze_intelligence_run(intelligence_run_id, persist=True)
                risk_res = risk.assess_intelligence_run(intelligence_run_id, persist=True)
            else:
                imp_res = imp.analyze_snapshot(repository_id, snapshot_id, persist=True)
                risk_res = risk.assess_snapshot(repository_id, snapshot_id, persist=True)
            metrics["impact_analyses_count"] = getattr(imp_res, "analyses_created", 0)
            metrics["risk_assessments_count"] = getattr(risk_res, "assessments_created", 0)
        except Exception as exc:
            logger.warning(
                "Phase 5.4 Impact/Risk failed during orchestration on snapshot [%s] (Phases 5.1-5.3 preserved): %s",
                snapshot_id,
                exc,
            )
            try:
                self.db.rollback()
            except Exception:
                pass
            warnings.append("Phase 5.4 Impact/Risk analysis failed; Phases 5.1-5.3 preserved.")
            errors.append(
                StageErrorRecord(
                    stage_name="intelligence",
                    error_code="INTELLIGENCE_5_4_FAILED",
                    message=sanitize_error_summary(str(exc)),
                )
            )
            return OrchestrationStageResult(
                stage_name="intelligence",
                status=OrchestrationStageStatus.PARTIALLY_COMPLETED,
                started_at=st_start,
                completed_at=datetime.now(timezone.utc),
                duration_ms=_elapsed_ms(p0),
                warnings=tuple(warnings),
                errors=tuple(errors),
                metrics=metrics,
            )

        return OrchestrationStageResult(
            stage_name="intelligence",
            status=OrchestrationStageStatus.COMPLETED,
            started_at=st_start,
            completed_at=datetime.now(timezone.utc),
            duration_ms=_elapsed_ms(p0),
            reused_existing=False,
            warnings=tuple(warnings),
            metrics=metrics,
        )

    def _run_decision_stage(
        self,
        *,
        repository_id: str,
        snapshot_id: str,
        intelligence_run_id: Optional[str],
        opts: PipelineExecutionOptions,
        can_reuse: bool,
    ) -> Tuple[OrchestrationStageResult, Tuple[PersistedDecisionRef, ...]]:
        st_start = datetime.now(timezone.utc)
        p0 = time.perf_counter()

        try:
            reused = False
            dec_rows: Optional[List[EngineeringDecision]] = None
            metrics: Dict[str, object] = {}

            if can_reuse:
                existing_decs = list(
                    self.db.scalars(
                        select(EngineeringDecision)
                        .where(
                            EngineeringDecision.repository_id == repository_id,
                            EngineeringDecision.snapshot_id == snapshot_id,
                            EngineeringDecision.policy_id == opts.decision_policy_id,
                            EngineeringDecision.policy_version == opts.decision_policy_version,
                            EngineeringDecision.status != DecisionStatus.OBSOLETE.value,
                        )
                        .order_by(EngineeringDecision.priority_rank.asc(), EngineeringDecision.id.asc())
                    ).all()
                )
                active_rca_cnt = int(
                    self.db.scalar(
                        select(func.count(RootCauseCandidate.id)).where(
                            RootCauseCandidate.repository_id == repository_id,
                            RootCauseCandidate.snapshot_id == snapshot_id,
                            RootCauseCandidate.status != RootCauseStatus.OBSOLETE.value,
                        )
                    )
                    or 0
                )
                if len(existing_decs) >= active_rca_cnt and (active_rca_cnt == 0 or existing_decs):
                    reused = True
                    dec_rows = existing_decs
                    metrics["root_causes_considered"] = active_rca_cnt
                    metrics["active_decisions_count"] = len(dec_rows)

            if dec_rows is None:
                dec_actor = DecisionActorContext(
                    actor_id=opts.actor.actor_id,
                    actor_type=opts.actor.actor_type,
                )
                dec_res, _ = EngineeringDecisionService(self.db).evaluate_snapshot(
                    repository_id,
                    snapshot_id,
                    intelligence_run_id=intelligence_run_id,
                    policy_id=opts.decision_policy_id,
                    policy_version=opts.decision_policy_version,
                    actor=dec_actor,
                    persist=True,
                )
                metrics = {
                    "root_causes_considered": dec_res.root_causes_considered,
                    "active_decisions_count": dec_res.active_decisions_count,
                    "reconciled_obsolete_count": dec_res.reconciled_obsolete_count,
                    "counts_by_outcome": dict(dec_res.counts_by_outcome),
                }
                dec_rows = list(
                    self.db.scalars(
                        select(EngineeringDecision)
                        .where(
                            EngineeringDecision.repository_id == repository_id,
                            EngineeringDecision.snapshot_id == snapshot_id,
                            EngineeringDecision.policy_id == opts.decision_policy_id,
                            EngineeringDecision.policy_version == opts.decision_policy_version,
                            EngineeringDecision.status != DecisionStatus.OBSOLETE.value,
                        )
                        .order_by(EngineeringDecision.priority_rank.asc(), EngineeringDecision.id.asc())
                    ).all()
                )

            refs = tuple(
                PersistedDecisionRef(
                    decision_id=d.id,
                    decision_key=d.decision_key,
                    decision_outcome=d.decision_outcome,
                    status=d.status,
                    root_cause_candidate_id=d.root_cause_candidate_id,
                    policy_id=d.policy_id,
                    policy_version=d.policy_version,
                )
                for d in dec_rows
            )
            stage_res = OrchestrationStageResult(
                stage_name="engineering_decision",
                status=OrchestrationStageStatus.COMPLETED,
                started_at=st_start,
                completed_at=datetime.now(timezone.utc),
                duration_ms=_elapsed_ms(p0),
                reused_existing=reused,
                policy_id=opts.decision_policy_id,
                policy_version=opts.decision_policy_version,
                metrics=metrics,
            )
            return stage_res, refs
        except Exception as exc:
            logger.warning(
                "Phase 5.5.1 Engineering Decision stage failed on snapshot [%s]: %s",
                snapshot_id,
                exc,
            )
            try:
                self.db.rollback()
            except Exception:
                pass
            err = StageErrorRecord(
                stage_name="engineering_decision",
                error_code="DECISION_STAGE_FAILED",
                message=sanitize_error_summary(str(exc)),
            )
            return (
                OrchestrationStageResult(
                    stage_name="engineering_decision",
                    status=OrchestrationStageStatus.FAILED,
                    started_at=st_start,
                    completed_at=datetime.now(timezone.utc),
                    duration_ms=_elapsed_ms(p0),
                    policy_id=opts.decision_policy_id,
                    policy_version=opts.decision_policy_version,
                    errors=(err,),
                ),
                (),
            )

    def _run_strategy_stage(
        self,
        *,
        repository_id: str,
        snapshot_id: str,
        intelligence_run_id: Optional[str],
        opts: PipelineExecutionOptions,
        can_reuse: bool,
    ) -> Tuple[OrchestrationStageResult, Tuple[PersistedStrategyRef, ...]]:
        st_start = datetime.now(timezone.utc)
        p0 = time.perf_counter()

        try:
            reused = False
            strat_rows: Optional[List[RemediationStrategy]] = None
            metrics: Dict[str, object] = {}

            if can_reuse:
                existing_strats = list(
                    self.db.scalars(
                        select(RemediationStrategy)
                        .where(
                            RemediationStrategy.repository_id == repository_id,
                            RemediationStrategy.snapshot_id == snapshot_id,
                            RemediationStrategy.policy_id == opts.strategy_policy_id,
                            RemediationStrategy.policy_version == opts.strategy_policy_version,
                            RemediationStrategy.status == StrategyStatus.ACTIVE.value,
                        )
                        .order_by(
                            RemediationStrategy.engineering_decision_id.asc(),
                            RemediationStrategy.recommendation_rank.asc(),
                            RemediationStrategy.id.asc(),
                        )
                    ).all()
                )
                active_dec_cnt = int(
                    self.db.scalar(
                        select(func.count(EngineeringDecision.id)).where(
                            EngineeringDecision.repository_id == repository_id,
                            EngineeringDecision.snapshot_id == snapshot_id,
                            EngineeringDecision.status != DecisionStatus.OBSOLETE.value,
                        )
                    )
                    or 0
                )
                dec_ids_with_strats = {s.engineering_decision_id for s in existing_strats}
                if active_dec_cnt == 0 or len(dec_ids_with_strats) >= active_dec_cnt:
                    reused = True
                    strat_rows = existing_strats
                    metrics["decisions_considered"] = active_dec_cnt
                    metrics["active_strategies_count"] = len(strat_rows)

            if strat_rows is None:
                strat_actor = StrategyActorContext(
                    actor_id=opts.actor.actor_id,
                    actor_type=opts.actor.actor_type,
                )
                strat_res, _ = RemediationStrategyService(self.db).evaluate_and_persist(
                    repository_id,
                    snapshot_id,
                    decision_policy_version=opts.decision_policy_version,
                    intelligence_run_id=intelligence_run_id,
                    policy_id=opts.strategy_policy_id,
                    policy_version=opts.strategy_policy_version,
                    actor=strat_actor,
                    persist=True,
                )
                metrics = {
                    "decisions_considered": strat_res.decisions_considered,
                    "viable_strategies_count": strat_res.viable_strategies_count,
                    "rejected_strategies_count": strat_res.rejected_strategies_count,
                    "preserved_human_decisions_count": strat_res.preserved_human_decisions_count,
                    "reconciled_obsolete_count": strat_res.reconciled_obsolete_count,
                }
                strat_rows = list(
                    self.db.scalars(
                        select(RemediationStrategy)
                        .where(
                            RemediationStrategy.repository_id == repository_id,
                            RemediationStrategy.snapshot_id == snapshot_id,
                            RemediationStrategy.policy_id == opts.strategy_policy_id,
                            RemediationStrategy.policy_version == opts.strategy_policy_version,
                            RemediationStrategy.status == StrategyStatus.ACTIVE.value,
                        )
                        .order_by(
                            RemediationStrategy.engineering_decision_id.asc(),
                            RemediationStrategy.recommendation_rank.asc(),
                            RemediationStrategy.id.asc(),
                        )
                    ).all()
                )

            refs = tuple(
                PersistedStrategyRef(
                    strategy_id=s.id,
                    strategy_key=s.strategy_key,
                    strategy_code=s.strategy_code,
                    strategy_category=s.strategy_category,
                    engineering_decision_id=s.engineering_decision_id,
                    eligibility_tier=s.eligibility_tier,
                    selection_status=s.selection_status,
                    selection_group_key=s.selection_group_key,
                    status=s.status,
                    policy_id=s.policy_id,
                    policy_version=s.policy_version,
                )
                for s in strat_rows
            )
            stage_res = OrchestrationStageResult(
                stage_name="remediation_strategy",
                status=OrchestrationStageStatus.COMPLETED,
                started_at=st_start,
                completed_at=datetime.now(timezone.utc),
                duration_ms=_elapsed_ms(p0),
                reused_existing=reused,
                policy_id=opts.strategy_policy_id,
                policy_version=opts.strategy_policy_version,
                metrics=metrics,
            )
            return stage_res, refs
        except Exception as exc:
            logger.warning(
                "Phase 5.5.2 Remediation Strategy stage failed on snapshot [%s]: %s",
                snapshot_id,
                exc,
            )
            try:
                self.db.rollback()
            except Exception:
                pass
            err = StageErrorRecord(
                stage_name="remediation_strategy",
                error_code="STRATEGY_STAGE_FAILED",
                message=sanitize_error_summary(str(exc)),
            )
            return (
                OrchestrationStageResult(
                    stage_name="remediation_strategy",
                    status=OrchestrationStageStatus.FAILED,
                    started_at=st_start,
                    completed_at=datetime.now(timezone.utc),
                    duration_ms=_elapsed_ms(p0),
                    policy_id=opts.strategy_policy_id,
                    policy_version=opts.strategy_policy_version,
                    errors=(err,),
                ),
                (),
            )

    def _run_planning_stage(
        self,
        *,
        repository_id: str,
        snapshot_id: str,
        opts: PipelineExecutionOptions,
        decision_refs: Tuple[PersistedDecisionRef, ...],
        strategy_refs: Tuple[PersistedStrategyRef, ...],
    ) -> Tuple[OrchestrationStageResult, Tuple[PersistedPlanRef, ...]]:
        """Compose & persist plans strictly from explicitly selected eligible strategies."""
        st_start = datetime.now(timezone.utc)
        p0 = time.perf_counter()
        warnings: List[str] = []
        errors: List[StageErrorRecord] = []
        plan_refs: List[PersistedPlanRef] = []

        dec_by_id = {d.decision_id: d for d in decision_refs}
        eligible_selected_by_dec: Dict[str, List[PersistedStrategyRef]] = defaultdict(list)

        for s in strategy_refs:
            if s.status != StrategyStatus.ACTIVE.value:
                continue
            if s.selection_status != StrategySelectionStatus.SELECTED.value:
                continue
            if s.eligibility_tier == StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED.value:
                warnings.append(
                    f"Excluded strategy '{s.strategy_id}' ({s.strategy_code}) marked rejected_unsafe_or_unsupported."
                )
                continue
            eligible_selected_by_dec[s.engineering_decision_id].append(s)

        plan_svc = RemediationPlanService(self.db)

        if opts.plan_scope == PlanScope.SNAPSHOT_BUNDLE:
            target_dec_ids: Sequence[str] = (
                list(opts.snapshot_bundle_decision_ids)
                if opts.snapshot_bundle_decision_ids is not None
                else [d.decision_id for d in decision_refs]
            )
            bundle_strategy_ids: List[str] = []
            bundle_decision_ids: List[str] = []
            for did in target_dec_ids:
                dec = dec_by_id.get(did)
                if dec is None:
                    warnings.append(
                        f"Bundle decision '{did}' is not active in this snapshot and was excluded."
                    )
                    continue
                selected_for_dec = eligible_selected_by_dec.get(did, [])
                if dec.decision_outcome == DecisionOutcome.NO_ACTION.value and not selected_for_dec:
                    warnings.append(
                        f"Decision '{did}' has outcome 'no_action' and was excluded from snapshot bundle."
                    )
                    continue
                if not selected_for_dec:
                    warnings.append(
                        f"Decision '{did}' ({dec.decision_outcome}) has no selected strategies awaiting explicit selection."
                    )
                    continue
                bundle_decision_ids.append(did)
                bundle_strategy_ids.extend([s.strategy_id for s in selected_for_dec])

            if not bundle_strategy_ids:
                warnings.append(
                    "No explicitly selected eligible strategies available for snapshot_bundle composition; no plan fabricated."
                )
                return (
                    OrchestrationStageResult(
                        stage_name="remediation_plan",
                        status=OrchestrationStageStatus.COMPLETED,
                        started_at=st_start,
                        completed_at=datetime.now(timezone.utc),
                        duration_ms=_elapsed_ms(p0),
                        policy_id=opts.plan_policy_id,
                        policy_version=opts.plan_policy_version,
                        warnings=tuple(warnings),
                        metrics={"plans_persisted_count": 0, "plans_idempotent_reused_count": 0},
                    ),
                    (),
                )

            try:
                res = plan_svc.compose_and_persist(
                    repository_id,
                    snapshot_id,
                    selected_strategy_ids=bundle_strategy_ids,
                    plan_scope=PlanScope.SNAPSHOT_BUNDLE,
                    revision_reason=opts.revision_reason,
                    policy_id=opts.plan_policy_id,
                    policy_version=opts.plan_policy_version,
                    actor=opts.actor,
                    carry_over_completed_tasks=opts.carry_over_completed_tasks,
                )
                plan_refs.append(self._to_plan_ref(res, opts=opts, selected_strategy_ids=bundle_strategy_ids, decision_ids=bundle_decision_ids))
            except Exception as exc:
                logger.warning(
                    "Snapshot-bundle planning failed on snapshot [%s]: %s",
                    snapshot_id,
                    exc,
                )
                try:
                    self.db.rollback()
                except Exception:
                    pass
                errors.append(
                    StageErrorRecord(
                        stage_name="remediation_plan",
                        error_code="PLAN_BUNDLE_STAGE_FAILED",
                        message=sanitize_error_summary(str(exc)),
                    )
                )
                return (
                    OrchestrationStageResult(
                        stage_name="remediation_plan",
                        status=OrchestrationStageStatus.FAILED,
                        started_at=st_start,
                        completed_at=datetime.now(timezone.utc),
                        duration_ms=_elapsed_ms(p0),
                        policy_id=opts.plan_policy_id,
                        policy_version=opts.plan_policy_version,
                        warnings=tuple(warnings),
                        errors=tuple(errors),
                    ),
                    (),
                )
        else:
            # Default: strictly one plan per eligible EngineeringDecision
            skipped_no_action = 0
            awaiting_selection = 0
            for dec in decision_refs:
                selected_for_dec = eligible_selected_by_dec.get(dec.decision_id, [])
                if dec.decision_outcome == DecisionOutcome.NO_ACTION.value:
                    skipped_no_action += 1
                    warnings.append(
                        f"Decision '{dec.decision_id}' has outcome 'no_action'; corrective remediation planning skipped."
                    )
                    continue
                if not selected_for_dec:
                    awaiting_selection += 1
                    warnings.append(
                        f"Decision '{dec.decision_id}' ({dec.decision_outcome}) has 0 selected strategies; awaiting explicit strategy selection."
                    )
                    continue

                strat_ids = [s.strategy_id for s in selected_for_dec]
                try:
                    res = plan_svc.compose_and_persist(
                        repository_id,
                        snapshot_id,
                        selected_strategy_ids=strat_ids,
                        plan_scope=PlanScope.SINGLE_DECISION,
                        revision_reason=opts.revision_reason,
                        policy_id=opts.plan_policy_id,
                        policy_version=opts.plan_policy_version,
                        actor=opts.actor,
                        carry_over_completed_tasks=opts.carry_over_completed_tasks,
                    )
                    plan_refs.append(
                        self._to_plan_ref(
                            res,
                            opts=opts,
                            selected_strategy_ids=strat_ids,
                            decision_ids=[dec.decision_id],
                        )
                    )
                except Exception as exc:
                    logger.warning(
                        "Planning failed for decision [%s] on snapshot [%s]: %s",
                        dec.decision_id,
                        snapshot_id,
                        exc,
                    )
                    try:
                        self.db.rollback()
                    except Exception:
                        pass
                    errors.append(
                        StageErrorRecord(
                            stage_name="remediation_plan",
                            error_code="PLAN_DECISION_FAILED",
                            message=sanitize_error_summary(
                                f"Decision '{dec.decision_id}': {exc}"
                            ),
                        )
                    )

        stage_status = OrchestrationStageStatus.COMPLETED
        if errors and plan_refs:
            stage_status = OrchestrationStageStatus.PARTIALLY_COMPLETED
        elif errors and not plan_refs:
            stage_status = OrchestrationStageStatus.FAILED

        return (
            OrchestrationStageResult(
                stage_name="remediation_plan",
                status=stage_status,
                started_at=st_start,
                completed_at=datetime.now(timezone.utc),
                duration_ms=_elapsed_ms(p0),
                policy_id=opts.plan_policy_id,
                policy_version=opts.plan_policy_version,
                warnings=tuple(warnings),
                errors=tuple(errors),
                metrics={
                    "plans_persisted_count": len(plan_refs),
                    "plans_idempotent_reused_count": sum(1 for p in plan_refs if p.idempotent_hit),
                    "plans_blocked_count": sum(1 for p in plan_refs if p.is_blocked),
                    "plans_ready_for_review_count": sum(
                        1 for p in plan_refs if p.status == PlanStatus.READY_FOR_REVIEW.value
                    ),
                },
            ),
            tuple(plan_refs),
        )

    @staticmethod
    def _to_plan_ref(
        res: Any,
        *,
        opts: PipelineExecutionOptions,
        selected_strategy_ids: Sequence[str],
        decision_ids: Sequence[str],
    ) -> PersistedPlanRef:
        return PersistedPlanRef(
            plan_id=res.plan_id,
            plan_family_key=res.plan_family_key,
            plan_identity_key=res.plan_identity_key,
            revision_id=res.revision_id,
            revision_number=res.revision_number,
            plan_scope=opts.plan_scope.value,
            status=res.status,
            readiness_outcome=res.readiness_outcome,
            is_blocked=res.status == PlanStatus.BLOCKED.value,
            idempotent_hit=res.idempotent_hit,
            engineering_decision_ids=tuple(sorted(set(decision_ids))),
            selected_strategy_ids=tuple(sorted(set(selected_strategy_ids))),
            tasks_count=res.tasks_count,
            dependencies_count=res.dependencies_count,
            gates_count=res.gates_count,
            conflicts_count=res.conflicts_count,
            readiness_findings_count=res.readiness_findings_count,
            policy_id=opts.plan_policy_id,
            policy_version=opts.plan_policy_version,
        )
