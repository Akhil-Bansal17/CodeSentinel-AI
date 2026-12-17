import React from "react";
import { AlertTriangle, Ban, ExternalLink, RotateCcw, X } from "lucide-react";
import {
  formatJobTypeLabel,
  isActiveJobStatus,
  JobRecord,
} from "../../types/job";
import { Button } from "../common/Button";
import { JobStatusBadge } from "./JobStatusBadge";
import { JobProgressIndicator } from "./JobProgressIndicator";

export interface JobInlineTrackerProps {
  job: JobRecord | null;
  isCancelling?: boolean;
  onCancel?: (jobId: string) => void;
  onRetry?: (job: JobRecord) => void;
  onOpenResult?: (job: JobRecord) => void;
  onDismiss?: () => void;
  title?: string;
}

export const JobInlineTracker: React.FC<JobInlineTrackerProps> = ({
  job,
  isCancelling = false,
  onCancel,
  onRetry,
  onOpenResult,
  onDismiss,
  title,
}) => {
  if (!job) return null;

  const isActive = isActiveJobStatus(job.status);
  const canCancel = isActive && !job.cancel_requested && Boolean(onCancel);
  const isCancellingRunning = job.status === "running" && job.cancel_requested;
  const isRemediationValidationFailed =
    job.job_type === "remediation.propose" &&
    job.status === "succeeded" &&
    job.result_json?.validation_passed === false;

  const canRetry = job.status === "failed" && job.is_idempotent && Boolean(onRetry);

  return (
    <div
      data-testid={`job-inline-tracker-${job.id}`}
      className="rounded-lg border border-border-default bg-surface-card p-3.5 space-y-2.5 shadow-xs"
    >
      <div className="flex items-start justify-between gap-3 flex-wrap">
        <div className="space-y-0.5 min-w-0">
          <div className="flex items-center gap-2 flex-wrap">
            <JobStatusBadge status={job.status} cancelRequested={job.cancel_requested} />
            <span className="text-xs font-semibold text-text-primary">
              {title || formatJobTypeLabel(job.job_type)}
            </span>
            <span className="text-[11px] font-mono text-text-muted">
              #{job.id.slice(0, 8)}
            </span>
          </div>
          {isCancellingRunning && (
            <p className="text-[11px] text-amber-300">
              Cancellation requested — awaiting cooperative checkpoint before finalizing.
            </p>
          )}
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {canCancel && (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              disabled={isCancelling}
              isLoading={isCancelling}
              onClick={() => onCancel?.(job.id)}
              leftIcon={<Ban className="w-3 h-3" />}
            >
              {job.status === "queued" ? "Cancel" : "Request Cancel"}
            </Button>
          )}

          {canRetry && (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={() => onRetry?.(job)}
              leftIcon={<RotateCcw className="w-3 h-3" />}
            >
              Retry
            </Button>
          )}

          {job.status === "succeeded" && onOpenResult && (
            <Button
              type="button"
              variant="primary"
              size="sm"
              onClick={() => onOpenResult(job)}
              rightIcon={<ExternalLink className="w-3 h-3" />}
            >
              Inspect Result
            </Button>
          )}

          {!isActive && onDismiss && (
            <button
              type="button"
              onClick={onDismiss}
              aria-label="Dismiss job status banner"
              className="p-1 rounded text-text-muted hover:text-text-primary hover:bg-surface-hover transition-colors cursor-pointer"
            >
              <X className="w-3.5 h-3.5" />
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

      {job.status === "failed" && job.error_summary && (
        <div className="flex items-start gap-2 rounded border border-rose-500/30 bg-rose-500/10 px-2.5 py-2 text-xs text-rose-200">
          <AlertTriangle className="w-3.5 h-3.5 shrink-0 text-rose-400 mt-0.5" />
          <div className="min-w-0">
            <span className="font-mono text-[11px] font-semibold mr-1.5">
              {job.error_code || "FAILED"}:
            </span>
            <span className="break-words">{job.error_summary}</span>
            {!job.is_idempotent && (
              <span className="block text-[11px] text-rose-300/80 mt-0.5">
                Automatic retries are disabled for non-idempotent remediation jobs to prevent duplicates.
              </span>
            )}
          </div>
        </div>
      )}

      {isRemediationValidationFailed && (
        <div className="flex items-start gap-2 rounded border border-amber-500/30 bg-amber-500/10 px-2.5 py-2 text-xs text-amber-200">
          <AlertTriangle className="w-3.5 h-3.5 shrink-0 text-amber-400 mt-0.5" />
          <div>
            Proposal persisted as <span className="font-mono font-semibold">VALIDATION_FAILED</span>{" "}
            and was <span className="font-semibold">not applied</span>. Review failed checks before approval.
          </div>
        </div>
      )}
    </div>
  );
};
