/** TypeScript contracts for Phase 5.3 Root Cause Analysis (read-only). */

export type RootCauseCandidateType =
  | "dependency_origin"
  | "architectural_dependency"
  | "shared_symbol_defect_cluster"
  | "cross_engine_failure_chain"
  | "insufficient_evidence_gap";

export type RootCauseStatus =
  | "proposed"
  | "under_investigation"
  | "supported"
  | "rejected"
  | "obsolete";

export type VerificationStatus =
  | "unverified"
  | "partially_verified"
  | "evidence_supported"
  | "independently_verified"
  | "contradicted";

export type RCAConfidenceTier = "high" | "moderate" | "low";

export interface EvidenceChainStep {
  step_order: number;
  step_kind: "observed" | "verified_structure" | "inferred_hypothesis" | "unknown_gap" | string;
  statement: string;
  evidence_ids: string[];
  entity_ids: string[];
  rule_id: string | null;
}

export interface AlternativeHypothesis {
  hypothesis_id: string;
  title: string;
  description: string;
  supporting_evidence_ids: string[];
  contradicting_evidence_ids: string[];
  relative_support: string;
  distinguishing_evidence_needed: string;
}

export interface CausalGraphNode {
  node_id: string;
  node_type: string;
  label: string;
  metadata: Record<string, unknown>;
}

export interface CausalGraphEdge {
  source_node_id: string;
  target_node_id: string;
  relationship_class:
    | "verified_relationship"
    | "evidence_association"
    | "hypothesized_causal"
    | string;
  relationship_type: string;
  description: string;
  supporting_evidence_ids: string[];
  contradicting_evidence_ids: string[];
  rule_id: string | null;
  confidence_assessment: number | null;
  verification_status: string | null;
}

export interface CausalEvidenceGraph {
  nodes: CausalGraphNode[];
  verified_relationships: CausalGraphEdge[];
  evidence_associations: CausalGraphEdge[];
  hypothesized_causal_relationships: CausalGraphEdge[];
  traversal_depth_limit: number;
  truncated: boolean;
}

export interface RootCauseEvidenceItem {
  id: string;
  root_cause_candidate_id: string;
  evidence_id: string;
  entity_id: string | null;
  evidence_role: string;
  support_strength: number;
  is_independent: boolean;
  explanation: string;
  provenance_reference: Record<string, unknown>;
  status: string;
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
  entity_type: string | null;
  entity_display_name: string | null;
  entity_canonical_key: string | null;
}

export interface RootCauseCandidate {
  id: string;
  repository_id: string;
  snapshot_id: string;
  intelligence_run_id: string | null;
  correlation_group_id: string | null;
  correlation_group_ids: string[];
  candidate_key: string;
  candidate_type: RootCauseCandidateType | string;
  title: string;
  description: string;
  status: RootCauseStatus | string;
  verification_status: VerificationStatus | string;
  confidence_score: number;
  confidence_tier: RCAConfidenceTier | string;
  confidence_method: string;
  confidence_factors: Record<string, number>;
  reasoning_summary: string;
  evidence_chain: EvidenceChainStep[];
  alternative_hypotheses: AlternativeHypothesis[];
  causal_graph: CausalEvidenceGraph;
  missing_evidence: string[];
  limitations: string;
  rule_id: string;
  rule_version: string;
  supporting_evidence_count: number;
  contradicting_evidence_count: number;
  metadata: Record<string, unknown>;
  last_evaluated_at: string;
  created_at: string;
  updated_at: string;
  evidence_items: RootCauseEvidenceItem[];
}

export interface RootCauseSummary {
  repository_id: string;
  snapshot_id: string;
  active_candidates: number;
  obsolete_candidates: number;
  rejected_candidates: number;
  candidates_by_type: Record<string, number>;
  candidates_by_confidence_tier: Record<string, number>;
  candidates_by_verification_status: Record<string, number>;
}

export interface RootCauseListResponse {
  items: RootCauseCandidate[];
  total: number;
  page: number;
  page_size: number;
  summary: RootCauseSummary;
}

export function formatCandidateTypeLabel(type: string): string {
  switch (type) {
    case "dependency_origin":
      return "Dependency Origin";
    case "architectural_dependency":
      return "Architectural Dependency";
    case "shared_symbol_defect_cluster":
      return "Shared Symbol Cluster";
    case "cross_engine_failure_chain":
      return "Cross-Engine Failure Chain";
    case "insufficient_evidence_gap":
      return "Insufficient Evidence Gap";
    default:
      return type.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
  }
}

export function formatVerificationStatusLabel(status: string): string {
  switch (status) {
    case "independently_verified":
      return "Independently Verified";
    case "evidence_supported":
      return "Evidence Supported";
    case "partially_verified":
      return "Partially Verified";
    case "contradicted":
      return "Contradicted";
    case "unverified":
    default:
      return "Unverified";
  }
}
