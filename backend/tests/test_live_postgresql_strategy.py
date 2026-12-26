"""Live PostgreSQL 16 concurrency, unique/partial-index constraints, selection race, and cascade tests (Phase 5.5.2b)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import threading
from typing import List
import uuid

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from backend.app.core.exceptions import ConflictError
from backend.app.models import (
    AnalysisFinding,
    AnalysisRun,
    ArchitectureRun,
    ArchitectureViolation,
    CodeChunk,
    CodeIndexRun,
    DependencyRun,
    DependencyVulnerability,
    RemediationStrategy,
    Repository,
    RepositoryDependency,
    RepositoryFile,
    RepositorySnapshot,
)
from backend.app.services.intelligence.correlation_engine import CorrelationEngine
from backend.app.services.intelligence.decision_service import EngineeringDecisionService
from backend.app.services.intelligence.impact_analyzer import ImpactAnalysisService
from backend.app.services.intelligence.normalizer import IntelligenceNormalizationPipeline
from backend.app.services.intelligence.rca_analyzer import RootCauseAnalyzer
from backend.app.services.intelligence.risk_analyzer import RiskAssessmentService
from backend.app.services.intelligence.strategy_contracts import (
    StrategyEligibilityTier,
    StrategySelectionStatus,
    StrategyStatus,
)
from backend.app.services.intelligence.strategy_service import RemediationStrategyService
from backend.tests.test_live_postgresql import POSTGRES_TEST_URL, is_live_postgres_available

pytestmark = pytest.mark.skipif(
    not is_live_postgres_available(),
    reason="Live PostgreSQL test instance not running on port 5433",
)


@pytest.fixture
def pg_strat_session_factory():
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


def _seed_pg_strategy_snapshot(SessionFactory, created_repo_ids: List[str]):
    now = datetime.now(timezone.utc)
    with SessionFactory() as db:
        repo = Repository(
            id=str(uuid.uuid4()),
            name=f"pg-strat-{uuid.uuid4().hex[:6]}",
            source_type="local",
            source_identifier=f"/workspace/pg-strat-{uuid.uuid4().hex[:6]}",
            status="completed",
        )
        snap = RepositorySnapshot(
            id=str(uuid.uuid4()),
            repository_id=repo.id,
            status="completed",
            branch="main",
            commit_sha="pg552b",
            started_at=now,
            completed_at=now,
            file_count=2,
            source_file_count=2,
            total_lines_of_code=110,
        )
        rf = RepositoryFile(id=str(uuid.uuid4()), snapshot_id=snap.id, relative_path="src/auth.py", file_name="auth.py", extension=".py", language="Python", category="source")
        arun = AnalysisRun(id=str(uuid.uuid4()), repository_id=repo.id, snapshot_id=snap.id, status="completed", started_at=now, completed_at=now, findings_count=1)
        f1 = AnalysisFinding(id=str(uuid.uuid4()), analysis_run_id=arun.id, repository_id=repo.id, snapshot_id=snap.id, rule_id="PYSEC001", rule_name="Eval", category="SECURITY", severity="CRITICAL", confidence="HIGH", title="Eval", description="Eval", file_path="src/auth.py", start_line=10, evidence_summary="eval(x)", fingerprint=f"fp1-{uuid.uuid4().hex}")
        drun = DependencyRun(id=str(uuid.uuid4()), repository_id=repo.id, snapshot_id=snap.id, status="completed", started_at=now, completed_at=now, dependencies_discovered=1, vulnerabilities_count=1)
        dep = RepositoryDependency(id=str(uuid.uuid4()), dependency_run_id=drun.id, repository_id=repo.id, snapshot_id=snap.id, manifest_path="requirements.txt", ecosystem="pypi", package_name="urllib3", original_package_name="urllib3", resolved_version="1.26.4", parser_name="requirements_parser")
        vuln = DependencyVulnerability(id=str(uuid.uuid4()), dependency_run_id=drun.id, dependency_id=dep.id, repository_id=repo.id, snapshot_id=snap.id, advisory_id="GHSA-pg-552b", ecosystem="pypi", package_name="urllib3", resolved_version="1.26.4", remediation_version="1.26.18", affected_range="<1.26.18", severity="CRITICAL", manifest_path="requirements.txt", evidence_summary="Leak", fingerprint=f"fpv-{uuid.uuid4().hex}")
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
        av = ArchitectureViolation(id=str(uuid.uuid4()), architecture_run_id=arch.id, repository_id=repo.id, snapshot_id=snap.id, rule_id="ARCH-1", policy_id="layers", source_module="src/auth.py", target_module="src/api.py", edge_specifier="src.api", line_number=8, violated_boundary="auth -> api", description="Cycle", remediation="Decouple", severity="HIGH", confidence="HIGH", fingerprint=f"fpav-{uuid.uuid4().hex}")
        idx = CodeIndexRun(id=str(uuid.uuid4()), repository_id=repo.id, snapshot_id=snap.id, status="completed", started_at=now, completed_at=now, chunk_count=1, files_indexed=1)
        chunk = CodeChunk(id=str(uuid.uuid4()), repository_id=repo.id, snapshot_id=snap.id, index_run_id=idx.id, relative_path="src/auth.py", file_name="auth.py", language="Python", chunk_index=0, chunk_type="function", symbol_name="check_auth", symbol_type="function", start_line=5, end_line=25, content="def check_auth(): pass", content_hash="a" * 64, chunk_fingerprint="b" * 64)

        db.add_all([repo, snap, rf, arun, f1, drun, dep, vuln, arch, av, idx, chunk])
        db.commit()
        created_repo_ids.append(repo.id)

        IntelligenceNormalizationPipeline(db).normalize_snapshot(repo.id, snap.id, persist=True)
        CorrelationEngine(db).correlate_snapshot(repo.id, snap.id, persist=True)
        RootCauseAnalyzer(db).analyze_snapshot(repo.id, snap.id, persist=True)
        ImpactAnalysisService(db).analyze_snapshot(repo.id, snap.id, persist=True)
        RiskAssessmentService(db).assess_snapshot(repo.id, snap.id, persist=True)
        EngineeringDecisionService(db).evaluate_snapshot(repo.id, snap.id, persist=True)
        return repo.id, snap.id


def test_pg_strategy_concurrency_selection_races_constraints_and_cascade(pg_strat_session_factory):
    SessionFactory, created_repo_ids = pg_strat_session_factory
    repo_id, snap_id = _seed_pg_strategy_snapshot(SessionFactory, created_repo_ids)

    # 1. 4 concurrent identical evaluate_and_persist workers -> zero duplicates & valid JSONB
    barrier4 = threading.Barrier(4, timeout=10.0)

    def _eval_worker(_idx: int):
        barrier4.wait()
        with SessionFactory() as db:
            res, _ = RemediationStrategyService(db).evaluate_and_persist(repo_id, snap_id, persist=True)
            return res.viable_strategies_count

    with ThreadPoolExecutor(max_workers=4) as pool:
        counts = list(pool.map(_eval_worker, range(4)))
    assert all(c >= 3 for c in counts)

    with SessionFactory() as db:
        rows = db.scalars(
            select(RemediationStrategy).where(
                RemediationStrategy.repository_id == repo_id,
                RemediationStrategy.snapshot_id == snap_id,
            )
        ).all()
        assert len(rows) >= 3
        for r in rows:
            assert isinstance(r.evaluation_dimensions_json, list)
            assert isinstance(r.affected_components_json, dict)
            assert isinstance(r.phase7_compatibility_json, dict)

        dep_rows = [
            r
            for r in rows
            if r.strategy_code.startswith("STRAT-DEP-")
            and r.eligibility_tier != StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED.value
        ]
        s_a = next(r for r in dep_rows if r.strategy_code == "STRAT-DEP-TARGETED-UPGRADE")
        s_b = next(r for r in dep_rows if r.strategy_code == "STRAT-DEP-REPLACEMENT")
        comp = next(
            r
            for r in rows
            if r.selection_group_key != s_a.selection_group_key
            and r.eligibility_tier != StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED.value
        )

    # 2. Race two workers selecting mutually exclusive strategies in SAME selection_group_key
    barrier2 = threading.Barrier(2, timeout=10.0)

    def _select_worker(strategy_id: str):
        barrier2.wait()
        with SessionFactory() as db:
            try:
                RemediationStrategyService(db).select_strategy(
                    repo_id, snap_id, strategy_id, rationale=f"Race winner {strategy_id}"
                )
                return ("ok", strategy_id)
            except ConflictError:
                return ("conflict", strategy_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        race_results = list(pool.map(_select_worker, [s_a.id, s_b.id]))

    outcomes = sorted(r[0] for r in race_results)
    assert outcomes == ["conflict", "ok"]
    winner_id = next(sid for status, sid in race_results if status == "ok")

    # 3. Race concurrent selection on a DIFFERENT complementary group alongside retrieval -> both succeed cleanly!
    with SessionFactory() as db:
        comp_other = next(
            r
            for r in rows
            if r.selection_group_key not in (s_a.selection_group_key, comp.selection_group_key)
            and r.eligibility_tier != StrategyEligibilityTier.REJECTED_UNSAFE_OR_UNSUPPORTED.value
        )

    barrier_comp = threading.Barrier(2, timeout=10.0)

    def _comp_worker(strategy_id: str, label: str):
        barrier_comp.wait()
        with SessionFactory() as db:
            return RemediationStrategyService(db).select_strategy(
                repo_id, snap_id, strategy_id, rationale=label
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_c1 = pool.submit(_comp_worker, comp.id, "Complementary group 1")
        f_c2 = pool.submit(_comp_worker, comp_other.id, "Complementary group 2")
        sel_comp = f_c1.result()
        sel_comp2 = f_c2.result()

    assert sel_comp["selection_status"] == StrategySelectionStatus.SELECTED.value
    assert sel_comp2["selection_status"] == StrategySelectionStatus.SELECTED.value

    # 4. Concurrent supersession + retrieval + PG ON CONFLICT DO UPDATE preservation check
    with SessionFactory() as db:
        svc = RemediationStrategyService(db)
        loser_id = s_b.id if winner_id == s_a.id else s_a.id
        barrier_sup = threading.Barrier(2, timeout=10.0)

        def _sup_op():
            barrier_sup.wait()
            with SessionFactory() as sdb:
                return RemediationStrategyService(sdb).supersede_strategy(
                    repo_id, snap_id, winner_id, loser_id, reason="Concurrent supersession verification"
                )

        def _read_op():
            barrier_sup.wait()
            with SessionFactory() as rdb:
                return RemediationStrategyService(rdb).list_strategies(repo_id, snap_id, status=None)

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_sup = pool.submit(_sup_op)
            f_read = pool.submit(_read_op)
            sup_res = f_sup.result()
            list_rows, list_total = f_read.result()

        assert sup_res["status"] == StrategyStatus.SUPERSEDED.value
        assert sup_res["selection_status"] == StrategySelectionStatus.SELECTED.value
        assert list_total >= 3

        # PG ON CONFLICT DO UPDATE re-evaluation must preserve BOTH superseded winner & complementary selected untouched!
        res_reeval, _ = svc.evaluate_and_persist(repo_id, snap_id, persist=True)
        assert res_reeval.preserved_human_decisions_count >= 2
        winner_after = svc.get_strategy(repo_id, snap_id, winner_id)
        assert winner_after["status"] == StrategyStatus.SUPERSEDED.value
        assert winner_after["selection_status"] == StrategySelectionStatus.SELECTED.value
        assert svc.get_strategy(repo_id, snap_id, comp.id)["selection_status"] == StrategySelectionStatus.SELECTED.value

        # Unique identity constraint + clean rollback check
        dup = RemediationStrategy(
            id=str(uuid.uuid4()),
            repository_id=repo_id,
            snapshot_id=snap_id,
            engineering_decision_id=s_a.engineering_decision_id,
            strategy_key=s_a.strategy_key,
            strategy_code=s_a.strategy_code,
            strategy_category=s_a.strategy_category,
            eligibility_tier=s_a.eligibility_tier,
            status=StrategyStatus.ACTIVE.value,
            selection_status=StrategySelectionStatus.CANDIDATE.value,
            selection_group_key=s_a.selection_group_key,
            title="Duplicate",
            technical_description="Dup",
            proposed_approach="Dup",
            expected_outcome="Dup",
            scope_tier="symbol",
            suitability_tier="high",
            complexity_tier="low",
            regression_risk_tier="low",
            reversibility_tier="easily_reversible",
            confidence_score=0.8,
            confidence_tier="high",
            policy_id="strategy_policy",
            policy_version="1.0.0",
            taxonomy_version="1.0.0",
            last_evaluated_at=datetime.now(timezone.utc),
        )
        db.add(dup)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        # Deleting repository cascades cleanly to remediation_strategies
        repo = db.get(Repository, repo_id)
        db.delete(repo)
        db.commit()
        assert (
            db.scalars(
                select(RemediationStrategy).where(RemediationStrategy.repository_id == repo_id)
            ).all()
            == []
        )
