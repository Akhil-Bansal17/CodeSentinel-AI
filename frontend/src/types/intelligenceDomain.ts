/** TypeScript domain contracts for Phase 5.1 normalized entities, evidence & provenance. */

export type SourceEngine =
  | "static_analysis"
  | "dependency_analysis"
  | "architecture_analysis"
  | "codebase_health"
  | "cicd_audit"
  | "code_indexing";

export type EngineeringEntityType =
  | "repository"
  | "repository_snapshot"
  | "file"
  | "module"
  | "dependency"
  | "function"
  | "class"
  | "symbol";

export type EvidenceCategory =
  | "static_finding"
  | "dependency_vulnerability"
  | "dependency_relationship"
  | "architecture_violation"
  | "architecture_coupling_metric"
  | "architecture_cycle"
  | "health_observation"
  | "cicd_audit_finding"
  | "symbol_evidence";

export type NormalizedSeverity = "critical" | "high" | "medium" | "low" | "info";

export type EntityReferenceRole =
  | "primary_subject"
  | "affected_file"
  | "source_module"
  | "target_module"
  | "vulnerable_dependency"
  | "declared_dependency"
  | "cycle_member"
  | "affected_symbol"
  | "manifest_file"
  | "repository_snapshot"
  | "assessed_repository";

export interface SourceLocation {
  file_path: string | null;
  start_line: number | null;
  start_column: number | null;
  end_line: number | null;
  end_column: number | null;
  symbol_name: string | null;
  symbol_type: string | null;
  metadata: Record<string, unknown>;
}

export interface EvidenceProvenance {
  source_engine: SourceEngine | string;
  source_record_type: string;
  source_record_id: string;
  source_run_id: string | null;
  repository_id: string;
  snapshot_id: string;
  intelligence_run_id: string | null;
  child_job_id: string | null;
  source_created_at: string | null;
  normalized_at: string;
  normalizer_version: string;
  severity_mapping_rule: string | null;
  link_status: "verified" | "unresolved" | string;
}

export interface EngineeringEntity {
  id: string;
  repository_id: string;
  snapshot_id: string | null;
  entity_type: EngineeringEntityType | string;
  canonical_key: string;
  display_name: string;
  normalized_path: string | null;
  language: string | null;
  metadata: Record<string, unknown>;
  source_reference: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface EvidenceEntityReference {
  id: string;
  evidence_id: string;
  entity_id: string;
  entity_type: EngineeringEntityType | string;
  canonical_key: string;
  relationship_type: EntityReferenceRole | string;
  source_reference: Record<string, unknown>;
  confidence: string | null;
  metadata: Record<string, unknown>;
  created_at: string;
}

export interface NormalizedEvidence {
  id: string;
  evidence_key: string;
  repository_id: string;
  snapshot_id: string;
  source_engine: SourceEngine | string;
  source_record_type: string;
  source_record_id: string;
  evidence_category: EvidenceCategory | string;
  title: string;
  description: string;
  severity: NormalizedSeverity | null;
  original_severity: string | null;
  severity_mapping_rule: string | null;
  entity_references: EvidenceEntityReference[];
  location: SourceLocation | null;
  metadata: Record<string, unknown>;
  provenance: EvidenceProvenance;
  source_created_at: string | null;
  normalized_at: string;
  schema_version: string;
}

export interface NormalizedDomainSummary {
  repository_id: string;
  snapshot_id: string;
  entities_total: number;
  evidence_total: number;
  links_total: number;
  entities_by_type: Record<string, number>;
  evidence_by_engine: Record<string, number>;
  evidence_by_category: Record<string, number>;
}
