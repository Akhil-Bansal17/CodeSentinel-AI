/** TypeScript contracts for Phase 5.2 Cross-Engine Correlations (read-only). */

export type CorrelationType =
  | "exact_entity"
  | "dependency_to_source"
  | "architecture_to_code"
  | "cross_engine"
  | "contextual_file_association";

export type CorrelationStatus = "active" | "obsolete";

export type ConfidenceTier = "high" | "medium" | "low";

export interface CorrelationMembership {
  id: string;
  correlation_group_id: string;
  evidence_id: string;
  entity_id: string;
  relationship_role: string;
  relationship_explanation: string;
  provenance_reference: Record<string, unknown>;
  status: CorrelationStatus | string;
  evidence_title: string;
  evidence_category: string;
  source_engine: string;
  severity: string | null;
  original_severity: string | null;
  location: {
    file_path?: string | null;
    start_line?: number | null;
    end_line?: number | null;
    symbol_name?: string | null;
  } | null;
  entity_type: string;
  entity_display_name: string;
  entity_canonical_key: string;
  entity_normalized_path: string | null;
}

export interface CorrelationGroup {
  id: string;
  repository_id: string;
  snapshot_id: string;
  intelligence_run_id: string | null;
  correlation_key: string;
  correlation_type: CorrelationType | string;
  title: string;
  status: CorrelationStatus | string;
  is_contextual: boolean;
  confidence: number;
  confidence_tier: ConfidenceTier | string;
  confidence_method: string;
  confidence_factors: Record<string, number>;
  explanation: string;
  limitations: string;
  rule_id: string;
  rule_version: string;
  source_engines: string[];
  evidence_count: number;
  entity_count: number;
  metadata: Record<string, unknown>;
  last_evaluated_at: string;
  created_at: string;
  updated_at: string;
  memberships: CorrelationMembership[];
}

export interface CorrelationSummary {
  repository_id: string;
  snapshot_id: string;
  active_groups: number;
  obsolete_groups: number;
  contextual_groups: number;
  strong_groups: number;
  groups_by_type: Record<string, number>;
  groups_by_confidence_tier: Record<string, number>;
}

export interface CorrelationListResponse {
  items: CorrelationGroup[];
  total: number;
  page: number;
  page_size: number;
  summary: CorrelationSummary;
}

export function formatCorrelationTypeLabel(type: string): string {
  switch (type) {
    case "exact_entity":
      return "Exact Entity Match";
    case "dependency_to_source":
      return "Dependency to Source";
    case "architecture_to_code":
      return "Architecture to Code";
    case "cross_engine":
      return "Cross-Engine Verified";
    case "contextual_file_association":
      return "Contextual Proximity";
    default:
      return type.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
  }
}
