import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import React from "react";
import {
  formatJobTypeLabel,
  isActiveJobStatus,
  isTerminalJobStatus,
  JobRecord,
  JobStatusSnapshot,
  JobSubmissionResponse,
  resolveJobResultTarget,
} from "../src/types/job";
import { JobProvider } from "../src/context/JobContext";
import { useJobContext } from "../src/hooks/useJobContext";
import { JobInlineTracker } from "../src/components/jobs/JobInlineTracker";
import { JobDetailsPanel } from "../src/components/jobs/JobDetailsPanel";
import { GlobalJobsDrawer } from "../src/components/jobs/GlobalJobsDrawer";
import { AddRepositoryModal } from "../src/components/repository/AddRepositoryModal";
import { AnalysisPage } from "../src/pages/AnalysisPage";
import { DependencyView } from "../src/components/dependency/DependencyView";
import { ArchitectureView } from "../src/components/architecture/ArchitectureView";
import { CodebaseHealthDashboard } from "../src/components/architecture/CodebaseHealthDashboard";
import { CodeSearchPage } from "../src/pages/CodeSearchPage";
import { FindingDetailModal } from "../src/components/analysis/FindingDetailModal";
import { CiCdAuditPage } from "../src/pages/CiCdAuditPage";
import { jobService } from "../src/services/jobService";
import { repositoryService } from "../src/services/repositoryService";
import { analysisService } from "../src/services/analysisService";
import { dependencyService } from "../src/services/dependencyService";
import * as architectureService from "../src/services/architectureService";
import * as healthService from "../src/services/healthService";
import { searchService } from "../src/services/searchService";
import { remediationService } from "../src/services/remediationService";
import { cicdService } from "../src/services/cicdService";
import { Repository } from "../src/types/api";
import { AnalysisFinding } from "../src/types/analysis";

function makeJob(overrides: Partial<JobRecord> = {}): JobRecord {
  const now = "2026-12-17T15:00:00Z";
  return {
    id: overrides.id || "job-11111111-1111-1111-1111-111111111111",
    job_type: overrides.job_type || "analysis.static",
    status: overrides.status || "queued",
    repository_id: overrides.repository_id !== undefined ? overrides.repository_id : "repo-1",
    payload_json: overrides.payload_json || { snapshot_id: "snap-1" },
    result_json: overrides.result_json !== undefined ? overrides.result_json : null,
    progress_percent: overrides.progress_percent ?? 0,
    current_stage: overrides.current_stage !== undefined ? overrides.current_stage : "queued",
    started_at: overrides.started_at ?? null,
    completed_at: overrides.completed_at ?? null,
    heartbeat_at: overrides.heartbeat_at ?? null,
    worker_id: overrides.worker_id ?? null,
    error_summary: overrides.error_summary ?? null,
    error_code: overrides.error_code ?? null,
    retry_count: overrides.retry_count ?? 0,
    max_retries: overrides.max_retries ?? 0,
    is_idempotent: overrides.is_idempotent ?? true,
    cancel_requested: overrides.cancel_requested ?? false,
    idempotency_key: overrides.idempotency_key ?? null,
    created_at: overrides.created_at || now,
    updated_at: overrides.updated_at || now,
  };
}

function makeSubmission(overrides: Partial<JobSubmissionResponse> = {}): JobSubmissionResponse {
  const id = overrides.job_id || "job-22222222-2222-2222-2222-222222222222";
  return {
    job_id: id,
    job_type: overrides.job_type || "analysis.static",
    status: overrides.status || "queued",
    repository_id: overrides.repository_id !== undefined ? overrides.repository_id : "repo-1",
    progress_percent: overrides.progress_percent ?? 0,
    current_stage: overrides.current_stage ?? "queued",
    idempotency_key: null,
    status_url: `/api/v1/jobs/${id}/status`,
    job_url: `/api/v1/jobs/${id}`,
    created_at: "2026-12-17T15:00:00Z",
  };
}

const sampleRepo: Repository = {
  id: "repo-1",
  name: "sentinel-demo",
  source_type: "local",
  source_url: null,
  source_identifier: "/workspace/sentinel-demo",
  default_branch: "main",
  status: "completed",
  created_at: "2026-12-17T10:00:00Z",
  updated_at: "2026-12-17T10:05:00Z",
  latest_snapshot: {
    id: "snap-1",
    repository_id: "repo-1",
    status: "completed",
    branch: "main",
    commit_sha: "abc1234",
    started_at: "2026-12-17T10:00:00Z",
    completed_at: "2026-12-17T10:05:00Z",
    file_count: 12,
    source_file_count: 10,
    ignored_file_count: 2,
    total_size_bytes: 12000,
    directory_count: 3,
    total_lines_of_code: 450,
    language_distribution: {
      python: {
        file_count: 10,
        lines_of_code: 450,
        size_bytes: 12000,
        percentage: 100,
      },
    },
    metrics_json: {
      summary: {
        total_files: 12,
        source_files: 10,
        ignored_files: 2,
        total_size_bytes: 12000,
        directory_count: 3,
        total_lines_of_code: 450,
      },
      language_distribution: {
        python: {
          file_count: 10,
          lines_of_code: 450,
          size_bytes: 12000,
          percentage: 100,
        },
      },
      category_distribution: {},
      largest_files: [],
      top_level_directories: [],
    },
  },
};

const HarnessControls: React.FC = () => {
  const ctx = useJobContext();
  return (
    <div>
      <span data-testid="active-count">{ctx.activeCount}</span>
      <span data-testid="total-count">{ctx.jobs.length}</span>
      {ctx.pollWarning && <span data-testid="poll-warning">{ctx.pollWarning}</span>}
      <button type="button" onClick={() => ctx.setDrawerOpen(true)}>
        Open Drawer
      </button>
    </div>
  );
};

describe("Phase 3 Frontend Persistent Job Integration", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
    vi.restoreAllMocks();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("resolves navigation targets cleanly for all domain job types", () => {
    expect(isActiveJobStatus("queued")).toBe(true);
    expect(isActiveJobStatus("running")).toBe(true);
    expect(isTerminalJobStatus("succeeded")).toBe(true);
    expect(isTerminalJobStatus("cancelled")).toBe(true);
    expect(formatJobTypeLabel("cicd.audit")).toBe("CI/CD Multi-Pillar Audit");

    expect(
      resolveJobResultTarget(
        makeJob({
          job_type: "remediation.propose",
          status: "succeeded",
          result_json: { repository_id: "repo-1", proposal_id: "prop-99" },
        })
      )
    ).toEqual({ tab: "remediation", repositoryId: "repo-1", proposalId: "prop-99" });

    expect(
      resolveJobResultTarget(
        makeJob({
          job_type: "dependency.scan",
          status: "succeeded",
          result_json: { repository_id: "repo-1" },
        })
      )
    ).toEqual({ tab: "repositories", repositoryId: "repo-1", detailSubTab: "dependencies" });

    expect(
      resolveJobResultTarget(
        makeJob({
          job_type: "cicd.audit",
          status: "succeeded",
          result_json: { repository_id: "repo-1", audit_id: "audit-1" },
        })
      )
    ).toEqual({ tab: "cicd-audit", repositoryId: "repo-1", detailSubTab: "cicd" });

    expect(resolveJobResultTarget(makeJob({ status: "failed", result_json: { ok: false } }))).toBeNull();
  });

  it("displays explicit remediation validation failure warning and blocks retry on non-idempotent jobs", () => {
    const failedNonIdempotent = makeJob({
      id: "job-rem-fail",
      job_type: "remediation.propose",
      status: "failed",
      is_idempotent: false,
      error_summary: "Worker interrupted",
    });

    const { rerender } = render(
      <JobInlineTracker
        job={failedNonIdempotent}
        onRetry={vi.fn()}
        onCancel={vi.fn()}
      />
    );
    expect(screen.queryByRole("button", { name: /Retry/i })).not.toBeInTheDocument();

    const validationFailedJob = makeJob({
      id: "job-rem-valfail",
      job_type: "remediation.propose",
      status: "succeeded",
      is_idempotent: false,
      result_json: {
        proposal_id: "prop-1",
        validation_passed: false,
        validation_status: "VALIDATION_FAILED",
        failed_checks: [
          {
            check_id: "syntax_parse",
            check_name: "AST Syntax Check",
            diagnostic: "Unexpected indentation after patch",
          },
        ],
      },
    });

    rerender(
      <JobInlineTracker
        job={validationFailedJob}
        onOpenResult={vi.fn()}
      />
    );
    expect(screen.getByText(/VALIDATION_FAILED/i)).toBeInTheDocument();
    expect(screen.getByText(/Review failed checks before approval/i)).toBeInTheDocument();

    rerender(<JobDetailsPanel job={validationFailedJob} onOpenResult={vi.fn()} />);
    expect(screen.getByText(/Unexpected indentation after patch/i)).toBeInTheDocument();
  });

  it("polls simultaneous active jobs, recovers from transient poll failures, hydrates terminal details, and cleans up interval", async () => {
    vi.useFakeTimers();

    const jobA = makeJob({
      id: "job-a",
      job_type: "analysis.static",
      status: "running",
      progress_percent: 30,
      current_stage: "ast_parsing",
    });
    const jobB = makeJob({
      id: "job-b",
      job_type: "cicd.audit",
      status: "queued",
      progress_percent: 0,
      current_stage: "queued",
    });

    window.sessionStorage.setItem("codesentinel_tracked_job_ids", JSON.stringify(["job-a", "job-b"]));

    vi.spyOn(jobService, "listJobs").mockResolvedValue({
      items: [jobA, jobB],
      total: 2,
      page: 1,
      page_size: 25,
    });

    let tickCount = 0;
    const statusSpy = vi.spyOn(jobService, "getJobStatus").mockImplementation(async (id) => {
      tickCount += 1;
      if (tickCount <= 2) {
        throw new Error("Temporary timeout");
      }
      const terminalSnap: JobStatusSnapshot = {
        id,
        job_type: id === "job-a" ? "analysis.static" : "cicd.audit",
        status: "succeeded",
        repository_id: "repo-1",
        progress_percent: 100,
        current_stage: "completed",
        cancel_requested: false,
        retry_count: 0,
        max_retries: 0,
        error_summary: null,
        error_code: null,
        started_at: "2026-12-17T15:00:01Z",
        completed_at: "2026-12-17T15:00:05Z",
        updated_at: "2026-12-17T15:00:05Z",
      };
      return terminalSnap;
    });

    const fullSpy = vi.spyOn(jobService, "getJob").mockImplementation(async (id) =>
      makeJob({
        id,
        job_type: id === "job-a" ? "analysis.static" : "cicd.audit",
        status: "succeeded",
        progress_percent: 100,
        current_stage: "completed",
        result_json: { repository_id: "repo-1", audit_id: "audit-55" },
      })
    );

    const onNav = vi.fn();

    const { unmount } = render(
      <JobProvider pollIntervalMs={500} onNavigateToResult={onNav}>
        <HarnessControls />
        <GlobalJobsDrawer repositoryNamesById={{ "repo-1": "sentinel-demo" }} />
      </JobProvider>
    );

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByTestId("active-count").textContent).toBe("2");

    // Tick 1: both polls experience transient timeout without dropping jobs
    await act(async () => {
      vi.advanceTimersByTime(550);
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(screen.getByTestId("poll-warning")).toHaveTextContent(/Temporary timeout/);
    expect(screen.getByTestId("active-count").textContent).toBe("2");

    // Tick 2: job-a completes cleanly, warning clears, all jobs terminal
    await act(async () => {
      vi.advanceTimersByTime(550);
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(screen.queryByTestId("poll-warning")).not.toBeInTheDocument();
    expect(screen.getByTestId("active-count").textContent).toBe("0");
    expect(fullSpy).toHaveBeenCalledWith("job-a");
    expect(fullSpy).toHaveBeenCalledWith("job-b");

    // Polling interval should have stopped when activeCount reached 0
    const statusCallsAfterTerminal = statusSpy.mock.calls.length;
    await act(async () => {
      vi.advanceTimersByTime(2000);
    });
    expect(statusSpy.mock.calls.length).toBe(statusCallsAfterTerminal);

    // Drawer opens and navigates to result
    fireEvent.click(screen.getByRole("button", { name: "Open Drawer" }));
    expect(screen.getByRole("dialog", { name: "Background Jobs Monitor" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Open Result" }));
    expect(onNav).toHaveBeenCalledTimes(1);

    unmount();
  });

  it("supports cooperative cancellation and safe idempotent retry inside GlobalJobsDrawer", async () => {
    const runningJob = makeJob({
      id: "job-cancel-1",
      job_type: "architecture.analyze",
      status: "running",
      progress_percent: 45,
      current_stage: "cycle_detection",
      is_idempotent: true,
      created_at: "2026-12-17T15:02:00Z",
    });
    const failedJob = makeJob({
      id: "job-retry-1",
      job_type: "dependency.scan",
      status: "failed",
      progress_percent: 40,
      is_idempotent: true,
      error_summary: "Transient OSV network issue",
      created_at: "2026-12-17T15:01:00Z",
    });

    vi.spyOn(jobService, "listJobs").mockResolvedValue({
      items: [runningJob, failedJob],
      total: 2,
      page: 1,
      page_size: 25,
    });
    const cancelSpy = vi.spyOn(jobService, "cancelJob").mockResolvedValue({
      ...runningJob,
      cancel_requested: true,
    });
    const createSpy = vi.spyOn(jobService, "createJob").mockResolvedValue(
      makeJob({ id: "job-retry-2", job_type: "dependency.scan", status: "queued" })
    );

    render(
      <JobProvider pollIntervalMs={0}>
        <HarnessControls />
        <GlobalJobsDrawer />
      </JobProvider>
    );

    fireEvent.click(await screen.findByRole("button", { name: "Open Drawer" }));
    fireEvent.click((await screen.findAllByText("Architecture & Coupling"))[0]);
    await waitFor(() =>
      expect(screen.getByRole("button", { name: /Request Cancellation/i })).toBeInTheDocument()
    );

    fireEvent.click(screen.getByRole("button", { name: /Request Cancellation/i }));
    await waitFor(() => expect(cancelSpy).toHaveBeenCalledWith("job-cancel-1", undefined));
    expect(await screen.findByText(/Cancellation has been requested/i)).toBeInTheDocument();

    // Select failed job to test Resubmit Job
    fireEvent.click((await screen.findAllByText("Dependency & SCA Scan"))[0]);
    const resubmitBtn = await screen.findByRole("button", { name: /Resubmit Job/i });
    fireEvent.click(resubmitBtn);
    await waitFor(() =>
      expect(createSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          job_type: "dependency.scan",
          repository_id: "repo-1",
          is_idempotent: true,
        })
      )
    );
  });

  it("queues background ingestion job from AddRepositoryModal", async () => {
    vi.spyOn(jobService, "listJobs").mockResolvedValue({ items: [], total: 0, page: 1, page_size: 25 });
    const submitSpy = vi.spyOn(jobService, "submitRepositoryIngest").mockResolvedValue(
      makeSubmission({ job_id: "job-ing-1", job_type: "repository.ingest", repository_id: null })
    );
    const onClose = vi.fn();

    render(
      <JobProvider pollIntervalMs={0}>
        <AddRepositoryModal isOpen={true} onClose={onClose} onSuccess={vi.fn()} />
      </JobProvider>
    );

    fireEvent.change(screen.getByPlaceholderText(/https:\/\/github\.com/i), {
      target: { value: "https://github.com/octocat/Hello-World" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Queue Background Job/i }));

    await waitFor(() =>
      expect(submitSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          source_type: "github",
          source_url: "https://github.com/octocat/Hello-World",
        })
      )
    );
    expect(onClose).toHaveBeenCalled();
  });

  it("queues async jobs across Analysis, Dependency, Architecture, Health, Search, Remediation, and CI/CD domains", async () => {
    vi.spyOn(jobService, "listJobs").mockResolvedValue({ items: [], total: 0, page: 1, page_size: 25 });

    // 1. AnalysisPage
    vi.spyOn(repositoryService, "listRepositories").mockResolvedValue({
      items: [sampleRepo],
      total: 1,
      page: 1,
      page_size: 50,
    });
    vi.spyOn(analysisService, "listRepositoryAnalyses").mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 20,
    });
    const staticSpy = vi.spyOn(jobService, "submitStaticAnalysis").mockResolvedValue(
      makeSubmission({ job_id: "job-static-1", job_type: "analysis.static" })
    );

    const { unmount: unmountAnalysis } = render(
      <JobProvider pollIntervalMs={0}>
        <AnalysisPage initialRepoId="repo-1" />
      </JobProvider>
    );
    fireEvent.click(await screen.findByRole("button", { name: /Queue Job/i }));
    await waitFor(() =>
      expect(staticSpy).toHaveBeenCalledWith("repo-1", { snapshot_id: "snap-1" })
    );
    expect(await screen.findByTestId("job-inline-tracker-job-static-1")).toBeInTheDocument();
    unmountAnalysis();

    // 2. DependencyView
    vi.spyOn(dependencyService, "listRepositoryDependencyRuns").mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 20,
    });
    vi.spyOn(dependencyService, "getAdvisoryStatus").mockResolvedValue({
      osv_enabled: true,
      offline_mode: false,
      local_cache_entries: 0,
      status_message: "ready",
    } as never);
    const depSpy = vi.spyOn(jobService, "submitDependencyScan").mockResolvedValue(
      makeSubmission({ job_id: "job-dep-1", job_type: "dependency.scan" })
    );

    const { unmount: unmountDep } = render(
      <JobProvider pollIntervalMs={0}>
        <DependencyView repository={sampleRepo} />
      </JobProvider>
    );
    fireEvent.click(await screen.findByRole("button", { name: /Queue Job/i }));
    await waitFor(() => expect(depSpy).toHaveBeenCalledWith("repo-1", { snapshot_id: "snap-1" }));
    expect(await screen.findByTestId("job-inline-tracker-job-dep-1")).toBeInTheDocument();
    unmountDep();

    // 3. ArchitectureView
    vi.spyOn(architectureService, "listArchitectureRuns").mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 20,
    });
    const archSpy = vi.spyOn(jobService, "submitArchitectureAnalysis").mockResolvedValue(
      makeSubmission({ job_id: "job-arch-1", job_type: "architecture.analyze" })
    );

    const { unmount: unmountArch } = render(
      <JobProvider pollIntervalMs={0}>
        <ArchitectureView repository={sampleRepo} />
      </JobProvider>
    );
    fireEvent.click(await screen.findByRole("button", { name: /Queue Job/i }));
    await waitFor(() => expect(archSpy).toHaveBeenCalledWith("repo-1", { snapshot_id: "snap-1" }));
    expect(await screen.findByTestId("job-inline-tracker-job-arch-1")).toBeInTheDocument();
    unmountArch();

    // 4. CodebaseHealthDashboard
    vi.spyOn(healthService, "getRepositoryHealth").mockResolvedValue({
      repository_id: "repo-1",
      snapshot_id: "snap-1",
      overall_score: 88,
      grade: "A",
      status: "healthy",
      scoring_version: "1.0",
      assessed_at: "2026-12-17T15:00:00Z",
      dimensions: {},
      missing_inputs: [],
      recommendations: [],
      contributing_runs: {},
      summary: { total_files: 10, total_loc: 450, critical_issues: 0, high_issues: 0 },
    } as never);
    vi.spyOn(healthService, "listHealthHistory").mockResolvedValue({ items: [], total: 0, page: 1, page_size: 10 });
    const healthSpy = vi.spyOn(jobService, "submitHealthAssessment").mockResolvedValue(
      makeSubmission({ job_id: "job-health-1", job_type: "health.assess" })
    );

    const { unmount: unmountHealth } = render(
      <JobProvider pollIntervalMs={0}>
        <CodebaseHealthDashboard repository={sampleRepo} />
      </JobProvider>
    );
    fireEvent.click(await screen.findByRole("button", { name: /Queue Job/i }));
    await waitFor(() => expect(healthSpy).toHaveBeenCalledWith("repo-1", "snap-1"));
    expect(await screen.findByTestId("job-inline-tracker-job-health-1")).toBeInTheDocument();
    unmountHealth();

    // 5. CodeSearchPage + active indexing warning
    vi.spyOn(repositoryService, "getRepository").mockResolvedValue(sampleRepo);
    vi.spyOn(searchService, "getIndexStatus").mockResolvedValue(null as never);
    vi.spyOn(searchService, "getCapabilities").mockResolvedValue({
      lexical_available: true,
      semantic_available: false,
      hybrid_available: true,
      embedding_provider: "none",
      embedding_model: "none",
      index_status: "unindexed",
      chunk_count: 0,
      llm_available: false,
      llm_provider: "none",
      warnings: [],
    });
    const idxSpy = vi.spyOn(jobService, "submitSearchIndex").mockResolvedValue(
      makeSubmission({ job_id: "job-idx-1", job_type: "search.index" })
    );

    const { unmount: unmountSearch } = render(
      <JobProvider pollIntervalMs={0}>
        <CodeSearchPage initialRepoId="repo-1" />
      </JobProvider>
    );
    fireEvent.click(await screen.findByRole("button", { name: /Queue Indexing/i }));
    await waitFor(() =>
      expect(idxSpy).toHaveBeenCalledWith("repo-1", "snap-1", { force_reindex: true })
    );
    expect(
      await screen.findByText(/Code indexing is currently in progress/i)
    ).toBeInTheDocument();
    unmountSearch();

    // 6. CiCdAuditPage
    vi.spyOn(cicdService, "listAudits").mockResolvedValue({ items: [], total: 0 });
    vi.spyOn(remediationService, "listProposals").mockResolvedValue({ items: [], total: 0 });
    const auditSpy = vi.spyOn(jobService, "submitCicdAudit").mockResolvedValue(
      makeSubmission({ job_id: "job-audit-1", job_type: "cicd.audit" })
    );

    const { unmount: unmountCicd } = render(
      <JobProvider pollIntervalMs={0}>
        <CiCdAuditPage initialRepoId="repo-1" />
      </JobProvider>
    );
    fireEvent.click(await screen.findByRole("button", { name: /Audit Dashboard/i }));
    fireEvent.click(await screen.findByRole("button", { name: /Queue Audit Job/i }));
    await waitFor(() =>
      expect(auditSpy).toHaveBeenCalledWith({ repository_id: "repo-1", snapshot_id: "snap-1" })
    );
    expect(await screen.findByTestId("job-inline-tracker-job-audit-1")).toBeInTheDocument();
    unmountCicd();

    // 7. FindingDetailModal remediation proposal queue + VALIDATION_FAILED check
    vi.spyOn(remediationService, "checkAvailability").mockResolvedValue({
      finding_id: "finding-1",
      is_supported: true,
      remediation_rule_id: "PY_BARE_EXCEPT",
      strategy_name: "Replace bare except",
      rationale: "Catch Exception explicitly",
      description: "Replaces bare except:",
      requires_human_review: true,
      suggested_action: "Review proposed diff before applying",
    });
    const remSpy = vi.spyOn(jobService, "submitRemediationProposal").mockResolvedValue(
      makeSubmission({ job_id: "job-rem-1", job_type: "remediation.propose" })
    );

    const finding: AnalysisFinding = {
      id: "finding-1",
      analysis_run_id: "run-1",
      repository_id: "repo-1",
      snapshot_id: "snap-1",
      rule_id: "PY_BARE_EXCEPT",
      rule_name: "Bare Except Clause",
      rule_version: "1.0.0",
      title: "Bare except detected",
      description: "Avoid catching all exceptions unconditionally with bare except:",
      category: "MAINTAINABILITY",
      severity: "MEDIUM",
      confidence: "HIGH",
      file_path: "app.py",
      start_line: 10,
      end_line: 12,
      evidence_summary: "except:",
      fingerprint: "fp-1234567890abcdef",
      metadata_json: {},
      created_at: "2026-12-17T15:00:00Z",
    };

    render(
      <JobProvider pollIntervalMs={0}>
        <FindingDetailModal finding={finding} onClose={vi.fn()} />
      </JobProvider>
    );

    fireEvent.click(await screen.findByRole("button", { name: /Queue Proposal Job/i }));
    await waitFor(() =>
      expect(remSpy).toHaveBeenCalledWith({
        repository_id: "repo-1",
        finding_id: "finding-1",
      })
    );
    expect(await screen.findByTestId("job-inline-tracker-job-rem-1")).toBeInTheDocument();
  });
});
