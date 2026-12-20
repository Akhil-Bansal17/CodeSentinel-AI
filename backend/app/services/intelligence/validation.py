"""Validation, severity mapping, and path/secret sanitization rules (Phase 5.1)."""

import re
from typing import Any, Dict, Optional, Tuple

from backend.app.core.exceptions import EntityValidationError
from backend.app.services.intelligence.contracts import (
    EntityType,
    NormalizedEntityContract,
    NormalizedEvidenceContract,
    NormalizedSeverity,
    ProvenanceLinkStatus,
    SourceEngine,
    SourceLocationContract,
)
from backend.app.services.intelligence.identity import normalize_repo_relative_path
from backend.app.services.job_service import sanitize_error_summary

_WIN_ABS_PATH_RE = re.compile(r"[A-Za-z]:[\\/][^\s'\"`,;)\]}]+")
_UNIX_HOST_PATH_RE = re.compile(r"(?:^|(?<=[\s'\"=(]))/(?:Users|home|tmp|var|opt|private|mnt|root)/[^\s'\"`,;)\]}]+")
_SECRET_KV_RE = re.compile(
    r"(?i)(?:^|[_\-.])(token|secret|password|passwd|api_key|apikey|authorization|credential|private_key)(?:$|[_\-.])"
)

_STANDARD_SEVERITY_MAP: Dict[str, NormalizedSeverity] = {
    "critical": NormalizedSeverity.CRITICAL,
    "high": NormalizedSeverity.HIGH,
    "medium": NormalizedSeverity.MEDIUM,
    "low": NormalizedSeverity.LOW,
    "info": NormalizedSeverity.INFO,
}

_SYNONYM_SEVERITY_MAP: Dict[str, NormalizedSeverity] = {
    "blocker": NormalizedSeverity.CRITICAL,
    "fatal": NormalizedSeverity.CRITICAL,
    "error": NormalizedSeverity.HIGH,
    "err": NormalizedSeverity.HIGH,
    "major": NormalizedSeverity.HIGH,
    "warn": NormalizedSeverity.MEDIUM,
    "warning": NormalizedSeverity.MEDIUM,
    "moderate": NormalizedSeverity.MEDIUM,
    "minor": NormalizedSeverity.LOW,
    "note": NormalizedSeverity.INFO,
    "informational": NormalizedSeverity.INFO,
}

_HEALTH_STATUS_SEVERITY_MAP: Dict[str, Optional[NormalizedSeverity]] = {
    "critical": NormalizedSeverity.HIGH,
    "warning": NormalizedSeverity.MEDIUM,
    "healthy": NormalizedSeverity.INFO,
    "unavailable": None,
}


def validate_source_engine(raw_engine: str | SourceEngine) -> SourceEngine:
    """Strictly validate source_engine without silently coercing unknown engines."""
    if isinstance(raw_engine, SourceEngine):
        return raw_engine
    clean = str(raw_engine or "").strip().lower()
    try:
        return SourceEngine(clean)
    except ValueError as exc:
        raise EntityValidationError(
            f"Unsupported or unknown source engine '{raw_engine}'. "
            f"Allowed engines: {[e.value for e in SourceEngine]}.",
            details={"source_engine": str(raw_engine)},
        ) from exc


def preserve_severity(
    raw_severity: Optional[str],
    source_engine: SourceEngine,
) -> Tuple[Optional[str], Optional[NormalizedSeverity], Optional[str]]:
    """Preserve exact original severity and apply documented per-engine normalization rules.

    Missing severity stays missing (None) and is never assigned an invented default.
    """
    if raw_severity is None:
        return None, None, None
    original = str(raw_severity).strip()
    if not original:
        return None, None, None

    lowered = original.lower()

    if source_engine == SourceEngine.CODEBASE_HEALTH and lowered in _HEALTH_STATUS_SEVERITY_MAP:
        mapped = _HEALTH_STATUS_SEVERITY_MAP[lowered]
        rule = (
            "health_dimension_unavailable_unmapped"
            if mapped is None
            else "health_dimension_status_map"
        )
        return original, mapped, rule

    if lowered in _STANDARD_SEVERITY_MAP:
        return original, _STANDARD_SEVERITY_MAP[lowered], "exact_lowercase_match"

    if lowered in _SYNONYM_SEVERITY_MAP:
        return original, _SYNONYM_SEVERITY_MAP[lowered], "standard_synonym_map"

    return original, None, "unmapped_original_preserved"


def sanitize_public_text(text: Optional[str], *, max_length: Optional[int] = None) -> str:
    """Redact host filesystem paths and credentials from normalized strings."""
    if text is None:
        return ""
    raw = str(text)
    cleaned = sanitize_error_summary(raw) if len(raw) <= 500 else raw
    cleaned = _WIN_ABS_PATH_RE.sub("<redacted-path>", cleaned)
    cleaned = _UNIX_HOST_PATH_RE.sub("<redacted-path>", cleaned)
    if max_length is not None and len(cleaned) > max_length:
        return cleaned[: max_length - 3] + "..."
    return cleaned


def sanitize_intelligence_metadata(data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Recursively sanitize metadata payloads to prevent secret or host path exposure."""
    if not data or not isinstance(data, dict):
        return {}

    def _clean(val: Any) -> Any:
        if isinstance(val, dict):
            out: Dict[str, Any] = {}
            for k, v in val.items():
                key_str = str(k)
                if _SECRET_KV_RE.search(key_str) and v is not None:
                    out[key_str] = "<redacted>"
                else:
                    out[key_str] = _clean(v)
            return out
        if isinstance(val, list):
            return [_clean(item) for item in val]
        if isinstance(val, str):
            return sanitize_public_text(val)
        return val

    return _clean(data)


def validate_source_location(
    *,
    file_path: Optional[str] = None,
    start_line: Optional[int] = None,
    start_column: Optional[int] = None,
    end_line: Optional[int] = None,
    end_column: Optional[int] = None,
    symbol_name: Optional[str] = None,
    symbol_type: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> Optional[SourceLocationContract]:
    """Validate and construct a SourceLocationContract handling incomplete locations gracefully."""
    norm_path = normalize_repo_relative_path(file_path) if file_path else None

    s_line = start_line if (start_line is not None and start_line >= 1) else None
    s_col = start_column if (start_column is not None and start_column >= 1) else None
    e_line = end_line if (end_line is not None and end_line >= 1) else None
    e_col = end_column if (end_column is not None and end_column >= 1) else None

    if s_line is not None and e_line is not None and e_line < s_line:
        e_line = s_line

    clean_symbol = symbol_name.strip() if symbol_name and symbol_name.strip() else None
    clean_sym_type = symbol_type.strip().lower() if symbol_type and symbol_type.strip() else None
    clean_meta = sanitize_intelligence_metadata(metadata)

    if (
        norm_path is None
        and s_line is None
        and clean_symbol is None
        and not clean_meta
    ):
        return None

    return SourceLocationContract(
        file_path=norm_path,
        start_line=s_line,
        start_column=s_col,
        end_line=e_line,
        end_column=e_col,
        symbol_name=clean_symbol,
        symbol_type=clean_sym_type,
        metadata=clean_meta,
    )


def validate_normalized_entity(entity: NormalizedEntityContract) -> NormalizedEntityContract:
    """Enforce Phase 5.1 structural & snapshot consistency rules on a normalized entity."""
    if not entity.repository_id.strip():
        raise EntityValidationError("Normalized entity requires non-empty repository_id.")
    if entity.entity_type != EntityType.REPOSITORY and not (entity.snapshot_id or "").strip():
        raise EntityValidationError(
            f"Entity type '{entity.entity_type.value}' requires explicit snapshot_id.",
            details={"canonical_key": entity.canonical_key},
        )
    return entity


def validate_normalized_evidence(evidence: NormalizedEvidenceContract) -> NormalizedEvidenceContract:
    """Enforce provenance, snapshot alignment, and repository ownership invariants."""
    validate_source_engine(evidence.source_engine)
    prov = evidence.provenance
    if prov.link_status != ProvenanceLinkStatus.VERIFIED:
        raise EntityValidationError(
            "Unresolved evidence provenance cannot be accepted into verified intelligence store.",
            details={"source_record_id": evidence.source_record_id},
        )
    if prov.repository_id != evidence.repository_id:
        raise EntityValidationError(
            "Provenance repository_id does not match evidence repository_id.",
            details={
                "evidence_repository_id": evidence.repository_id,
                "provenance_repository_id": prov.repository_id,
            },
        )
    if prov.snapshot_id != evidence.snapshot_id:
        raise EntityValidationError(
            "Provenance snapshot_id does not match evidence snapshot_id.",
            details={
                "evidence_snapshot_id": evidence.snapshot_id,
                "provenance_snapshot_id": prov.snapshot_id,
            },
        )
    if not prov.source_record_id.strip():
        raise EntityValidationError("Evidence provenance requires non-empty source_record_id.")
    return evidence
