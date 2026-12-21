import React, { useCallback, useEffect, useState } from "react";
import {
  ChevronRight,
  ExternalLink,
  Filter,
  GitCompare,
  Info,
  ShieldCheck,
} from "lucide-react";
import {
  CorrelationGroup,
  CorrelationSummary,
  formatCorrelationTypeLabel,
} from "../../types/correlation";
import { NavigationTab } from "../../types/navigation";
import { intelligenceService } from "../../services/intelligenceService";
import { Card } from "../common/Card";
import { Button } from "../common/Button";
import { cn } from "../../lib/utils";
import { RepositoryDetailTab } from "../repository/RepositoryDetailView";

export interface CorrelationPanelProps {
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

function getConfidenceStyle(tier: string, isContextual: boolean) {
  if (isContextual) {
    return "bg-zinc-500/10 text-zinc-300 border-zinc-500/30";
  }
  switch (tier) {
    case "high":
      return "bg-emerald-500/10 text-emerald-300 border-emerald-500/30";
    case "medium":
      return "bg-amber-500/10 text-amber-300 border-amber-500/30";
    default:
      return "bg-surface-elevated text-text-secondary border-border-default";
  }
}

export const CorrelationPanel: React.FC<CorrelationPanelProps> = ({
  repositoryId,
  runId,
  onNavigateDestination,
}) => {
  const [items, setItems] = useState<CorrelationGroup[]>([]);
  const [summary, setSummary] = useState<CorrelationSummary | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const [typeFilter, setTypeFilter] = useState<string>("");
  const [engineFilter, setEngineFilter] = useState<string>("");
  const [minConfidence, setMinConfidence] = useState<string>("");
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const loadCorrelations = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const minConfVal = minConfidence ? Number(minConfidence) : undefined;
      const resp = await intelligenceService.listRunCorrelations(runId, {
        correlationType: typeFilter || undefined,
        sourceEngine: engineFilter || undefined,
        minConfidence: Number.isFinite(minConfVal) ? minConfVal : undefined,
        status: "active",
        page: 1,
        pageSize: 25,
      });
      setItems(resp.items || []);
      setSummary(resp.summary || null);
      setSelectedId((prev) =>
        prev && resp.items.some((g) => g.id === prev)
          ? prev
          : resp.items[0]?.id ?? null
      );
    } catch (err: unknown) {
      setError(
        err instanceof Error ? err.message : "Failed to load cross-engine correlations."
      );
    } finally {
      setLoading(false);
    }
  }, [runId, typeFilter, engineFilter, minConfidence]);

  useEffect(() => {
    void loadCorrelations();
  }, [loadCorrelations]);

  const selectedGroup = items.find((g) => g.id === selectedId) || null;

  return (
    <Card padding="md" className="bg-surface-card border-border-default space-y-4">
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold text-text-primary flex items-center gap-2">
            <GitCompare className="w-4 h-4 text-accent" />
            Cross-Engine Correlations
          </h3>
          <p className="text-xs text-text-muted mt-0.5">
            Deterministic evidence-backed relationships across engines. Correlations show verified links, not shared root-cause proof.
          </p>
        </div>

        {summary && (
          <div className="flex items-center gap-2 flex-wrap text-[11px] font-mono">
            <span className="px-2 py-0.5 rounded bg-surface-base border border-border-default text-text-secondary">
              Active: {summary.active_groups}
            </span>
            <span className="px-2 py-0.5 rounded bg-emerald-500/10 border border-emerald-500/30 text-emerald-300">
              Verified Links: {summary.strong_groups}
            </span>
            <span className="px-2 py-0.5 rounded bg-zinc-500/10 border border-zinc-500/30 text-zinc-300">
              Contextual: {summary.contextual_groups}
            </span>
          </div>
        )}
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-2 pt-1">
        <span className="text-[11px] font-mono text-text-muted flex items-center gap-1">
          <Filter className="w-3 h-3" />
          Filter:
        </span>
        <select
          aria-label="Filter by correlation type"
          value={typeFilter}
          onChange={(e) => setTypeFilter(e.target.value)}
          className="bg-surface-base border border-border-default rounded px-2 py-1 text-xs font-mono text-text-primary focus:outline-hidden"
        >
          <option value="">All Correlation Types</option>
          <option value="exact_entity">Exact Entity Match</option>
          <option value="dependency_to_source">Dependency to Source</option>
          <option value="architecture_to_code">Architecture to Code</option>
          <option value="cross_engine">Cross-Engine Verified</option>
          <option value="contextual_file_association">Contextual Proximity</option>
        </select>

        <select
          aria-label="Filter by source engine"
          value={engineFilter}
          onChange={(e) => setEngineFilter(e.target.value)}
          className="bg-surface-base border border-border-default rounded px-2 py-1 text-xs font-mono text-text-primary focus:outline-hidden"
        >
          <option value="">All Engines</option>
          <option value="static_analysis">Static Analysis</option>
          <option value="dependency_analysis">Dependency Analysis</option>
          <option value="architecture_analysis">Architecture Analysis</option>
          <option value="code_indexing">Code Indexing</option>
          <option value="codebase_health">Codebase Health</option>
          <option value="cicd_audit">CI/CD Audit</option>
        </select>

        <select
          aria-label="Filter by minimum confidence"
          value={minConfidence}
          onChange={(e) => setMinConfidence(e.target.value)}
          className="bg-surface-base border border-border-default rounded px-2 py-1 text-xs font-mono text-text-primary focus:outline-hidden"
        >
          <option value="">Any Confidence</option>
          <option value="0.75">High (&gt;= 0.75)</option>
          <option value="0.50">Medium+ (&gt;= 0.50)</option>
        </select>

        {(typeFilter || engineFilter || minConfidence) && (
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              setTypeFilter("");
              setEngineFilter("");
              setMinConfidence("");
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
          Evaluating snapshot correlations...
        </div>
      ) : items.length === 0 ? (
        <div className="text-xs text-text-muted py-3 border border-dashed border-border-default rounded-md px-3">
          No persisted cross-engine correlation groups match the current filters for this snapshot.
        </div>
      ) : (
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-4">
          {/* Correlation Group List */}
          <div className="xl:col-span-6 space-y-2">
            {items.map((group) => {
              const isSelected = group.id === selectedGroup?.id;
              return (
                <button
                  key={group.id}
                  type="button"
                  onClick={() => setSelectedId(group.id)}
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
                      <span className="truncate">{group.title}</span>
                    </div>
                    <span
                      className={cn(
                        "px-1.5 py-0.5 rounded text-[10px] font-mono border shrink-0",
                        getConfidenceStyle(group.confidence_tier, group.is_contextual)
                      )}
                    >
                      {group.is_contextual ? "Contextual" : group.confidence_tier.toUpperCase()} •{" "}
                      {Math.round(group.confidence * 100)}%
                    </span>
                  </div>

                  <p className="text-[11px] text-text-secondary line-clamp-2 pl-5">
                    {group.explanation}
                  </p>

                  <div className="flex items-center gap-2 flex-wrap pl-5 text-[10px] font-mono text-text-muted">
                    <span className="text-accent">{formatCorrelationTypeLabel(group.correlation_type)}</span>
                    <span>•</span>
                    <span>{group.rule_id}</span>
                    <span>•</span>
                    <span>{group.evidence_count} evidence</span>
                    <span>•</span>
                    <span>{group.source_engines.join(", ")}</span>
                  </div>
                </button>
              );
            })}
          </div>

          {/* Correlation Detail Inspector */}
          {selectedGroup && (
            <div className="xl:col-span-6 p-3.5 rounded-lg border border-border-default bg-surface-base space-y-3">
              <div className="flex items-start justify-between gap-2 border-b border-border-default pb-2.5">
                <div>
                  <div className="text-xs font-semibold text-text-primary flex items-center gap-1.5">
                    <ShieldCheck className="w-4 h-4 text-accent" />
                    {selectedGroup.title}
                  </div>
                  <div className="text-[11px] font-mono text-text-muted mt-0.5">
                    Rule {selectedGroup.rule_id} (v{selectedGroup.rule_version}) •{" "}
                    {selectedGroup.confidence_method}
                  </div>
                </div>
                <span
                  className={cn(
                    "px-2 py-0.5 rounded text-[11px] font-mono border shrink-0",
                    getConfidenceStyle(selectedGroup.confidence_tier, selectedGroup.is_contextual)
                  )}
                >
                  Score {selectedGroup.confidence.toFixed(2)}
                </span>
              </div>

              <div className="space-y-1.5 text-xs">
                <div className="text-text-primary">{selectedGroup.explanation}</div>
                <div className="p-2 rounded bg-amber-500/10 border border-amber-500/30 text-[11px] text-amber-200 flex items-start gap-1.5">
                  <Info className="w-3.5 h-3.5 shrink-0 mt-0.5 text-amber-400" />
                  <span>{selectedGroup.limitations}</span>
                </div>
              </div>

              {/* Confidence Factors */}
              {Object.keys(selectedGroup.confidence_factors || {}).length > 0 && (
                <div className="space-y-1">
                  <div className="text-[11px] font-mono text-text-muted uppercase">
                    Confidence Factor Breakdown
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-3 gap-1.5 text-[11px] font-mono">
                    {Object.entries(selectedGroup.confidence_factors).map(([k, v]) => (
                      <div
                        key={k}
                        className="px-2 py-1 rounded bg-surface-card border border-border-default flex items-center justify-between gap-1"
                      >
                        <span className="text-text-muted truncate">{k.replace(/_/g, " ")}</span>
                        <span className="text-text-primary">{Number(v).toFixed(2)}</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Memberships */}
              <div className="space-y-1.5">
                <div className="text-[11px] font-mono text-text-muted uppercase">
                  Supporting Evidence &amp; Entity Links ({selectedGroup.memberships.length})
                </div>
                <div className="space-y-1.5 max-h-64 overflow-y-auto pr-1">
                  {selectedGroup.memberships.map((m) => {
                    const dest = getEngineDestination(m.source_engine);
                    return (
                      <div
                        key={m.id}
                        className="p-2 rounded border border-border-default bg-surface-card text-[11px] space-y-1"
                      >
                        <div className="flex items-center justify-between gap-2 flex-wrap">
                          <span className="font-mono font-semibold text-text-primary">
                            {m.evidence_title}
                          </span>
                          <span className="px-1.5 py-0.5 rounded bg-surface-elevated border border-border-default font-mono text-[10px] text-accent">
                            {m.relationship_role}
                          </span>
                        </div>
                        <div className="text-text-secondary">{m.relationship_explanation}</div>
                        <div className="flex items-center justify-between gap-2 font-mono text-[10px] text-text-muted">
                          <span>
                            {m.source_engine} • {m.entity_type}: {m.entity_display_name}
                            {m.location?.file_path
                              ? ` (${m.location.file_path}${m.location.start_line ? `:${m.location.start_line}` : ""})`
                              : ""}
                          </span>
                          {dest && onNavigateDestination && (
                            <button
                              type="button"
                              onClick={() =>
                                onNavigateDestination({
                                  ...dest,
                                  repositoryId,
                                })
                              }
                              className="text-accent hover:underline flex items-center gap-0.5 cursor-pointer shrink-0"
                            >
                              <span>Inspect</span>
                              <ExternalLink className="w-2.5 h-2.5" />
                            </button>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            </div>
          )}
        </div>
      )}
    </Card>
  );
};
