"""Read-only cross-engine intelligence aggregation grounded strictly in persisted records."""

from collections import defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from backend.app.models.base import (
    AnalysisFinding,
    AnalysisRun,
    ArchitectureRun,
    ArchitectureViolation,
    AuditRun,
    CodebaseHealthAssessment,
    CodeIndexRun,
    DependencyRun,
    DependencyVulnerability,
    RepositorySnapshot,
)
from backend.app.models.intelligence import IntelligenceStepStatus, RepositoryIntelligenceRun

MAX_EVIDENCE_LINKS = 50
MAX_SCAN_ROWS = 500


def _normalize_rel_path(path: Optional[str]) -> str:
    if not path:
        return ""
    return path.replace("\\", "/").lstrip("./").strip()


def _normalize_pkg_name(name: Optional[str], ecosystem: Optional[str] = None) -> str:
    if not name:
        return ""
    clean = name.strip().lower()
    if ecosystem == "pypi" or ecosystem is None:
        clean = clean.replace("_", "-")
    return clean


def _extract_root_package(specifier: Optional[str]) -> str:
    if not specifier:
        return ""
    raw = specifier.strip()
    if not raw or raw.startswith("."):
        return ""
    if raw.startswith("@"):
        parts = raw.split("/")
        return "/".join(parts[:2]).lower() if len(parts) >= 2 else raw.lower()
    return raw.split("/")[0].split(".")[0].strip().lower()


class IntelligenceAggregatorService:
    """Aggregates persisted domain run summaries and grounded cross-engine evidence references."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def aggregate_run(self, run: RepositoryIntelligenceRun) -> Dict[str, Any]:
        """Build unified summary references and evidence links without duplicating full child data."""
        snapshot: Optional[RepositorySnapshot] = None
        if run.snapshot_id:
            snapshot = self.db.scalar(
                select(RepositorySnapshot).where(
                    RepositorySnapshot.id == run.snapshot_id,
                    RepositorySnapshot.repository_id == run.repository_id,
                )
            )

        step_by_cap = {step.capability: step for step in (run.steps or [])}

        analysis_run = self._resolve_analysis_run(run, step_by_cap.get("analysis.static"))
        dep_run = self._resolve_dependency_run(run, step_by_cap.get("dependency.scan"))
        arch_run = self._resolve_architecture_run(run, step_by_cap.get("architecture.analyze"))
        index_run = self._resolve_index_run(run, step_by_cap.get("search.index"))
        health_assessment = self._resolve_health(run, step_by_cap.get("health.assess"))
        audit_run = self._resolve_audit(run, step_by_cap.get("cicd.audit"))

        references = {
            "snapshot": self._serialize_snapshot_ref(snapshot),
            "static_analysis": self._serialize_analysis_ref(analysis_run),
            "dependency_analysis": self._serialize_dependency_ref(dep_run),
            "architecture_analysis": self._serialize_architecture_ref(arch_run),
            "search_index": self._serialize_index_ref(index_run),
            "health_assessment": self._serialize_health_ref(health_assessment),
            "cicd_audit": self._serialize_audit_ref(audit_run),
        }

        evidence_links = self._build_grounded_evidence_links(
            analysis_run=analysis_run,
            dep_run=dep_run,
            arch_run=arch_run,
            health_assessment=health_assessment,
        )

        step_counts = self._summarize_step_counts(run)

        return {
            "references": references,
            "totals": {
                "static_findings": analysis_run.findings_count if analysis_run else 0,
                "dependencies_discovered": dep_run.dependencies_discovered if dep_run else 0,
                "dependency_vulnerabilities": dep_run.vulnerabilities_count if dep_run else 0,
                "architecture_modules": arch_run.modules_analyzed if arch_run else 0,
                "architecture_cycles": arch_run.cycles_count if arch_run else 0,
                "architecture_violations": arch_run.violations_count if arch_run else 0,
                "indexed_chunks": index_run.chunk_count if index_run else 0,
                "health_score": health_assessment.overall_score if health_assessment else None,
                "health_status": health_assessment.status if health_assessment else None,
                "cicd_overall_status": audit_run.overall_status if audit_run else None,
            },
            "step_counts": step_counts,
            "evidence_links": evidence_links,
        }

    # ------------------------------------------------------------------
    # Step Result Resolution
    # ------------------------------------------------------------------

    @staticmethod
    def _ref_entity_id(step: Any, key: str) -> Optional[str]:
        if step is None or not isinstance(step.result_ref_json, dict):
            return None
        val = step.result_ref_json.get(key)
        return val if isinstance(val, str) and val else None

    def _resolve_analysis_run(self, run: RepositoryIntelligenceRun, step: Any) -> Optional[AnalysisRun]:
        entity_id = self._ref_entity_id(step, "analysis_run_id")
        if entity_id:
            found = self.db.scalar(
                select(AnalysisRun).where(
                    AnalysisRun.id == entity_id,
                    AnalysisRun.repository_id == run.repository_id,
                )
            )
            if found:
                return found
        if not run.snapshot_id or step is None or step.status != IntelligenceStepStatus.SUCCEEDED.value:
            return None
        return self.db.scalar(
            select(AnalysisRun)
            .where(
                AnalysisRun.repository_id == run.repository_id,
                AnalysisRun.snapshot_id == run.snapshot_id,
                AnalysisRun.status == "completed",
            )
            .order_by(desc(AnalysisRun.started_at))
            .limit(1)
        )

    def _resolve_dependency_run(self, run: RepositoryIntelligenceRun, step: Any) -> Optional[DependencyRun]:
        entity_id = self._ref_entity_id(step, "dependency_run_id")
        if entity_id:
            found = self.db.scalar(
                select(DependencyRun).where(
                    DependencyRun.id == entity_id,
                    DependencyRun.repository_id == run.repository_id,
                )
            )
            if found:
                return found
        if not run.snapshot_id or step is None or step.status != IntelligenceStepStatus.SUCCEEDED.value:
            return None
        return self.db.scalar(
            select(DependencyRun)
            .where(
                DependencyRun.repository_id == run.repository_id,
                DependencyRun.snapshot_id == run.snapshot_id,
                DependencyRun.status == "completed",
            )
            .order_by(desc(DependencyRun.started_at))
            .limit(1)
        )

    def _resolve_architecture_run(self, run: RepositoryIntelligenceRun, step: Any) -> Optional[ArchitectureRun]:
        entity_id = self._ref_entity_id(step, "architecture_run_id")
        if entity_id:
            found = self.db.scalar(
                select(ArchitectureRun).where(
                    ArchitectureRun.id == entity_id,
                    ArchitectureRun.repository_id == run.repository_id,
                )
            )
            if found:
                return found
        if not run.snapshot_id or step is None or step.status != IntelligenceStepStatus.SUCCEEDED.value:
            return None
        return self.db.scalar(
            select(ArchitectureRun)
            .where(
                ArchitectureRun.repository_id == run.repository_id,
                ArchitectureRun.snapshot_id == run.snapshot_id,
                ArchitectureRun.status == "completed",
            )
            .order_by(desc(ArchitectureRun.started_at))
            .limit(1)
        )

    def _resolve_index_run(self, run: RepositoryIntelligenceRun, step: Any) -> Optional[CodeIndexRun]:
        entity_id = self._ref_entity_id(step, "index_run_id")
        if entity_id:
            found = self.db.scalar(
                select(CodeIndexRun).where(
                    CodeIndexRun.id == entity_id,
                    CodeIndexRun.repository_id == run.repository_id,
                )
            )
            if found:
                return found
        if not run.snapshot_id or step is None or step.status != IntelligenceStepStatus.SUCCEEDED.value:
            return None
        return self.db.scalar(
            select(CodeIndexRun)
            .where(
                CodeIndexRun.repository_id == run.repository_id,
                CodeIndexRun.snapshot_id == run.snapshot_id,
                CodeIndexRun.status == "completed",
            )
            .order_by(desc(CodeIndexRun.started_at))
            .limit(1)
        )

    def _resolve_health(
        self,
        run: RepositoryIntelligenceRun,
        step: Any,
    ) -> Optional[CodebaseHealthAssessment]:
        entity_id = self._ref_entity_id(step, "assessment_id")
        if entity_id:
            found = self.db.scalar(
                select(CodebaseHealthAssessment).where(
                    CodebaseHealthAssessment.id == entity_id,
                    CodebaseHealthAssessment.repository_id == run.repository_id,
                )
            )
            if found:
                return found
        if not run.snapshot_id or step is None or step.status != IntelligenceStepStatus.SUCCEEDED.value:
            return None
        return self.db.scalar(
            select(CodebaseHealthAssessment)
            .where(
                CodebaseHealthAssessment.repository_id == run.repository_id,
                CodebaseHealthAssessment.snapshot_id == run.snapshot_id,
            )
            .order_by(desc(CodebaseHealthAssessment.created_at))
            .limit(1)
        )

    def _resolve_audit(self, run: RepositoryIntelligenceRun, step: Any) -> Optional[AuditRun]:
        entity_id = self._ref_entity_id(step, "audit_id")
        if entity_id:
            found = self.db.scalar(
                select(AuditRun).where(
                    AuditRun.id == entity_id,
                    AuditRun.repository_id == run.repository_id,
                )
            )
            if found:
                return found
        if step is None or step.status != IntelligenceStepStatus.SUCCEEDED.value:
            return None
        return None

    # ------------------------------------------------------------------
    # Compact Reference Serializers
    # ------------------------------------------------------------------

    @staticmethod
    def _serialize_snapshot_ref(snap: Optional[RepositorySnapshot]) -> Optional[Dict[str, Any]]:
        if snap is None:
            return None
        return {
            "snapshot_id": snap.id,
            "status": snap.status,
            "branch": snap.branch,
            "commit_sha": snap.commit_sha,
            "file_count": snap.file_count,
            "source_file_count": snap.source_file_count,
            "total_lines_of_code": snap.total_lines_of_code,
            "completed_at": snap.completed_at.isoformat() if snap.completed_at else None,
        }

    @staticmethod
    def _serialize_analysis_ref(run: Optional[AnalysisRun]) -> Optional[Dict[str, Any]]:
        if run is None:
            return None
        summary = run.summary_json or {}
        return {
            "analysis_run_id": run.id,
            "snapshot_id": run.snapshot_id,
            "status": run.status,
            "files_discovered": run.files_discovered,
            "files_analyzed": run.files_analyzed,
            "files_skipped": run.files_skipped,
            "findings_count": run.findings_count,
            "severity_distribution": summary.get("severity_distribution", {}),
            "category_distribution": summary.get("category_distribution", {}),
        }

    @staticmethod
    def _serialize_dependency_ref(run: Optional[DependencyRun]) -> Optional[Dict[str, Any]]:
        if run is None:
            return None
        summary = run.summary_json or {}
        return {
            "dependency_run_id": run.id,
            "snapshot_id": run.snapshot_id,
            "status": run.status,
            "manifest_files_count": run.manifest_files_count,
            "dependencies_discovered": run.dependencies_discovered,
            "dependencies_resolved": run.dependencies_resolved,
            "vulnerabilities_count": run.vulnerabilities_count,
            "vulnerabilities_by_severity": summary.get("vulnerabilities_by_severity", {}),
        }

    @staticmethod
    def _serialize_architecture_ref(run: Optional[ArchitectureRun]) -> Optional[Dict[str, Any]]:
        if run is None:
            return None
        return {
            "architecture_run_id": run.id,
            "snapshot_id": run.snapshot_id,
            "status": run.status,
            "modules_analyzed": run.modules_analyzed,
            "internal_edges_count": run.internal_edges_count,
            "external_deps_count": run.external_deps_count,
            "cycles_count": run.cycles_count,
            "violations_count": run.violations_count,
            "policy_configured": run.policy_configured,
        }

    @staticmethod
    def _serialize_index_ref(run: Optional[CodeIndexRun]) -> Optional[Dict[str, Any]]:
        if run is None:
            return None
        return {
            "index_run_id": run.id,
            "snapshot_id": run.snapshot_id,
            "status": run.status,
            "chunk_count": run.chunk_count,
            "files_indexed": run.files_indexed,
            "files_skipped": run.files_skipped,
            "embedding_provider": run.embedding_provider,
        }

    @staticmethod
    def _serialize_health_ref(assessment: Optional[CodebaseHealthAssessment]) -> Optional[Dict[str, Any]]:
        if assessment is None:
            return None
        metrics = assessment.metrics_json or {}
        return {
            "assessment_id": assessment.id,
            "snapshot_id": assessment.snapshot_id,
            "status": assessment.status,
            "overall_score": assessment.overall_score,
            "scoring_version": assessment.scoring_version,
            "contributing_runs": {
                "analysis_run_id": assessment.analysis_run_id,
                "dependency_run_id": assessment.dependency_run_id,
                "architecture_run_id": assessment.architecture_run_id,
                "snapshot_id": assessment.snapshot_id,
            },
            "missing_inputs": metrics.get("missing_inputs", []),
        }

    @staticmethod
    def _serialize_audit_ref(audit: Optional[AuditRun]) -> Optional[Dict[str, Any]]:
        if audit is None:
            return None
        return {
            "audit_id": audit.id,
            "snapshot_id": audit.snapshot_id,
            "overall_status": audit.overall_status,
            "total_checks": audit.total_checks,
            "passed_checks": audit.passed_checks,
            "warning_checks": audit.warning_checks,
            "failed_checks": audit.failed_checks,
            "total_findings": audit.total_findings,
        }

    @staticmethod
    def _summarize_step_counts(run: RepositoryIntelligenceRun) -> Dict[str, int]:
        counts: Dict[str, int] = defaultdict(int)
        for step in run.steps or []:
            counts[step.status] += 1
        return {
            "total": len(run.steps or []),
            "succeeded": counts[IntelligenceStepStatus.SUCCEEDED.value],
            "failed": counts[IntelligenceStepStatus.FAILED.value],
            "blocked": counts[IntelligenceStepStatus.BLOCKED.value],
            "cancelled": counts[IntelligenceStepStatus.CANCELLED.value],
            "running": counts[IntelligenceStepStatus.RUNNING.value],
            "queued": counts[IntelligenceStepStatus.QUEUED.value],
            "pending_dependency": counts[IntelligenceStepStatus.PENDING_DEPENDENCY.value],
        }

    # ------------------------------------------------------------------
    # Grounded Cross-Engine Evidence Linking (No speculation/fabrication)
    # ------------------------------------------------------------------

    def _build_grounded_evidence_links(
        self,
        *,
        analysis_run: Optional[AnalysisRun],
        dep_run: Optional[DependencyRun],
        arch_run: Optional[ArchitectureRun],
        health_assessment: Optional[CodebaseHealthAssessment],
    ) -> Dict[str, Any]:
        findings_by_path: Dict[str, List[AnalysisFinding]] = defaultdict(list)
        if analysis_run is not None:
            rows = list(
                self.db.scalars(
                    select(AnalysisFinding)
                    .where(AnalysisFinding.analysis_run_id == analysis_run.id)
                    .order_by(AnalysisFinding.file_path, AnalysisFinding.start_line)
                    .limit(MAX_SCAN_ROWS)
                ).all()
            )
            for f in rows:
                norm = _normalize_rel_path(f.file_path)
                if norm:
                    findings_by_path[norm].append(f)

        vulns: List[DependencyVulnerability] = []
        if dep_run is not None:
            vulns = list(
                self.db.scalars(
                    select(DependencyVulnerability)
                    .where(DependencyVulnerability.dependency_run_id == dep_run.id)
                    .order_by(DependencyVulnerability.package_name)
                    .limit(MAX_SCAN_ROWS)
                ).all()
            )

        graph = ((arch_run.summary_json or {}).get("graph") or {}) if arch_run is not None else {}
        raw_modules = graph.get("modules") or {}
        modules_by_path: Dict[str, Dict[str, Any]] = {}
        for mod_key, mod_data in raw_modules.items():
            if not isinstance(mod_data, dict):
                continue
            mod_path = _normalize_rel_path(mod_data.get("path") or mod_key)
            if mod_path:
                modules_by_path[mod_path] = mod_data

        cycles_by_path: Dict[str, List[str]] = defaultdict(list)
        for cyc in graph.get("cycles") or []:
            if not isinstance(cyc, dict):
                continue
            cyc_id = str(cyc.get("id") or "cycle")
            for mod_ref in cyc.get("modules") or []:
                norm = _normalize_rel_path(str(mod_ref))
                if norm:
                    cycles_by_path[norm].append(cyc_id)

        violations_by_path: Dict[str, List[ArchitectureViolation]] = defaultdict(list)
        if arch_run is not None:
            viols = list(
                self.db.scalars(
                    select(ArchitectureViolation)
                    .where(ArchitectureViolation.architecture_run_id == arch_run.id)
                    .limit(MAX_SCAN_ROWS)
                ).all()
            )
            for v in viols:
                src = _normalize_rel_path(v.source_module)
                if src:
                    violations_by_path[src].append(v)

        # Map normalized external imported package root -> source module paths using persisted external edges
        importers_by_pkg: Dict[str, Set[str]] = defaultdict(set)
        for edge in graph.get("external_edges") or []:
            if not isinstance(edge, dict):
                continue
            src = _normalize_rel_path(edge.get("source_path"))
            spec = edge.get("specifier")
            pkg_root = _extract_root_package(spec)
            if src and pkg_root:
                importers_by_pkg[_normalize_pkg_name(pkg_root)].add(src)

        # 1. Dependency vulnerability <-> affected modules (grounded in external_edges & manifest_path)
        dependency_module_links: List[Dict[str, Any]] = []
        for vuln in vulns:
            norm_pkg = _normalize_pkg_name(vuln.package_name, vuln.ecosystem)
            importing_modules = sorted(importers_by_pkg.get(norm_pkg, set()))
            if not importing_modules and not vuln.manifest_path:
                continue
            dependency_module_links.append(
                {
                    "vulnerability_id": vuln.id,
                    "advisory_id": vuln.advisory_id,
                    "package_name": vuln.package_name,
                    "ecosystem": vuln.ecosystem,
                    "severity": vuln.severity,
                    "manifest_path": _normalize_rel_path(vuln.manifest_path),
                    "remediation_version": vuln.remediation_version,
                    "importing_modules": importing_modules[:25],
                    "importing_module_count": len(importing_modules),
                }
            )
            if len(dependency_module_links) >= MAX_EVIDENCE_LINKS:
                break

        # 2. Module-level correlation linking persisted static findings + architecture coupling/cycles/violations
        correlated_paths: Set[str] = set(findings_by_path.keys()) & (
            set(modules_by_path.keys()) | set(violations_by_path.keys()) | set(cycles_by_path.keys())
        )
        all_hotspot_paths: Set[str] = (
            correlated_paths
            | {p for p, flist in findings_by_path.items() if len(flist) >= 2}
            | set(violations_by_path.keys())
        )

        module_finding_links: List[Dict[str, Any]] = []
        for path in sorted(all_hotspot_paths):
            f_list = findings_by_path.get(path, [])
            v_list = violations_by_path.get(path, [])
            c_list = cycles_by_path.get(path, [])
            mod_meta = modules_by_path.get(path)
            if not (f_list and (v_list or c_list or mod_meta or len(f_list) >= 2)):
                continue
            severities: Dict[str, int] = defaultdict(int)
            for f in f_list:
                severities[f.severity] += 1
            module_finding_links.append(
                {
                    "file_path": path,
                    "in_architecture_graph": mod_meta is not None,
                    "static_finding_count": len(f_list),
                    "static_finding_ids": [f.id for f in f_list[:20]],
                    "severity_breakdown": dict(severities),
                    "architecture_violation_count": len(v_list),
                    "architecture_violation_ids": [v.id for v in v_list[:10]],
                    "cycle_ids": sorted(set(c_list)),
                    "afferent_coupling": mod_meta.get("afferent_coupling") if mod_meta else None,
                    "efferent_coupling": mod_meta.get("efferent_coupling") if mod_meta else None,
                    "instability": mod_meta.get("instability") if mod_meta else None,
                }
            )
            if len(module_finding_links) >= MAX_EVIDENCE_LINKS:
                break

        # Sort hotspots with highest combined cross-engine signal first deterministically
        module_finding_links.sort(
            key=lambda item: (
                -(item["static_finding_count"] + item["architecture_violation_count"] * 2 + len(item["cycle_ids"]) * 2),
                item["file_path"],
            )
        )

        health_provenance: Optional[Dict[str, Any]] = None
        if health_assessment is not None:
            health_provenance = {
                "assessment_id": health_assessment.id,
                "snapshot_id": health_assessment.snapshot_id,
                "analysis_run_id": health_assessment.analysis_run_id,
                "dependency_run_id": health_assessment.dependency_run_id,
                "architecture_run_id": health_assessment.architecture_run_id,
            }

        return {
            "module_finding_links": module_finding_links,
            "dependency_module_links": dependency_module_links,
            "health_provenance": health_provenance,
        }

    # ------------------------------------------------------------------
    # Phase 5.1 Normalized Domain Extension (Backward-Compatible)
    # ------------------------------------------------------------------

    def normalize_run_domain(
        self,
        run: RepositoryIntelligenceRun,
        *,
        persist: bool = True,
    ):
        """Normalize persisted engine outputs linked to run into entities & evidence."""
        from backend.app.services.intelligence.normalizer import IntelligenceNormalizationPipeline

        pipeline = IntelligenceNormalizationPipeline(self.db)
        return pipeline.normalize_intelligence_run(run.id, persist=persist)

    def get_normalized_domain_overview(
        self,
        run: RepositoryIntelligenceRun,
    ) -> Dict[str, Any]:
        """Return read-only normalized domain counts for run's repository & snapshot."""
        from backend.app.services.intelligence.normalizer import IntelligenceNormalizationPipeline

        if not run.snapshot_id:
            return {
                "repository_id": run.repository_id,
                "snapshot_id": "",
                "entities_total": 0,
                "evidence_total": 0,
                "links_total": 0,
                "entities_by_type": {},
                "evidence_by_engine": {},
                "evidence_by_category": {},
            }

        pipeline = IntelligenceNormalizationPipeline(self.db)
        summary = pipeline.get_snapshot_summary(run.repository_id, run.snapshot_id)
        if summary["entities_total"] > 0 or summary["evidence_total"] > 0:
            return summary

        # Side-effect-free on-demand extraction if normalized rows were not persisted yet
        batch = pipeline.normalize_snapshot(
            run.repository_id,
            run.snapshot_id,
            intelligence_run_id=run.id,
            persist=False,
        )
        by_type: Dict[str, int] = {}
        for ent in batch.entities:
            by_type[ent.entity_type.value] = by_type.get(ent.entity_type.value, 0) + 1
        by_engine: Dict[str, int] = {}
        by_cat: Dict[str, int] = {}
        for ev in batch.evidence:
            by_engine[ev.source_engine.value] = by_engine.get(ev.source_engine.value, 0) + 1
            by_cat[ev.evidence_category.value] = by_cat.get(ev.evidence_category.value, 0) + 1
        return {
            "repository_id": run.repository_id,
            "snapshot_id": run.snapshot_id,
            "entities_total": batch.entities_normalized,
            "evidence_total": batch.evidence_normalized,
            "links_total": batch.links_normalized,
            "entities_by_type": by_type,
            "evidence_by_engine": by_engine,
            "evidence_by_category": by_cat,
        }

    # ------------------------------------------------------------------
    # Phase 5.2 Cross-Engine Correlation Extension (Read-Only / Explicit)
    # ------------------------------------------------------------------

    def correlate_run(
        self,
        run: RepositoryIntelligenceRun,
        *,
        persist: bool = True,
    ):
        """Evaluate deterministic Phase 5.2 cross-engine correlations for run's snapshot."""
        from backend.app.services.intelligence.correlation_engine import CorrelationEngine

        return CorrelationEngine(self.db).correlate_intelligence_run(
            run.id, persist=persist
        )

    def get_run_correlations(
        self,
        run: RepositoryIntelligenceRun,
        *,
        correlation_type: Optional[str] = None,
        source_engine: Optional[str] = None,
        min_confidence: Optional[float] = None,
        status: Optional[str] = "active",
        is_contextual: Optional[bool] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> Dict[str, Any]:
        """List persisted correlations for run's repository & snapshot safely."""
        from backend.app.services.intelligence.correlation_engine import CorrelationEngine

        if not run.snapshot_id:
            return {
                "items": [],
                "total": 0,
                "page": page,
                "page_size": page_size,
                "summary": {
                    "repository_id": run.repository_id,
                    "snapshot_id": "",
                    "active_groups": 0,
                    "obsolete_groups": 0,
                    "contextual_groups": 0,
                    "strong_groups": 0,
                    "groups_by_type": {},
                    "groups_by_confidence_tier": {},
                },
            }

        engine = CorrelationEngine(self.db)
        items, total = engine.list_correlations(
            run.repository_id,
            run.snapshot_id,
            correlation_type=correlation_type,
            source_engine=source_engine,
            min_confidence=min_confidence,
            status=status,
            is_contextual=is_contextual,
            page=page,
            page_size=page_size,
        )
        summary = engine.get_correlation_summary(run.repository_id, run.snapshot_id)
        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "summary": summary,
        }

    # ------------------------------------------------------------------
    # Phase 5.3 Root Cause Analysis Extension (Read-Only / Explicit)
    # ------------------------------------------------------------------

    def analyze_root_causes(
        self,
        run: RepositoryIntelligenceRun,
        *,
        persist: bool = True,
    ):
        """Evaluate deterministic Phase 5.3 Root Cause Candidates for run's snapshot."""
        from backend.app.services.intelligence.rca_analyzer import RootCauseAnalyzer

        return RootCauseAnalyzer(self.db).analyze_intelligence_run(
            run.id, persist=persist
        )

    def get_run_root_causes(
        self,
        run: RepositoryIntelligenceRun,
        *,
        status: Optional[str] = None,
        confidence_tier: Optional[str] = None,
        candidate_type: Optional[str] = None,
        correlation_group_id: Optional[str] = None,
        verification_status: Optional[str] = None,
        page: int = 1,
        page_size: int = 50,
    ) -> Dict[str, Any]:
        """List persisted RootCauseCandidate records for run's repository & snapshot safely."""
        from backend.app.services.intelligence.rca_analyzer import RootCauseAnalyzer

        if not run.snapshot_id:
            return {
                "items": [],
                "total": 0,
                "page": page,
                "page_size": page_size,
                "summary": {
                    "repository_id": run.repository_id,
                    "snapshot_id": "",
                    "active_candidates": 0,
                    "obsolete_candidates": 0,
                    "rejected_candidates": 0,
                    "candidates_by_type": {},
                    "candidates_by_confidence_tier": {},
                    "candidates_by_verification_status": {},
                },
            }

        analyzer = RootCauseAnalyzer(self.db)
        items, total = analyzer.list_candidates(
            run.repository_id,
            run.snapshot_id,
            status=status,
            confidence_tier=confidence_tier,
            candidate_type=candidate_type,
            correlation_group_id=correlation_group_id,
            verification_status=verification_status,
            page=page,
            page_size=page_size,
        )
        summary = analyzer.get_candidate_summary(run.repository_id, run.snapshot_id)
        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "summary": summary,
        }

    # ------------------------------------------------------------------
    # Phase 5.4 Impact Analysis & Risk Prioritization Extension
    # ------------------------------------------------------------------

    def analyze_impact(self, run: RepositoryIntelligenceRun, *, persist: bool = True):
        """Evaluate bounded Phase 5.4 ImpactAnalysis records for run's snapshot."""
        from backend.app.services.intelligence.impact_analyzer import ImpactAnalysisService

        return ImpactAnalysisService(self.db).analyze_intelligence_run(
            run.id, persist=persist
        )

    def get_run_impacts(
        self,
        run: RepositoryIntelligenceRun,
        *,
        impact_classification: Optional[str] = None,
        entity_type: Optional[str] = None,
        root_cause_candidate_id: Optional[str] = None,
        status: Optional[str] = "active",
        page: int = 1,
        page_size: int = 50,
    ) -> Dict[str, Any]:
        """List persisted ImpactAnalysis records for run's repository & snapshot safely."""
        from backend.app.services.intelligence.impact_analyzer import ImpactAnalysisService

        if not run.snapshot_id:
            return {
                "items": [],
                "total": 0,
                "page": page,
                "page_size": page_size,
                "summary": {
                    "repository_id": run.repository_id,
                    "snapshot_id": "",
                    "active_analyses": 0,
                    "obsolete_analyses": 0,
                    "total_direct_entities": 0,
                    "total_indirect_entities": 0,
                    "by_classification": {},
                },
            }

        service = ImpactAnalysisService(self.db)
        items, total = service.list_impacts(
            run.repository_id,
            run.snapshot_id,
            impact_classification=impact_classification,
            entity_type=entity_type,
            root_cause_candidate_id=root_cause_candidate_id,
            status=status,
            page=page,
            page_size=page_size,
        )
        summary = service.get_impact_summary(run.repository_id, run.snapshot_id)
        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "summary": summary,
        }

    def assess_risks(self, run: RepositoryIntelligenceRun, *, persist: bool = True):
        """Evaluate Phase 5.4 RiskAssessment prioritization for run's snapshot."""
        from backend.app.services.intelligence.risk_analyzer import RiskAssessmentService

        return RiskAssessmentService(self.db).assess_intelligence_run(
            run.id, persist=persist
        )

    def get_run_risks(
        self,
        run: RepositoryIntelligenceRun,
        *,
        risk_tier: Optional[str] = None,
        verification_status: Optional[str] = None,
        candidate_type: Optional[str] = None,
        min_confidence: Optional[float] = None,
        status: Optional[str] = "active",
        page: int = 1,
        page_size: int = 50,
    ) -> Dict[str, Any]:
        """List prioritized RiskAssessment records for run's repository & snapshot safely."""
        from backend.app.services.intelligence.risk_analyzer import RiskAssessmentService

        if not run.snapshot_id:
            return {
                "items": [],
                "total": 0,
                "page": page,
                "page_size": page_size,
                "summary": {
                    "repository_id": run.repository_id,
                    "snapshot_id": "",
                    "active_assessments": 0,
                    "obsolete_assessments": 0,
                    "by_risk_tier": {},
                    "by_verification_status": {},
                    "by_confidence_tier": {},
                },
            }

        service = RiskAssessmentService(self.db)
        items, total = service.list_risks(
            run.repository_id,
            run.snapshot_id,
            risk_tier=risk_tier,
            verification_status=verification_status,
            candidate_type=candidate_type,
            min_confidence=min_confidence,
            status=status,
            page=page,
            page_size=page_size,
        )
        summary = service.get_risk_summary(run.repository_id, run.snapshot_id)
        return {
            "items": items,
            "total": total,
            "page": page,
            "page_size": page_size,
            "summary": summary,
        }
