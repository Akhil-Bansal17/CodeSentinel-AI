"""Job handler package and default handler registration."""

from backend.app.handlers.base import JobCancelledException, JobContext, JobHandler
from backend.app.handlers.domain import (
    ArchitectureAnalyzeJobHandler,
    DependencyScanJobHandler,
    HealthAssessJobHandler,
    RepositoryIngestJobHandler,
    SearchIndexJobHandler,
    StaticAnalysisJobHandler,
)
from backend.app.handlers.registry import JobHandlerRegistry, default_job_registry
from backend.app.handlers.system import SystemNoopJobHandler


def register_default_handlers(registry: JobHandlerRegistry = default_job_registry) -> JobHandlerRegistry:
    """Register baseline and domain job handlers idempotently."""
    handlers = (
        SystemNoopJobHandler(),
        RepositoryIngestJobHandler(),
        StaticAnalysisJobHandler(),
        DependencyScanJobHandler(),
        ArchitectureAnalyzeJobHandler(),
        SearchIndexJobHandler(),
        HealthAssessJobHandler(),
    )
    for handler in handlers:
        if not registry.has(handler.job_type):
            registry.register(handler)
    return registry


register_default_handlers(default_job_registry)

__all__ = [
    "ArchitectureAnalyzeJobHandler",
    "DependencyScanJobHandler",
    "HealthAssessJobHandler",
    "JobCancelledException",
    "JobContext",
    "JobHandler",
    "JobHandlerRegistry",
    "RepositoryIngestJobHandler",
    "SearchIndexJobHandler",
    "StaticAnalysisJobHandler",
    "SystemNoopJobHandler",
    "default_job_registry",
    "register_default_handlers",
]
