"""Live PostgreSQL 16 concurrency, JSONB, unique constraints, and isolation tests for Phase 5.4."""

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
    ImpactAnalysis,
    ImpactNode,
    Repository,
    RepositoryDependency,
    RepositoryFile,
    RepositorySnapshot,
    RiskAssessment,
    RootCauseCandidate,
)
from backend.app.services.intelligence.correlation_engine import CorrelationEngine
from backend.app.services.intelligence.impact_analyzer import ImpactAnalysisService
from backend.app.services.intelligence.normalizer import IntelligenceNormalizationPipeline
from backend.app.services.intelligence.rca_analyzer import RootCauseAnalyzer
from backend.app.services.intelligence.rca_contracts import RootCauseStatus
from backend.app.services.intelligence.risk_analyzer import RiskAssessmentService
from backend.tests.test_live_postgresql import POSTGRES_TEST_URL, is_live_postgres_available

pytestmark = pytest.mark.skipif(
    not is_live_postgres_available(),
    reason="Live PostgreSQL test instance not running on port 5433",
)


@pytest.fixture
def pg_ir_session_factory():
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


def _seed_pg_ir_snapshot(SessionFactory, created_repo_ids: List[str]):
    now = datetime.now(timezone.utc)
    with SessionFactory() as db:
        repo = Repository(
            id=str(uuid.uuid4()),
            name=f"pg-ir-{uuid.uuid4().hex[:6]}",
            source_type="local",
            source_identifier=f"/workspace/pg-ir-{uuid.uuid4().hex[:6]}",
            status="completed",
        )
        snap = RepositorySnapshot(
            id=str(uuid.uuid4()),
            repository_id=repo.id,
            status="completed",
            branch="main",
            commit_sha="pg54ir",
            started_at=now,
            completed_at=now,
            file_count=3,
            source_file_count=2,
            total_lines_of_code=150,
        )
        rf1 = RepositoryFile(id=str(uuid.uuid4()), snapshot_id=snap.id, relative_path="src/auth.py", file_name="auth.py", extension=".py", language="Python", category="source")
        rf2 = RepositoryFile(id=str(uuid.uuid4()), snapshot_id=snap.id, relative_path="src/api.py", file_name="api.py", extension=".py", language="Python", category="source")
        arun = AnalysisRun(id=str(uuid.uuid4()), repository_id=repo.id, snapshot_id=snap.id, status="completed", started_at=now, completed_at=now, findings_count=2)
        f1 = AnalysisFinding(
            id=str(uuid.uuid4()),
            analysis_run_id=arun.id,
            repository_id=repo.id,
            snapshot_id=snap.id,
            rule_id="SEC-1",
            rule_name="Auth check bypassed",
            category="SECURITY",
            severity="CRITICAL",
            confidence="HIGH",
            title="Auth signature bypassed",
            description="Signature check skipped",
            file_path="src/auth.py",
            start_line=10,
            evidence_summary="verify=False",
            fingerprint=f"fp1-{uuid.uuid4().hex}",
        )
        f2 = AnalysisFinding(
            id=str(uuid.uuid4()),
            analysis_run_id=arun.id,
            repository_id=repo.id,
            snapshot_id=snap.id,
            rule_id="CC-1",
            rule_name="Complexity high",
            category="COMPLEXITY",
            severity="HIGH",
            confidence="HIGH",
            title="Complex verify_user",
            description="Too many branches",
            file_path="src/auth.py",
            start_line=12,
            evidence_summary="cc=15",
            fingerprint=f"fp2-{uuid.uuid4().hex}",
        )
        drun = DependencyRun(id=str(uuid.uuid4()), repository_id=repo.id, snapshot_id=snap.id, status="completed", started_at=now, completed_at=now, dependencies_discovered=1, vulnerabilities_count=1)
        dep = RepositoryDependency(id=str(uuid.uuid4()), dependency_run_id=drun.id, repository_id=repo.id, snapshot_id=snap.id, manifest_path="requirements.txt", ecosystem="pypi", package_name="urllib3", original_package_name="urllib3", resolved_version="1.26.4", parser_name="requirements_parser")
        vuln = DependencyVulnerability(id=str(uuid.uuid4()), dependency_run_id=drun.id, dependency_id=dep.id, repository_id=repo.id, snapshot_id=snap.id, advisory_id="GHSA-pg-54", ecosystem="pypi", package_name="urllib3", resolved_version="1.26.4", affected_range="<1.26.18", severity="CRITICAL", manifest_path="requirements.txt", evidence_summary="Leak", fingerprint=f"fp-v-{uuid.uuid4().hex}")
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
                        "src/auth.py": {"path": "src/auth.py", "language": "Python"},
                        "src/api.py": {"path": "src/api.py", "language": "Python"},
                    },
                    "internal_edges": [{"source_path": "src/api.py", "target_path": "src/auth.py", "specifier": "src.auth", "line_number": 3}],
                    "external_edges": [{"source_path": "src/auth.py", "target_path": "urllib3", "specifier": "urllib3", "line_number": 1}],
                    "cycles": [{"id": "c1", "modules": ["src/auth.py", "src/api.py"], "length": 2}],
                }
            },
        )
        av = ArchitectureViolation(id=str(uuid.uuid4()), architecture_run_id=arch.id, repository_id=repo.id, snapshot_id=snap.id, rule_id="no_cycles", policy_id="layers", source_module="src/auth.py", target_module="src/api.py", edge_specifier="src.api", line_number=8, violated_boundary="auth -> api", description="Cycle", remediation="Decouple", severity="HIGH", confidence="HIGH", fingerprint=f"fp-av-{uuid.uuid4().hex}")
        idx = CodeIndexRun(id=str(uuid.uuid4()), repository_id=repo.id, snapshot_id=snap.id, status="completed", started_at=now, completed_at=now, chunk_count=1, files_indexed=1)
        chunk = CodeChunk(id=str(uuid.uuid4()), repository_id=repo.id, snapshot_id=snap.id, index_run_id=idx.id, relative_path="src/auth.py", file_name="auth.py", language="Python", chunk_index=0, chunk_type="function", symbol_name="verify_user", symbol_type="function", start_line=5, end_line=25, content="def verify_user(): pass", content_hash="a" * 64, chunk_fingerprint="b" * 64)

        db.add_all([repo, snap, rf1, rf2, arun, f1, f2, drun, dep, vuln, arch, av, idx, chunk])
        db.commit()
        created_repo_ids.append(repo.id)
        IntelligenceNormalizationPipeline(db).normalize_snapshot(repo.id, snap.id, persist=True)
        CorrelationEngine(db).correlate_snapshot(repo.id, snap.id, persist=True)
        RootCauseAnalyzer(db).analyze_snapshot(repo.id, snap.id, persist=True)
        return repo.id, snap.id


def test_pg_impact_and_risk_concurrency_jsonb_and_unique_constraints(pg_ir_session_factory):
    SessionFactory, created_repo_ids = pg_ir_session_factory
    repo_id, snap_id = _seed_pg_ir_snapshot(SessionFactory, created_repo_ids)

    barrier_imp = threading.Barrier(4, timeout=5.0)

    def _run_imp(_idx: int):
        barrier_imp.wait()
        with SessionFactory() as db:
            res, _ = ImpactAnalysisService(db).analyze_snapshot(repo_id, snap_id, persist=True)
            return res.active_impacts_count

    with ThreadPoolExecutor(max_workers=4) as pool:
        imp_counts = list(pool.map(_run_imp, range(4)))
    assert all(c >= 3 for c in imp_counts)

    barrier_risk = threading.Barrier(4, timeout=5.0)

    def _run_risk(_idx: int):
        barrier_risk.wait()
        with SessionFactory() as db:
            res, _ = RiskAssessmentService(db).assess_snapshot(repo_id, snap_id, persist=True)
            return res.active_assessments_count

    with ThreadPoolExecutor(max_workers=4) as pool:
        risk_counts = list(pool.map(_run_risk, range(4)))
    assert all(c == imp_counts[0] for c in risk_counts)

    with SessionFactory() as db:
        imp_rows = db.scalars(
            select(ImpactAnalysis).where(ImpactAnalysis.snapshot_id == snap_id)
        ).all()
        risk_rows = db.scalars(
            select(RiskAssessment).where(RiskAssessment.snapshot_id == snap_id)
        ).all()
        assert len(imp_rows) == imp_counts[0]
        assert len(risk_rows) == risk_counts[0]

        for imp in imp_rows:
            assert isinstance(imp.blast_radius_summary_json, dict)
            assert isinstance(imp.impact_paths_json, list)
        for r in risk_rows:
            assert isinstance(r.contributing_factors_json, list)

        # Unique constraint enforcement on impact_analyses
        dup_imp = ImpactAnalysis(
            id=str(uuid.uuid4()),
            repository_id=repo_id,
            snapshot_id=snap_id,
            root_cause_candidate_id=imp_rows[0].root_cause_candidate_id,
            impact_key=imp_rows[0].impact_key,
            title="Dup impact",
            summary="Dup",
            status="active",
            primary_classification="direct",
            limitations="Dup",
            methodology_version="impact_propagation_v1.0.0",
            last_evaluated_at=datetime.now(timezone.utc),
        )
        db.add(dup_imp)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        # Unique constraint enforcement on risk_assessments
        dup_risk = RiskAssessment(
            id=str(uuid.uuid4()),
            repository_id=repo_id,
            snapshot_id=snap_id,
            root_cause_candidate_id=risk_rows[0].root_cause_candidate_id,
            risk_key=risk_rows[0].risk_key,
            title="Dup risk",
            status="active",
            risk_tier="high",
            risk_magnitude_score=0.7,
            risk_confidence_score=0.7,
            confidence_tier="high",
            priority_rank=1,
            priority_score=400.0,
            candidate_type=risk_rows[0].candidate_type,
            verification_status="evidence_supported",
            explanation="Dup",
            limitations="Dup",
            methodology_version="risk_policy_v1.0.0",
            last_evaluated_at=datetime.now(timezone.utc),
        )
        db.add(dup_risk)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


def test_pg_impact_and_risk_reconciliation_and_cascade(pg_ir_session_factory):
    SessionFactory, created_repo_ids = pg_ir_session_factory
    repo_id, snap_id = _seed_pg_ir_snapshot(SessionFactory, created_repo_ids)

    with SessionFactory() as db:
        ImpactAnalysisService(db).analyze_snapshot(repo_id, snap_id, persist=True)
        RiskAssessmentService(db).assess_snapshot(repo_id, snap_id, persist=True)

        # Obsolete all root causes -> Impact + Nodes + Risk transition to obsolete
        for rc in db.scalars(select(RootCauseCandidate).where(RootCauseCandidate.snapshot_id == snap_id)).all():
            rc.status = RootCauseStatus.OBSOLETE.value
        db.commit()

        imp_res, _ = ImpactAnalysisService(db).analyze_snapshot(repo_id, snap_id, persist=True)
        risk_res, _ = RiskAssessmentService(db).assess_snapshot(repo_id, snap_id, persist=True)
        assert imp_res.reconciled_obsolete_count >= 3
        assert risk_res.reconciled_obsolete_count >= 3

        # Repository deletion cascades cleanly
        repo = db.get(Repository, repo_id)
        db.delete(repo)
        db.commit()
        assert db.scalars(select(ImpactAnalysis).where(ImpactAnalysis.repository_id == repo_id)).all() == []
        assert db.scalars(select(ImpactNode).where(ImpactNode.repository_id == repo_id)).all() == []
        assert db.scalars(select(RiskAssessment).where(RiskAssessment.repository_id == repo_id)).all() == []
