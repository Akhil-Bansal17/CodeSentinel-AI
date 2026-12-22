import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronRight,
  ExternalLink,
  Filter,
  GitFork,
  HelpCircle,
  Info,
  Microscope,
  ShieldAlert,
  Sparkles,
} from "lucide-react";
import {
  formatCandidateTypeLabel,
  formatVerificationStatusLabel,
  RootCauseCandidate,
  RootCauseSummary,
} from "../../types/rootCause";
import { NavigationTab } from "../../types/navigation";
import { intelligenceService } from "../../services/intelligenceService";
import { Card } from "../common/Card";
import { Button } from "../common/Button";
import { cn } from "../../lib/utils";
import { RepositoryDetailTab } from "../repository/RepositoryDetailView";

export interface RootCausePanelProps {
  repositoryId: string;
  runId: string;
  onNavigateDestination?: (dest: {
    tab?: NavigationTab;
    detailSubTab?: RepositoryDetailTab;
    repositoryId?: string;
  }) => void;
}

function getEngineDestination(engine: string): {
  tab: NavigationTab;
  detailSubTab: RepositoryDetailTab;
} | null {
  switch (engine) {
    case "static_analysis":
      return { tab: "repositories", detailSubTab: "analysis" };
    case "dependency_analysis":
      return { tab: "repositories", detailSubTab: "dependencies" };
    case "architecture_analysis":
      return { tab: "repositories", detailSubTab: "architecture" };
    case "codebase_health":
      return { tab: "repositories", detailSubTab: "health" };
    case "cicd_audit":
      return { tab: "repositories", detailSubTab: "cicd" };
    default:
      return null;
  }
}

function getConfidenceStyle(tier: string): string {
  switch (tier) {
    case "high":
      return "bg-emerald-500/10 text-emerald-300 border-emerald-500/30";
    case "moderate":
      return "bg-amber-500/10 text-amber-300 border-amber-500/30";
    default:
      return "bg-zinc-500/10 text-zinc-300 border-zinc-500/30";
  }
}

function getVerificationStyle(verificationStatus: string): string {
  switch (verificationStatus) {
    case "independently_verified":
      return "bg-emerald-500/10 text-emerald-300 border-emerald-500/30";
    case "evidence_supported":
      return "bg-indigo-500/10 text-indigo-300 border-indigo-500/30";
    case "partially_verified":
      return "bg-amber-500/10 text-amber-300 border-amber-500/30";
    case "contradicted":
      return "bg-rose-500/10 text-rose-300 border-rose-500/30";
    default:
      return "bg-zinc-500/10 text-zinc-300 border-zinc-500/30";
  }
}

function getChainStepBadge(kind: string): { label: string; className: string } {
  switch (kind) {
    case "observed":
      return {
        label: "Observed Fact",
        className: "bg-sky-500/10 text-sky-300 border-sky-500/30",
      };
    case "verified_structure":
      return {
        label: "Verified Structure",
        className: "bg-emerald-500/10 text-emerald-300 border-emerald-500/30",
      };
    case "inferred_hypothesis":
      return {
        label: "Inferred Hypothesis",
        className: "bg-amber-500/10 text-amber-300 border-amber-500/30",
      };
    case "unknown_gap":
    default:
      return {
        label: "Unknown / Gap",
        className: "bg-zinc-500/10 text-zinc-300 border-zinc-500/30",
      };
  }
}

export const RootCausePanel: React.FC<RootCausePanelProps> = ({
  repositoryId,
  runId,
  onNavigateDestination,
}) => {
  const [items, setItems] = useState<RootCauseCandidate[]>([]);
  const [summary, setSummary] = useState<RootCauseSummary | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const [typeFilter, setTypeFilter] = useState<string>("");
  const [tierFilter, setTierFilter] = useState<string>("");
  const [verificationFilter, setVerificationFilter] = useState<string>("");
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const loadCandidates = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const resp = await intelligenceService.listRunRootCauses(runId, {
        candidateType: typeFilter || undefined,
        confidenceTier: tierFilter || undefined,
        verificationStatus: verificationFilter || undefined,
        page: 1,
        pageSize: 25,
      });
      setItems(resp.items || []);
      setSummary(resp.summary || null);
      setSelectedId((prev) =>
        prev && resp.items.some((c) => c.id === prev)
          ? prev
          : resp.items[0]?.id ?? null
      );
    } catch (err) {
      setError(
        err instanceof Error ? err.message : "Failed to load root cause candidates"
      );
    } finally {
      setLoading(false);
    }
  }, [runId, typeFilter, tierFilter, verificationFilter]);

  useEffect(() => {
    loadCandidates();
  }, [loadCandidates]);

  const selectedCandidate = useMemo(
    () => items.find((c) => c.id === selectedId) ?? items[0] ?? null,
    [items, selectedId]
  );

  const nodeLabelById = useMemo(() => {
    const map = new Map<string, string>();
    if (selectedCandidate?.causal_graph?.nodes) {
      for (const n of selectedCandidate.causal_graph.nodes) {
        map.set(n.node_id, n.label);
      }
    }
    return map;
  }, [selectedCandidate]);

  const supportingItems = useMemo(
    () =>
      (selectedCandidate?.evidence_items || []).filter(
        (ev) => ev.evidence_role !== "contradicting"
      ),
    [selectedCandidate]
  );

  const contradictingItems = useMemo(
    () =>
      (selectedCandidate?.evidence_items || []).filter(
        (ev) => ev.evidence_role === "contradicting"
      ),
    [selectedCandidate]
  );

  return (
    <Card padding="md" className="bg-surface-card border-border-default space-y-4">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
        <div>
          <h3 className="text-sm font-semibold text-text-primary flex items-center gap-2">
            <Microscope className="w-4 h-4 text-accent" />
            Root Cause Analysis Candidates
          </h3>
          <p className="text-xs text-text-muted mt-0.5">
            Evidence-backed causal hypotheses distinguishing verified facts from
            inferred causes and competing explanations.
          </p>
        </div>

        {summary && (
          <div className="flex flex-wrap items-center gap-2 text-[11px] font-mono">
            <span className="px-2 py-0.5 rounded bg-surface-base border border-border-default text-text-secondary">
              {summary.active_candidates} active
            </span>
            {(summary.candidates_by_confidence_tier?.high ?? 0) > 0 && (
              <span className="px-2 py-0.5 rounded bg-emerald-500/10 border border-emerald-500/30 text-emerald-300">
                {summary.candidates_by_confidence_tier.high} high confidence
              </span>
            )}
            {(summary.candidates_by_verification_status?.contradicted ?? 0) > 0 && (
              <span className="px-2 py-0.5 rounded bg-rose-500/10 border border-rose-500/30 text-rose-300">
                {summary.candidates_by_verification_status.contradicted} contradicted
              </span>
            )}
          </div>
        )}
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[11px] font-mono text-text-muted flex items-center gap-1 mr-1">
          <Filter className="w-3.5 h-3.5" />
          Filter:
        </span>

        <select
          aria-label="Filter by root cause type"
          value={typeFilter}
          onChange={(e) => setTypeFilter(e.target.value)}
          className="bg-surface-base border border-border-default rounded px-2 py-1 text-xs font-mono text-text-primary focus:outline-hidden"
        >
          <option value="">All Candidate Types</option>
          <option value="dependency_origin">Dependency Origin</option>
          <option value="architectural_dependency">Architectural Dependency</option>
          <option value="shared_symbol_defect_cluster">Shared Symbol Cluster</option>
          <option value="cross_engine_failure_chain">Cross-Engine Failure Chain</option>
          <option value="insufficient_evidence_gap">Insufficient Evidence Gap</option>
        </select>

        <select
          aria-label="Filter by RCA confidence tier"
          value={tierFilter}
          onChange={(e) => setTierFilter(e.target.value)}
          className="bg-surface-base border border-border-default rounded px-2 py-1 text-xs font-mono text-text-primary focus:outline-hidden"
        >
          <option value="">All Confidence Tiers</option>
          <option value="high">High</option>
          <option value="moderate">Moderate</option>
          <option value="low">Low</option>
        </select>

        <select
          aria-label="Filter by verification status"
          value={verificationFilter}
          onChange={(e) => setVerificationFilter(e.target.value)}
          className="bg-surface-base border border-border-default rounded px-2 py-1 text-xs font-mono text-text-primary focus:outline-hidden"
        >
          <option value="">All Verification States</option>
          <option value="independently_verified">Independently Verified</option>
          <option value="evidence_supported">Evidence Supported</option>
          <option value="partially_verified">Partially Verified</option>
          <option value="contradicted">Contradicted</option>
          <option value="unverified">Unverified</option>
        </select>

        {(typeFilter || tierFilter || verificationFilter) && (
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              setTypeFilter("");
              setTierFilter("");
              setVerificationFilter("");
            }}
          >
            Reset
          </Button>
        )}
      </div>

      {error && (
        <div className="p-2.5 rounded border border-rose-500/30 bg-rose-500/10 text-xs text-rose-300">
          {error}
        </div>
      )}

      {loading && items.length === 0 ? (
        <div className="text-xs font-mono text-text-muted py-4">
          Evaluating snapshot root cause candidates...
        </div>
      ) : items.length === 0 ? (
        <div className="text-xs text-text-muted py-3 border border-dashed border-border-default rounded-md px-3">
          No root cause candidates match the current filters for this snapshot.
        </div>
      ) : (
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-4">
          {/* Candidate List */}
          <div className="xl:col-span-5 space-y-2">
            {items.map((candidate) => {
              const isSelected = candidate.id === selectedCandidate?.id;
              return (
                <button
                  key={candidate.id}
                  type="button"
                  onClick={() => setSelectedId(candidate.id)}
                  className={cn(
                    "w-full text-left p-3 rounded-lg border transition-colors cursor-pointer space-y-1.5",
                    isSelected
                      ? "bg-accent-subtle/20 border-accent-border"
                      : "bg-surface-base border-border-default hover:bg-surface-hover/50"
                  )}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="text-xs font-semibold text-text-primary flex items-center gap-1.5 min-w-0">
                      <ChevronRight
                        className={cn(
                          "w-3.5 h-3.5 shrink-0 transition-transform",
                          isSelected ? "rotate-90 text-accent" : "text-text-muted"
                        )}
                      />
                      <span className="truncate">{candidate.title}</span>
                    </div>
                    <span
                      className={cn(
                        "px-1.5 py-0.5 rounded text-[10px] font-mono border shrink-0",
                        getConfidenceStyle(candidate.confidence_tier)
                      )}
                    >
                      {candidate.confidence_score.toFixed(2)} ({candidate.confidence_tier})
                    </span>
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5 pl-5 text-[10px] font-mono">
                    <span className="px-1.5 py-0.5 rounded bg-surface-elevated border border-border-default text-text-secondary">
                      {formatCandidateTypeLabel(candidate.candidate_type)}
                    </span>
                    <span
                      className={cn(
                        "px-1.5 py-0.5 rounded border",
                        getVerificationStyle(candidate.verification_status)
                      )}
                    >
                      {formatVerificationStatusLabel(candidate.verification_status)}
                    </span>
                    <span className="text-text-muted">
                      {candidate.supporting_evidence_count} support
                      {candidate.contradicting_evidence_count > 0
                        ? ` / ${candidate.contradicting_evidence_count} contra`
                        : ""}
                    </span>
                  </div>
                </button>
              );
            })}
          </div>

          {/* Candidate Investigation Console */}
          {selectedCandidate && (
            <div className="xl:col-span-7 p-3.5 rounded-lg border border-border-default bg-surface-base space-y-4">
              {/* Top Meta & Reasoning Summary */}
              <div className="space-y-1.5">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <h4 className="text-xs font-semibold text-text-primary">
                      {selectedCandidate.title}
                    </h4>
                    <div className="text-[11px] font-mono text-text-muted mt-0.5">
                      {selectedCandidate.rule_id} v{selectedCandidate.rule_version} •{" "}
                      {selectedCandidate.confidence_method} • Status:{" "}
                      {selectedCandidate.status}
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5 shrink-0">
                    <span
                      className={cn(
                        "px-2 py-0.5 rounded text-[10px] font-mono border",
                        getConfidenceStyle(selectedCandidate.confidence_tier)
                      )}
                    >
                      Confidence {selectedCandidate.confidence_score.toFixed(2)}
                    </span>
                    <span
                      className={cn(
                        "px-2 py-0.5 rounded text-[10px] font-mono border",
                        getVerificationStyle(selectedCandidate.verification_status)
                      )}
                    >
                      {formatVerificationStatusLabel(
                        selectedCandidate.verification_status
                      )}
                    </span>
                  </div>
                </div>

                <p className="text-xs text-text-secondary leading-relaxed">
                  {selectedCandidate.reasoning_summary}
                </p>
              </div>

              {/* Confidence Factors */}
              {Object.keys(selectedCandidate.confidence_factors || {}).length > 0 && (
                <div className="space-y-1">
                  <div className="text-[10px] font-mono uppercase tracking-wider text-text-muted">
                    Confidence Score Breakdown
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {Object.entries(selectedCandidate.confidence_factors).map(
                      ([key, val]) => (
                        <span
                          key={key}
                          className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-surface-card border border-border-default text-text-secondary"
                        >
                          {key}: {typeof val === "number" ? val.toFixed(2) : String(val)}
                        </span>
                      )
                    )}
                  </div>
                </div>
              )}

              {/* Explicit Evidence Chain */}
              {selectedCandidate.evidence_chain.length > 0 && (
                <div className="space-y-2">
                  <div className="text-[10px] font-mono uppercase tracking-wider text-text-muted flex items-center gap-1">
                    <Sparkles className="w-3 h-3 text-accent" />
                    Inspectable Reasoning Chain
                  </div>
                  <div className="space-y-1.5">
                    {selectedCandidate.evidence_chain.map((step) => {
                      const badge = getChainStepBadge(step.step_kind);
                      return (
                        <div
                          key={`${step.step_order}-${step.step_kind}`}
                          className="p-2 rounded border border-border-default bg-surface-card text-[11px] space-y-1"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span
                              className={cn(
                                "px-1.5 py-0.5 rounded text-[10px] font-mono border",
                                badge.className
                              )}
                            >
                              #{step.step_order} • {badge.label}
                            </span>
                            {step.rule_id && (
                              <span className="text-[10px] font-mono text-text-muted">
                                {step.rule_id}
                              </span>
                            )}
                          </div>
                          <p className="text-text-secondary leading-snug">
                            {step.statement}
                          </p>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Contradicting Signals (Highlighted explicitly if any) */}
              {contradictingItems.length > 0 && (
                <div className="p-2.5 rounded border border-rose-500/30 bg-rose-500/5 space-y-1.5">
                  <div className="text-[11px] font-semibold text-rose-300 flex items-center gap-1.5">
                    <ShieldAlert className="w-3.5 h-3.5" />
                    Contradicting Evidence ({contradictingItems.length})
                  </div>
                  <div className="space-y-1.5">
                    {contradictingItems.map((ev) => (
                      <div
                        key={ev.id}
                        className="p-2 rounded border border-rose-500/20 bg-surface-card text-[11px] space-y-0.5"
                      >
                        <div className="font-semibold text-rose-200 flex items-center justify-between gap-2">
                          <span>{ev.evidence_title}</span>
                          <span className="text-[10px] font-mono text-rose-300">
                            {ev.source_engine}
                          </span>
                        </div>
                        <p className="text-text-secondary">{ev.explanation}</p>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Supporting Evidence Items */}
              <div className="space-y-2">
                <div className="text-[10px] font-mono uppercase tracking-wider text-text-muted flex items-center gap-1">
                  <CheckCircle2 className="w-3 h-3 text-emerald-400" />
                  Supporting Evidence ({supportingItems.length})
                </div>
                <div className="space-y-1.5">
                  {supportingItems.map((ev) => {
                    const dest = getEngineDestination(ev.source_engine);
                    return (
                      <div
                        key={ev.id}
                        className="p-2 rounded border border-border-default bg-surface-card text-[11px] space-y-1"
                      >
                        <div className="flex items-start justify-between gap-2">
                          <div className="space-y-0.5 min-w-0">
                            <div className="flex items-center gap-1.5 flex-wrap">
                              <span className="px-1.5 py-0.5 rounded text-[10px] font-mono bg-surface-elevated border border-border-default text-text-secondary">
                                {ev.source_engine}
                              </span>
                              <span className="px-1.5 py-0.5 rounded text-[10px] font-mono bg-indigo-500/10 border border-indigo-500/30 text-indigo-300">
                                {ev.evidence_role}
                              </span>
                              {!ev.is_independent && (
                                <span className="px-1.5 py-0.5 rounded text-[10px] font-mono bg-zinc-500/10 border border-zinc-500/30 text-zinc-400">
                                  corroborated (deduped)
                                </span>
                              )}
                            </div>
                            <div className="font-semibold text-text-primary">
                              {ev.evidence_title}
                            </div>
                          </div>
                          {dest && onNavigateDestination && (
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() =>
                                onNavigateDestination({
                                  tab: dest.tab,
                                  detailSubTab: dest.detailSubTab,
                                  repositoryId,
                                })
                              }
                            >
                              View <ExternalLink className="w-3 h-3 ml-1" />
                            </Button>
                          )}
                        </div>
                        <p className="text-text-secondary">{ev.explanation}</p>
                        {ev.entity_display_name && (
                          <div className="text-[10px] font-mono text-text-muted">
                            Entity: {ev.entity_display_name} ({ev.entity_type})
                            {ev.location?.file_path ? ` • ${ev.location.file_path}` : ""}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Alternative Hypotheses */}
              {selectedCandidate.alternative_hypotheses.length > 0 && (
                <div className="space-y-1.5">
                  <div className="text-[10px] font-mono uppercase tracking-wider text-text-muted flex items-center gap-1">
                    <HelpCircle className="w-3 h-3 text-amber-400" />
                    Competing Alternative Hypotheses
                  </div>
                  <div className="space-y-1.5">
                    {selectedCandidate.alternative_hypotheses.map((alt) => (
                      <div
                        key={alt.hypothesis_id}
                        className="p-2 rounded border border-border-default bg-surface-card text-[11px] space-y-1"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold text-text-primary">
                            {alt.title}
                          </span>
                          <span className="px-1.5 py-0.5 rounded text-[10px] font-mono bg-amber-500/10 border border-amber-500/30 text-amber-300">
                            {alt.relative_support}
                          </span>
                        </div>
                        <p className="text-text-secondary">{alt.description}</p>
                        <div className="text-[10px] font-mono text-text-muted">
                          Distinguishing check: {alt.distinguishing_evidence_needed}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Causal Evidence Graph (Strict separation of verified vs association vs hypothesized) */}
              {selectedCandidate.causal_graph && (
                <div className="space-y-2">
                  <div className="flex items-center justify-between gap-2">
                    <div className="text-[10px] font-mono uppercase tracking-wider text-text-muted flex items-center gap-1">
                      <GitFork className="w-3 h-3 text-accent" />
                      Causal Evidence Graph (Verified vs Hypothesized)
                    </div>
                    <span className="text-[10px] font-mono text-text-muted">
                      depth &lt;= {selectedCandidate.causal_graph.traversal_depth_limit}
                      {selectedCandidate.causal_graph.truncated ? " (truncated)" : ""}
                    </span>
                  </div>

                  <div className="grid grid-cols-1 gap-2 text-[11px]">
                    {selectedCandidate.causal_graph.verified_relationships.length > 0 && (
                      <div className="p-2 rounded border border-emerald-500/30 bg-emerald-500/5 space-y-1">
                        <div className="text-[10px] font-mono font-semibold text-emerald-300">
                          Verified Structural Relationships (
                          {selectedCandidate.causal_graph.verified_relationships.length})
                        </div>
                        {selectedCandidate.causal_graph.verified_relationships.map(
                          (edge, idx) => (
                            <div
                              key={`ver-${idx}`}
                              className="text-text-secondary font-mono text-[10px]"
                            >
                              {nodeLabelById.get(edge.source_node_id) ??
                                edge.source_node_id}{" "}
                              —[{edge.relationship_type}]→{" "}
                              {nodeLabelById.get(edge.target_node_id) ??
                                edge.target_node_id}
                            </div>
                          )
                        )}
                      </div>
                    )}

                    {selectedCandidate.causal_graph.evidence_associations.length > 0 && (
                      <div className="p-2 rounded border border-indigo-500/30 bg-indigo-500/5 space-y-1">
                        <div className="text-[10px] font-mono font-semibold text-indigo-300">
                          Evidence Associations (
                          {selectedCandidate.causal_graph.evidence_associations.length})
                        </div>
                        {selectedCandidate.causal_graph.evidence_associations.map(
                          (edge, idx) => (
                            <div
                              key={`assoc-${idx}`}
                              className="text-text-secondary font-mono text-[10px]"
                            >
                              {nodeLabelById.get(edge.source_node_id) ??
                                edge.source_node_id}{" "}
                              —[{edge.relationship_type}]→{" "}
                              {nodeLabelById.get(edge.target_node_id) ??
                                edge.target_node_id}
                            </div>
                          )
                        )}
                      </div>
                    )}

                    {selectedCandidate.causal_graph.hypothesized_causal_relationships
                      .length > 0 && (
                      <div className="p-2 rounded border border-dashed border-amber-500/40 bg-amber-500/5 space-y-1">
                        <div className="text-[10px] font-mono font-semibold text-amber-300">
                          Hypothesized Causal Edges — Unconfirmed (
                          {
                            selectedCandidate.causal_graph
                              .hypothesized_causal_relationships.length
                          }
                          )
                        </div>
                        {selectedCandidate.causal_graph.hypothesized_causal_relationships.map(
                          (edge, idx) => (
                            <div
                              key={`hyp-${idx}`}
                              className="text-text-secondary font-mono text-[10px]"
                            >
                              {nodeLabelById.get(edge.source_node_id) ??
                                edge.source_node_id}{" "}
                              - -[{edge.relationship_type}]- -&gt;{" "}
                              {nodeLabelById.get(edge.target_node_id) ??
                                edge.target_node_id}
                            </div>
                          )
                        )}
                      </div>
                    )}
                  </div>
                </div>
              )}

              {/* Missing Evidence & Explicit Limitations */}
              <div className="space-y-2">
                {selectedCandidate.missing_evidence.length > 0 && (
                  <div className="p-2.5 rounded border border-amber-500/30 bg-amber-500/5 text-[11px] text-amber-200 space-y-1">
                    <div className="font-semibold flex items-center gap-1.5">
                      <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                      Missing Evidence Gaps
                    </div>
                    <ul className="list-disc pl-4 space-y-0.5 text-amber-100/90">
                      {selectedCandidate.missing_evidence.map((gap, idx) => (
                        <li key={idx}>{gap}</li>
                      ))}
                    </ul>
                  </div>
                )}

                <div className="p-2 rounded border border-border-default bg-surface-card text-[11px] text-text-muted flex items-start gap-2">
                  <Info className="w-3.5 h-3.5 shrink-0 mt-0.5 text-text-secondary" />
                  <span>{selectedCandidate.limitations}</span>
                </div>
              </div>
            </div>
          )}
        </div>
      )}
    </Card>
  );
};
