"""Normalized engineering entity builders grounded in repository data (Phase 5.1)."""

from datetime import datetime, timezone
from typing import Any, Dict, Optional

from backend.app.core.exceptions import EntityValidationError
from backend.app.services.intelligence.contracts import EntityType, NormalizedEntityContract
from backend.app.services.intelligence.identity import (
    build_dependency_canonical_key,
    build_file_canonical_key,
    build_module_canonical_key,
    build_repository_canonical_key,
    build_snapshot_canonical_key,
    build_symbol_canonical_key,
    derive_entity_id,
    normalize_package_name,
    normalize_repo_relative_path,
)
from backend.app.services.intelligence.validation import (
    sanitize_intelligence_metadata,
    validate_normalized_entity,
)


def _make_entity(
    *,
    repository_id: str,
    snapshot_id: Optional[str],
    entity_type: EntityType,
    canonical_key: str,
    display_name: str,
    normalized_path: Optional[str] = None,
    language: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    source_reference: Optional[Dict[str, Any]] = None,
    timestamp: Optional[datetime] = None,
) -> NormalizedEntityContract:
    now = timestamp or datetime.now(timezone.utc)
    entity = NormalizedEntityContract(
        id=derive_entity_id(
            repository_id=repository_id,
            snapshot_id=snapshot_id,
            entity_type=entity_type,
            canonical_key=canonical_key,
        ),
        repository_id=repository_id,
        snapshot_id=snapshot_id,
        entity_type=entity_type,
        canonical_key=canonical_key,
        display_name=display_name[:512],
        normalized_path=normalized_path,
        language=language,
        metadata=sanitize_intelligence_metadata(metadata),
        source_reference=sanitize_intelligence_metadata(source_reference),
        created_at=now,
        updated_at=now,
    )
    return validate_normalized_entity(entity)


def build_repository_entity(
    *,
    repository_id: str,
    name: str,
    source_type: str,
    metadata: Optional[Dict[str, Any]] = None,
    timestamp: Optional[datetime] = None,
) -> NormalizedEntityContract:
    """Build a normalized Repository entity."""
    return _make_entity(
        repository_id=repository_id,
        snapshot_id=None,
        entity_type=EntityType.REPOSITORY,
        canonical_key=build_repository_canonical_key(repository_id),
        display_name=name or repository_id,
        metadata={"source_type": source_type, **(metadata or {})},
        source_reference={"record_type": "Repository", "record_id": repository_id},
        timestamp=timestamp,
    )


def build_snapshot_entity(
    *,
    repository_id: str,
    snapshot_id: str,
    branch: Optional[str] = None,
    commit_sha: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    timestamp: Optional[datetime] = None,
) -> NormalizedEntityContract:
    """Build a normalized RepositorySnapshot entity."""
    label = f"{branch or 'snapshot'}@{commit_sha[:8]}" if commit_sha else (branch or snapshot_id)
    return _make_entity(
        repository_id=repository_id,
        snapshot_id=snapshot_id,
        entity_type=EntityType.REPOSITORY_SNAPSHOT,
        canonical_key=build_snapshot_canonical_key(snapshot_id),
        display_name=label,
        metadata={"branch": branch, "commit_sha": commit_sha, **(metadata or {})},
        source_reference={"record_type": "RepositorySnapshot", "record_id": snapshot_id},
        timestamp=timestamp,
    )


def build_file_entity(
    *,
    repository_id: str,
    snapshot_id: str,
    file_path: str,
    language: Optional[str] = None,
    source_record_id: Optional[str] = None,
    source_record_type: str = "RepositoryFile",
    metadata: Optional[Dict[str, Any]] = None,
    timestamp: Optional[datetime] = None,
) -> NormalizedEntityContract:
    """Build a normalized File entity with POSIX relative path identity."""
    norm_path = normalize_repo_relative_path(file_path)
    if not norm_path:
        raise EntityValidationError(f"Invalid empty file path for file entity: {file_path!r}")
    return _make_entity(
        repository_id=repository_id,
        snapshot_id=snapshot_id,
        entity_type=EntityType.FILE,
        canonical_key=build_file_canonical_key(norm_path),
        display_name=norm_path,
        normalized_path=norm_path,
        language=language,
        metadata=metadata,
        source_reference={
            "record_type": source_record_type,
            "record_id": source_record_id or norm_path,
        },
        timestamp=timestamp,
    )


def build_module_entity(
    *,
    repository_id: str,
    snapshot_id: str,
    module_path: str,
    language: Optional[str] = None,
    source_run_id: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    timestamp: Optional[datetime] = None,
) -> NormalizedEntityContract:
    """Build a normalized architectural Module entity grounded in ArchitectureRun graph data."""
    norm_path = normalize_repo_relative_path(module_path)
    if not norm_path:
        raise EntityValidationError(f"Invalid empty module path for module entity: {module_path!r}")
    return _make_entity(
        repository_id=repository_id,
        snapshot_id=snapshot_id,
        entity_type=EntityType.MODULE,
        canonical_key=build_module_canonical_key(norm_path),
        display_name=norm_path,
        normalized_path=norm_path,
        language=language,
        metadata=metadata,
        source_reference={
            "record_type": "ArchitectureModule",
            "record_id": f"{source_run_id or 'graph'}:{norm_path}",
            "architecture_run_id": source_run_id,
        },
        timestamp=timestamp,
    )


def build_dependency_entity(
    *,
    repository_id: str,
    snapshot_id: str,
    ecosystem: str,
    package_name: str,
    resolved_version: Optional[str] = None,
    source_record_id: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    timestamp: Optional[datetime] = None,
) -> NormalizedEntityContract:
    """Build a normalized Dependency entity keyed by ecosystem, package name, and version."""
    eco = (ecosystem or "").strip().lower()
    if not eco or not (package_name or "").strip():
        raise EntityValidationError("Dependency entity requires non-empty ecosystem and package_name.")
    norm_pkg = normalize_package_name(package_name, eco)
    ver = resolved_version.strip() if resolved_version and resolved_version.strip() else None
    display = f"{eco}:{norm_pkg}@{ver}" if ver else f"{eco}:{norm_pkg}"
    return _make_entity(
        repository_id=repository_id,
        snapshot_id=snapshot_id,
        entity_type=EntityType.DEPENDENCY,
        canonical_key=build_dependency_canonical_key(eco, norm_pkg, ver),
        display_name=display,
        metadata={
            "ecosystem": eco,
            "package_name": norm_pkg,
            "resolved_version": ver,
            **(metadata or {}),
        },
        source_reference={
            "record_type": "RepositoryDependency",
            "record_id": source_record_id or display,
        },
        timestamp=timestamp,
    )


def build_symbol_entity(
    *,
    repository_id: str,
    snapshot_id: str,
    file_path: str,
    symbol_name: str,
    symbol_type: Optional[str],
    start_line: int,
    end_line: Optional[int],
    language: Optional[str] = None,
    source_chunk_id: Optional[str] = None,
    chunk_fingerprint: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    timestamp: Optional[datetime] = None,
) -> NormalizedEntityContract:
    """Build a normalized Function, Class, or Symbol entity anchored to file coordinates."""
    norm_path = normalize_repo_relative_path(file_path)
    if not norm_path or not (symbol_name or "").strip():
        raise EntityValidationError("Symbol entity requires valid file_path and symbol_name.")

    stype = (symbol_type or "symbol").strip().lower()
    if stype in ("function", "async_function", "method", "arrow_function"):
        entity_type = EntityType.FUNCTION
    elif stype in ("class", "class_definition", "class_declaration"):
        entity_type = EntityType.CLASS
    else:
        entity_type = EntityType.SYMBOL

    clean_name = symbol_name.strip()
    canonical_key = build_symbol_canonical_key(
        normalized_path=norm_path,
        symbol_name=clean_name,
        symbol_type=stype,
        start_line=max(1, start_line),
        end_line=end_line,
        fingerprint=chunk_fingerprint,
    )
    return _make_entity(
        repository_id=repository_id,
        snapshot_id=snapshot_id,
        entity_type=entity_type,
        canonical_key=canonical_key,
        display_name=f"{norm_path}::{clean_name}",
        normalized_path=norm_path,
        language=language,
        metadata={
            "symbol_name": clean_name,
            "symbol_type": stype,
            "start_line": max(1, start_line),
            "end_line": end_line,
            **(metadata or {}),
        },
        source_reference={
            "record_type": "CodeChunk",
            "record_id": source_chunk_id or canonical_key,
        },
        timestamp=timestamp,
    )
