import React from "react";
import { cn } from "../../lib/utils";
import { JobStatus } from "../../types/job";

export interface JobProgressIndicatorProps {
  status: JobStatus;
  progressPercent?: number | null;
  currentStage?: string | null;
  cancelRequested?: boolean;
  compact?: boolean;
  className?: string;
}

export const JobProgressIndicator: React.FC<JobProgressIndicatorProps> = ({
  status,
  progressPercent,
  currentStage,
  cancelRequested = false,
  compact = false,
  className,
}) => {
  const hasNumericProgress =
    typeof progressPercent === "number" && Number.isFinite(progressPercent);
  const clamped = hasNumericProgress
    ? Math.max(0, Math.min(100, progressPercent))
    : null;

  const barColor =
    status === "failed"
      ? "bg-rose-500"
      : status === "cancelled" || (status === "running" && cancelRequested)
      ? "bg-amber-500"
      : status === "succeeded"
      ? "bg-emerald-500"
      : "bg-accent";

  const stageLabel =
    currentStage && currentStage.trim().length > 0
      ? currentStage
      : status === "queued"
      ? "queued"
      : status === "succeeded"
      ? "completed"
      : "unavailable";

  return (
    <div className={cn("space-y-1.5", className)}>
      <div className="flex items-center justify-between gap-2 text-[11px] font-mono">
        <span className="text-text-muted truncate" title={stageLabel}>
          Stage: <span className="text-text-secondary">{stageLabel}</span>
        </span>
        <span className="text-text-primary shrink-0">
          {clamped !== null ? `${Math.round(clamped)}%` : "—"}
        </span>
      </div>
      <div
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={clamped !== null ? Math.round(clamped) : undefined}
        aria-label={`Job progress (${stageLabel})`}
        className={cn(
          "w-full rounded-full bg-surface-elevated border border-border-default overflow-hidden",
          compact ? "h-1.5" : "h-2"
        )}
      >
        <div
          className={cn("h-full transition-all duration-300", barColor)}
          style={{ width: `${clamped ?? 0}%` }}
        />
      </div>
    </div>
  );
};
