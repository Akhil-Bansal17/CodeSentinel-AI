import React from "react";
import { Ban, CheckCircle2, Clock, Loader2, XCircle } from "lucide-react";
import { cn } from "../../lib/utils";
import { JobStatus } from "../../types/job";

export interface JobStatusBadgeProps {
  status: JobStatus;
  cancelRequested?: boolean;
  size?: "sm" | "md";
  className?: string;
}

export const JobStatusBadge: React.FC<JobStatusBadgeProps> = ({
  status,
  cancelRequested = false,
  size = "sm",
  className,
}) => {
  const isCancelling = status === "running" && cancelRequested;

  let label = "Queued";
  let styles = "bg-surface-elevated text-text-secondary border-border-default";
  let icon: React.ReactNode = <Clock className="w-3 h-3 shrink-0" aria-hidden="true" />;

  if (isCancelling) {
    label = "Cancelling";
    styles = "bg-amber-500/10 text-amber-300 border-amber-500/30";
    icon = <Loader2 className="w-3 h-3 shrink-0 animate-spin" aria-hidden="true" />;
  } else if (status === "running") {
    label = "Running";
    styles = "bg-accent-subtle text-accent border-accent-border";
    icon = <Loader2 className="w-3 h-3 shrink-0 animate-spin" aria-hidden="true" />;
  } else if (status === "succeeded") {
    label = "Succeeded";
    styles = "bg-emerald-500/10 text-emerald-300 border-emerald-500/30";
    icon = <CheckCircle2 className="w-3 h-3 shrink-0" aria-hidden="true" />;
  } else if (status === "failed") {
    label = "Failed";
    styles = "bg-rose-500/10 text-rose-300 border-rose-500/30";
    icon = <XCircle className="w-3 h-3 shrink-0" aria-hidden="true" />;
  } else if (status === "cancelled") {
    label = "Cancelled";
    styles = "bg-amber-500/10 text-amber-300 border-amber-500/30";
    icon = <Ban className="w-3 h-3 shrink-0" aria-hidden="true" />;
  }

  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 font-mono font-medium rounded border whitespace-nowrap",
        size === "sm" ? "px-2 py-0.5 text-[11px]" : "px-2.5 py-1 text-xs",
        styles,
        className
      )}
    >
      {icon}
      <span>{label}</span>
    </span>
  );
};
