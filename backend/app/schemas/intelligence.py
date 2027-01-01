"""Pydantic schemas for CodeSentinel AI 2.0 Phase 4 Repository Intelligence orchestration."""

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from backend.app.services.intelligence.orchestration_contracts import IntelligenceExecutionMode
from backend.app.services.intelligence.plan_contracts import PlanScope


class IntelligenceRunCreateRequest(BaseModel):
    """Request payload for starting a coordinated repository intelligence assessment."""

    capabilities: Optional[List[str]] = Field(
        default=None,
        description="Specific capabilities to orchestrate (defaults to full assessment: static, dependency, architecture, search index, health; plus ingest if needed).",
    )
    snapshot_id: Optional[str] = Field(
        default=None,
        max_length=36,
        description="Explicit completed snapshot ID to assess.",
    )
    reingest: bool = Field(
        default=False,
        description="Force Stage A repository re-ingestion to create a fresh snapshot before analysis.",
    )
    include_cicd_audit: bool = Field(
        default=False,
        description="Optionally include 6-pillar CI/CD & governance audit as the final stage.",
    )
    local_path: Optional[str] = Field(
        default=None,
        max_length=1024,
        description="Optional approved local path override when re-ingesting or indexing.",
    )
    force_reindex: bool = Field(
        default=False,
        description="Force re-indexing chunks even if a snapshot search index already exists.",
    )
    policy_json: Optional[str] = Field(
        default=None,
        description="Optional JSON policy override for architecture governance analysis.",
    )
    idempotency_key: Optional[str] = Field(
        default=None,
        max_length=128,
        description="Optional client-supplied idempotency token preventing duplicate run creation.",
    )
    max_child_retries: int = Field(
        default=0,
        ge=0,
        le=5,
        description="Automatic retry budget passed to eligible idempotent child jobs.",
    )
    execution_mode: IntelligenceExecutionMode = Field(
        default=IntelligenceExecutionMode.INTELLIGENCE_ONLY,
        description="Pipeline depth mode: intelligence_only, strategy_enabled, planning_enabled, or full_pipeline.",
    )
    plan_scope: PlanScope = Field(
        default=PlanScope.SINGLE_DECISION,
        description="Planning scope when planning stages run: single_decision (default) or explicit snapshot_bundle.",
    )
    include_decisions_in_intelligence_only: bool = Field(
        default=False,
        description="When execution_mode is intelligence_only, optionally also evaluate Engineering Decisions.",
    )
    reuse_existing_upstream: bool = Field(
        default=True,
        description="Reuse already-persisted deterministic upstream intelligence/decision/strategy outputs in planning_enabled mode.",
    )
    snapshot_bundle_decision_ids: Optional[List[str]] = Field(
        default=None,
        description="Optional explicit EngineeringDecision IDs to combine when plan_scope is snapshot_bundle.",
    )


class IntelligenceRunCancelRequest(BaseModel):
    """Optional cancellation justification payload."""

    reason: Optional[str] = Field(default=None, max_length=500)


class IntelligenceRunRetryRequest(BaseModel):
    """Optional subset of failed/blocked capabilities to retry without rerunning succeeded steps."""

    capabilities: Optional[List[str]] = Field(
        default=None,
        description="Optional list of failed/blocked capabilities to retry; defaults to all eligible failed/blocked steps.",
    )


class IntelligenceStepResponse(BaseModel):
    """Serialized state of a single orchestrated capability step and its linked child Job."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    intelligence_run_id: str
    capability: str
    stage_group: str
    execution_order: int
    status: str
    depends_on: List[str] = Field(default_factory=list)
    wait_for_completion: List[str] = Field(default_factory=list)
    job_id: Optional[str] = None
    job_status: Optional[str] = None
    job_progress_percent: Optional[float] = None
    job_current_stage: Optional[str] = None
    job_started_at: Optional[datetime] = None
    job_completed_at: Optional[datetime] = None
    job_error_code: Optional[str] = None
    job_error_summary: Optional[str] = None
    job_retry_count: Optional[int] = None
    job_max_retries: Optional[int] = None
    result_ref: Optional[Dict[str, Any]] = None
    created_at: datetime
    updated_at: datetime


class IntelligenceRunSummaryResponse(BaseModel):
    """Summary representation of a persisted RepositoryIntelligenceRun."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    repository_id: str
    snapshot_id: Optional[str] = None
    status: str
    progress_percent: float
    current_stage: Optional[str] = None
    requested_capabilities: List[str] = Field(default_factory=list)
    cancel_requested: bool
    error_code: Optional[str] = None
    error_summary: Optional[str] = None
    idempotency_key: Optional[str] = None
    initiated_by: Optional[str] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
    summary_json: Dict[str, Any] = Field(default_factory=dict)
    steps: List[IntelligenceStepResponse] = Field(default_factory=list)


class IntelligenceAggregatedResultResponse(BaseModel):
    """Unified persisted result references and grounded cross-engine evidence links."""

    references: Dict[str, Any] = Field(default_factory=dict)
    totals: Dict[str, Any] = Field(default_factory=dict)
    step_counts: Dict[str, int] = Field(default_factory=dict)
    evidence_links: Dict[str, Any] = Field(default_factory=dict)


class IntelligenceRunDetailResponse(IntelligenceRunSummaryResponse):
    """Complete RepositoryIntelligenceRun detail view with steps and aggregated intelligence."""

    aggregated: IntelligenceAggregatedResultResponse


class IntelligenceRunListResponse(BaseModel):
    """Paginated list of RepositoryIntelligenceRuns."""

    items: List[IntelligenceRunSummaryResponse]
    total: int
    page: int
    page_size: int
