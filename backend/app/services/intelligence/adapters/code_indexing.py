"""Adapter normalizing indexed CodeChunk symbols into Function/Class/Symbol entities."""

from typing import Optional

from sqlalchemy import desc, select

from backend.app.core.exceptions import EntityValidationError
from backend.app.models.base import CodeChunk, CodeIndexRun
from backend.app.services.intelligence.adapters.base import (
    AdapterBundleAccumulator,
    AdapterContext,
    EngineNormalizationAdapter,
    utc_now,
)
from backend.app.services.intelligence.contracts import (
    AdapterExtractionResult,
    EntityReferenceRole,
    EvidenceCategory,
    SourceEngine,
)
from backend.app.services.intelligence.entities import (
    build_file_entity,
    build_symbol_entity,
)
from backend.app.services.intelligence.evidence import (
    build_evidence_entity_link,
    build_normalized_evidence,
)
from backend.app.services.intelligence.provenance import (
    attach_provenance,
    verify_snapshot_ownership,
)
from backend.app.services.intelligence.validation import validate_source_location


class CodeIndexingAdapter(EngineNormalizationAdapter):
    """Normalizes persisted CodeIndexRun + CodeChunk records into symbol evidence."""

    source_engine = SourceEngine.CODE_INDEXING

    def _resolve_run(self, ctx: AdapterContext) -> Optional[CodeIndexRun]:
        if ctx.source_run_id:
            return ctx.db.scalar(
                select(CodeIndexRun).where(
                    CodeIndexRun.id == ctx.source_run_id,
                    CodeIndexRun.repository_id == ctx.repository_id,
                    CodeIndexRun.snapshot_id == ctx.snapshot_id,
                )
            )
        return ctx.db.scalar(
            select(CodeIndexRun)
            .where(
                CodeIndexRun.repository_id == ctx.repository_id,
                CodeIndexRun.snapshot_id == ctx.snapshot_id,
                CodeIndexRun.status == "completed",
            )
            .order_by(desc(CodeIndexRun.started_at))
            .limit(1)
        )

    def extract(self, ctx: AdapterContext) -> AdapterExtractionResult:
        acc = AdapterBundleAccumulator(self.source_engine)
        run = self._resolve_run(ctx)
        if run is None:
            return acc.build()

        chunks = list(
            ctx.db.scalars(
                select(CodeChunk)
                .where(
                    CodeChunk.index_run_id == run.id,
                    CodeChunk.repository_id == ctx.repository_id,
                    CodeChunk.snapshot_id == ctx.snapshot_id,
                )
                .order_by(CodeChunk.relative_path, CodeChunk.start_line, CodeChunk.chunk_index)
                .limit(ctx.max_records)
            ).all()
        )
        now = utc_now()

        for chunk in chunks:
            # Grounded symbol evidence focuses on named structural symbols (functions/classes/methods)
            # or code blocks while always preserving coordinate traceability.
            try:
                verify_snapshot_ownership(
                    expected_repository_id=ctx.repository_id,
                    expected_snapshot_id=ctx.snapshot_id,
                    record_repository_id=chunk.repository_id,
                    record_snapshot_id=chunk.snapshot_id,
                    source_record_type="CodeChunk",
                    source_record_id=chunk.id,
                )
                file_entity = acc.add_entity(
                    build_file_entity(
                        repository_id=ctx.repository_id,
                        snapshot_id=ctx.snapshot_id,
                        file_path=chunk.relative_path,
                        language=chunk.language,
                        source_record_id=chunk.id,
                        source_record_type="CodeChunk.relative_path",
                        timestamp=now,
                    )
                )
                symbol_entity = None
                if chunk.symbol_name and chunk.symbol_name.strip():
                    symbol_entity = acc.add_entity(
                        build_symbol_entity(
                            repository_id=ctx.repository_id,
                            snapshot_id=ctx.snapshot_id,
                            file_path=chunk.relative_path,
                            symbol_name=chunk.symbol_name,
                            symbol_type=chunk.symbol_type or chunk.chunk_type,
                            start_line=chunk.start_line,
                            end_line=chunk.end_line,
                            language=chunk.language,
                            source_chunk_id=chunk.id,
                            chunk_fingerprint=chunk.chunk_fingerprint,
                            timestamp=now,
                        )
                    )

                location = validate_source_location(
                    file_path=chunk.relative_path,
                    start_line=chunk.start_line,
                    start_column=chunk.start_column,
                    end_line=chunk.end_line,
                    end_column=chunk.end_column,
                    symbol_name=chunk.symbol_name,
                    symbol_type=chunk.symbol_type or chunk.chunk_type,
                )
                provenance = attach_provenance(
                    source_engine=self.source_engine,
                    source_record_type="CodeChunk",
                    source_record_id=chunk.id,
                    source_run_id=run.id,
                    repository_id=ctx.repository_id,
                    snapshot_id=ctx.snapshot_id,
                    intelligence_run_id=ctx.intelligence_run_id,
                    child_job_id=ctx.child_job_id,
                    source_created_at=chunk.created_at,
                    normalized_at=now,
                )
                label = (
                    f"{chunk.symbol_type or 'symbol'} {chunk.symbol_name}"
                    if chunk.symbol_name
                    else f"{chunk.chunk_type} chunk #{chunk.chunk_index}"
                )
                ev = build_normalized_evidence(
                    repository_id=ctx.repository_id,
                    snapshot_id=ctx.snapshot_id,
                    source_engine=self.source_engine,
                    source_record_type="CodeChunk",
                    source_record_id=chunk.id,
                    evidence_category=EvidenceCategory.SYMBOL_EVIDENCE,
                    title=f"Indexed {label} in {chunk.relative_path}",
                    description=(
                        f"Indexed {chunk.language} {label} at lines {chunk.start_line}-{chunk.end_line}."
                    ),
                    raw_severity=None,
                    version_token=chunk.chunk_fingerprint,
                    location=location,
                    metadata={
                        "chunk_index": chunk.chunk_index,
                        "chunk_type": chunk.chunk_type,
                        "symbol_name": chunk.symbol_name,
                        "symbol_type": chunk.symbol_type,
                        "language": chunk.language,
                        "chunk_fingerprint": chunk.chunk_fingerprint,
                        "content_hash": chunk.content_hash,
                    },
                    provenance=provenance,
                    source_created_at=chunk.created_at,
                    normalized_at=now,
                )
                acc.add_evidence(ev)
                acc.add_link(
                    ev.id,
                    build_evidence_entity_link(
                        evidence=ev,
                        entity=file_entity,
                        relationship_type=EntityReferenceRole.AFFECTED_FILE,
                        created_at=now,
                    ),
                )
                if symbol_entity is not None:
                    acc.add_link(
                        ev.id,
                        build_evidence_entity_link(
                            evidence=ev,
                            entity=symbol_entity,
                            relationship_type=EntityReferenceRole.AFFECTED_SYMBOL,
                            created_at=now,
                        ),
                    )
            except EntityValidationError as exc:
                acc.reject(
                    source_record_type="CodeChunk",
                    source_record_id=getattr(chunk, "id", None),
                    reason_code="validation_error",
                    message=exc.message,
                )

        return acc.build()
