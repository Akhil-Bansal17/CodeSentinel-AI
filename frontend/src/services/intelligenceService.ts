import { request } from "./api";
import {
  IntelligenceRunCreateRequest,
  IntelligenceRunDetail,
  IntelligenceRunListResponse,
  IntelligenceRunStatus,
} from "../types/intelligence";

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
};
