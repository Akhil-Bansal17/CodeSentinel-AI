"""Comprehensive Unit, Negative, Reconciliation, API, and Orchestrator tests for Phase 5.3 RCA."""

from datetime import datetime, timezone
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, select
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
    Base,
    CodeChunk,
    CodeIndexRun,
    CodebaseHealthAssessment,
    CorrelationGroup,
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
    RootCauseCandidate,
)
from backend.app.services.intelligence import (
    CausalGraphRelationshipClass,
    CorrelationEngine,
    DEFAULT_RCA_RULE_REGISTRY,
    EvidenceCategory,
    EvidenceProvenanceContract,
    IntelligenceNormalizationPipeline,
    IntelligenceOrchestratorService,
    NormalizedEvidenceContract,
    NormalizedSeverity,
    ProvenanceLinkStatus,
    RCAConfidenceTier,
    RootCauseAnalyzer,
    RootCauseCandidateType,
    RootCauseConfidenceService,
    RootCauseStatus,
    SourceEngine,
    SourceLocationContract,
    VerificationStatus,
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


def _seed_rich_snapshot(db: Session, *, name: str = "rca-platform"):
    """Seed one snapshot with verified cross-engine dependency, arch cycle, symbol cluster, and health."""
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
        commit_sha="rca53sha",
        started_at=now,
        completed_at=now,
        file_count=3,
        source_file_count=2,
        total_lines_of_code=180,
    )
    rf_auth = RepositoryFile(
        id=str(uuid.uuid4()),
        snapshot_id=snap.id,
        relative_path="src/auth/token_service.py",
        file_name="token_service.py",
        extension=".py",
        language="Python",
        category="source",
    )
    rf_helper = RepositoryFile(
        id=str(uuid.uuid4()),
        snapshot_id=snap.id,
        relative_path="src/utils/legacy_helper.py",
        file_name="legacy_helper.py",
        extension=".py",
        language="Python",
        category="source",
    )
    rf_req = RepositoryFile(
        id=str(uuid.uuid4()),
        snapshot_id=snap.id,
        relative_path="requirements.txt",
        file_name="requirements.txt",
        extension=".txt",
        language="Text",
        category="config",
    )

    arun = AnalysisRun(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        snapshot_id=snap.id,
        status="completed",
        started_at=now,
        completed_at=now,
        findings_count=3,
    )
    f_auth_sec = AnalysisFinding(
        id=str(uuid.uuid4()),
        analysis_run_id=arun.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        rule_id="SEC-JWT-01",
        rule_name="Weak token signature verification",
        category="SECURITY",
        severity="HIGH",
        confidence="HIGH",
        title="Weak token verification",
        description="Token signature accepted without strict expiry",
        file_path="src/auth/token_service.py",
        start_line=22,
        evidence_summary="jwt.decode(token, verify=False)",
        fingerprint=f"fp-sec-{uuid.uuid4().hex}",
    )
    f_auth_sym = AnalysisFinding(
        id=str(uuid.uuid4()),
        analysis_run_id=arun.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        rule_id="CC-HIGH-01",
        rule_name="High cyclomatic complexity",
        category="COMPLEXITY",
        severity="HIGH",
        confidence="HIGH",
        title="High cyclomatic complexity in verify_token",
        description="Deep nested branches in verify_token",
        file_path="src/auth/token_service.py",
        start_line=18,
        evidence_summary="cyclomatic=18",
        fingerprint=f"fp-cc-{uuid.uuid4().hex}",
    )
    f_helper_only = AnalysisFinding(
        id=str(uuid.uuid4()),
        analysis_run_id=arun.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        rule_id="STYLE-DOC-01",
        rule_name="Missing docstring",
        category="MAINTAINABILITY",
        severity="LOW",
        confidence="MEDIUM",
        title="Missing docstring in legacy_helper",
        description="Helper needs docstring",
        file_path="src/utils/legacy_helper.py",
        start_line=1,
        evidence_summary="def format_tag()",
        fingerprint=f"fp-doc-{uuid.uuid4().hex}",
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
        advisory_id="GHSA-urllib3-test",
        ecosystem="pypi",
        package_name="urllib3",
        resolved_version="1.26.4",
        affected_range="<1.26.18",
        severity="HIGH",
        manifest_path="requirements.txt",
        evidence_summary="Cookie leak on cross-origin redirect",
        fingerprint=f"fp-vuln-{uuid.uuid4().hex}",
    )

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
                    "src/auth/token_service.py": {
                        "path": "src/auth/token_service.py",
                        "language": "Python",
                        "afferent_coupling": 1,
                        "efferent_coupling": 2,
                        "instability": 0.67,
                    },
                    "src/core/session.py": {
                        "path": "src/core/session.py",
                        "language": "Python",
                        "afferent_coupling": 1,
                        "efferent_coupling": 1,
                        "instability": 0.5,
                    },
                },
                "internal_edges": [
                    {
                        "source_path": "src/auth/token_service.py",
                        "target_path": "src/core/session.py",
                        "specifier": "src.core.session",
                        "line_number": 12,
                    }
                ],
                "external_edges": [
                    {
                        "source_path": "src/auth/token_service.py",
                        "target_path": "urllib3",
                        "specifier": "urllib3",
                        "line_number": 3,
                    }
                ],
                "cycles": [
                    {
                        "id": "scc-1",
                        "modules": ["src/auth/token_service.py", "src/core/session.py"],
                        "length": 2,
                    }
                ],
            }
        },
    )
    arch_viol = ArchitectureViolation(
        id=str(uuid.uuid4()),
        architecture_run_id=arch_run.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        rule_id="ARCH-CYCLE-1",
        policy_id="layers",
        source_module="src/auth/token_service.py",
        target_module="src/core/session.py",
        edge_specifier="src.core.session",
        line_number=22,
        violated_boundary="auth -> session",
        description="Circular import cycle involving verify_token module",
        remediation="Extract shared token validator interface",
        severity="HIGH",
        confidence="HIGH",
        fingerprint=f"fp-arch-{uuid.uuid4().hex}",
    )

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
        repository_id=repo.id,
        snapshot_id=snap.id,
        index_run_id=idx_run.id,
        relative_path="src/auth/token_service.py",
        file_name="token_service.py",
        language="Python",
        chunk_index=0,
        chunk_type="function",
        symbol_name="verify_token",
        symbol_type="function",
        start_line=15,
        end_line=55,
        content="def verify_token(): ...",
        content_hash="a" * 64,
        chunk_fingerprint="b" * 64,
    )

    health = CodebaseHealthAssessment(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        snapshot_id=snap.id,
        analysis_run_id=arun.id,
        dependency_run_id=drun.id,
        architecture_run_id=arch_run.id,
        overall_score=58.0,
        status="completed",
        dimensions_json={
            "security_posture": {
                "name": "Security Posture",
                "status": "CRITICAL",
                "score": 52.0,
                "reasons": ["High security findings"],
            },
            "architectural_health": {
                "name": "Architectural Health",
                "status": "WARNING",
                "score": 55.0,
                "reasons": ["Cycle present"],
            },
            "dependency_risk": {
                "name": "Dependency Risk",
                "status": "WARNING",
                "score": 50.0,
                "reasons": ["Vulnerable dependency"],
            },
        },
    )

    db.add_all(
        [
            repo,
            snap,
            rf_auth,
            rf_helper,
            rf_req,
            arun,
            f_auth_sec,
            f_auth_sym,
            f_helper_only,
            drun,
            dep,
            vuln,
            arch_run,
            arch_viol,
            idx_run,
            chunk,
            health,
        ]
    )
    db.commit()
    return {
        "repo": repo,
        "snapshot": snap,
        "analysis_run": arun,
        "dep_run": drun,
        "arch_run": arch_run,
        "health": health,
        "finding_sec": f_auth_sec,
        "finding_helper": f_helper_only,
        "vuln": vuln,
    }


def test_rca_all_rules_evidence_chains_alternatives_and_causal_graph(db_session: Session):
    seeded = _seed_rich_snapshot(db_session)
    repo_id = seeded["repo"].id
    snap_id = seeded["snapshot"].id

    IntelligenceNormalizationPipeline(db_session).normalize_snapshot(repo_id, snap_id, persist=True)
    CorrelationEngine(db_session).correlate_snapshot(repo_id, snap_id, persist=True)

    result, drafts = RootCauseAnalyzer(db_session).analyze_snapshot(repo_id, snap_id, persist=True)
    assert result.persisted is True
    expected_rules = {d.rule_id for d in DEFAULT_RCA_RULE_REGISTRY.list_definitions()}
    assert expected_rules.issubset(set(result.evaluated_rules))
    assert result.active_candidates_count >= 3

    types_seen = {d.candidate_type for d in drafts}
    assert RootCauseCandidateType.DEPENDENCY_ORIGIN in types_seen
    assert RootCauseCandidateType.ARCHITECTURAL_DEPENDENCY in types_seen
    assert RootCauseCandidateType.SHARED_SYMBOL_DEFECT_CLUSTER in types_seen

    for draft in drafts:
        # Must contain structured reasoning chain separating facts, verified links, and hypotheses/gaps
        kinds = {s.step_kind for s in draft.evidence_chain}
        assert len({"observed", "verified_structure"} & kinds) >= 1
        if draft.candidate_type == RootCauseCandidateType.EVIDENCE_GAP:
            assert len(draft.evidence_chain) >= 2
            assert "unknown_gap" in kinds
        else:
            assert len(draft.evidence_chain) >= 3
            assert "inferred_hypothesis" in kinds

        # Must carry competing alternative hypotheses & missing evidence disclosure
        assert len(draft.alternative_hypotheses) >= 1
        assert len(draft.limitations) > 10

        # CausalEvidenceGraph must strictly keep classes separated
        for edge in draft.causal_graph.verified_relationships:
            assert edge.relationship_class == CausalGraphRelationshipClass.VERIFIED_RELATIONSHIP
        for edge in draft.causal_graph.evidence_associations:
            assert edge.relationship_class == CausalGraphRelationshipClass.EVIDENCE_ASSOCIATION
        for edge in draft.causal_graph.hypothesized_causal_relationships:
            assert edge.relationship_class == CausalGraphRelationshipClass.HYPOTHESIZED_CAUSAL

        # Hypothesized causal claims remain non-final & bounded in confidence
        assert 0.0 <= draft.confidence_score <= 0.95
        assert draft.status != RootCauseStatus.OBSOLETE

    # Idempotency check: re-running produces same keys and no duplicates
    result2, _ = RootCauseAnalyzer(db_session).analyze_snapshot(repo_id, snap_id, persist=True)
    assert result2.active_candidates_count == result.active_candidates_count
    assert result2.reconciled_obsolete_count == 0


def test_rca_failure_chain_rule_and_insufficient_evidence_gap_rule(db_session: Session):
    """Verify RCA-RULE-D (CrossEngineFailureChain) & RCA-RULE-E (EvidenceGap)."""
    seeded = _seed_rich_snapshot(db_session, name="chain-gap-repo")
    repo_id = seeded["repo"].id
    snap_id = seeded["snapshot"].id

    # Add a second static finding in legacy_helper.py so contextual_file_association fires
    f_extra = AnalysisFinding(
        id=str(uuid.uuid4()),
        analysis_run_id=seeded["analysis_run"].id,
        repository_id=repo_id,
        snapshot_id=snap_id,
        rule_id="CC-LOW-02",
        rule_name="Branchy formatting helper",
        category="COMPLEXITY",
        severity="MEDIUM",
        confidence="HIGH",
        title="Branchy formatting helper",
        description="Extra complexity in helper",
        file_path="src/utils/legacy_helper.py",
        start_line=10,
        evidence_summary="if/elif chain",
        fingerprint=f"fp-extra-{uuid.uuid4().hex}",
    )
    db_session.add(f_extra)
    db_session.commit()

    IntelligenceNormalizationPipeline(db_session).normalize_snapshot(repo_id, snap_id, persist=True)
    CorrelationEngine(db_session).correlate_snapshot(repo_id, snap_id, persist=True)
    _, drafts = RootCauseAnalyzer(db_session).analyze_snapshot(repo_id, snap_id, persist=True)

    types_seen = {d.candidate_type for d in drafts}
    assert RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN in types_seen
    assert RootCauseCandidateType.EVIDENCE_GAP in types_seen

    gap_drafts = [d for d in drafts if d.candidate_type == RootCauseCandidateType.EVIDENCE_GAP]
    for g in gap_drafts:
        assert g.confidence_score <= 0.45
        assert g.confidence_tier == RCAConfidenceTier.LOW
        assert g.verification_status == VerificationStatus.UNVERIFIED
        assert len(g.missing_evidence) >= 1


def test_negative_no_correlation_never_fabricates_strong_cause(db_session: Session):
    """Negative case: isolated finding with zero correlations -> zero causal claims."""
    now = datetime.now(timezone.utc)
    repo = Repository(
        id=str(uuid.uuid4()),
        name="isolated-repo",
        source_type="local",
        source_identifier="/workspace/isolated-repo",
        status="completed",
    )
    snap = RepositorySnapshot(
        id=str(uuid.uuid4()),
        repository_id=repo.id,
        status="completed",
        branch="main",
        commit_sha="iso123",
        started_at=now,
        completed_at=now,
    )
    rf = RepositoryFile(
        id=str(uuid.uuid4()),
        snapshot_id=snap.id,
        relative_path="src/lonely.py",
        file_name="lonely.py",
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
        findings_count=1,
    )
    f = AnalysisFinding(
        id=str(uuid.uuid4()),
        analysis_run_id=arun.id,
        repository_id=repo.id,
        snapshot_id=snap.id,
        rule_id="LINT-1",
        rule_name="Minor style hint",
        category="MAINTAINABILITY",
        severity="LOW",
        confidence="MEDIUM",
        title="Minor style hint",
        description="Single isolated finding",
        file_path="src/lonely.py",
        start_line=1,
        evidence_summary="line 1",
        fingerprint=f"fp-iso-{uuid.uuid4().hex}",
    )
    db_session.add_all([repo, snap, rf, arun, f])
    db_session.commit()

    IntelligenceNormalizationPipeline(db_session).normalize_snapshot(repo.id, snap.id, persist=True)
    CorrelationEngine(db_session).correlate_snapshot(repo.id, snap.id, persist=True)
    result, drafts = RootCauseAnalyzer(db_session).analyze_snapshot(repo.id, snap.id, persist=True)

    assert result.correlations_considered == 0
    assert drafts == []


def test_negative_duplicate_evidence_does_not_inflate_confidence_and_contradiction_penalizes():
    """Verify duplicate evidence signals are deduped and contradictions penalize + flip verification."""
    rule_def = DEFAULT_RCA_RULE_REGISTRY.get("RCA-RULE-A").definition
    now = datetime.now(timezone.utc)

    def _mk_ev(ev_id: str, engine: SourceEngine, rec_type: str, rule_id: str, line: int, orig_sev: str = "HIGH"):
        return NormalizedEvidenceContract(
            id=ev_id,
            repository_id="repo-1",
            snapshot_id="snap-1",
            evidence_key=f"{ev_id}-".ljust(64, "0"),
            evidence_category=EvidenceCategory.STATIC_FINDING,
            source_engine=engine,
            source_record_type=rec_type,
            source_record_id=f"src-{ev_id}",
            title=f"Evidence {ev_id}",
            description="desc",
            severity=NormalizedSeverity.HIGH,
            original_severity=orig_sev,
            location=SourceLocationContract(file_path="src/auth.py", start_line=line),
            provenance=EvidenceProvenanceContract(
                source_engine=engine,
                source_record_type=rec_type,
                source_record_id=f"src-{ev_id}",
                repository_id="repo-1",
                snapshot_id="snap-1",
                normalized_at=now,
                link_status=ProvenanceLinkStatus.VERIFIED,
            ),
            metadata={"rule_id": rule_id, "fingerprint": rule_id},
            normalized_at=now,
        )

    ev_primary = _mk_ev("ev-1", SourceEngine.STATIC_ANALYSIS, "analysis_finding", "RULE-A", 10)
    ev_dup = _mk_ev("ev-2", SourceEngine.STATIC_ANALYSIS, "analysis_finding", "RULE-A", 10)
    ev_indep = _mk_ev("ev-3", SourceEngine.ARCHITECTURE_ANALYSIS, "architecture_violation", "ARCH-1", 10)
    ev_contra = _mk_ev("ev-c1", SourceEngine.CODEBASE_HEALTH, "health_dimension", "dependency_risk", 1, "HEALTHY")
    ev_contra2 = _mk_ev("ev-c2", SourceEngine.CODEBASE_HEALTH, "health_dimension", "security_posture", 1, "HEALTHY")

    single, _ = RootCauseConfidenceService.evaluate(
        rule=rule_def,
        supporting_evidence=[ev_primary],
        contradicting_evidence=[],
        relationship_tier="verified_import_edge",
        missing_evidence_count=0,
        has_competing_strong_alternative=False,
        repository_id="repo-1",
        snapshot_id="snap-1",
    )
    with_dup, _ = RootCauseConfidenceService.evaluate(
        rule=rule_def,
        supporting_evidence=[ev_primary, ev_dup],
        contradicting_evidence=[],
        relationship_tier="verified_import_edge",
        missing_evidence_count=0,
        has_competing_strong_alternative=False,
        repository_id="repo-1",
        snapshot_id="snap-1",
    )
    with_indep, _ = RootCauseConfidenceService.evaluate(
        rule=rule_def,
        supporting_evidence=[ev_primary, ev_indep],
        contradicting_evidence=[],
        relationship_tier="verified_import_edge",
        missing_evidence_count=0,
        has_competing_strong_alternative=False,
        repository_id="repo-1",
        snapshot_id="snap-1",
    )
    contradicted, verif_contra = RootCauseConfidenceService.evaluate(
        rule=rule_def,
        supporting_evidence=[ev_primary, ev_indep],
        contradicting_evidence=[ev_contra, ev_contra2],
        relationship_tier="verified_import_edge",
        missing_evidence_count=0,
        has_competing_strong_alternative=False,
        repository_id="repo-1",
        snapshot_id="snap-1",
    )

    assert with_dup.confidence_score <= single.confidence_score
    assert with_dup.duplicate_support_ignored == 1
    assert with_indep.confidence_score > single.confidence_score
    assert contradicted.confidence_score < with_indep.confidence_score
    assert contradicted.contradiction_penalty > 0.0
    assert verif_contra == VerificationStatus.CONTRADICTED


def test_negative_rejected_evidence_excluded_cross_repo_rejected_and_rejected_candidate_preserved(
    db_session: Session,
):
    seeded = _seed_rich_snapshot(db_session, name="isolation-repo")
    repo_id = seeded["repo"].id
    snap_id = seeded["snapshot"].id

    other_repo = Repository(
        id=str(uuid.uuid4()),
        name="other-repo",
        source_type="local",
        source_identifier="/workspace/other-repo",
        status="completed",
    )
    db_session.add(other_repo)
    db_session.commit()

    IntelligenceNormalizationPipeline(db_session).normalize_snapshot(repo_id, snap_id, persist=True)

    # Inject an unlinked/corrupted IntelligenceEvidence record to verify strict exclusion
    now = datetime.now(timezone.utc)
    bad_ev = IntelligenceEvidence(
        id=str(uuid.uuid4()),
        repository_id=repo_id,
        snapshot_id=snap_id,
        evidence_key="bad-unlinked-key",
        evidence_category=EvidenceCategory.STATIC_FINDING.value,
        source_engine=SourceEngine.STATIC_ANALYSIS.value,
        source_record_type="analysis_finding",
        source_record_id="missing",
        title="Unlinked evidence",
        description="Unresolved provenance record",
        severity=NormalizedSeverity.HIGH.value,
        original_severity="HIGH",
        provenance_json={
            "source_engine": SourceEngine.STATIC_ANALYSIS.value,
            "source_record_type": "analysis_finding",
            "source_record_id": "missing",
            "repository_id": repo_id,
            "snapshot_id": snap_id,
            "normalized_at": now.isoformat(),
            "link_status": ProvenanceLinkStatus.UNRESOLVED.value,
        },
        normalized_at=now,
        normalizer_version="1.0.0",
        schema_version="5.1.0",
    )
    db_session.add(bad_ev)
    db_session.commit()

    CorrelationEngine(db_session).correlate_snapshot(repo_id, snap_id, persist=True)
    result, drafts = RootCauseAnalyzer(db_session).analyze_snapshot(repo_id, snap_id, persist=True)
    assert result.rejected_evidence_count >= 1
    assert len(drafts) >= 1

    # Mark one candidate REJECTED and verify re-analysis does NOT resurrect it
    first_row = db_session.scalars(
        select(RootCauseCandidate).where(RootCauseCandidate.snapshot_id == snap_id)
    ).first()
    assert first_row is not None
    first_row.status = RootCauseStatus.REJECTED.value
    db_session.commit()

    RootCauseAnalyzer(db_session).analyze_snapshot(repo_id, snap_id, persist=True)
    db_session.refresh(first_row)
    assert first_row.status == RootCauseStatus.REJECTED.value

    # Cross-repo access must raise NotFoundError
    with pytest.raises(NotFoundError):
        RootCauseAnalyzer(db_session).list_candidates(other_repo.id, snap_id)
    with pytest.raises(NotFoundError):
        RootCauseAnalyzer(db_session).get_candidate(other_repo.id, snap_id, first_row.id)


def test_obsolete_reconciliation_when_correlation_disappears(db_session: Session):
    seeded = _seed_rich_snapshot(db_session, name="reconcile-repo")
    repo_id = seeded["repo"].id
    snap_id = seeded["snapshot"].id

    IntelligenceNormalizationPipeline(db_session).normalize_snapshot(repo_id, snap_id, persist=True)
    CorrelationEngine(db_session).correlate_snapshot(repo_id, snap_id, persist=True)
    res1, _ = RootCauseAnalyzer(db_session).analyze_snapshot(repo_id, snap_id, persist=True)
    assert res1.active_candidates_count >= 3

    for cg in db_session.scalars(
        select(CorrelationGroup).where(CorrelationGroup.snapshot_id == snap_id)
    ).all():
        cg.status = "obsolete"
    db_session.commit()

    res2, drafts2 = RootCauseAnalyzer(db_session).analyze_snapshot(repo_id, snap_id, persist=True)
    assert res2.active_candidates_count == 0
    assert res2.reconciled_obsolete_count >= 3
    assert drafts2 == []

    obsolete_rows = db_session.scalars(
        select(RootCauseCandidate).where(
            RootCauseCandidate.snapshot_id == snap_id,
            RootCauseCandidate.status == RootCauseStatus.OBSOLETE.value,
        )
    ).all()
    assert len(obsolete_rows) >= 3


def test_contradicting_health_dimension_sets_contradicted_status(db_session: Session):
    """When health dependency_risk status is HEALTHY, RCA-RULE-A records contradicting evidence."""
    seeded = _seed_rich_snapshot(db_session, name="contra-health-repo")
    dims = dict(seeded["health"].dimensions_json)
    dims["dependency_risk"] = {
        "name": "Dependency Risk",
        "status": "HEALTHY",
        "score": 97.0,
        "reasons": ["Healthy override signal"],
    }
    seeded["health"].dimensions_json = dims
    db_session.commit()

    repo_id = seeded["repo"].id
    snap_id = seeded["snapshot"].id
    IntelligenceNormalizationPipeline(db_session).normalize_snapshot(repo_id, snap_id, persist=True)
    CorrelationEngine(db_session).correlate_snapshot(repo_id, snap_id, persist=True)
    _, drafts = RootCauseAnalyzer(db_session).analyze_snapshot(repo_id, snap_id, persist=True)

    dep_candidates = [
        d for d in drafts if d.candidate_type == RootCauseCandidateType.DEPENDENCY_ORIGIN
    ]
    assert len(dep_candidates) >= 1
    assert dep_candidates[0].contradicting_evidence_count >= 1
    assert dep_candidates[0].confidence_factors.get("contradiction_penalty", 0.0) < 0.0
    assert dep_candidates[0].verification_status in (
        VerificationStatus.PARTIALLY_VERIFIED,
        VerificationStatus.CONTRADICTED,
    )


def test_rca_rest_apis_filtering_pagination_and_isolation(client: TestClient, db_session: Session):
    seeded = _seed_rich_snapshot(db_session, name="api-rca-repo")
    repo_id = seeded["repo"].id
    snap_id = seeded["snapshot"].id

    IntelligenceNormalizationPipeline(db_session).normalize_snapshot(repo_id, snap_id, persist=True)
    CorrelationEngine(db_session).correlate_snapshot(repo_id, snap_id, persist=True)
    RootCauseAnalyzer(db_session).analyze_snapshot(repo_id, snap_id, persist=True)

    now = datetime.now(timezone.utc)
    irun = RepositoryIntelligenceRun(
        id=str(uuid.uuid4()),
        repository_id=repo_id,
        snapshot_id=snap_id,
        status=IntelligenceRunStatus.SUCCEEDED.value,
        progress_percent=100,
        current_stage="succeeded",
        requested_capabilities_json=["analysis.static", "dependency.scan", "architecture.analyze"],
        started_at=now,
        completed_at=now,
    )
    db_session.add(irun)
    db_session.commit()

    resp = client.get(f"/api/v1/repositories/{repo_id}/snapshots/{snap_id}/root-causes")
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] >= 3
    assert body["summary"]["active_candidates"] >= 3
    first_id = body["items"][0]["id"]

    filtered = client.get(
        f"/api/v1/repositories/{repo_id}/snapshots/{snap_id}/root-causes",
        params={"candidate_type": "dependency_origin"},
    )
    assert filtered.status_code == 200
    assert len(filtered.json()["items"]) >= 1
    assert all(i["candidate_type"] == "dependency_origin" for i in filtered.json()["items"])

    detail = client.get(
        f"/api/v1/repositories/{repo_id}/snapshots/{snap_id}/root-causes/{first_id}"
    )
    assert detail.status_code == 200
    detail_json = detail.json()
    assert detail_json["id"] == first_id
    assert len(detail_json["evidence_chain"]) >= 3
    assert "verified_relationships" in detail_json["causal_graph"]
    assert "hypothesized_causal_relationships" in detail_json["causal_graph"]

    run_resp = client.get(f"/api/v1/intelligence-runs/{irun.id}/root-causes")
    assert run_resp.status_code == 200
    assert run_resp.json()["total"] == body["total"]

    missing_resp = client.get(
        f"/api/v1/repositories/nonexistent/snapshots/{snap_id}/root-causes/{first_id}"
    )
    assert missing_resp.status_code == 404


def test_orchestrator_reconcile_run_materializes_rca_before_terminal_commit(db_session: Session):
    """Verify IntelligenceOrchestratorService.reconcile_run triggers RCA automatically."""
    seeded = _seed_rich_snapshot(db_session, name="orch-rca-repo")
    repo_id = seeded["repo"].id
    snap_id = seeded["snapshot"].id
    now = datetime.now(timezone.utc)

    job = Job(
        id=str(uuid.uuid4()),
        job_type="analysis.static",
        status="succeeded",
        repository_id=repo_id,
        progress_percent=100,
        current_stage="completed",
        started_at=now,
        completed_at=now,
    )
    irun = RepositoryIntelligenceRun(
        id=str(uuid.uuid4()),
        repository_id=repo_id,
        snapshot_id=snap_id,
        status=IntelligenceRunStatus.RUNNING.value,
        progress_percent=80,
        current_stage="core_intelligence",
        requested_capabilities_json=["analysis.static"],
        started_at=now,
    )
    step = IntelligenceRunStep(
        id=str(uuid.uuid4()),
        intelligence_run_id=irun.id,
        capability="analysis.static",
        job_id=job.id,
        execution_order=1,
        stage_group="core_intelligence",
        status=IntelligenceStepStatus.RUNNING.value,
        depends_on_json=[],
    )
    db_session.add_all([job, irun, step])
    db_session.commit()

    orchestrator = IntelligenceOrchestratorService(db_session)
    reconciled = orchestrator.reconcile_run(irun.id)
    assert reconciled.status == IntelligenceRunStatus.SUCCEEDED.value

    candidates = db_session.scalars(
        select(RootCauseCandidate).where(RootCauseCandidate.snapshot_id == snap_id)
    ).all()
    assert len(candidates) >= 3
