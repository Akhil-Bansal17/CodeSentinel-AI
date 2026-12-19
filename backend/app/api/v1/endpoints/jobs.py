"""Persistent Job Management API endpoints and shared async submission helpers."""

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Body, Depends, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.core.exceptions import NotFoundError
from backend.app.handlers.registry import default_job_registry
from backend.app.models.base import RepositorySnapshot
from backend.app.models.job import Job, JobStatus
from backend.app.schemas.job import (
    JobCancelRequest,
    JobCreateRequest,
    JobListResponse,
    JobResponse,
    JobStatusResponse,
    JobSubmissionResponse,
    JobTypeInfoResponse,
)
from backend.app.services.job_service import JobService

router = APIRouter(prefix="/jobs", tags=["Jobs"])


def build_job_submission_response(job: Job) -> JobSubmissionResponse:
    """Serialize a queued persistent Job into the unified async submission envelope."""
    return JobSubmissionResponse(
        job_id=job.id,
        job_type=job.job_type,
        status=JobStatus(job.status),
        repository_id=job.repository_id,
        progress_percent=job.progress_percent,
        current_stage=job.current_stage,
        idempotency_key=job.idempotency_key,
        status_url=f"/api/v1/jobs/{job.id}/status",
        job_url=f"/api/v1/jobs/{job.id}",
        created_at=job.created_at,
    )


def submit_domain_job(
    db: Session,
    *,
    job_type: str,
    repository_id: Optional[str] = None,
    payload: Optional[Dict[str, Any]] = None,
    idempotency_key: Optional[str] = None,
    max_retries: int = 0,
) -> JobSubmissionResponse:
    """Validate domain submission parameters, queue persistent job, and return unified response."""
    clean_payload = dict(payload or {})
    explicit_snapshot_id = clean_payload.get("snapshot_id")
    if repository_id and isinstance(explicit_snapshot_id, str) and explicit_snapshot_id.strip():
        snap = db.scalars(
            select(RepositorySnapshot).where(
                RepositorySnapshot.id == explicit_snapshot_id.strip(),
                RepositorySnapshot.repository_id == repository_id,
            )
        ).first()
        if snap is None:
            # Verify whether repository itself exists so missing repo raises 404 Repository first
            from backend.app.models.base import Repository

            if db.scalar(select(Repository.id).where(Repository.id == repository_id)) is None:
                raise NotFoundError("Repository", repository_id)
            raise NotFoundError("RepositorySnapshot", explicit_snapshot_id.strip())

    service = JobService(db)
    job = service.create_job(
        job_type=job_type,
        repository_id=repository_id,
        payload=clean_payload,
        max_retries=max_retries,
        is_idempotent=True,
        idempotency_key=idempotency_key,
    )
    return build_job_submission_response(job)


@router.get(
    "/types",
    response_model=List[JobTypeInfoResponse],
    summary="List registered asynchronous job types",
)
def list_job_types() -> List[JobTypeInfoResponse]:
    """Retrieve all registered platform job types and their capabilities."""
    return [
        JobTypeInfoResponse(
            job_type=handler.job_type,
            description=handler.description,
            is_idempotent=handler.is_idempotent,
            requires_repository=handler.requires_repository,
        )
        for handler in default_job_registry.list_handlers()
    ]


@router.post(
    "",
    response_model=JobResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create and queue a persistent platform job",
)
def create_job(
    request: JobCreateRequest,
    db: Session = Depends(get_db),
) -> JobResponse:
    """Validate and queue a job for asynchronous worker execution."""
    service = JobService(db)
    job = service.create_job(
        job_type=request.job_type,
        repository_id=request.repository_id,
        payload=request.payload,
        max_retries=request.max_retries,
        is_idempotent=request.is_idempotent,
        idempotency_key=request.idempotency_key,
    )
    return JobResponse.model_validate(job)


@router.get(
    "",
    response_model=JobListResponse,
    summary="List persisted platform jobs",
)
def list_jobs(
    repository_id: Optional[str] = Query(None, description="Filter jobs by repository ID"),
    job_status: Optional[JobStatus] = Query(None, alias="status", description="Filter jobs by lifecycle status"),
    job_type: Optional[str] = Query(None, description="Filter jobs by handler job_type"),
    page: int = Query(1, ge=1, description="Page number"),
    page_size: int = Query(20, ge=1, le=100, description="Items per page"),
    db: Session = Depends(get_db),
) -> JobListResponse:
    """Retrieve paginated jobs optionally filtered by repository, status, or job type."""
    service = JobService(db)
    items, total = service.list_jobs(
        repository_id=repository_id,
        status=job_status,
        job_type=job_type,
        page=page,
        page_size=page_size,
    )
    return JobListResponse(
        items=[JobResponse.model_validate(j) for j in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{job_id}",
    response_model=JobResponse,
    summary="Get job details",
)
def get_job(
    job_id: str,
    db: Session = Depends(get_db),
) -> JobResponse:
    """Retrieve full persisted details and result metadata for a job."""
    service = JobService(db)
    job = service.get_job(job_id)
    return JobResponse.model_validate(job)


@router.get(
    "/{job_id}/status",
    response_model=JobStatusResponse,
    summary="Get job status and progress",
)
def get_job_status(
    job_id: str,
    db: Session = Depends(get_db),
) -> JobStatusResponse:
    """Retrieve compact lifecycle status, progress, and stage information for a job."""
    service = JobService(db)
    job = service.get_job(job_id)
    return JobStatusResponse.model_validate(job)


@router.post(
    "/{job_id}/cancel",
    response_model=JobResponse,
    summary="Request cancellation of a job",
)
def cancel_job(
    job_id: str,
    request: Optional[JobCancelRequest] = Body(default=None),
    db: Session = Depends(get_db),
) -> JobResponse:
    """Cancel a queued job immediately or flag a running job for cooperative cancellation."""
    service = JobService(db)
    reason = request.reason if request else None
    job = service.request_cancellation(job_id, reason=reason)
    if job.status == JobStatus.CANCELLED.value:
        try:
            from backend.app.services.intelligence.orchestrator import IntelligenceOrchestratorService

            IntelligenceOrchestratorService(db).on_child_job_update(job.id)
        except Exception:
            db.rollback()
    return JobResponse.model_validate(job)
