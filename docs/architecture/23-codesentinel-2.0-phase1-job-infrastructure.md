# CodeSentinel AI 2.0 — Phase 1: Job Infrastructure Foundation

## 1. Purpose and Architectural Overview

Phase 1 establishes a persistent, transaction-safe job execution foundation so long-running repository ingestion, analysis, indexing, and health operations can migrate from synchronous HTTP execution to asynchronous background processing in subsequent CodeSentinel AI 2.0 phases.

Existing synchronous endpoints and the lightweight in-memory `TaskLifecycleManager` (`backend/app/core/tasks.py`) remain intact during this foundation phase so existing operational metrics and workflows continue functioning without regression.

### Layer Separation

| Layer | Module(s) | Responsibility |
| :--- | :--- | :--- |
| **Models** | `backend/app/models/job.py` | Persistent `Job` SQLAlchemy entity, `JobStatus` enum, explicit lifecycle transition rules, query indexes. |
| **Migrations** | `backend/alembic/versions/0010_2_0_phase1_jobs.py` | Creates the `jobs` table and supporting composite indexes cleanly atop `0009_phase8`. |
| **Schemas** | `backend/app/schemas/job.py` | Request/response validation, bounded payload checks, rejection of embedded raw source code blobs. |
| **Handlers** | `backend/app/handlers/{base,registry,system}.py` | Decoupled `JobHandler` contract, execution `JobContext`, and thread-safe `JobHandlerRegistry`. |
| **Services** | `backend/app/services/job_service.py` | Job creation, listing, atomic claiming, progress updates, retries, cancellation, error sanitization, and stale recovery. |
| **Workers** | `backend/app/workers/job_worker.py` | `JobWorker` claim-execute-finalize runtime supporting sync/async handlers and safe exception rollback. |
| **API** | `backend/app/api/v1/endpoints/jobs.py` | REST endpoints mounted under `/api/v1/jobs`. |

---

## 2. Job Status Definitions & Lifecycle State Machine

Valid statuses (`JobStatus`):

- **`queued`**: Persisted initial state awaiting claim by an eligible worker.
- **`running`**: Claimed atomically by a `worker_id` with `started_at` and `heartbeat_at` set.
- **`succeeded`**: Terminal completion state (`progress_percent = 100.0`, `completed_at` set).
- **`failed`**: Terminal error state after non-idempotent failure, unrecovered interruption, or exhausted retries.
- **`cancelled`**: Terminal cancellation state requested while `queued` or acknowledged cooperatively while `running`.

```
             claim_job / claim_next_job
  [queued] ------------------------------> [running] -----> [succeeded] (terminal)
     |                                       |   |
     | request_cancellation                  |   +--------> [failed]    (terminal)
     v                                       |   |
 [cancelled] (terminal) <--------------------+   +---(retry if is_idempotent & retry_count < max_retries)---> [queued]
```

### Enforced State Transition Rules

- Direct transitions are restricted to:
  - `queued -> running | cancelled`
  - `running -> succeeded | failed | cancelled`
- Terminal states (`succeeded`, `failed`, `cancelled`) reject all subsequent transitions with `409 CONFLICT`.
- Invalid transitions (such as `queued -> succeeded`, `queued -> failed`, or transitions out of terminal states) are rejected by `JobService.validate_transition`.
- Requeuing (`running -> queued`) is permitted strictly inside `JobService.record_failure` and `JobService.recover_stale_jobs` when `is_idempotent=True` and `retry_count < max_retries`.

---

## 3. Job Creation, Claiming, and Worker Execution Flow

1. **Creation (`POST /api/v1/jobs` -> `JobService.create_job`)**:
   - Validates `job_type` pattern, payload JSON size (`<= 64 KB`), and absence of forbidden raw source keys (`source_content`, `file_contents`, `raw_files`, `archive_bytes`, `code_content`, `source_files`).
   - Resolves the registered handler from `JobHandlerRegistry` and runs `handler.validate_payload(payload)`.
   - Verifies optional `repository_id` exists in `repositories`.
   - Enforces unique `idempotency_key` when provided (`409 CONFLICT` on duplicates).
   - Persists `Job` with `status='queued'`; **never executes job work inside HTTP request handlers**.

2. **Worker Claiming (`JobService.claim_next_job`)**:
   - On PostgreSQL, queries candidate `queued` rows in FIFO order `(created_at ASC, id ASC)` with `FOR UPDATE SKIP LOCKED`.
   - Executes an atomic conditional compare-and-set `UPDATE ... WHERE id = :id AND status = 'queued' AND cancel_requested = false` setting `status='running'`, `worker_id`, `started_at`, and `heartbeat_at`.
   - Ensures multiple concurrent workers never claim or execute the same job.

3. **Execution (`JobWorker.run_once` / `JobWorker.arun_once`)**:
   - Injects a `JobContext` wired to DB-backed progress updates (`update_progress`) and cooperative cancellation checks (`is_cancellation_requested`, `check_cancelled`).
   - Rolls back uncommitted handler session changes on exception before recording sanitized failure status.
   - Prevents a job with `cancel_requested=True` from transitioning to `succeeded` on late completion.

---

## 4. Retry, Cancellation, and Recovery Semantics

- **Idempotency Guard**: `is_idempotent` combines caller intent and handler declaration (`bool(is_idempotent and handler.is_idempotent)`). Non-idempotent jobs **never** automatically retry even if `max_retries > 0`.
- **Sanitized Failure Persistence**: All persisted `error_summary` messages pass through `sanitize_error_summary` (redacting connection-string credentials, `Bearer` tokens, `token=`, `password=`, API keys, and GitHub PAT prefixes) and are bounded to 500 characters.
- **Cancellation**:
  - `queued` jobs transition immediately to `cancelled`.
  - `running` jobs record `cancel_requested=True` and `current_stage='cancelling'`. Cooperative handlers detect cancellation via `context.check_cancelled()` / `context.update_progress()`, and `JobWorker` finalizes `running -> cancelled`.
- **Stale / Crashed Worker Recovery (`JobService.recover_stale_jobs`)**:
  - Inspects `running` jobs whose `heartbeat_at` (or `started_at`) is older than `stale_after_seconds`.
  - Finalizes `cancel_requested=True` jobs to `cancelled`, requeues eligible idempotent jobs with remaining retries (`EXECUTION_INTERRUPTED`), and marks non-idempotent or retry-exhausted stale jobs as `failed`.

---

## 5. Database Schema & Indexes

Table: `jobs` (Migration `0010_2_0_phase1`, down revision `0009_phase8`)

Indexes:
- `ix_jobs_status_created` (`status`, `created_at`) — FIFO worker queue polling and status filtering
- `ix_jobs_repository_id` (`repository_id`) — per-repository job history lookup
- `ix_jobs_job_type` (`job_type`) — handler-filtered polling and listings
- `ix_jobs_status_heartbeat` (`status`, `heartbeat_at`) — stale/crashed job recovery scans
- `ix_jobs_repo_type_status` (`repository_id`, `job_type`, `status`) — repository operational queries
- Unique constraint on `idempotency_key` (nullable) — duplicate submission protection

---

## 6. Registering Future Job Handlers

In CodeSentinel AI 2.0 Phase 2+, subsystems (ingestion, static analysis, SCA, architecture, health, search indexing) integrate without modifying `JobWorker` or `JobService` internals:

```python
from typing import Any, Dict, Optional
from backend.app.handlers.base import JobContext, JobHandler
from backend.app.handlers.registry import default_job_registry


class StaticAnalysisJobHandler(JobHandler):
    job_type = "analysis.static"
    is_idempotent = True
    description = "Run deterministic AST static analysis on a snapshot."

    def validate_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        clean = super().validate_payload(payload)
        if not clean.get("snapshot_id"):
            raise ValueError("snapshot_id is required")
        return clean

    async def execute(self, context: JobContext) -> Optional[Dict[str, Any]]:
        context.update_progress(10.0, stage="loading_snapshot")
        # Delegate to AnalysisService(context.db)...
        context.check_cancelled()
        context.update_progress(95.0, stage="finalizing")
        return {"analysis_run_id": "..."}


default_job_registry.register(StaticAnalysisJobHandler())
```

---

## 7. Current Phase 1 Limitations

1. **Worker Process Hosting**: Phase 1 delivers the persistent queue, `JobService`, `JobHandlerRegistry`, and `JobWorker` runtime (`run_once`, `run_pending`, `run_loop`), without spawning an autonomous background daemon inside the FastAPI web server by default.
2. **Cooperative Cancellation Only**: While `running`, cancellation sets `cancel_requested=True` and relies on handler checkpoints (`JobContext.check_cancelled()` / `update_progress()`) or stale recovery rather than OS-level thread/process killing.
3. **Domain Operations Still Synchronous**: Existing Phase 1–8 domain endpoints (`repositories`, `analyses`, `dependencies`, `architecture`, `search/index`) remain synchronous until migrated onto registered handlers in CodeSentinel AI 2.0 Phase 2+.
4. **PostgreSQL vs SQLite Testing**: Concurrent worker `FOR UPDATE SKIP LOCKED` locking is exercised at SQL generation / PostgreSQL dialect level; local offline verification runs against SQLite unless a PostgreSQL instance is provisioned.
