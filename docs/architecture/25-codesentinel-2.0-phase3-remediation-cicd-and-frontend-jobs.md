# CodeSentinel AI 2.0 — Phase 3: Remediation & CI/CD Async Handlers + Frontend Job Integration

**Status:** Implemented & Verified  
**Design Identity:** Obsidian Sentinel — High-Precision Engineering Console  
**Scope:** Asynchronous remediation synthesis, asynchronous multi-pillar CI/CD auditing, frontend job orchestration, and live multi-container verification.

---

## 1. Phase 3 Architectural Summary

Phase 3 completes the end-to-end migration from synchronous HTTP blocking workflows to persistent, observable background execution across all platform intelligence domains while preserving existing synchronous API compatibility and human-in-the-loop safety guarantees.

```mermaid
flowchart LR
    UI["Obsidian Sentinel UI<br/>(Domain Screens + GlobalJobsDrawer)"]
    JC["JobContext<br/>(/v1/jobs/{id}/status Polling + sessionStorage)"]
    API["FastAPI v1 Async Routes<br/>(202 Accepted -> JobSubmissionResponse)"]
    PG[("PostgreSQL<br/>jobs + domain tables")]
    WK["Dedicated Worker<br/>(python -m backend.app.workers)"]
    DOM["Domain Engines<br/>(RemediationService / AuditRunner / etc.)"]

    UI -->|"Queue Job / Cancel / Retry"| JC
    JC -->|"POST .../async"| API
    API -->|"enqueue queued Job"| PG
    JC -->|"Poll lightweight /status"| API
    WK -->|"FOR UPDATE SKIP LOCKED + Heartbeat"| PG
    WK -->|"Execute registered handler"| DOM
    DOM -->|"Persist proposal / audit / findings"| PG
    JC -->|"Hydrate terminal /jobs/{id} once"| UI
```

---

## 2. Backend Domain Handlers Added

All Phase 3 handlers are implemented in `backend/app/handlers/domain.py` and registered in `backend/app/handlers/__init__.py` (`register_default_handlers`), bringing total registered platform job types (`GET /api/v1/jobs/types`) to **9**:

1. `system.noop` (foundation verification)
2. `repository.ingest`
3. `analysis.static`
4. `dependency.scan`
5. `architecture.analyze`
6. `search.index`
7. `health.assess`
8. **`remediation.propose`** (Phase 3)
9. **`cicd.audit`** (Phase 3)

### A. `RemediationProposalJobHandler` (`remediation.propose`)
- **Idempotency Flag:** `is_idempotent = False` (prevents automatic or blind retries from duplicating persistent `RemediationProposal` records).
- **Repository Requirement:** `requires_repository = True`.
- **Stage Progression:**
  1. `validating_inputs` (`10%`) — Validates `repository_id` and `finding_id` against persisted `Repository` and `AnalysisFinding`/`DependencyVulnerability` ownership boundaries.
  2. `generating_proposal` (`40%`) — Cooperative cancellation checkpoint, then delegates to `RemediationService.create_proposal(db, repository_id, finding_id)`.
  3. `validating_patch` (`75%`) — Cooperative cancellation checkpoint; captures persisted `RemediationValidation` and failed check details.
  4. `completed` (`100%`) — Returns explicit result payload (`proposal_id`, `proposal_status`, `validation_status`, `validation_passed`, `checks_total`, `checks_passed`, `checks_failed`, `failed_checks`, `requires_human_approval`, `auto_applied: False`, `status_note`).
- **Safety Boundaries Enforced:**
  - Never applies generated patches to disk automatically.
  - Never creates commits, branches, pushes, or pull requests automatically.
  - Explicitly distinguishes **validation** (`VALIDATED` vs `VALIDATION_FAILED`), **human approval** (`APPROVED`/`REJECTED`), and **application** (`APPLIED`).
  - Failed patch validation returns `validation_passed: False`, `validation_status: "VALIDATION_FAILED"`, and itemized `failed_checks` rather than masking validation failure as clean pass.

### B. `CiCdAuditJobHandler` (`cicd.audit`)
- **Idempotency Flag:** `is_idempotent = True`.
- **Repository Requirement:** `requires_repository = True`.
- **Stage Progression:**
  1. `validating_repository` (`10%`) — Verifies repository existence and snapshot selection (`snapshot_id` optional).
  2. `executing_audit` (`40%`) — Cooperative cancellation checkpoint, then delegates to `AuditRunner.execute_audit(db, repository_id, snapshot_id)`.
  3. `generating_reports` (`85%`) — Cooperative cancellation checkpoint; confirms SARIF 2.1.0 and Markdown persistence on `AuditRun`.
  4. `completed` (`100%`) — Returns structured summary (`audit_id`, `overall_status`, `total_checks`, `passed_checks`, `failed_checks`, `warning_checks`, `skipped_checks`, `error_checks`, `total_findings`, `findings_by_severity`, `partial_failure`, `has_sarif`, `has_markdown`).
- **Safety & Partial-Failure Handling:**
  - Surfaces `skipped_checks`, `error_checks`, and `partial_failure: True` explicitly in `result_json` whenever any pillar degrades or errors.

---

## 3. Asynchronous API Submission Endpoints

Existing synchronous endpoints remain intact for backwards compatibility and direct CLI/test usage, alongside non-blocking `202 Accepted` async routes returning `JobSubmissionResponse`:

| Domain | Async Route | Method | Job Type |
|---|---|---|---|
| Remediation | `/api/v1/remediation/proposals/async` | `POST` | `remediation.propose` |
| CI/CD Audit | `/api/v1/cicd/audits/run/async` | `POST` | `cicd.audit` |

Both endpoints enforce repository validation and finding ownership verification **before** enqueueing a job, preventing unauthorized cross-repository references.

---

## 4. Frontend Persistent Job Architecture

### A. Types, Service & Global Polling State
- **`frontend/src/types/job.ts`**: Typed contracts (`JobRecord`, `JobStatusSnapshot`, `JobSubmissionResponse`, `JobTypeInfo`, `JobResultNavigationTarget`) plus deterministic navigation resolver `resolveJobResultTarget(job)` and label formatting.
- **`frontend/src/services/jobService.ts`**: Centralized client for `/v1/jobs`, `/v1/jobs/{id}`, `/v1/jobs/{id}/status`, `/v1/jobs/{id}/cancel`, `/v1/jobs/types`, and all 9 `/async` submission endpoints.
- **`frontend/src/hooks/useJobContext.ts` & `frontend/src/context/JobContext.tsx`**:
  - Tracks active + recent jobs across route navigation.
  - Persists only tracked job IDs in `sessionStorage` (`codesentinel_tracked_job_ids`) and re-hydrates canonical state from the backend API.
  - Polls lightweight `/v1/jobs/{id}/status` every `2000ms` **only while `activeCount > 0`**.
  - Deduplicates concurrent per-job poll requests via `inFlightStatusPollRef`, stops cleanly on unmount, tolerates transient poll failures via `pollWarning`, and fetches full `/v1/jobs/{id}` once upon transitioning to a terminal state (`succeeded`, `failed`, `cancelled`).
  - Exposes `lastCompletionVersionByType` so active domain views automatically refresh their persisted records when relevant background jobs succeed.
  - Enforces safe retry guardrails (`retrySafeJob` only permits `status === "failed"` and `is_idempotent === true`; non-idempotent `remediation.propose` jobs cannot be retried blindly).

### B. Obsidian Sentinel Job UI Primitives
- `frontend/src/components/jobs/JobStatusBadge.tsx`: Distinct monochrome/semantic states for `queued`, `running`, `cancel_requested`, `succeeded`, `failed`, and `cancelled`.
- `frontend/src/components/jobs/JobProgressIndicator.tsx`: Smooth progress bar, percentage readout, and formatted current stage text.
- `frontend/src/components/jobs/JobInlineTracker.tsx`: Compact inline tracker with cancellation controls, idempotent retry CTA, explicit `VALIDATION_FAILED` remediation review alert, and deep-link navigation (`Inspect Result`).
- `frontend/src/components/jobs/JobDetailsPanel.tsx`: Full inspection panel showing worker identity, retry counters, timestamps, error codes, remediation failed checks, and JSON result summary.
- `frontend/src/components/jobs/GlobalJobsDrawer.tsx`: Slide-over monitoring drawer accessible from `Header.tsx` (`Jobs` control with live active badge), supporting status filtering (`All`, `Active`, `Succeeded`, `Failed`, `Cancelled`), cancellation, idempotent resubmission, and direct result navigation across `App.tsx`.

### C. Domain Screen Integrations
Each of the 8 platform intelligence views preserves existing synchronous actions while integrating non-blocking async submission (`Queue ...`), `JobInlineTracker`, cooperative cancellation, safe retry, and automatic reload upon job completion:
- **Repositories** (`AddRepositoryModal.tsx`, `RepositoriesPage.tsx`, `RepositoryHeader.tsx`, `RepositoryDetailView.tsx`)
- **Static & Security Analysis** (`AnalysisPage.tsx`, `RepositoryAnalysisTab.tsx`)
- **Dependencies & SCA** (`DependencyView.tsx`)
- **Architecture & Coupling** (`ArchitectureView.tsx`)
- **Codebase Health** (`CodebaseHealthDashboard.tsx`)
- **Code Search** (`CodeSearchPage.tsx`, including explicit indexing-in-progress warning banner when a `search.index` job is `queued`/`running`)
- **Remediation** (`FindingDetailModal.tsx`, `RemediationPage.tsx`, preserving explicit `VALIDATION_FAILED` distinction)
- **CI/CD & Audits** (`AuditDashboardTab.tsx`, `CiCdAuditPage.tsx`)

---

## 5. Runtime Bug Discovered & Resolved During Full-Stack Verification

While booting the production Docker images (`backend` and `worker`) on Python 3.12, container startup surfaced an unimported typing annotation in `backend/app/services/dependencies/matcher/python_matcher.py` (`NameError: name 'Dict' is not defined` on `_evaluate_osv_events`). Importing `Dict` from `typing` resolved container startup for both `codesentinel-backend` and `codesentinel-worker`, and an AST/import sweep confirmed all backend modules import cleanly.

---

## 6. Known Limitations

1. **Docker Compose Nginx Container Healthcheck**: `frontend/nginx.conf` listens on IPv4 `80`, while the Alpine `wget` probe (`http://localhost:80/`) resolves `localhost` to IPv6 `[::1]` inside Docker bridge networking, marking the frontend container health status `unhealthy` even while HTTP serving and `/api/*` proxying on port `3000` return `200 OK`. Kept `frontend/nginx.conf` and `frontend/Dockerfile` out of Phase 3 edit scope to preserve infrastructure baseline.
2. **Browser DevTools Subagent Unavailable on Host**: Local Chrome remote debugging (`DevToolsActivePort`) was not active in the host environment; live UI browser verification relied on Vite build + Vitest + React Testing Library (`JobIntegration.test.tsx`) plus live HTTP/proxy requests through `http://localhost:3000`.
