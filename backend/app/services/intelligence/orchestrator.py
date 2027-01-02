"""Coordinated Repository Intelligence orchestration engine and dependency graph manager."""

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple
import uuid

from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from backend.app.core.exceptions import ConflictError, EntityValidationError, NotFoundError
from backend.app.core.logging import logger
from backend.app.handlers.registry import JobHandlerRegistry, default_job_registry
from backend.app.models.base import Repository, RepositorySnapshot
from backend.app.models.intelligence import (
    IntelligenceRunStatus,
    IntelligenceRunStep,
    IntelligenceStepStatus,
    RepositoryIntelligenceRun,
    TERMINAL_INTELLIGENCE_STATUSES,
    TERMINAL_STEP_STATUSES,
    VALID_INTELLIGENCE_TRANSITIONS,
)
from backend.app.models.job import Job, JobStatus
from backend.app.services.intelligence.aggregator import IntelligenceAggregatorService
from backend.app.services.intelligence.orchestration_contracts import (
    IntelligenceExecutionMode,
    OverallOrchestrationStatus,
    PipelineExecutionOptions,
    PipelineOrchestrationResult,
)
from backend.app.services.intelligence.pipeline_coordinator import (
    IntelligenceToPlanningCoordinator,
)
from backend.app.services.job_service import JobService, sanitize_error_summary

MAX_CONCURRENT_SCHEDULED_STEPS_PER_RUN = 4


@dataclass(frozen=True)
class CapabilitySpec:
    """Explicit orchestration node specification in the intelligence execution DAG."""

    capability: str
    stage_group: str
    execution_order: int
    hard_depends_on: Tuple[str, ...]
    wait_for_completion_of: Tuple[str, ...]
    result_entity_key: str
    result_entity_type: str


CAPABILITY_SPECS: Dict[str, CapabilitySpec] = {
    "repository.ingest": CapabilitySpec(
        capability="repository.ingest",
        stage_group="preparation",
        execution_order=1,
        hard_depends_on=(),
        wait_for_completion_of=(),
        result_entity_key="snapshot_id",
        result_entity_type="repository_snapshot",
    ),
    "analysis.static": CapabilitySpec(
        capability="analysis.static",
        stage_group="core_intelligence",
        execution_order=2,
        hard_depends_on=("repository.ingest",),
        wait_for_completion_of=(),
        result_entity_key="analysis_run_id",
        result_entity_type="analysis_run",
    ),
    "dependency.scan": CapabilitySpec(
        capability="dependency.scan",
        stage_group="core_intelligence",
        execution_order=3,
        hard_depends_on=("repository.ingest",),
        wait_for_completion_of=(),
        result_entity_key="dependency_run_id",
        result_entity_type="dependency_run",
    ),
    "architecture.analyze": CapabilitySpec(
        capability="architecture.analyze",
        stage_group="core_intelligence",
        execution_order=4,
        hard_depends_on=("repository.ingest",),
        wait_for_completion_of=(),
        result_entity_key="architecture_run_id",
        result_entity_type="architecture_run",
    ),
    "search.index": CapabilitySpec(
        capability="search.index",
        stage_group="final_intelligence",
        execution_order=5,
        hard_depends_on=("repository.ingest",),
        wait_for_completion_of=(),
        result_entity_key="index_run_id",
        result_entity_type="code_index_run",
    ),
    "health.assess": CapabilitySpec(
        capability="health.assess",
        stage_group="final_intelligence",
        execution_order=6,
        hard_depends_on=("repository.ingest",),
        wait_for_completion_of=("analysis.static", "dependency.scan", "architecture.analyze"),
        result_entity_key="assessment_id",
        result_entity_type="codebase_health_assessment",
    ),
    "cicd.audit": CapabilitySpec(
        capability="cicd.audit",
        stage_group="final_intelligence",
        execution_order=7,
        hard_depends_on=("repository.ingest",),
        wait_for_completion_of=(
            "analysis.static",
            "dependency.scan",
            "architecture.analyze",
            "health.assess",
        ),
        result_entity_key="audit_id",
        result_entity_type="audit_run",
    ),
}

DEFAULT_INTELLIGENCE_CAPABILITIES: Tuple[str, ...] = (
    "analysis.static",
    "dependency.scan",
    "architecture.analyze",
    "search.index",
    "health.assess",
)

ALL_INTELLIGENCE_CAPABILITIES: Tuple[str, ...] = tuple(
    sorted(CAPABILITY_SPECS.keys(), key=lambda c: CAPABILITY_SPECS[c].execution_order)
)


def calculate_intelligence_progress(
    steps: Sequence[IntelligenceRunStep],
    *,
    previous_progress: float = 0.0,
    jobs_by_id: Optional[Dict[str, Job]] = None,
) -> float:
    """Compute dependency-aware, monotonically non-decreasing run completion percentage.

    Rules:
    - Each requested step carries equal weight (1 / len(steps)).
    - Only SUCCEEDED steps receive 1.0 credit; RUNNING steps receive their live child
      progress capped at 0.95 until settled so queued/running/failed/cancelled work never
      masquerades as 100% completed.
    - Enforces monotonicity (>= previous_progress) so retries or cancelled runs never
      unexpectedly regress visible completion progress.
    """
    if not steps:
        return 0.0

    total = len(steps)
    if all(s.status == IntelligenceStepStatus.SUCCEEDED.value for s in steps):
        return 100.0

    credit = 0.0
    for step in steps:
        if step.status == IntelligenceStepStatus.SUCCEEDED.value:
            credit += 1.0
        elif step.status == IntelligenceStepStatus.RUNNING.value:
            child = (jobs_by_id or {}).get(step.job_id) if step.job_id else step.job
            child_pct = float(getattr(child, "progress_percent", 0.0) or 0.0)
            credit += min(0.95, max(0.0, child_pct) / 100.0)

    raw_pct = round((credit / total) * 100.0, 2)
    return min(99.9, max(float(previous_progress or 0.0), raw_pct))


def _derive_active_stage(steps: Sequence[IntelligenceRunStep], cancel_requested: bool, status: str) -> str:
    if status in {s.value for s in TERMINAL_INTELLIGENCE_STATUSES}:
        return status
    if cancel_requested or status == IntelligenceRunStatus.CANCELLING.value:
        return "cancelling"

    running_stages = [s.stage_group for s in steps if s.status == IntelligenceStepStatus.RUNNING.value]
    if running_stages:
        if "preparation" in running_stages:
            return "preparation"
        if "core_intelligence" in running_stages:
            return "core_intelligence"
        return "final_intelligence"

    queued_stages = [s.stage_group for s in steps if s.status == IntelligenceStepStatus.QUEUED.value]
    if queued_stages:
        if "preparation" in queued_stages:
            return "preparation_queued"
        if "core_intelligence" in queued_stages:
            return "core_intelligence_queued"
        return "final_intelligence_queued"

    return "queued"


class IntelligenceOrchestratorService:
    """Coordinates RepositoryIntelligenceRun DAG scheduling, partial failure, retry, and recovery."""

    def __init__(
        self,
        db: Session,
        registry: Optional[JobHandlerRegistry] = default_job_registry,
    ) -> None:
        self.db = db
        self.registry = registry

    def _is_postgresql(self) -> bool:
        return self.db.bind is not None and self.db.bind.dialect.name == "postgresql"

    def _validate_transition(self, current: IntelligenceRunStatus, target: IntelligenceRunStatus) -> None:
        if target == current:
            return
        allowed = VALID_INTELLIGENCE_TRANSITIONS.get(current, frozenset())
        if target not in allowed:
            raise ConflictError(
                f"Invalid intelligence run transition from '{current.value}' to '{target.value}'.",
                details={"current_status": current.value, "target_status": target.value},
            )

    @staticmethod
    def compute_active_dedup_key(
        repository_id: str,
        snapshot_id: Optional[str],
        capabilities: Sequence[str],
        reingest: bool,
        execution_mode: IntelligenceExecutionMode = IntelligenceExecutionMode.INTELLIGENCE_ONLY,
    ) -> str:
        payload: Dict[str, Any] = {
            "repository_id": repository_id,
            "snapshot_id": None if reingest else (snapshot_id or "latest"),
            "capabilities": sorted(capabilities),
            "reingest": bool(reingest),
        }
        if execution_mode != IntelligenceExecutionMode.INTELLIGENCE_ONLY:
            payload["execution_mode"] = execution_mode.value
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:40]
        return f"intel-active:{digest}"

    def _resolve_plan_capabilities(
        self,
        db_repo: Repository,
        *,
        requested_capabilities: Optional[Sequence[str]],
        snapshot_id: Optional[str],
        reingest: bool,
        include_cicd_audit: bool,
    ) -> Tuple[List[str], Optional[RepositorySnapshot]]:
        """Validate requested capabilities and resolve starting snapshot or Stage A ingest."""
        chosen: List[str] = []
        if requested_capabilities is not None:
            if len(requested_capabilities) == 0:
                raise EntityValidationError("capabilities must contain at least one intelligence operation.")
            seen = set()
            for raw_cap in requested_capabilities:
                cap = (raw_cap or "").strip()
                if cap not in CAPABILITY_SPECS:
                    raise EntityValidationError(
                        f"Unsupported intelligence capability '{cap}'. Allowed: {list(ALL_INTELLIGENCE_CAPABILITIES)}.",
                        details={"capability": cap, "allowed_capabilities": list(ALL_INTELLIGENCE_CAPABILITIES)},
                    )
                if cap not in seen:
                    seen.add(cap)
                    chosen.append(cap)
        else:
            chosen = list(DEFAULT_INTELLIGENCE_CAPABILITIES)
            if include_cicd_audit and "cicd.audit" not in chosen:
                chosen.append("cicd.audit")

        if self.registry is not None:
            for cap in chosen:
                if not self.registry.has(cap):
                    raise EntityValidationError(
                        f"Handler '{cap}' is not registered in the worker registry.",
                        details={"capability": cap},
                    )

        resolved_snapshot: Optional[RepositorySnapshot] = None
        if snapshot_id:
            resolved_snapshot = self.db.scalar(
                select(RepositorySnapshot).where(
                    RepositorySnapshot.id == snapshot_id,
                    RepositorySnapshot.repository_id == db_repo.id,
                )
            )
            if resolved_snapshot is None:
                raise NotFoundError("RepositorySnapshot", snapshot_id)
            if resolved_snapshot.status != "completed":
                raise EntityValidationError(
                    f"Snapshot '{snapshot_id}' must be 'completed' (current status: '{resolved_snapshot.status}').",
                    details={"snapshot_id": snapshot_id, "status": resolved_snapshot.status},
                )
            if reingest:
                raise EntityValidationError("Cannot specify both an existing snapshot_id and reingest=True.")
        elif not reingest:
            resolved_snapshot = self.db.scalar(
                select(RepositorySnapshot)
                .where(
                    RepositorySnapshot.repository_id == db_repo.id,
                    RepositorySnapshot.status == "completed",
                )
                .order_by(desc(RepositorySnapshot.started_at))
                .limit(1)
            )

        needs_ingest = bool(reingest or resolved_snapshot is None or "repository.ingest" in chosen)
        if needs_ingest and "repository.ingest" not in chosen:
            chosen.append("repository.ingest")

        # Validate local path configuration if repository.ingest will run
        ordered = sorted(chosen, key=lambda c: CAPABILITY_SPECS[c].execution_order)
        return ordered, resolved_snapshot

    def create_intelligence_run(
        self,
        repository_id: str,
        *,
        capabilities: Optional[Sequence[str]] = None,
        snapshot_id: Optional[str] = None,
        reingest: bool = False,
        include_cicd_audit: bool = False,
        local_path: Optional[str] = None,
        force_reindex: bool = False,
        policy_json: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        initiated_by: Optional[str] = None,
        max_child_retries: int = 0,
        execution_mode: IntelligenceExecutionMode = IntelligenceExecutionMode.INTELLIGENCE_ONLY,
        pipeline_options: Optional[PipelineExecutionOptions] = None,
    ) -> RepositoryIntelligenceRun:
        """Create a persistent RepositoryIntelligenceRun, persist its DAG steps, and queue Stage A/B."""
        if max_child_retries < 0 or max_child_retries > 5:
            raise EntityValidationError("max_child_retries must be between 0 and 5.")

        if pipeline_options is not None:
            resolved_pipe_opts = pipeline_options
            resolved_mode = pipeline_options.execution_mode
        else:
            resolved_mode = execution_mode
            resolved_pipe_opts = PipelineExecutionOptions(execution_mode=resolved_mode)

        repo_stmt = select(Repository).where(Repository.id == repository_id)
        if self._is_postgresql():
            repo_stmt = repo_stmt.with_for_update()
        repo = self.db.scalar(repo_stmt)
        if repo is None:
            raise NotFoundError("Repository", repository_id)

        clean_idem = idempotency_key.strip() if idempotency_key else None
        if clean_idem:
            existing = self.db.scalar(
                select(RepositoryIntelligenceRun).where(
                    RepositoryIntelligenceRun.idempotency_key == clean_idem
                )
            )
            if existing is not None:
                raise ConflictError(
                    f"Intelligence run with idempotency_key '{clean_idem}' already exists.",
                    details={"existing_run_id": existing.id, "idempotency_key": clean_idem},
                )

        ordered_caps, initial_snapshot = self._resolve_plan_capabilities(
            repo,
            requested_capabilities=capabilities,
            snapshot_id=snapshot_id,
            reingest=reingest,
            include_cicd_audit=include_cicd_audit,
        )

        # Normalize snapshot target if reingest / repository.ingest will create a new snapshot
        will_ingest = "repository.ingest" in ordered_caps
        run_snapshot_id = None if (reingest or "repository.ingest" in ordered_caps and initial_snapshot is None) else (
            initial_snapshot.id if initial_snapshot else None
        )
        dedup_key = self.compute_active_dedup_key(
            repository_id,
            run_snapshot_id,
            ordered_caps,
            reingest=bool(reingest or will_ingest),
            execution_mode=resolved_mode,
        )

        existing_active = self.db.scalar(
            select(RepositoryIntelligenceRun).where(
                RepositoryIntelligenceRun.active_dedup_key == dedup_key
            )
        )
        if existing_active is not None:
            raise ConflictError(
                "An equivalent repository intelligence assessment is already active.",
                details={"existing_run_id": existing_active.id, "status": existing_active.status},
            )

        now = datetime.now(timezone.utc)
        options = {
            "reingest": bool(reingest),
            "local_path": local_path.strip() if local_path else None,
            "force_reindex": bool(force_reindex),
            "policy_json": policy_json,
            "max_child_retries": max_child_retries,
            "step_attempts": {cap: 1 for cap in ordered_caps},
            "execution_mode": resolved_mode.value,
            "pipeline_options": resolved_pipe_opts.model_dump(mode="json"),
            "pipeline_retry_count": 0,
        }

        run = RepositoryIntelligenceRun(
            id=str(uuid.uuid4()),
            repository_id=repository_id,
            snapshot_id=run_snapshot_id,
            status=IntelligenceRunStatus.QUEUED.value,
            progress_percent=0.0,
            current_stage="queued",
            requested_capabilities_json=ordered_caps,
            options_json=options,
            started_at=now,
            completed_at=None,
            cancel_requested=False,
            idempotency_key=clean_idem,
            active_dedup_key=dedup_key,
            initiated_by=initiated_by.strip() if initiated_by else None,
            summary_json={},
        )
        self.db.add(run)

        cap_set = set(ordered_caps)
        for cap in ordered_caps:
            spec = CAPABILITY_SPECS[cap]
            hard_deps = [d for d in spec.hard_depends_on if d in cap_set]
            soft_waits = [d for d in spec.wait_for_completion_of if d in cap_set]
            step = IntelligenceRunStep(
                id=str(uuid.uuid4()),
                intelligence_run_id=run.id,
                job_id=None,
                capability=cap,
                stage_group=spec.stage_group,
                execution_order=spec.execution_order,
                status=IntelligenceStepStatus.PENDING_DEPENDENCY.value,
                depends_on_json=hard_deps,
                wait_for_completion_json=soft_waits,
                result_ref_json=None,
            )
            self.db.add(step)

        try:
            self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            raise ConflictError(
                "Duplicate concurrent repository intelligence submission rejected.",
                details={"repository_id": repository_id},
            ) from exc

        # Schedule initial root steps (Stage A or Stage B) transaction-safely
        return self.reconcile_run(run.id)

    def _build_child_job_payload(
        self,
        run: RepositoryIntelligenceRun,
        capability: str,
    ) -> Dict[str, Any]:
        options = dict(run.options_json or {})
        if capability == "repository.ingest":
            payload: Dict[str, Any] = {"mode": "reingest"}
            if options.get("local_path"):
                payload["local_path"] = options["local_path"]
            return payload

        payload = {}
        if run.snapshot_id:
            payload["snapshot_id"] = run.snapshot_id

        if capability == "architecture.analyze" and options.get("policy_json"):
            payload["policy_json"] = options["policy_json"]
        elif capability == "search.index":
            payload["force_reindex"] = bool(options.get("force_reindex", False))
            if options.get("local_path"):
                payload["local_path_override"] = options["local_path"]
        return payload

    def _lock_and_load_run(self, run_id: str) -> RepositoryIntelligenceRun:
        stmt = (
            select(RepositoryIntelligenceRun)
            .where(RepositoryIntelligenceRun.id == run_id)
            .options(
                selectinload(RepositoryIntelligenceRun.steps).selectinload(IntelligenceRunStep.job),
                selectinload(RepositoryIntelligenceRun.snapshot),
            )
        )
        if self._is_postgresql():
            # Lock the parent run row cleanly first (PostgreSQL disallows FOR UPDATE with outer join on some queries)
            lock_row = self.db.scalar(
                select(RepositoryIntelligenceRun.id)
                .where(RepositoryIntelligenceRun.id == run_id)
                .with_for_update()
            )
            if lock_row is None:
                raise NotFoundError("RepositoryIntelligenceRun", run_id)
            self.db.expire_all()
        run = self.db.scalar(stmt)
        if run is None:
            raise NotFoundError("RepositoryIntelligenceRun", run_id)
        return run

    def get_run(self, run_id: str) -> RepositoryIntelligenceRun:
        """Retrieve a persisted intelligence run with ordered steps and linked jobs."""
        run = self.db.scalar(
            select(RepositoryIntelligenceRun)
            .where(RepositoryIntelligenceRun.id == run_id)
            .options(
                selectinload(RepositoryIntelligenceRun.steps).selectinload(IntelligenceRunStep.job),
                selectinload(RepositoryIntelligenceRun.snapshot),
            )
        )
        if run is None:
            raise NotFoundError("RepositoryIntelligenceRun", run_id)
        return run

    def list_runs_for_repository(
        self,
        repository_id: str,
        *,
        status: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Tuple[List[RepositoryIntelligenceRun], int]:
        """List intelligence runs for a repository newest-first."""
        repo = self.db.scalar(select(Repository).where(Repository.id == repository_id))
        if repo is None:
            raise NotFoundError("Repository", repository_id)

        filters = [RepositoryIntelligenceRun.repository_id == repository_id]
        if status:
            clean_status = status.strip().lower()
            try:
                IntelligenceRunStatus(clean_status)
            except ValueError as exc:
                raise EntityValidationError(f"Invalid intelligence run status filter '{status}'.") from exc
            filters.append(RepositoryIntelligenceRun.status == clean_status)

        total = self.db.scalar(
            select(func.count(RepositoryIntelligenceRun.id)).where(*filters)
        ) or 0

        items = list(
            self.db.scalars(
                select(RepositoryIntelligenceRun)
                .where(*filters)
                .options(
                    selectinload(RepositoryIntelligenceRun.steps).selectinload(IntelligenceRunStep.job),
                    selectinload(RepositoryIntelligenceRun.snapshot),
                )
                .order_by(desc(RepositoryIntelligenceRun.created_at), desc(RepositoryIntelligenceRun.id))
                .offset((page - 1) * page_size)
                .limit(page_size)
            ).all()
        )
        return items, total

    def _sync_step_from_job(self, run: RepositoryIntelligenceRun, step: IntelligenceRunStep) -> None:
        if step.job is None:
            return
        job = step.job
        job_status = job.status

        if job_status == JobStatus.QUEUED.value:
            step.status = IntelligenceStepStatus.QUEUED.value
        elif job_status == JobStatus.RUNNING.value:
            step.status = IntelligenceStepStatus.RUNNING.value
        elif job_status == JobStatus.SUCCEEDED.value:
            step.status = IntelligenceStepStatus.SUCCEEDED.value
            spec = CAPABILITY_SPECS[step.capability]
            res = dict(job.result_json or {})
            entity_id = res.get(spec.result_entity_key)
            ref: Dict[str, Any] = {
                "entity_type": spec.result_entity_type,
                spec.result_entity_key: entity_id,
            }
            if res.get("snapshot_id"):
                ref["snapshot_id"] = res["snapshot_id"]
            if step.capability == "repository.ingest" and res.get("snapshot_id") and not run.snapshot_id:
                run.snapshot_id = str(res["snapshot_id"])
            step.result_ref_json = ref
        elif job_status == JobStatus.FAILED.value:
            step.status = IntelligenceStepStatus.FAILED.value
        elif job_status == JobStatus.CANCELLED.value:
            step.status = IntelligenceStepStatus.CANCELLED.value

    def _schedule_ready_steps(self, run: RepositoryIntelligenceRun) -> None:
        if run.cancel_requested:
            for step in run.steps:
                if step.status == IntelligenceStepStatus.PENDING_DEPENDENCY.value:
                    step.status = IntelligenceStepStatus.CANCELLED.value
            return

        step_by_cap = {s.capability: s for s in run.steps}
        active_scheduled = sum(
            1
            for s in run.steps
            if s.status in {IntelligenceStepStatus.QUEUED.value, IntelligenceStepStatus.RUNNING.value}
        )

        job_service = JobService(self.db, registry=self.registry)
        options = dict(run.options_json or {})
        attempts: Dict[str, int] = dict(options.get("step_attempts") or {})
        max_retries = int(options.get("max_child_retries", 0) or 0)

        for step in sorted(run.steps, key=lambda s: s.execution_order):
            if step.status != IntelligenceStepStatus.PENDING_DEPENDENCY.value:
                continue

            hard_deps = list(step.depends_on_json or [])
            # Check hard dependency failure/block/cancel first
            hard_failed = [
                d
                for d in hard_deps
                if d in step_by_cap
                and step_by_cap[d].status
                in {
                    IntelligenceStepStatus.FAILED.value,
                    IntelligenceStepStatus.BLOCKED.value,
                    IntelligenceStepStatus.CANCELLED.value,
                }
            ]
            if hard_failed:
                step.status = IntelligenceStepStatus.BLOCKED.value
                step.result_ref_json = {
                    "blocked_by": hard_failed,
                    "reason": f"Upstream requirement failed or cancelled: {', '.join(hard_failed)}",
                }
                continue

            hard_satisfied = all(
                d not in step_by_cap or step_by_cap[d].status == IntelligenceStepStatus.SUCCEEDED.value
                for d in hard_deps
            )
            if not hard_satisfied:
                continue

            # Soft completion barriers require all referenced upstream steps to have settled terminally
            soft_waits = list(step.wait_for_completion_json or [])
            soft_settled = all(
                w not in step_by_cap
                or step_by_cap[w].status in {t.value for t in TERMINAL_STEP_STATUSES}
                for w in soft_waits
            )
            if not soft_settled:
                continue

            # Ensure a snapshot exists before scheduling non-ingest domain capabilities
            if step.capability != "repository.ingest" and not run.snapshot_id:
                step.status = IntelligenceStepStatus.BLOCKED.value
                step.result_ref_json = {"reason": "No completed repository snapshot available."}
                continue

            if active_scheduled >= MAX_CONCURRENT_SCHEDULED_STEPS_PER_RUN:
                continue

            attempt = int(attempts.get(step.capability, 1) or 1)
            idem_key = f"intel:{run.id}:{step.capability}:attempt:{attempt}"
            existing_job = self.db.scalar(select(Job).where(Job.idempotency_key == idem_key))
            if existing_job is None:
                payload = self._build_child_job_payload(run, step.capability)
                try:
                    existing_job = job_service.create_job(
                        job_type=step.capability,
                        repository_id=run.repository_id,
                        payload=payload,
                        max_retries=max_retries,
                        is_idempotent=True,
                        idempotency_key=idem_key,
                        commit=False,
                    )
                except ConflictError:
                    existing_job = self.db.scalar(select(Job).where(Job.idempotency_key == idem_key))
                    if existing_job is None:
                        raise

            step.job_id = existing_job.id
            step.job = existing_job
            self._sync_step_from_job(run, step)
            if step.status in {IntelligenceStepStatus.QUEUED.value, IntelligenceStepStatus.RUNNING.value}:
                active_scheduled += 1

    def reconcile_run(self, run_id: str) -> RepositoryIntelligenceRun:
        """Synchronize step statuses, schedule runnable DAG stages, and update overall run status."""
        run = self._lock_and_load_run(run_id)
        if run.status in {s.value for s in TERMINAL_INTELLIGENCE_STATUSES}:
            return run

        # 1. Sync every scheduled step from its authoritative persisted Job
        for step in run.steps:
            self._sync_step_from_job(run, step)

        # 2. Propagate DAG readiness / blocks / cancellations
        self._schedule_ready_steps(run)

        # 3. Calculate progress & determine overall status
        jobs_by_id = {s.job.id: s.job for s in run.steps if s.job is not None}
        steps = list(run.steps)

        any_active = any(
            s.status in {IntelligenceStepStatus.QUEUED.value, IntelligenceStepStatus.RUNNING.value}
            for s in steps
        )
        any_pending = any(s.status == IntelligenceStepStatus.PENDING_DEPENDENCY.value for s in steps)

        now = datetime.now(timezone.utc)

        if any_active or any_pending:
            if run.cancel_requested:
                run.status = IntelligenceRunStatus.CANCELLING.value
            else:
                any_running = any(s.status == IntelligenceStepStatus.RUNNING.value for s in steps)
                any_done = any(
                    s.status in {t.value for t in TERMINAL_STEP_STATUSES}
                    for s in steps
                )
                run.status = (
                    IntelligenceRunStatus.RUNNING.value
                    if (any_running or any_done)
                    else IntelligenceRunStatus.QUEUED.value
                )
            run.progress_percent = calculate_intelligence_progress(
                steps,
                previous_progress=run.progress_percent,
                jobs_by_id=jobs_by_id,
            )
            run.current_stage = _derive_active_stage(steps, run.cancel_requested, run.status)
        else:
            # All steps have reached a terminal state
            succeeded = sum(1 for s in steps if s.status == IntelligenceStepStatus.SUCCEEDED.value)
            failed_or_blocked = sum(
                1
                for s in steps
                if s.status in {IntelligenceStepStatus.FAILED.value, IntelligenceStepStatus.BLOCKED.value}
            )
            cancelled_count = sum(1 for s in steps if s.status == IntelligenceStepStatus.CANCELLED.value)

            if run.cancel_requested or (cancelled_count > 0 and failed_or_blocked == 0 and succeeded < len(steps)):
                run.status = IntelligenceRunStatus.CANCELLED.value
                run.error_code = run.error_code or "INTELLIGENCE_RUN_CANCELLED"
                run.error_summary = run.error_summary or "Repository intelligence assessment cancelled."
            elif succeeded == len(steps):
                run.status = IntelligenceRunStatus.SUCCEEDED.value
                run.error_code = None
                run.error_summary = None
            elif succeeded > 0 and (failed_or_blocked > 0 or cancelled_count > 0):
                run.status = IntelligenceRunStatus.PARTIALLY_SUCCEEDED.value
                failed_names = [
                    s.capability
                    for s in steps
                    if s.status in {IntelligenceStepStatus.FAILED.value, IntelligenceStepStatus.BLOCKED.value}
                ]
                run.error_code = "PARTIAL_INTELLIGENCE_FAILURE"
                run.error_summary = sanitize_error_summary(
                    f"Completed with partial failures in: {', '.join(failed_names)}."
                )
            else:
                run.status = IntelligenceRunStatus.FAILED.value
                failed_names = [s.capability for s in steps if s.status == IntelligenceStepStatus.FAILED.value]
                run.error_code = "INTELLIGENCE_RUN_FAILED"
                run.error_summary = sanitize_error_summary(
                    f"Assessment failed in: {', '.join(failed_names) or 'pipeline execution'}."
                )

            run.progress_percent = (
                100.0
                if run.status == IntelligenceRunStatus.SUCCEEDED.value
                else calculate_intelligence_progress(
                    steps,
                    previous_progress=run.progress_percent,
                    jobs_by_id=jobs_by_id,
                )
            )
            run.current_stage = run.status
            run.completed_at = now
            run.active_dedup_key = None
            try:
                aggregated = IntelligenceAggregatorService(self.db).aggregate_run(run)
                run.summary_json = {
                    "totals": aggregated["totals"],
                    "step_counts": aggregated["step_counts"],
                }
            except Exception as exc:
                logger.warning("Summary aggregation skipped for intelligence run [%s]: %s", run.id, exc)

        target_terminal_status = run.status
        should_materialize = (
            not (any_active or any_pending)
            and bool(run.snapshot_id)
            and target_terminal_status in {
                IntelligenceRunStatus.SUCCEEDED.value,
                IntelligenceRunStatus.PARTIALLY_SUCCEEDED.value,
            }
        )
        run.updated_at = now

        if should_materialize:
            target_progress = run.progress_percent
            target_error_code = run.error_code
            target_error_summary = run.error_summary
            target_completed_at = run.completed_at
            run.status = IntelligenceRunStatus.RUNNING.value
            run.current_stage = "correlating_intelligence"
            run.completed_at = None
            self.db.commit()

            pipe_result = self._materialize_domain_and_correlations(run_id)

            final_run = self._lock_and_load_run(run_id)
            run_opts = dict(final_run.options_json or {})
            mode_str = str(run_opts.get("execution_mode") or IntelligenceExecutionMode.INTELLIGENCE_ONLY.value)

            resolved_status = target_terminal_status
            resolved_error_code = target_error_code
            resolved_error_summary = target_error_summary

            if pipe_result is not None:
                summary_copy = dict(final_run.summary_json or {})
                summary_copy["pipeline_orchestration"] = pipe_result.model_dump(mode="json")
                final_run.summary_json = summary_copy

                if mode_str != IntelligenceExecutionMode.INTELLIGENCE_ONLY.value:
                    if pipe_result.overall_status == OverallOrchestrationStatus.FAILED:
                        resolved_status = (
                            IntelligenceRunStatus.PARTIALLY_SUCCEEDED.value
                            if target_terminal_status == IntelligenceRunStatus.SUCCEEDED.value
                            else IntelligenceRunStatus.FAILED.value
                        )
                        failed_stages = [e.stage_name for e in pipe_result.errors] or ["pipeline"]
                        resolved_error_code = "PIPELINE_STAGE_FAILURE"
                        resolved_error_summary = sanitize_error_summary(
                            f"Downstream orchestration failed in: {', '.join(failed_stages)}."
                        )
                    elif pipe_result.overall_status == OverallOrchestrationStatus.PARTIALLY_COMPLETED:
                        resolved_status = IntelligenceRunStatus.PARTIALLY_SUCCEEDED.value
                        failed_stages = [e.stage_name for e in pipe_result.errors] or ["downstream_stage"]
                        resolved_error_code = "PARTIAL_INTELLIGENCE_FAILURE"
                        resolved_error_summary = sanitize_error_summary(
                            f"Completed with partial downstream failures in: {', '.join(failed_stages)}."
                        )

            final_run.status = resolved_status
            final_run.current_stage = resolved_status
            final_run.progress_percent = (
                target_progress
                if resolved_status == IntelligenceRunStatus.SUCCEEDED.value
                else min(float(target_progress or 0.0), 99.9)
            )
            final_run.error_code = resolved_error_code
            final_run.error_summary = resolved_error_summary
            final_run.completed_at = target_completed_at
            final_run.active_dedup_key = None
            final_run.updated_at = datetime.now(timezone.utc)
            self.db.commit()
        else:
            self.db.commit()

        return self.get_run(run_id)

    def orchestrate_snapshot(
        self,
        repository_id: str,
        snapshot_id: str,
        *,
        options: Optional[PipelineExecutionOptions] = None,
        intelligence_run_id: Optional[str] = None,
        retry_count: int = 0,
    ) -> PipelineOrchestrationResult:
        """Run synchronous intelligence -> decision -> strategy -> plan orchestration on a completed snapshot."""
        return IntelligenceToPlanningCoordinator(self.db).execute_snapshot(
            repository_id,
            snapshot_id,
            options=options,
            intelligence_run_id=intelligence_run_id,
            retry_count=retry_count,
        )

    def _materialize_domain_and_correlations(
        self, run_id: str
    ) -> Optional[PipelineOrchestrationResult]:
        """Execute Phases 5.1-5.5.3 orchestration cleanly for a settled RepositoryIntelligenceRun."""
        run = self.get_run(run_id)
        if not run.snapshot_id:
            return None

        raw_opts = dict(run.options_json or {})
        raw_pipe = dict(raw_opts.get("pipeline_options") or {})
        if "execution_mode" not in raw_pipe and raw_opts.get("execution_mode"):
            raw_pipe["execution_mode"] = raw_opts["execution_mode"]
        try:
            opts = PipelineExecutionOptions(**raw_pipe)
        except Exception:
            opts = PipelineExecutionOptions()

        retry_cnt = int(raw_opts.get("pipeline_retry_count", 0) or 0)
        return IntelligenceToPlanningCoordinator(self.db).execute_snapshot(
            run.repository_id,
            run.snapshot_id,
            options=opts,
            intelligence_run_id=run.id,
            retry_count=retry_cnt,
            allow_reuse_in_planning_mode=(
                opts.execution_mode == IntelligenceExecutionMode.PLANNING_ENABLED
                or retry_cnt > 0
            ),
        )

    def on_child_job_update(self, job_id: str) -> Optional[RepositoryIntelligenceRun]:
        """Reconcile any parent intelligence run linked to child job_id."""
        run_id = self.db.scalar(
            select(IntelligenceRunStep.intelligence_run_id).where(IntelligenceRunStep.job_id == job_id)
        )
        if not run_id:
            return None
        return self.reconcile_run(run_id)

    def reconcile_active_runs(self) -> int:
        """Recover and advance any active intelligence runs whose child jobs finished across restarts."""
        active_ids = list(
            self.db.scalars(
                select(RepositoryIntelligenceRun.id).where(
                    RepositoryIntelligenceRun.status.in_(
                        [
                            IntelligenceRunStatus.QUEUED.value,
                            IntelligenceRunStatus.RUNNING.value,
                            IntelligenceRunStatus.CANCELLING.value,
                        ]
                    )
                )
            ).all()
        )
        count = 0
        for run_id in active_ids:
            try:
                self.reconcile_run(run_id)
                count += 1
            except Exception as exc:
                logger.warning("Failed reconciling intelligence run [%s]: %s", run_id, exc)
                self.db.rollback()
        return count

    def cancel_run(self, run_id: str, *, reason: Optional[str] = None) -> RepositoryIntelligenceRun:
        """Cooperatively cancel an active intelligence run and propagate cancellation to child jobs."""
        run = self._lock_and_load_run(run_id)
        current = IntelligenceRunStatus(run.status)
        if current in TERMINAL_INTELLIGENCE_STATUSES:
            raise ConflictError(
                f"Cannot cancel intelligence run '{run_id}' in terminal status '{run.status}'.",
                details={"run_id": run_id, "status": run.status},
            )

        now = datetime.now(timezone.utc)
        clean_reason = sanitize_error_summary(reason) if reason else "Intelligence run cancellation requested."
        run.cancel_requested = True
        run.error_code = "INTELLIGENCE_RUN_CANCELLED"
        run.error_summary = clean_reason
        run.updated_at = now
        self.db.commit()

        # Propagate cancellation to active child jobs
        job_service = JobService(self.db, registry=self.registry)
        refreshed = self.get_run(run_id)
        for step in refreshed.steps:
            if not step.job_id:
                continue
            child = step.job
            if child and child.status in {JobStatus.QUEUED.value, JobStatus.RUNNING.value}:
                try:
                    job_service.request_cancellation(child.id, reason=clean_reason)
                except ConflictError:
                    pass

        return self.reconcile_run(run_id)

    def retry_failed_steps(
        self,
        run_id: str,
        *,
        capabilities: Optional[Sequence[str]] = None,
    ) -> RepositoryIntelligenceRun:
        """Retry failed/blocked steps of a failed or partially_succeeded run without rerunning succeeded steps."""
        run = self._lock_and_load_run(run_id)
        current = IntelligenceRunStatus(run.status)
        if current not in {
            IntelligenceRunStatus.PARTIALLY_SUCCEEDED,
            IntelligenceRunStatus.FAILED,
        }:
            raise ConflictError(
                f"Only 'failed' or 'partially_succeeded' intelligence runs can be retried (status: '{run.status}').",
                details={"run_id": run_id, "status": run.status},
            )

        # Enforce snapshot boundary: never silently reuse stale partial results if repository advanced
        if run.snapshot_id:
            latest_completed = self.db.scalar(
                select(RepositorySnapshot)
                .where(
                    RepositorySnapshot.repository_id == run.repository_id,
                    RepositorySnapshot.status == "completed",
                )
                .order_by(desc(RepositorySnapshot.started_at))
                .limit(1)
            )
            if latest_completed is not None and latest_completed.id != run.snapshot_id:
                raise ConflictError(
                    "Repository snapshot has changed since this run started; start a new intelligence run instead.",
                    details={
                        "run_id": run_id,
                        "run_snapshot_id": run.snapshot_id,
                        "latest_snapshot_id": latest_completed.id,
                    },
                )

        requested_filter: Optional[FrozenSet[str]] = (
            frozenset(c.strip() for c in capabilities if c and c.strip())
            if capabilities is not None
            else None
        )
        if requested_filter is not None:
            step_caps = {s.capability for s in run.steps}
            unknown = requested_filter - step_caps
            if unknown:
                raise EntityValidationError(
                    f"Capabilities not part of this run: {sorted(unknown)}.",
                    details={"unknown_capabilities": sorted(unknown)},
                )

        eligible = [
            s
            for s in run.steps
            if s.status
            in {
                IntelligenceStepStatus.FAILED.value,
                IntelligenceStepStatus.BLOCKED.value,
            }
            and (requested_filter is None or s.capability in requested_filter)
        ]
        pipe_partial = bool(
            (run.summary_json or {})
            .get("pipeline_orchestration", {})
            .get("partial_completion")
        )
        can_retry_pipeline = not eligible and capabilities is None and pipe_partial
        if not eligible and not can_retry_pipeline:
            raise ConflictError(
                "No failed or blocked steps match the retry request.",
                details={"run_id": run_id},
            )

        raw_mode = str(
            (run.options_json or {}).get("execution_mode")
            or IntelligenceExecutionMode.INTELLIGENCE_ONLY.value
        )
        try:
            resolved_mode = IntelligenceExecutionMode(raw_mode)
        except ValueError:
            resolved_mode = IntelligenceExecutionMode.INTELLIGENCE_ONLY

        dedup_key = self.compute_active_dedup_key(
            run.repository_id,
            run.snapshot_id,
            run.requested_capabilities_json or [],
            reingest=bool((run.options_json or {}).get("reingest", False)),
            execution_mode=resolved_mode,
        )
        other_active = self.db.scalar(
            select(RepositoryIntelligenceRun).where(
                RepositoryIntelligenceRun.active_dedup_key == dedup_key,
                RepositoryIntelligenceRun.id != run.id,
            )
        )
        if other_active is not None:
            raise ConflictError(
                "Cannot retry while another equivalent intelligence run is active.",
                details={"existing_run_id": other_active.id},
            )

        options = dict(run.options_json or {})
        attempts: Dict[str, int] = dict(options.get("step_attempts") or {})
        for step in eligible:
            attempts[step.capability] = int(attempts.get(step.capability, 1) or 1) + 1
            step.status = IntelligenceStepStatus.PENDING_DEPENDENCY.value
            step.job_id = None
            step.result_ref_json = None

        options["step_attempts"] = attempts
        if can_retry_pipeline or pipe_partial:
            options["pipeline_retry_count"] = int(options.get("pipeline_retry_count", 0) or 0) + 1
        run.options_json = options
        self._validate_transition(current, IntelligenceRunStatus.RUNNING)
        run.status = IntelligenceRunStatus.RUNNING.value
        run.cancel_requested = False
        run.error_code = None
        run.error_summary = None
        run.completed_at = None
        run.active_dedup_key = dedup_key
        run.updated_at = datetime.now(timezone.utc)
        self.db.commit()

        return self.reconcile_run(run.id)
