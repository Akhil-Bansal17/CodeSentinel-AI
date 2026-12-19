# CodeSentinel AI 2.0 — Phase 4: Intelligence Orchestration & Repository Intelligence

**Status:** Implemented & Certified  
**Design Identity:** Obsidian Sentinel — High-Precision Engineering Console  
**Scope:** Coordinated multi-engine DAG orchestration, parent-child persistent lifecycle tracking, partial-failure recovery & selective retry, grounded cross-engine evidence aggregation, and Repository Intelligence UI.

---

## 1. Architecture Overview

Phase 4 introduces the Repository Intelligence Orchestration domain on top of Phases 1–3.1 without introducing a second job queue, Redis, Celery, or duplicating engine business logic.

```mermaid
flowchart TB
    UI["Obsidian Sentinel UI<br/>(RepositoryIntelligenceView + GlobalJobsDrawer)"]
    JC["JobContext<br/>(Single Global /status Poller)"]
    API["REST API v1<br/>(/repositories/{id}/intelligence-runs, /intelligence-runs/{id})"]
    ORCH["IntelligenceOrchestratorService<br/>(DAG Scheduler, Dedup Lock, Partial Failure, Selective Retry)"]
    AGG["IntelligenceAggregatorService<br/>(Read-only Result Refs & Cross-Engine Evidence Links)"]
    PG[("PostgreSQL 16<br/>repository_intelligence_runs, intelligence_run_steps, jobs")]
    WK["Dedicated Worker<br/>(JobWorker -> registered domain handlers)"]

    UI -->|"Create / Cancel / Retry / Inspect"| API
    UI <-->|"Register child job_ids & sync updates"| JC
    API --> ORCH
    API --> AGG
    ORCH -->|"Lock run row (FOR UPDATE) & enqueue child Jobs"| PG
    WK -->|"Claim & execute child Jobs"| PG
    WK -->|"on_child_job_update / recover_active_runs"| ORCH
    AGG -->|"Correlate persisted findings, modules, vulns & health"| PG
```

---

## 2. New Domain Models & Relationships

Implemented in `backend/app/models/intelligence.py` and re-exported from `backend/app/models/__init__.py`:

1. **`RepositoryIntelligenceRun`** (`repository_intelligence_runs`):
   - Persists overall assessment `id`, `repository_id`, `snapshot_id`, `status`, `progress_percent`, `current_stage`, `requested_capabilities_json`, `options_json`, `cancel_requested`, `error_code`, `error_summary`, `idempotency_key`, `active_dedup_key`, `initiated_by`, `summary_json`, and timestamps (`started_at`, `completed_at`, `created_at`, `updated_at`).
   - Uses a unique `active_dedup_key` (populated strictly while `queued`/`running`/`cancelling`, cleared to `NULL` on terminal transition) so PostgreSQL database uniqueness enforces single-active-assessment deduplication even under concurrent API requests.
2. **`IntelligenceRunStep`** (`intelligence_run_steps`):
   - Links parent `intelligence_run_id` to persistent child `jobs.id` (`job_id`, nullable before downstream scheduling, `ondelete="SET NULL"`).
   - Stores `capability`, `stage_group`, `execution_order`, `status`, `depends_on_json` (hard dependencies), `wait_for_completion_json` (soft completion barriers), and compact `result_ref_json` without duplicating execution fields already stored on `jobs`.

---

## 3. Parent Run Lifecycle

Valid statuses (`IntelligenceRunStatus`) and explicit transitions (`VALID_INTELLIGENCE_TRANSITIONS`):

- **Active states:** `queued`, `running`, `cancelling`
- **Terminal states:** `succeeded`, `partially_succeeded`, `failed`, `cancelled`
- **Retry transitions:** `failed` -> `running`, `partially_succeeded` -> `running`

Key invariants enforced in `IntelligenceOrchestratorService`:
- A run transitions to `partially_succeeded` (never `failed`) whenever >= 1 capability step succeeds and >= 1 fails or is blocked.
- A run with `cancel_requested=True` enters `cancelling` and cannot transition to `cancelled` while any child job remains `queued` or `running`.
- Only `succeeded` steps remain intact during selective retry.

---

## 4. Parent-Child Job Relationships

Each orchestrated capability runs as a standard persistent `Job` via `JobService.create_job(...)` using a deterministic scoped idempotency key:

`intel:{run.id}:{capability}:attempt:{attempt}`

Because `JobWorker._finalize_success()` and `JobWorker._finalize_exception()` invoke `IntelligenceOrchestratorService.on_child_job_update(job_id)` — and `JobWorker.recover_interrupted_jobs()` runs `reconcile_active_runs()` at startup — parent runs advance across workers and survive process restarts cleanly.

---

## 5. Orchestration Execution Flow & 6. Dependency Graph

Defined explicitly in `CAPABILITY_SPECS` (`backend/app/services/intelligence/orchestrator.py`):

- **Stage A (`preparation`)**:
  - `repository.ingest` (`hard_depends_on=[]`, scheduled automatically when `reingest=True`, explicitly requested, or no completed snapshot exists; updates `run.snapshot_id` on completion).
- **Stage B (`core_intelligence` — runs concurrently)**:
  - `analysis.static` (`hard_depends_on=["repository.ingest"]`)
  - `dependency.scan` (`hard_depends_on=["repository.ingest"]`)
  - `architecture.analyze` (`hard_depends_on=["repository.ingest"]`)
- **Stage C (`final_intelligence`)**:
  - `search.index` (`hard_depends_on=["repository.ingest"]` — executes without blocking unnecessarily on Stage B failure).
  - `health.assess` (`hard_depends_on=["repository.ingest"]`, `wait_for_completion_of=["analysis.static", "dependency.scan", "architecture.analyze"]` — waits for Stage B engines to settle terminally so partial or complete `CodebaseHealthAssessment` captures all available results).
  - `cicd.audit` (`optional`, `hard_depends_on=["repository.ingest"]`, `wait_for_completion_of=["analysis.static", "dependency.scan", "architecture.analyze", "health.assess"]`).

Bounded concurrency (`MAX_CONCURRENT_SCHEDULED_STEPS_PER_RUN = 4`) prevents unbounded child job bursts.

---

## 7. Progress Calculation

`calculate_intelligence_progress` computes completion across `N` requested capabilities:

- `succeeded` step contributes `1.0`.
- `running` step contributes `min(0.95, child.progress_percent / 100.0)` so active steps never reach 100% prior to completion.
- `pending_dependency`, `queued`, `failed`, `blocked_by_upstream`, and `cancelled` steps contribute `0.0` so queued, failed, or cancelled work is never shown as completed.
- Progress is clamped monotonically (`>= previous_progress`, `100.0` only when all steps succeed) so retries and cancellations never regress visible progress unexpectedly.

---

## 8. Partial Failure Handling & 9. Retry and Recovery Behavior

- **Hard failure (`repository.ingest`)**: Downstream steps requiring a snapshot transition to `blocked_by_upstream` and the run finalizes as `failed`.
- **Stage B partial failure (e.g. `architecture.analyze` fails)**: Independent engines finish, `health.assess` runs with proportional renormalization on completed inputs, and the run settles as `partially_succeeded`.
- **Selective Retry (`POST /api/v1/intelligence-runs/{run_id}/retry`)**:
  - Verifies `run.snapshot_id` still matches the repository's latest completed snapshot (rejecting stale reuse with `409 Conflict` if the repository advanced).
  - Resets only eligible `failed` / `blocked_by_upstream` steps, bumps attempt numbers for fresh idempotency keys, and leaves all `succeeded` steps untouched.
- **Restart Recovery**: `reconcile_active_runs()` executes inside `JobWorker.recover_interrupted_jobs()` at startup, advancing any active run whose child jobs finished prior to a crash.

---

## 10. Cross-Engine Evidence References

`IntelligenceAggregatorService` (`backend/app/services/intelligence/aggregator.py`) builds read-only summaries and bounded grounded links (capped at `50` links / `500` scanned rows per query) using exact persisted keys:

1. **Correlated Module Hotspots (`module_finding_links`)**: Correlates `AnalysisFinding.file_path` with persisted `ArchitectureRun` graph metrics (`afferent_coupling`, `efferent_coupling`, `instability`), `cycles`, and `ArchitectureViolation` records via normalized path equality.
2. **Vulnerable Dependency -> Module Trace (`dependency_module_links`)**: Links persisted `DependencyVulnerability` advisories (`manifest_path`, `remediation_version`) to importing source modules via `ArchitectureRun.summary_json["graph"]["external_edges"]`.
3. **Health Provenance (`health_provenance`)**: Exposes exact persisted `analysis_run_id`, `dependency_run_id`, `architecture_run_id`, and `snapshot_id` from `CodebaseHealthAssessment`.

---

## 11. API Endpoints (`/api/v1`)

Implemented in `backend/app/api/v1/endpoints/intelligence.py` and `backend/app/schemas/intelligence.py`:

- `POST /api/v1/repositories/{repository_id}/intelligence-runs` (`202 Accepted`)
- `GET /api/v1/repositories/{repository_id}/intelligence-runs` (`status` filter, pagination)
- `GET /api/v1/intelligence-runs/{run_id}` (live step statuses, progress, aggregated refs & evidence links)
- `POST /api/v1/intelligence-runs/{run_id}/cancel`
- `POST /api/v1/intelligence-runs/{run_id}/retry`

---

## 12. Frontend Architecture

Implemented using Obsidian Sentinel tokens without adding a duplicate polling system:

- **`frontend/src/types/intelligence.ts`** & **`frontend/src/services/intelligenceService.ts`**
- **`frontend/src/context/JobContext.tsx` & `useJobContext.ts`**: Extended with `registerJobIds` and `jobUpdateVersion` so child jobs of an intelligence run reuse the single global `/v1/jobs/{id}/status` polling loop.
- **`frontend/src/components/intelligence/RepositoryIntelligenceView.tsx`** & **`frontend/src/pages/RepositoryIntelligencePage.tsx`**
- Integrated into `NavigationTab` (`"intelligence"`), `Sidebar.tsx`, `Header.tsx`, `RepositoryDetailView.tsx` (`"intelligence"` tab), and `App.tsx`.

---

## 13. Database Changes

Alembic migration `backend/alembic/versions/0011_2_0_phase4_intelligence.py` (`0011_2_0_phase4`, single head upgrading from `0010_2_0_phase1`) adds `repository_intelligence_runs` and `intelligence_run_steps` with non-destructive upgrades and full indexes/foreign keys.

---

## 14. Security Considerations & 15. Performance Constraints

- All APIs and queries filter explicitly by `repository_id` ownership and reject mismatched `snapshot_id` references (`404`/`400`).
- Error summaries pass through `sanitize_error_summary()` before persistence to redact credentials/tokens.
- API routes never execute analysis inline; parent row updates lock cleanly (`FOR UPDATE` on PostgreSQL) and child scheduling is bounded (`MAX_CONCURRENT_SCHEDULED_STEPS_PER_RUN = 4`).
- Aggregation queries apply explicit row scan and link caps (`MAX_SCAN_ROWS = 500`, `MAX_EVIDENCE_LINKS = 50`).

---

## 16. Known Limitations & 17. Future Extension Points

- **Multi-user Authentication:** `RepositoryIntelligenceRun.initiated_by` is persisted cleanly (`nullable=True`) to accommodate future user authentication; the current codebase does not include user accounts or RBAC.
- **Future Extensions:** Policy-based automated remediation proposal batching (`remediation.propose` post-Stage C review workflows) and webhook/PR status publishing can subscribe to terminal `RepositoryIntelligenceRun` completion without altering core orchestration invariants.
