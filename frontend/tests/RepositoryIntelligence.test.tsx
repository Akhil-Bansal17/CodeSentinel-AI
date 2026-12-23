import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { Repository } from "../src/types/api";
import {
  IntelligenceRunDetail,
  IntelligenceRunSummary,
} from "../src/types/intelligence";
import { JobRecord, JobStatusSnapshot } from "../src/types/job";
import { intelligenceService } from "../src/services/intelligenceService";
import { jobService } from "../src/services/jobService";
import { repositoryService } from "../src/services/repositoryService";
import { JobProvider } from "../src/context/JobContext";
import { RepositoryIntelligenceView } from "../src/components/intelligence/RepositoryIntelligenceView";
import { RepositoryIntelligencePage } from "../src/pages/RepositoryIntelligencePage";

const sampleRepo: Repository = {
  id: "repo-intel-1",
  name: "sentinel-platform",
  source_type: "local",
  source_url: null,
  source_identifier: "/workspace/sentinel-platform",
  default_branch: "main",
  status: "completed",
  created_at: "2026-12-19T10:00:00Z",
  updated_at: "2026-12-19T10:05:00Z",
  latest_snapshot: {
    id: "snap-1",
    repository_id: "repo-intel-1",
    status: "completed",
    branch: "main",
    commit_sha: "abc1234",
    started_at: "2026-12-19T10:00:00Z",
    completed_at: "2026-12-19T10:05:00Z",
    file_count: 14,
    source_file_count: 12,
    ignored_file_count: 2,
    total_size_bytes: 14000,
    directory_count: 3,
    total_lines_of_code: 620,
    language_distribution: {
      python: {
        file_count: 12,
        lines_of_code: 620,
        size_bytes: 14000,
        percentage: 100,
      },
    },
    metrics_json: {
      summary: {
        total_files: 14,
        source_files: 12,
        ignored_files: 2,
        total_size_bytes: 14000,
        directory_count: 3,
        total_lines_of_code: 620,
      },
      language_distribution: {},
      category_distribution: {},
      largest_files: [],
      top_level_directories: [],
    },
  },
};

function makeDetail(overrides: Partial<IntelligenceRunDetail> = {}): IntelligenceRunDetail {
  const now = "2026-12-19T12:00:00Z";
  return {
    id: overrides.id || "intel-run-1",
    repository_id: "repo-intel-1",
    snapshot_id: "snap-1",
    status: overrides.status || "succeeded",
    progress_percent: overrides.progress_percent ?? 100,
    current_stage: overrides.current_stage || "succeeded",
    requested_capabilities: overrides.requested_capabilities || [
      "analysis.static",
      "dependency.scan",
      "architecture.analyze",
      "search.index",
      "health.assess",
    ],
    cancel_requested: overrides.cancel_requested ?? false,
    error_code: overrides.error_code ?? null,
    error_summary: overrides.error_summary ?? null,
    idempotency_key: null,
    initiated_by: null,
    started_at: now,
    completed_at: overrides.completed_at !== undefined ? overrides.completed_at : now,
    created_at: overrides.created_at || now,
    updated_at: overrides.updated_at || now,
    summary_json: {},
    steps: overrides.steps || [
      {
        id: "step-1",
        intelligence_run_id: overrides.id || "intel-run-1",
        capability: "analysis.static",
        stage_group: "core_intelligence",
        execution_order: 2,
        status: "succeeded",
        depends_on: [],
        wait_for_completion: [],
        job_id: "job-static",
        job_status: "succeeded",
        job_progress_percent: 100,
        job_current_stage: "completed",
        job_started_at: now,
        job_completed_at: now,
        job_error_code: null,
        job_error_summary: null,
        job_retry_count: 0,
        job_max_retries: 0,
        result_ref: { analysis_run_id: "ar-1" },
        created_at: now,
        updated_at: now,
      },
      {
        id: "step-2",
        intelligence_run_id: overrides.id || "intel-run-1",
        capability: "architecture.analyze",
        stage_group: "core_intelligence",
        execution_order: 4,
        status: "succeeded",
        depends_on: [],
        wait_for_completion: [],
        job_id: "job-arch",
        job_status: "succeeded",
        job_progress_percent: 100,
        job_current_stage: "completed",
        job_started_at: now,
        job_completed_at: now,
        job_error_code: null,
        job_error_summary: null,
        job_retry_count: 0,
        job_max_retries: 0,
        result_ref: { architecture_run_id: "arch-1" },
        created_at: now,
        updated_at: now,
      },
      {
        id: "step-3",
        intelligence_run_id: overrides.id || "intel-run-1",
        capability: "health.assess",
        stage_group: "final_intelligence",
        execution_order: 6,
        status: "succeeded",
        depends_on: [],
        wait_for_completion: ["analysis.static", "architecture.analyze"],
        job_id: "job-health",
        job_status: "succeeded",
        job_progress_percent: 100,
        job_current_stage: "completed",
        job_started_at: now,
        job_completed_at: now,
        job_error_code: null,
        job_error_summary: null,
        job_retry_count: 0,
        job_max_retries: 0,
        result_ref: { assessment_id: "hlth-1" },
        created_at: now,
        updated_at: now,
      },
    ],
    aggregated: overrides.aggregated || {
      references: {
        snapshot: {
          snapshot_id: "snap-1",
          status: "completed",
          branch: "main",
          commit_sha: "abc1234",
          file_count: 14,
          source_file_count: 12,
          total_lines_of_code: 620,
        },
        static_analysis: {
          analysis_run_id: "ar-1",
          snapshot_id: "snap-1",
          status: "completed",
          files_discovered: 12,
          files_analyzed: 12,
          files_skipped: 0,
          findings_count: 3,
          severity_distribution: { HIGH: 1, MEDIUM: 2 },
          category_distribution: { SECURITY: 1, MAINTAINABILITY: 2 },
        },
        dependency_analysis: {
          dependency_run_id: "dr-1",
          snapshot_id: "snap-1",
          status: "completed",
          manifest_files_count: 1,
          dependencies_discovered: 4,
          dependencies_resolved: 4,
          vulnerabilities_count: 1,
          vulnerabilities_by_severity: { HIGH: 1 },
        },
        architecture_analysis: {
          architecture_run_id: "arch-1",
          snapshot_id: "snap-1",
          status: "completed",
          modules_analyzed: 8,
          internal_edges_count: 10,
          external_deps_count: 2,
          cycles_count: 1,
          violations_count: 1,
          policy_configured: true,
        },
        search_index: {
          index_run_id: "idx-1",
          snapshot_id: "snap-1",
          status: "completed",
          chunk_count: 42,
          files_indexed: 12,
          files_skipped: 0,
          embedding_provider: "none",
        },
        health_assessment: {
          assessment_id: "hlth-1",
          snapshot_id: "snap-1",
          status: "completed",
          overall_score: 78.5,
          scoring_version: "1.0.0",
          contributing_runs: {},
          missing_inputs: [],
        },
      },
      totals: {
        static_findings: 3,
        dependencies_discovered: 4,
        dependency_vulnerabilities: 1,
        architecture_modules: 8,
        architecture_cycles: 1,
        architecture_violations: 1,
        indexed_chunks: 42,
        health_score: 78.5,
        health_status: "completed",
        cicd_overall_status: null,
      },
      step_counts: {
        total: 3,
        succeeded: 3,
        failed: 0,
        blocked: 0,
        cancelled: 0,
        running: 0,
        queued: 0,
        pending_dependency: 0,
      },
      evidence_links: {
        module_finding_links: [
          {
            file_path: "src/auth.py",
            in_architecture_graph: true,
            static_finding_count: 2,
            static_finding_ids: ["f-1", "f-2"],
            severity_breakdown: { HIGH: 1, MEDIUM: 1 },
            architecture_violation_count: 1,
            architecture_violation_ids: ["v-1"],
            cycle_ids: ["scc-1"],
            afferent_coupling: 2,
            efferent_coupling: 3,
            instability: 0.6,
          },
        ],
        dependency_module_links: [
          {
            vulnerability_id: "vuln-1",
            advisory_id: "GHSA-req-1",
            package_name: "requests",
            ecosystem: "pypi",
            severity: "HIGH",
            manifest_path: "requirements.txt",
            remediation_version: "2.31.0",
            importing_modules: ["src/auth.py"],
            importing_module_count: 1,
          },
        ],
      },
    },
  };
}

describe("Phase 4 Repository Intelligence UI", () => {
  beforeEach(() => {
    window.sessionStorage.clear();
    vi.restoreAllMocks();
    vi.spyOn(intelligenceService, "listRunCorrelations").mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 25,
      summary: {
        repository_id: "repo-intel-1",
        snapshot_id: "snap-1",
        active_groups: 0,
        obsolete_groups: 0,
        contextual_groups: 0,
        strong_groups: 0,
        groups_by_type: {},
        groups_by_confidence_tier: {},
      },
    });
    vi.spyOn(intelligenceService, "listRunRootCauses").mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 25,
      summary: {
        repository_id: "repo-intel-1",
        snapshot_id: "snap-1",
        active_candidates: 0,
        obsolete_candidates: 0,
        rejected_candidates: 0,
        candidates_by_type: {},
        candidates_by_confidence_tier: {},
        candidates_by_verification_status: {},
      },
    });
    vi.spyOn(intelligenceService, "listRunRisks").mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 25,
      summary: {
        repository_id: "repo-intel-1",
        snapshot_id: "snap-1",
        active_assessments: 0,
        obsolete_assessments: 0,
        by_risk_tier: {},
        by_verification_status: {},
        by_confidence_tier: {},
      },
    });
    vi.spyOn(intelligenceService, "listRunImpacts").mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 25,
      summary: {
        repository_id: "repo-intel-1",
        snapshot_id: "snap-1",
        active_analyses: 0,
        obsolete_analyses: 0,
        total_direct_entities: 0,
        total_indirect_entities: 0,
        by_classification: {},
      },
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("renders error and empty states cleanly, starts a full assessment, and navigates to deep evidence", async () => {
    vi.spyOn(jobService, "listJobs").mockResolvedValue({ items: [], total: 0, page: 1, page_size: 25 });
    const listSpy = vi
      .spyOn(intelligenceService, "listIntelligenceRuns")
      .mockRejectedValueOnce(new Error("Backend timeout"))
      .mockResolvedValueOnce({ items: [], total: 0, page: 1, page_size: 20 });

    const createdDetail = makeDetail({ id: "intel-new-1" });
    const startSpy = vi
      .spyOn(intelligenceService, "startIntelligenceRun")
      .mockResolvedValue(createdDetail);
    const navSpy = vi.fn();

    render(
      <JobProvider pollIntervalMs={0}>
        <RepositoryIntelligenceView
          repository={sampleRepo}
          onNavigateDestination={navSpy}
        />
      </JobProvider>
    );

    expect(await screen.findByText(/Unable to Load Repository Intelligence/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Retry/i }));

    expect(await screen.findByText(/No intelligence assessments yet/i)).toBeInTheDocument();
    expect(listSpy).toHaveBeenCalledTimes(2);

    fireEvent.click(screen.getAllByRole("button", { name: /Run Full Assessment/i })[0]);
    await waitFor(() =>
      expect(startSpy).toHaveBeenCalledWith("repo-intel-1", {
        capabilities: undefined,
        reingest: false,
      })
    );

    const authMatches = await screen.findAllByText(/src\/auth\.py/);
    expect(authMatches.length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/GHSA-req-1/)).toBeInTheDocument();
    expect(screen.getByText("78.5")).toBeInTheDocument();

    const inspectButtons = screen.getAllByRole("button", { name: /Inspect/i });
    fireEvent.click(inspectButtons[0]);
    expect(navSpy).toHaveBeenCalledWith({
      tab: "repositories",
      detailSubTab: "analysis",
      repositoryId: "repo-intel-1",
    });
  });

  it("handles partial failures, selective retry, and run history switching without losing succeeded stages", async () => {
    vi.spyOn(jobService, "listJobs").mockResolvedValue({ items: [], total: 0, page: 1, page_size: 25 });
    const partialRun = makeDetail({
      id: "intel-partial-1",
      status: "partially_succeeded",
      progress_percent: 66.7,
      current_stage: "partially_succeeded",
      error_summary: "Completed with partial failures in: architecture.analyze.",
      steps: [
        {
          ...makeDetail().steps[0],
          status: "succeeded",
        },
        {
          ...makeDetail().steps[1],
          status: "failed",
          job_status: "failed",
          job_error_summary: "Graph builder timed out",
        },
        {
          ...makeDetail().steps[2],
          status: "succeeded",
        },
      ],
      aggregated: {
        ...makeDetail().aggregated,
        step_counts: {
          total: 3,
          succeeded: 2,
          failed: 1,
          blocked: 0,
          cancelled: 0,
          running: 0,
          queued: 0,
          pending_dependency: 0,
        },
      },
    });
    const olderRun = makeDetail({
      id: "intel-older-0",
      status: "succeeded",
      progress_percent: 100,
      created_at: "2026-12-18T10:00:00Z",
    });

    vi.spyOn(intelligenceService, "listIntelligenceRuns").mockResolvedValue({
      items: [partialRun as IntelligenceRunSummary, olderRun as IntelligenceRunSummary],
      total: 2,
      page: 1,
      page_size: 20,
    });
    const getSpy = vi
      .spyOn(intelligenceService, "getIntelligenceRun")
      .mockImplementation(async (id) => (id === "intel-older-0" ? olderRun : partialRun));

    const retrySpy = vi
      .spyOn(intelligenceService, "retryIntelligenceRun")
      .mockResolvedValue({
        ...partialRun,
        status: "running",
        error_summary: null,
      });

    render(
      <JobProvider pollIntervalMs={0}>
        <RepositoryIntelligenceView repository={sampleRepo} />
      </JobProvider>
    );

    expect(await screen.findByText(/Partial Assessment Complete:/i)).toBeInTheDocument();
    expect(screen.getByText(/Graph builder timed out/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Retry Failed Stages/i }));
    await waitFor(() => expect(retrySpy).toHaveBeenCalledWith("intel-partial-1"));

    // Click historical run row to inspect prior run
    fireEvent.click(screen.getByText(/#intel-ol/i));
    await waitFor(() => expect(getSpy).toHaveBeenCalledWith("intel-older-0"));
  });

  it("synchronizes active run updates through global JobContext polling, supports cancellation, and survives remounts", async () => {
    vi.useFakeTimers();

    const runningDetail = makeDetail({
      id: "intel-live-1",
      status: "running",
      progress_percent: 33,
      current_stage: "core_intelligence",
      completed_at: null,
      steps: [
        {
          ...makeDetail().steps[0],
          status: "running",
          job_id: "job-live-static",
          job_status: "running",
          job_progress_percent: 45,
          job_current_stage: "parsing_ast",
        },
      ],
    });
    const finishedDetail = makeDetail({
      id: "intel-live-1",
      status: "succeeded",
      progress_percent: 100,
    });

    const activeChildJob: JobRecord = {
      id: "job-live-static",
      job_type: "analysis.static",
      status: "running",
      repository_id: "repo-intel-1",
      payload_json: {},
      result_json: null,
      progress_percent: 45,
      current_stage: "parsing_ast",
      started_at: "2026-12-19T12:00:00Z",
      completed_at: null,
      heartbeat_at: null,
      worker_id: "w-1",
      error_summary: null,
      error_code: null,
      retry_count: 0,
      max_retries: 0,
      is_idempotent: true,
      cancel_requested: false,
      idempotency_key: null,
      created_at: "2026-12-19T12:00:00Z",
      updated_at: "2026-12-19T12:00:00Z",
    };

    vi.spyOn(repositoryService, "listRepositories").mockResolvedValue({
      items: [sampleRepo],
      total: 1,
      page: 1,
      page_size: 50,
    });
    vi.spyOn(jobService, "listJobs").mockResolvedValue({ items: [], total: 0, page: 1, page_size: 25 });
    vi.spyOn(jobService, "getJob").mockImplementation(async () => activeChildJob);
    vi.spyOn(jobService, "getJobStatus").mockResolvedValue({
      id: "job-live-static",
      job_type: "analysis.static",
      status: "succeeded",
      repository_id: "repo-intel-1",
      progress_percent: 100,
      current_stage: "completed",
      cancel_requested: false,
      retry_count: 0,
      max_retries: 0,
      error_summary: null,
      error_code: null,
      started_at: "2026-12-19T12:00:00Z",
      completed_at: "2026-12-19T12:00:05Z",
      updated_at: "2026-12-19T12:00:05Z",
    } as JobStatusSnapshot);

    vi.spyOn(intelligenceService, "listIntelligenceRuns").mockResolvedValue({
      items: [runningDetail as IntelligenceRunSummary],
      total: 1,
      page: 1,
      page_size: 20,
    });
    let detailCall = 0;
    vi.spyOn(intelligenceService, "getIntelligenceRun").mockImplementation(async () => {
      detailCall += 1;
      return detailCall === 1 ? runningDetail : finishedDetail;
    });

    const cancelSpy = vi
      .spyOn(intelligenceService, "cancelIntelligenceRun")
      .mockResolvedValue({
        ...runningDetail,
        status: "cancelling",
        cancel_requested: true,
      });

    const { unmount } = render(
      <JobProvider pollIntervalMs={500}>
        <RepositoryIntelligencePage initialRepoId="repo-intel-1" />
      </JobProvider>
    );

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(screen.getAllByText(/33%/i).length).toBeGreaterThanOrEqual(1);
    fireEvent.click(screen.getByRole("button", { name: /Cancel Assessment/i }));
    await act(async () => {
      await Promise.resolve();
    });
    expect(cancelSpy).toHaveBeenCalled();

    // Global JobContext poll advances and triggers refresh to terminal succeeded state
    await act(async () => {
      vi.advanceTimersByTime(550);
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(screen.getAllByText(/100%/i).length).toBeGreaterThanOrEqual(1);

    // Unmount and remount simulates navigation away & back using backend truth
    unmount();
    render(
      <JobProvider pollIntervalMs={0}>
        <RepositoryIntelligencePage initialRepoId="repo-intel-1" />
      </JobProvider>
    );

    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getAllByText(/100%/i).length).toBeGreaterThanOrEqual(1);
  });

  it("displays verified vs contextual correlation groups, filters by type/engine, and inspects factor breakdown", async () => {
    vi.spyOn(jobService, "listJobs").mockResolvedValue({ items: [], total: 0, page: 1, page_size: 25 });
    const detail = makeDetail({ id: "intel-corr-1" });
    vi.spyOn(intelligenceService, "listIntelligenceRuns").mockResolvedValue({
      items: [detail],
      total: 1,
      page: 1,
      page_size: 20,
    });
    vi.spyOn(intelligenceService, "getIntelligenceRun").mockResolvedValue(detail);

    const corrSpy = vi.spyOn(intelligenceService, "listRunCorrelations").mockResolvedValue({
      items: [
        {
          id: "cg-1",
          repository_id: "repo-intel-1",
          snapshot_id: "snap-1",
          intelligence_run_id: "intel-corr-1",
          correlation_key: "a".repeat(64),
          correlation_type: "dependency_to_source",
          title: "Dependency Exposure: pypi:urllib3@1.26.4",
          status: "active",
          is_contextual: false,
          confidence: 0.89,
          confidence_tier: "high",
          confidence_method: "deterministic_weighted_factors_v1",
          confidence_factors: {
            entity_identity_strength: 0.25,
            relationship_verification: 0.24,
            provenance_reliability: 0.15,
          },
          explanation: "Verified vulnerability for pypi:urllib3@1.26.4 correlates with 1 importing module.",
          limitations: "Establishes import exposure; static reachability of vulnerable API is not proven.",
          rule_id: "CORR-RULE-B",
          rule_version: "1.0.0",
          source_engines: ["dependency_analysis", "static_analysis"],
          evidence_count: 2,
          entity_count: 2,
          metadata: {},
          last_evaluated_at: "2026-12-21T12:00:00Z",
          created_at: "2026-12-21T12:00:00Z",
          updated_at: "2026-12-21T12:00:00Z",
          memberships: [
            {
              id: "cm-1",
              correlation_group_id: "cg-1",
              evidence_id: "ev-1",
              entity_id: "ent-1",
              relationship_role: "importing_module",
              relationship_explanation: "src/auth.py imports urllib3 at line 3.",
              provenance_reference: { source_engine: "static_analysis" },
              status: "active",
              evidence_title: "Use of eval()",
              evidence_category: "static_finding",
              source_engine: "static_analysis",
              severity: "high",
              original_severity: "HIGH",
              location: { file_path: "src/auth.py", start_line: 12 },
              entity_type: "module",
              entity_display_name: "src/auth.py",
              entity_canonical_key: "module:src/auth.py",
              entity_normalized_path: "src/auth.py",
            },
          ],
        },
        {
          id: "cg-2",
          repository_id: "repo-intel-1",
          snapshot_id: "snap-1",
          intelligence_run_id: "intel-corr-1",
          correlation_key: "b".repeat(64),
          correlation_type: "contextual_file_association",
          title: "Contextual Co-Location: src/helpers.py",
          status: "active",
          is_contextual: true,
          confidence: 0.39,
          confidence_tier: "low",
          confidence_method: "deterministic_weighted_factors_v1",
          confidence_factors: { entity_identity_strength: 0.08 },
          explanation: "Contextual association only: findings co-occur in src/helpers.py.",
          limitations: "Weak contextual co-location only: does not establish a shared root cause.",
          rule_id: "CORR-RULE-E",
          rule_version: "1.0.0",
          source_engines: ["static_analysis"],
          evidence_count: 2,
          entity_count: 1,
          metadata: {},
          last_evaluated_at: "2026-12-21T12:00:00Z",
          created_at: "2026-12-21T12:00:00Z",
          updated_at: "2026-12-21T12:00:00Z",
          memberships: [],
        },
      ],
      total: 2,
      page: 1,
      page_size: 25,
      summary: {
        repository_id: "repo-intel-1",
        snapshot_id: "snap-1",
        active_groups: 2,
        obsolete_groups: 0,
        contextual_groups: 1,
        strong_groups: 1,
        groups_by_type: { dependency_to_source: 1, contextual_file_association: 1 },
        groups_by_confidence_tier: { high: 1, low: 1 },
      },
    });

    const navSpy = vi.fn();
    render(
      <JobProvider pollIntervalMs={0}>
        <RepositoryIntelligenceView repository={sampleRepo} onNavigateDestination={navSpy} />
      </JobProvider>
    );

    expect(await screen.findByText(/Cross-Engine Correlations/i)).toBeInTheDocument();
    const matchedDeps = await screen.findAllByText(/Dependency Exposure: pypi:urllib3@1.26.4/i);
    expect(matchedDeps.length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/Contextual • 39%/i)).toBeInTheDocument();
    expect(screen.getByText(/HIGH • 89%/i)).toBeInTheDocument();
    expect(screen.getByText(/Static reachability of vulnerable API is not proven/i)).toBeInTheDocument();
    expect(screen.getByText(/Verified Links: 1/i)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Filter by correlation type/i), {
      target: { value: "dependency_to_source" },
    });
    await waitFor(() =>
      expect(corrSpy).toHaveBeenCalledWith("intel-corr-1", expect.objectContaining({ correlationType: "dependency_to_source" }))
    );
  });

  it("renders Phase 5.3 Root Cause Analysis candidates, reasoning chains, contradictions, alternatives, graph layers, and filters", async () => {
    vi.spyOn(jobService, "listJobs").mockResolvedValue({ items: [], total: 0, page: 1, page_size: 25 });
    const detail = makeDetail({ id: "intel-rca-1" });
    vi.spyOn(intelligenceService, "listIntelligenceRuns").mockResolvedValue({
      items: [detail as IntelligenceRunSummary],
      total: 1,
      page: 1,
      page_size: 20,
    });
    vi.spyOn(intelligenceService, "getIntelligenceRun").mockResolvedValue(detail);
    const rcaSpy = vi.spyOn(intelligenceService, "listRunRootCauses").mockResolvedValue({
      items: [
        {
          id: "rca-1",
          repository_id: "repo-intel-1",
          snapshot_id: "snap-1",
          intelligence_run_id: "intel-rca-1",
          correlation_group_id: "cg-1",
          correlation_group_ids: ["cg-1"],
          candidate_key: "r".repeat(64),
          candidate_type: "dependency_origin",
          title: "Vulnerable dependency candidate: pypi:urllib3@1.26.4",
          description: "Investigated vulnerable dependency imported by internal modules.",
          status: "under_investigation",
          verification_status: "contradicted",
          confidence_score: 0.61,
          confidence_tier: "moderate",
          confidence_method: "rca_evidence_weighted_v1",
          confidence_factors: { independent_support: 0.48, contradiction_penalty: -0.18 },
          reasoning_summary: "urllib3 vulnerability is imported by src/auth.py while contradicting health signals exist.",
          evidence_chain: [
            {
              step_order: 1,
              step_kind: "observed",
              statement: "Observed advisory GHSA-req-1 on urllib3.",
              evidence_ids: ["ev-vuln-1"],
              entity_ids: ["ent-dep-1"],
              rule_id: "RCA-RULE-A",
            },
            {
              step_order: 2,
              step_kind: "verified_structure",
              statement: "Architecture graph confirms import edge from src/auth.py.",
              evidence_ids: [],
              entity_ids: ["ent-mod-1"],
              rule_id: "RCA-RULE-A",
            },
            {
              step_order: 3,
              step_kind: "inferred_hypothesis",
              statement: "Hypothesized exposure propagates through src/auth.py.",
              evidence_ids: ["ev-vuln-1"],
              entity_ids: ["ent-dep-1"],
              rule_id: "RCA-RULE-A",
            },
          ],
          alternative_hypotheses: [
            {
              hypothesis_id: "alt-1",
              title: "Vulnerable dependency code path may not be reachable at runtime",
              description: "Module imports package, but vulnerable symbols may remain unused.",
              supporting_evidence_ids: ["ev-vuln-1"],
              contradicting_evidence_ids: [],
              relative_support: "plausible",
              distinguishing_evidence_needed: "Call-graph reachability proof.",
            },
          ],
          causal_graph: {
            nodes: [
              { node_id: "entity:ent-mod-1", node_type: "entity", label: "src/auth.py", metadata: {} },
              { node_id: "entity:ent-dep-1", node_type: "entity", label: "urllib3", metadata: {} },
              { node_id: "hypothesis:rca-1", node_type: "hypothesis", label: "Dependency Origin Hypothesis", metadata: {} },
            ],
            verified_relationships: [
              {
                source_node_id: "entity:ent-mod-1",
                target_node_id: "entity:ent-dep-1",
                relationship_class: "verified_relationship",
                relationship_type: "imports",
                description: "Verified AST import edge",
                supporting_evidence_ids: [],
                contradicting_evidence_ids: [],
                rule_id: null,
                confidence_assessment: null,
                verification_status: null,
              },
            ],
            evidence_associations: [],
            hypothesized_causal_relationships: [
              {
                source_node_id: "hypothesis:rca-1",
                target_node_id: "entity:ent-mod-1",
                relationship_class: "hypothesized_causal",
                relationship_type: "hypothesized_exposure",
                description: "Hypothesized exposure edge",
                supporting_evidence_ids: ["ev-vuln-1"],
                contradicting_evidence_ids: [],
                rule_id: "RCA-RULE-A",
                confidence_assessment: 0.61,
                verification_status: "contradicted",
              },
            ],
            traversal_depth_limit: 3,
            truncated: false,
          },
          missing_evidence: ["Static call-graph reachability trace is not computed."],
          limitations: "Static analysis and manifest metadata do not prove runtime exploitability.",
          rule_id: "RCA-RULE-A",
          rule_version: "1.0.0",
          supporting_evidence_count: 1,
          contradicting_evidence_count: 1,
          metadata: {},
          last_evaluated_at: "2026-12-22T12:00:00Z",
          created_at: "2026-12-22T12:00:00Z",
          updated_at: "2026-12-22T12:00:00Z",
          evidence_items: [
            {
              id: "rce-1",
              root_cause_candidate_id: "rca-1",
              evidence_id: "ev-vuln-1",
              entity_id: "ent-dep-1",
              evidence_role: "primary_support",
              support_strength: 0.9,
              is_independent: true,
              explanation: "Dependency vulnerability GHSA-req-1 affects urllib3.",
              provenance_reference: {},
              status: "active",
              evidence_title: "CVE in urllib3",
              evidence_category: "dependency_vulnerability",
              source_engine: "dependency_analysis",
              severity: "high",
              original_severity: "HIGH",
              location: null,
              entity_type: "dependency",
              entity_display_name: "urllib3",
              entity_canonical_key: "dependency:pypi:urllib3@1.26.4",
            },
            {
              id: "rce-2",
              root_cause_candidate_id: "rca-1",
              evidence_id: "ev-contra-1",
              entity_id: null,
              evidence_role: "contradicting",
              support_strength: 0.85,
              is_independent: true,
              explanation: "Security dimension health score reported >= 95.",
              provenance_reference: {},
              status: "active",
              evidence_title: "High security health dimension",
              evidence_category: "health_score",
              source_engine: "codebase_health",
              severity: "info",
              original_severity: "INFO",
              location: null,
              entity_type: null,
              entity_display_name: null,
              entity_canonical_key: null,
            },
          ],
        },
      ],
      total: 1,
      page: 1,
      page_size: 25,
      summary: {
        repository_id: "repo-intel-1",
        snapshot_id: "snap-1",
        active_candidates: 1,
        obsolete_candidates: 0,
        rejected_candidates: 0,
        candidates_by_type: { dependency_origin: 1 },
        candidates_by_confidence_tier: { moderate: 1 },
        candidates_by_verification_status: { contradicted: 1 },
      },
    });

    render(
      <JobProvider pollIntervalMs={0}>
        <RepositoryIntelligenceView repository={sampleRepo} />
      </JobProvider>
    );

    expect(await screen.findByText(/Root Cause Analysis Candidates/i)).toBeInTheDocument();
    const titles = await screen.findAllByText(/Vulnerable dependency candidate: pypi:urllib3@1\.26\.4/i);
    expect(titles.length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/Inspectable Reasoning Chain/i)).toBeInTheDocument();
    expect(screen.getByText(/Contradicting Evidence \(1\)/i)).toBeInTheDocument();
    expect(screen.getByText(/Competing Alternative Hypotheses/i)).toBeInTheDocument();
    expect(screen.getByText(/Verified Structural Relationships \(1\)/i)).toBeInTheDocument();
    expect(screen.getByText(/Hypothesized Causal Edges — Unconfirmed \(1\)/i)).toBeInTheDocument();
    expect(screen.getByText(/Static call-graph reachability trace is not computed\./i)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Filter by root cause type/i), {
      target: { value: "dependency_origin" },
    });
    await waitFor(() =>
      expect(rcaSpy).toHaveBeenCalledWith(
        "intel-rca-1",
        expect.objectContaining({ candidateType: "dependency_origin" })
      )
    );
  });

  it("renders Phase 5.4 Risk Prioritization queue, factor breakdown, and Impact & Blast Radius paths with filters", async () => {
    vi.spyOn(jobService, "listJobs").mockResolvedValue({ items: [], total: 0, page: 1, page_size: 25 });
    const detail = makeDetail({ id: "intel-ir-1" });
    vi.spyOn(intelligenceService, "listIntelligenceRuns").mockResolvedValue({
      items: [detail as IntelligenceRunSummary],
      total: 1,
      page: 1,
      page_size: 20,
    });
    vi.spyOn(intelligenceService, "getIntelligenceRun").mockResolvedValue(detail);

    const riskSpy = vi.spyOn(intelligenceService, "listRunRisks").mockResolvedValue({
      items: [
        {
          id: "risk-1",
          repository_id: "repo-intel-1",
          snapshot_id: "snap-1",
          root_cause_candidate_id: "rca-1",
          impact_analysis_id: "imp-1",
          intelligence_run_id: "intel-ir-1",
          risk_key: "r".repeat(64),
          title: "Risk Profile: Critical urllib3 dependency",
          status: "active",
          risk_tier: "critical",
          risk_magnitude_score: 0.84,
          risk_confidence_score: 0.78,
          confidence_tier: "high",
          priority_rank: 1,
          priority_score: 545.2,
          candidate_type: "dependency_origin",
          verification_status: "evidence_supported",
          source_max_severity: "critical",
          competing_hypotheses_count: 1,
          contributing_factors: [
            {
              factor_id: "source_severity",
              label: "Maximum Source Severity",
              raw_value: "critical",
              normalized_value: 1.0,
              weight: 0.3,
              contribution: 0.3,
              source: "intelligence_evidence",
              is_known: true,
              explanation: "Highest severity across deduplicated supporting evidence is critical.",
            },
            {
              factor_id: "security_exposure_signal",
              label: "Advisory / Security Signal (Bounded)",
              raw_value: "unknown",
              normalized_value: null,
              weight: 0.1,
              contribution: 0.0,
              source: "sca_or_static_security",
              is_known: false,
              explanation: "Runtime exploitability telemetry is unknown.",
            },
          ],
          supporting_evidence_ids: ["ev-1"],
          contradicting_evidence_ids: [],
          missing_information: ["Runtime reachability call-graph is not proven."],
          impact_summary: {
            id: "imp-1",
            primary_classification: "direct",
            direct_entity_count: 2,
            indirect_entity_count: 3,
            contextual_entity_count: 0,
            affected_modules_count: 2,
            affected_dependencies_count: 1,
            max_propagation_depth: 2,
          },
          explanation: "Classified as CRITICAL risk (magnitude=0.84, confidence=0.78 [high]) under risk_policy_v1.0.0.",
          limitations: "Not a prediction of runtime production incidents.",
          methodology_version: "risk_policy_v1.0.0",
          metadata: {},
          last_evaluated_at: "2026-12-23T10:00:00Z",
          created_at: "2026-12-23T10:00:00Z",
          updated_at: "2026-12-23T10:00:00Z",
        },
      ],
      total: 1,
      page: 1,
      page_size: 25,
      summary: {
        repository_id: "repo-intel-1",
        snapshot_id: "snap-1",
        active_assessments: 1,
        obsolete_assessments: 0,
        by_risk_tier: { critical: 1 },
        by_verification_status: { evidence_supported: 1 },
        by_confidence_tier: { high: 1 },
      },
    });

    const impSpy = vi.spyOn(intelligenceService, "listRunImpacts").mockResolvedValue({
      items: [
        {
          id: "imp-1",
          repository_id: "repo-intel-1",
          snapshot_id: "snap-1",
          root_cause_candidate_id: "rca-1",
          intelligence_run_id: "intel-ir-1",
          impact_key: "i".repeat(64),
          title: "Impact Surface: Critical urllib3 dependency",
          summary: "Evaluated 3 entity nodes up to depth 2.",
          status: "active",
          primary_classification: "direct",
          direct_entity_count: 2,
          indirect_entity_count: 1,
          contextual_entity_count: 0,
          unknown_entity_count: 0,
          affected_files_count: 0,
          affected_symbols_count: 0,
          affected_modules_count: 2,
          affected_packages_count: 0,
          affected_dependencies_count: 1,
          max_propagation_depth: 2,
          evidence_coverage_ratio: 1.0,
          path_reliability_score: 0.85,
          blast_radius_summary: {
            verified_direct_components: 2,
            indirectly_reachable_components: 1,
            contextual_associations: 0,
            unverified_potential_reach: 0,
            affected_files: [],
            affected_modules: ["src/auth.py", "src/api.py"],
            affected_symbols: [],
            affected_packages: [],
            affected_dependencies: ["urllib3"],
            derivation_explanation: "Bounded traversal up to depth 2.",
            reachability_disclaimer: "Reachability does not prove that downstream entities contain active defects.",
          },
          impact_paths: [
            {
              path_id: "p-1",
              target_entity_id: "ent-api",
              target_label: "src/api.py",
              target_entity_type: "module",
              impact_classification: "indirect",
              relationship_classification: "verified_relationship",
              propagation_depth: 2,
              path_reliability: 0.7,
              steps: [
                {
                  step_order: 1,
                  source_entity_id: "ent-dep",
                  source_label: "urllib3",
                  target_entity_id: "ent-auth",
                  target_label: "src/auth.py",
                  relationship_type: "dependency_imported_by",
                  relationship_classification: "verified_relationship",
                  supporting_evidence_ids: ["ev-1"],
                  explanation: "Verified import.",
                },
              ],
              supporting_evidence_ids: ["ev-1"],
            },
          ],
          nodes: [
            {
              id: "node-1",
              impact_analysis_id: "imp-1",
              entity_id: "ent-api",
              entity_type: "module",
              entity_display_name: "src/api.py",
              entity_canonical_key: "module:src/api.py",
              normalized_path: "src/api.py",
              impact_classification: "indirect",
              relationship_classification: "verified_relationship",
              propagation_depth: 2,
              is_verified_reach: true,
              path_reliability: 0.7,
              explanation: "Indirectly reachable via verified import.",
              supporting_evidence_ids: ["ev-1"],
              propagation_path: ["urllib3", "src/auth.py", "src/api.py"],
              status: "active",
            },
          ],
          limitations: "Static traversal only.",
          methodology_version: "impact_propagation_v1.0.0",
          metadata: {},
          last_evaluated_at: "2026-12-23T10:00:00Z",
          created_at: "2026-12-23T10:00:00Z",
          updated_at: "2026-12-23T10:00:00Z",
        },
      ],
      total: 1,
      page: 1,
      page_size: 25,
      summary: {
        repository_id: "repo-intel-1",
        snapshot_id: "snap-1",
        active_analyses: 1,
        obsolete_analyses: 0,
        total_direct_entities: 2,
        total_indirect_entities: 1,
        by_classification: { direct: 1 },
      },
    });

    render(
      <JobProvider pollIntervalMs={0}>
        <RepositoryIntelligenceView repository={sampleRepo} />
      </JobProvider>
    );

    expect(await screen.findByText(/Impact Analysis & Risk Prioritization/i)).toBeInTheDocument();
    const riskTitles = await screen.findAllByText(/Risk Profile: Critical urllib3 dependency/i);
    expect(riskTitles.length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/Contributing Factors & Evidence Transparency/i)).toBeInTheDocument();
    expect(screen.getByText(/Runtime reachability call-graph is not proven\./i)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Filter by risk tier/i), {
      target: { value: "critical" },
    });
    await waitFor(() =>
      expect(riskSpy).toHaveBeenCalledWith(
        "intel-ir-1",
        expect.objectContaining({ riskTier: "critical" })
      )
    );

    // Switch to Impact & Blast Radius tab
    fireEvent.click(screen.getByRole("button", { name: /Impact & Blast Radius/i }));
    expect(await screen.findByText(/Reachability does not prove that downstream entities contain active defects\./i)).toBeInTheDocument();
    expect(screen.getByText(/Propagation Paths \(1\)/i)).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Filter by impact classification/i), {
      target: { value: "direct" },
    });
    await waitFor(() =>
      expect(impSpy).toHaveBeenCalledWith(
        "intel-ir-1",
        expect.objectContaining({ impactClassification: "direct" })
      )
    );
  });
});
