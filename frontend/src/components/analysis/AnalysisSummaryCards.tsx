import React, { useId } from "react";
import { AlertCircle, FileCheck, FileX, ShieldAlert } from "lucide-react";
import { AnalysisRun } from "../../types/analysis";

const SEVERITY_LEVELS = [
  {
    key: "CRITICAL",
    label: "CRITICAL",
    badgeClass: "bg-danger-bg border-danger-border text-danger-text",
    dotClass: "bg-danger",
    description: "Immediate high-impact security sink or critical safety failure requiring urgent remediation.",
  },
  {
    key: "HIGH",
    label: "HIGH",
    badgeClass: "bg-warning-bg border-warning-border text-warning-text",
    dotClass: "bg-warning",
    description: "Serious security weakness or major static defect that should be prioritized promptly.",
  },
  {
    key: "MEDIUM",
    label: "MEDIUM",
    badgeClass: "bg-amber-500/10 border-amber-500/30 text-amber-300",
    dotClass: "bg-amber-400",
    description: "Moderate maintainability concern or conditional risk warranting planned remediation.",
  },
  {
    key: "LOW",
    label: "LOW",
    badgeClass: "bg-info-bg border-info-border text-info-text",
    dotClass: "bg-info",
    description: "Minor code quality issue or defensive hardening opportunity with low operational risk.",
  },
  {
    key: "INFO",
    label: "INFO",
    badgeClass: "bg-surface-hover border-border-default text-text-secondary",
    dotClass: "bg-text-muted",
    description: "Informational diagnostic signal surfaced for architectural awareness.",
  },
] as const;

interface AnalysisSummaryCardsProps {
  run: AnalysisRun;
}

export const AnalysisSummaryCards: React.FC<AnalysisSummaryCardsProps> = ({ run }) => {
  const baseId = useId();
  const summary = run.summary_json || {};
  const severityDist: Record<string, number> =
    (summary.severity_distribution as Record<string, number>) || {};
  const confDist: Record<string, number> =
    (summary.confidence_distribution as Record<string, number>) || {};
  const categoryDist: Record<string, number> =
    (summary.category_distribution as Record<string, number>) || {};

  return (
    <div className="space-y-3">
      {/* 4 Core Telemetry Cards */}
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
        {/* Total Findings */}
        <div className="p-3.5 rounded-lg bg-surface-card border border-border-default shadow-xs">
          <div className="flex items-center gap-2 text-text-muted text-xs font-medium mb-1">
            <ShieldAlert className="w-3.5 h-3.5 text-warning" />
            <span>Total Findings</span>
          </div>
          <div className="text-xl font-bold text-text-primary">
            {run.findings_count.toLocaleString()}
          </div>
          <div className="text-[11px] text-text-muted mt-0.5">Static analysis issues</div>
        </div>

        {/* Analyzed Files */}
        <div className="p-3.5 rounded-lg bg-surface-card border border-border-default shadow-xs">
          <div className="flex items-center gap-2 text-text-muted text-xs font-medium mb-1">
            <FileCheck className="w-3.5 h-3.5 text-success" />
            <span>Analyzed Files</span>
          </div>
          <div className="text-xl font-bold text-text-primary">
            {run.files_analyzed.toLocaleString()}
          </div>
          <div className="text-[11px] text-text-muted mt-0.5">Parsed via AST</div>
        </div>

        {/* Skipped Files */}
        <div className="p-3.5 rounded-lg bg-surface-card border border-border-default shadow-xs">
          <div className="flex items-center gap-2 text-text-muted text-xs font-medium mb-1">
            <FileX className="w-3.5 h-3.5 text-text-muted" />
            <span>Skipped Files</span>
          </div>
          <div className="text-xl font-bold text-text-primary">
            {run.files_skipped.toLocaleString()}
          </div>
          <div className="text-[11px] text-text-muted mt-0.5">Non-source / bounded limits</div>
        </div>

        {/* Rule-set Version */}
        <div className="p-3.5 rounded-lg bg-surface-card border border-border-default shadow-xs">
          <div className="flex items-center gap-2 text-text-muted text-xs font-medium mb-1">
            <AlertCircle className="w-3.5 h-3.5 text-accent" />
            <span>Engine Version</span>
          </div>
          <div className="text-xl font-bold text-text-primary font-mono">
            v{run.rule_set_version}
          </div>
          <div className="text-[11px] text-text-muted mt-0.5">Deterministic ruleset</div>
        </div>
      </div>

      {/* Severity & Confidence Breakdown Strip */}
      <div className="space-y-2">
        <div className="p-3 rounded-lg bg-surface-card border border-border-default flex items-center justify-between gap-3 flex-wrap text-xs shadow-xs">
          <div className="flex items-center gap-3 flex-wrap">
            <span className="text-text-muted font-medium text-[11px] uppercase tracking-wider">
              Severity Breakdown:
            </span>

            <div className="flex items-center gap-2 flex-wrap">
              {SEVERITY_LEVELS.map((sev) => {
                const tooltipId = `${baseId}-severity-${sev.key.toLowerCase()}`;
                return (
                  <div key={sev.key} className="group relative inline-flex">
                    <span
                      tabIndex={0}
                      aria-describedby={tooltipId}
                      className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded border text-xs font-medium cursor-help focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-accent ${sev.badgeClass}`}
                    >
                      <span className={`w-1.5 h-1.5 rounded-full ${sev.dotClass}`} aria-hidden="true" />
                      {sev.label}: {severityDist[sev.key] ?? 0}
                    </span>
                    <span
                      id={tooltipId}
                      role="tooltip"
                      className="pointer-events-none absolute left-0 top-full mt-1.5 z-20 w-56 rounded-md border border-border-default bg-surface-elevated px-2.5 py-1.5 text-[11px] font-normal leading-snug text-text-secondary shadow-elevated opacity-0 translate-y-0.5 transition-all duration-150 group-hover:opacity-100 group-hover:translate-y-0 group-focus-within:opacity-100 group-focus-within:translate-y-0"
                    >
                      {sev.description}
                    </span>
                  </div>
                );
              })}
            </div>
          </div>

          {categoryDist["SECURITY"] !== undefined && (
            <div className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-danger-bg border border-danger-border text-danger-text text-xs font-medium">
              <ShieldAlert className="w-3.5 h-3.5 text-danger" />
              <span>Security Findings: {categoryDist["SECURITY"]}</span>
            </div>
          )}
        </div>

        {summary.confidence_distribution && (
          <div className="p-2.5 rounded-lg bg-surface-elevated border border-border-default flex items-center gap-3 flex-wrap text-xs shadow-xs">
            <span className="text-text-muted font-medium text-[11px] uppercase tracking-wider">
              Confidence Breakdown:
            </span>
            <div className="flex items-center gap-2 flex-wrap">
              <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded bg-success-bg border border-success-border text-success-text text-xs font-medium">
                <span className="w-1.5 h-1.5 rounded-full bg-success" />
                HIGH: {confDist["HIGH"] ?? 0}
              </span>
              <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded bg-warning-bg border border-warning-border text-warning-text text-xs font-medium">
                <span className="w-1.5 h-1.5 rounded-full bg-warning" />
                MEDIUM: {confDist["MEDIUM"] ?? 0}
              </span>
              <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded bg-surface-hover border border-border-default text-text-muted text-xs font-medium">
                <span className="w-1.5 h-1.5 rounded-full bg-text-disabled" />
                LOW: {confDist["LOW"] ?? 0}
              </span>
            </div>
          </div>
        )}
      </div>
    </div>
  );
};
