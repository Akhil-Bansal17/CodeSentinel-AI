"""Pydantic schemas for CodeSentinel AI 2.0 persistent Job API."""

from datetime import datetime
import json
import re
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.app.models.job import JobStatus

MAX_JOB_PAYLOAD_BYTES = 65536
FORBIDDEN_PAYLOAD_KEYS = frozenset(
    {
        "source_content",
        "file_contents",
        "raw_files",
        "archive_bytes",
        "code_content",
        "source_files",
    }
)
JOB_TYPE_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:-]*$")


def _contains_forbidden_payload_key(value: Any) -> Optional[str]:
    """Recursively verify job payload does not embed raw repository source blobs."""
    if isinstance(value, dict):
        for key, nested in value.items():
            if isinstance(key, str) and key.lower() in FORBIDDEN_PAYLOAD_KEYS:
                return key
            found = _contains_forbidden_payload_key(nested)
            if found is not None:
                return found
    elif isinstance(value, list):
        for item in value:
            found = _contains_forbidden_payload_key(item)
            if found is not None:
                return found
    return None


class JobCreateRequest(BaseModel):
    """Request payload for creating and queuing a persistent platform job."""

    job_type: str = Field(
        ...,
        min_length=1,
        max_length=128,
        description="Registered job handler identifier (e.g. 'system.noop').",
    )
    repository_id: Optional[str] = Field(
        default=None,
        max_length=36,
        description="Optional repository identifier associated with this job.",
    )
    payload: Dict[str, Any] = Field(
        default_factory=dict,
        description="Bounded JSON input parameters passed to the registered job handler.",
    )
    max_retries: int = Field(
        default=0,
        ge=0,
        le=10,
        description="Maximum automatic retry attempts permitted for idempotent failures.",
    )
    is_idempotent: bool = Field(
        default=True,
        description="Indicates whether this job can safely be retried automatically after failure or interruption.",
    )
    idempotency_key: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=128,
        description="Optional unique key to prevent duplicate job creation.",
    )

    @field_validator("job_type")
    @classmethod
    def validate_job_type(cls, value: str) -> str:
        clean = value.strip()
        if not clean or not JOB_TYPE_PATTERN.match(clean):
            raise ValueError(
                "job_type must start with an alphanumeric character and contain only letters, digits, '.', '_', ':', or '-'."
            )
        return clean

    @field_validator("repository_id", "idempotency_key")
    @classmethod
    def validate_optional_identifier(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        clean = value.strip()
        if not clean:
            raise ValueError("Identifier cannot be empty or whitespace.")
        return clean

    @field_validator("payload")
    @classmethod
    def validate_payload_safety(cls, value: Dict[str, Any]) -> Dict[str, Any]:
        forbidden_key = _contains_forbidden_payload_key(value)
        if forbidden_key is not None:
            raise ValueError(
                f"Job payload must not embed raw repository source content (disallowed key: '{forbidden_key}')."
            )
        try:
            encoded = json.dumps(value, separators=(",", ":"), allow_nan=False).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Job payload must be strict JSON-serializable data: {exc}") from exc

        if len(encoded) > MAX_JOB_PAYLOAD_BYTES:
            raise ValueError(
                f"Job payload exceeds maximum permitted size of {MAX_JOB_PAYLOAD_BYTES} bytes."
            )
        return value


class JobCancelRequest(BaseModel):
    """Optional request payload when requesting cancellation of a job."""

    reason: Optional[str] = Field(
        default=None,
        max_length=300,
        description="Optional human-readable cancellation reason.",
    )


class JobResponse(BaseModel):
    """Full representation of a persisted platform job."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    job_type: str
    status: JobStatus
    repository_id: Optional[str] = None
    payload_json: Dict[str, Any] = Field(default_factory=dict)
    result_json: Optional[Dict[str, Any]] = None
    progress_percent: float
    current_stage: Optional[str] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    heartbeat_at: Optional[datetime] = None
    worker_id: Optional[str] = None
    error_summary: Optional[str] = None
    error_code: Optional[str] = None
    retry_count: int
    max_retries: int
    is_idempotent: bool
    cancel_requested: bool
    idempotency_key: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class JobStatusResponse(BaseModel):
    """Lightweight status and progress representation for polling a job."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    job_type: str
    status: JobStatus
    repository_id: Optional[str] = None
    progress_percent: float
    current_stage: Optional[str] = None
    cancel_requested: bool
    retry_count: int
    max_retries: int
    error_summary: Optional[str] = None
    error_code: Optional[str] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    updated_at: datetime


class JobListResponse(BaseModel):
    """Paginated list of persisted platform jobs."""

    items: List[JobResponse]
    total: int
    page: int
    page_size: int


class JobSubmissionResponse(BaseModel):
    """Unified 202 Accepted response for asynchronous domain job submission."""

    job_id: str
    job_type: str
    status: JobStatus
    repository_id: Optional[str] = None
    progress_percent: float = 0.0
    current_stage: Optional[str] = None
    idempotency_key: Optional[str] = None
    status_url: str
    job_url: str
    created_at: datetime


class JobTypeInfoResponse(BaseModel):
    """Metadata describing a registered asynchronous job handler."""

    job_type: str
    description: str
    is_idempotent: bool
    requires_repository: bool

