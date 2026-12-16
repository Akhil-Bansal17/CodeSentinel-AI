"""Job handler package and default handler registration."""

from backend.app.handlers.base import JobCancelledException, JobContext, JobHandler
from backend.app.handlers.registry import JobHandlerRegistry, default_job_registry
from backend.app.handlers.system import SystemNoopJobHandler

# Register baseline built-in handlers idempotently
if not default_job_registry.has(SystemNoopJobHandler.job_type):
    default_job_registry.register(SystemNoopJobHandler())

__all__ = [
    "JobCancelledException",
    "JobContext",
    "JobHandler",
    "JobHandlerRegistry",
    "SystemNoopJobHandler",
    "default_job_registry",
]
