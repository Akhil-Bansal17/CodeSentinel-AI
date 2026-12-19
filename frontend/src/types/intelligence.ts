import { NavigationTab } from "./navigation";
import { RepositoryDetailTab } from "../components/repository/RepositoryDetailView";

export type IntelligenceRunStatus =
  | "queued"
  | "running"
  | "partially_succeeded"
  | "succeeded"
  | "failed"
  | "cancelling"
  | "cancelled";

export type IntelligenceStepStatus =
  | "pending_dependency"
  | "queued"
  | "running"
  | "succeeded"
  | "failed"
  | "cancelled"
  | "blocked_by_upstream";

export interface IntelligenceStep {
  id: string;
  intelligence_run_id: string;
  capability: string;
  stage_group: "preparation" | "core_intelligence" | "final_intelligence" | string;
  execution_order: number;
  status: IntelligenceStepStatus;
  depends_on: string[];
  wait_for_completion: string[];
  job_id: string | null;
  job_status: string | null;
  job_progress_percent: number | null;
  job_current_stage: string | null;
  job_started_at: string | null;
  job_completed_at: string | null;
  job_error_code: string | null;
  job_error_summary: string | null;
  job_retry_count: number | null;
  job_max_retries: number | null;
  result_ref: Record<string, unknown> | null;
  created_at: string;
  updated_at: string;
}

export interface ModuleFindingLink {
  file_path: string;
  in_architecture_graph: boolean;
  static_finding_count: number;
  static_finding_ids: string[];
  severity_breakdown: Record<string, number>;
  architecture_violation_count: number;
  architecture_violation_ids: string[];
  cycle_ids: string[];
  afferent_coupling: number | null;
  efferent_coupling: number | null;
  instability: number | null;
}

export interface DependencyModuleLink {
  vulnerability_id: string;
  advisory_id: string;
  package_name: string;
  ecosystem: string;
  severity: string;
  manifest_path: string;
  remediation_version: string | null;
  importing_modules: string[];
  importing_module_count: number;
}

export interface IntelligenceAggregatedResult {
  references: {
    snapshot?: {
      snapshot_id: string;
      status: string;
      branch?: string | null;
      commit_sha?: string | null;
      file_count: number;
      source_file_count: number;
      total_lines_of_code: number;
      completed_at?: string | null;
    } | null;
    static_analysis?: {
      analysis_run_id: string;
      snapshot_id: string;
      status: string;
      files_discovered: number;
      files_analyzed: number;
      files_skipped: number;
      findings_count: number;
      severity_distribution: Record<string, number>;
      category_distribution: Record<string, number>;
    } | null;
    dependency_analysis?: {
      dependency_run_id: string;
      snapshot_id: string;
      status: string;
      manifest_files_count: number;
      dependencies_discovered: number;
      dependencies_resolved: number;
      vulnerabilities_count: number;
      vulnerabilities_by_severity: Record<string, number>;
    } | null;
    architecture_analysis?: {
      architecture_run_id: string;
      snapshot_id: string;
      status: string;
      modules_analyzed: number;
      internal_edges_count: number;
      external_deps_count: number;
      cycles_count: number;
      violations_count: number;
      policy_configured: boolean;
    } | null;
    search_index?: {
      index_run_id: string;
      snapshot_id: string;
      status: string;
      chunk_count: number;
      files_indexed: number;
      files_skipped: number;
      embedding_provider: string;
    } | null;
    health_assessment?: {
      assessment_id: string;
      snapshot_id: string;
      status: string;
      overall_score: number | null;
      scoring_version: string;
      contributing_runs: Record<string, string | null>;
      missing_inputs: string[];
    } | null;
    cicd_audit?: {
      audit_id: string;
      snapshot_id: string | null;
      overall_status: string;
      total_checks: number;
      passed_checks: number;
      warning_checks: number;
      failed_checks: number;
      total_findings: number;
    } | null;
  };
  totals: {
    static_findings: number;
    dependencies_discovered: number;
    dependency_vulnerabilities: number;
    architecture_modules: number;
    architecture_cycles: number;
    architecture_violations: number;
    indexed_chunks: number;
    health_score: number | null;
    health_status: string | null;
    cicd_overall_status: string | null;
  };
  step_counts: {
    total: number;
    succeeded: number;
    failed: number;
    blocked: number;
    cancelled: number;
    running: number;
    queued: number;
    pending_dependency: number;
  };
  evidence_links: {
    module_finding_links: ModuleFindingLink[];
    dependency_module_links: DependencyModuleLink[];
    health_provenance?: Record<string, string | null> | null;
  };
}

export interface IntelligenceRunSummary {
  id: string;
  repository_id: string;
  snapshot_id: string | null;
  status: IntelligenceRunStatus;
  progress_percent: number;
  current_stage: string | null;
  requested_capabilities: string[];
  cancel_requested: boolean;
  error_code: string | null;
  error_summary: string | null;
  idempotency_key: string | null;
  initiated_by: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
  summary_json: Record<string, unknown>;
  steps: IntelligenceStep[];
}

export interface IntelligenceRunDetail extends IntelligenceRunSummary {
  aggregated: IntelligenceAggregatedResult;
}

export interface IntelligenceRunListResponse {
  items: IntelligenceRunSummary[];
  total: number;
  page: number;
  page_size: number;
}

export interface IntelligenceRunCreateRequest {
  capabilities?: string[];
  snapshot_id?: string;
  reingest?: boolean;
  include_cicd_audit?: boolean;
  local_path?: string;
  force_reindex?: boolean;
  policy_json?: string;
  idempotency_key?: string;
  max_child_retries?: number;
}

export function isActiveIntelligenceStatus(status: IntelligenceRunStatus): boolean {
  return status === "queued" || status === "running" || status === "cancelling";
}

export function isRetryableIntelligenceStatus(status: IntelligenceRunStatus): boolean {
  return status === "failed" || status === "partially_succeeded";
}

export function formatStageGroupLabel(stageGroup: string): string {
  switch (stageGroup) {
    case "preparation":
      return "Stage A — Preparation";
    case "core_intelligence":
      return "Stage B — Core Intelligence";
    case "final_intelligence":
      return "Stage C — Synthesis & Audit";
    default:
      return stageGroup;
  }
}

export function resolveStepResultNavigation(
  capability: string
): { tab?: NavigationTab; detailSubTab?: RepositoryDetailTab } | null {
  switch (capability) {
    case "repository.ingest":
      return { tab: "repositories", detailSubTab: "overview" };
    case "analysis.static":
      return { tab: "repositories", detailSubTab: "analysis" };
    case "dependency.scan":
      return { tab: "repositories", detailSubTab: "dependencies" };
    case "architecture.analyze":
      return { tab: "repositories", detailSubTab: "architecture" };
    case "health.assess":
      return { tab: "repositories", detailSubTab: "health" };
    case "search.index":
      return { tab: "code-search" };
    case "cicd.audit":
      return { tab: "repositories", detailSubTab: "cicd" };
    default:
      return null;
  }
}
