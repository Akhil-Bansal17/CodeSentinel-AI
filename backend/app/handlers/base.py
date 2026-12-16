"""Base abstractions and execution context for registered CodeSentinel AI 2.0 job handlers."""

from abc import ABC, abstractmethod
from typing import Any, Callable, Dict, Optional

from sqlalchemy.orm import Session


class JobCancelledException(Exception):
    """Raised cooperatively inside a job handler when cancellation has been requested."""


class JobContext:
    """Execution context injected into a job handler during worker execution.

    Provides safe access to validated job inputs, progress reporting, and
    cooperative cancellation checks backed by the job lifecycle service.
    """

    def __init__(
        self,
        *,
        job_id: str,
        job_type: str,
        repository_id: Optional[str],
        payload: Dict[str, Any],
        db: Session,
        progress_callback: Callable[[float, Optional[str]], None],
        cancellation_check_callback: Callable[[], bool],
    ) -> None:
        self.job_id = job_id
        self.job_type = job_type
        self.repository_id = repository_id
        self.payload = dict(payload)
        self.db = db
        self._progress_callback = progress_callback
        self._cancellation_check_callback = cancellation_check_callback

    def is_cancellation_requested(self) -> bool:
        """Check persistent state to determine whether cancellation was requested."""
        return bool(self._cancellation_check_callback())

    def check_cancelled(self, message: str = "Job cancelled cooperatively during execution.") -> None:
        """Abort execution cleanly by raising JobCancelledException if cancelled."""
        if self.is_cancellation_requested():
            raise JobCancelledException(message)

    def update_progress(self, progress_percent: float, stage: Optional[str] = None) -> None:
        """Persist job progress and verify cancellation has not been requested."""
        self.check_cancelled()
        self._progress_callback(progress_percent, stage)


class JobHandler(ABC):
    """Abstract contract implemented by asynchronous job handlers."""

    job_type: str = ""
    is_idempotent: bool = True
    requires_repository: bool = False
    description: str = ""

    def validate_payload(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Validate or normalize handler-specific payload parameters.

        Raise ValueError / ValidationError when parameters are invalid.
        """
        if not isinstance(payload, dict):
            raise ValueError("Job payload must be a JSON object.")
        return dict(payload)

    @abstractmethod
    def execute(self, context: JobContext) -> Optional[Dict[str, Any]]:
        """Execute the job work using context. May be synchronous or an async coroutine."""
        raise NotImplementedError
