import React, { useMemo, useState } from "react";
import { Activity, Ban, ExternalLink, RefreshCw, X } from "lucide-react";
import { useOptionalJobContext } from "../../hooks/useJobContext";
import {
  formatJobTypeLabel,
  isActiveJobStatus,
  JobStatus,
} from "../../types/job";
import { cn, formatDate } from "../../lib/utils";
import { Button } from "../common/Button";
import { JobStatusBadge } from "./JobStatusBadge";
import { JobProgressIndicator } from "./JobProgressIndicator";
import { JobDetailsPanel } from "./JobDetailsPanel";

export interface GlobalJobsDrawerProps {
  repositoryNamesById?: Record<string, string>;
}

export const GlobalJobsDrawer: React.FC<GlobalJobsDrawerProps> = ({
  repositoryNamesById = {},
}) => {
  const jobCtx = useOptionalJobContext();
  const [statusFilter, setStatusFilter] = useState<"all" | "active" | JobStatus>("all");

  const filteredJobs = useMemo(() => {
    if (!jobCtx) return [];
    return jobCtx.jobs.filter((job) => {
      if (statusFilter === "all") return true;
      if (statusFilter === "active") return isActiveJobStatus(job.status);
      return job.status === statusFilter;
    });
  }, [jobCtx, statusFilter]);

  if (!jobCtx || !jobCtx.isDrawerOpen) {
    return null;
  }

  const selectedJob =
    jobCtx.jobs.find((j) => j.id === jobCtx.selectedJobId) || filteredJobs[0] || null;

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-black/75 backdrop-blur-xs"
      role="dialog"
      aria-modal="true"
      aria-label="Background Jobs Monitor"
      onClick={() => jobCtx.setDrawerOpen(false)}
    >
      <div
        className="w-full max-w-2xl h-full bg-surface-card border-l border-border-default shadow-modal flex flex-col overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Drawer Header */}
        <div className="px-5 py-4 border-b border-border-default bg-surface-base flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <Activity className="w-4 h-4 text-accent" aria-hidden="true" />
            <div>
              <h2 className="text-sm font-semibold text-text-primary">
                Platform Jobs & Workers
              </h2>
              <p className="text-[11px] text-text-muted">
                {jobCtx.activeCount} active • {jobCtx.jobs.length} tracked jobs
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              isLoading={jobCtx.isLoadingHistory}
              onClick={() => jobCtx.refreshJobs()}
              leftIcon={<RefreshCw className="w-3.5 h-3.5" />}
            >
              Refresh
            </Button>
            <button
              type="button"
              onClick={() => jobCtx.setDrawerOpen(false)}
              aria-label="Close jobs monitor"
              className="p-1.5 rounded text-text-muted hover:text-text-primary hover:bg-surface-hover transition-colors cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Status Filter Strip */}
        <div className="px-5 py-2.5 border-b border-border-default bg-surface-elevated flex items-center gap-1.5 overflow-x-auto">
          {(
            [
              { id: "all", label: "All" },
              { id: "active", label: `Active (${jobCtx.activeCount})` },
              { id: "succeeded", label: "Succeeded" },
              { id: "failed", label: "Failed" },
              { id: "cancelled", label: "Cancelled" },
            ] as const
          ).map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setStatusFilter(item.id)}
              className={cn(
                "px-2.5 py-1 rounded text-xs font-mono transition-colors cursor-pointer whitespace-nowrap",
                statusFilter === item.id
                  ? "bg-accent text-white"
                  : "text-text-secondary hover:text-text-primary hover:bg-surface-hover"
              )}
            >
              {item.label}
            </button>
          ))}
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-4">
          {jobCtx.pollWarning && (
            <div className="rounded border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
              {jobCtx.pollWarning}
            </div>
          )}

          {jobCtx.isLoadingHistory && jobCtx.jobs.length === 0 ? (
            <div className="py-12 text-center text-xs text-text-muted">
              Loading persisted platform jobs...
            </div>
          ) : filteredJobs.length === 0 ? (
            <div className="rounded-lg border border-border-default bg-surface-elevated p-8 text-center space-y-1">
              <div className="text-xs font-semibold text-text-primary">
                No jobs matching filter
              </div>
              <p className="text-xs text-text-muted">
                Submit an asynchronous repository analysis, scan, remediation proposal, or audit to monitor progress here.
              </p>
            </div>
          ) : (
            <div className="space-y-2.5">
              {filteredJobs.map((job) => {
                const isSelected = selectedJob?.id === job.id;
                const repoLabel =
                  (job.repository_id && repositoryNamesById[job.repository_id]) ||
                  (job.repository_id ? `${job.repository_id.slice(0, 8)}...` : "Platform");
                const isActive = isActiveJobStatus(job.status);

                return (
                  <div
                    key={job.id}
                    onClick={() => jobCtx.setSelectedJobId(job.id)}
                    className={cn(
                      "rounded-lg border p-3 space-y-2 cursor-pointer transition-colors",
                      isSelected
                        ? "border-accent bg-accent-subtle/40"
                        : "border-border-default bg-surface-elevated hover:border-border-strong"
                    )}
                  >
                    <div className="flex items-center justify-between gap-2 flex-wrap">
                      <div className="flex items-center gap-2 min-w-0">
                        <JobStatusBadge status={job.status} cancelRequested={job.cancel_requested} />
                        <span className="text-xs font-semibold text-text-primary truncate">
                          {formatJobTypeLabel(job.job_type)}
                        </span>
                        <span className="text-[11px] font-mono text-text-muted truncate">
                          • {repoLabel}
                        </span>
                      </div>

                      <div className="flex items-center gap-1.5 shrink-0">
                        <span className="text-[10px] font-mono text-text-muted">
                          {formatDate(job.created_at)}
                        </span>
                        {isActive && !job.cancel_requested && (
                          <button
                            type="button"
                            disabled={Boolean(jobCtx.cancellingIds[job.id])}
                            onClick={(e) => {
                              e.stopPropagation();
                              jobCtx.requestCancellation(job.id);
                            }}
                            title="Cancel job"
                            aria-label={`Cancel job ${job.id}`}
                            className="p-1 rounded text-text-muted hover:text-amber-300 hover:bg-surface-hover transition-colors cursor-pointer"
                          >
                            <Ban className="w-3.5 h-3.5" />
                          </button>
                        )}
                        {job.status === "succeeded" && (
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              jobCtx.navigateToJobResult(job);
                            }}
                            title="Open result"
                            aria-label={`Open result for job ${job.id}`}
                            className="p-1 rounded text-accent hover:bg-accent/15 transition-colors cursor-pointer"
                          >
                            <ExternalLink className="w-3.5 h-3.5" />
                          </button>
                        )}
                      </div>
                    </div>

                    <JobProgressIndicator
                      status={job.status}
                      progressPercent={job.progress_percent}
                      currentStage={job.current_stage}
                      cancelRequested={job.cancel_requested}
                      compact
                    />
                  </div>
                );
              })}
            </div>
          )}

          {selectedJob && (
            <JobDetailsPanel
              job={selectedJob}
              isCancelling={Boolean(jobCtx.cancellingIds[selectedJob.id])}
              onCancel={(id) => jobCtx.requestCancellation(id)}
              onRetry={(j) => jobCtx.retrySafeJob(j)}
              onOpenResult={(j) => jobCtx.navigateToJobResult(j)}
            />
          )}
        </div>
      </div>
    </div>
  );
};
