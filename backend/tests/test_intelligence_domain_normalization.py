"""Unit, idempotency, provenance, adapter, and API tests for Phase 5.1 Intelligence Domain."""

from datetime import datetime, timezone
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.core.database import get_db
from backend.app.core.exceptions import EntityValidationError, NotFoundError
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
    DependencyRun,
    DependencyVulnerability,
    IntelligenceEntity,
    IntelligenceEvidence,
    IntelligenceEvidenceEntity,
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
    EntityReferenceRole,
    EntityType,
    EvidenceCategory,
    IntelligenceAggregatorService,
    IntelligenceNormalizationPipeline,
    NormalizedSeverity,
    SourceEngine,
)
from backend.app.services.intelligence.entities import build_dependency_entity, build_symbol_entity
from backend.app.services.intelligence.identity import (
    build_evidence_identity_key,
    derive_entity_id,
    normalize_repo_relative_path,
)
from backend.app.services.intelligence.provenance import verify_snapshot_ownership
from backend.app.services.intelligence.validation import (
    preserve_severity,
    sanitize_intelligence_metadata,
    validate_source_engine,
    validate_source_location,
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


def _seed_full_snapshot(
    db: Session,
    *,
    repo_name: str = "sentinel-sample",
    commit_sha: str = "abc1234",
    include_engines: bool = True,
):
    now = datetime.now(timezone.utc)
    repo = Repository(
        id=str(uuid.uuid4()),
        name=repo_name,
        source_type="local",
        source_identifier=f"/workspace/{repo_name}",
        status="completed",
    )
    snap = RepositorySnapshot(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        status="completed",
        branch="main",
        commit_sha=commit_sha,
        started_at=now,
        completed_at=now,
        file_count=3,
        source_file_count=2,
        total_lines_of_code=120,
    )
    f1 = RepositoryFile(
        id=str(uuid.uuid4()),
        snapshot_id=snap.id,
        relative_path="src/auth.py",
        file_name="auth.py",
        extension=".py",
        language="Python",
        category="source",
        size_bytes=512,
        is_source_file=True,
        line_count=45,
        sha256="a" * 64,
    )
    f2 = RepositoryFile(
        id=str(uuid.uuid4()),
        snapshot_id=snap.id,
        relative_path="requirements.txt",
        file_name="requirements.txt",
        extension=".txt",
        language="Text",
        category="config",
        size_bytes=64,
        is_source_file=False,
        line_count=3,
        sha256="b" * 64,
    )
    db.add_all([repo, snap, f1, f2])
    db.flush()

    if not include_engines:
        db.commit()
        return {"repo": repo, "snap": snap}

    # 1. Static Analysis
    arun = AnalysisRun(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        snapshot_id=snap.id,
        status="completed",
        started_at=now,
        completed_at=now,
        files_discovered=2,
        files_analyzed=2,
        findings_count=1,
    )
    afind = AnalysisFinding(
        id=str(uuid.uuid4()),
        analysis_run_id=arun.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        rule_id="PY-SEC-EVAL",
        rule_name="Dangerous eval usage",
        title="Use of eval()",
        description="Avoid eval on untrusted strings at C:\\Users\\dev\\secret\\src\\auth.py",
        severity="HIGH",
        confidence="HIGH",
        category="SECURITY",
        file_path="src/auth.py",
        start_line=12,
        start_column=5,
        end_line=12,
        end_column=20,
        evidence_summary="eval(user_input)",
        fingerprint="fp-eval-1",
        metadata_json={"api_token": "ghp_secretvalue1234567890", "note": "C:\\temp\\run"},
    )
    db.add_all([arun, afind])

    # 2. Dependency Discovery & Vulnerability
    drun = DependencyRun(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        snapshot_id=snap.id,
        status="completed",
        started_at=now,
        completed_at=now,
        manifest_files_count=1,
        dependencies_discovered=1,
        dependencies_resolved=1,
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
        original_package_name="Urllib_3",
        version_constraint="==1.26.4",
        resolved_version="1.26.4",
        dependency_type="direct",
        is_direct=True,
        parser_name="requirements_parser",
        status="resolved",
    )
    dvuln = DependencyVulnerability(
        id=str(uuid.uuid4()),
        dependency_run_id=drun.id,
        dependency_id=dep.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        advisory_id="GHSA-urllib3-1",
        ecosystem="pypi",
        package_name="urllib3",
        resolved_version="1.26.4",
        affected_range="<1.26.18",
        severity="CRITICAL",
        remediation_version="1.26.18",
        manifest_path="requirements.txt",
        line_number=None,
        evidence_summary="Cookie leak on redirects",
        fingerprint="fp-vuln-1",
        cve_ids=["CVE-2023-43804"],
    )
    db.add_all([drun, dep, dvuln])

    # 3. Architecture Analysis (modules, cycle, and policy violation)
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
                    "src/auth.py": {
                        "path": "src/auth.py",
                        "language": "Python",
                        "afferent_coupling": 2,
                        "efferent_coupling": 1,
                        "instability": 0.33,
                    },
                    "src/db.py": {
                        "path": "src/db.py",
                        "language": "Python",
                        "afferent_coupling": 1,
                        "efferent_coupling": 1,
                        "instability": 0.5,
                    },
                },
                "cycles": [
                    {"id": "cycle-1", "modules": ["src/auth.py", "src/db.py"], "length": 2}
                ],
                "external_edges": [
                    {"source_path": "src/auth.py", "target_path": "urllib3", "specifier": "urllib3", "line_number": 1}
                ],
            }
        },
    )
    viol = ArchitectureViolation(
        id=str(uuid.uuid4()),
        architecture_run_id=arch_run.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        rule_id="ARCH-LAYER-001",
        policy_id="default-layers",
        source_module="src/auth.py",
        target_module="src/db.py",
        edge_specifier="src.db",
        line_number=4,
        violated_boundary="auth -> persistence",
        description="Auth layer imports DB internals directly",
        remediation="Use service interface",
        severity="MEDIUM",
        confidence="HIGH",
        fingerprint="fp-arch-1",
    )
    db.add_all([arch_run, viol])

    # 4. Code Indexing (with named symbol vs unnamed block)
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
        end_line=18,
        content="def verify_token(): pass",
        content_hash="c" * 64,
        chunk_fingerprint="d" * 64,
    )
    db.add_all([idx_run, chunk])

    # 5. Codebase Health Assessment
    health = CodebaseHealthAssessment(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        snapshot_id=snap.id,
        analysis_run_id=arun.id,
        dependency_run_id=drun.id,
        architecture_run_id=arch_run.id,
        overall_score=72.5,
        status="completed",
        dimensions_json={
            "security_posture": {
                "name": "Security Posture",
                "score": 60.0,
                "status": "WARNING",
                "weight": 0.3,
                "contribution": 18.0,
                "reasons": ["1 high static finding"],
            },
            "test_gap": {
                "name": "Coverage Placeholder",
                "score": None,
                "status": "UNAVAILABLE",
                "reasons": ["No coverage input"],
            },
        },
        recommendations_json=[
            {"priority": "HIGH", "dimension": "security_posture", "title": "Fix eval", "action": "Replace eval"}
        ],
    )
    db.add(health)

    # 6. CI/CD Audit Run
    audit = AuditRun(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        snapshot_id=snap.id,
        status="COMPLETED",
        overall_status="FAILED",
        checks_json=[
            {"check_id": "AUDIT-SEC-001", "category": "SECURITY", "name": "SAST Check", "status": "FAILED", "description": "Found eval"}
        ],
        findings_json=[
            {
                "rule_id": "PY-SEC-EVAL",
                "rule_name": "Dangerous eval usage",
                "category": "SECURITY",
                "severity": "HIGH",
                "confidence": "HIGH",
                "file_path": "src/auth.py",
                "start_line": 12,
                "evidence_summary": "eval()",
                "fingerprint": "fp-audit-1",
            }
        ],
    )
    db.add(audit)

    # Linked Intelligence Run + step + Job for provenance verification
    job = Job(
        id=str(uuid.uuid4()),
        job_type="analysis.static",
        status="succeeded",
        repository_id=repo.id,
        payload_json={"snapshot_id": snap.id},
    )
    irun = RepositoryIntelligenceRun(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        snapshot_id=snap.id,
        status=IntelligenceRunStatus.SUCCEEDED.value,
        progress_percent=100.0,
        requested_capabilities_json=["analysis.static"],
    )
    step = IntelligenceRunStep(
        id=str(uuid.uuid4()),
        intelligence_run_id=irun.id,
        job_id=job.id,
        capability="analysis.static",
        stage_group="core_intelligence",
        execution_order=1,
        status=IntelligenceStepStatus.SUCCEEDED.value,
        result_ref_json={"analysis_run_id": arun.id},
    )
    db.add_all([job, irun, step])
    db.commit()

    return {
        "repo": repo,
        "snap": snap,
        "arun": arun,
        "afind": afind,
        "drun": drun,
        "dvuln": dvuln,
        "arch_run": arch_run,
        "viol": viol,
        "idx_run": idx_run,
        "chunk": chunk,
        "health": health,
        "audit": audit,
        "job": job,
        "irun": irun,
    }


def test_identity_path_normalization_case_sensitivity_and_redaction():
    assert normalize_repo_relative_path("./src\\Auth.py") == "src/Auth.py"
    assert normalize_repo_relative_path("src/Auth.py") != normalize_repo_relative_path("src/auth.py")
    assert normalize_repo_relative_path("../../etc/passwd") == "etc/passwd"
    assert normalize_repo_relative_path("C:\\Users\\akhil\\proj\\src\\main.py") == "Users/akhil/proj/src/main.py"

    # Symbols never rely solely on display_name
    s1 = build_symbol_entity(
        repository_id="r1",
        snapshot_id="s1",
        file_path="src/a.py",
        symbol_name="process",
        symbol_type="function",
        start_line=10,
        end_line=20,
        chunk_fingerprint="111111111111",
    )
    s2 = build_symbol_entity(
        repository_id="r1",
        snapshot_id="s1",
        file_path="src/b.py",
        symbol_name="process",
        symbol_type="function",
        start_line=10,
        end_line=20,
        chunk_fingerprint="222222222222",
    )
    assert s1.id != s2.id
    assert s1.canonical_key != s2.canonical_key

    # Dependencies normalize PyPI underscores cleanly
    d1 = build_dependency_entity(repository_id="r1", snapshot_id="s1", ecosystem="pypi", package_name="typing_extensions", resolved_version="4.9.0")
    d2 = build_dependency_entity(repository_id="r1", snapshot_id="s1", ecosystem="pypi", package_name="typing-extensions", resolved_version="4.9.0")
    assert d1.id == d2.id

    cleaned = sanitize_intelligence_metadata({"secret_key": "abc", "path": "/tmp/run/src/a.py"})
    assert cleaned["secret_key"] == "<redacted>"
    assert "<redacted-path>" in cleaned["path"]


def test_source_engine_and_severity_preservation_and_location_validation():
    with pytest.raises(EntityValidationError, match="Unsupported or unknown source engine"):
        validate_source_engine("custom_invented_scanner")

    # Preserves original + keeps None for missing severity
    assert preserve_severity(None, SourceEngine.DEPENDENCY_ANALYSIS) == (None, None, None)
    assert preserve_severity("CRITICAL", SourceEngine.STATIC_ANALYSIS) == ("CRITICAL", NormalizedSeverity.CRITICAL, "exact_lowercase_match")
    assert preserve_severity("WARNING", SourceEngine.CODEBASE_HEALTH) == ("WARNING", NormalizedSeverity.MEDIUM, "health_dimension_status_map")
    assert preserve_severity("UNAVAILABLE", SourceEngine.CODEBASE_HEALTH) == ("UNAVAILABLE", None, "health_dimension_unavailable_unmapped")
    assert preserve_severity("CUSTOM-P0", SourceEngine.STATIC_ANALYSIS) == ("CUSTOM-P0", None, "unmapped_original_preserved")

    # Incomplete locations allowed gracefully
    loc_manifest = validate_source_location(file_path="requirements.txt", metadata={"manifest": True})
    assert loc_manifest is not None and loc_manifest.file_path == "requirements.txt" and loc_manifest.start_line is None
    assert validate_source_location() is None

    # Snapshot mismatch explicitly rejected
    with pytest.raises(EntityValidationError, match="lacks snapshot_id"):
        verify_snapshot_ownership(
            expected_repository_id="r1",
            expected_snapshot_id="s1",
            record_repository_id="r1",
            record_snapshot_id=None,
            source_record_type="AnalysisFinding",
            source_record_id="f1",
        )


def test_full_six_engine_normalization_provenance_and_multi_entity_links(db_session: Session):
    seeded = _seed_full_snapshot(db_session)
    pipeline = IntelligenceNormalizationPipeline(db_session)

    batch = pipeline.normalize_snapshot(
        seeded["repo"].id,
        seeded["snap"].id,
        intelligence_run_id=seeded["irun"].id,
        persist=True,
    )

    assert batch.persisted is True
    assert batch.rejected_count == 0
    assert len(batch.engines_processed) == 6

    entity_types = {e.entity_type for e in batch.entities}
    assert {
        EntityType.REPOSITORY,
        EntityType.REPOSITORY_SNAPSHOT,
        EntityType.FILE,
        EntityType.MODULE,
        EntityType.DEPENDENCY,
        EntityType.FUNCTION,
    }.issubset(entity_types)

    categories = {ev.evidence_category for ev in batch.evidence}
    assert {
        EvidenceCategory.STATIC_FINDING,
        EvidenceCategory.DEPENDENCY_RELATIONSHIP,
        EvidenceCategory.DEPENDENCY_VULNERABILITY,
        EvidenceCategory.ARCHITECTURE_COUPLING_METRIC,
        EvidenceCategory.ARCHITECTURE_CYCLE,
        EvidenceCategory.ARCHITECTURE_VIOLATION,
        EvidenceCategory.SYMBOL_EVIDENCE,
        EvidenceCategory.HEALTH_OBSERVATION,
        EvidenceCategory.CICD_AUDIT_FINDING,
    }.issubset(categories)

    # Static finding provenance traces back to AnalysisFinding, AnalysisRun, Job, and IntelligenceRun + redacts path/secrets
    static_ev = next(ev for ev in batch.evidence if ev.evidence_category == EvidenceCategory.STATIC_FINDING)
    assert static_ev.provenance.source_record_id == seeded["afind"].id
    assert static_ev.provenance.source_run_id == seeded["arun"].id
    assert static_ev.provenance.child_job_id == seeded["job"].id
    assert static_ev.provenance.intelligence_run_id == seeded["irun"].id
    assert static_ev.original_severity == "HIGH"
    assert static_ev.severity == NormalizedSeverity.HIGH
    assert static_ev.metadata["api_token"] == "<redacted>"
    assert "C:\\Users" not in static_ev.description

    # Dependency relationship preserves missing severity; vulnerability links to BOTH dependency and manifest file
    dep_rel_ev = next(ev for ev in batch.evidence if ev.evidence_category == EvidenceCategory.DEPENDENCY_RELATIONSHIP)
    assert dep_rel_ev.severity is None
    assert dep_rel_ev.original_severity is None
    dep_vuln_ev = next(ev for ev in batch.evidence if ev.evidence_category == EvidenceCategory.DEPENDENCY_VULNERABILITY)
    vuln_roles = {ref.relationship_type for ref in dep_vuln_ev.entity_references}
    assert vuln_roles == {EntityReferenceRole.VULNERABLE_DEPENDENCY, EntityReferenceRole.MANIFEST_FILE}

    # Architecture cycle references multiple cycle_member modules; violation references source_module & target_module
    cycle_ev = next(ev for ev in batch.evidence if ev.evidence_category == EvidenceCategory.ARCHITECTURE_CYCLE)
    assert len([r for r in cycle_ev.entity_references if r.relationship_type == EntityReferenceRole.CYCLE_MEMBER]) == 2
    viol_ev = next(ev for ev in batch.evidence if ev.evidence_category == EvidenceCategory.ARCHITECTURE_VIOLATION)
    assert {r.relationship_type for r in viol_ev.entity_references} == {
        EntityReferenceRole.SOURCE_MODULE,
        EntityReferenceRole.TARGET_MODULE,
    }


def test_idempotency_snapshot_isolation_and_cross_repo_isolation(db_session: Session):
    s1 = _seed_full_snapshot(db_session, repo_name="repo-alpha", commit_sha="111")
    pipeline = IntelligenceNormalizationPipeline(db_session)

    first = pipeline.normalize_snapshot(s1["repo"].id, s1["snap"].id, persist=True)
    second = pipeline.normalize_snapshot(s1["repo"].id, s1["snap"].id, persist=True)

    assert first.entities_normalized == second.entities_normalized
    assert first.evidence_normalized == second.evidence_normalized
    assert first.links_normalized == second.links_normalized
    assert db_session.query(IntelligenceEntity).count() == first.entities_normalized
    assert db_session.query(IntelligenceEvidence).count() == first.evidence_normalized
    assert db_session.query(IntelligenceEvidenceEntity).count() == first.links_normalized

    # Same repo second snapshot gets distinct snapshot-bound IDs
    snap2 = RepositorySnapshot(
        id=str(uuid.uuid4()),
        repository_id=s1["repo"].id,
        status="completed",
        branch="main",
        commit_sha="222",
        file_count=1,
        source_file_count=1,
    )
    f_snap2 = RepositoryFile(
        id=str(uuid.uuid4()),
        snapshot_id=snap2.id,
        relative_path="src/auth.py",
        file_name="auth.py",
        extension=".py",
        language="Python",
        category="source",
    )
    db_session.add_all([snap2, f_snap2])
    db_session.commit()

    # Different repository with identical file path gets distinct entity & evidence identity
    s2 = _seed_full_snapshot(db_session, repo_name="repo-beta", commit_sha="111", include_engines=False)
    r2_batch = pipeline.normalize_snapshot(s2["repo"].id, s2["snap"].id, persist=True)

    id_alpha_file = derive_entity_id(repository_id=s1["repo"].id, snapshot_id=s1["snap"].id, entity_type=EntityType.FILE, canonical_key="file:src/auth.py")
    id_alpha_snap2 = derive_entity_id(repository_id=s1["repo"].id, snapshot_id=snap2.id, entity_type=EntityType.FILE, canonical_key="file:src/auth.py")
    id_beta_file = derive_entity_id(repository_id=s2["repo"].id, snapshot_id=s2["snap"].id, entity_type=EntityType.FILE, canonical_key="file:src/auth.py")
    assert len({id_alpha_file, id_alpha_snap2, id_beta_file}) == 3
    assert r2_batch.entities_normalized >= 3

    key_s1 = build_evidence_identity_key(
        repository_id=s1["repo"].id,
        snapshot_id=s1["snap"].id,
        source_engine=SourceEngine.STATIC_ANALYSIS,
        source_record_type="AnalysisFinding",
        source_record_id="same-finding-id",
    )
    key_s2 = build_evidence_identity_key(
        repository_id=s1["repo"].id,
        snapshot_id=snap2.id,
        source_engine=SourceEngine.STATIC_ANALYSIS,
        source_record_type="AnalysisFinding",
        source_record_id="same-finding-id",
    )
    assert key_s1 != key_s2

    # Missing snapshot rejected with NotFoundError
    with pytest.raises(NotFoundError):
        pipeline.normalize_snapshot(s1["repo"].id, s2["snap"].id, persist=False)


def test_phase4_aggregator_extension_and_readonly_api_endpoints(db_session: Session, client: TestClient):
    seeded = _seed_full_snapshot(db_session)
    other = _seed_full_snapshot(db_session, repo_name="other-repo", include_engines=False)

    # Phase 4 aggregator preview works cleanly even before explicit persistence
    overview = IntelligenceAggregatorService(db_session).get_normalized_domain_overview(seeded["irun"])
    assert overview["evidence_total"] >= 8
    assert db_session.query(IntelligenceEvidence).count() == 0

    # Read-only intelligence run normalized-domain endpoint
    resp = client.get(f"/api/v1/intelligence-runs/{seeded['irun'].id}/normalized-domain")
    assert resp.status_code == 200
    assert resp.json()["evidence_total"] >= 8

    # Persist via aggregator helper & inspect read-only snapshot endpoints
    IntelligenceAggregatorService(db_session).normalize_run_domain(seeded["irun"], persist=True)

    dom = client.get(f"/api/v1/repositories/{seeded['repo'].id}/snapshots/{seeded['snap'].id}/intelligence-domain")
    assert dom.status_code == 200
    assert dom.json()["evidence_total"] >= 8

    ents = client.get(
        f"/api/v1/repositories/{seeded['repo'].id}/snapshots/{seeded['snap'].id}/intelligence-entities",
        params={"entity_type": "module"},
    )
    assert ents.status_code == 200
    mod_ids = [e["id"] for e in ents.json()["items"]]
    assert len(mod_ids) == 2

    evs = client.get(
        f"/api/v1/repositories/{seeded['repo'].id}/snapshots/{seeded['snap'].id}/intelligence-evidence",
        params={"entity_id": mod_ids[0]},
    )
    assert evs.status_code == 200
    assert evs.json()["total"] >= 1
    assert evs.json()["items"][0]["provenance"]["link_status"] == "verified"

    # Cross-repository snapshot access blocked cleanly (404)
    cross = client.get(f"/api/v1/repositories/{other['repo'].id}/snapshots/{seeded['snap'].id}/intelligence-domain")
    assert cross.status_code == 404
