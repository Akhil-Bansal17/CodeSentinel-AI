import { request } from "./api";
import {
  IntelligenceRunCreateRequest,
  IntelligenceRunDetail,
  IntelligenceRunListResponse,
  IntelligenceRunStatus,
} from "../types/intelligence";
import {
  CorrelationGroup,
  CorrelationListResponse,
} from "../types/correlation";
import {
  RootCauseCandidate,
  RootCauseListResponse,
} from "../types/rootCause";
import {
  ImpactAnalysis,
  ImpactListResponse,
  RiskAssessment,
  RiskListResponse,
} from "../types/impactRisk";

export const intelligenceService = {
  /** Start a coordinated multi-engine Repository Intelligence assessment (202 Accepted). */
  async startIntelligenceRun(
    repositoryId: string,
    payload: IntelligenceRunCreateRequest = {},
    idempotencyKey?: string
  ): Promise<IntelligenceRunDetail> {
    return request<IntelligenceRunDetail>(
      `/v1/repositories/${encodeURIComponent(repositoryId)}/intelligence-runs`,
      {
        method: "POST",
        headers: idempotencyKey ? { "Idempotency-Key": idempotencyKey } : undefined,
        body: JSON.stringify(payload),
      }
    );
  },

  /** List persisted intelligence runs for a repository newest-first. */
  async listIntelligenceRuns(
    repositoryId: string,
    params?: { status?: IntelligenceRunStatus; page?: number; pageSize?: number }
  ): Promise<IntelligenceRunListResponse> {
    const query = new URLSearchParams();
    if (params?.status) query.set("status", params.status);
    query.set("page", String(params?.page ?? 1));
    query.set("page_size", String(params?.pageSize ?? 20));
    return request<IntelligenceRunListResponse>(
      `/v1/repositories/${encodeURIComponent(repositoryId)}/intelligence-runs?${query.toString()}`
    );
  },

  /** Retrieve complete intelligence run details, step DAG statuses, and aggregated evidence. */
  async getIntelligenceRun(runId: string): Promise<IntelligenceRunDetail> {
    return request<IntelligenceRunDetail>(
      `/v1/intelligence-runs/${encodeURIComponent(runId)}`
    );
  },

  /** Cooperatively cancel an active intelligence run and propagate cancellation to child jobs. */
  async cancelIntelligenceRun(
    runId: string,
    reason?: string
  ): Promise<IntelligenceRunDetail> {
    return request<IntelligenceRunDetail>(
      `/v1/intelligence-runs/${encodeURIComponent(runId)}/cancel`,
      {
        method: "POST",
        body: JSON.stringify(reason ? { reason } : {}),
      }
    );
  },

  /** Retry eligible failed/blocked capabilities without rerunning already-succeeded stages. */
  async retryIntelligenceRun(
    runId: string,
    capabilities?: string[]
  ): Promise<IntelligenceRunDetail> {
    return request<IntelligenceRunDetail>(
      `/v1/intelligence-runs/${encodeURIComponent(runId)}/retry`,
      {
        method: "POST",
        body: JSON.stringify(capabilities ? { capabilities } : {}),
      }
    );
  },

  /** List cross-engine correlation groups associated with an intelligence run's snapshot. */
  async listRunCorrelations(
    runId: string,
    params?: {
      correlationType?: string;
      sourceEngine?: string;
      minConfidence?: number;
      status?: string;
      isContextual?: boolean;
      page?: number;
      pageSize?: number;
    }
  ): Promise<CorrelationListResponse> {
    const query = new URLSearchParams();
    if (params?.correlationType) query.set("correlation_type", params.correlationType);
    if (params?.sourceEngine) query.set("source_engine", params.sourceEngine);
    if (params?.minConfidence !== undefined) query.set("min_confidence", String(params.minConfidence));
    if (params?.status) query.set("status", params.status);
    if (params?.isContextual !== undefined) query.set("is_contextual", String(params.isContextual));
    query.set("page", String(params?.page ?? 1));
    query.set("page_size", String(params?.pageSize ?? 25));
    return request<CorrelationListResponse>(
      `/v1/intelligence-runs/${encodeURIComponent(runId)}/correlations?${query.toString()}`
    );
  },

  /** List verified correlation groups strictly scoped to repository and snapshot. */
  async listSnapshotCorrelations(
    repositoryId: string,
    snapshotId: string,
    params?: {
      correlationType?: string;
      sourceEngine?: string;
      minConfidence?: number;
      status?: string;
      page?: number;
      pageSize?: number;
    }
  ): Promise<CorrelationListResponse> {
    const query = new URLSearchParams();
    if (params?.correlationType) query.set("correlation_type", params.correlationType);
    if (params?.sourceEngine) query.set("source_engine", params.sourceEngine);
    if (params?.minConfidence !== undefined) query.set("min_confidence", String(params.minConfidence));
    if (params?.status) query.set("status", params.status);
    query.set("page", String(params?.page ?? 1));
    query.set("page_size", String(params?.pageSize ?? 25));
    return request<CorrelationListResponse>(
      `/v1/repositories/${encodeURIComponent(repositoryId)}/snapshots/${encodeURIComponent(snapshotId)}/correlations?${query.toString()}`
    );
  },

  /** Fetch one detailed correlation group scoped to repository and snapshot. */
  async getSnapshotCorrelationDetail(
    repositoryId: string,
    snapshotId: string,
    correlationId: string
  ): Promise<CorrelationGroup> {
    return request<CorrelationGroup>(
      `/v1/repositories/${encodeURIComponent(repositoryId)}/snapshots/${encodeURIComponent(snapshotId)}/correlations/${encodeURIComponent(correlationId)}`
    );
  },

  /** List explainable Phase 5.3 Root Cause Candidates associated with an intelligence run's snapshot. */
  async listRunRootCauses(
    runId: string,
    params?: {
      status?: string;
      confidenceTier?: string;
      candidateType?: string;
      correlationGroupId?: string;
      verificationStatus?: string;
      page?: number;
      pageSize?: number;
    }
  ): Promise<RootCauseListResponse> {
    const query = new URLSearchParams();
    if (params?.status) query.set("status", params.status);
    if (params?.confidenceTier) query.set("confidence_tier", params.confidenceTier);
    if (params?.candidateType) query.set("candidate_type", params.candidateType);
    if (params?.correlationGroupId) query.set("correlation_group_id", params.correlationGroupId);
    if (params?.verificationStatus) query.set("verification_status", params.verificationStatus);
    query.set("page", String(params?.page ?? 1));
    query.set("page_size", String(params?.pageSize ?? 25));
    return request<RootCauseListResponse>(
      `/v1/intelligence-runs/${encodeURIComponent(runId)}/root-causes?${query.toString()}`
    );
  },

  /** List explainable Phase 5.3 Root Cause Candidates strictly scoped to repository and snapshot. */
  async listSnapshotRootCauses(
    repositoryId: string,
    snapshotId: string,
    params?: {
      status?: string;
      confidenceTier?: string;
      candidateType?: string;
      correlationGroupId?: string;
      verificationStatus?: string;
      page?: number;
      pageSize?: number;
    }
  ): Promise<RootCauseListResponse> {
    const query = new URLSearchParams();
    if (params?.status) query.set("status", params.status);
    if (params?.confidenceTier) query.set("confidence_tier", params.confidenceTier);
    if (params?.candidateType) query.set("candidate_type", params.candidateType);
    if (params?.correlationGroupId) query.set("correlation_group_id", params.correlationGroupId);
    if (params?.verificationStatus) query.set("verification_status", params.verificationStatus);
    query.set("page", String(params?.page ?? 1));
    query.set("page_size", String(params?.pageSize ?? 25));
    return request<RootCauseListResponse>(
      `/v1/repositories/${encodeURIComponent(repositoryId)}/snapshots/${encodeURIComponent(snapshotId)}/root-causes?${query.toString()}`
    );
  },

  /** Fetch one detailed Root Cause Candidate strictly scoped to repository and snapshot. */
  async getSnapshotRootCauseDetail(
    repositoryId: string,
    snapshotId: string,
    candidateId: string
  ): Promise<RootCauseCandidate> {
    return request<RootCauseCandidate>(
      `/v1/repositories/${encodeURIComponent(repositoryId)}/snapshots/${encodeURIComponent(snapshotId)}/root-causes/${encodeURIComponent(candidateId)}`
    );
  },

  /** List Phase 5.4 Impact Analyses associated with an intelligence run's snapshot. */
  async listRunImpacts(
    runId: string,
    params?: {
      impactClassification?: string;
      entityType?: string;
      rootCauseCandidateId?: string;
      status?: string;
      page?: number;
      pageSize?: number;
    }
  ): Promise<ImpactListResponse> {
    const query = new URLSearchParams();
    if (params?.impactClassification) query.set("impact_classification", params.impactClassification);
    if (params?.entityType) query.set("entity_type", params.entityType);
    if (params?.rootCauseCandidateId) query.set("root_cause_candidate_id", params.rootCauseCandidateId);
    if (params?.status) query.set("status", params.status);
    query.set("page", String(params?.page ?? 1));
    query.set("page_size", String(params?.pageSize ?? 25));
    return request<ImpactListResponse>(
      `/v1/intelligence-runs/${encodeURIComponent(runId)}/impact?${query.toString()}`
    );
  },

  /** List Phase 5.4 Impact Analyses strictly scoped to repository and snapshot. */
  async listSnapshotImpacts(
    repositoryId: string,
    snapshotId: string,
    params?: {
      impactClassification?: string;
      entityType?: string;
      rootCauseCandidateId?: string;
      status?: string;
      page?: number;
      pageSize?: number;
    }
  ): Promise<ImpactListResponse> {
    const query = new URLSearchParams();
    if (params?.impactClassification) query.set("impact_classification", params.impactClassification);
    if (params?.entityType) query.set("entity_type", params.entityType);
    if (params?.rootCauseCandidateId) query.set("root_cause_candidate_id", params.rootCauseCandidateId);
    if (params?.status) query.set("status", params.status);
    query.set("page", String(params?.page ?? 1));
    query.set("page_size", String(params?.pageSize ?? 25));
    return request<ImpactListResponse>(
      `/v1/repositories/${encodeURIComponent(repositoryId)}/snapshots/${encodeURIComponent(snapshotId)}/impact?${query.toString()}`
    );
  },

  /** Fetch one detailed Impact Analysis strictly scoped to repository and snapshot. */
  async getSnapshotImpactDetail(
    repositoryId: string,
    snapshotId: string,
    impactId: string
  ): Promise<ImpactAnalysis> {
    return request<ImpactAnalysis>(
      `/v1/repositories/${encodeURIComponent(repositoryId)}/snapshots/${encodeURIComponent(snapshotId)}/impact/${encodeURIComponent(impactId)}`
    );
  },

  /** Fetch the Impact Analysis for a specific RootCauseCandidate. */
  async getRootCauseImpact(
    repositoryId: string,
    snapshotId: string,
    candidateId: string
  ): Promise<ImpactAnalysis> {
    return request<ImpactAnalysis>(
      `/v1/repositories/${encodeURIComponent(repositoryId)}/snapshots/${encodeURIComponent(snapshotId)}/root-causes/${encodeURIComponent(candidateId)}/impact`
    );
  },

  /** List Phase 5.4 Prioritized Risk Assessments associated with an intelligence run's snapshot. */
  async listRunRisks(
    runId: string,
    params?: {
      riskTier?: string;
      verificationStatus?: string;
      candidateType?: string;
      minConfidence?: number;
      status?: string;
      page?: number;
      pageSize?: number;
    }
  ): Promise<RiskListResponse> {
    const query = new URLSearchParams();
    if (params?.riskTier) query.set("risk_tier", params.riskTier);
    if (params?.verificationStatus) query.set("verification_status", params.verificationStatus);
    if (params?.candidateType) query.set("candidate_type", params.candidateType);
    if (params?.minConfidence !== undefined) query.set("min_confidence", String(params.minConfidence));
    if (params?.status) query.set("status", params.status);
    query.set("page", String(params?.page ?? 1));
    query.set("page_size", String(params?.pageSize ?? 25));
    return request<RiskListResponse>(
      `/v1/intelligence-runs/${encodeURIComponent(runId)}/risks?${query.toString()}`
    );
  },

  /** List prioritized Risk Assessments strictly scoped to repository and snapshot. */
  async listSnapshotRisks(
    repositoryId: string,
    snapshotId: string,
    params?: {
      riskTier?: string;
      verificationStatus?: string;
      candidateType?: string;
      minConfidence?: number;
      status?: string;
      page?: number;
      pageSize?: number;
    }
  ): Promise<RiskListResponse> {
    const query = new URLSearchParams();
    if (params?.riskTier) query.set("risk_tier", params.riskTier);
    if (params?.verificationStatus) query.set("verification_status", params.verificationStatus);
    if (params?.candidateType) query.set("candidate_type", params.candidateType);
    if (params?.minConfidence !== undefined) query.set("min_confidence", String(params.minConfidence));
    if (params?.status) query.set("status", params.status);
    query.set("page", String(params?.page ?? 1));
    query.set("page_size", String(params?.pageSize ?? 25));
    return request<RiskListResponse>(
      `/v1/repositories/${encodeURIComponent(repositoryId)}/snapshots/${encodeURIComponent(snapshotId)}/risks/prioritized?${query.toString()}`
    );
  },

  /** Fetch one detailed Risk Assessment strictly scoped to repository and snapshot. */
  async getSnapshotRiskDetail(
    repositoryId: string,
    snapshotId: string,
    riskId: string
  ): Promise<RiskAssessment> {
    return request<RiskAssessment>(
      `/v1/repositories/${encodeURIComponent(repositoryId)}/snapshots/${encodeURIComponent(snapshotId)}/risks/${encodeURIComponent(riskId)}`
    );
  },
};
