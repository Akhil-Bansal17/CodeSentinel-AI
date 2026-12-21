"""Comprehensive Unit, Negative, Reconciliation, and API tests for Phase 5.2 Correlation Engine."""

from datetime import datetime, timezone
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.database import get_db
from backend.app.core.exceptions import NotFoundError
from backend.app.main import app
from backend.app.models import (
    AnalysisFinding,
    AnalysisRun,
    ArchitectureRun,
    ArchitectureViolation,
    AuditRun,
    Base,
    CodeChunk,
    CodeIndexRun,
    CodebaseHealthAssessment,
    CorrelationGroup,
    CorrelationMembership,
    DependencyRun,
    DependencyVulnerability,
    IntelligenceEvidence,
    IntelligenceRunStatus,
    IntelligenceRunStep,
    IntelligenceStepStatus,
    Job,
    Repository,
    RepositoryDependency,
    RepositoryFile,
    RepositoryIntelligenceRun,
    RepositorySnapshot,
)
from backend.app.services.intelligence import (
    CorrelationConfidenceService,
    CorrelationEngine,
    CorrelationStatus,
    CorrelationType,
    DEFAULT_CORRELATION_RULE_REGISTRY,
    EntityType,
    EvidenceCategory,
    EvidenceProvenanceContract,
    IntelligenceNormalizationPipeline,
    NormalizedEntityContract,
    NormalizedEvidenceContract,
    NormalizedSeverity,
    ProvenanceLinkStatus,
    SourceEngine,
    SourceLocationContract,
)


@pytest.fixture
def db_session():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


@pytest.fixture
def client(db_session: Session):
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as tc:
        yield tc
    app.dependency_overrides.clear()


def _seed_correlatable_snapshot(db: Session, *, name: str = "corr-platform"):
    now = datetime.now(timezone.utc)
    repo = Repository(
        id=str(uuid.uuid4()),
        name=name,
        source_type="local",
        source_identifier=f"/workspace/{name}",
        status="completed",
    )
    snap = RepositorySnapshot(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        status="completed",
        branch="main",
        commit_sha="c52abcd",
        started_at=now,
        completed_at=now,
        file_count=3,
        source_file_count=2,
        total_lines_of_code=150,
    )
    f_auth = RepositoryFile(
        id=str(uuid.uuid4()),
        snapshot_id=snap.id,
        relative_path="src/auth.py",
        file_name="auth.py",
        extension=".py",
        language="Python",
        category="source",
    )
    f_db = RepositoryFile(
        id=str(uuid.uuid4()),
        snapshot_id=snap.id,
        relative_path="src/db.py",
        file_name="db.py",
        extension=".py",
        language="Python",
        category="source",
    )
    f_req = RepositoryFile(
        id=str(uuid.uuid4()),
        snapshot_id=snap.id,
        relative_path="requirements.txt",
        file_name="requirements.txt",
        extension=".txt",
        language="Text",
        category="config",
    )
    db.add_all([repo, snap, f_auth, f_db, f_req])
    db.flush()

    # Static Analysis findings inside src/auth.py lines 12 (inside verify_token 5..20) & src/db.py line 3
    arun = AnalysisRun(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        snapshot_id=snap.id,
        status="completed",
        started_at=now,
        completed_at=now,
        findings_count=3,
    )
    af1 = AnalysisFinding(
        id=str(uuid.uuid4()),
        analysis_run_id=arun.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        rule_id="PY-SEC-EVAL",
        rule_name="Dangerous eval usage",
        title="Use of eval()",
        description="Avoid eval on input",
        severity="HIGH",
        confidence="HIGH",
        category="SECURITY",
        file_path="src/auth.py",
        start_line=12,
        evidence_summary="eval(x)",
        fingerprint="fp-corr-eval-1",
    )
    af2 = AnalysisFinding(
        id=str(uuid.uuid4()),
        analysis_run_id=arun.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        rule_id="PY-SEC-ASSERT",
        rule_name="Use of assert in security code",
        title="Assert used in auth validation",
        description="Avoid assert for auth guards",
        severity="MEDIUM",
        confidence="HIGH",
        category="SECURITY",
        file_path="src/auth.py",
        start_line=15,
        evidence_summary="assert user.is_admin",
        fingerprint="fp-corr-assert-2",
    )
    af_db = AnalysisFinding(
        id=str(uuid.uuid4()),
        analysis_run_id=arun.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        rule_id="PY-SQL-001",
        rule_name="Raw SQL string formatting",
        title="Potential SQL injection",
        description="Use parameterized queries",
        severity="CRITICAL",
        confidence="HIGH",
        category="SECURITY",
        file_path="src/db.py",
        start_line=8,
        evidence_summary="cursor.execute(f'...')",
        fingerprint="fp-corr-sql-3",
    )
    db.add_all([arun, af1, af2, af_db])

    # Dependency Scan: urllib3 (imported by src/auth.py) AND isolated_pkg (NEVER imported anywhere)
    drun = DependencyRun(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        snapshot_id=snap.id,
        status="completed",
        started_at=now,
        completed_at=now,
        dependencies_discovered=2,
        vulnerabilities_count=2,
    )
    dep_urllib = RepositoryDependency(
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
    vuln_urllib = DependencyVulnerability(
        id=str(uuid.uuid4()),
        dependency_run_id=drun.id,
        dependency_id=dep_urllib.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        advisory_id="GHSA-urllib3",
        ecosystem="pypi",
        package_name="urllib3",
        resolved_version="1.26.4",
        affected_range="<1.26.18",
        severity="CRITICAL",
        manifest_path="requirements.txt",
        evidence_summary="Redirect header leak",
        fingerprint="fp-vuln-urllib",
    )
    dep_unlinked = RepositoryDependency(
        id=str(uuid.uuid4()),
        dependency_run_id=drun.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        manifest_path="other_manifest.txt",
        ecosystem="pypi",
        package_name="orphanpkg",
        original_package_name="orphanpkg",
        resolved_version="0.1.0",
        parser_name="requirements_parser",
    )
    vuln_orphan = DependencyVulnerability(
        id=str(uuid.uuid4()),
        dependency_run_id=drun.id,
        dependency_id=None,
        repository_id=repo.id,
        snapshot_id=snap.id,
        advisory_id="GHSA-orphan",
        ecosystem="pypi",
        package_name="orphanpkg",
        resolved_version="0.1.0",
        affected_range="<0.2.0",
        severity="LOW",
        manifest_path="unverified_manifest.txt",
        evidence_summary="Unverified advisory",
        fingerprint="fp-vuln-orphan",
    )
    db.add_all([drun, dep_urllib, vuln_urllib, dep_unlinked, vuln_orphan])

    # Architecture Run: violation on src/auth.py:12 -> src/db.py + cycle + external_edge to urllib3 + internal edge auth->db
    arch_run = ArchitectureRun(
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
                    "src/db.py": {"path": "src/db.py", "language": "Python", "afferent_coupling": 1, "efferent_coupling": 1, "instability": 0.5},
                },
                "internal_edges": [
                    {"source_path": "src/auth.py", "target_path": "src/db.py", "specifier": "src.db", "line_number": 12}
                ],
                "external_edges": [
                    {"source_path": "src/auth.py", "target_path": "urllib3", "specifier": "urllib3", "line_number": 3}
                ],
                "cycles": [
                    {"id": "cycle-auth-db", "modules": ["src/auth.py", "src/db.py"], "length": 2}
                ],
            }
        },
    )
    viol = ArchitectureViolation(
        id=str(uuid.uuid4()),
        architecture_run_id=arch_run.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        rule_id="ARCH-BOUNDARY-1",
        policy_id="layers",
        source_module="src/auth.py",
        target_module="src/db.py",
        edge_specifier="src.db",
        line_number=12,
        violated_boundary="auth -> db",
        description="Auth imports DB directly",
        remediation="Use repository abstraction",
        severity="HIGH",
        confidence="HIGH",
        fingerprint="fp-arch-viol-1",
    )
    db.add_all([arch_run, viol])

    # Code Indexing: verify_token function spans lines 5..20 inside src/auth.py (covers af1 line 12, af2 line 15, viol line 12)
    idx_run = CodeIndexRun(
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
        index_run_id=idx_run.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        relative_path="src/auth.py",
        file_name="auth.py",
        language="Python",
        chunk_index=0,
        chunk_type="function",
        symbol_name="verify_token",
        symbol_type="function",
        start_line=5,
        end_line=20,
        content="def verify_token(): pass",
        content_hash="a" * 64,
        chunk_fingerprint="b" * 64,
    )
    db.add_all([idx_run, chunk])

    # Codebase Health linking analysis_run_id + architecture_run_id
    health = CodebaseHealthAssessment(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        snapshot_id=snap.id,
        analysis_run_id=arun.id,
        dependency_run_id=drun.id,
        architecture_run_id=arch_run.id,
        overall_score=65.0,
        status="completed",
        dimensions_json={
            "security_posture": {"name": "Security Posture", "status": "CRITICAL", "score": 45.0, "reasons": ["High static findings"]},
            "architectural_health": {"name": "Architectural Health", "status": "WARNING", "score": 70.0, "reasons": ["1 cycle"]},
        },
    )
    db.add(health)

    # AuditRun linking to src/auth.py
    audit = AuditRun(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        snapshot_id=snap.id,
        status="COMPLETED",
        overall_status="FAILED",
        checks_json=[],
        findings_json=[
            {
                "rule_id": "PY-SEC-EVAL",
                "rule_name": "Eval check",
                "category": "SECURITY",
                "severity": "HIGH",
                "confidence": "HIGH",
                "file_path": "src/auth.py",
                "start_line": 12,
                "evidence_summary": "eval()",
                "fingerprint": "fp-audit-eval",
            }
        ],
    )
    db.add(audit)

    irun = RepositoryIntelligenceRun(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        snapshot_id=snap.id,
        status=IntelligenceRunStatus.SUCCEEDED.value,
        progress_percent=100.0,
        requested_capabilities_json=["analysis.static", "dependency.scan", "architecture.analyze", "search.index", "health.assess"],
    )
    db.add(irun)
    db.commit()

    IntelligenceNormalizationPipeline(db).normalize_snapshot(
        repo.id, snap.id, intelligence_run_id=irun.id, persist=True
    )
    return {"repo": repo, "snap": snap, "irun": irun, "af1": af1, "af2": af2, "vuln_orphan": vuln_orphan}


def test_all_five_correlation_rules_confidence_and_explainability(db_session: Session):
    seeded = _seed_correlatable_snapshot(db_session)
    engine = CorrelationEngine(db_session)

    result, drafts = engine.correlate_snapshot(
        seeded["repo"].id,
        seeded["snap"].id,
        intelligence_run_id=seeded["irun"].id,
        persist=True,
    )

    assert result.persisted is True
    assert result.rejected_evidence_count == 0
    assert sorted(result.evaluated_rules) == [
        "CORR-RULE-A",
        "CORR-RULE-B",
        "CORR-RULE-C",
        "CORR-RULE-D",
        "CORR-RULE-E",
    ]

    by_type = {d.correlation_type for d in drafts}
    assert by_type == {
        CorrelationType.EXACT_ENTITY,
        CorrelationType.DEPENDENCY_TO_SOURCE,
        CorrelationType.ARCHITECTURE_TO_CODE,
        CorrelationType.CROSS_ENGINE,
        CorrelationType.CONTEXTUAL_FILE_ASSOCIATION,
    }

    # Verify Rule B connected urllib3 ONLY to importing src/auth.py, NEVER orphanpkg without import edge
    dep_groups = [d for d in drafts if d.correlation_type == CorrelationType.DEPENDENCY_TO_SOURCE]
    assert len(dep_groups) == 1
    assert "urllib3" in dep_groups[0].title
    assert "src/auth.py" in dep_groups[0].metadata.get("importing_modules", [])
    assert not any("orphanpkg" in d.title for d in dep_groups)

    # Verify Rule C preserved symbol-line vs module-level distinction on ArchitectureViolation
    arch_viol_group = next(
        d for d in drafts if d.correlation_type == CorrelationType.ARCHITECTURE_TO_CODE and "ARCH-BOUNDARY-1" in d.title
    )
    roles = {m.relationship_role.value for m in arch_viol_group.memberships}
    assert "line_matched_symbol" in roles
    assert "module_level_context" in roles

    # Verify Rule E is explicitly contextual & confidence-capped <= 0.45
    ctx_groups = [d for d in drafts if d.correlation_type == CorrelationType.CONTEXTUAL_FILE_ASSOCIATION]
    assert len(ctx_groups) >= 1
    for cg in ctx_groups:
        assert cg.is_contextual is True
        assert cg.confidence <= 0.45
        assert cg.confidence_tier.value == "low"
        assert "does not prove" in cg.limitations.lower() or "does not" in cg.limitations.lower()

    # Re-running yields bit-identical deterministic confidence & keys
    _, drafts_repeat = engine.correlate_snapshot(
        seeded["repo"].id, seeded["snap"].id, persist=False
    )
    assert [(d.correlation_key, d.confidence) for d in drafts] == [
        (d.correlation_key, d.confidence) for d in drafts_repeat
    ]


def test_negative_same_filename_alone_does_not_create_strong_correlation(db_session: Session):
    """Same filename alone without symbol, import edge, or architecture edge yields ONLY contextual Rule E."""
    now = datetime.now(timezone.utc)
    repo = Repository(
        id=str(uuid.uuid4()),
        name="neg-filename-repo",
        source_type="local",
        source_identifier="/workspace/neg-filename",
        status="completed",
    )
    snap = RepositorySnapshot(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        status="completed",
        started_at=now,
        completed_at=now,
    )
    rf = RepositoryFile(
        id=str(uuid.uuid4()),
        snapshot_id=snap.id,
        relative_path="src/utils.py",
        file_name="utils.py",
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
        title="Line 5 finding",
        description="desc 1",
        severity="MEDIUM",
        confidence="HIGH",
        category="QUALITY",
        file_path="src/utils.py",
        start_line=5,
        evidence_summary="line 5",
        fingerprint="fp-neg-1",
    )
    f2 = AnalysisFinding(
        id=str(uuid.uuid4()),
        analysis_run_id=arun.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        rule_id="PY-2",
        rule_name="Rule 2",
        title="Line 90 finding",
        description="desc 2",
        severity="MEDIUM",
        confidence="HIGH",
        category="QUALITY",
        file_path="src/utils.py",
        start_line=90,
        evidence_summary="line 90",
        fingerprint="fp-neg-2",
    )
    db_session.add_all([repo, snap, rf, arun, f1, f2])
    db_session.commit()

    IntelligenceNormalizationPipeline(db_session).normalize_snapshot(repo.id, snap.id, persist=True)
    _, drafts = CorrelationEngine(db_session).correlate_snapshot(repo.id, snap.id, persist=True)

    # Zero strong correlations; strictly contextual proximity <= 0.45
    assert len(drafts) == 1
    assert drafts[0].correlation_type == CorrelationType.CONTEXTUAL_FILE_ASSOCIATION
    assert drafts[0].is_contextual is True
    assert drafts[0].confidence <= 0.45


def test_negative_unverified_provenance_cross_repo_and_cross_snapshot_rejected(db_session: Session):
    seeded = _seed_correlatable_snapshot(db_session, name="repo-one")
    other = _seed_correlatable_snapshot(db_session, name="repo-two")
    now = datetime.now(timezone.utc)

    # Inject a corrupted/unresolved provenance evidence row into repo-one's snapshot
    bad_ev = IntelligenceEvidence(
        id=str(uuid.uuid4()),
        evidence_key="f" * 64,
        repository_id=seeded["repo"].id,
        snapshot_id=seeded["snap"].id,
        source_engine="static_analysis",
        source_record_type="AnalysisFinding",
        source_record_id="bad-unverified",
        evidence_category=EvidenceCategory.STATIC_FINDING.value,
        title="Unverified finding",
        description="No verified provenance",
        severity="CRITICAL",
        original_severity="CRITICAL",
        provenance_json={
            "source_engine": "static_analysis",
            "source_record_type": "AnalysisFinding",
            "source_record_id": "bad-unverified",
            "repository_id": seeded["repo"].id,
            "snapshot_id": seeded["snap"].id,
            "normalized_at": now.isoformat(),
            "normalizer_version": "1.0.0",
            "link_status": "unresolved",
        },
        normalized_at=now,
        normalizer_version="1.0.0",
        schema_version="5.1.0",
    )
    # Also test CorrelationConfidenceService directly refuses missing provenance verification score boost
    assert bad_ev.provenance_json["link_status"] == "unresolved"
    db_session.add(bad_ev)
    db_session.commit()

    res, drafts = CorrelationEngine(db_session).correlate_snapshot(seeded["repo"].id, seeded["snap"].id, persist=True)
    assert res.rejected_evidence_count == 1
    assert all(
        m.evidence_id != bad_ev.id
        for d in drafts
        for m in d.memberships
    )

    # Cross-repository snapshot mismatch rejected with NotFoundError
    with pytest.raises(NotFoundError):
        CorrelationEngine(db_session).correlate_snapshot(other["repo"].id, seeded["snap"].id, persist=False)

    # Unverified evidence passed directly to ConfidenceService scores provenance=0.0
    rule_a = DEFAULT_CORRELATION_RULE_REGISTRY.get("CORR-RULE-A").definition
    unverified_contract = NormalizedEvidenceContract(
        id=str(uuid.uuid4()),
        evidence_key="0" * 64,
        repository_id="r1",
        snapshot_id="s1",
        source_engine=SourceEngine.STATIC_ANALYSIS,
        source_record_type="AnalysisFinding",
        source_record_id="x1",
        evidence_category=EvidenceCategory.STATIC_FINDING,
        title="X",
        description="X",
        provenance=EvidenceProvenanceContract(
            source_engine=SourceEngine.STATIC_ANALYSIS,
            source_record_type="AnalysisFinding",
            source_record_id="x1",
            repository_id="r1",
            snapshot_id="s1",
            normalized_at=now,
            link_status=ProvenanceLinkStatus.UNRESOLVED,
        ),
        normalized_at=now,
    )
    ent = NormalizedEntityContract(
        id=str(uuid.uuid4()),
        repository_id="r1",
        snapshot_id="s1",
        entity_type=EntityType.FUNCTION,
        canonical_key="symbol:a.py:fn:f:L1-L2",
        display_name="f",
        created_at=now,
        updated_at=now,
    )
    score_unverified = CorrelationConfidenceService.score(
        rule=rule_a,
        evidence_items=[unverified_contract],
        entities=[ent],
        relationship_strength="exact_entity_or_edge",
        repository_id="r1",
        snapshot_id="s1",
    )
    assert score_unverified.factors["provenance_reliability"] == 0.0


def test_idempotency_reconciliation_and_historical_snapshot_preservation(db_session: Session):
    seeded = _seed_correlatable_snapshot(db_session)
    engine = CorrelationEngine(db_session)

    # Snapshot 2 created on same repository
    now = datetime.now(timezone.utc)
    snap2 = RepositorySnapshot(
        id=str(uuid.uuid4()),
        repository_id=seeded["repo"].id,
        status="completed",
        started_at=now,
        completed_at=now,
    )
    db_session.add(snap2)
    db_session.commit()

    r1, _ = engine.correlate_snapshot(seeded["repo"].id, seeded["snap"].id, persist=True)
    r2, _ = engine.correlate_snapshot(seeded["repo"].id, seeded["snap"].id, persist=True)
    assert r1.active_groups_count == r2.active_groups_count
    assert r2.reconciled_obsolete_count == 0
    assert db_session.query(CorrelationGroup).filter(CorrelationGroup.snapshot_id == seeded["snap"].id).count() == r1.active_groups_count

    # Evaluate empty snapshot 2 -> zero correlations on snap2, snap1 history untouched!
    engine.correlate_snapshot(seeded["repo"].id, snap2.id, persist=True)
    assert db_session.query(CorrelationGroup).filter(
        CorrelationGroup.snapshot_id == seeded["snap"].id,
        CorrelationGroup.status == CorrelationStatus.ACTIVE.value,
    ).count() == r1.active_groups_count

    # Remove af2 normalized evidence from snap1 and re-correlate -> affected groups become obsolete cleanly
    ev_af2 = db_session.query(IntelligenceEvidence).filter(
        IntelligenceEvidence.snapshot_id == seeded["snap"].id,
        IntelligenceEvidence.source_record_id == seeded["af2"].id,
    ).one()
    db_session.delete(ev_af2)
    db_session.commit()

    r3, _ = engine.correlate_snapshot(seeded["repo"].id, seeded["snap"].id, persist=True)
    assert r3.reconciled_obsolete_count >= 1
    obsolete_rows = db_session.query(CorrelationGroup).filter(
        CorrelationGroup.snapshot_id == seeded["snap"].id,
        CorrelationGroup.status == CorrelationStatus.OBSOLETE.value,
    ).all()
    assert len(obsolete_rows) == r3.reconciled_obsolete_count
    for ob in obsolete_rows:
        mems = db_session.query(CorrelationMembership).filter(
            CorrelationMembership.correlation_group_id == ob.id
        ).all()
        assert all(m.status == CorrelationStatus.OBSOLETE.value for m in mems)


def test_readonly_correlation_api_filtering_pagination_and_ownership(db_session: Session, client: TestClient):
    seeded = _seed_correlatable_snapshot(db_session, name="api-repo")
    other = _seed_correlatable_snapshot(db_session, name="other-api-repo")
    CorrelationEngine(db_session).correlate_snapshot(
        seeded["repo"].id,
        seeded["snap"].id,
        intelligence_run_id=seeded["irun"].id,
        persist=True,
    )

    # List snapshot correlations
    resp = client.get(f"/api/v1/repositories/{seeded['repo'].id}/snapshots/{seeded['snap'].id}/correlations")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] >= 4
    assert body["summary"]["strong_groups"] >= 3
    assert body["summary"]["contextual_groups"] >= 1

    # Filter by correlation_type and min_confidence
    filtered = client.get(
        f"/api/v1/repositories/{seeded['repo'].id}/snapshots/{seeded['snap'].id}/correlations",
        params={"correlation_type": "contextual_file_association", "is_contextual": True},
    )
    assert filtered.status_code == 200
    assert all(i["is_contextual"] is True for i in filtered.json()["items"])

    high_only = client.get(
        f"/api/v1/repositories/{seeded['repo'].id}/snapshots/{seeded['snap'].id}/correlations",
        params={"min_confidence": 0.75},
    )
    assert high_only.status_code == 200
    assert all(i["confidence"] >= 0.75 for i in high_only.json()["items"])

    # Pagination works cleanly
    paged = client.get(
        f"/api/v1/repositories/{seeded['repo'].id}/snapshots/{seeded['snap'].id}/correlations",
        params={"page": 1, "page_size": 2},
    )
    assert paged.status_code == 200
    assert len(paged.json()["items"]) == 2

    # Correlation detail endpoint
    cid = body["items"][0]["id"]
    detail = client.get(
        f"/api/v1/repositories/{seeded['repo'].id}/snapshots/{seeded['snap'].id}/correlations/{cid}"
    )
    assert detail.status_code == 200
    assert len(detail.json()["memberships"]) >= 2
    assert detail.json()["confidence_factors"]

    # Run-scoped correlations endpoint
    run_resp = client.get(
        f"/api/v1/intelligence-runs/{seeded['irun'].id}/correlations",
        params={"source_engine": "architecture_analysis"},
    )
    assert run_resp.status_code == 200
    assert all("architecture_analysis" in i["source_engines"] for i in run_resp.json()["items"])

    # Cross-repository isolation returns 404
    cross = client.get(f"/api/v1/repositories/{other['repo'].id}/snapshots/{seeded['snap'].id}/correlations")
    assert cross.status_code == 404
    cross_detail = client.get(
        f"/api/v1/repositories/{other['repo'].id}/snapshots/{seeded['snap'].id}/correlations/{cid}"
    )
    assert cross_detail.status_code == 404
