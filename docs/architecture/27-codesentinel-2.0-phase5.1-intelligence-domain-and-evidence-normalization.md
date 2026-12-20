# CodeSentinel AI 2.0 — Phase 5.1: Intelligence Domain & Evidence Normalization

**Status:** Implemented & Certified  
**Design Identity:** Obsidian Sentinel — High-Precision Engineering Console  
**Scope:** Foundational normalized engineering entity model, normalized evidence & provenance layer, deterministic snapshot-aware identity rules, modular engine adapters, idempotent PostgreSQL 16 persistence, and backward-compatible Phase 4 integration.

---

## 1. Existing Architecture Audit

Audit of Phases 1–4 established:
- **Existing entity/finding stores:** `Repository`, `RepositorySnapshot`, `RepositoryFile`, `AnalysisRun`/`AnalysisFinding`, `DependencyRun`/`RepositoryDependency`/`DependencyVulnerability`, `ArchitectureRun`/`ArchitectureViolation` (plus JSON graph `modules` & `cycles`), `CodeIndexRun`/`CodeChunk`, `CodebaseHealthAssessment`, `AuditRun`, and `RepositoryIntelligenceRun`/`IntelligenceRunStep`.
- **Gaps identified:** No persistent unified entity table (architectural modules lived only inside `ArchitectureRun.summary_json`; function/class symbols lived inside `CodeChunk`), no common normalized evidence record preserving heterogeneous severity scales and multi-entity references, and no persistent evidence-to-entity association table for future Phase 5.2 correlation/impact queries.
- **Reuse & Preservation:** Original engine tables remain untouched and authoritative; `sanitize_error_summary` and relative POSIX path sanitization conventions were reused/extended rather than duplicated.

---

## 2. Intelligence Domain Boundaries

Separated cleanly inside `backend/app/services/intelligence/`:
- `contracts.py` — Controlled enums (`SourceEngine`, `EntityType`, `EvidenceCategory`, `NormalizedSeverity`, `EntityReferenceRole`, `ProvenanceLinkStatus`) and Pydantic DTOs (`SourceLocationContract`, `EvidenceProvenanceContract`, `NormalizedEntityContract`, `EvidenceEntityLinkContract`, `NormalizedEvidenceContract`, `NormalizationBatchResult`).
- `identity.py` — Deterministic canonical key builders and UUIDv5 identity derivation (`hashlib.sha256` + `uuid.uuid5`; Python's built-in `hash()` is never used).
- `validation.py` — Strict source engine validation, documented severity preservation/mapping, incomplete source-location validation, and metadata/path/secret redaction.
- `provenance.py` — Provenance attachment and verified snapshot/repository ownership guards.
- `entities.py` & `evidence.py` — Grounded entity and evidence factory builders.
- `adapters/` — Isolated per-engine extractors (`static_analysis.py`, `dependency_analysis.py`, `architecture_analysis.py`, `code_indexing.py`, `codebase_health.py`, `cicd_audit.py`).
- `normalizer.py` — `IntelligenceNormalizationPipeline` orchestrating validation, batched PostgreSQL `ON CONFLICT` / generic idempotent persistence, and read-only snapshot queries.
- `aggregator.py` — Backward-compatible Phase 4 extension (`normalize_run_domain`, `get_normalized_domain_overview`).

---

## 3. Entity Model

Grounded strictly in persisted repository data (`EntityType`):
- `repository` (`repo:{repository_id}`, `snapshot_id=None`, `snapshot_scope_key="__repository__"`)
- `repository_snapshot` (`snapshot:{snapshot_id}`)
- `file` (`file:{normalized_path}`)
- `module` (`module:{normalized_path}`, grounded from `ArchitectureRun` graph modules/violations)
- `dependency` (`dep:{ecosystem}:{normalized_package}[@{resolved_version}]`)
- `function`, `class`, `symbol` (`symbol:{normalized_path}:{symbol_type}:{symbol_name}:L{start}-L{end}:{fingerprint}`, never keyed solely by `display_name`)

---

## 4. Evidence Model

Normalized evidence supports ONLY categories backed by persisted CodeSentinel records (`EvidenceCategory`):
- `static_finding`, `dependency_vulnerability`, `dependency_relationship`, `architecture_violation`, `architecture_coupling_metric`, `architecture_cycle`, `health_observation`, `cicd_audit_finding`, `symbol_evidence`.
- Both `original_severity` (exact engine string) and `severity` (nullable `NormalizedSeverity` governed by documented mapping rules in `validation.py`) are preserved; missing severity stays `None`.

---

## 5. Provenance Model

Every `IntelligenceEvidence` record embeds `EvidenceProvenanceContract` (`provenance_json` + indexed FK columns `source_run_id`, `intelligence_run_id`, `child_job_id`) capturing:
- `source_engine`, `source_record_type`, `source_record_id`, `source_run_id`
- `repository_id`, `snapshot_id`
- optional `intelligence_run_id` & `child_job_id`
- `source_created_at` (distinct from `normalized_at`)
- `normalizer_version` (`1.0.0`) & `severity_mapping_rule`

---

## 6. Identity-Generation Methodology

- Path normalization (`normalize_repo_relative_path`) converts `\` -> `/`, strips leading slashes/drive prefixes/host roots and traversal segments (`..`), and preserves POSIX case semantics (`src/Auth.py` != `src/auth.py`).
- Entity IDs use `uuid.uuid5(ENTITY_NAMESPACE_UUID, "v1|{repository_id}|{snapshot_id_or_sentinel}|{entity_type}|{canonical_key}")`.
- Evidence keys use `sha256("v1|{repository_id}|{snapshot_id}|{source_engine}|{source_record_type}|{source_record_id}|{version_token}")`, mapped deterministically to `uuid.uuid5(EVIDENCE_NAMESPACE_UUID, evidence_key)`.
- Association IDs use `uuid.uuid5(LINK_NAMESPACE_UUID, "{evidence_id}|{entity_id}|{relationship_type}")`.

---

## 7. Source-Location Normalization

`SourceLocationContract` (`location_json`) handles partial coordinates cleanly: file-and-line findings populate coordinates; dependency manifest rows preserve `file_path` with `start_line=None`; architectural cycles carry metadata lists (`cycle_modules`); health dimension observations allow `location=None`. No location is forced into a line-number format.

---

## 8. Entity-to-Evidence Relationships

`IntelligenceEvidenceEntity` (`intelligence_evidence_entities`) stores verified many-to-many edges (`uq_intel_ev_entity_rel` on `(evidence_id, entity_id, relationship_type)`) supporting one evidence record linking to multiple entities (e.g., `ArchitectureViolation` -> `source_module` + `target_module`; `ArchitectureCycle` -> multiple `cycle_member` modules; `DependencyVulnerability` -> `vulnerable_dependency` + `manifest_file`) and multiple evidence records pointing to one entity.

---

## 9. Engine Adapter Architecture

Six isolated `EngineNormalizationAdapter` implementations under `backend/app/services/intelligence/adapters/` extract records without circular service imports or engine mutations, returning typed `AdapterExtractionResult` bundles alongside explicit `RejectedRecordDetail` diagnostics.

---

## 10. Normalization Pipeline

`IntelligenceNormalizationPipeline.normalize_snapshot(repository_id, snapshot_id, ...)` validates `(repository_id, snapshot_id)` ownership, attaches `IntelligenceRunStep` hints when `intelligence_run_id` is supplied, builds baseline entities, invokes engine adapters, runs contract validators, and writes idempotently (`persist=True`) or returns a side-effect-free normalized batch (`persist=False`).

---

## 11. Idempotency

Re-running normalization for the same `(repository_id, snapshot_id)` upserts cleanly via PostgreSQL `ON CONFLICT DO UPDATE` (`uq_intel_entity_identity`, `uq_intel_evidence_key`) and `ON CONFLICT DO NOTHING` (`uq_intel_ev_entity_rel`), preserving original `created_at` and `source_created_at` without generating duplicate rows even under concurrent workers.

---

## 12. Snapshot Consistency

`verify_snapshot_ownership` strictly rejects source records missing `snapshot_id` or belonging to another snapshot/repository. `normalize_snapshot` rejects missing or cross-repository `snapshot_id` with `404`/`422` and never guesses the latest snapshot.

---

## 13. Persistence Decisions

Three new SQLAlchemy tables (`backend/app/models/intelligence_domain.py`) were justified to persist canonical entity identities, unified evidence + JSONB provenance/location, and indexed many-to-many entity references for future Phase 5.2 traversal while keeping legacy engine tables unmodified. `snapshot_scope_key` (`snapshot_id` or `"__repository__"`) guarantees PostgreSQL unique constraint enforcement when `snapshot_id IS NULL`.

---

## 14. Database Migration Details

- Migration: `backend/alembic/versions/0012_2_0_phase5_1_domain.py` (`0012_2_0_phase5_1`, `down_revision = "0011_2_0_phase4"`).
- Tables added: `intelligence_entities`, `intelligence_evidence`, `intelligence_evidence_entities` with JSONB on PostgreSQL (JSON fallback on SQLite), cascading foreign keys, unique identity constraints, and multi-column query indexes.
- Verified single Alembic head (`0012_2_0_phase5_1 (head)`).

---

## 15. API and TypeScript Contracts

- Backend Pydantic schemas (`backend/app/schemas/intelligence_domain.py`, re-exported in `backend/app/schemas/__init__.py`): `SourceLocationSchema`, `EvidenceProvenanceSchema`, `EngineeringEntitySchema`, `EvidenceEntityReferenceSchema`, `NormalizedEvidenceSchema`, `NormalizedDomainSummarySchema`, `NormalizedEntityListResponse`, `NormalizedEvidenceListResponse`.
- Read-only repository/snapshot-scoped inspection endpoints (`backend/app/api/v1/endpoints/intelligence.py`):
  - `GET /api/v1/intelligence-runs/{run_id}/normalized-domain`
  - `GET /api/v1/repositories/{repository_id}/snapshots/{snapshot_id}/intelligence-domain`
  - `GET /api/v1/repositories/{repository_id}/snapshots/{snapshot_id}/intelligence-entities`
  - `GET /api/v1/repositories/{repository_id}/snapshots/{snapshot_id}/intelligence-evidence`
- Frontend TypeScript contracts: `frontend/src/types/intelligenceDomain.ts`.

---

## 16. Security Considerations

- Strict `repository_id` + `snapshot_id` ownership verification on every query and endpoint (cross-repository queries return `404`).
- `sanitize_public_text` and `sanitize_intelligence_metadata` scrub Windows/host filesystem paths (`C:\...`, `/Users/...`, `/tmp/...`) and redact secret/token keys/patterns (`ghp_...`, `github_pat_...`, `secret_key`, `api_token`, `password`, etc.).
- Unknown source engines are explicitly rejected (`EntityValidationError`).

---

## 17. Performance Considerations

- Batched upserts (`PERSIST_BATCH_SIZE = 250`) avoid per-row DB roundtrips and prevent N+1 entity/link lookups via prefetched ID sets and PostgreSQL `ON CONFLICT` batch statements.
- Composite indexes filter by `(repository_id, snapshot_id)`, `entity_type`, `source_engine`, `evidence_category`, and `(entity_id, relationship_type)`.
- Per-adapter `max_records` bounds protect worker/API memory on large repositories.

---

## 18. Testing Strategy

- **Unit, Identity, Provenance, Adapter, Idempotency & API Tests:** `backend/tests/test_intelligence_domain_normalization.py`
- **Live PostgreSQL 16 Constraints, Rollback, Concurrency & Cascade Tests:** `backend/tests/test_live_postgresql_intelligence_domain.py`
- **Migration Safety & Single Head Checks:** `backend/tests/test_migration_safety.py`

---

## 19. Known Limitations

- `CIAuditRun` webhook payloads do not carry a verified `snapshot_id` column and are excluded from snapshot-bound normalization unless future ingestion resolves a unique verified commit snapshot.
- `IntelligenceRunStep` child jobs do not invoke normalization inline during Phase 4 execution (to preserve Phase 4 orchestration behavior unchanged); callers normalize via `IntelligenceNormalizationPipeline` or `IntelligenceAggregatorService.normalize_run_domain()`.

---

## 20. Extension Points for Phase 5.2

Phase 5.2 correlation, root-cause grouping, impact traversal, and prioritization engines can query `intelligence_entities`, `intelligence_evidence`, and `intelligence_evidence_entities` strictly within `(repository_id, snapshot_id)` using normalized `canonical_key`, `severity`, and typed `relationship_type` edges without touching raw heterogeneous engine tables.
