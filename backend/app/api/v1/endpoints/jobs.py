"""Persistent Job Management API endpoints for CodeSentinel AI 2.0."""

from typing import Optional

from fastapi import APIRouter, Body, Depends, Query, status
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.models.job import JobStatus
from backend.app.schemas.job import (
    JobCancelRequest,
    JobCreateRequest,
    JobListResponse,
    JobResponse,
    JobStatusResponse,
)
from backend.app.services.job_service import JobService

router = APIRouter(prefix="/jobs", tags=["Jobs"])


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
    return JobResponse.model_validate(job)
