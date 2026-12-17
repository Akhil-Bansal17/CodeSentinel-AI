import { NavigationTab } from "./navigation";

export type JobStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled";

export type KnownJobType =
  | "system.noop"
  | "repository.ingest"
  | "analysis.static"
  | "dependency.scan"
  | "architecture.analyze"
  | "search.index"
  | "health.assess"
  | "remediation.propose"
  | "cicd.audit";

export interface RemediationFailedCheck {
  check_id: string;
  check_name: string;
  diagnostic?: string | null;
}

export interface JobRecord {
  id: string;
  job_type: string;
  status: JobStatus;
  repository_id: string | null;
  payload_json: Record<string, unknown>;
  result_json: Record<string, unknown> | null;
  progress_percent: number;
  current_stage: string | null;
  started_at: string | null;
  completed_at: string | null;
  heartbeat_at: string | null;
  worker_id: string | null;
  error_summary: string | null;
  error_code: string | null;
  retry_count: number;
  max_retries: number;
  is_idempotent: boolean;
  cancel_requested: boolean;
  idempotency_key: string | null;
  created_at: string;
  updated_at: string;
}

export interface JobStatusSnapshot {
  id: string;
  job_type: string;
  status: JobStatus;
  repository_id: string | null;
  progress_percent: number;
  current_stage: string | null;
  cancel_requested: boolean;
  retry_count: number;
  max_retries: number;
  error_summary: string | null;
  error_code: string | null;
  started_at: string | null;
  completed_at: string | null;
  updated_at: string;
}

export interface JobListResponse {
  items: JobRecord[];
  total: number;
  page: number;
  page_size: number;
}

export interface JobSubmissionResponse {
  job_id: string;
  job_type: string;
  status: JobStatus;
  repository_id: string | null;
  progress_percent: number;
  current_stage: string | null;
  idempotency_key: string | null;
  status_url: string;
  job_url: string;
  created_at: string;
}

export interface JobTypeInfo {
  job_type: string;
  description: string;
  is_idempotent: boolean;
  requires_repository: boolean;
}

export interface JobCreatePayload {
  job_type: string;
  repository_id?: string | null;
  payload?: Record<string, unknown>;
  max_retries?: number;
  is_idempotent?: boolean;
  idempotency_key?: string;
}

export interface JobResultNavigationTarget {
  tab: NavigationTab;
  repositoryId?: string | null;
  proposalId?: string | null;
  detailSubTab?: "overview" | "analysis" | "dependencies" | "architecture" | "health" | "cicd";
}

export function isTerminalJobStatus(status: JobStatus): boolean {
  return status === "succeeded" || status === "failed" || status === "cancelled";
}

export function isActiveJobStatus(status: JobStatus): boolean {
  return status === "queued" || status === "running";
}

export function formatJobTypeLabel(jobType: string): string {
  switch (jobType) {
    case "repository.ingest":
      return "Repository Ingestion";
    case "analysis.static":
      return "Static & Security Analysis";
    case "dependency.scan":
      return "Dependency & SCA Scan";
    case "architecture.analyze":
      return "Architecture & Coupling";
    case "search.index":
      return "Code Search Indexing";
    case "health.assess":
      return "Codebase Health Score";
    case "remediation.propose":
      return "Remediation Proposal";
    case "cicd.audit":
      return "CI/CD Multi-Pillar Audit";
    case "system.noop":
      return "System Baseline Check";
    default:
      return jobType;
  }
}

export function resolveJobResultTarget(job: JobRecord): JobResultNavigationTarget | null {
  if (job.status !== "succeeded" || !job.result_json) {
    return null;
  }
  const result = job.result_json;
  const repoId =
    (typeof result.repository_id === "string" ? result.repository_id : null) || job.repository_id;

  switch (job.job_type) {
    case "repository.ingest":
      return { tab: "repositories", repositoryId: repoId, detailSubTab: "overview" };
    case "analysis.static":
      return { tab: "analysis", repositoryId: repoId, detailSubTab: "analysis" };
    case "dependency.scan":
      return { tab: "repositories", repositoryId: repoId, detailSubTab: "dependencies" };
    case "architecture.analyze":
      return { tab: "repositories", repositoryId: repoId, detailSubTab: "architecture" };
    case "health.assess":
      return { tab: "repositories", repositoryId: repoId, detailSubTab: "health" };
    case "search.index":
      return { tab: "code-search", repositoryId: repoId };
    case "remediation.propose":
      return {
        tab: "remediation",
        repositoryId: repoId,
        proposalId: typeof result.proposal_id === "string" ? result.proposal_id : null,
      };
    case "cicd.audit":
      return { tab: "cicd-audit", repositoryId: repoId, detailSubTab: "cicd" };
    default:
      return null;
  }
}
