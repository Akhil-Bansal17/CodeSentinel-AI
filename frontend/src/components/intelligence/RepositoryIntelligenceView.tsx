import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Ban,
  CheckCircle2,
  Clock,
  Cpu,
  Database,
  ExternalLink,
  GitBranch,
  Layers,
  Link2,
  Network,
  Package,
  Play,
  RefreshCw,
  RotateCcw,
  Settings2,
  ShieldAlert,
  XCircle,
} from "lucide-react";
import { Repository } from "../../types/api";
import { NavigationTab } from "../../types/navigation";
import {
  formatStageGroupLabel,
  IntelligenceRunDetail,
  IntelligenceRunStatus,
  IntelligenceRunSummary,
  IntelligenceStep,
  IntelligenceStepStatus,
  isActiveIntelligenceStatus,
  isRetryableIntelligenceStatus,
  resolveStepResultNavigation,
} from "../../types/intelligence";
import { formatJobTypeLabel } from "../../types/job";
import { intelligenceService } from "../../services/intelligenceService";
import { useOptionalJobContext } from "../../hooks/useJobContext";
import { Button } from "../common/Button";
import { Card } from "../common/Card";
import { LoadingSpinner } from "../common/LoadingSpinner";
import { EmptyState } from "../common/EmptyState";
import { ErrorState } from "../common/ErrorState";
import { CorrelationPanel } from "./CorrelationPanel";
import { RootCausePanel } from "./RootCausePanel";
import { ImpactRiskPanel } from "./ImpactRiskPanel";
import { cn, formatDate } from "../../lib/utils";
import { RepositoryDetailTab } from "../repository/RepositoryDetailView";

export interface RepositoryIntelligenceViewProps {
  repository: Repository;
  onNavigateDestination?: (dest: {
    tab?: NavigationTab;
    detailSubTab?: RepositoryDetailTab;
    repositoryId?: string;
  }) => void;
}

const CAPABILITY_OPTIONS: { id: string; label: string; description: string }[] = [
  { id: "analysis.static", label: "Static & Security Analysis", description: "AST complexity & deterministic rules" },
  { id: "dependency.scan", label: "Dependency & SCA Scan", description: "Manifest parsing & advisory matching" },
  { id: "architecture.analyze", label: "Architecture & Coupling", description: "Module graph, cycles & policy rules" },
  { id: "search.index", label: "Code Search Indexing", description: "AST code chunks & search vectors" },
  { id: "health.assess", label: "Codebase Health Score", description: "Weighted multi-pillar health synthesis" },
  { id: "cicd.audit", label: "CI/CD 6-Pillar Audit", description: "Optional governance & SARIF audit" },
];

function getRunStatusStyle(status: IntelligenceRunStatus | string) {
  switch (status) {
    case "succeeded":
      return "bg-emerald-500/10 text-emerald-300 border-emerald-500/30";
    case "partially_succeeded":
      return "bg-amber-500/10 text-amber-300 border-amber-500/30";
    case "failed":
      return "bg-rose-500/10 text-rose-300 border-rose-500/30";
    case "cancelled":
      return "bg-zinc-500/10 text-zinc-400 border-zinc-500/30";
    case "cancelling":
      return "bg-amber-500/10 text-amber-300 border-amber-500/30";
    case "running":
      return "bg-accent-subtle text-accent border-accent-border";
    default:
      return "bg-surface-elevated text-text-secondary border-border-default";
  }
}

function getStepStatusStyle(status: IntelligenceStepStatus | string) {
  switch (status) {
    case "succeeded":
      return "bg-emerald-500/10 text-emerald-300 border-emerald-500/30";
    case "failed":
      return "bg-rose-500/10 text-rose-300 border-rose-500/30";
    case "blocked_by_upstream":
      return "bg-amber-500/10 text-amber-300 border-amber-500/30";
    case "cancelled":
      return "bg-zinc-500/10 text-zinc-400 border-zinc-500/30";
    case "running":
      return "bg-accent-subtle text-accent border-accent-border";
    case "queued":
      return "bg-sky-500/10 text-sky-300 border-sky-500/30";
    default:
      return "bg-surface-elevated text-text-muted border-border-default";
  }
}

function formatRunStatusLabel(status: string): string {
  return status.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

function getCapabilityIcon(capability: string) {
  switch (capability) {
    case "repository.ingest":
      return <GitBranch className="w-3.5 h-3.5 text-accent" />;
    case "analysis.static":
      return <ShieldAlert className="w-3.5 h-3.5 text-accent" />;
    case "dependency.scan":
      return <Package className="w-3.5 h-3.5 text-amber-400" />;
    case "architecture.analyze":
      return <Network className="w-3.5 h-3.5 text-purple-400" />;
    case "search.index":
      return <Database className="w-3.5 h-3.5 text-sky-400" />;
    case "health.assess":
      return <Activity className="w-3.5 h-3.5 text-emerald-400" />;
    default:
      return <Layers className="w-3.5 h-3.5 text-accent" />;
  }
}

function formatDurationSeconds(start?: string | null, end?: string | null): string {
  if (!start || !end) return "—";
  const ms = new Date(end).getTime() - new Date(start).getTime();
  if (Number.isNaN(ms) || ms < 0) return "—";
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

export const RepositoryIntelligenceView: React.FC<RepositoryIntelligenceViewProps> = ({
  repository,
  onNavigateDestination,
}) => {
  const jobContext = useOptionalJobContext();
  const registerJobIds = jobContext?.registerJobIds;

  const [runs, setRuns] = useState<IntelligenceRunSummary[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [selectedDetail, setSelectedDetail] = useState<IntelligenceRunDetail | null>(null);

  const [loading, setLoading] = useState<boolean>(true);
  const [detailLoading, setDetailLoading] = useState<boolean>(false);
  const [actionLoading, setActionLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const [showCustomCapabilities, setShowCustomCapabilities] = useState<boolean>(false);
  const [selectedCapabilities, setSelectedCapabilities] = useState<string[]>([
    "analysis.static",
    "dependency.scan",
    "architecture.analyze",
    "search.index",
    "health.assess",
  ]);
  const [reingestFirst, setReingestFirst] = useState<boolean>(false);

  const mountedRef = useRef<boolean>(true);
  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const syncChildJobsWithContext = useCallback(
    (detail: IntelligenceRunDetail | null) => {
      if (!detail || !registerJobIds) return;
      const activeOrRecentIds = detail.steps
        .map((s) => s.job_id)
        .filter((id): id is string => typeof id === "string" && id.length > 0);
      if (activeOrRecentIds.length > 0) {
        void registerJobIds(activeOrRecentIds);
      }
    },
    [registerJobIds]
  );

  const loadRunDetail = useCallback(
    async (runId: string, quiet: boolean = false) => {
      if (!quiet) setDetailLoading(true);
      try {
        const detail = await intelligenceService.getIntelligenceRun(runId);
        if (!mountedRef.current) return;
        setSelectedDetail(detail);
        setRuns((prev) => prev.map((r) => (r.id === detail.id ? detail : r)));
        syncChildJobsWithContext(detail);
      } catch (err: unknown) {
        if (!mountedRef.current) return;
        if (!quiet) {
          setActionError(err instanceof Error ? err.message : "Failed to load intelligence run detail.");
        }
      } finally {
        if (!quiet && mountedRef.current) setDetailLoading(false);
      }
    },
    [syncChildJobsWithContext]
  );

  const loadRuns = useCallback(
    async (preferredRunId?: string | null) => {
      setLoading(true);
      setError(null);
      try {
        const resp = await intelligenceService.listIntelligenceRuns(repository.id, {
          page: 1,
          pageSize: 20,
        });
        if (!mountedRef.current) return;
        const items = resp.items || [];
        setRuns(items);
        if (items.length > 0) {
          const targetId =
            preferredRunId && items.some((i) => i.id === preferredRunId)
              ? preferredRunId
              : items[0].id;
          setSelectedRunId(targetId);
          const detail = await intelligenceService.getIntelligenceRun(targetId);
          if (!mountedRef.current) return;
          setSelectedDetail(detail);
          syncChildJobsWithContext(detail);
        } else {
          setSelectedRunId(null);
          setSelectedDetail(null);
        }
      } catch (err: unknown) {
        if (!mountedRef.current) return;
        setError(err instanceof Error ? err.message : "Failed to load intelligence assessments.");
      } finally {
        if (mountedRef.current) setLoading(false);
      }
    },
    [repository.id, syncChildJobsWithContext]
  );

  useEffect(() => {
    setSelectedRunId(null);
    setSelectedDetail(null);
    void loadRuns(null);
  }, [loadRuns]);

  // Synchronize active run cleanly from global JobContext poll updates (no duplicate polling loop)
  const lastSyncedJobVersionRef = useRef<number>(jobContext?.jobUpdateVersion || 0);
  useEffect(() => {
    const version = jobContext?.jobUpdateVersion || 0;
    if (version <= lastSyncedJobVersionRef.current) return;
    lastSyncedJobVersionRef.current = version;
    if (selectedDetail && isActiveIntelligenceStatus(selectedDetail.status)) {
      void loadRunDetail(selectedDetail.id, true);
    }
  }, [jobContext?.jobUpdateVersion, selectedDetail, loadRunDetail]);

  const handleStartAssessment = async (useCustom: boolean) => {
    setActionLoading(true);
    setActionError(null);
    try {
      const created = await intelligenceService.startIntelligenceRun(repository.id, {
        capabilities: useCustom ? selectedCapabilities : undefined,
        reingest: useCustom ? reingestFirst : false,
      });
      if (!mountedRef.current) return;
      setRuns((prev) => [created, ...prev.filter((r) => r.id !== created.id)]);
      setSelectedRunId(created.id);
      setSelectedDetail(created);
      syncChildJobsWithContext(created);
    } catch (err: unknown) {
      if (!mountedRef.current) return;
      setActionError(err instanceof Error ? err.message : "Failed to start intelligence assessment.");
    } finally {
      if (mountedRef.current) setActionLoading(false);
    }
  };

  const handleCancelRun = async () => {
    if (!selectedDetail) return;
    setActionLoading(true);
    setActionError(null);
    try {
      const updated = await intelligenceService.cancelIntelligenceRun(
        selectedDetail.id,
        "Cancelled by operator from Repository Intelligence console"
      );
      if (!mountedRef.current) return;
      setSelectedDetail(updated);
      setRuns((prev) => prev.map((r) => (r.id === updated.id ? updated : r)));
      syncChildJobsWithContext(updated);
    } catch (err: unknown) {
      if (!mountedRef.current) return;
      setActionError(err instanceof Error ? err.message : "Failed to cancel assessment.");
    } finally {
      if (mountedRef.current) setActionLoading(false);
    }
  };

  const handleRetryFailed = async () => {
    if (!selectedDetail) return;
    setActionLoading(true);
    setActionError(null);
    try {
      const updated = await intelligenceService.retryIntelligenceRun(selectedDetail.id);
      if (!mountedRef.current) return;
      setSelectedDetail(updated);
      setRuns((prev) => prev.map((r) => (r.id === updated.id ? updated : r)));
      syncChildJobsWithContext(updated);
    } catch (err: unknown) {
      if (!mountedRef.current) return;
      setActionError(err instanceof Error ? err.message : "Failed to retry failed stages.");
    } finally {
      if (mountedRef.current) setActionLoading(false);
    }
  };

  const toggleCapability = (capId: string) => {
    setSelectedCapabilities((prev) =>
      prev.includes(capId) ? prev.filter((c) => c !== capId) : [...prev, capId]
    );
  };

  const lastSucceededRun = useMemo(
    () =>
      runs.find(
        (r) => r.status === "succeeded" || r.status === "partially_succeeded"
      ) || null,
    [runs]
  );

  const groupedSteps = useMemo(() => {
    const groups: Record<string, IntelligenceStep[]> = {
      preparation: [],
      core_intelligence: [],
      final_intelligence: [],
    };
    for (const step of selectedDetail?.steps || []) {
      if (!groups[step.stage_group]) groups[step.stage_group] = [];
      groups[step.stage_group].push(step);
    }
    return groups;
  }, [selectedDetail]);

  if (loading && runs.length === 0) {
    return (
      <div className="py-16 flex justify-center">
        <LoadingSpinner message="Loading repository intelligence runs..." />
      </div>
    );
  }

  if (error) {
    return (
      <ErrorState
        title="Unable to Load Repository Intelligence"
        message={error}
        onRetry={() => void loadRuns(selectedRunId)}
      />
    );
  }

  const activeRunIsRunning = selectedDetail
    ? isActiveIntelligenceStatus(selectedDetail.status)
    : false;
  const activeRunRetryable = selectedDetail
    ? isRetryableIntelligenceStatus(selectedDetail.status)
    : false;

  const totals = selectedDetail?.aggregated?.totals;
  const evidence = selectedDetail?.aggregated?.evidence_links;
  const refs = selectedDetail?.aggregated?.references;

  return (
    <div className="space-y-6">
      {/* Control Header */}
      <Card padding="md" className="bg-surface-card border-border-default space-y-4">
        <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          <div className="flex items-start gap-3">
            <div className="w-9 h-9 rounded-lg bg-accent-subtle border border-accent-border flex items-center justify-center text-accent shrink-0">
              <Cpu className="w-4.5 h-4.5" />
            </div>
            <div>
              <div className="flex items-center gap-2 flex-wrap">
                <h2 className="text-sm font-semibold text-text-primary tracking-tight">
                  Coordinated Repository Intelligence
                </h2>
                {selectedDetail && (
                  <span
                    className={cn(
                      "px-2 py-0.5 rounded text-[11px] font-mono font-semibold border",
                      getRunStatusStyle(selectedDetail.status)
                    )}
                  >
                    {formatRunStatusLabel(selectedDetail.status)}
                  </span>
                )}
              </div>
              <p className="text-xs text-text-muted mt-0.5">
                Orchestrate snapshot preparation, static & security analysis, SCA dependencies, architecture coupling, search indexing, and codebase health through one traceable DAG workflow.
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2 flex-wrap shrink-0">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => setShowCustomCapabilities((v) => !v)}
              leftIcon={<Settings2 className="w-3.5 h-3.5" />}
            >
              Configure
            </Button>

            {selectedDetail && (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => loadRunDetail(selectedDetail.id)}
                disabled={detailLoading}
                leftIcon={
                  <RefreshCw className={cn("w-3.5 h-3.5", detailLoading && "animate-spin")} />
                }
              >
                Refresh
              </Button>
            )}

            {activeRunIsRunning && !selectedDetail?.cancel_requested && (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={actionLoading}
                onClick={handleCancelRun}
                leftIcon={<Ban className="w-3.5 h-3.5" />}
              >
                Cancel Assessment
              </Button>
            )}

            {activeRunRetryable && (
              <Button
                type="button"
                variant="secondary"
                size="sm"
                disabled={actionLoading}
                onClick={handleRetryFailed}
                leftIcon={<RotateCcw className="w-3.5 h-3.5" />}
              >
                Retry Failed Stages
              </Button>
            )}

            <Button
              type="button"
              variant="primary"
              size="sm"
              disabled={actionLoading || activeRunIsRunning}
              isLoading={actionLoading}
              onClick={() => handleStartAssessment(showCustomCapabilities)}
              leftIcon={<Play className="w-3.5 h-3.5" />}
            >
              {showCustomCapabilities ? "Run Selected Assessment" : "Run Full Assessment"}
            </Button>
          </div>
        </div>

        {/* Custom Capability Selector Panel */}
        {showCustomCapabilities && (
          <div className="rounded-lg border border-border-default bg-surface-base p-3.5 space-y-3">
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <span className="text-xs font-semibold text-text-primary">
                Select Assessment Capabilities
              </span>
              <label className="flex items-center gap-2 text-xs text-text-secondary cursor-pointer">
                <input
                  type="checkbox"
                  checked={reingestFirst}
                  onChange={(e) => setReingestFirst(e.target.checked)}
                  className="rounded border-border-default bg-surface-card accent-accent"
                />
                <span>Re-ingest fresh snapshot before analysis</span>
              </label>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
              {CAPABILITY_OPTIONS.map((cap) => {
                const checked = selectedCapabilities.includes(cap.id);
                return (
                  <label
                    key={cap.id}
                    className={cn(
                      "flex items-start gap-2.5 p-2.5 rounded-md border text-xs cursor-pointer transition-colors",
                      checked
                        ? "border-accent bg-accent-subtle/40 text-text-primary"
                        : "border-border-default bg-surface-card text-text-secondary hover:border-border-strong"
                    )}
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleCapability(cap.id)}
                      className="mt-0.5 rounded border-border-default accent-accent"
                    />
                    <div className="min-w-0">
                      <div className="font-medium truncate">{cap.label}</div>
                      <div className="text-[11px] text-text-muted truncate">{cap.description}</div>
                    </div>
                  </label>
                );
              })}
            </div>
          </div>
        )}

        {actionError && (
          <div className="p-3 rounded-md bg-rose-500/10 border border-rose-500/30 text-rose-300 text-xs flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 shrink-0 text-rose-400" />
            <span>{actionError}</span>
          </div>
        )}
      </Card>

      {!selectedDetail ? (
        <EmptyState
          icon={<Cpu className="w-6 h-6 text-accent" />}
          title="No intelligence assessments yet"
          description="Run a coordinated full assessment to ingest/verify your repository snapshot, execute static, dependency, architecture, indexing, and health engines in dependency order, and trace cross-engine evidence."
          actionLabel="Run Full Assessment"
          onAction={() => handleStartAssessment(false)}
        />
      ) : (
        <>
          {/* Assessment Overview & Progress */}
          <Card padding="md" className="bg-surface-card border-border-default space-y-4">
            <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
              <div className="space-y-1">
                <div className="flex items-center gap-2 text-xs text-text-muted font-mono flex-wrap">
                  <span>Run #{selectedDetail.id.slice(0, 8)}</span>
                  <span>•</span>
                  <span>Stage: {selectedDetail.current_stage || "queued"}</span>
                  {refs?.snapshot && (
                    <>
                      <span>•</span>
                      <span>
                        Snapshot {refs.snapshot.snapshot_id.slice(0, 8)} ({refs.snapshot.branch || "main"} •{" "}
                        {refs.snapshot.file_count} files)
                      </span>
                    </>
                  )}
                </div>
                {lastSucceededRun && (
                  <div className="text-[11px] text-text-muted flex items-center gap-1.5">
                    <CheckCircle2 className="w-3.5 h-3.5 text-emerald-400" />
                    <span>
                      Last completed assessment: {formatDate(lastSucceededRun.completed_at || lastSucceededRun.created_at)} ({formatRunStatusLabel(lastSucceededRun.status)})
                    </span>
                  </div>
                )}
              </div>

              <div className="text-right shrink-0">
                <div className="text-xl font-bold font-mono tabular-nums text-text-primary">
                  {selectedDetail.progress_percent.toFixed(0)}%
                </div>
                <div className="text-[11px] text-text-muted font-mono">
                  {selectedDetail.aggregated.step_counts.succeeded}/{selectedDetail.aggregated.step_counts.total} stages succeeded
                </div>
              </div>
            </div>

            {/* Progress Bar */}
            <div
              className="w-full h-2 rounded-full bg-surface-base border border-border-default overflow-hidden"
              role="progressbar"
              aria-label="Intelligence run completion progress"
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(selectedDetail.progress_percent)}
            >
              <div
                className={cn(
                  "h-full transition-all duration-300",
                  selectedDetail.status === "failed"
                    ? "bg-rose-500"
                    : selectedDetail.status === "partially_succeeded"
                    ? "bg-amber-500"
                    : selectedDetail.status === "cancelled"
                    ? "bg-zinc-500"
                    : selectedDetail.status === "succeeded"
                    ? "bg-emerald-500"
                    : "bg-accent"
                )}
                style={{ width: `${Math.min(100, Math.max(0, selectedDetail.progress_percent))}%` }}
              />
            </div>

            {selectedDetail.status === "partially_succeeded" && (
              <div className="p-3 rounded-md bg-amber-500/10 border border-amber-500/30 text-amber-200 text-xs flex items-start gap-2">
                <AlertTriangle className="w-4 h-4 shrink-0 text-amber-400 mt-0.5" />
                <div>
                  <span className="font-semibold">Partial Assessment Complete: </span>
                  <span>
                    {selectedDetail.error_summary ||
                      "Some orchestrated engines failed while independent results were preserved. You can inspect completed results or retry failed stages without rerunning succeeded engines."}
                  </span>
                </div>
              </div>
            )}

            {selectedDetail.status === "failed" && selectedDetail.error_summary && (
              <div className="p-3 rounded-md bg-rose-500/10 border border-rose-500/30 text-rose-200 text-xs flex items-start gap-2">
                <XCircle className="w-4 h-4 shrink-0 text-rose-400 mt-0.5" />
                <span>{selectedDetail.error_summary}</span>
              </div>
            )}
          </Card>

          {/* Aggregated Metrics Strip */}
          {totals && (
            <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
              {[
                {
                  label: "Static Findings",
                  value: refs?.static_analysis ? totals.static_findings : "--",
                  sub: refs?.static_analysis ? `${refs.static_analysis.files_analyzed} files` : "Not run",
                },
                {
                  label: "Dependencies",
                  value: refs?.dependency_analysis ? totals.dependencies_discovered : "--",
                  sub: refs?.dependency_analysis
                    ? `${totals.dependency_vulnerabilities} vulnerabilities`
                    : "Not run",
                },
                {
                  label: "Architecture",
                  value: refs?.architecture_analysis ? totals.architecture_modules : "--",
                  sub: refs?.architecture_analysis
                    ? `${totals.architecture_violations} violations • ${totals.architecture_cycles} cycles`
                    : "Not run",
                },
                {
                  label: "Search Index",
                  value: refs?.search_index ? totals.indexed_chunks : "--",
                  sub: refs?.search_index ? `${refs.search_index.files_indexed} files chunked` : "Not run",
                },
                {
                  label: "Health Score",
                  value:
                    totals.health_score !== null && totals.health_score !== undefined
                      ? `${totals.health_score.toFixed(1)}`
                      : "--",
                  sub: totals.health_status ? `Status: ${totals.health_status}` : "Not assessed",
                },
              ].map((m) => (
                <Card
                  key={m.label}
                  variant="flat"
                  padding="sm"
                  className="bg-surface-card border-border-default"
                >
                  <div className="text-[11px] font-mono uppercase tracking-wider text-text-muted">
                    {m.label}
                  </div>
                  <div className="text-xl font-bold font-mono tabular-nums text-text-primary mt-1">
                    {m.value}
                  </div>
                  <div className="text-[11px] text-text-muted mt-0.5 truncate">{m.sub}</div>
                </Card>
              ))}
            </div>
          )}

          {/* Execution Pipeline DAG Stages */}
          <Card padding="md" className="bg-surface-card border-border-default space-y-4">
            <h3 className="text-sm font-semibold text-text-primary flex items-center gap-2">
              <Layers className="w-4 h-4 text-accent" />
              Execution Pipeline & Stage Dependencies
            </h3>

            <div className="space-y-4">
              {(["preparation", "core_intelligence", "final_intelligence"] as const).map(
                (stageKey) => {
                  const stageSteps = groupedSteps[stageKey] || [];
                  if (stageSteps.length === 0) return null;
                  return (
                    <div key={stageKey} className="space-y-2">
                      <div className="text-[11px] font-mono uppercase tracking-wider text-text-muted">
                        {formatStageGroupLabel(stageKey)}
                      </div>
                      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
                        {stageSteps.map((step) => {
                          const navTarget = resolveStepResultNavigation(step.capability);
                          return (
                            <div
                              key={step.id}
                              data-testid={`intel-step-${step.capability}`}
                              className="rounded-lg border border-border-default bg-surface-base p-3.5 space-y-2.5 flex flex-col justify-between"
                            >
                              <div className="space-y-2">
                                <div className="flex items-start justify-between gap-2">
                                  <div className="flex items-center gap-2 min-w-0">
                                    {getCapabilityIcon(step.capability)}
                                    <span className="text-xs font-semibold text-text-primary truncate">
                                      {formatJobTypeLabel(step.capability)}
                                    </span>
                                  </div>
                                  <span
                                    className={cn(
                                      "px-1.5 py-0.5 rounded text-[10px] font-mono border shrink-0",
                                      getStepStatusStyle(step.status)
                                    )}
                                  >
                                    {formatRunStatusLabel(step.status)}
                                  </span>
                                </div>

                                {step.job_progress_percent !== null &&
                                  (step.status === "running" || step.status === "queued") && (
                                    <div className="text-[11px] font-mono text-text-muted flex items-center justify-between">
                                      <span>{step.job_current_stage || step.status}</span>
                                      <span>{Math.round(step.job_progress_percent)}%</span>
                                    </div>
                                  )}

                                {(step.depends_on.length > 0 || step.wait_for_completion.length > 0) && (
                                  <div className="text-[10px] font-mono text-text-muted truncate">
                                    After:{" "}
                                    {[...step.depends_on, ...step.wait_for_completion]
                                      .map((d) => formatJobTypeLabel(d))
                                      .join(", ")}
                                  </div>
                                )}

                                {step.job_error_summary && (
                                  <div className="text-[11px] text-rose-300 bg-rose-500/10 border border-rose-500/30 rounded px-2 py-1 break-words">
                                    {step.job_error_summary}
                                  </div>
                                )}

                                {step.status === "blocked_by_upstream" &&
                                  typeof step.result_ref?.reason === "string" && (
                                    <div className="text-[11px] text-amber-300 bg-amber-500/10 border border-amber-500/30 rounded px-2 py-1">
                                      {step.result_ref.reason}
                                    </div>
                                  )}
                              </div>

                              <div className="pt-2 border-t border-border-default flex items-center justify-between gap-2 text-[10px] font-mono text-text-muted">
                                <span className="flex items-center gap-1">
                                  <Clock className="w-3 h-3" />
                                  {formatDurationSeconds(step.job_started_at, step.job_completed_at)}
                                </span>
                                <div className="flex items-center gap-2">
                                  {step.job_id && jobContext && (
                                    <button
                                      type="button"
                                      onClick={() => {
                                        jobContext.setSelectedJobId(step.job_id);
                                        jobContext.setDrawerOpen(true);
                                      }}
                                      className="text-text-secondary hover:text-text-primary underline cursor-pointer"
                                    >
                                      Job #{step.job_id.slice(0, 6)}
                                    </button>
                                  )}
                                  {step.status === "succeeded" &&
                                    navTarget &&
                                    onNavigateDestination && (
                                      <button
                                        type="button"
                                        onClick={() =>
                                          onNavigateDestination({
                                            ...navTarget,
                                            repositoryId: repository.id,
                                          })
                                        }
                                        className="text-accent hover:underline flex items-center gap-0.5 cursor-pointer"
                                      >
                                        <span>Inspect</span>
                                        <ExternalLink className="w-2.5 h-2.5" />
                                      </button>
                                    )}
                                </div>
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  );
                }
              )}
            </div>
          </Card>

          {/* Grounded Cross-Engine Evidence Links */}
          {evidence &&
            (evidence.module_finding_links.length > 0 ||
              evidence.dependency_module_links.length > 0) && (
              <Card padding="md" className="bg-surface-card border-border-default space-y-4">
                <h3 className="text-sm font-semibold text-text-primary flex items-center gap-2">
                  <Link2 className="w-4 h-4 text-accent" />
                  Grounded Cross-Engine Evidence Relationships
                </h3>

                {evidence.module_finding_links.length > 0 && (
                  <div className="space-y-2">
                    <div className="text-xs font-medium text-text-secondary">
                      Correlated File & Module Hotspots (Static Findings + Architecture)
                    </div>
                    <div className="overflow-x-auto rounded-lg border border-border-default">
                      <table className="w-full text-left border-collapse text-xs">
                        <thead>
                          <tr className="bg-surface-base border-b border-border-default text-[11px] font-mono text-text-muted uppercase">
                            <th className="px-3 py-2">Module / File</th>
                            <th className="px-3 py-2">Static Findings</th>
                            <th className="px-3 py-2">Arch Violations</th>
                            <th className="px-3 py-2">Cycles</th>
                            <th className="px-3 py-2">Coupling (Ca / Ce)</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-border-default">
                          {evidence.module_finding_links.slice(0, 10).map((link) => (
                            <tr key={link.file_path} className="hover:bg-surface-hover/40">
                              <td className="px-3 py-2 font-mono text-text-primary">
                                {link.file_path}
                              </td>
                              <td className="px-3 py-2 font-mono text-text-secondary">
                                {link.static_finding_count}
                              </td>
                              <td className="px-3 py-2 font-mono text-text-secondary">
                                {link.architecture_violation_count}
                              </td>
                              <td className="px-3 py-2 font-mono text-text-secondary">
                                {link.cycle_ids.length}
                              </td>
                              <td className="px-3 py-2 font-mono text-text-muted">
                                {link.afferent_coupling !== null && link.efferent_coupling !== null
                                  ? `${link.afferent_coupling} / ${link.efferent_coupling}`
                                  : "—"}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}

                {evidence.dependency_module_links.length > 0 && (
                  <div className="space-y-2">
                    <div className="text-xs font-medium text-text-secondary">
                      Vulnerable Dependencies Linked to Importing Modules
                    </div>
                    <div className="space-y-2">
                      {evidence.dependency_module_links.slice(0, 10).map((dep) => (
                        <div
                          key={dep.vulnerability_id}
                          className="p-2.5 rounded-md border border-border-default bg-surface-base text-xs flex flex-col sm:flex-row sm:items-center justify-between gap-2"
                        >
                          <div className="space-y-0.5 min-w-0">
                            <div className="font-mono font-semibold text-text-primary flex items-center gap-2 flex-wrap">
                              <span>{dep.package_name}</span>
                              <span className="text-[10px] px-1.5 py-0.5 rounded bg-rose-500/10 border border-rose-500/30 text-rose-300">
                                {dep.severity} • {dep.advisory_id}
                              </span>
                            </div>
                            <div className="text-[11px] text-text-muted font-mono truncate">
                              Manifest: {dep.manifest_path}
                              {dep.remediation_version ? ` • Fix >= ${dep.remediation_version}` : ""}
                            </div>
                          </div>
                          <div className="text-[11px] font-mono text-text-secondary shrink-0">
                            {dep.importing_module_count > 0
                              ? `Imported by ${dep.importing_module_count} module(s): ${dep.importing_modules.slice(0, 3).join(", ")}`
                              : "Declared in manifest (no direct internal import edge matched)"}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </Card>
            )}

          {/* Phase 5.2 Deterministic Cross-Engine Correlations */}
          <CorrelationPanel
            repositoryId={repository.id}
            runId={selectedDetail.id}
            onNavigateDestination={onNavigateDestination}
          />

          {/* Phase 5.3 Root Cause Analysis Candidates */}
          <RootCausePanel
            repositoryId={repository.id}
            runId={selectedDetail.id}
            onNavigateDestination={onNavigateDestination}
          />

          {/* Phase 5.4 Impact Analysis & Risk Prioritization */}
          <ImpactRiskPanel
            repositoryId={repository.id}
            runId={selectedDetail.id}
          />

          {/* Run History */}
          {runs.length > 0 && (
            <Card padding="md" className="bg-surface-card border-border-default space-y-3">
              <h3 className="text-sm font-semibold text-text-primary">Assessment History</h3>
              <div className="overflow-x-auto rounded-lg border border-border-default">
                <table className="w-full text-left border-collapse text-xs">
                  <thead>
                    <tr className="bg-surface-base border-b border-border-default text-[11px] font-mono text-text-muted uppercase">
                      <th className="px-3 py-2">Run</th>
                      <th className="px-3 py-2">Status</th>
                      <th className="px-3 py-2">Progress</th>
                      <th className="px-3 py-2">Created</th>
                      <th className="px-3 py-2">Duration</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border-default">
                    {runs.map((r) => {
                      const isSelected = r.id === selectedDetail.id;
                      return (
                        <tr
                          key={r.id}
                          onClick={() => {
                            setSelectedRunId(r.id);
                            void loadRunDetail(r.id);
                          }}
                          className={cn(
                            "cursor-pointer transition-colors",
                            isSelected ? "bg-accent-subtle/30" : "hover:bg-surface-hover/50"
                          )}
                        >
                          <td className="px-3 py-2 font-mono text-text-primary">
                            #{r.id.slice(0, 8)}
                          </td>
                          <td className="px-3 py-2">
                            <span
                              className={cn(
                                "px-1.5 py-0.5 rounded text-[10px] font-mono border",
                                getRunStatusStyle(r.status)
                              )}
                            >
                              {formatRunStatusLabel(r.status)}
                            </span>
                          </td>
                          <td className="px-3 py-2 font-mono text-text-secondary">
                            {Math.round(r.progress_percent)}%
                          </td>
                          <td className="px-3 py-2 font-mono text-text-muted">
                            {formatDate(r.created_at)}
                          </td>
                          <td className="px-3 py-2 font-mono text-text-muted">
                            {formatDurationSeconds(r.started_at, r.completed_at)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </Card>
          )}
        </>
      )}
    </div>
  );
};
