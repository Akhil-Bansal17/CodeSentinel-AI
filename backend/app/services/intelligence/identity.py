"""Deterministic, snapshot-aware identity generation and path normalization (Phase 5.1)."""

import hashlib
import re
from typing import Optional
import uuid

from backend.app.services.intelligence.contracts import (
    ENTITY_SCOPE_REPOSITORY,
    EntityReferenceRole,
    EntityType,
    SourceEngine,
)

# Fixed UUIDv5 namespaces so persistent entity, evidence, and link IDs are
# deterministic across processes and Python restarts without relying on hash().
ENTITY_NAMESPACE_UUID = uuid.UUID("7f3d58c2-1d64-4b88-9e2b-90e6e1d30101")
EVIDENCE_NAMESPACE_UUID = uuid.UUID("7f3d58c2-1d64-4b88-9e2b-90e6e1d30102")
LINK_NAMESPACE_UUID = uuid.UUID("7f3d58c2-1d64-4b88-9e2b-90e6e1d30103")

_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:[/\\]+")
_HOST_ROOT_PREFIX_RE = re.compile(
    r"^/(?:Users|home|var|opt|private|mnt|srv)/[^/]+(?:/[^/]+)*/?(?=(?:src|app|backend|frontend|lib|pkg|cmd|internal|tests?|docs?|package\.json|requirements\.txt|pyproject\.toml))",
    re.IGNORECASE,
)


def normalize_repo_relative_path(raw_path: Optional[str]) -> Optional[str]:
    """Normalize a repository path to POSIX relative form without traversal or host roots.

    Preserves repository case semantics so case-sensitive filesystems do not collide.
    """
    if not raw_path or not isinstance(raw_path, str):
        return None
    cleaned = raw_path.strip().replace("\\", "/")
    cleaned = _WINDOWS_DRIVE_RE.sub("", cleaned)
    cleaned = _HOST_ROOT_PREFIX_RE.sub("", cleaned)
    while cleaned.startswith("/"):
        cleaned = cleaned[1:]
    parts = [part for part in cleaned.split("/") if part and part != "." and part != ".."]
    if not parts:
        return None
    return "/".join(parts)


def normalize_package_name(package_name: str, ecosystem: Optional[str] = None) -> str:
    """Normalize dependency package identifiers following ecosystem conventions."""
    clean = (package_name or "").strip().lower()
    eco = (ecosystem or "").strip().lower()
    if eco in ("pypi", "python", "pip"):
        clean = clean.replace("_", "-")
    return clean


def build_repository_canonical_key(repository_id: str) -> str:
    """Return canonical identity key for a Repository entity."""
    return f"repo:{repository_id.strip()}"


def build_snapshot_canonical_key(snapshot_id: str) -> str:
    """Return canonical identity key for a RepositorySnapshot entity."""
    return f"snapshot:{snapshot_id.strip()}"


def build_file_canonical_key(normalized_path: str) -> str:
    """Return canonical identity key for a file within a repository snapshot."""
    return f"file:{normalized_path}"


def build_module_canonical_key(normalized_path: str) -> str:
    """Return canonical identity key for an architectural module within a snapshot."""
    return f"module:{normalized_path}"


def build_dependency_canonical_key(
    ecosystem: str,
    package_name: str,
    resolved_version: Optional[str] = None,
) -> str:
    """Return canonical identity key for a dependency grounded in ecosystem, name, and version."""
    eco = (ecosystem or "unknown").strip().lower()
    pkg = normalize_package_name(package_name, eco)
    ver = (resolved_version or "").strip()
    if ver:
        return f"dep:{eco}:{pkg}@{ver}"
    return f"dep:{eco}:{pkg}"


def build_symbol_canonical_key(
    *,
    normalized_path: str,
    symbol_name: str,
    symbol_type: Optional[str],
    start_line: int,
    end_line: Optional[int],
    fingerprint: Optional[str] = None,
) -> str:
    """Return canonical identity key for a function, class, or indexed symbol.

    Never identifies functions or classes solely by display name.
    """
    stype = (symbol_type or "symbol").strip().lower()
    sname = symbol_name.strip()
    end_val = end_line if end_line is not None else start_line
    fp_suffix = (fingerprint or "")[:12]
    if fp_suffix:
        return f"symbol:{normalized_path}:{stype}:{sname}:L{start_line}-L{end_val}:{fp_suffix}"
    return f"symbol:{normalized_path}:{stype}:{sname}:L{start_line}-L{end_val}"


def derive_entity_id(
    *,
    repository_id: str,
    snapshot_id: Optional[str],
    entity_type: EntityType | str,
    canonical_key: str,
) -> str:
    """Derive a collision-resistant deterministic UUIDv5 entity ID scoped to repo and snapshot."""
    etype = entity_type.value if isinstance(entity_type, EntityType) else str(entity_type)
    scope = snapshot_id.strip() if snapshot_id else ENTITY_SCOPE_REPOSITORY
    seed = f"v1|{repository_id.strip()}|{scope}|{etype}|{canonical_key}"
    return str(uuid.uuid5(ENTITY_NAMESPACE_UUID, seed))


def build_evidence_identity_key(
    *,
    repository_id: str,
    snapshot_id: str,
    source_engine: SourceEngine | str,
    source_record_type: str,
    source_record_id: str,
    version_token: Optional[str] = None,
) -> str:
    """Compute a deterministic SHA-256 identity key for idempotent evidence normalization."""
    engine_val = source_engine.value if isinstance(source_engine, SourceEngine) else str(source_engine)
    raw = "|".join(
        [
            "v1",
            repository_id.strip(),
            snapshot_id.strip(),
            engine_val.strip(),
            source_record_type.strip(),
            source_record_id.strip(),
            (version_token or "").strip(),
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def derive_evidence_id(evidence_key: str) -> str:
    """Derive deterministic UUIDv5 evidence ID from its SHA-256 evidence_key."""
    return str(uuid.uuid5(EVIDENCE_NAMESPACE_UUID, evidence_key))


def derive_evidence_entity_link_id(
    *,
    evidence_id: str,
    entity_id: str,
    relationship_type: EntityReferenceRole | str,
) -> str:
    """Derive deterministic UUIDv5 association ID for an evidence-to-entity edge."""
    rel = relationship_type.value if isinstance(relationship_type, EntityReferenceRole) else str(relationship_type)
    return str(uuid.uuid5(LINK_NAMESPACE_UUID, f"{evidence_id}|{entity_id}|{rel}"))
