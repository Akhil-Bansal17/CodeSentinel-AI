import React, { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ChevronRight,
  Filter,
  Flame,
  GitBranch,
  Info,
  Layers,
  ShieldAlert,
} from "lucide-react";
import {
  formatImpactClassificationLabel,
  formatRelationshipClassLabel,
  ImpactAnalysis,
  ImpactSummary,
  RiskAssessment,
  RiskSummary,
} from "../../types/impactRisk";
import {
  formatCandidateTypeLabel,
  formatVerificationStatusLabel,
} from "../../types/rootCause";
import { intelligenceService } from "../../services/intelligenceService";
import { Card } from "../common/Card";
import { Button } from "../common/Button";
import { cn } from "../../lib/utils";

export interface ImpactRiskPanelProps {
  repositoryId: string;
  runId: string;
}

function getRiskTierStyle(tier: string): string {
  switch (tier) {
    case "critical":
      return "bg-rose-500/15 text-rose-300 border-rose-500/40";
    case "high":
      return "bg-amber-500/15 text-amber-300 border-amber-500/40";
    case "medium":
      return "bg-indigo-500/15 text-indigo-300 border-indigo-500/35";
    case "low":
      return "bg-emerald-500/10 text-emerald-300 border-emerald-500/30";
    case "unassessed":
    default:
      return "bg-zinc-500/15 text-zinc-300 border-zinc-500/35";
  }
}

function getConfidenceBadgeStyle(tier: string): string {
  switch (tier) {
    case "high":
      return "bg-emerald-500/10 text-emerald-300 border-emerald-500/30";
    case "moderate":
      return "bg-amber-500/10 text-amber-300 border-amber-500/30";
    default:
      return "bg-zinc-500/10 text-zinc-300 border-zinc-500/30";
  }
}

function getRelBadgeStyle(rel: string): string {
  switch (rel) {
    case "verified_relationship":
      return "bg-emerald-500/10 text-emerald-300 border-emerald-500/30";
    case "evidence_supported":
      return "bg-indigo-500/10 text-indigo-300 border-indigo-500/30";
    case "inferred_impact":
      return "bg-amber-500/10 text-amber-300 border-amber-500/30";
    default:
      return "bg-zinc-500/10 text-zinc-300 border-zinc-500/30";
  }
}

export const ImpactRiskPanel: React.FC<ImpactRiskPanelProps> = ({ runId }) => {
  const [activeTab, setActiveTab] = useState<"risk" | "impact">("risk");

  // Risk state
  const [risks, setRisks] = useState<RiskAssessment[]>([]);
  const [riskSummary, setRiskSummary] = useState<RiskSummary | null>(null);
  const [riskLoading, setRiskLoading] = useState<boolean>(false);
  const [riskError, setRiskError] = useState<string | null>(null);
  const [tierFilter, setTierFilter] = useState<string>("");
  const [riskVerifFilter, setRiskVerifFilter] = useState<string>("");
  const [riskTypeFilter, setRiskTypeFilter] = useState<string>("");
  const [selectedRiskId, setSelectedRiskId] = useState<string | null>(null);

  // Impact state
  const [impacts, setImpacts] = useState<ImpactAnalysis[]>([]);
  const [impactSummary, setImpactSummary] = useState<ImpactSummary | null>(null);
  const [impactLoading, setImpactLoading] = useState<boolean>(false);
  const [impactError, setImpactError] = useState<string | null>(null);
  const [classFilter, setClassFilter] = useState<string>("");
  const [entityTypeFilter, setEntityTypeFilter] = useState<string>("");
  const [selectedImpactId, setSelectedImpactId] = useState<string | null>(null);

  const loadRisks = useCallback(async () => {
    setRiskLoading(true);
    setRiskError(null);
    try {
      const resp = await intelligenceService.listRunRisks(runId, {
        riskTier: tierFilter || undefined,
        verificationStatus: riskVerifFilter || undefined,
        candidateType: riskTypeFilter || undefined,
        page: 1,
        pageSize: 25,
      });
      setRisks(resp.items || []);
      setRiskSummary(resp.summary || null);
      setSelectedRiskId((prev) =>
        prev && resp.items.some((r) => r.id === prev)
          ? prev
          : resp.items[0]?.id ?? null
      );
    } catch (err) {
      setRiskError(err instanceof Error ? err.message : "Failed to load risk assessments");
    } finally {
      setRiskLoading(false);
    }
  }, [runId, tierFilter, riskVerifFilter, riskTypeFilter]);

  const loadImpacts = useCallback(async () => {
    setImpactLoading(true);
    setImpactError(null);
    try {
      const resp = await intelligenceService.listRunImpacts(runId, {
        impactClassification: classFilter || undefined,
        entityType: entityTypeFilter || undefined,
        page: 1,
        pageSize: 25,
      });
      setImpacts(resp.items || []);
      setImpactSummary(resp.summary || null);
      setSelectedImpactId((prev) =>
        prev && resp.items.some((i) => i.id === prev)
          ? prev
          : resp.items[0]?.id ?? null
      );
    } catch (err) {
      setImpactError(err instanceof Error ? err.message : "Failed to load impact analyses");
    } finally {
      setImpactLoading(false);
    }
  }, [runId, classFilter, entityTypeFilter]);

  useEffect(() => {
    loadRisks();
  }, [loadRisks]);

  useEffect(() => {
    loadImpacts();
  }, [loadImpacts]);

  const selectedRisk = useMemo(
    () => risks.find((r) => r.id === selectedRiskId) ?? risks[0] ?? null,
    [risks, selectedRiskId]
  );

  const selectedImpact = useMemo(
    () => impacts.find((i) => i.id === selectedImpactId) ?? impacts[0] ?? null,
    [impacts, selectedImpactId]
  );

  return (
    <Card padding="md" className="bg-surface-card border-border-default space-y-4">
      {/* Header & Mode Switch */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
        <div>
          <h3 className="text-sm font-semibold text-text-primary flex items-center gap-2">
            <Flame className="w-4 h-4 text-accent" />
            Impact Analysis & Risk Prioritization
          </h3>
          <p className="text-xs text-text-muted mt-0.5">
            Bounded blast-radius reachability kept distinct from deterministic priority ordering and epistemic confidence.
          </p>
        </div>

        <div className="inline-flex rounded-md border border-border-default bg-surface-base p-0.5 shrink-0">
          <button
            type="button"
            onClick={() => setActiveTab("risk")}
            className={cn(
              "px-3 py-1 rounded text-xs font-mono transition-colors cursor-pointer",
              activeTab === "risk"
                ? "bg-accent text-white"
                : "text-text-secondary hover:text-text-primary"
            )}
          >
            Prioritized Risks ({riskSummary?.active_assessments ?? risks.length})
          </button>
          <button
            type="button"
            onClick={() => setActiveTab("impact")}
            className={cn(
              "px-3 py-1 rounded text-xs font-mono transition-colors cursor-pointer",
              activeTab === "impact"
                ? "bg-accent text-white"
                : "text-text-secondary hover:text-text-primary"
            )}
          >
            Impact & Blast Radius ({impactSummary?.active_analyses ?? impacts.length})
          </button>
        </div>
      </div>

      {/* Summary Strip */}
      {activeTab === "risk" && riskSummary && (
        <div className="flex flex-wrap items-center gap-2 text-[11px] font-mono">
          <span className="px-2 py-0.5 rounded bg-surface-base border border-border-default text-text-secondary">
            {riskSummary.active_assessments} assessed
          </span>
          {(riskSummary.by_risk_tier?.critical ?? 0) > 0 && (
            <span className="px-2 py-0.5 rounded bg-rose-500/10 border border-rose-500/30 text-rose-300">
              {riskSummary.by_risk_tier.critical} critical
            </span>
          )}
          {(riskSummary.by_risk_tier?.high ?? 0) > 0 && (
            <span className="px-2 py-0.5 rounded bg-amber-500/10 border border-amber-500/30 text-amber-300">
              {riskSummary.by_risk_tier.high} high
            </span>
          )}
          {(riskSummary.by_risk_tier?.unassessed ?? 0) > 0 && (
            <span className="px-2 py-0.5 rounded bg-zinc-500/10 border border-zinc-500/30 text-zinc-300">
              {riskSummary.by_risk_tier.unassessed} unassessed
            </span>
          )}
        </div>
      )}

      {activeTab === "impact" && impactSummary && (
        <div className="flex flex-wrap items-center gap-2 text-[11px] font-mono">
          <span className="px-2 py-0.5 rounded bg-surface-base border border-border-default text-text-secondary">
            {impactSummary.active_analyses} analyses
          </span>
          <span className="px-2 py-0.5 rounded bg-emerald-500/10 border border-emerald-500/30 text-emerald-300">
            Direct entities: {impactSummary.total_direct_entities}
          </span>
          <span className="px-2 py-0.5 rounded bg-indigo-500/10 border border-indigo-500/30 text-indigo-300">
            Indirect reachable: {impactSummary.total_indirect_entities}
          </span>
        </div>
      )}

      {/* ==================== RISK PRIORITIZATION VIEW ==================== */}
      {activeTab === "risk" && (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[11px] font-mono text-text-muted flex items-center gap-1 mr-1">
              <Filter className="w-3.5 h-3.5" />
              Filter:
            </span>
            <select
              aria-label="Filter by risk tier"
              value={tierFilter}
              onChange={(e) => setTierFilter(e.target.value)}
              className="bg-surface-base border border-border-default rounded px-2 py-1 text-xs font-mono text-text-primary focus:outline-hidden"
            >
              <option value="">All Risk Tiers</option>
              <option value="critical">Critical</option>
              <option value="high">High</option>
              <option value="medium">Medium</option>
              <option value="low">Low</option>
              <option value="unassessed">Unassessed</option>
            </select>

            <select
              aria-label="Filter risks by verification status"
              value={riskVerifFilter}
              onChange={(e) => setRiskVerifFilter(e.target.value)}
              className="bg-surface-base border border-border-default rounded px-2 py-1 text-xs font-mono text-text-primary focus:outline-hidden"
            >
              <option value="">All Verification States</option>
              <option value="independently_verified">Independently Verified</option>
              <option value="evidence_supported">Evidence Supported</option>
              <option value="partially_verified">Partially Verified</option>
              <option value="contradicted">Contradicted</option>
              <option value="unverified">Unverified</option>
            </select>

            <select
              aria-label="Filter risks by candidate type"
              value={riskTypeFilter}
              onChange={(e) => setRiskTypeFilter(e.target.value)}
              className="bg-surface-base border border-border-default rounded px-2 py-1 text-xs font-mono text-text-primary focus:outline-hidden"
            >
              <option value="">All Candidate Types</option>
              <option value="dependency_origin">Dependency Origin</option>
              <option value="architectural_dependency">Architectural Dependency</option>
              <option value="shared_symbol_defect_cluster">Shared Symbol Cluster</option>
              <option value="cross_engine_failure_chain">Cross-Engine Failure Chain</option>
              <option value="insufficient_evidence_gap">Insufficient Evidence Gap</option>
            </select>

            {(tierFilter || riskVerifFilter || riskTypeFilter) && (
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  setTierFilter("");
                  setRiskVerifFilter("");
                  setRiskTypeFilter("");
                }}
              >
                Reset
              </Button>
            )}
          </div>

          {riskError && (
            <div className="p-2.5 rounded border border-rose-500/30 bg-rose-500/10 text-xs text-rose-300">
              {riskError}
            </div>
          )}

          {riskLoading && risks.length === 0 ? (
            <div className="text-xs font-mono text-text-muted py-4">
              Prioritizing snapshot engineering risks...
            </div>
          ) : risks.length === 0 ? (
            <div className="text-xs text-text-muted py-3 border border-dashed border-border-default rounded-md px-3">
              No risk assessments match the current filters for this snapshot.
            </div>
          ) : (
            <div className="grid grid-cols-1 xl:grid-cols-12 gap-4">
              {/* Ranked Queue */}
              <div className="xl:col-span-5 space-y-2">
                {risks.map((risk) => {
                  const isSelected = risk.id === selectedRisk?.id;
                  return (
                    <button
                      key={risk.id}
                      type="button"
                      onClick={() => setSelectedRiskId(risk.id)}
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
                          <span className="font-mono text-text-muted">#{risk.priority_rank}</span>
                          <span className="truncate">{risk.title}</span>
                        </div>
                        <span
                          className={cn(
                            "px-1.5 py-0.5 rounded text-[10px] font-mono border shrink-0 uppercase",
                            getRiskTierStyle(risk.risk_tier)
                          )}
                        >
                          {risk.risk_tier}
                        </span>
                      </div>

                      <div className="flex flex-wrap items-center gap-1.5 pl-5 text-[10px] font-mono">
                        <span
                          className={cn(
                            "px-1.5 py-0.5 rounded border",
                            getConfidenceBadgeStyle(risk.confidence_tier)
                          )}
                        >
                          Conf: {risk.risk_confidence_score.toFixed(2)} ({risk.confidence_tier})
                        </span>
                        <span className="px-1.5 py-0.5 rounded bg-surface-elevated border border-border-default text-text-secondary">
                          {formatVerificationStatusLabel(risk.verification_status)}
                        </span>
                        <span className="text-text-muted">
                          {risk.risk_magnitude_score !== null
                            ? `Mag: ${risk.risk_magnitude_score.toFixed(2)}`
                            : "Mag: Unassessed"}
                        </span>
                      </div>
                    </button>
                  );
                })}
              </div>

              {/* Risk Detail */}
              {selectedRisk && (
                <div className="xl:col-span-7 p-3.5 rounded-lg border border-border-default bg-surface-base space-y-4">
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="text-[11px] font-mono text-text-muted">
                        Priority #{selectedRisk.priority_rank} • {formatCandidateTypeLabel(selectedRisk.candidate_type)} •{" "}
                        {selectedRisk.methodology_version}
                      </div>
                      <h4 className="text-xs font-semibold text-text-primary mt-0.5">
                        {selectedRisk.title}
                      </h4>
                    </div>
                    <span
                      className={cn(
                        "px-2 py-0.5 rounded text-[10px] font-mono border uppercase shrink-0",
                        getRiskTierStyle(selectedRisk.risk_tier)
                      )}
                    >
                      {selectedRisk.risk_tier}
                    </span>
                  </div>

                  <p className="text-xs text-text-secondary leading-relaxed">
                    {selectedRisk.explanation}
                  </p>

                  {/* Linked Impact Snapshot Summary */}
                  {selectedRisk.impact_summary && (
                    <div className="p-2.5 rounded border border-border-default bg-surface-card text-[11px] flex flex-wrap items-center justify-between gap-2">
                      <span className="font-mono text-text-secondary">
                        Linked Blast Radius ({formatImpactClassificationLabel(selectedRisk.impact_summary.primary_classification)}):{" "}
                        {selectedRisk.impact_summary.direct_entity_count} direct,{" "}
                        {selectedRisk.impact_summary.indirect_entity_count} indirect reachable,{" "}
                        depth &lt;= {selectedRisk.impact_summary.max_propagation_depth}
                      </span>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => {
                          if (selectedRisk.impact_analysis_id) {
                            setSelectedImpactId(selectedRisk.impact_analysis_id);
                          }
                          setActiveTab("impact");
                        }}
                      >
                        Inspect Impact
                      </Button>
                    </div>
                  )}

                  {/* Contributing Risk Factors Breakdown */}
                  <div className="space-y-1.5">
                    <div className="text-[10px] font-mono uppercase tracking-wider text-text-muted">
                      Contributing Factors & Evidence Transparency
                    </div>
                    <div className="space-y-1.5">
                      {selectedRisk.contributing_factors.map((f) => (
                        <div
                          key={f.factor_id}
                          className="p-2 rounded border border-border-default bg-surface-card text-[11px] space-y-1"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-semibold text-text-primary">{f.label}</span>
                            <div className="flex items-center gap-1.5 font-mono text-[10px]">
                              <span
                                className={cn(
                                  "px-1.5 py-0.5 rounded border",
                                  f.is_known
                                    ? "bg-indigo-500/10 text-indigo-300 border-indigo-500/30"
                                    : "bg-zinc-500/10 text-zinc-400 border-zinc-500/30"
                                )}
                              >
                                {f.is_known ? `contrib ${f.contribution >= 0 ? "+" : ""}${f.contribution.toFixed(2)}` : "UNKNOWN"}
                              </span>
                            </div>
                          </div>
                          <div className="text-[10px] font-mono text-text-muted">
                            Value: {f.raw_value} • Weight: {f.weight.toFixed(2)} • Source: {f.source}
                          </div>
                          <p className="text-text-secondary">{f.explanation}</p>
                        </div>
                      ))}
                    </div>
                  </div>

                  {/* Contradictions */}
                  {selectedRisk.contradicting_evidence_ids.length > 0 && (
                    <div className="p-2.5 rounded border border-rose-500/30 bg-rose-500/5 text-[11px] text-rose-200 flex items-center gap-2">
                      <ShieldAlert className="w-3.5 h-3.5 shrink-0 text-rose-300" />
                      <span>
                        {selectedRisk.contradicting_evidence_ids.length} contradicting evidence record(s) penalized priority and lowered certainty.
                      </span>
                    </div>
                  )}

                  {/* Missing Information */}
                  {selectedRisk.missing_information.length > 0 && (
                    <div className="p-2.5 rounded border border-amber-500/30 bg-amber-500/5 text-[11px] text-amber-200 space-y-1">
                      <div className="font-semibold flex items-center gap-1.5">
                        <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                        Uncertainty & Missing Information
                      </div>
                      <ul className="list-disc pl-4 space-y-0.5 text-amber-100/90">
                        {selectedRisk.missing_information.map((m, idx) => (
                          <li key={idx}>{m}</li>
                        ))}
                      </ul>
                    </div>
                  )}

                  <div className="p-2 rounded border border-border-default bg-surface-card text-[11px] text-text-muted flex items-start gap-2">
                    <Info className="w-3.5 h-3.5 shrink-0 mt-0.5 text-text-secondary" />
                    <span>{selectedRisk.limitations}</span>
                  </div>
                </div>
              )}
            </div>
          )}
        </>
      )}

      {/* ==================== IMPACT & BLAST RADIUS VIEW ==================== */}
      {activeTab === "impact" && (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[11px] font-mono text-text-muted flex items-center gap-1 mr-1">
              <Filter className="w-3.5 h-3.5" />
              Filter:
            </span>
            <select
              aria-label="Filter by impact classification"
              value={classFilter}
              onChange={(e) => setClassFilter(e.target.value)}
              className="bg-surface-base border border-border-default rounded px-2 py-1 text-xs font-mono text-text-primary focus:outline-hidden"
            >
              <option value="">All Classifications</option>
              <option value="direct">Direct</option>
              <option value="indirect">Indirect Reach</option>
              <option value="contextual">Contextual Only</option>
              <option value="unknown">Unknown</option>
            </select>

            <select
              aria-label="Filter impacts by affected entity type"
              value={entityTypeFilter}
              onChange={(e) => setEntityTypeFilter(e.target.value)}
              className="bg-surface-base border border-border-default rounded px-2 py-1 text-xs font-mono text-text-primary focus:outline-hidden"
            >
              <option value="">All Entity Types</option>
              <option value="module">Module</option>
              <option value="file">File</option>
              <option value="dependency">Dependency</option>
              <option value="package">Package</option>
              <option value="symbol">Symbol</option>
              <option value="function">Function</option>
            </select>

            {(classFilter || entityTypeFilter) && (
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  setClassFilter("");
                  setEntityTypeFilter("");
                }}
              >
                Reset
              </Button>
            )}
          </div>

          {impactError && (
            <div className="p-2.5 rounded border border-rose-500/30 bg-rose-500/10 text-xs text-rose-300">
              {impactError}
            </div>
          )}

          {impactLoading && impacts.length === 0 ? (
            <div className="text-xs font-mono text-text-muted py-4">
              Analyzing bounded snapshot impact propagation...
            </div>
          ) : impacts.length === 0 ? (
            <div className="text-xs text-text-muted py-3 border border-dashed border-border-default rounded-md px-3">
              No impact analyses match the current filters for this snapshot.
            </div>
          ) : (
            <div className="grid grid-cols-1 xl:grid-cols-12 gap-4">
              {/* Impact List */}
              <div className="xl:col-span-5 space-y-2">
                {impacts.map((imp) => {
                  const isSelected = imp.id === selectedImpact?.id;
                  return (
                    <button
                      key={imp.id}
                      type="button"
                      onClick={() => setSelectedImpactId(imp.id)}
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
                          <span className="truncate">{imp.title}</span>
                        </div>
                        <span className="px-1.5 py-0.5 rounded text-[10px] font-mono border bg-surface-elevated border-border-default text-text-secondary shrink-0">
                          {formatImpactClassificationLabel(imp.primary_classification)}
                        </span>
                      </div>

                      <div className="flex flex-wrap items-center gap-2 pl-5 text-[10px] font-mono text-text-muted">
                        <span>Direct: {imp.direct_entity_count}</span>
                        <span>Indirect: {imp.indirect_entity_count}</span>
                        <span>Depth &lt;= {imp.max_propagation_depth}</span>
                        <span>Rel: {imp.path_reliability_score.toFixed(2)}</span>
                      </div>
                    </button>
                  );
                })}
              </div>

              {/* Impact Detail Console */}
              {selectedImpact && (
                <div className="xl:col-span-7 p-3.5 rounded-lg border border-border-default bg-surface-base space-y-4">
                  <div className="space-y-1">
                    <h4 className="text-xs font-semibold text-text-primary">
                      {selectedImpact.title}
                    </h4>
                    <div className="text-[11px] font-mono text-text-muted">
                      {selectedImpact.methodology_version} • Evidence coverage:{" "}
                      {Math.round(selectedImpact.evidence_coverage_ratio * 100)}% • Path reliability:{" "}
                      {selectedImpact.path_reliability_score.toFixed(2)}
                    </div>
                    <p className="text-xs text-text-secondary">{selectedImpact.summary}</p>
                  </div>

                  {/* Blast Radius Grid */}
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[11px] font-mono">
                    <div className="p-2 rounded border border-emerald-500/30 bg-emerald-500/5">
                      <div className="text-[10px] text-emerald-300">Verified Direct</div>
                      <div className="text-sm font-semibold text-text-primary">
                        {selectedImpact.blast_radius_summary.verified_direct_components}
                      </div>
                    </div>
                    <div className="p-2 rounded border border-indigo-500/30 bg-indigo-500/5">
                      <div className="text-[10px] text-indigo-300">Indirect Reachable</div>
                      <div className="text-sm font-semibold text-text-primary">
                        {selectedImpact.blast_radius_summary.indirectly_reachable_components}
                      </div>
                    </div>
                    <div className="p-2 rounded border border-border-default bg-surface-card">
                      <div className="text-[10px] text-text-muted">Contextual</div>
                      <div className="text-sm font-semibold text-text-primary">
                        {selectedImpact.blast_radius_summary.contextual_associations}
                      </div>
                    </div>
                    <div className="p-2 rounded border border-amber-500/30 bg-amber-500/5">
                      <div className="text-[10px] text-amber-300">Unverified Reach</div>
                      <div className="text-sm font-semibold text-text-primary">
                        {selectedImpact.blast_radius_summary.unverified_potential_reach}
                      </div>
                    </div>
                  </div>

                  {/* Affected Entity Summary Lists */}
                  <div className="space-y-1.5 text-[11px]">
                    <div className="text-[10px] font-mono uppercase tracking-wider text-text-muted flex items-center gap-1">
                      <Layers className="w-3 h-3 text-accent" />
                      Affected & Reachable Entities ({selectedImpact.nodes.length})
                    </div>
                    <div className="space-y-1.5">
                      {selectedImpact.nodes.slice(0, 12).map((node) => (
                        <div
                          key={node.id}
                          className="p-2 rounded border border-border-default bg-surface-card flex flex-col gap-1"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span className="font-mono font-semibold text-text-primary truncate">
                              {node.entity_display_name} ({node.entity_type})
                            </span>
                            <div className="flex items-center gap-1 shrink-0 text-[10px] font-mono">
                              <span className="px-1.5 py-0.5 rounded bg-surface-elevated border border-border-default text-text-secondary">
                                {formatImpactClassificationLabel(node.impact_classification)}
                              </span>
                              <span
                                className={cn(
                                  "px-1.5 py-0.5 rounded border",
                                  getRelBadgeStyle(node.relationship_classification)
                                )}
                              >
                                {formatRelationshipClassLabel(node.relationship_classification)}
                              </span>
                            </div>
                          </div>
                          <div className="text-[10px] text-text-secondary">{node.explanation}</div>
                        </div>
                      ))}
                    </div>
                  </div>

                  {/* Evidence-Backed Propagation Paths */}
                  {selectedImpact.impact_paths.length > 0 && (
                    <div className="space-y-1.5">
                      <div className="text-[10px] font-mono uppercase tracking-wider text-text-muted flex items-center gap-1">
                        <GitBranch className="w-3 h-3 text-accent" />
                        Propagation Paths ({selectedImpact.impact_paths.length})
                      </div>
                      <div className="space-y-1.5">
                        {selectedImpact.impact_paths.slice(0, 10).map((p) => (
                          <div
                            key={p.path_id}
                            className="p-2 rounded border border-border-default bg-surface-card text-[10px] font-mono space-y-1"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="text-text-primary">
                                Target: {p.target_label} (depth {p.propagation_depth})
                              </span>
                              <span
                                className={cn(
                                  "px-1.5 py-0.5 rounded border",
                                  getRelBadgeStyle(p.relationship_classification)
                                )}
                              >
                                {formatRelationshipClassLabel(p.relationship_classification)}
                              </span>
                            </div>
                            <div className="text-text-muted">
                              {p.steps
                                .map(
                                  (s) =>
                                    `${s.source_label} --[${s.relationship_type}:${formatRelationshipClassLabel(
                                      s.relationship_classification
                                    )}]--> ${s.target_label}`
                                )
                                .join(" | ")}
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Disclaimer & Limitations */}
                  <div className="p-2.5 rounded border border-border-default bg-surface-card text-[11px] text-text-muted space-y-1">
                    <div className="text-text-secondary font-medium">
                      {selectedImpact.blast_radius_summary.reachability_disclaimer}
                    </div>
                    <div>{selectedImpact.limitations}</div>
                  </div>
                </div>
              )}
            </div>
          )}
        </>
      )}
    </Card>
  );
};
