# CodeSentinel AI 2.0 — Phase 2: Async Domain Handler Integration & Worker Runner

## 1. Purpose

Phase 2 connects the core deterministic CodeSentinel intelligence engines to the persistent job system established in Phase 1 and introduces a standalone worker process runtime alongside asynchronous API submission endpoints. Existing synchronous APIs remain intact for backward compatibility.

---

## 2. Registered Job Types & Payload Contracts

| Job Type | Handler Class | Delegated Service | Requires `repository_id` | Payload Parameters | Result Fields Returned |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `system.noop` | `SystemNoopJobHandler` | Built-in baseline | No | `steps` (`1..20`), `message` (`str`) | `status`, `steps_executed`, `message`, `repository_id` |
| `repository.ingest` | `RepositoryIngestJobHandler` | `RepositoryService.ingest_repository` / `reingest_repository` | No for new ingest; Yes for `reingest` | `mode` (`ingest` \| `reingest`), `source_type` (`github` \| `local`), `source_url`, `local_path`, `name`, `default_branch` | `repository_id`, `snapshot_id`, `status`, `snapshot_status`, `file_count`, `source_file_count`, `total_lines_of_code` |
| `analysis.static` | `StaticAnalysisJobHandler` | `AnalysisService.execute_analysis_run` | Yes | `snapshot_id` (optional), `config` (optional dict) | `analysis_run_id`, `repository_id`, `snapshot_id`, `status`, `files_discovered`, `files_analyzed`, `files_skipped`, `findings_count` |
| `dependency.scan` | `DependencyScanJobHandler` | `DependencyDiscoveryService.execute_dependency_run` | Yes | `snapshot_id` (optional), `config` (optional dict) | `dependency_run_id`, `repository_id`, `snapshot_id`, `status`, `manifest_files_count`, `dependencies_discovered`, `dependencies_resolved`, `vulnerabilities_count` |
| `architecture.analyze` | `ArchitectureAnalyzeJobHandler` | `ArchitectureService.execute_architecture_run` | Yes | `snapshot_id` (optional), `policy_override` (dict) or `policy_json` (str) | `architecture_run_id`, `repository_id`, `snapshot_id`, `status`, `modules_analyzed`, `internal_edges_count`, `cycles_count`, `violations_count`, `policy_configured` |
| `search.index` | `SearchIndexJobHandler` | `CodeIndexingService.get_or_create_index` | Yes | `snapshot_id` (optional), `force_reindex` (bool), `local_path_override` (optional str) | `index_run_id`, `repository_id`, `snapshot_id`, `status`, `chunk_count`, `files_indexed`, `files_skipped`, `embedding_provider` |
| `health.assess` | `HealthAssessJobHandler` | `CodebaseHealthService.get_or_compute_health` | Yes | `snapshot_id` (optional) | `assessment_id`, `repository_id`, `snapshot_id`, `status`, `overall_score`, `scoring_version` |

Handlers never duplicate analysis algorithms: they validate inputs, resolve snapshots, report progress via `JobContext`, delegate to existing services, propagate failures cleanly (including explicitly raising when `CodeIndexingService` returns a `failed` `CodeIndexRun`), and return bounded JSON-serializable summaries.

---

## 3. Standalone Worker Entrypoint & Configuration

**Module:** `backend/app/workers/main.py` (`__main__.py` wrapper)

**Launch Command (from repository root):**

```bash
python -m backend.app.workers
```

**CLI Flags & Environment Settings (`backend/app/core/config.py`):**

| CLI Flag | Env Setting | Default | Purpose |
| :--- | :--- | :--- | :--- |
| `--worker-id` | `WORKER_ID` | Auto-generated (`worker-<host>-<pid>-<uuid>`) | Unique worker owner identifier |
| `--poll-interval` | `WORKER_POLL_INTERVAL_SECONDS` | `2.0` | Queue polling interval when idle |
| `--heartbeat-interval` | `WORKER_HEARTBEAT_INTERVAL_SECONDS` | `10.0` | Active running-job heartbeat interval |
| `--stale-after` | `WORKER_STALE_AFTER_SECONDS` | `300` | Heartbeat age threshold for crash recovery |
| `--job-types` | `WORKER_JOB_TYPES` | `None` (all registered types) | Comma-separated handler filter |
| `--run-once` | — | `False` | Process available queued jobs and exit |

Graceful Shutdown: Registers `SIGINT` and `SIGTERM` signal handlers on the main thread, completes the active job cleanly if in flight, exits the polling loop, and calls `dispose_engine()`. FastAPI (`backend/app/main.py`) does **not** start an embedded worker.

---

## 4. Heartbeat Handling & Crash Recovery

- **Isolated Heartbeat Writes (`JobService.touch_heartbeat`):** Uses a separate database session on a daemon background thread running `UPDATE jobs SET heartbeat_at = :now, updated_at = :now WHERE id = :job_id AND status = 'running' AND worker_id = :worker_id`. It never overwrites `status`, `progress_percent`, `cancel_requested`, `result_json`, or `error_summary`.
- **Conflict Prevention:** `JobWorker._heartbeat_guard` signals and joins (`stop_event.set(); thread.join(...)`) the heartbeat thread before `_finalize_success` or `_finalize_exception` commits terminal state transitions.
- **Stale Recovery (`JobService.recover_stale_jobs`):** Distinguishes active long-running jobs (whose `heartbeat_at` advances continuously) from crashed/abandoned jobs whose heartbeat expires past `stale_after_seconds`.

---

## 5. Cooperative Cancellation & Known Limitations

- Handlers verify `context.check_cancelled()` / `context.update_progress()` before and after domain service execution.
- If a cancellation request arrives while a non-interruptible domain call (e.g., an in-progress AST parse or graph build) is already running inside `service.execute_*()`, execution finishes that step cooperatively and `JobWorker` refuses to transition to `succeeded`, finalizing `cancelled` cleanly. Preemptive OS thread/process termination inside database calls is intentionally not performed in Phase 2 to prevent partial corrupted persistence.

---

## 6. Docker Compose Worker Service

`docker-compose.yml` adds a `worker` service (`codesentinel-worker`) alongside `db`, `backend`, and `frontend`:
- Reuses `./backend/Dockerfile` with command `["python", "-m", "backend.app.workers"]`.
- Connects over `codesentinel-internal` to PostgreSQL and starts strictly after `db` (`condition: service_healthy`), independent of the `backend` HTTP container.
- Overrides the container `HEALTHCHECK` (verifying `check_database_health() == "connected"`) and configures `stop_grace_period: 30s` and `restart: unless-stopped`.

---

## 7. Async API Integration & Polling Flow

Existing synchronous endpoints remain untouched for backward compatibility. All async domain endpoints return `HTTP 202 Accepted` with the unified `JobSubmissionResponse` (`job_id`, `job_type`, `status="queued"`, `status_url="/api/v1/jobs/{job_id}/status"`, `job_url="/api/v1/jobs/{job_id}"`) and support optional `Idempotency-Key` headers:

- `GET /api/v1/jobs/types` — Discover registered asynchronous job handlers
- `POST /api/v1/jobs` — Generic persistent job creation (`201 Created`)
- `POST /api/v1/repositories/async` — Async `repository.ingest` (new repository)
- `POST /api/v1/repositories/{repository_id}/reingest/async` — Async `repository.ingest` (re-ingest)
- `POST /api/v1/repositories/{repository_id}/analyses/async` — Async `analysis.static`
- `POST /api/v1/repositories/{repository_id}/dependency-analyses/async` — Async `dependency.scan`
- `POST /api/v1/repositories/{repository_id}/architecture/async` — Async `architecture.analyze`
- `POST /api/v1/repositories/{repository_id}/snapshots/{snapshot_id}/index/async` & `POST /api/v1/search/index/async` — Async `search.index`
- `POST /api/v1/repositories/{repository_id}/health/async` — Async `health.assess`

Clients poll `GET /api/v1/jobs/{job_id}/status` for live progress/stage updates and fetch `GET /api/v1/jobs/{job_id}` upon completion.
