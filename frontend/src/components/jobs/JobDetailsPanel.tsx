import React from "react";
import { AlertTriangle, Ban, ExternalLink, RotateCcw } from "lucide-react";
import {
  formatJobTypeLabel,
  isActiveJobStatus,
  JobRecord,
} from "../../types/job";
import { formatDate } from "../../lib/utils";
import { Button } from "../common/Button";
import { JobStatusBadge } from "./JobStatusBadge";
import { JobProgressIndicator } from "./JobProgressIndicator";

export interface JobDetailsPanelProps {
  job: JobRecord;
  isCancelling?: boolean;
  onCancel?: (jobId: string) => void;
  onRetry?: (job: JobRecord) => void;
  onOpenResult?: (job: JobRecord) => void;
}

export const JobDetailsPanel: React.FC<JobDetailsPanelProps> = ({
  job,
  isCancelling = false,
  onCancel,
  onRetry,
  onOpenResult,
}) => {
  const isActive = isActiveJobStatus(job.status);
  const canCancel = isActive && !job.cancel_requested && Boolean(onCancel);
  const canRetry = job.status === "failed" && job.is_idempotent && Boolean(onRetry);

  return (
    <div className="rounded-lg border border-border-default bg-surface-elevated p-4 space-y-4">
      <div className="flex items-start justify-between gap-3 flex-wrap">
        <div className="space-y-1 min-w-0">
          <div className="flex items-center gap-2 flex-wrap">
            <JobStatusBadge status={job.status} cancelRequested={job.cancel_requested} size="md" />
            <h3 className="text-sm font-semibold text-text-primary">
              {formatJobTypeLabel(job.job_type)}
            </h3>
          </div>
          <div className="text-[11px] font-mono text-text-muted break-all">
            ID: {job.id} • Type: {job.job_type}
          </div>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          {canCancel && (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              isLoading={isCancelling}
              disabled={isCancelling}
              onClick={() => onCancel?.(job.id)}
              leftIcon={<Ban className="w-3.5 h-3.5" />}
            >
              {job.status === "queued" ? "Cancel Job" : "Request Cancellation"}
            </Button>
          )}
          {canRetry && (
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={() => onRetry?.(job)}
              leftIcon={<RotateCcw className="w-3.5 h-3.5" />}
            >
              Resubmit Job
            </Button>
          )}
          {job.status === "succeeded" && onOpenResult && (
            <Button
              type="button"
              variant="primary"
              size="sm"
              onClick={() => onOpenResult(job)}
              rightIcon={<ExternalLink className="w-3.5 h-3.5" />}
            >
              Open Result
            </Button>
          )}
        </div>
      </div>

      <JobProgressIndicator
        status={job.status}
        progressPercent={job.progress_percent}
        currentStage={job.current_stage}
        cancelRequested={job.cancel_requested}
      />

      {job.status === "running" && job.cancel_requested && (
        <div className="rounded border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
          Cancellation has been requested. Active worker processes stop cooperatively at the next safe checkpoint.
        </div>
      )}

      <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 text-xs">
        <div className="rounded bg-surface-card border border-border-default p-2.5">
          <div className="text-[10px] font-mono uppercase text-text-muted">Repository ID</div>
          <div className="font-mono text-text-primary truncate mt-0.5">
            {job.repository_id || "—"}
          </div>
        </div>
        <div className="rounded bg-surface-card border border-border-default p-2.5">
          <div className="text-[10px] font-mono uppercase text-text-muted">Retries</div>
          <div className="font-mono text-text-primary mt-0.5">
            {job.retry_count} / {job.max_retries} ({job.is_idempotent ? "idempotent" : "non-idempotent"})
          </div>
        </div>
        <div className="rounded bg-surface-card border border-border-default p-2.5">
          <div className="text-[10px] font-mono uppercase text-text-muted">Worker</div>
          <div className="font-mono text-text-primary truncate mt-0.5">
            {job.worker_id || "unassigned"}
          </div>
        </div>
        <div className="rounded bg-surface-card border border-border-default p-2.5">
          <div className="text-[10px] font-mono uppercase text-text-muted">Created</div>
          <div className="font-mono text-text-secondary mt-0.5">{formatDate(job.created_at)}</div>
        </div>
        <div className="rounded bg-surface-card border border-border-default p-2.5">
          <div className="text-[10px] font-mono uppercase text-text-muted">Started</div>
          <div className="font-mono text-text-secondary mt-0.5">
            {job.started_at ? formatDate(job.started_at) : "—"}
          </div>
        </div>
        <div className="rounded bg-surface-card border border-border-default p-2.5">
          <div className="text-[10px] font-mono uppercase text-text-muted">Completed</div>
          <div className="font-mono text-text-secondary mt-0.5">
            {job.completed_at ? formatDate(job.completed_at) : "—"}
          </div>
        </div>
      </div>

      {job.error_summary && (
        <div className="rounded border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-200 flex items-start gap-2">
          <AlertTriangle className="w-4 h-4 text-rose-400 shrink-0 mt-0.5" />
          <div className="min-w-0">
            <div className="font-mono font-semibold text-[11px]">
              {job.error_code || "ERROR"}
            </div>
            <p className="mt-0.5 break-words">{job.error_summary}</p>
          </div>
        </div>
      )}

      {job.result_json && Object.keys(job.result_json).length > 0 && (
        <div className="space-y-1.5">
          <div className="text-[11px] font-mono uppercase text-text-muted">
            Result Summary
          </div>
          <pre className="rounded border border-border-default bg-surface-base p-3 text-[11px] font-mono text-text-secondary overflow-x-auto max-h-48">
            {JSON.stringify(job.result_json, null, 2)}
          </pre>
        </div>
      )}
    </div>
  );
};
