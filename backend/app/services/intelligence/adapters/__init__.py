"""Registry of Phase 5.1 engine normalization adapters."""

from typing import Dict

from backend.app.services.intelligence.adapters.architecture_analysis import ArchitectureAnalysisAdapter
from backend.app.services.intelligence.adapters.base import (
    AdapterBundleAccumulator,
    AdapterContext,
    EngineNormalizationAdapter,
)
from backend.app.services.intelligence.adapters.cicd_audit import CicdAuditAdapter
from backend.app.services.intelligence.adapters.code_indexing import CodeIndexingAdapter
from backend.app.services.intelligence.adapters.codebase_health import CodebaseHealthAdapter
from backend.app.services.intelligence.adapters.dependency_analysis import DependencyAnalysisAdapter
from backend.app.services.intelligence.adapters.static_analysis import StaticAnalysisAdapter
from backend.app.services.intelligence.contracts import SourceEngine

DEFAULT_ENGINE_ADAPTERS: Dict[SourceEngine, EngineNormalizationAdapter] = {
    SourceEngine.STATIC_ANALYSIS: StaticAnalysisAdapter(),
    SourceEngine.DEPENDENCY_ANALYSIS: DependencyAnalysisAdapter(),
    SourceEngine.ARCHITECTURE_ANALYSIS: ArchitectureAnalysisAdapter(),
    SourceEngine.CODEBASE_HEALTH: CodebaseHealthAdapter(),
    SourceEngine.CICD_AUDIT: CicdAuditAdapter(),
    SourceEngine.CODE_INDEXING: CodeIndexingAdapter(),
}

__all__ = [
    "AdapterBundleAccumulator",
    "AdapterContext",
    "ArchitectureAnalysisAdapter",
    "CicdAuditAdapter",
    "CodeIndexingAdapter",
    "CodebaseHealthAdapter",
    "DEFAULT_ENGINE_ADAPTERS",
    "DependencyAnalysisAdapter",
    "EngineNormalizationAdapter",
    "StaticAnalysisAdapter",
]
