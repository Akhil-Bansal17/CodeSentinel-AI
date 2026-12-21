"""Live PostgreSQL 16 concurrency, constraints, reconciliation, and isolation tests for Phase 5.2."""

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
    CodeChunk,
    CodeIndexRun,
    CorrelationGroup,
    CorrelationMembership,
    IntelligenceEvidence,
    Repository,
    RepositoryFile,
    RepositorySnapshot,
)
from backend.app.services.intelligence.correlation_engine import CorrelationEngine
from backend.app.services.intelligence.normalizer import IntelligenceNormalizationPipeline
from backend.tests.test_live_postgresql import POSTGRES_TEST_URL, is_live_postgres_available

pytestmark = pytest.mark.skipif(
    not is_live_postgres_available(),
    reason="Live PostgreSQL test instance not running on port 5433",
)


@pytest.fixture
def pg_corr_session_factory():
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


def _seed_pg_corr_snapshot(SessionFactory, created_repo_ids: List[str]):
    now = datetime.now(timezone.utc)
    with SessionFactory() as db:
        repo = Repository(
            id=str(uuid.uuid4()),
            name=f"pg-corr-{uuid.uuid4().hex[:6]}",
            source_type="local",
            source_identifier=f"/workspace/pg-corr-{uuid.uuid4().hex[:6]}",
            status="completed",
        )
        snap = RepositorySnapshot(
            id=str(uuid.uuid4()),
            repository_id=repo.id,
            status="completed",
            branch="main",
            commit_sha="pg52abc",
            started_at=now,
            completed_at=now,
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
            rule_id="PY-1",
            rule_name="Rule 1",
            title="Finding 1",
            description="desc 1",
            severity="HIGH",
            confidence="HIGH",
            category="SECURITY",
            file_path="src/auth.py",
            start_line=10,
            evidence_summary="ev1",
            fingerprint=f"fp1-{uuid.uuid4().hex}",
        )
        f2 = AnalysisFinding(
            id=str(uuid.uuid4()),
            analysis_run_id=arun.id,
            repository_id=repo.id,
            snapshot_id=snap.id,
            rule_id="PY-2",
            rule_name="Rule 2",
            title="Finding 2",
            description="desc 2",
            severity="MEDIUM",
            confidence="HIGH",
            category="SECURITY",
            file_path="src/auth.py",
            start_line=14,
            evidence_summary="ev2",
            fingerprint=f"fp2-{uuid.uuid4().hex}",
        )
        idx = CodeIndexRun(
            id=str(uuid.uuid4()),
            repository_id=repo.id,
            snapshot_id=snap.id,
            status="completed",
            started_at=now,
            completed_at=now,
        )
        chk = CodeChunk(
            id=str(uuid.uuid4()),
            index_run_id=idx.id,
            repository_id=repo.id,
            snapshot_id=snap.id,
            relative_path="src/auth.py",
            file_name="auth.py",
            language="Python",
            chunk_index=0,
            chunk_type="function",
            symbol_name="check_auth",
            symbol_type="function",
            start_line=5,
            end_line=20,
            content="def check_auth(): pass",
            content_hash="a" * 64,
            chunk_fingerprint="b" * 64,
        )
        db.add_all([repo, snap, rf, arun, f1, f2, idx, chk])
        db.commit()
        created_repo_ids.append(repo.id)

        IntelligenceNormalizationPipeline(db).normalize_snapshot(repo.id, snap.id, persist=True)
        return repo.id, snap.id, f2.id


def test_pg_concurrent_correlation_idempotent_and_unique_constraints(pg_corr_session_factory):
    SessionFactory, created_repo_ids = pg_corr_session_factory
    repo_id, snap_id, _ = _seed_pg_corr_snapshot(SessionFactory, created_repo_ids)

    barrier = threading.Barrier(4, timeout=5.0)

    def run_corr(_idx: int):
        barrier.wait()
        with SessionFactory() as db:
            res, _ = CorrelationEngine(db).correlate_snapshot(repo_id, snap_id, persist=True)
            return res.active_groups_count, res.memberships_count

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(run_corr, range(4)))

    assert len(set(outcomes)) == 1
    expected_groups, expected_mems = outcomes[0]
    assert expected_groups >= 2

    with SessionFactory() as db:
        groups = db.query(CorrelationGroup).filter(CorrelationGroup.snapshot_id == snap_id).all()
        assert len(groups) == expected_groups
        assert db.query(CorrelationMembership).filter(CorrelationMembership.snapshot_id == snap_id).count() == expected_mems

        # Unique constraint rejects duplicate correlation_key on same snapshot
        first = groups[0]
        dup = CorrelationGroup(
            id=str(uuid.uuid4()),
            repository_id=repo_id,
            snapshot_id=snap_id,
            correlation_key=first.correlation_key,
            correlation_type=first.correlation_type,
            title="Duplicate",
            status="active",
            is_contextual=first.is_contextual,
            confidence=first.confidence,
            confidence_tier=first.confidence_tier,
            confidence_method=first.confidence_method,
            confidence_factors_json={},
            explanation="dup",
            limitations="dup",
            rule_id=first.rule_id,
            rule_version=first.rule_version,
            source_engines_json=[],
            last_evaluated_at=datetime.now(timezone.utc),
        )
        db.add(dup)
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()


def test_pg_reconciliation_and_cascade_isolation(pg_corr_session_factory):
    SessionFactory, created_repo_ids = pg_corr_session_factory
    repo1_id, snap1_id, f2_id = _seed_pg_corr_snapshot(SessionFactory, created_repo_ids)
    repo2_id, snap2_id, _ = _seed_pg_corr_snapshot(SessionFactory, created_repo_ids)

    with SessionFactory() as db:
        CorrelationEngine(db).correlate_snapshot(repo1_id, snap1_id, persist=True)
        CorrelationEngine(db).correlate_snapshot(repo2_id, snap2_id, persist=True)

        # Remove f2 evidence in repo1 -> stale groups reconcile to obsolete while repo2 remains untouched
        ev_f2 = db.scalar(
            select(IntelligenceEvidence).where(
                IntelligenceEvidence.snapshot_id == snap1_id,
                IntelligenceEvidence.source_record_id == f2_id,
            )
        )
        db.delete(ev_f2)
        db.commit()

        res, _ = CorrelationEngine(db).correlate_snapshot(repo1_id, snap1_id, persist=True)
        assert res.reconciled_obsolete_count >= 1
        assert db.query(CorrelationGroup).filter(
            CorrelationGroup.repository_id == repo2_id,
            CorrelationGroup.status == "active",
        ).count() >= 2

        # Cascade deleting repo1 cleans up repo1 correlations without touching repo2
        r1 = db.get(Repository, repo1_id)
        db.delete(r1)
        db.commit()
        assert db.query(CorrelationGroup).filter(CorrelationGroup.repository_id == repo1_id).count() == 0
        assert db.query(CorrelationGroup).filter(CorrelationGroup.repository_id == repo2_id).count() >= 2
