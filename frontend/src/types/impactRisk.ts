/** TypeScript contracts for Phase 5.4 Impact Analysis & Risk Prioritization (read-only). */

export type ImpactClassification = "direct" | "indirect" | "contextual" | "unknown";

export type ImpactRelationshipClass =
  | "verified_relationship"
  | "evidence_supported"
  | "inferred_impact"
  | "unknown_relationship";

export type RiskTier = "critical" | "high" | "medium" | "low" | "unassessed";

export type RiskConfidenceTier = "high" | "moderate" | "low";

export interface ImpactPathStep {
  step_order: number;
  source_entity_id: string | null;
  source_label: string;
  target_entity_id: string | null;
  target_label: string;
  relationship_type: string;
  relationship_classification: ImpactRelationshipClass | string;
  supporting_evidence_ids: string[];
  explanation: string;
}

export interface ImpactPath {
  path_id: string;
  target_entity_id: string | null;
  target_label: string;
  target_entity_type: string;
  impact_classification: ImpactClassification | string;
  relationship_classification: ImpactRelationshipClass | string;
  propagation_depth: number;
  path_reliability: number;
  steps: ImpactPathStep[];
  supporting_evidence_ids: string[];
}

export interface BlastRadiusSummary {
  verified_direct_components: number;
  indirectly_reachable_components: number;
  contextual_associations: number;
  unverified_potential_reach: number;
  affected_files: string[];
  affected_modules: string[];
  affected_symbols: string[];
  affected_packages: string[];
  affected_dependencies: string[];
  derivation_explanation: string;
  reachability_disclaimer: string;
}

export interface ImpactNode {
  id: string;
  impact_analysis_id: string;
  entity_id: string | null;
  entity_type: string;
  entity_display_name: string;
  entity_canonical_key: string;
  normalized_path: string | null;
  impact_classification: ImpactClassification | string;
  relationship_classification: ImpactRelationshipClass | string;
  propagation_depth: number;
  is_verified_reach: boolean;
  path_reliability: number;
  explanation: string;
  supporting_evidence_ids: string[];
  propagation_path: string[];
  status: string;
}

export interface ImpactAnalysis {
  id: string;
  repository_id: string;
  snapshot_id: string;
  root_cause_candidate_id: string;
  intelligence_run_id: string | null;
  impact_key: string;
  title: string;
  summary: string;
  status: string;
  primary_classification: ImpactClassification | string;
  direct_entity_count: number;
  indirect_entity_count: number;
  contextual_entity_count: number;
  unknown_entity_count: number;
  affected_files_count: number;
  affected_symbols_count: number;
  affected_modules_count: number;
  affected_packages_count: number;
  affected_dependencies_count: number;
  max_propagation_depth: number;
  evidence_coverage_ratio: number;
  path_reliability_score: number;
  blast_radius_summary: BlastRadiusSummary;
  impact_paths: ImpactPath[];
  nodes: ImpactNode[];
  limitations: string;
  methodology_version: string;
  metadata: Record<string, unknown>;
  last_evaluated_at: string;
  created_at: string;
  updated_at: string;
}

export interface ImpactSummary {
  repository_id: string;
  snapshot_id: string;
  active_analyses: number;
  obsolete_analyses: number;
  total_direct_entities: number;
  total_indirect_entities: number;
  by_classification: Record<string, number>;
}

export interface ImpactListResponse {
  items: ImpactAnalysis[];
  total: number;
  page: number;
  page_size: number;
  summary: ImpactSummary;
}

export interface RiskContributingFactor {
  factor_id: string;
  label: string;
  raw_value: string;
  normalized_value: number | null;
  weight: number;
  contribution: number;
  source: string;
  is_known: boolean;
  explanation: string;
}

export interface RiskImpactBrief {
  id: string;
  primary_classification: string;
  direct_entity_count: number;
  indirect_entity_count: number;
  contextual_entity_count: number;
  affected_modules_count: number;
  affected_dependencies_count: number;
  max_propagation_depth: number;
}

export interface RiskAssessment {
  id: string;
  repository_id: string;
  snapshot_id: string;
  root_cause_candidate_id: string;
  impact_analysis_id: string | null;
  intelligence_run_id: string | null;
  risk_key: string;
  title: string;
  status: string;
  risk_tier: RiskTier | string;
  risk_magnitude_score: number | null;
  risk_confidence_score: number;
  confidence_tier: RiskConfidenceTier | string;
  priority_rank: number;
  priority_score: number;
  candidate_type: string;
  verification_status: string;
  source_max_severity: string | null;
  competing_hypotheses_count: number;
  contributing_factors: RiskContributingFactor[];
  supporting_evidence_ids: string[];
  contradicting_evidence_ids: string[];
  missing_information: string[];
  impact_summary: RiskImpactBrief | null;
  explanation: string;
  limitations: string;
  methodology_version: string;
  metadata: Record<string, unknown>;
  last_evaluated_at: string;
  created_at: string;
  updated_at: string;
}

export interface RiskSummary {
  repository_id: string;
  snapshot_id: string;
  active_assessments: number;
  obsolete_assessments: number;
  by_risk_tier: Record<string, number>;
  by_verification_status: Record<string, number>;
  by_confidence_tier: Record<string, number>;
}

export interface RiskListResponse {
  items: RiskAssessment[];
  total: number;
  page: number;
  page_size: number;
  summary: RiskSummary;
}

export function formatImpactClassificationLabel(cls: string): string {
  switch (cls) {
    case "direct":
      return "Direct";
    case "indirect":
      return "Indirect Reach";
    case "contextual":
      return "Contextual Only";
    case "unknown":
    default:
      return "Unknown";
  }
}

export function formatRelationshipClassLabel(rel: string): string {
  switch (rel) {
    case "verified_relationship":
      return "Verified";
    case "evidence_supported":
      return "Evidence-Supported";
    case "inferred_impact":
      return "Inferred";
    case "unknown_relationship":
    default:
      return "Unknown";
  }
}
