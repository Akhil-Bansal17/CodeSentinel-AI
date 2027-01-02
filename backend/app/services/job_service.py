"""Persistent job lifecycle and execution coordination service for CodeSentinel AI 2.0."""

from datetime import datetime, timedelta, timezone
import re
from typing import Any, Dict, List, Optional, Tuple
import uuid

from sqlalchemy import desc, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.core.exceptions import (
    ConflictError,
    EntityValidationError,
    NotFoundError,
)
from backend.app.core.logging import logger, sanitize_log_text
from backend.app.handlers.registry import JobHandlerRegistry, default_job_registry
from backend.app.models.base import Repository
from backend.app.models.job import Job, JobStatus, TERMINAL_JOB_STATUSES

MAX_ERROR_SUMMARY_LENGTH = 500
_EXTRA_SECRET_PATTERNS = (
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{10,}\b"), "******"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{10,}\b"), "******"),
)

# Direct manual/caller transitions allowed via explicit transition guard.
_ALLOWED_DIRECT_TRANSITIONS = {
    JobStatus.QUEUED: frozenset({JobStatus.RUNNING, JobStatus.CANCELLED}),
    JobStatus.RUNNING: frozenset({JobStatus.SUCCEEDED, JobStatus.FAILED, JobStatus.CANCELLED}),
    JobStatus.SUCCEEDED: frozenset(),
    JobStatus.FAILED: frozenset(),
    JobStatus.CANCELLED: frozenset(),
}


def sanitize_error_summary(error: Any) -> str:
    """Produce a bounded, credential-redacted error summary safe for persistence and APIs."""
    raw = str(error) if error is not None else "Unknown error"
    collapsed = " ".join(line.strip() for line in raw.splitlines() if line.strip()) or "Unknown error"
    cleaned = sanitize_log_text(collapsed)
    for pattern, replacement in _EXTRA_SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    if len(cleaned) > MAX_ERROR_SUMMARY_LENGTH:
        return cleaned[: MAX_ERROR_SUMMARY_LENGTH - 3] + "..."
    return cleaned


def _parse_job_status(value: str | JobStatus) -> JobStatus:
    """Validate and coerce a job status value into JobStatus."""
    if isinstance(value, JobStatus):
        return value
    try:
        return JobStatus(str(value).strip().lower())
    except ValueError as exc:
        raise EntityValidationError(
            f"Invalid job status '{value}'. Allowed values: {[s.value for s in JobStatus]}."
        ) from exc


class JobService:
    """Transaction-safe service managing persistent job creation, claiming, state transitions, and recovery."""

    def __init__(
        self,
        db: Session,
        registry: Optional[JobHandlerRegistry] = default_job_registry,
    ) -> None:
        self.db = db
        self.registry = registry

    def create_job(
        self,
        *,
        job_type: str,
        repository_id: Optional[str] = None,
        payload: Optional[Dict[str, Any]] = None,
        max_retries: int = 0,
        is_idempotent: bool = True,
        idempotency_key: Optional[str] = None,
        commit: bool = True,
    ) -> Job:
        """Validate inputs and persist a new job in 'queued' status."""
        clean_type = (job_type or "").strip()
        if not clean_type:
            raise EntityValidationError("job_type is required.")
        if max_retries < 0 or max_retries > 10:
            raise EntityValidationError("max_retries must be between 0 and 10.")

        normalized_payload = dict(payload or {})
        effective_idempotent = bool(is_idempotent)

        if self.registry is not None:
            handler = self.registry.require(clean_type)
            if handler.requires_repository and not repository_id:
                raise EntityValidationError(
                    f"Job type '{clean_type}' requires a 'repository_id'.",
                    details={"job_type": clean_type},
                )
            try:
                normalized_payload = handler.validate_payload(normalized_payload)
            except EntityValidationError:
                raise
            except ValueError as exc:
                raise EntityValidationError(str(exc), details={"job_type": clean_type}) from exc
            # Enforce handler non-idempotency conservatively so unsafe auto-retries never occur
            effective_idempotent = bool(is_idempotent and handler.is_idempotent)

        if repository_id is not None:
            repo = self.db.scalar(select(Repository).where(Repository.id == repository_id))
            if not repo:
                raise NotFoundError("Repository", repository_id)

        clean_key = idempotency_key.strip() if idempotency_key else None
        if clean_key:
            existing = self.db.scalar(select(Job).where(Job.idempotency_key == clean_key))
            if existing is not None:
                raise ConflictError(
                    f"Job with idempotency_key '{clean_key}' already exists.",
                    details={"existing_job_id": existing.id, "idempotency_key": clean_key},
                )

        now = datetime.now(timezone.utc)
        job = Job(
            id=str(uuid.uuid4()),
            job_type=clean_type,
            status=JobStatus.QUEUED.value,
            repository_id=repository_id,
            payload_json=normalized_payload,
            result_json=None,
            progress_percent=0.0,
            current_stage="queued",
            retry_count=0,
            max_retries=max_retries,
            is_idempotent=effective_idempotent,
            cancel_requested=False,
            idempotency_key=clean_key,
            created_at=now,
            updated_at=now,
        )
        self.db.add(job)
        try:
            if commit:
                self.db.commit()
            else:
                with self.db.begin_nested():
                    self.db.flush()
        except IntegrityError as exc:
            if commit:
                self.db.rollback()
            raise ConflictError(
                "Duplicate job submission violates uniqueness constraints.",
                details={"idempotency_key": clean_key},
            ) from exc

        if commit:
            self.db.refresh(job)
        logger.info("Created persistent job [%s] type=%s repo=%s", job.id, job.job_type, job.repository_id)
        return job

    def get_job(self, job_id: str) -> Job:
        """Retrieve a job by ID or raise NotFoundError."""
        job = self.db.scalar(select(Job).where(Job.id == job_id))
        if not job:
            raise NotFoundError("Job", job_id)
        return job

    def list_jobs(
        self,
        *,
        repository_id: Optional[str] = None,
        status: Optional[str | JobStatus] = None,
        job_type: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
    ) -> Tuple[List[Job], int]:
        """List jobs with pagination and deterministic reverse-chronological ordering."""
        filters = []
        if repository_id:
            filters.append(Job.repository_id == repository_id)
        if status is not None:
            parsed_status = _parse_job_status(status)
            filters.append(Job.status == parsed_status.value)
        if job_type:
            filters.append(Job.job_type == job_type.strip())

        count_stmt = select(func.count(Job.id))
        if filters:
            count_stmt = count_stmt.where(*filters)
        total = int(self.db.scalar(count_stmt) or 0)

        offset = (page - 1) * page_size
        stmt = select(Job)
        if filters:
            stmt = stmt.where(*filters)
        stmt = stmt.order_by(desc(Job.created_at), desc(Job.id)).offset(offset).limit(page_size)
        items = list(self.db.scalars(stmt).all())
        return items, total

    def validate_transition(self, current: JobStatus, target: JobStatus) -> None:
        """Validate direct lifecycle state transitions and reject invalid paths."""
        allowed = _ALLOWED_DIRECT_TRANSITIONS.get(current, frozenset())
        if target not in allowed:
            raise ConflictError(
                f"Invalid job state transition from '{current.value}' to '{target.value}'.",
                details={"current_status": current.value, "target_status": target.value},
            )

    def transition_status(self, job_id: str, target_status: str | JobStatus) -> Job:
        """Explicitly validate and perform a direct status transition."""
        job = self.get_job(job_id)
        current = _parse_job_status(job.status)
        target = _parse_job_status(target_status)
        self.validate_transition(current, target)

        now = datetime.now(timezone.utc)
        job.status = target.value
        job.updated_at = now
        if target == JobStatus.RUNNING and job.started_at is None:
            job.started_at = now
            job.heartbeat_at = now
        elif target in TERMINAL_JOB_STATUSES and job.completed_at is None:
            job.completed_at = now
            if target == JobStatus.SUCCEEDED:
                job.progress_percent = 100.0
                job.current_stage = "completed"
            elif target == JobStatus.FAILED:
                job.current_stage = "failed"
            elif target == JobStatus.CANCELLED:
                job.cancel_requested = True
                job.current_stage = "cancelled"

        self.db.commit()
        self.db.refresh(job)
        return job

    def claim_job(self, job_id: str, worker_id: str) -> Job:
        """Atomically claim a specific queued job for execution by worker_id."""
        clean_worker = (worker_id or "").strip()
        if not clean_worker:
            raise EntityValidationError("worker_id is required to claim a job.")

        job = self.get_job(job_id)
        current = _parse_job_status(job.status)
        self.validate_transition(current, JobStatus.RUNNING)
        if job.cancel_requested:
            raise ConflictError(
                f"Cannot claim job '{job_id}' because cancellation has already been requested.",
                details={"job_id": job_id, "status": job.status},
            )

        now = datetime.now(timezone.utc)
        res = self.db.execute(
            update(Job)
            .where(
                Job.id == job_id,
                Job.status == JobStatus.QUEUED.value,
                Job.cancel_requested.is_(False),
            )
            .values(
                status=JobStatus.RUNNING.value,
                worker_id=clean_worker,
                started_at=now,
                heartbeat_at=now,
                updated_at=now,
                current_stage="claimed",
            )
        )
        self.db.commit()
        if res.rowcount != 1:
            raise ConflictError(
                f"Job '{job_id}' could not be claimed because it was already claimed or cancelled.",
                details={"job_id": job_id},
            )

        claimed = self.get_job(job_id)
        self.db.refresh(claimed)
        logger.info("Worker [%s] claimed job [%s] type=%s", clean_worker, claimed.id, claimed.job_type)
        return claimed

    def claim_next_job(
        self,
        worker_id: str,
        *,
        job_types: Optional[List[str]] = None,
        max_attempts: int = 5,
    ) -> Optional[Job]:
        """Safely claim the next eligible queued job in FIFO order.

        Uses PostgreSQL FOR UPDATE SKIP LOCKED when running on PostgreSQL, paired with
        an atomic compare-and-set UPDATE (WHERE status='queued' AND cancel_requested=false)
        to prevent duplicate execution across concurrent workers on any database backend.
        """
        clean_worker = (worker_id or "").strip()
        if not clean_worker:
            raise EntityValidationError("worker_id is required to claim a job.")

        dialect_name = self.db.bind.dialect.name if self.db.bind is not None else ""

        for _ in range(max_attempts):
            stmt = select(Job.id).where(
                Job.status == JobStatus.QUEUED.value,
                Job.cancel_requested.is_(False),
            )
            if job_types:
                stmt = stmt.where(Job.job_type.in_(job_types))
            stmt = stmt.order_by(Job.created_at.asc(), Job.id.asc()).limit(1)

            if dialect_name == "postgresql":
                stmt = stmt.with_for_update(skip_locked=True)

            candidate_id = self.db.scalar(stmt)
            if not candidate_id:
                self.db.rollback()
                return None

            now = datetime.now(timezone.utc)
            res = self.db.execute(
                update(Job)
                .where(
                    Job.id == candidate_id,
                    Job.status == JobStatus.QUEUED.value,
                    Job.cancel_requested.is_(False),
                )
                .values(
                    status=JobStatus.RUNNING.value,
                    worker_id=clean_worker,
                    started_at=now,
                    heartbeat_at=now,
                    updated_at=now,
                    current_stage="claimed",
                )
            )
            self.db.commit()

            if res.rowcount == 1:
                claimed = self.get_job(candidate_id)
                self.db.refresh(claimed)
                logger.info("Worker [%s] claimed next job [%s] type=%s", clean_worker, claimed.id, claimed.job_type)
                return claimed

        return None

    def update_progress(
        self,
        job_id: str,
        progress_percent: float,
        *,
        current_stage: Optional[str] = None,
        touch_heartbeat: bool = True,
    ) -> Job:
        """Update execution progress and optional stage for a running job."""
        if progress_percent < 0.0 or progress_percent > 100.0:
            raise EntityValidationError("progress_percent must be between 0.0 and 100.0.")

        job = self.get_job(job_id)
        if _parse_job_status(job.status) != JobStatus.RUNNING:
            raise ConflictError(
                f"Cannot update progress for job '{job_id}' in status '{job.status}'.",
                details={"job_id": job_id, "status": job.status},
            )

        now = datetime.now(timezone.utc)
        job.progress_percent = float(round(progress_percent, 2))
        if current_stage is not None:
            job.current_stage = current_stage.strip()[:128]
        if touch_heartbeat:
            job.heartbeat_at = now
        job.updated_at = now
        self.db.commit()
        self.db.refresh(job)
        return job

    def heartbeat(self, job_id: str, worker_id: str) -> Job:
        """Refresh heartbeat timestamp for a running job owned by worker_id."""
        job = self.get_job(job_id)
        if _parse_job_status(job.status) != JobStatus.RUNNING:
            raise ConflictError(f"Cannot record heartbeat for job '{job_id}' in status '{job.status}'.")
        if job.worker_id and job.worker_id != worker_id:
            raise ConflictError(
                f"Job '{job_id}' is currently owned by another worker.",
                details={"job_id": job_id},
            )
        now = datetime.now(timezone.utc)
        job.heartbeat_at = now
        job.updated_at = now
        self.db.commit()
        self.db.refresh(job)
        return job

    def touch_heartbeat(self, job_id: str, worker_id: str) -> bool:
        """Atomically refresh heartbeat_at without loading or modifying unrelated job state."""
        now = datetime.now(timezone.utc)
        res = self.db.execute(
            update(Job)
            .where(
                Job.id == job_id,
                Job.status == JobStatus.RUNNING.value,
                Job.worker_id == worker_id,
            )
            .values(heartbeat_at=now, updated_at=now)
        )
        self.db.commit()
        return res.rowcount == 1

    def is_cancellation_requested(self, job_id: str) -> bool:
        """Check current persistent cancellation flag for a job."""
        row = self.db.execute(
            select(Job.cancel_requested, Job.status).where(Job.id == job_id)
        ).first()
        if not row:
            return False
        return bool(row[0] or row[1] == JobStatus.CANCELLED.value)

    def mark_succeeded(
        self,
        job_id: str,
        *,
        result_json: Optional[Dict[str, Any]] = None,
        current_stage: str = "completed",
    ) -> Job:
        """Transition a running job to succeeded, respecting any pending cancellation request."""
        job = self.get_job(job_id)
        current = _parse_job_status(job.status)
        if job.cancel_requested and current == JobStatus.RUNNING:
            return self.finalize_cancellation(
                job_id,
                reason="Cancellation requested before completion; skipped marking succeeded.",
            )
        self.validate_transition(current, JobStatus.SUCCEEDED)

        now = datetime.now(timezone.utc)
        job.status = JobStatus.SUCCEEDED.value
        job.progress_percent = 100.0
        job.current_stage = current_stage[:128]
        job.result_json = result_json
        job.completed_at = now
        job.heartbeat_at = now
        job.updated_at = now
        self.db.commit()
        self.db.refresh(job)
        logger.info("Job [%s] succeeded", job.id)
        return job

    def record_failure(
        self,
        job_id: str,
        error: Any,
        *,
        error_code: str = "JOB_EXECUTION_FAILED",
        allow_retry: bool = True,
    ) -> Job:
        """Record sanitized failure details and safely schedule retry only for eligible idempotent jobs."""
        job = self.get_job(job_id)
        current = _parse_job_status(job.status)
        clean_summary = sanitize_error_summary(error)

        if job.cancel_requested and current == JobStatus.RUNNING:
            return self.finalize_cancellation(
                job_id,
                reason="Job cancelled while execution error occurred.",
            )

        self.validate_transition(current, JobStatus.FAILED)

        now = datetime.now(timezone.utc)
        can_retry = bool(allow_retry and job.is_idempotent and job.retry_count < job.max_retries)

        if can_retry:
            job.retry_count += 1
            job.status = JobStatus.QUEUED.value
            job.worker_id = None
            job.started_at = None
            job.heartbeat_at = None
            job.completed_at = None
            job.progress_percent = 0.0
            job.current_stage = "retry_queued"
            job.error_summary = clean_summary
            job.error_code = error_code[:64]
            job.updated_at = now
            self.db.commit()
            self.db.refresh(job)
            logger.warning(
                "Job [%s] failed and requeued for retry (%d/%d): %s",
                job.id,
                job.retry_count,
                job.max_retries,
                clean_summary,
            )
            return job

        job.status = JobStatus.FAILED.value
        job.completed_at = now
        job.current_stage = "failed"
        job.error_summary = clean_summary
        job.error_code = error_code[:64]
        job.updated_at = now
        self.db.commit()
        self.db.refresh(job)
        logger.warning("Job [%s] marked failed (%s): %s", job.id, job.error_code, clean_summary)
        return job

    def request_cancellation(self, job_id: str, *, reason: Optional[str] = None) -> Job:
        """Cancel a queued job immediately or mark a running job for cooperative cancellation."""
        job = self.get_job(job_id)
        current = _parse_job_status(job.status)
        if current in TERMINAL_JOB_STATUSES:
            raise ConflictError(
                f"Cannot cancel job '{job_id}' because it is already in terminal status '{job.status}'.",
                details={"job_id": job_id, "status": job.status},
            )

        now = datetime.now(timezone.utc)
        clean_reason = sanitize_error_summary(reason) if reason else None
        job.cancel_requested = True
        job.updated_at = now

        if current == JobStatus.QUEUED:
            job.status = JobStatus.CANCELLED.value
            job.completed_at = now
            job.current_stage = "cancelled"
            if clean_reason:
                job.error_code = "JOB_CANCELLED"
                job.error_summary = clean_reason
            logger.info("Cancelled queued job [%s]", job.id)
        else:
            job.current_stage = "cancelling"
            if clean_reason:
                job.error_code = "JOB_CANCELLED"
                job.error_summary = clean_reason
            logger.info("Marked running job [%s] with cancel_requested=True", job.id)

        self.db.commit()
        self.db.refresh(job)
        return job

    def finalize_cancellation(self, job_id: str, *, reason: Optional[str] = None) -> Job:
        """Transition a queued or running job cleanly to cancelled."""
        job = self.get_job(job_id)
        current = _parse_job_status(job.status)
        if current == JobStatus.CANCELLED:
            return job
        self.validate_transition(current, JobStatus.CANCELLED)

        now = datetime.now(timezone.utc)
        job.status = JobStatus.CANCELLED.value
        job.cancel_requested = True
        job.completed_at = now
        job.current_stage = "cancelled"
        job.updated_at = now
        if reason:
            job.error_code = "JOB_CANCELLED"
            job.error_summary = sanitize_error_summary(reason)

        self.db.commit()
        self.db.refresh(job)
        logger.info("Finalized cancellation for job [%s]", job.id)
        return job

    def recover_stale_jobs(self, *, stale_after_seconds: int = 300) -> Dict[str, int]:
        """Recover running jobs left behind by crashed or interrupted workers.

        - If cancel_requested is set -> transitions to cancelled.
        - If is_idempotent and retry_count < max_retries -> requeues safely with incremented retry_count.
        - Otherwise -> marks failed with EXECUTION_INTERRUPTED (prevents unsafe duplicate side effects).
        """
        if stale_after_seconds < 1:
            raise EntityValidationError("stale_after_seconds must be >= 1.")

        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(seconds=stale_after_seconds)
        running_jobs = list(
            self.db.scalars(select(Job).where(Job.status == JobStatus.RUNNING.value)).all()
        )

        counts = {"cancelled": 0, "requeued": 0, "failed": 0}
        for job in running_jobs:
            last_seen = job.heartbeat_at or job.started_at or job.updated_at or job.created_at
            if last_seen.tzinfo is None:
                last_seen = last_seen.replace(tzinfo=timezone.utc)
            if last_seen > cutoff:
                continue

            if job.cancel_requested:
                self.finalize_cancellation(
                    job.id,
                    reason="Worker execution interrupted after cancellation was requested.",
                )
                counts["cancelled"] += 1
            elif job.is_idempotent and job.retry_count < job.max_retries:
                job.retry_count += 1
                job.status = JobStatus.QUEUED.value
                job.worker_id = None
                job.started_at = None
                job.heartbeat_at = None
                job.completed_at = None
                job.progress_percent = 0.0
                job.current_stage = "recovered_retry_queued"
                job.error_code = "EXECUTION_INTERRUPTED"
                job.error_summary = "Previous worker interrupted; safe retry scheduled."
                job.updated_at = now
                self.db.commit()
                counts["requeued"] += 1
            else:
                self.record_failure(
                    job.id,
                    "Worker execution interrupted before completion (stale heartbeat timeout).",
                    error_code="EXECUTION_INTERRUPTED",
                    allow_retry=False,
                )
                counts["failed"] += 1

        return counts
