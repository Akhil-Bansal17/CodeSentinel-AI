"""Live PostgreSQL 16 concurrency, JSONB, constraints, reconciliation, and isolation tests for Phase 5.3 RCA."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import threading
from typing import List
import uuid

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from backend.app.models import (
    AnalysisFinding,
    AnalysisRun,
    ArchitectureRun,
    ArchitectureViolation,
    CodeChunk,
    CodeIndexRun,
    CorrelationGroup,
    DependencyRun,
    DependencyVulnerability,
    Repository,
    RepositoryDependency,
    RepositoryFile,
    RepositorySnapshot,
    RootCauseCandidate,
)
from backend.app.services.intelligence.correlation_engine import CorrelationEngine
from backend.app.services.intelligence.normalizer import IntelligenceNormalizationPipeline
from backend.app.services.intelligence.rca_analyzer import RootCauseAnalyzer
from backend.app.services.intelligence.rca_contracts import RootCauseStatus
from backend.tests.test_live_postgresql import POSTGRES_TEST_URL, is_live_postgres_available

pytestmark = pytest.mark.skipif(
    not is_live_postgres_available(),
    reason="Live PostgreSQL test instance not running on port 5433",
)


@pytest.fixture
def pg_rca_session_factory():
    engine = create_engine(POSTGRES_TEST_URL, pool_pre_ping=True, pool_size=12, max_overflow=12)
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    created_repo_ids: List[str] = []
    yield SessionFactory, created_repo_ids

    with SessionFactory() as db:
        for rid in created_repo_ids:
            repo = db.get(Repository, rid)
            if repo is not None:
                db.delete(repo)
        db.commit()
    engine.dispose()


def _seed_pg_rca_snapshot(SessionFactory, created_repo_ids: List[str]):
    now = datetime.now(timezone.utc)
    with SessionFactory() as db:
        repo = Repository(
            id=str(uuid.uuid4()),
            name=f"pg-rca-{uuid.uuid4().hex[:6]}",
            source_type="local",
            source_identifier=f"/workspace/pg-rca-{uuid.uuid4().hex[:6]}",
            status="completed",
        )
        snap = RepositorySnapshot(
            id=str(uuid.uuid4()),
            repository_id=repo.id,
            status="completed",
            branch="main",
            commit_sha="pg53rca",
            started_at=now,
            completed_at=now,
            file_count=2,
            source_file_count=1,
            total_lines_of_code=90,
        )
        rf = RepositoryFile(
            id=str(uuid.uuid4()),
            snapshot_id=snap.id,
            relative_path="src/auth.py",
            file_name="auth.py",
            extension=".py",
            language="Python",
            category="source",
        )
        arun = AnalysisRun(
            id=str(uuid.uuid4()),
            repository_id=repo.id,
            snapshot_id=snap.id,
            status="completed",
            started_at=now,
            completed_at=now,
            findings_count=2,
        )
        f1 = AnalysisFinding(
            id=str(uuid.uuid4()),
            analysis_run_id=arun.id,
            repository_id=repo.id,
            snapshot_id=snap.id,
            rule_id="SEC-1",
            rule_name="Token signature bypass",
            category="SECURITY",
            severity="HIGH",
            confidence="HIGH",
            title="Token signature bypass",
            description="Signature check skipped",
            file_path="src/auth.py",
            start_line=10,
            evidence_summary="decode(verify=False)",
            fingerprint=f"fp1-{uuid.uuid4().hex}",
        )
        f2 = AnalysisFinding(
            id=str(uuid.uuid4()),
            analysis_run_id=arun.id,
            repository_id=repo.id,
            snapshot_id=snap.id,
            rule_id="CC-1",
            rule_name="High complexity in authenticate",
            category="COMPLEXITY",
            severity="HIGH",
            confidence="HIGH",
            title="High complexity in authenticate",
            description="Too many branches",
            file_path="src/auth.py",
            start_line=12,
            evidence_summary="cc=16",
            fingerprint=f"fp2-{uuid.uuid4().hex}",
        )
        drun = DependencyRun(
            id=str(uuid.uuid4()),
            repository_id=repo.id,
            snapshot_id=snap.id,
            status="completed",
            started_at=now,
            completed_at=now,
            dependencies_discovered=1,
            vulnerabilities_count=1,
        )
        dep = RepositoryDependency(
            id=str(uuid.uuid4()),
            dependency_run_id=drun.id,
            repository_id=repo.id,
            snapshot_id=snap.id,
            manifest_path="requirements.txt",
            ecosystem="pypi",
            package_name="urllib3",
            original_package_name="urllib3",
            resolved_version="1.26.4",
            parser_name="requirements_parser",
        )
        vuln = DependencyVulnerability(
            id=str(uuid.uuid4()),
            dependency_run_id=drun.id,
            dependency_id=dep.id,
            repository_id=repo.id,
            snapshot_id=snap.id,
            advisory_id="GHSA-pg-rca",
            ecosystem="pypi",
            package_name="urllib3",
            resolved_version="1.26.4",
            affected_range="<1.26.18",
            severity="HIGH",
            manifest_path="requirements.txt",
            evidence_summary="Header leak",
            fingerprint=f"fp-v-{uuid.uuid4().hex}",
        )
        arch = ArchitectureRun(
            id=str(uuid.uuid4()),
            repository_id=repo.id,
            snapshot_id=snap.id,
            status="completed",
            started_at=now,
            completed_at=now,
            modules_analyzed=2,
            cycles_count=1,
            violations_count=1,
            summary_json={
                "graph": {
                    "modules": {
                        "src/auth.py": {"path": "src/auth.py", "language": "Python", "afferent_coupling": 1, "efferent_coupling": 2, "instability": 0.67},
                        "src/core.py": {"path": "src/core.py", "language": "Python", "afferent_coupling": 1, "efferent_coupling": 1, "instability": 0.5},
                    },
                    "internal_edges": [{"source_path": "src/auth.py", "target_path": "src/core.py", "specifier": "src.core", "line_number": 5}],
                    "external_edges": [{"source_path": "src/auth.py", "target_path": "urllib3", "specifier": "urllib3", "line_number": 2}],
                    "cycles": [{"id": "c1", "modules": ["src/auth.py", "src/core.py"], "length": 2}],
                }
            },
        )
        av = ArchitectureViolation(
            id=str(uuid.uuid4()),
            architecture_run_id=arch.id,
            repository_id=repo.id,
            snapshot_id=snap.id,
            rule_id="no_cycles",
            policy_id="layers",
            source_module="src/auth.py",
            target_module="src/core.py",
            edge_specifier="src.core",
            line_number=10,
            violated_boundary="auth -> core",
            description="Circular dependency",
            remediation="Decouple",
            severity="HIGH",
            confidence="HIGH",
            fingerprint=f"fp-av-{uuid.uuid4().hex}",
        )
        idx = CodeIndexRun(
            id=str(uuid.uuid4()),
            repository_id=repo.id,
            snapshot_id=snap.id,
            status="completed",
            started_at=now,
            completed_at=now,
            chunk_count=1,
            files_indexed=1,
        )
        chunk = CodeChunk(
            id=str(uuid.uuid4()),
            repository_id=repo.id,
            snapshot_id=snap.id,
            index_run_id=idx.id,
            relative_path="src/auth.py",
            file_name="auth.py",
            language="Python",
            chunk_index=0,
            chunk_type="function",
            symbol_name="authenticate",
            symbol_type="function",
            start_line=5,
            end_line=25,
            content="def authenticate(): pass",
            content_hash="a" * 64,
            chunk_fingerprint="b" * 64,
        )
        db.add_all([repo, snap, rf, arun, f1, f2, drun, dep, vuln, arch, av, idx, chunk])
        db.commit()
        created_repo_ids.append(repo.id)
        IntelligenceNormalizationPipeline(db).normalize_snapshot(repo.id, snap.id, persist=True)
        CorrelationEngine(db).correlate_snapshot(repo.id, snap.id, persist=True)
        return repo.id, snap.id


def test_pg_rca_persistence_jsonb_concurrency_and_unique_constraints(pg_rca_session_factory):
    SessionFactory, created_repo_ids = pg_rca_session_factory
    repo_id, snap_id = _seed_pg_rca_snapshot(SessionFactory, created_repo_ids)

    barrier = threading.Barrier(4, timeout=5.0)

    def _run_worker(_idx: int):
        barrier.wait()
        with SessionFactory() as db:
            res, _ = RootCauseAnalyzer(db).analyze_snapshot(repo_id, snap_id, persist=True)
            return res.active_candidates_count

    with ThreadPoolExecutor(max_workers=4) as pool:
        counts = list(pool.map(_run_worker, range(4)))

    assert all(c >= 3 for c in counts)

    with SessionFactory() as db:
        rows = db.scalars(
            select(RootCauseCandidate).where(RootCauseCandidate.snapshot_id == snap_id)
        ).all()
        assert len(rows) == counts[0]
        for r in rows:
            assert isinstance(r.evidence_chain_json, list)
            assert isinstance(r.alternative_hypotheses_json, list)
            assert isinstance(r.causal_graph_json, dict)
            assert "verified_relationships" in r.causal_graph_json
            assert "hypothesized_causal_relationships" in r.causal_graph_json

        dup = RootCauseCandidate(
            id=str(uuid.uuid4()),
            repository_id=repo_id,
            snapshot_id=snap_id,
            candidate_key=rows[0].candidate_key,
            candidate_type=rows[0].candidate_type,
            title="Duplicate test",
            description="Dup",
            status="proposed",
            verification_status="unverified",
            confidence_score=0.5,
            confidence_tier="moderate",
            confidence_method="rca_evidence_weighted_v1",
            reasoning_summary="Dup",
            limitations="Dup",
            rule_id=rows[0].rule_id,
            rule_version="1.0.0",
        )
        db.add(dup)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


def test_pg_rca_rejected_preservation_reconciliation_and_cascade(pg_rca_session_factory):
    SessionFactory, created_repo_ids = pg_rca_session_factory
    repo_id, snap_id = _seed_pg_rca_snapshot(SessionFactory, created_repo_ids)

    with SessionFactory() as db:
        res1, _ = RootCauseAnalyzer(db).analyze_snapshot(repo_id, snap_id, persist=True)
        assert res1.active_candidates_count >= 3
        first_row = db.scalars(
            select(RootCauseCandidate).where(RootCauseCandidate.snapshot_id == snap_id)
        ).first()
        assert first_row is not None
        first_id = first_row.id
        first_row.status = RootCauseStatus.REJECTED.value
        db.commit()

        RootCauseAnalyzer(db).analyze_snapshot(repo_id, snap_id, persist=True)
        refreshed = db.get(RootCauseCandidate, first_id)
        assert refreshed is not None and refreshed.status == RootCauseStatus.REJECTED.value

        for cg in db.scalars(select(CorrelationGroup).where(CorrelationGroup.snapshot_id == snap_id)).all():
            cg.status = "obsolete"
        db.commit()

        res2, _ = RootCauseAnalyzer(db).analyze_snapshot(repo_id, snap_id, persist=True)
        assert res2.active_candidates_count == 0
        assert res2.reconciled_obsolete_count >= 2
        refreshed_after = db.get(RootCauseCandidate, first_id)
        assert refreshed_after is not None and refreshed_after.status == RootCauseStatus.REJECTED.value

        repo_row = db.get(Repository, repo_id)
        db.delete(repo_row)
        db.commit()
        remaining = db.scalars(
            select(RootCauseCandidate).where(RootCauseCandidate.repository_id == repo_id)
        ).all()
        assert remaining == []
