"""Integration tests for CodeSentinel AI 2.0 Phase 3: Remediation & CI/CD Async Handlers."""

import os
from pathlib import Path
import tempfile
import uuid

import pytest
from sqlalchemy.orm import sessionmaker

from backend.app.core.config import settings
from backend.app.core.exceptions import EntityValidationError, NotFoundError
from backend.app.handlers import default_job_registry, register_default_handlers
from backend.app.models.base import (
    AnalysisFinding,
    AnalysisRun,
    AuditRun,
    RemediationProposal,
    Repository,
    RepositoryFile,
    RepositorySnapshot,
)
from backend.app.models.job import JobStatus
from backend.app.services.job_service import JobService
from backend.app.workers.job_worker import JobWorker


@pytest.fixture
def phase3_repo_fixture(test_db_session):
    """Create two repositories with completed snapshots and a remediable eval() finding."""
    temp_dir = tempfile.mkdtemp(prefix="csai_phase3_repo_")
    app_file = Path(temp_dir) / "app.py"
    source_code = (
        "import ast\n"
        "\n"
        "def run_eval(user_data):\n"
        "    return eval(user_data)\n"
    )
    app_file.write_text(source_code, encoding="utf-8")

    orig_roots = settings.LOCAL_REPOSITORY_ROOTS
    settings.LOCAL_REPOSITORY_ROOTS = [os.path.dirname(temp_dir)]

    repo_a = Repository(
        id=f"repo-p3-a-{uuid.uuid4().hex[:8]}",
        name="Phase3 Primary Repo",
        source_type="local",
        source_identifier=f"local:{temp_dir}",
        source_url=temp_dir,
        status="completed",
    )
    repo_b = Repository(
        id=f"repo-p3-b-{uuid.uuid4().hex[:8]}",
        name="Phase3 Other Repo",
        source_type="local",
        source_identifier="local:/tmp/other",
        source_url=temp_dir,
        status="completed",
    )
    test_db_session.add_all([repo_a, repo_b])
    test_db_session.flush()

    snap_a = RepositorySnapshot(
        id=f"snap-p3-a-{uuid.uuid4().hex[:8]}",
        repository_id=repo_a.id,
        status="completed",
        file_count=1,
        source_file_count=1,
    )
    test_db_session.add(snap_a)
    test_db_session.flush()

    rf = RepositoryFile(
        id=str(uuid.uuid4()),
        snapshot_id=snap_a.id,
        relative_path="app.py",
        file_name="app.py",
        extension=".py",
        language="Python",
        size_bytes=len(source_code.encode("utf-8")),
        line_count=4,
        is_source_file=True,
        is_binary=False,
    )
    test_db_session.add(rf)

    analysis_run = AnalysisRun(
        id=f"an-p3-{uuid.uuid4().hex[:8]}",
        repository_id=repo_a.id,
        snapshot_id=snap_a.id,
        status="completed",
        findings_count=1,
    )
    test_db_session.add(analysis_run)
    test_db_session.flush()

    finding = AnalysisFinding(
        id=f"find-p3-{uuid.uuid4().hex[:8]}",
        analysis_run_id=analysis_run.id,
        repository_id=repo_a.id,
        snapshot_id=snap_a.id,
        rule_id="PYSEC001",
        rule_name="Dynamic Code Execution",
        title="Unsafe eval usage",
        description="Detected call to eval()",
        severity="HIGH",
        confidence="HIGH",
        category="SECURITY",
        file_path="app.py",
        start_line=4,
        end_line=4,
        evidence_summary="return eval(user_data)",
        fingerprint=f"fp-p3-{uuid.uuid4().hex[:8]}",
    )
    test_db_session.add(finding)
    test_db_session.commit()

    yield {
        "repo_a": repo_a,
        "repo_b": repo_b,
        "snap_a": snap_a,
        "finding": finding,
        "app_file": app_file,
        "original_source": source_code,
    }

    settings.LOCAL_REPOSITORY_ROOTS = orig_roots


def test_phase3_handlers_registered_with_safety_flags():
    register_default_handlers(default_job_registry)
    rem_handler = default_job_registry.require("remediation.propose")
    cicd_handler = default_job_registry.require("cicd.audit")

    assert rem_handler.requires_repository is True
    assert rem_handler.is_idempotent is False
    assert cicd_handler.requires_repository is True
    assert cicd_handler.is_idempotent is True


def test_remediation_propose_handler_end_to_end_and_safety(test_db_session, phase3_repo_fixture):
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=test_db_session.get_bind())
    svc = JobService(test_db_session, registry=default_job_registry)
    worker = JobWorker(session_factory=SessionFactory, registry=default_job_registry, worker_id="p3-rem-w")

    repo_a = phase3_repo_fixture["repo_a"]
    repo_b = phase3_repo_fixture["repo_b"]
    snap_a = phase3_repo_fixture["snap_a"]
    finding = phase3_repo_fixture["finding"]

    # Validation checks
    with pytest.raises(EntityValidationError, match="finding_id"):
        svc.create_job(job_type="remediation.propose", repository_id=repo_a.id, payload={})

    # Even if max_retries > 0 is requested, non-idempotent handler enforces is_idempotent=False
    job = svc.create_job(
        job_type="remediation.propose",
        repository_id=repo_a.id,
        payload={"finding_id": finding.id, "snapshot_id": snap_a.id, "notes": "Async Phase 3 test"},
        max_retries=3,
    )
    assert job.is_idempotent is False

    completed = worker.run_once()
    assert completed is not None
    assert completed.status == JobStatus.SUCCEEDED.value
    assert completed.progress_percent == 100.0
    result = completed.result_json
    assert result["proposal_id"]
    assert result["proposal_status"] == "VALIDATED"
    assert result["validation_passed"] is True
    assert result["partial_failure"] is False
    assert result["applied"] is False
    assert result["requires_human_approval"] is True

    # Source file on disk must NEVER be modified automatically by remediation.propose
    assert phase3_repo_fixture["app_file"].read_text(encoding="utf-8") == phase3_repo_fixture["original_source"]

    # Persisted proposal remains in VALIDATED (not APPLIED)
    test_db_session.expire_all()
    prop = test_db_session.get(RemediationProposal, result["proposal_id"])
    assert prop is not None
    assert prop.status == "VALIDATED"
    assert prop.applied_at is None

    # Finding belonging to repo_a cannot be proposed under repo_b
    wrong_repo_job = svc.create_job(
        job_type="remediation.propose",
        repository_id=repo_b.id,
        payload={"finding_id": finding.id},
        max_retries=2,
    )
    wrong_res = worker.run_once()
    assert wrong_res.id == wrong_repo_job.id
    assert wrong_res.status == JobStatus.FAILED.value
    assert wrong_res.retry_count == 0  # Non-idempotent: must not retry


def test_remediation_propose_surfaces_validation_failure_explicitly(
    test_db_session,
    phase3_repo_fixture,
    monkeypatch,
):
    from backend.app.services.remediation.service import default_remediation_service
    from backend.app.services.remediation.validator import ValidationOutcome

    def fake_failed_validate(**_kwargs):
        return (
            False,
            [
                ValidationOutcome(
                    check_id="CHK-SYNTAX",
                    check_name="AST Syntax Validity",
                    status="FAILED",
                    explanation="Simulated post-patch syntax regression",
                    diagnostic_message="SyntaxError on line 4",
                )
            ],
            "Validation failed",
        )

    monkeypatch.setattr(default_remediation_service.validator, "validate", fake_failed_validate)

    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=test_db_session.get_bind())
    svc = JobService(test_db_session, registry=default_job_registry)
    worker = JobWorker(session_factory=SessionFactory, registry=default_job_registry, worker_id="p3-valfail-w")

    job = svc.create_job(
        job_type="remediation.propose",
        repository_id=phase3_repo_fixture["repo_a"].id,
        payload={"finding_id": phase3_repo_fixture["finding"].id},
    )
    finished = worker.run_once()
    assert finished.id == job.id
    res = finished.result_json
    assert res["proposal_status"] == "VALIDATION_FAILED"
    assert res["validation_passed"] is False
    assert res["partial_failure"] is True
    assert len(res["failed_checks"]) == 1
    assert res["applied"] is False


def test_cicd_audit_handler_end_to_end_and_cancellation(test_db_session, phase3_repo_fixture):
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=test_db_session.get_bind())
    svc = JobService(test_db_session, registry=default_job_registry)
    worker = JobWorker(session_factory=SessionFactory, registry=default_job_registry, worker_id="p3-audit-w")

    repo_a = phase3_repo_fixture["repo_a"]
    snap_a = phase3_repo_fixture["snap_a"]

    job = svc.create_job(
        job_type="cicd.audit",
        repository_id=repo_a.id,
        payload={"snapshot_id": snap_a.id},
    )
    done = worker.run_once()
    assert done.id == job.id
    assert done.status == JobStatus.SUCCEEDED.value
    res = done.result_json
    assert res["audit_id"]
    assert res["repository_id"] == repo_a.id
    assert res["snapshot_id"] == snap_a.id
    assert res["total_checks"] == 6
    assert res["has_sarif"] is True
    assert res["has_markdown"] is True
    assert res["partial_failure"] is True  # dependency & architecture not yet run -> skipped pillars reported

    test_db_session.expire_all()
    audit_row = test_db_session.get(AuditRun, res["audit_id"])
    assert audit_row is not None
    assert audit_row.sarif_json
    assert audit_row.markdown_report

    # Queued cancellation
    canc_job = svc.create_job(job_type="cicd.audit", repository_id=repo_a.id, payload={})
    cancelled = svc.request_cancellation(canc_job.id, reason="Aborted before audit run")
    assert cancelled.status == JobStatus.CANCELLED.value
    assert worker.run_once() is None


def test_phase3_async_apis_e2e_worker_polling_and_sync_compat(test_client_with_db, test_db_session, phase3_repo_fixture):
    repo_a = phase3_repo_fixture["repo_a"]
    repo_b = phase3_repo_fixture["repo_b"]
    snap_a = phase3_repo_fixture["snap_a"]
    finding = phase3_repo_fixture["finding"]

    # 1. Verify /api/v1/jobs/types includes remediation.propose and cicd.audit
    types_resp = test_client_with_db.get("/api/v1/jobs/types")
    assert types_resp.status_code == 200
    types_map = {t["job_type"]: t for t in types_resp.json()}
    assert "remediation.propose" in types_map
    assert types_map["remediation.propose"]["is_idempotent"] is False
    assert "cicd.audit" in types_map

    # 2. Cross-repo finding ownership rejected cleanly at async submission API
    bad_owner = test_client_with_db.post(
        "/api/v1/remediation/proposals/async",
        json={"repository_id": repo_b.id, "finding_id": finding.id},
    )
    assert bad_owner.status_code == 404

    # 3. Submit async remediation proposal + async CI/CD audit
    rem_sub = test_client_with_db.post(
        "/api/v1/remediation/proposals/async",
        json={"repository_id": repo_a.id, "finding_id": finding.id, "snapshot_id": snap_a.id},
        headers={"Idempotency-Key": "p3-rem-1"},
    )
    assert rem_sub.status_code == 202
    rem_data = rem_sub.json()
    assert rem_data["job_type"] == "remediation.propose"
    assert rem_data["status"] == "queued"

    # Duplicate idempotency key -> 409
    assert (
        test_client_with_db.post(
            "/api/v1/remediation/proposals/async",
            json={"repository_id": repo_a.id, "finding_id": finding.id},
            headers={"Idempotency-Key": "p3-rem-1"},
        ).status_code
        == 409
    )

    audit_sub = test_client_with_db.post(
        "/api/v1/cicd/audits/run/async",
        json={"repository_id": repo_a.id, "snapshot_id": snap_a.id},
        headers={"Idempotency-Key": "p3-audit-1"},
    )
    assert audit_sub.status_code == 202
    audit_data = audit_sub.json()
    assert audit_data["job_type"] == "cicd.audit"
    assert audit_data["status"] == "queued"

    # 4. Run worker against the DB to execute both persisted jobs
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=test_db_session.get_bind())
    worker = JobWorker(session_factory=SessionFactory, registry=default_job_registry, worker_id="p3-e2e-w")
    processed = worker.run_pending(max_jobs=10)
    assert len(processed) == 2

    # 5. Poll lightweight status & inspect full job results + downstream resources
    rem_poll = test_client_with_db.get(rem_data["status_url"])
    assert rem_poll.status_code == 200
    assert rem_poll.json()["status"] == "succeeded"

    rem_detail = test_client_with_db.get(rem_data["job_url"])
    assert rem_detail.status_code == 200
    proposal_id = rem_detail.json()["result_json"]["proposal_id"]
    assert test_client_with_db.get(f"/api/v1/remediation/proposals/{proposal_id}").status_code == 200

    audit_poll = test_client_with_db.get(audit_data["status_url"])
    assert audit_poll.status_code == 200
    assert audit_poll.json()["status"] == "succeeded"

    audit_detail = test_client_with_db.get(audit_data["job_url"])
    audit_id = audit_detail.json()["result_json"]["audit_id"]
    assert test_client_with_db.get(f"/api/v1/cicd/audits/{audit_id}").status_code == 200
    assert test_client_with_db.get(f"/api/v1/cicd/audits/{audit_id}/sarif").status_code == 200
    assert test_client_with_db.get(f"/api/v1/cicd/audits/{audit_id}/markdown").status_code == 200

    # 6. Synchronous CI/CD audit endpoint remains operational
    sync_audit = test_client_with_db.post(
        "/api/v1/cicd/audits/run",
        json={"repository_id": repo_a.id, "snapshot_id": snap_a.id},
    )
    assert sync_audit.status_code == 200
