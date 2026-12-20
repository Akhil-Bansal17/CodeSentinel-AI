"""Live PostgreSQL 16 integration, constraint, concurrency, and isolation tests (Phase 5.1)."""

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
    IntelligenceEntity,
    IntelligenceEvidence,
    IntelligenceEvidenceEntity,
    REPOSITORY_SCOPE_SENTINEL,
    Repository,
    RepositoryFile,
    RepositorySnapshot,
)
from backend.app.services.intelligence.normalizer import IntelligenceNormalizationPipeline
from backend.tests.test_live_postgresql import POSTGRES_TEST_URL, is_live_postgres_available

pytestmark = pytest.mark.skipif(
    not is_live_postgres_available(),
    reason="Live PostgreSQL test instance not running on port 5433",
)


@pytest.fixture
def pg_domain_session_factory():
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


def _seed_pg_snapshot(SessionFactory, created_repo_ids: List[str]):
    now = datetime.now(timezone.utc)
    with SessionFactory() as db:
        repo = Repository(
            id=str(uuid.uuid4()),
            name=f"pg-domain-{uuid.uuid4().hex[:6]}",
            source_type="local",
            source_identifier=f"/workspace/pg-domain-{uuid.uuid4().hex[:6]}",
            status="completed",
        )
        snap = RepositorySnapshot(
            id=str(uuid.uuid4()),
            repository_id=repo.id,
            status="completed",
            branch="main",
            commit_sha="pg51abc",
            started_at=now,
            completed_at=now,
            file_count=2,
            source_file_count=2,
            total_lines_of_code=80,
        )
        rf = RepositoryFile(
            id=str(uuid.uuid4()),
            snapshot_id=snap.id,
            relative_path="src/app.py",
            file_name="app.py",
            extension=".py",
            language="Python",
            category="source",
            line_count=40,
            sha256="e" * 64,
        )
        arun = AnalysisRun(
            id=str(uuid.uuid4()),
            repository_id=repo.id,
            snapshot_id=snap.id,
            status="completed",
            started_at=now,
            completed_at=now,
            files_discovered=1,
            files_analyzed=1,
            findings_count=1,
        )
        afind = AnalysisFinding(
            id=str(uuid.uuid4()),
            analysis_run_id=arun.id,
            repository_id=repo.id,
            snapshot_id=snap.id,
            rule_id="PY-SEC-SHELL",
            rule_name="Subprocess shell=True",
            title="Shell injection risk",
            description="Avoid shell=True",
            severity="HIGH",
            confidence="HIGH",
            category="SECURITY",
            file_path="src/app.py",
            start_line=10,
            evidence_summary="subprocess.run(cmd, shell=True)",
            fingerprint=f"fp-{uuid.uuid4().hex}",
        )
        db.add_all([repo, snap, rf, arun, afind])
        db.commit()
        created_repo_ids.append(repo.id)
        return repo.id, snap.id


def test_pg_persistence_constraints_and_rollback(pg_domain_session_factory):
    SessionFactory, created_repo_ids = pg_domain_session_factory
    repo_id, snap_id = _seed_pg_snapshot(SessionFactory, created_repo_ids)

    with SessionFactory() as db:
        batch = IntelligenceNormalizationPipeline(db).normalize_snapshot(repo_id, snap_id, persist=True)
        assert batch.entities_normalized >= 3
        assert batch.evidence_normalized >= 1
        assert batch.links_normalized >= 1

        # Unique constraint prevents duplicate repository-scoped entities even when snapshot_id IS NULL
        dup_repo_ent = IntelligenceEntity(
            id=str(uuid.uuid4()),
            repository_id=repo_id,
            snapshot_id=None,
            snapshot_scope_key=REPOSITORY_SCOPE_SENTINEL,
            entity_type="repository",
            canonical_key=f"repo:{repo_id}",
            display_name="dup",
        )
        db.add(dup_repo_ent)
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()

        # Foreign-key constraint rejects bogus snapshot_id
        bad_fk = IntelligenceEntity(
            id=str(uuid.uuid4()),
            repository_id=repo_id,
            snapshot_id=str(uuid.uuid4()),
            snapshot_scope_key="missing-snap",
            entity_type="file",
            canonical_key="file:src/missing.py",
            display_name="missing",
        )
        db.add(bad_fk)
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()

        # Transaction rollback leaves valid entity count unchanged
        ent_count_before = db.query(IntelligenceEntity).filter(IntelligenceEntity.repository_id == repo_id).count()
        temp_ent = IntelligenceEntity(
            id=str(uuid.uuid4()),
            repository_id=repo_id,
            snapshot_id=snap_id,
            snapshot_scope_key=snap_id,
            entity_type="file",
            canonical_key="file:src/rolled_back.py",
            display_name="rolled_back.py",
        )
        db.add(temp_ent)
        db.flush()
        db.rollback()
        ent_count_after = db.query(IntelligenceEntity).filter(IntelligenceEntity.repository_id == repo_id).count()
        assert ent_count_after == ent_count_before


def test_pg_concurrent_normalization_and_cascade_isolation(pg_domain_session_factory):
    SessionFactory, created_repo_ids = pg_domain_session_factory
    repo1_id, snap1_id = _seed_pg_snapshot(SessionFactory, created_repo_ids)
    repo2_id, snap2_id = _seed_pg_snapshot(SessionFactory, created_repo_ids)

    barrier = threading.Barrier(4, timeout=5.0)

    def normalize_worker(_idx: int):
        barrier.wait()
        with SessionFactory() as db:
            res = IntelligenceNormalizationPipeline(db).normalize_snapshot(repo1_id, snap1_id, persist=True)
            return res.entities_normalized, res.evidence_normalized, res.links_normalized

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(normalize_worker, range(4)))

    assert len(set(outcomes)) == 1
    exp_ents, exp_evs, exp_links = outcomes[0]

    with SessionFactory() as db:
        IntelligenceNormalizationPipeline(db).normalize_snapshot(repo2_id, snap2_id, persist=True)
        assert db.query(IntelligenceEntity).filter(IntelligenceEntity.repository_id == repo1_id).count() == exp_ents
        assert db.query(IntelligenceEvidence).filter(IntelligenceEvidence.repository_id == repo1_id).count() == exp_evs
        assert db.query(IntelligenceEvidenceEntity).filter(IntelligenceEvidenceEntity.repository_id == repo1_id).count() == exp_links

        # Cascade delete repo1 removes ONLY repo1 intelligence rows, keeping repo2 intact
        r1 = db.scalar(select(Repository).where(Repository.id == repo1_id))
        db.delete(r1)
        db.commit()

        assert db.query(IntelligenceEvidence).filter(IntelligenceEvidence.repository_id == repo1_id).count() == 0
        assert db.query(IntelligenceEvidence).filter(IntelligenceEvidence.repository_id == repo2_id).count() >= 1
