"""Live PostgreSQL 16 concurrency, JSONB, unique constraints, rollback, and isolation tests (Phase 5.5.1)."""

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
    DependencyRun,
    DependencyVulnerability,
    EngineeringDecision,
    Repository,
    RepositoryDependency,
    RepositoryFile,
    RepositorySnapshot,
    RootCauseCandidate,
)
from backend.app.services.intelligence.correlation_engine import CorrelationEngine
from backend.app.services.intelligence.decision_service import EngineeringDecisionService
from backend.app.services.intelligence.impact_analyzer import ImpactAnalysisService
from backend.app.services.intelligence.normalizer import IntelligenceNormalizationPipeline
from backend.app.services.intelligence.rca_analyzer import RootCauseAnalyzer
from backend.app.services.intelligence.risk_analyzer import RiskAssessmentService
from backend.tests.test_live_postgresql import POSTGRES_TEST_URL, is_live_postgres_available

pytestmark = pytest.mark.skipif(
    not is_live_postgres_available(),
    reason="Live PostgreSQL test instance not running on port 5433",
)


@pytest.fixture
def pg_dec_session_factory():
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


def _seed_pg_decision_snapshot(SessionFactory, created_repo_ids: List[str]):
    now = datetime.now(timezone.utc)
    with SessionFactory() as db:
        repo = Repository(
            id=str(uuid.uuid4()),
            name=f"pg-dec-{uuid.uuid4().hex[:6]}",
            source_type="local",
            source_identifier=f"/workspace/pg-dec-{uuid.uuid4().hex[:6]}",
            status="completed",
        )
        snap = RepositorySnapshot(
            id=str(uuid.uuid4()),
            repository_id=repo.id,
            status="completed",
            branch="main",
            commit_sha="pg551dec",
            started_at=now,
            completed_at=now,
            file_count=2,
            source_file_count=1,
            total_lines_of_code=110,
        )
        rf = RepositoryFile(id=str(uuid.uuid4()), snapshot_id=snap.id, relative_path="src/auth.py", file_name="auth.py", extension=".py", language="Python", category="source")
        arun = AnalysisRun(id=str(uuid.uuid4()), repository_id=repo.id, snapshot_id=snap.id, status="completed", started_at=now, completed_at=now, findings_count=2)
        f1 = AnalysisFinding(id=str(uuid.uuid4()), analysis_run_id=arun.id, repository_id=repo.id, snapshot_id=snap.id, rule_id="PYSEC001", rule_name="Eval", category="SECURITY", severity="CRITICAL", confidence="HIGH", title="Eval", description="Eval", file_path="src/auth.py", start_line=10, evidence_summary="eval(x)", fingerprint=f"fp1-{uuid.uuid4().hex}")
        f2 = AnalysisFinding(id=str(uuid.uuid4()), analysis_run_id=arun.id, repository_id=repo.id, snapshot_id=snap.id, rule_id="CC-1", rule_name="CC", category="COMPLEXITY", severity="HIGH", confidence="HIGH", title="High CC", description="High CC", file_path="src/auth.py", start_line=12, evidence_summary="cc=15", fingerprint=f"fp2-{uuid.uuid4().hex}")
        drun = DependencyRun(id=str(uuid.uuid4()), repository_id=repo.id, snapshot_id=snap.id, status="completed", started_at=now, completed_at=now, dependencies_discovered=1, vulnerabilities_count=1)
        dep = RepositoryDependency(id=str(uuid.uuid4()), dependency_run_id=drun.id, repository_id=repo.id, snapshot_id=snap.id, manifest_path="requirements.txt", ecosystem="pypi", package_name="urllib3", original_package_name="urllib3", resolved_version="1.26.4", parser_name="requirements_parser")
        vuln = DependencyVulnerability(id=str(uuid.uuid4()), dependency_run_id=drun.id, dependency_id=dep.id, repository_id=repo.id, snapshot_id=snap.id, advisory_id="GHSA-pg-551", ecosystem="pypi", package_name="urllib3", resolved_version="1.26.4", affected_range="<1.26.18", severity="CRITICAL", manifest_path="requirements.txt", evidence_summary="Leak", fingerprint=f"fp-v-{uuid.uuid4().hex}")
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
                    "modules": {"src/auth.py": {"path": "src/auth.py"}, "src/api.py": {"path": "src/api.py"}},
                    "internal_edges": [{"source_path": "src/api.py", "target_path": "src/auth.py", "specifier": "src.auth", "line_number": 3}],
                    "external_edges": [{"source_path": "src/auth.py", "target_path": "urllib3", "specifier": "urllib3", "line_number": 1}],
                    "cycles": [{"id": "c1", "modules": ["src/auth.py", "src/api.py"], "length": 2}],
                }
            },
        )
        av = ArchitectureViolation(id=str(uuid.uuid4()), architecture_run_id=arch.id, repository_id=repo.id, snapshot_id=snap.id, rule_id="ARCH-1", policy_id="layers", source_module="src/auth.py", target_module="src/api.py", edge_specifier="src.api", line_number=8, violated_boundary="auth -> api", description="Cycle", remediation="Decouple", severity="HIGH", confidence="HIGH", fingerprint=f"fp-av-{uuid.uuid4().hex}")
        idx = CodeIndexRun(id=str(uuid.uuid4()), repository_id=repo.id, snapshot_id=snap.id, status="completed", started_at=now, completed_at=now, chunk_count=1, files_indexed=1)
        chunk = CodeChunk(id=str(uuid.uuid4()), repository_id=repo.id, snapshot_id=snap.id, index_run_id=idx.id, relative_path="src/auth.py", file_name="auth.py", language="Python", chunk_index=0, chunk_type="function", symbol_name="check_auth", symbol_type="function", start_line=5, end_line=25, content="def check_auth(): pass", content_hash="a" * 64, chunk_fingerprint="b" * 64)

        db.add_all([repo, snap, rf, arun, f1, f2, drun, dep, vuln, arch, av, idx, chunk])
        db.commit()
        created_repo_ids.append(repo.id)

        IntelligenceNormalizationPipeline(db).normalize_snapshot(repo.id, snap.id, persist=True)
        CorrelationEngine(db).correlate_snapshot(repo.id, snap.id, persist=True)
        RootCauseAnalyzer(db).analyze_snapshot(repo.id, snap.id, persist=True)
        ImpactAnalysisService(db).analyze_snapshot(repo.id, snap.id, persist=True)
        RiskAssessmentService(db).assess_snapshot(repo.id, snap.id, persist=True)
        return repo.id, snap.id


def test_pg_decision_concurrency_constraints_policy_versions_and_rollback(pg_dec_session_factory):
    SessionFactory, created_repo_ids = pg_dec_session_factory
    repo_id, snap_id = _seed_pg_decision_snapshot(SessionFactory, created_repo_ids)

    barrier = threading.Barrier(4, timeout=5.0)

    def _run_worker(_idx: int):
        barrier.wait()
        with SessionFactory() as db:
            res, _ = EngineeringDecisionService(db).evaluate_snapshot(repo_id, snap_id, persist=True)
            return res.active_decisions_count

    with ThreadPoolExecutor(max_workers=4) as pool:
        counts = list(pool.map(_run_worker, range(4)))
    assert all(c >= 3 for c in counts)

    with SessionFactory() as db:
        rows_v1 = db.scalars(
            select(EngineeringDecision).where(
                EngineeringDecision.snapshot_id == snap_id,
                EngineeringDecision.policy_version == "1.0.0",
            )
        ).all()
        assert len(rows_v1) == counts[0]
        for r in rows_v1:
            assert isinstance(r.decision_reasons_json, list)
            assert isinstance(r.decision_factors_json, dict)
            assert isinstance(r.existing_remediation_context_json, dict)

        # Unique constraint enforcement + clean rollback
        dup = EngineeringDecision(
            id=str(uuid.uuid4()),
            repository_id=repo_id,
            snapshot_id=snap_id,
            root_cause_candidate_id=rows_v1[0].root_cause_candidate_id,
            decision_key=rows_v1[0].decision_key,
            decision_outcome="action_required",
            status="active",
            title="Duplicate test",
            explanation="Dup",
            confidence_score=0.5,
            confidence_tier="moderate",
            policy_id="decision_policy",
            policy_version="1.0.0",
            last_evaluated_at=datetime.now(timezone.utc),
        )
        db.add(dup)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        # Re-evaluating under newer policy version preserves v1 rows untouched
        res_v2, _ = EngineeringDecisionService(db).evaluate_snapshot(
            repo_id, snap_id, policy_version="2.0.0", persist=True
        )
        assert res_v2.active_decisions_count == len(rows_v1)
        rows_v1_after = db.scalars(
            select(EngineeringDecision).where(
                EngineeringDecision.snapshot_id == snap_id,
                EngineeringDecision.policy_version == "1.0.0",
            )
        ).all()
        assert len(rows_v1_after) == len(rows_v1)

        # Deleting repository cascades cleanly to engineering_decisions
        repo = db.get(Repository, repo_id)
        db.delete(repo)
        db.commit()
        assert (
            db.scalars(
                select(EngineeringDecision).where(EngineeringDecision.repository_id == repo_id)
            ).all()
            == []
        )
