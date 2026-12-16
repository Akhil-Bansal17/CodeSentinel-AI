"""Standalone worker runtime entrypoint independent of FastAPI web server.

Launch command (from repository root):
    python -m backend.app.workers
"""

import argparse
import os
import signal
import socket
import threading
from typing import Callable, List, Optional, Sequence
import uuid

from sqlalchemy.orm import Session

from backend.app.core.config import settings
from backend.app.core.database import SessionLocal, check_database_health, dispose_engine
from backend.app.core.logging import logger, setup_logging
import backend.app.handlers  # noqa: F401 - ensure all default and domain handlers are registered
from backend.app.handlers.registry import JobHandlerRegistry, default_job_registry
from backend.app.workers.job_worker import JobWorker


def default_worker_id() -> str:
    """Generate deterministic-prefix unique identity for this worker process."""
    host = socket.gethostname() or "host"
    return f"worker-{host}-{os.getpid()}-{uuid.uuid4().hex[:6]}"


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="backend.app.workers",
        description="CodeSentinel AI 2.0 dedicated background job worker process.",
    )
    parser.add_argument(
        "--worker-id",
        default=settings.WORKER_ID,
        help="Unique worker identifier (defaults to WORKER_ID or generated host-pid-uuid).",
    )
    parser.add_argument(
        "--poll-interval",
        type=float,
        default=settings.WORKER_POLL_INTERVAL_SECONDS,
        help="Polling interval in seconds when the queue is empty.",
    )
    parser.add_argument(
        "--heartbeat-interval",
        type=float,
        default=settings.WORKER_HEARTBEAT_INTERVAL_SECONDS,
        help="Heartbeat refresh interval in seconds for active running jobs.",
    )
    parser.add_argument(
        "--stale-after",
        type=int,
        default=settings.WORKER_STALE_AFTER_SECONDS,
        help="Age threshold in seconds after which stale running jobs are recovered.",
    )
    parser.add_argument(
        "--job-types",
        default=settings.WORKER_JOB_TYPES,
        help="Optional comma-separated list of job_types this worker will claim.",
    )
    parser.add_argument(
        "--run-once",
        action="store_true",
        help="Claim and execute available pending jobs then exit instead of polling continuously.",
    )
    parser.add_argument(
        "--max-jobs",
        type=int,
        default=100,
        help="Maximum jobs processed when --run-once is set.",
    )
    return parser


def _parse_job_types(raw: Optional[str]) -> Optional[List[str]]:
    if not raw:
        return None
    items = [part.strip() for part in raw.split(",") if part.strip()]
    return items or None


def run_worker(
    *,
    worker_id: Optional[str] = None,
    poll_interval_seconds: Optional[float] = None,
    heartbeat_interval_seconds: Optional[float] = None,
    stale_after_seconds: Optional[int] = None,
    job_types: Optional[List[str]] = None,
    run_once: bool = False,
    max_jobs: int = 100,
    max_iterations: Optional[int] = None,
    stop_event: Optional[threading.Event] = None,
    session_factory: Callable[[], Session] = SessionLocal,
    registry: JobHandlerRegistry = default_job_registry,
    dispose_on_exit: bool = True,
) -> int:
    """Initialize logging/database checks and run the background JobWorker safely."""
    setup_logging(log_level=settings.LOG_LEVEL, log_format=settings.LOG_FORMAT)
    settings.validate_production_settings()

    resolved_worker_id = worker_id or settings.WORKER_ID or default_worker_id()
    resolved_poll = (
        poll_interval_seconds
        if poll_interval_seconds is not None
        else settings.WORKER_POLL_INTERVAL_SECONDS
    )
    resolved_hb = (
        heartbeat_interval_seconds
        if heartbeat_interval_seconds is not None
        else settings.WORKER_HEARTBEAT_INTERVAL_SECONDS
    )
    resolved_stale = (
        stale_after_seconds
        if stale_after_seconds is not None
        else settings.WORKER_STALE_AFTER_SECONDS
    )
    resolved_job_types = job_types if job_types is not None else settings.get_worker_job_types()

    shutdown_event = stop_event or threading.Event()

    # Register graceful termination signals when invoked on the main thread
    previous_sigint = None
    previous_sigterm = None
    signals_registered = False
    if threading.current_thread() is threading.main_thread():
        def _handle_shutdown(signum, _frame) -> None:
            logger.info("Worker [%s] received shutdown signal (%s); stopping gracefully.", resolved_worker_id, signum)
            shutdown_event.set()

        try:
            previous_sigint = signal.getsignal(signal.SIGINT)
            signal.signal(signal.SIGINT, _handle_shutdown)
            if hasattr(signal, "SIGTERM"):
                previous_sigterm = signal.getsignal(signal.SIGTERM)
                signal.signal(signal.SIGTERM, _handle_shutdown)
            signals_registered = True
        except Exception:
            signals_registered = False

    db_status = check_database_health()
    logger.info(
        "Starting CodeSentinel worker [%s] (env=%s, db=%s, poll=%.2fs, heartbeat=%.2fs, stale_after=%ds, handlers=%s)",
        resolved_worker_id,
        settings.ENVIRONMENT,
        db_status,
        resolved_poll,
        resolved_hb,
        resolved_stale,
        registry.list_job_types(),
    )

    if db_status != "connected":
        logger.warning(
            "Worker [%s] detected database status '%s' during startup.",
            resolved_worker_id,
            db_status,
        )

    worker = JobWorker(
        session_factory=session_factory,
        registry=registry,
        worker_id=resolved_worker_id,
        job_types=resolved_job_types,
        stale_after_seconds=resolved_stale,
        heartbeat_interval_seconds=resolved_hb,
    )

    try:
        if run_once:
            worker.recover_interrupted_jobs()
            processed = worker.run_pending(max_jobs=max_jobs)
            logger.info("Worker [%s] run-once completed %d job(s).", resolved_worker_id, len(processed))
            return len(processed)

        executed = worker.run_loop(
            poll_interval_seconds=resolved_poll,
            stop_event=shutdown_event,
            max_iterations=max_iterations,
            recover_on_start=True,
        )
        logger.info("Worker [%s] shut down cleanly after executing %d job(s).", resolved_worker_id, executed)
        return executed
    finally:
        if signals_registered:
            try:
                if previous_sigint is not None:
                    signal.signal(signal.SIGINT, previous_sigint)
                if previous_sigterm is not None and hasattr(signal, "SIGTERM"):
                    signal.signal(signal.SIGTERM, previous_sigterm)
            except Exception:
                pass
        if dispose_on_exit:
            dispose_engine()


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint for `python -m backend.app.workers`."""
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    run_worker(
        worker_id=args.worker_id,
        poll_interval_seconds=args.poll_interval,
        heartbeat_interval_seconds=args.heartbeat_interval,
        stale_after_seconds=args.stale_after,
        job_types=_parse_job_types(args.job_types),
        run_once=args.run_once,
        max_jobs=args.max_jobs,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
