import { request } from "./api";
import {
  JobCreatePayload,
  JobListResponse,
  JobRecord,
  JobStatus,
  JobStatusSnapshot,
  JobSubmissionResponse,
  JobTypeInfo,
} from "../types/job";
import { RepositoryCreatePayload } from "../types/api";
import { RemediationProposalCreateRequest } from "../types/remediation";

function buildOptionalHeaders(idempotencyKey?: string): Record<string, string> | undefined {
  if (!idempotencyKey) return undefined;
  return { "Idempotency-Key": idempotencyKey };
}

export const jobService = {
  /** Submit a raw persistent job via POST /api/v1/jobs */
  async createJob(payload: JobCreatePayload): Promise<JobRecord> {
    return request<JobRecord>("/v1/jobs", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  /** Retrieve paginated persistent jobs with optional filters */
  async listJobs(params?: {
    repositoryId?: string;
    status?: JobStatus;
    jobType?: string;
    page?: number;
    pageSize?: number;
  }): Promise<JobListResponse> {
    const query = new URLSearchParams();
    if (params?.repositoryId) query.set("repository_id", params.repositoryId);
    if (params?.status) query.set("status", params.status);
    if (params?.jobType) query.set("job_type", params.jobType);
    query.set("page", String(params?.page ?? 1));
    query.set("page_size", String(params?.pageSize ?? 25));

    return request<JobListResponse>(`/v1/jobs?${query.toString()}`);
  },

  /** Fetch full persisted job record including result_json */
  async getJob(jobId: string): Promise<JobRecord> {
    return request<JobRecord>(`/v1/jobs/${encodeURIComponent(jobId)}`);
  },

  /** Poll lightweight job status and progress without transferring large result payloads */
  async getJobStatus(jobId: string): Promise<JobStatusSnapshot> {
    return request<JobStatusSnapshot>(`/v1/jobs/${encodeURIComponent(jobId)}/status`);
  },

  /** Request cancellation of a queued or running job */
  async cancelJob(jobId: string, reason?: string): Promise<JobRecord> {
    return request<JobRecord>(`/v1/jobs/${encodeURIComponent(jobId)}/cancel`, {
      method: "POST",
      body: JSON.stringify(reason ? { reason } : {}),
    });
  },

  /** Discover registered backend job handlers and safety flags */
  async getJobTypes(): Promise<JobTypeInfo[]> {
    return request<JobTypeInfo[]>("/v1/jobs/types");
  },

  // -------------------------------------------------------------------------
  // Domain Asynchronous Submissions (202 Accepted -> JobSubmissionResponse)
  // -------------------------------------------------------------------------

  async submitRepositoryIngest(
    payload: RepositoryCreatePayload,
    idempotencyKey?: string
  ): Promise<JobSubmissionResponse> {
    return request<JobSubmissionResponse>("/v1/repositories/async", {
      method: "POST",
      headers: buildOptionalHeaders(idempotencyKey),
      body: JSON.stringify(payload),
    });
  },

  async submitRepositoryReingest(
    repositoryId: string,
    payload?: { local_path?: string },
    idempotencyKey?: string
  ): Promise<JobSubmissionResponse> {
    return request<JobSubmissionResponse>(
      `/v1/repositories/${encodeURIComponent(repositoryId)}/reingest/async`,
      {
        method: "POST",
        headers: buildOptionalHeaders(idempotencyKey),
        body: JSON.stringify(payload || {}),
      }
    );
  },

  async submitStaticAnalysis(
    repositoryId: string,
    payload?: { snapshot_id?: string; config?: Record<string, unknown> },
    idempotencyKey?: string
  ): Promise<JobSubmissionResponse> {
    return request<JobSubmissionResponse>(
      `/v1/repositories/${encodeURIComponent(repositoryId)}/analyses/async`,
      {
        method: "POST",
        headers: buildOptionalHeaders(idempotencyKey),
        body: JSON.stringify(payload || {}),
      }
    );
  },

  async submitDependencyScan(
    repositoryId: string,
    payload?: { snapshot_id?: string; config?: Record<string, unknown> },
    idempotencyKey?: string
  ): Promise<JobSubmissionResponse> {
    return request<JobSubmissionResponse>(
      `/v1/repositories/${encodeURIComponent(repositoryId)}/dependency-analyses/async`,
      {
        method: "POST",
        headers: buildOptionalHeaders(idempotencyKey),
        body: JSON.stringify(payload || {}),
      }
    );
  },

  async submitArchitectureAnalysis(
    repositoryId: string,
    payload?: { snapshot_id?: string; policy_json?: string },
    idempotencyKey?: string
  ): Promise<JobSubmissionResponse> {
    return request<JobSubmissionResponse>(
      `/v1/repositories/${encodeURIComponent(repositoryId)}/architecture/async`,
      {
        method: "POST",
        headers: buildOptionalHeaders(idempotencyKey),
        body: JSON.stringify(payload || {}),
      }
    );
  },

  async submitSearchIndex(
    repositoryId: string,
    snapshotId: string,
    payload?: { force_reindex?: boolean; local_path_override?: string },
    idempotencyKey?: string
  ): Promise<JobSubmissionResponse> {
    return request<JobSubmissionResponse>(
      `/v1/repositories/${encodeURIComponent(repositoryId)}/snapshots/${encodeURIComponent(snapshotId)}/index/async`,
      {
        method: "POST",
        headers: buildOptionalHeaders(idempotencyKey),
        body: JSON.stringify(payload || {}),
      }
    );
  },

  async submitHealthAssessment(
    repositoryId: string,
    snapshotId?: string,
    idempotencyKey?: string
  ): Promise<JobSubmissionResponse> {
    const qs = snapshotId ? `?snapshot_id=${encodeURIComponent(snapshotId)}` : "";
    return request<JobSubmissionResponse>(
      `/v1/repositories/${encodeURIComponent(repositoryId)}/health/async${qs}`,
      {
        method: "POST",
        headers: buildOptionalHeaders(idempotencyKey),
      }
    );
  },

  async submitRemediationProposal(
    payload: RemediationProposalCreateRequest,
    idempotencyKey?: string
  ): Promise<JobSubmissionResponse> {
    return request<JobSubmissionResponse>("/v1/remediation/proposals/async", {
      method: "POST",
      headers: buildOptionalHeaders(idempotencyKey),
      body: JSON.stringify(payload),
    });
  },

  async submitCicdAudit(
    payload: { repository_id: string; snapshot_id?: string },
    idempotencyKey?: string
  ): Promise<JobSubmissionResponse> {
    return request<JobSubmissionResponse>("/v1/cicd/audits/run/async", {
      method: "POST",
      headers: buildOptionalHeaders(idempotencyKey),
      body: JSON.stringify(payload),
    });
  },
};
