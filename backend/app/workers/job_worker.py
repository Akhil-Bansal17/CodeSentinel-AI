"""Worker runtime execution engine for CodeSentinel AI 2.0 persistent jobs."""

import asyncio
from contextlib import contextmanager
import inspect
import threading
import time
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple
import uuid

from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend.app.core.config import settings
from backend.app.core.database import SessionLocal
from backend.app.core.logging import logger
from backend.app.handlers.base import JobCancelledException, JobContext, JobHandler
from backend.app.handlers.registry import JobHandlerRegistry, default_job_registry
from backend.app.models.job import Job
from backend.app.services.job_service import JobService


class JobWorker:
    """Claims queued persistent jobs, maintains active heartbeats, and executes handlers safely."""

    def __init__(
        self,
        *,
        session_factory: Callable[[], Session] = SessionLocal,
        registry: JobHandlerRegistry = default_job_registry,
        worker_id: Optional[str] = None,
        job_types: Optional[List[str]] = None,
        stale_after_seconds: int = 300,
        heartbeat_interval_seconds: Optional[float] = None,
    ) -> None:
        self.session_factory = session_factory
        self.registry = registry
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex[:12]}"
        self.job_types = job_types
        self.stale_after_seconds = stale_after_seconds
        self.heartbeat_interval_seconds = (
            settings.WORKER_HEARTBEAT_INTERVAL_SECONDS
            if heartbeat_interval_seconds is None
            else heartbeat_interval_seconds
        )
        self._heartbeat_lock = threading.Lock()
        self._heartbeat_cond = threading.Condition(self._heartbeat_lock)
        self.heartbeats_sent: int = 0

    def wait_for_heartbeats(self, target_count: int, *, timeout: float = 5.0) -> int:
        """Block deterministically until at least target_count heartbeats commit or timeout."""
        with self._heartbeat_cond:
            self._heartbeat_cond.wait_for(
                lambda: self.heartbeats_sent >= target_count,
                timeout=timeout,
            )
            return self.heartbeats_sent

    @contextmanager
    def _session_scope(self) -> Iterator[Session]:
        db = self.session_factory()
        try:
            yield db
        finally:
            db.close()

    @staticmethod
    def _detach_result(db: Session, job: Job) -> Job:
        """Ensure returned Job snapshot retains loaded attributes after session close."""
        db.refresh(job)
        db.expunge(job)
        return job

    def _notify_intelligence_orchestrator(self, db: Session, job_id: str) -> None:
        """Notify parent intelligence run orchestrator cleanly after a child job updates."""
        try:
            from backend.app.services.intelligence.orchestrator import IntelligenceOrchestratorService

            IntelligenceOrchestratorService(db, registry=self.registry).on_child_job_update(job_id)
        except Exception as exc:
            logger.warning("Intelligence orchestrator notification skipped for job [%s]: %s", job_id, exc)
            try:
                db.rollback()
            except Exception:
                pass

    def recover_interrupted_jobs(self) -> Dict[str, int]:
        """Recover any interrupted running jobs whose heartbeat expired and advance stranded intelligence runs."""
        with self._session_scope() as db:
            service = JobService(db, registry=self.registry)
            summary = service.recover_stale_jobs(stale_after_seconds=self.stale_after_seconds)
            try:
                from backend.app.services.intelligence.orchestrator import IntelligenceOrchestratorService

                IntelligenceOrchestratorService(db, registry=self.registry).reconcile_active_runs()
            except Exception as exc:
                logger.warning("Intelligence run reconciliation skipped during recovery: %s", exc)
            return summary

    def _build_context(self, db: Session, service: JobService, job: Job) -> JobContext:
        return JobContext(
            job_id=job.id,
            job_type=job.job_type,
            repository_id=job.repository_id,
            payload=dict(job.payload_json or {}),
            db=db,
            progress_callback=lambda pct, stage=None: service.update_progress(
                job.id, pct, current_stage=stage
            ),
            cancellation_check_callback=lambda: service.is_cancellation_requested(job.id),
        )

    @contextmanager
    def _heartbeat_guard(self, db: Session, job_id: str) -> Iterator[None]:
        """Run isolated periodic heartbeat updates on a separate session while handler executes.

        Stops and joins the heartbeat thread strictly before completion/failure finalization
        begins so heartbeat writes cannot collide with terminal status commits.
        """
        interval = self.heartbeat_interval_seconds
        bind = db.get_bind()
        is_single_conn_pool = bind is not None and isinstance(bind.pool, StaticPool)

        if interval is None or interval <= 0 or is_single_conn_pool:
            yield
            return

        stop_event = threading.Event()

        def _beat_loop() -> None:
            next_deadline = time.monotonic() + interval
            while True:
                remaining = next_deadline - time.monotonic()
                if remaining > 0.0 and stop_event.wait(timeout=remaining):
                    break
                if stop_event.is_set():
                    break
                try:
                    with self._session_scope() as hb_db:
                        hb_svc = JobService(hb_db, registry=None)
                        if hb_svc.touch_heartbeat(job_id, self.worker_id):
                            with self._heartbeat_cond:
                                self.heartbeats_sent += 1
                                self._heartbeat_cond.notify_all()
                except Exception as exc:
                    logger.debug("Heartbeat update skipped for job [%s]: %s", job_id, exc)
                next_deadline = max(time.monotonic(), next_deadline + interval)

        thread = threading.Thread(
            target=_beat_loop,
            name=f"job-heartbeat-{job_id[:8]}",
            daemon=True,
        )
        thread.start()
        try:
            yield
        finally:
            stop_event.set()
            thread.join(timeout=max(interval * 2.0, 2.0))

    def _prepare_job(
        self,
        db: Session,
        service: JobService,
    ) -> Tuple[Optional[Job], Optional[JobHandler], Optional[JobContext]]:
        """Claim next eligible job and resolve its handler/context, or finalize early termination."""
        job = service.claim_next_job(self.worker_id, job_types=self.job_types)
        if job is None:
            return None, None, None

        handler = self.registry.get(job.job_type)
        if handler is None:
            failed = service.record_failure(
                job.id,
                f"No handler registered for job_type '{job.job_type}'.",
                error_code="HANDLER_NOT_FOUND",
                allow_retry=False,
            )
            return self._detach_result(db, failed), None, None

        if service.is_cancellation_requested(job.id):
            cancelled = service.finalize_cancellation(
                job.id,
                reason="Cancelled before handler execution started.",
            )
            return self._detach_result(db, cancelled), None, None

        return job, handler, self._build_context(db, service, job)

    def _finalize_success(
        self,
        db: Session,
        service: JobService,
        job_id: str,
        job_type: str,
        started_monotonic: float,
        result: Any,
    ) -> Job:
        """Record completion cleanly unless cancellation was requested mid-flight."""
        duration_s = round(time.monotonic() - started_monotonic, 3)
        if service.is_cancellation_requested(job_id):
            cancelled = service.finalize_cancellation(
                job_id,
                reason="Cancellation requested before completion commit.",
            )
            logger.info(
                "Worker [%s] job=%s type=%s duration=%.3fs outcome=%s",
                self.worker_id,
                job_id,
                job_type,
                duration_s,
                cancelled.status,
            )
            detached = self._detach_result(db, cancelled)
            self._notify_intelligence_orchestrator(db, job_id)
            return detached

        if result is not None and not isinstance(result, dict):
            result = {"output": result}

        succeeded = service.mark_succeeded(job_id, result_json=result)
        logger.info(
            "Worker [%s] job=%s type=%s duration=%.3fs outcome=%s",
            self.worker_id,
            job_id,
            job_type,
            duration_s,
            succeeded.status,
        )
        detached = self._detach_result(db, succeeded)
        self._notify_intelligence_orchestrator(db, job_id)
        return detached

    def _finalize_exception(
        self,
        db: Session,
        service: JobService,
        job_id: str,
        job_type: str,
        started_monotonic: float,
        exc: Exception,
    ) -> Job:
        """Roll back dirty handler DB work and transition job cleanly on cancellation or failure."""
        db.rollback()
        duration_s = round(time.monotonic() - started_monotonic, 3)

        if isinstance(exc, JobCancelledException):
            cancelled = service.finalize_cancellation(
                job_id,
                reason=str(exc) or "Job cancelled during execution.",
            )
            logger.info(
                "Worker [%s] job=%s type=%s duration=%.3fs outcome=%s",
                self.worker_id,
                job_id,
                job_type,
                duration_s,
                cancelled.status,
            )
            detached = self._detach_result(db, cancelled)
            self._notify_intelligence_orchestrator(db, job_id)
            return detached

        logger.exception("Unhandled error while executing job [%s] type=%s", job_id, job_type)
        failed = service.record_failure(
            job_id,
            exc,
            error_code="HANDLER_EXECUTION_ERROR",
            allow_retry=True,
        )
        outcome = "requeued" if failed.status == "queued" else failed.status
        logger.info(
            "Worker [%s] job=%s type=%s duration=%.3fs outcome=%s",
            self.worker_id,
            job_id,
            job_type,
            duration_s,
            outcome,
        )
        detached = self._detach_result(db, failed)
        self._notify_intelligence_orchestrator(db, job_id)
        return detached

    def run_once(self) -> Optional[Job]:
        """Claim and execute at most one eligible queued job synchronously."""
        with self._session_scope() as db:
            service = JobService(db, registry=self.registry)
            job, handler, context = self._prepare_job(db, service)
            if job is None or handler is None or context is None:
                return job

            job_id, job_type = job.id, job.job_type
            started = time.monotonic()
            try:
                with self._heartbeat_guard(db, job_id):
                    raw_result = handler.execute(context)
                    result = asyncio.run(raw_result) if inspect.isawaitable(raw_result) else raw_result
            except Exception as exc:
                return self._finalize_exception(db, service, job_id, job_type, started, exc)

            return self._finalize_success(db, service, job_id, job_type, started, result)

    async def arun_once(self) -> Optional[Job]:
        """Claim and execute at most one eligible queued job within an async event loop."""
        with self._session_scope() as db:
            service = JobService(db, registry=self.registry)
            job, handler, context = self._prepare_job(db, service)
            if job is None or handler is None or context is None:
                return job

            job_id, job_type = job.id, job.job_type
            started = time.monotonic()
            try:
                with self._heartbeat_guard(db, job_id):
                    raw_result = handler.execute(context)
                    result = await raw_result if inspect.isawaitable(raw_result) else raw_result
            except Exception as exc:
                return self._finalize_exception(db, service, job_id, job_type, started, exc)

            return self._finalize_success(db, service, job_id, job_type, started, result)

    def run_pending(self, *, max_jobs: int = 100) -> List[Job]:
        """Execute up to max_jobs queued jobs sequentially until queue is drained."""
        processed: List[Job] = []
        for _ in range(max_jobs):
            job = self.run_once()
            if job is None:
                break
            processed.append(job)
        return processed

    def run_loop(
        self,
        *,
        poll_interval_seconds: float = 1.0,
        stop_event: Optional[threading.Event] = None,
        max_iterations: Optional[int] = None,
        recover_on_start: bool = True,
    ) -> int:
        """Poll for queued jobs until stopped or max_iterations is reached."""
        if recover_on_start:
            recovery_counts = self.recover_interrupted_jobs()
            if any(recovery_counts.values()):
                logger.info("Worker [%s] stale recovery summary: %s", self.worker_id, recovery_counts)

        iterations = 0
        executed_count = 0
        while True:
            if stop_event is not None and stop_event.is_set():
                break
            if max_iterations is not None and iterations >= max_iterations:
                break
            iterations += 1

            job = self.run_once()
            if job is not None:
                executed_count += 1
                continue

            if stop_event is not None:
                if stop_event.wait(timeout=poll_interval_seconds):
                    break
            else:
                time.sleep(poll_interval_seconds)

        return executed_count
