# CodeSentinel AI 2.0 — Phase 5.2: Cross-Engine Correlation Engine

**Status:** Implemented & Certified  
**Design Identity:** Obsidian Sentinel — High-Precision Engineering Console  
**Scope:** Deterministic correlation rule registry, reproducible factor-based confidence scoring, stable snapshot-scoped correlation identity, PostgreSQL 16 persistence, obsolete-correlation reconciliation, read-only REST inspection APIs, and minimal frontend correlation console.

---

## 1. Architecture Overview

Phase 5.2 operates strictly over verified Phase 5.1 normalized entities (`intelligence_entities`), evidence (`intelligence_evidence`), entity associations (`intelligence_evidence_entities`), and verified `ArchitectureRun` dependency graph edges (`external_edges`, `internal_edges`) within one verified `(repository_id, snapshot_id)`.

- `correlation_contracts.py` — Controlled enums (`CorrelationType`, `CorrelationStatus`, `ConfidenceTier`, `CorrelationMembershipRole`) and typed DTOs.
- `correlation_identity.py` — Deterministic SHA-256 `correlation_key` & UUIDv5 `CorrelationGroup`/`CorrelationMembership` IDs.
- `correlation_confidence.py` — Centralized `CorrelationConfidenceService` with 6 bounded factors and rule-specific caps (contextual associations capped `<= 0.45`).
- `correlation_rules.py` — Centralized `CorrelationRuleRegistry` implementing `CORR-RULE-A` through `CORR-RULE-E`.
- `correlation_engine.py` — `CorrelationEngine` orchestrating snapshot ownership validation, batched DB reads, provenance filtering, PostgreSQL `ON CONFLICT` upserts, and snapshot-scoped obsolete reconciliation.

---

## 2. Persistence & Migration

Added `backend/app/models/correlation.py` and Alembic migration `backend/alembic/versions/0013_2_0_phase5_2_correlation.py` (`0013_2_0_phase5_2`, single head revising `0012_2_0_phase5_1`):
- `correlation_groups`: enforces `UniqueConstraint("repository_id", "snapshot_id", "correlation_key", name="uq_corr_group_identity")`, stores `status` (`active`/`obsolete`), `is_contextual`, `confidence`, `confidence_tier`, `confidence_method`, `confidence_factors_json`, `explanation`, `limitations`, `rule_id`, `rule_version`, `source_engines_json`.
- `correlation_memberships`: enforces `UniqueConstraint("correlation_group_id", "evidence_id", "entity_id", "relationship_role", name="uq_corr_membership_edge")` and FK cascades on `correlation_groups`, `intelligence_evidence`, and `intelligence_entities`.

---

## 3. Deterministic Correlation Rules (`CORR-RULE-A` .. `CORR-RULE-E`)

1. **`CORR-RULE-A` (`exact_entity`)**: Connects evidence referencing the exact same `FUNCTION`, `CLASS`, `SYMBOL`, or `DEPENDENCY` entity (including verified line-span containment inside indexed symbols). File paths alone are excluded.
2. **`CORR-RULE-B` (`dependency_to_source`)**: Connects `dependency_vulnerability` advisories to importing source modules via verified `ArchitectureRun.summary_json["graph"]["external_edges"]` and declared manifests sharing verified dependency IDs. Unimported packages do not fabricate links.
3. **`CORR-RULE-C` (`architecture_to_code`)**: Connects `architecture_violation` and `architecture_cycle` evidence to code/symbol evidence in participating modules, explicitly separating `line_matched_symbol` from `module_level_context`.
4. **`CORR-RULE-D` (`cross_engine`)**: Connects `>= 2` distinct `SourceEngine` engines across verified internal module import edges or `CodebaseHealthAssessment` explicit `contributing_runs` provenance IDs.
5. **`CORR-RULE-E` (`contextual_file_association`)**: Weak contextual proximity for co-occurring findings inside the same normalized `FILE`, flagged `is_contextual=True`, confidence capped `<= 0.45`, and explicitly disclaiming shared root-cause proof.

---

## 4. Confidence Methodology & Idempotency

Each group sums 6 deterministic bounded factors (`entity_identity_strength` 0.25, `relationship_verification` 0.25, `provenance_reliability` 0.15, `evidence_specificity` 0.15, `cross_engine_agreement` 0.10, `snapshot_consistency` 0.10) capped per rule (`0.95`..`0.90` for verified rules, `0.45` hard cap for contextual Rule E). Repeated execution upserts identically without duplicating rows, while missing/disappeared evidence reconciles prior active groups on that snapshot cleanly to `status = "obsolete"` without mutating historical snapshots.

---

## 5. Read-Only API & Frontend Integration

- `GET /api/v1/repositories/{repository_id}/snapshots/{snapshot_id}/correlations`
- `GET /api/v1/repositories/{repository_id}/snapshots/{snapshot_id}/correlations/{correlation_id}`
- `GET /api/v1/intelligence-runs/{run_id}/correlations`
- Frontend: `frontend/src/types/correlation.ts`, `frontend/src/services/intelligenceService.ts`, and `frontend/src/components/intelligence/CorrelationPanel.tsx` embedded inside `RepositoryIntelligenceView.tsx`.
