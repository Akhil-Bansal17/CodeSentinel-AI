"""Thread-safe registry mapping job_type identifiers to registered JobHandler instances."""

import threading
from typing import Dict, List, Optional

from backend.app.core.exceptions import EntityValidationError
from backend.app.handlers.base import JobHandler


class JobHandlerRegistry:
    """Decoupled registry allowing platform subsystems to register job handlers cleanly."""

    def __init__(self) -> None:
        self._handlers: Dict[str, JobHandler] = {}
        self._lock = threading.Lock()

    def register(self, handler: JobHandler, *, replace: bool = False) -> None:
        """Register a handler instance under its declared job_type."""
        job_type = (getattr(handler, "job_type", "") or "").strip()
        if not job_type:
            raise ValueError("JobHandler must declare a non-empty 'job_type'.")
        with self._lock:
            if job_type in self._handlers and not replace:
                raise ValueError(f"Handler already registered for job_type '{job_type}'.")
            self._handlers[job_type] = handler

    def unregister(self, job_type: str) -> Optional[JobHandler]:
        """Remove a registered handler by job_type (primarily for isolated tests)."""
        with self._lock:
            return self._handlers.pop(job_type, None)

    def get(self, job_type: str) -> Optional[JobHandler]:
        """Look up a registered handler, or return None if unknown."""
        with self._lock:
            return self._handlers.get(job_type)

    def require(self, job_type: str) -> JobHandler:
        """Return registered handler or raise EntityValidationError."""
        handler = self.get(job_type)
        if handler is None:
            raise EntityValidationError(
                f"Unsupported or unregistered job_type '{job_type}'.",
                details={"job_type": job_type, "registered_job_types": self.list_job_types()},
            )
        return handler

    def has(self, job_type: str) -> bool:
        """Return True if a handler is registered for job_type."""
        with self._lock:
            return job_type in self._handlers

    def list_job_types(self) -> List[str]:
        """Return sorted list of registered job_type identifiers."""
        with self._lock:
            return sorted(self._handlers.keys())

    def list_handlers(self) -> List[JobHandler]:
        """Return all registered handlers ordered deterministically by job_type."""
        with self._lock:
            return [self._handlers[k] for k in sorted(self._handlers.keys())]


default_job_registry = JobHandlerRegistry()
