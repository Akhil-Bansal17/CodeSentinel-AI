"""Versioned Repository Intelligence Orchestration REST endpoints under /api/v1."""

from typing import Optional

from fastapi import APIRouter, Body, Depends, Header, Query, status
from sqlalchemy.orm import Session

from backend.app.core.database import get_db
from backend.app.core.exceptions import EntityValidationError
from backend.app.models.intelligence import (
    IntelligenceRunStep,
    RepositoryIntelligenceRun,
    TERMINAL_INTELLIGENCE_STATUSES,
)
from backend.app.schemas.intelligence import (
    IntelligenceAggregatedResultResponse,
    IntelligenceRunCancelRequest,
    IntelligenceRunCreateRequest,
    IntelligenceRunDetailResponse,
    IntelligenceRunListResponse,
    IntelligenceRunRetryRequest,
    IntelligenceRunSummaryResponse,
    IntelligenceStepResponse,
)
from backend.app.schemas.intelligence_domain import (
    EngineeringEntitySchema,
    EvidenceEntityReferenceSchema,
    EvidenceProvenanceSchema,
    NormalizedDomainSummarySchema,
    NormalizedEntityListResponse,
    NormalizedEvidenceListResponse,
    NormalizedEvidenceSchema,
    SourceLocationSchema,
)
from backend.app.schemas.correlation import (
    CorrelationGroupResponse,
    CorrelationListResponse,
    CorrelationMembershipResponse,
    CorrelationSummaryResponse,
)
from backend.app.schemas.root_cause import (
    AlternativeHypothesisResponse,
    CausalEvidenceGraphResponse,
    CausalGraphEdgeResponse,
    CausalGraphNodeResponse,
    EvidenceChainStepResponse,
    RootCauseCandidateResponse,
    RootCauseEvidenceItemResponse,
    RootCauseListResponse,
    RootCauseSummaryResponse,
)
from backend.app.schemas.impact_risk import (
    BlastRadiusSummaryResponse,
    ImpactAnalysisResponse,
    ImpactListResponse,
    ImpactNodeResponse,
    ImpactPathResponse,
    ImpactPathStepResponse,
    ImpactSummaryResponse,
    RiskAssessmentResponse,
    RiskContributingFactorResponse,
    RiskImpactBriefResponse,
    RiskListResponse,
    RiskSummaryResponse,
)
from backend.app.services.intelligence.aggregator import IntelligenceAggregatorService
from backend.app.services.intelligence.correlation_engine import CorrelationEngine
from backend.app.services.intelligence.impact_analyzer import ImpactAnalysisService
from backend.app.services.intelligence.normalizer import IntelligenceNormalizationPipeline
from backend.app.services.intelligence.orchestrator import (
    IntelligenceOrchestratorService,
    calculate_intelligence_progress,
)
from backend.app.services.intelligence.orchestration_contracts import (
    PipelineExecutionOptions,
)
from backend.app.services.intelligence.rca_analyzer import RootCauseAnalyzer
from backend.app.services.intelligence.risk_analyzer import RiskAssessmentService

repo_intelligence_router = APIRouter(
    prefix="/repositories/{repository_id}/intelligence-runs",
    tags=["Repository Intelligence"],
)
intelligence_router = APIRouter(
    prefix="/intelligence-runs",
    tags=["Repository Intelligence"],
)
snapshot_intelligence_domain_router = APIRouter(
    prefix="/repositories/{repository_id}/snapshots/{snapshot_id}",
    tags=["Intelligence Domain (Read-Only)"],
)


def _serialize_step(step: IntelligenceRunStep) -> IntelligenceStepResponse:
    job = step.job
    return IntelligenceStepResponse(
        id=step.id,
        intelligence_run_id=step.intelligence_run_id,
        capability=step.capability,
        stage_group=step.stage_group,
        execution_order=step.execution_order,
        status=step.status,
        depends_on=list(step.depends_on_json or []),
        wait_for_completion=list(step.wait_for_completion_json or []),
        job_id=step.job_id,
        job_status=job.status if job else None,
        job_progress_percent=job.progress_percent if job else None,
        job_current_stage=job.current_stage if job else None,
        job_started_at=job.started_at if job else None,
        job_completed_at=job.completed_at if job else None,
        job_error_code=job.error_code if job else None,
        job_error_summary=job.error_summary if job else None,
        job_retry_count=job.retry_count if job else None,
        job_max_retries=job.max_retries if job else None,
        result_ref=step.result_ref_json,
        created_at=step.created_at,
        updated_at=step.updated_at,
    )


def _live_progress(run: RepositoryIntelligenceRun) -> float:
    if run.status in {s.value for s in TERMINAL_INTELLIGENCE_STATUSES}:
        return float(run.progress_percent)
    steps = list(run.steps or [])
    jobs_by_id = {s.job.id: s.job for s in steps if s.job is not None}
    return calculate_intelligence_progress(
        steps,
        previous_progress=float(run.progress_percent or 0.0),
        jobs_by_id=jobs_by_id,
    )


def _serialize_summary(run: RepositoryIntelligenceRun) -> IntelligenceRunSummaryResponse:
    steps = sorted(run.steps or [], key=lambda s: s.execution_order)
    return IntelligenceRunSummaryResponse(
        id=run.id,
        repository_id=run.repository_id,
        snapshot_id=run.snapshot_id,
        status=run.status,
        progress_percent=_live_progress(run),
        current_stage=run.current_stage,
        requested_capabilities=list(run.requested_capabilities_json or []),
        cancel_requested=run.cancel_requested,
        error_code=run.error_code,
        error_summary=run.error_summary,
        idempotency_key=run.idempotency_key,
        initiated_by=run.initiated_by,
        started_at=run.started_at,
        completed_at=run.completed_at,
        created_at=run.created_at,
        updated_at=run.updated_at,
        summary_json=dict(run.summary_json or {}),
        steps=[_serialize_step(s) for s in steps],
    )


def _serialize_detail(db: Session, run: RepositoryIntelligenceRun) -> IntelligenceRunDetailResponse:
    summary = _serialize_summary(run)
    aggregated = IntelligenceAggregatorService(db).aggregate_run(run)
    return IntelligenceRunDetailResponse(
        **summary.model_dump(),
        aggregated=IntelligenceAggregatedResultResponse(**aggregated),
    )


@repo_intelligence_router.post(
    "",
    response_model=IntelligenceRunDetailResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Start a coordinated repository intelligence assessment",
)
def create_intelligence_run(
    repository_id: str,
    request: Optional[IntelligenceRunCreateRequest] = Body(default=None),
    idempotency_key_header: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
) -> IntelligenceRunDetailResponse:
    """Create a persistent RepositoryIntelligenceRun and enqueue initial DAG stages asynchronously."""
    req = request or IntelligenceRunCreateRequest()
    idem = (idempotency_key_header or "").strip() or req.idempotency_key
    orchestrator = IntelligenceOrchestratorService(db)
    try:
        pipe_opts = PipelineExecutionOptions(
            execution_mode=req.execution_mode,
            plan_scope=req.plan_scope,
            include_decisions_in_intelligence_only=req.include_decisions_in_intelligence_only,
            reuse_existing_upstream=req.reuse_existing_upstream,
            snapshot_bundle_decision_ids=(
                tuple(req.snapshot_bundle_decision_ids)
                if req.snapshot_bundle_decision_ids is not None
                else None
            ),
        )
    except ValueError as exc:
        raise EntityValidationError(str(exc)) from exc
    run = orchestrator.create_intelligence_run(
        repository_id,
        capabilities=req.capabilities,
        snapshot_id=req.snapshot_id,
        reingest=req.reingest,
        include_cicd_audit=req.include_cicd_audit,
        local_path=req.local_path,
        force_reindex=req.force_reindex,
        policy_json=req.policy_json,
        idempotency_key=idem,
        max_child_retries=req.max_child_retries,
        execution_mode=req.execution_mode,
        pipeline_options=pipe_opts,
    )
    return _serialize_detail(db, run)


@repo_intelligence_router.get(
    "",
    response_model=IntelligenceRunListResponse,
    summary="List repository intelligence assessments",
)
def list_intelligence_runs(
    repository_id: str,
    status_filter: Optional[str] = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
) -> IntelligenceRunListResponse:
    """List persisted intelligence runs for a repository newest-first."""
    orchestrator = IntelligenceOrchestratorService(db)
    items, total = orchestrator.list_runs_for_repository(
        repository_id,
        status=status_filter,
        page=page,
        page_size=page_size,
    )
    return IntelligenceRunListResponse(
        items=[_serialize_summary(r) for r in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@intelligence_router.get(
    "/{run_id}",
    response_model=IntelligenceRunDetailResponse,
    summary="Retrieve full intelligence run status, steps, and aggregated results",
)
def get_intelligence_run(
    run_id: str,
    db: Session = Depends(get_db),
) -> IntelligenceRunDetailResponse:
    """Return full lifecycle telemetry, child job states, and grounded cross-engine evidence."""
    orchestrator = IntelligenceOrchestratorService(db)
    run = orchestrator.get_run(run_id)
    return _serialize_detail(db, run)


@intelligence_router.post(
    "/{run_id}/cancel",
    response_model=IntelligenceRunDetailResponse,
    summary="Cooperatively cancel an active intelligence run",
)
def cancel_intelligence_run(
    run_id: str,
    request: Optional[IntelligenceRunCancelRequest] = Body(default=None),
    db: Session = Depends(get_db),
) -> IntelligenceRunDetailResponse:
    """Mark an intelligence run cancelling/cancelled and propagate cancellation to child jobs."""
    orchestrator = IntelligenceOrchestratorService(db)
    run = orchestrator.cancel_run(run_id, reason=request.reason if request else None)
    return _serialize_detail(db, run)


@intelligence_router.post(
    "/{run_id}/retry",
    response_model=IntelligenceRunDetailResponse,
    summary="Retry eligible failed operations in an intelligence run",
)
def retry_intelligence_run(
    run_id: str,
    request: Optional[IntelligenceRunRetryRequest] = Body(default=None),
    db: Session = Depends(get_db),
) -> IntelligenceRunDetailResponse:
    """Retry failed or blocked capabilities without rerunning already-succeeded operations."""
    orchestrator = IntelligenceOrchestratorService(db)
    run = orchestrator.retry_failed_steps(
        run_id,
        capabilities=request.capabilities if request else None,
    )
    return _serialize_detail(db, run)


@intelligence_router.get(
    "/{run_id}/normalized-domain",
    response_model=NormalizedDomainSummarySchema,
    summary="Read-only normalized domain overview for an intelligence run",
)
def get_run_normalized_domain(
    run_id: str,
    db: Session = Depends(get_db),
) -> NormalizedDomainSummarySchema:
    """Return read-only normalized entity/evidence counts bound to an intelligence run's snapshot."""
    orchestrator = IntelligenceOrchestratorService(db)
    run = orchestrator.get_run(run_id)
    overview = IntelligenceAggregatorService(db).get_normalized_domain_overview(run)
    return NormalizedDomainSummarySchema(**overview)


@snapshot_intelligence_domain_router.get(
    "/intelligence-domain",
    response_model=NormalizedDomainSummarySchema,
    summary="Read-only normalized domain summary for a repository snapshot",
)
def get_snapshot_normalized_domain(
    repository_id: str,
    snapshot_id: str,
    db: Session = Depends(get_db),
) -> NormalizedDomainSummarySchema:
    """Return persisted normalized entity, evidence, and link counts for a snapshot."""
    pipeline = IntelligenceNormalizationPipeline(db)
    summary = pipeline.get_snapshot_summary(repository_id, snapshot_id)
    return NormalizedDomainSummarySchema(**summary)


@snapshot_intelligence_domain_router.get(
    "/intelligence-entities",
    response_model=NormalizedEntityListResponse,
    summary="List persisted normalized engineering entities for a repository snapshot",
)
def list_snapshot_intelligence_entities(
    repository_id: str,
    snapshot_id: str,
    entity_type: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> NormalizedEntityListResponse:
    """List normalized engineering entities scoped strictly to repository and snapshot."""
    pipeline = IntelligenceNormalizationPipeline(db)
    pipeline.get_snapshot_summary(repository_id, snapshot_id)
    items, total = pipeline.list_persisted_entities(
        repository_id,
        snapshot_id,
        entity_type=entity_type,
        page=page,
        page_size=page_size,
    )
    return NormalizedEntityListResponse(
        items=[EngineeringEntitySchema(**item.model_dump()) for item in items],
        total=total,
        page=page,
        page_size=page_size,
    )


@snapshot_intelligence_domain_router.get(
    "/intelligence-evidence",
    response_model=NormalizedEvidenceListResponse,
    summary="List persisted normalized evidence with provenance for a repository snapshot",
)
def list_snapshot_intelligence_evidence(
    repository_id: str,
    snapshot_id: str,
    source_engine: Optional[str] = Query(default=None),
    evidence_category: Optional[str] = Query(default=None),
    entity_id: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> NormalizedEvidenceListResponse:
    """List normalized evidence records scoped strictly to repository and snapshot."""
    pipeline = IntelligenceNormalizationPipeline(db)
    pipeline.get_snapshot_summary(repository_id, snapshot_id)
    items, total = pipeline.list_persisted_evidence(
        repository_id,
        snapshot_id,
        source_engine=source_engine,
        evidence_category=evidence_category,
        entity_id=entity_id,
        page=page,
        page_size=page_size,
    )
    serialized = [
        NormalizedEvidenceSchema(
            id=item.id,
            evidence_key=item.evidence_key,
            repository_id=item.repository_id,
            snapshot_id=item.snapshot_id,
            source_engine=item.source_engine.value,
            source_record_type=item.source_record_type,
            source_record_id=item.source_record_id,
            evidence_category=item.evidence_category.value,
            title=item.title,
            description=item.description,
            severity=item.severity.value if item.severity else None,
            original_severity=item.original_severity,
            severity_mapping_rule=item.severity_mapping_rule,
            entity_references=[
                EvidenceEntityReferenceSchema(**ref.model_dump())
                for ref in item.entity_references
            ],
            location=SourceLocationSchema(**item.location.model_dump()) if item.location else None,
            metadata=item.metadata,
            provenance=EvidenceProvenanceSchema(**item.provenance.model_dump()),
            source_created_at=item.source_created_at,
            normalized_at=item.normalized_at,
            schema_version=item.schema_version,
        )
        for item in items
    ]
    return NormalizedEvidenceListResponse(
        items=serialized,
        total=total,
        page=page,
        page_size=page_size,
    )


def _to_correlation_group_response(item: dict) -> CorrelationGroupResponse:
    return CorrelationGroupResponse(
        id=item["id"],
        repository_id=item["repository_id"],
        snapshot_id=item["snapshot_id"],
        intelligence_run_id=item.get("intelligence_run_id"),
        correlation_key=item["correlation_key"],
        correlation_type=item["correlation_type"],
        title=item["title"],
        status=item["status"],
        is_contextual=item["is_contextual"],
        confidence=item["confidence"],
        confidence_tier=item["confidence_tier"],
        confidence_method=item["confidence_method"],
        confidence_factors=item.get("confidence_factors") or {},
        explanation=item["explanation"],
        limitations=item["limitations"],
        rule_id=item["rule_id"],
        rule_version=item["rule_version"],
        source_engines=item.get("source_engines") or [],
        evidence_count=item["evidence_count"],
        entity_count=item["entity_count"],
        metadata=item.get("metadata") or {},
        last_evaluated_at=item["last_evaluated_at"],
        created_at=item["created_at"],
        updated_at=item["updated_at"],
        memberships=[
            CorrelationMembershipResponse(**m) for m in (item.get("memberships") or [])
        ],
    )


@snapshot_intelligence_domain_router.get(
    "/correlations",
    response_model=CorrelationListResponse,
    summary="List cross-engine correlation groups for a repository snapshot",
)
def list_snapshot_correlations(
    repository_id: str,
    snapshot_id: str,
    correlation_type: Optional[str] = Query(default=None),
    source_engine: Optional[str] = Query(default=None),
    min_confidence: Optional[float] = Query(default=None, ge=0.0, le=1.0),
    status_filter: Optional[str] = Query(default="active", alias="status"),
    is_contextual: Optional[bool] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> CorrelationListResponse:
    """List verified Cross-Engine CorrelationGroups scoped strictly to repository and snapshot."""
    engine = CorrelationEngine(db)
    items, total = engine.list_correlations(
        repository_id,
        snapshot_id,
        correlation_type=correlation_type,
        source_engine=source_engine,
        min_confidence=min_confidence,
        status=status_filter,
        is_contextual=is_contextual,
        page=page,
        page_size=page_size,
    )
    summary = engine.get_correlation_summary(repository_id, snapshot_id)
    return CorrelationListResponse(
        items=[_to_correlation_group_response(i) for i in items],
        total=total,
        page=page,
        page_size=page_size,
        summary=CorrelationSummaryResponse(**summary),
    )


@snapshot_intelligence_domain_router.get(
    "/correlations/{correlation_id}",
    response_model=CorrelationGroupResponse,
    summary="Retrieve detailed cross-engine correlation group with memberships",
)
def get_snapshot_correlation_detail(
    repository_id: str,
    snapshot_id: str,
    correlation_id: str,
    db: Session = Depends(get_db),
) -> CorrelationGroupResponse:
    """Return a single CorrelationGroup strictly validated against repository and snapshot."""
    engine = CorrelationEngine(db)
    item = engine.get_correlation(repository_id, snapshot_id, correlation_id)
    return _to_correlation_group_response(item)


@intelligence_router.get(
    "/{run_id}/correlations",
    response_model=CorrelationListResponse,
    summary="List cross-engine correlation groups for an intelligence run's snapshot",
)
def list_intelligence_run_correlations(
    run_id: str,
    correlation_type: Optional[str] = Query(default=None),
    source_engine: Optional[str] = Query(default=None),
    min_confidence: Optional[float] = Query(default=None, ge=0.0, le=1.0),
    status_filter: Optional[str] = Query(default="active", alias="status"),
    is_contextual: Optional[bool] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> CorrelationListResponse:
    """List verified Cross-Engine CorrelationGroups associated with an intelligence run."""
    orchestrator = IntelligenceOrchestratorService(db)
    run = orchestrator.get_run(run_id)
    result = IntelligenceAggregatorService(db).get_run_correlations(
        run,
        correlation_type=correlation_type,
        source_engine=source_engine,
        min_confidence=min_confidence,
        status=status_filter,
        is_contextual=is_contextual,
        page=page,
        page_size=page_size,
    )
    return CorrelationListResponse(
        items=[_to_correlation_group_response(i) for i in result["items"]],
        total=result["total"],
        page=result["page"],
        page_size=result["page_size"],
        summary=CorrelationSummaryResponse(**result["summary"]),
    )


def _to_root_cause_candidate_response(item: dict) -> RootCauseCandidateResponse:
    raw_graph = item.get("causal_graph") or {}
    return RootCauseCandidateResponse(
        id=item["id"],
        repository_id=item["repository_id"],
        snapshot_id=item["snapshot_id"],
        intelligence_run_id=item.get("intelligence_run_id"),
        correlation_group_id=item.get("correlation_group_id"),
        correlation_group_ids=item.get("correlation_group_ids") or [],
        candidate_key=item["candidate_key"],
        candidate_type=item["candidate_type"],
        title=item["title"],
        description=item["description"],
        status=item["status"],
        verification_status=item["verification_status"],
        confidence_score=item["confidence_score"],
        confidence_tier=item["confidence_tier"],
        confidence_method=item["confidence_method"],
        confidence_factors=item.get("confidence_factors") or {},
        reasoning_summary=item["reasoning_summary"],
        evidence_chain=[
            EvidenceChainStepResponse(**step) for step in (item.get("evidence_chain") or [])
        ],
        alternative_hypotheses=[
            AlternativeHypothesisResponse(**alt)
            for alt in (item.get("alternative_hypotheses") or [])
        ],
        causal_graph=CausalEvidenceGraphResponse(
            nodes=[
                CausalGraphNodeResponse(**n) for n in (raw_graph.get("nodes") or [])
            ],
            verified_relationships=[
                CausalGraphEdgeResponse(**e)
                for e in (raw_graph.get("verified_relationships") or [])
            ],
            evidence_associations=[
                CausalGraphEdgeResponse(**e)
                for e in (raw_graph.get("evidence_associations") or [])
            ],
            hypothesized_causal_relationships=[
                CausalGraphEdgeResponse(**e)
                for e in (raw_graph.get("hypothesized_causal_relationships") or [])
            ],
            traversal_depth_limit=int(raw_graph.get("traversal_depth_limit", 3)),
            truncated=bool(raw_graph.get("truncated", False)),
        ),
        missing_evidence=item.get("missing_evidence") or [],
        limitations=item["limitations"],
        rule_id=item["rule_id"],
        rule_version=item["rule_version"],
        supporting_evidence_count=item["supporting_evidence_count"],
        contradicting_evidence_count=item["contradicting_evidence_count"],
        metadata=item.get("metadata") or {},
        last_evaluated_at=item["last_evaluated_at"],
        created_at=item["created_at"],
        updated_at=item["updated_at"],
        evidence_items=[
            RootCauseEvidenceItemResponse(**ev)
            for ev in (item.get("evidence_items") or [])
        ],
    )


@snapshot_intelligence_domain_router.get(
    "/root-causes",
    response_model=RootCauseListResponse,
    summary="List root cause analysis candidates for a repository snapshot",
)
def list_snapshot_root_causes(
    repository_id: str,
    snapshot_id: str,
    status_filter: Optional[str] = Query(default=None, alias="status"),
    confidence_tier: Optional[str] = Query(default=None),
    candidate_type: Optional[str] = Query(default=None),
    correlation_group_id: Optional[str] = Query(default=None),
    verification_status: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> RootCauseListResponse:
    """List explainable RootCauseCandidate records scoped strictly to repository and snapshot."""
    analyzer = RootCauseAnalyzer(db)
    items, total = analyzer.list_candidates(
        repository_id,
        snapshot_id,
        status=status_filter,
        confidence_tier=confidence_tier,
        candidate_type=candidate_type,
        correlation_group_id=correlation_group_id,
        verification_status=verification_status,
        page=page,
        page_size=page_size,
    )
    summary = analyzer.get_candidate_summary(repository_id, snapshot_id)
    return RootCauseListResponse(
        items=[_to_root_cause_candidate_response(i) for i in items],
        total=total,
        page=page,
        page_size=page_size,
        summary=RootCauseSummaryResponse(**summary),
    )


@snapshot_intelligence_domain_router.get(
    "/root-causes/{candidate_id}",
    response_model=RootCauseCandidateResponse,
    summary="Retrieve detailed root cause candidate with evidence chain, alternatives, and causal graph",
)
def get_snapshot_root_cause_detail(
    repository_id: str,
    snapshot_id: str,
    candidate_id: str,
    db: Session = Depends(get_db),
) -> RootCauseCandidateResponse:
    """Return a single RootCauseCandidate strictly validated against repository and snapshot."""
    analyzer = RootCauseAnalyzer(db)
    item = analyzer.get_candidate(repository_id, snapshot_id, candidate_id)
    return _to_root_cause_candidate_response(item)


@intelligence_router.get(
    "/{run_id}/root-causes",
    response_model=RootCauseListResponse,
    summary="List root cause analysis candidates for an intelligence run's snapshot",
)
def list_intelligence_run_root_causes(
    run_id: str,
    status_filter: Optional[str] = Query(default=None, alias="status"),
    confidence_tier: Optional[str] = Query(default=None),
    candidate_type: Optional[str] = Query(default=None),
    correlation_group_id: Optional[str] = Query(default=None),
    verification_status: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> RootCauseListResponse:
    """List explainable RootCauseCandidate records associated with an intelligence run."""
    orchestrator = IntelligenceOrchestratorService(db)
    run = orchestrator.get_run(run_id)
    result = IntelligenceAggregatorService(db).get_run_root_causes(
        run,
        status=status_filter,
        confidence_tier=confidence_tier,
        candidate_type=candidate_type,
        correlation_group_id=correlation_group_id,
        verification_status=verification_status,
        page=page,
        page_size=page_size,
    )
    return RootCauseListResponse(
        items=[_to_root_cause_candidate_response(i) for i in result["items"]],
        total=result["total"],
        page=result["page"],
        page_size=result["page_size"],
        summary=RootCauseSummaryResponse(**result["summary"]),
    )


def _to_impact_analysis_response(item: dict) -> ImpactAnalysisResponse:
    br = item.get("blast_radius_summary") or {}
    return ImpactAnalysisResponse(
        id=item["id"],
        repository_id=item["repository_id"],
        snapshot_id=item["snapshot_id"],
        root_cause_candidate_id=item["root_cause_candidate_id"],
        intelligence_run_id=item.get("intelligence_run_id"),
        impact_key=item["impact_key"],
        title=item["title"],
        summary=item["summary"],
        status=item["status"],
        primary_classification=item["primary_classification"],
        direct_entity_count=item["direct_entity_count"],
        indirect_entity_count=item["indirect_entity_count"],
        contextual_entity_count=item["contextual_entity_count"],
        unknown_entity_count=item["unknown_entity_count"],
        affected_files_count=item["affected_files_count"],
        affected_symbols_count=item["affected_symbols_count"],
        affected_modules_count=item["affected_modules_count"],
        affected_packages_count=item["affected_packages_count"],
        affected_dependencies_count=item["affected_dependencies_count"],
        max_propagation_depth=item["max_propagation_depth"],
        evidence_coverage_ratio=item["evidence_coverage_ratio"],
        path_reliability_score=item["path_reliability_score"],
        blast_radius_summary=BlastRadiusSummaryResponse(**br),
        impact_paths=[
            ImpactPathResponse(
                path_id=p["path_id"],
                target_entity_id=p.get("target_entity_id"),
                target_label=p["target_label"],
                target_entity_type=p["target_entity_type"],
                impact_classification=p["impact_classification"],
                relationship_classification=p["relationship_classification"],
                propagation_depth=p["propagation_depth"],
                path_reliability=p["path_reliability"],
                steps=[ImpactPathStepResponse(**s) for s in (p.get("steps") or [])],
                supporting_evidence_ids=p.get("supporting_evidence_ids") or [],
            )
            for p in (item.get("impact_paths") or [])
        ],
        nodes=[ImpactNodeResponse(**n) for n in (item.get("nodes") or [])],
        limitations=item["limitations"],
        methodology_version=item["methodology_version"],
        metadata=item.get("metadata") or {},
        last_evaluated_at=item["last_evaluated_at"],
        created_at=item["created_at"],
        updated_at=item["updated_at"],
    )


def _to_risk_assessment_response(item: dict) -> RiskAssessmentResponse:
    brief = item.get("impact_summary")
    return RiskAssessmentResponse(
        id=item["id"],
        repository_id=item["repository_id"],
        snapshot_id=item["snapshot_id"],
        root_cause_candidate_id=item["root_cause_candidate_id"],
        impact_analysis_id=item.get("impact_analysis_id"),
        intelligence_run_id=item.get("intelligence_run_id"),
        risk_key=item["risk_key"],
        title=item["title"],
        status=item["status"],
        risk_tier=item["risk_tier"],
        risk_magnitude_score=item.get("risk_magnitude_score"),
        risk_confidence_score=item["risk_confidence_score"],
        confidence_tier=item["confidence_tier"],
        priority_rank=item["priority_rank"],
        priority_score=item["priority_score"],
        candidate_type=item["candidate_type"],
        verification_status=item["verification_status"],
        source_max_severity=item.get("source_max_severity"),
        competing_hypotheses_count=item["competing_hypotheses_count"],
        contributing_factors=[
            RiskContributingFactorResponse(**f)
            for f in (item.get("contributing_factors") or [])
        ],
        supporting_evidence_ids=item.get("supporting_evidence_ids") or [],
        contradicting_evidence_ids=item.get("contradicting_evidence_ids") or [],
        missing_information=item.get("missing_information") or [],
        impact_summary=RiskImpactBriefResponse(**brief) if brief else None,
        explanation=item["explanation"],
        limitations=item["limitations"],
        methodology_version=item["methodology_version"],
        metadata=item.get("metadata") or {},
        last_evaluated_at=item["last_evaluated_at"],
        created_at=item["created_at"],
        updated_at=item["updated_at"],
    )


@snapshot_intelligence_domain_router.get(
    "/impact",
    response_model=ImpactListResponse,
    summary="List bounded impact analyses for a repository snapshot",
)
def list_snapshot_impact_analyses(
    repository_id: str,
    snapshot_id: str,
    impact_classification: Optional[str] = Query(default=None),
    entity_type: Optional[str] = Query(default=None),
    root_cause_candidate_id: Optional[str] = Query(default=None),
    status_filter: Optional[str] = Query(default="active", alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> ImpactListResponse:
    """List persisted ImpactAnalysis records strictly scoped to repository and snapshot."""
    svc = ImpactAnalysisService(db)
    items, total = svc.list_impacts(
        repository_id,
        snapshot_id,
        impact_classification=impact_classification,
        entity_type=entity_type,
        root_cause_candidate_id=root_cause_candidate_id,
        status=status_filter,
        page=page,
        page_size=page_size,
    )
    summary = svc.get_impact_summary(repository_id, snapshot_id)
    return ImpactListResponse(
        items=[_to_impact_analysis_response(i) for i in items],
        total=total,
        page=page,
        page_size=page_size,
        summary=ImpactSummaryResponse(**summary),
    )


@snapshot_intelligence_domain_router.get(
    "/impact/{impact_id}",
    response_model=ImpactAnalysisResponse,
    summary="Retrieve detailed impact analysis with blast radius, nodes, and evidence paths",
)
def get_snapshot_impact_detail(
    repository_id: str,
    snapshot_id: str,
    impact_id: str,
    db: Session = Depends(get_db),
) -> ImpactAnalysisResponse:
    """Return a single ImpactAnalysis strictly validated against repository and snapshot."""
    svc = ImpactAnalysisService(db)
    item = svc.get_impact(repository_id, snapshot_id, impact_id)
    return _to_impact_analysis_response(item)


@snapshot_intelligence_domain_router.get(
    "/root-causes/{candidate_id}/impact",
    response_model=ImpactAnalysisResponse,
    summary="Retrieve the impact analysis summary and paths for a root cause candidate",
)
def get_root_cause_impact_summary(
    repository_id: str,
    snapshot_id: str,
    candidate_id: str,
    db: Session = Depends(get_db),
) -> ImpactAnalysisResponse:
    """Return the ImpactAnalysis associated with a specific RootCauseCandidate."""
    svc = ImpactAnalysisService(db)
    item = svc.get_root_cause_impact(repository_id, snapshot_id, candidate_id)
    return _to_impact_analysis_response(item)


@intelligence_router.get(
    "/{run_id}/impact",
    response_model=ImpactListResponse,
    summary="List impact analyses for an intelligence run's snapshot",
)
def list_intelligence_run_impacts(
    run_id: str,
    impact_classification: Optional[str] = Query(default=None),
    entity_type: Optional[str] = Query(default=None),
    root_cause_candidate_id: Optional[str] = Query(default=None),
    status_filter: Optional[str] = Query(default="active", alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> ImpactListResponse:
    """List persisted ImpactAnalysis records associated with an intelligence run."""
    orchestrator = IntelligenceOrchestratorService(db)
    run = orchestrator.get_run(run_id)
    result = IntelligenceAggregatorService(db).get_run_impacts(
        run,
        impact_classification=impact_classification,
        entity_type=entity_type,
        root_cause_candidate_id=root_cause_candidate_id,
        status=status_filter,
        page=page,
        page_size=page_size,
    )
    return ImpactListResponse(
        items=[_to_impact_analysis_response(i) for i in result["items"]],
        total=result["total"],
        page=result["page"],
        page_size=result["page_size"],
        summary=ImpactSummaryResponse(**result["summary"]),
    )


@snapshot_intelligence_domain_router.get(
    "/risks",
    response_model=RiskListResponse,
    summary="List prioritized risk assessments for a repository snapshot",
)
def list_snapshot_risks(
    repository_id: str,
    snapshot_id: str,
    risk_tier: Optional[str] = Query(default=None),
    verification_status: Optional[str] = Query(default=None),
    candidate_type: Optional[str] = Query(default=None),
    min_confidence: Optional[float] = Query(default=None, ge=0.0, le=1.0),
    status_filter: Optional[str] = Query(default="active", alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> RiskListResponse:
    """List RiskAssessment records ordered deterministically by priority."""
    svc = RiskAssessmentService(db)
    items, total = svc.list_risks(
        repository_id,
        snapshot_id,
        risk_tier=risk_tier,
        verification_status=verification_status,
        candidate_type=candidate_type,
        min_confidence=min_confidence,
        status=status_filter,
        page=page,
        page_size=page_size,
    )
    summary = svc.get_risk_summary(repository_id, snapshot_id)
    return RiskListResponse(
        items=[_to_risk_assessment_response(i) for i in items],
        total=total,
        page=page,
        page_size=page_size,
        summary=RiskSummaryResponse(**summary),
    )


@snapshot_intelligence_domain_router.get(
    "/risks/prioritized",
    response_model=RiskListResponse,
    summary="Retrieve deterministically prioritized engineering risk queue for a snapshot",
)
def get_snapshot_prioritized_risks(
    repository_id: str,
    snapshot_id: str,
    risk_tier: Optional[str] = Query(default=None),
    verification_status: Optional[str] = Query(default=None),
    candidate_type: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> RiskListResponse:
    """Return active snapshot RiskAssessments ranked deterministically from highest priority."""
    svc = RiskAssessmentService(db)
    items, total = svc.list_risks(
        repository_id,
        snapshot_id,
        risk_tier=risk_tier,
        verification_status=verification_status,
        candidate_type=candidate_type,
        status="active",
        page=page,
        page_size=page_size,
    )
    summary = svc.get_risk_summary(repository_id, snapshot_id)
    return RiskListResponse(
        items=[_to_risk_assessment_response(i) for i in items],
        total=total,
        page=page,
        page_size=page_size,
        summary=RiskSummaryResponse(**summary),
    )


@snapshot_intelligence_domain_router.get(
    "/risks/{risk_id}",
    response_model=RiskAssessmentResponse,
    summary="Retrieve detailed risk assessment with contributing factors and evidence gaps",
)
def get_snapshot_risk_detail(
    repository_id: str,
    snapshot_id: str,
    risk_id: str,
    db: Session = Depends(get_db),
) -> RiskAssessmentResponse:
    """Return a single RiskAssessment strictly validated against repository and snapshot."""
    svc = RiskAssessmentService(db)
    item = svc.get_risk(repository_id, snapshot_id, risk_id)
    return _to_risk_assessment_response(item)


@intelligence_router.get(
    "/{run_id}/risks",
    response_model=RiskListResponse,
    summary="List prioritized risk assessments for an intelligence run's snapshot",
)
def list_intelligence_run_risks(
    run_id: str,
    risk_tier: Optional[str] = Query(default=None),
    verification_status: Optional[str] = Query(default=None),
    candidate_type: Optional[str] = Query(default=None),
    min_confidence: Optional[float] = Query(default=None, ge=0.0, le=1.0),
    status_filter: Optional[str] = Query(default="active", alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
) -> RiskListResponse:
    """List prioritized RiskAssessment records associated with an intelligence run."""
    orchestrator = IntelligenceOrchestratorService(db)
    run = orchestrator.get_run(run_id)
    result = IntelligenceAggregatorService(db).get_run_risks(
        run,
        risk_tier=risk_tier,
        verification_status=verification_status,
        candidate_type=candidate_type,
        min_confidence=min_confidence,
        status=status_filter,
        page=page,
        page_size=page_size,
    )
    return RiskListResponse(
        items=[_to_risk_assessment_response(i) for i in result["items"]],
        total=result["total"],
        page=result["page"],
        page_size=result["page_size"],
        summary=RiskSummaryResponse(**result["summary"]),
    )
