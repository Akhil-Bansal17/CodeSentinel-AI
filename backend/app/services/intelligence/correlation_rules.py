"""Centralized registry of deterministic Cross-Engine Correlation rules (Phase 5.2)."""

from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from backend.app.services.intelligence.contracts import (
    EntityReferenceRole,
    EntityType,
    EvidenceCategory,
    EvidenceEntityLinkContract,
    NormalizedEntityContract,
    NormalizedEvidenceContract,
    ProvenanceLinkStatus,
    SourceEngine,
)
from backend.app.services.intelligence.correlation_confidence import CorrelationConfidenceService
from backend.app.services.intelligence.correlation_contracts import (
    CorrelationGroupDraft,
    CorrelationMembershipDraft,
    CorrelationMembershipRole,
    CorrelationRuleDefinition,
    CorrelationType,
)
from backend.app.services.intelligence.correlation_identity import build_correlation_key
from backend.app.services.intelligence.identity import (
    normalize_package_name,
    normalize_repo_relative_path,
)
from backend.app.services.intelligence.validation import sanitize_intelligence_metadata


@dataclass(frozen=True)
class CorrelationEvaluationInput:
    """Validated, snapshot-scoped inputs evaluated by deterministic correlation rules."""

    repository_id: str
    snapshot_id: str
    intelligence_run_id: Optional[str]
    entities_by_id: Dict[str, NormalizedEntityContract]
    evidence_by_id: Dict[str, NormalizedEvidenceContract]
    links_by_evidence: Dict[str, List[EvidenceEntityLinkContract]]
    links_by_entity: Dict[str, List[EvidenceEntityLinkContract]]
    external_edges: List[Dict[str, Any]]
    internal_edges: List[Dict[str, Any]]


def _extract_pkg_root(specifier: Optional[str], target_path: Optional[str]) -> str:
    raw = (target_path or specifier or "").strip()
    if not raw or raw.startswith("."):
        return ""
    if raw.startswith("@"):
        parts = raw.split("/")
        return "/".join(parts[:2]).lower() if len(parts) >= 2 else raw.lower()
    return raw.split("/")[0].split(".")[0].strip().lower()


def _prov_ref(ev: NormalizedEvidenceContract) -> Dict[str, Any]:
    return {
        "source_engine": ev.source_engine.value,
        "source_record_type": ev.source_record_type,
        "source_record_id": ev.source_record_id,
        "source_run_id": ev.provenance.source_run_id,
        "snapshot_id": ev.snapshot_id,
        "link_status": ev.provenance.link_status.value,
    }


def _symbol_bounds(entity: NormalizedEntityContract) -> Optional[Tuple[str, int, int]]:
    if entity.entity_type not in (EntityType.FUNCTION, EntityType.CLASS, EntityType.SYMBOL):
        return None
    if not entity.normalized_path:
        return None
    start = entity.metadata.get("start_line")
    end = entity.metadata.get("end_line") or start
    if isinstance(start, int) and isinstance(end, int) and start >= 1:
        return entity.normalized_path, start, max(start, end)
    return None


def _make_group_draft(
    *,
    ctx: CorrelationEvaluationInput,
    rule: CorrelationRuleDefinition,
    anchor_key: str,
    title: str,
    explanation: str,
    limitations: str,
    relationship_strength: str,
    memberships: List[CorrelationMembershipDraft],
    metadata: Optional[Dict[str, Any]] = None,
) -> Optional[CorrelationGroupDraft]:
    unique_ev_ids = sorted({m.evidence_id for m in memberships})
    if len(unique_ev_ids) < rule.minimum_evidence_count:
        return None

    unique_ent_ids = sorted({m.entity_id for m in memberships})
    ev_items = [ctx.evidence_by_id[eid] for eid in unique_ev_ids if eid in ctx.evidence_by_id]
    ent_items = [ctx.entities_by_id[eid] for eid in unique_ent_ids if eid in ctx.entities_by_id]
    if len(ev_items) < rule.minimum_evidence_count or not ent_items:
        return None

    # Enforce strict snapshot/provenance boundary prior to scoring
    for ev in ev_items:
        if (
            ev.repository_id != ctx.repository_id
            or ev.snapshot_id != ctx.snapshot_id
            or ev.provenance.link_status != ProvenanceLinkStatus.VERIFIED
        ):
            return None

    assessment = CorrelationConfidenceService.score(
        rule=rule,
        evidence_items=ev_items,
        entities=ent_items,
        relationship_strength=relationship_strength,
        repository_id=ctx.repository_id,
        snapshot_id=ctx.snapshot_id,
    )
    correlation_key = build_correlation_key(
        repository_id=ctx.repository_id,
        snapshot_id=ctx.snapshot_id,
        correlation_type=rule.correlation_type,
        rule_id=rule.rule_id,
        rule_version=rule.rule_version,
        anchor_key=anchor_key,
        entity_keys=[e.canonical_key for e in ent_items],
        evidence_keys=[ev.evidence_key for ev in ev_items],
    )

    dedup_members: Dict[Tuple[str, str, str], CorrelationMembershipDraft] = {}
    for m in memberships:
        dedup_members[(m.evidence_id, m.entity_id, m.relationship_role.value)] = m
    ordered_members = [
        dedup_members[k] for k in sorted(dedup_members.keys())
    ]

    return CorrelationGroupDraft(
        repository_id=ctx.repository_id,
        snapshot_id=ctx.snapshot_id,
        intelligence_run_id=ctx.intelligence_run_id,
        correlation_key=correlation_key,
        correlation_type=rule.correlation_type,
        title=title[:512],
        is_contextual=rule.is_contextual,
        confidence=assessment.confidence,
        confidence_tier=assessment.confidence_tier,
        confidence_method=assessment.confidence_method,
        confidence_factors=assessment.factors,
        explanation=explanation,
        limitations=limitations,
        rule_id=rule.rule_id,
        rule_version=rule.rule_version,
        source_engines=sorted({ev.source_engine.value for ev in ev_items}),
        memberships=ordered_members,
        metadata=sanitize_intelligence_metadata(
            {"anchor_key": anchor_key, **(metadata or {})}
        ),
    )


class CorrelationRule:
    """Base contract for deterministic correlation rule evaluators."""

    definition: CorrelationRuleDefinition

    def evaluate(self, ctx: CorrelationEvaluationInput) -> List[CorrelationGroupDraft]:
        raise NotImplementedError


class ExactEntityCorrelationRule(CorrelationRule):
    """Rule A: Correlate evidence referencing the exact same verified symbol or dependency."""

    definition = CorrelationRuleDefinition(
        rule_id="CORR-RULE-A",
        rule_version="1.0.0",
        name="Exact Verified Entity Correlation",
        description=(
            "Correlates evidence items linked directly (or via exact verified line-span containment) "
            "to the same normalized Function, Class, Symbol, or Dependency entity."
        ),
        correlation_type=CorrelationType.EXACT_ENTITY,
        supported_evidence_categories=[c.value for c in EvidenceCategory],
        required_entity_types=[
            EntityType.FUNCTION.value,
            EntityType.CLASS.value,
            EntityType.SYMBOL.value,
            EntityType.DEPENDENCY.value,
        ],
        required_relationship_conditions=[
            "Both evidence records belong to the same verified snapshot.",
            "Records directly reference the same non-file entity OR fall cleanly inside the same indexed symbol span.",
        ],
        confidence_method=CorrelationConfidenceService.METHOD_NAME,
        max_confidence=0.95,
        is_contextual=False,
        explanation_template="Multiple verified records reference the exact same {entity_type} entity '{display_name}'.",
        limitations_template=(
            "Confirms both findings apply to the same concrete component identity; "
            "does not assert they share an identical root cause."
        ),
        minimum_evidence_count=2,
    )

    def evaluate(self, ctx: CorrelationEvaluationInput) -> List[CorrelationGroupDraft]:
        groups: List[CorrelationGroupDraft] = []
        eligible_types = {
            EntityType.FUNCTION,
            EntityType.CLASS,
            EntityType.SYMBOL,
            EntityType.DEPENDENCY,
        }

        # Pre-index symbols by file_path for verified span containment of line-pinned findings
        symbols_by_path: Dict[str, List[Tuple[NormalizedEntityContract, int, int]]] = defaultdict(list)
        for ent in ctx.entities_by_id.values():
            bounds = _symbol_bounds(ent)
            if bounds is not None:
                path, s_line, e_line = bounds
                symbols_by_path[path].append((ent, s_line, e_line))

        for ent_id in sorted(ctx.entities_by_id.keys()):
            ent = ctx.entities_by_id[ent_id]
            if ent.entity_type not in eligible_types:
                continue

            memberships: List[CorrelationMembershipDraft] = []
            direct_ev_ids: Set[str] = set()

            for lk in ctx.links_by_entity.get(ent.id, []):
                ev = ctx.evidence_by_id.get(lk.evidence_id)
                if ev is None:
                    continue
                direct_ev_ids.add(ev.id)
                role = (
                    CorrelationMembershipRole.SHARED_DEPENDENCY
                    if ent.entity_type == EntityType.DEPENDENCY
                    else CorrelationMembershipRole.SHARED_SYMBOL
                )
                memberships.append(
                    CorrelationMembershipDraft(
                        evidence_id=ev.id,
                        entity_id=ent.id,
                        relationship_role=role,
                        relationship_explanation=(
                            f"Evidence directly links to verified {ent.entity_type.value} '{ent.display_name}' "
                            f"via {lk.relationship_type.value}."
                        ),
                        provenance_reference=_prov_ref(ev),
                    )
                )

            # Check exact verified span containment for symbol entities when findings have line coordinates
            bounds = _symbol_bounds(ent)
            used_span = False
            if bounds is not None:
                sym_path, sym_start, sym_end = bounds
                for ev in ctx.evidence_by_id.values():
                    if ev.id in direct_ev_ids:
                        continue
                    if ev.evidence_category not in (
                        EvidenceCategory.STATIC_FINDING,
                        EvidenceCategory.CICD_AUDIT_FINDING,
                    ):
                        continue
                    loc = ev.location
                    if (
                        loc is not None
                        and loc.file_path == sym_path
                        and loc.start_line is not None
                        and sym_start <= loc.start_line <= sym_end
                    ):
                        used_span = True
                        memberships.append(
                            CorrelationMembershipDraft(
                                evidence_id=ev.id,
                                entity_id=ent.id,
                                relationship_role=CorrelationMembershipRole.CONTAINED_IN_SYMBOL,
                                relationship_explanation=(
                                    f"Finding at {sym_path}:{loc.start_line} falls strictly inside verified "
                                    f"{ent.entity_type.value} span L{sym_start}-L{sym_end}."
                                ),
                                provenance_reference=_prov_ref(ev),
                            )
                        )

            rel_strength = "verified_span_containment" if used_span else "exact_entity_or_edge"
            draft = _make_group_draft(
                ctx=ctx,
                rule=self.definition,
                anchor_key=f"entity:{ent.canonical_key}",
                title=f"Shared {ent.entity_type.value.title()}: {ent.display_name}",
                explanation=(
                    f"{len({m.evidence_id for m in memberships})} verified evidence items point directly to "
                    f"{ent.entity_type.value} '{ent.display_name}' ({ent.canonical_key})."
                ),
                limitations=self.definition.limitations_template,
                relationship_strength=rel_strength,
                memberships=memberships,
                metadata={"entity_id": ent.id, "entity_type": ent.entity_type.value},
            )
            if draft is not None:
                groups.append(draft)

        return groups


class DependencyToSourceCorrelationRule(CorrelationRule):
    """Rule B: Correlate dependency vulnerabilities to verified importing source modules & manifests."""

    definition = CorrelationRuleDefinition(
        rule_id="CORR-RULE-B",
        rule_version="1.0.0",
        name="Dependency-to-Source Verified Import Correlation",
        description=(
            "Connects dependency vulnerabilities with importing source modules via verified "
            "architecture external import edges and declared manifest inventory records."
        ),
        correlation_type=CorrelationType.DEPENDENCY_TO_SOURCE,
        supported_evidence_categories=[
            EvidenceCategory.DEPENDENCY_VULNERABILITY.value,
            EvidenceCategory.DEPENDENCY_RELATIONSHIP.value,
            EvidenceCategory.STATIC_FINDING.value,
            EvidenceCategory.ARCHITECTURE_COUPLING_METRIC.value,
        ],
        required_entity_types=[EntityType.DEPENDENCY.value, EntityType.MODULE.value, EntityType.FILE.value],
        required_relationship_conditions=[
            "External import edge exists in verified ArchitectureRun OR verified manifest relationship binds advisory to declared dependency.",
        ],
        confidence_method=CorrelationConfidenceService.METHOD_NAME,
        max_confidence=0.92,
        is_contextual=False,
        explanation_template="Vulnerable dependency '{package}' is verified in manifest/import edges.",
        limitations_template=(
            "Establishes import/manifest exposure between source modules and a vulnerable package; "
            "reachability of the specific vulnerable symbol/API inside that package is not proven statically."
        ),
        minimum_evidence_count=2,
    )

    def evaluate(self, ctx: CorrelationEvaluationInput) -> List[CorrelationGroupDraft]:
        groups: List[CorrelationGroupDraft] = []

        # Map normalized package root -> importing normalized module paths from ArchitectureRun external_edges
        importers_by_pkg: Dict[str, List[Tuple[str, int, str]]] = defaultdict(list)
        for edge in ctx.external_edges:
            if not isinstance(edge, dict):
                continue
            src = normalize_repo_relative_path(edge.get("source_path"))
            pkg_root = _extract_pkg_root(edge.get("specifier"), edge.get("target_path"))
            if src and pkg_root:
                line_no = int(edge.get("line_number") or 1)
                spec = str(edge.get("specifier") or edge.get("target_path") or pkg_root)
                importers_by_pkg[pkg_root].append((src, line_no, spec))

        # Index verified module/file entities and evidence attached to module paths
        entities_by_path: Dict[str, NormalizedEntityContract] = {}
        for ent in ctx.entities_by_id.values():
            if ent.normalized_path and ent.entity_type == EntityType.MODULE:
                entities_by_path[ent.normalized_path] = ent
        for ent in ctx.entities_by_id.values():
            if ent.normalized_path and ent.entity_type == EntityType.FILE and ent.normalized_path not in entities_by_path:
                entities_by_path[ent.normalized_path] = ent

        # Index evidence by normalized location path (only verified findings/metrics)
        ev_by_path: Dict[str, List[NormalizedEvidenceContract]] = defaultdict(list)
        for ev in ctx.evidence_by_id.values():
            if ev.evidence_category in (
                EvidenceCategory.STATIC_FINDING,
                EvidenceCategory.ARCHITECTURE_COUPLING_METRIC,
                EvidenceCategory.ARCHITECTURE_VIOLATION,
            ) and ev.location and ev.location.file_path:
                ev_by_path[ev.location.file_path].append(ev)

        # Group dependency vulnerabilities per Dependency entity
        vulns_by_dep: Dict[str, List[NormalizedEvidenceContract]] = defaultdict(list)
        rels_by_dep: Dict[str, List[NormalizedEvidenceContract]] = defaultdict(list)
        for ev in ctx.evidence_by_id.values():
            for lk in ctx.links_by_evidence.get(ev.id, []):
                ent = ctx.entities_by_id.get(lk.entity_id)
                if ent is None or ent.entity_type != EntityType.DEPENDENCY:
                    continue
                if ev.evidence_category == EvidenceCategory.DEPENDENCY_VULNERABILITY:
                    vulns_by_dep[ent.id].append(ev)
                elif ev.evidence_category == EvidenceCategory.DEPENDENCY_RELATIONSHIP:
                    rels_by_dep[ent.id].append(ev)

        for dep_id in sorted(vulns_by_dep.keys()):
            dep_ent = ctx.entities_by_id[dep_id]
            eco = str(dep_ent.metadata.get("ecosystem") or "")
            raw_pkg = str(dep_ent.metadata.get("package_name") or dep_ent.display_name)
            norm_pkg = normalize_package_name(raw_pkg, eco)
            alt_pkg = raw_pkg.strip().lower().replace("-", "_")

            matched_importers: List[Tuple[str, int, str]] = []
            for candidate_key in {norm_pkg, alt_pkg, raw_pkg.strip().lower()}:
                if candidate_key in importers_by_pkg:
                    matched_importers.extend(importers_by_pkg[candidate_key])

            memberships: List[CorrelationMembershipDraft] = []
            vuln_evs = vulns_by_dep[dep_id]
            for vev in vuln_evs:
                memberships.append(
                    CorrelationMembershipDraft(
                        evidence_id=vev.id,
                        entity_id=dep_ent.id,
                        relationship_role=CorrelationMembershipRole.IMPORTED_DEPENDENCY,
                        relationship_explanation=(
                            f"Security advisory {vev.metadata.get('advisory_id', vev.source_record_id)} "
                            f"targets verified dependency '{dep_ent.display_name}'."
                        ),
                        provenance_reference=_prov_ref(vev),
                    )
                )

            # Link importing modules verified by ArchitectureRun external_edges
            importing_paths: Set[str] = set()
            for mod_path, line_no, spec in matched_importers:
                mod_ent = entities_by_path.get(mod_path)
                if mod_ent is None:
                    continue
                mod_evs = ev_by_path.get(mod_path, [])
                if not mod_evs:
                    continue
                importing_paths.add(mod_path)
                for mev in mod_evs:
                    memberships.append(
                        CorrelationMembershipDraft(
                            evidence_id=mev.id,
                            entity_id=mod_ent.id,
                            relationship_role=CorrelationMembershipRole.IMPORTING_MODULE,
                            relationship_explanation=(
                                f"Source module '{mod_path}' imports external package '{spec}' at line {line_no} "
                                f"matching dependency '{dep_ent.display_name}'."
                            ),
                            provenance_reference=_prov_ref(mev),
                        )
                    )

            # Link declared manifest dependency evidence sharing the exact same manifest_path & dependency_id
            for rel_ev in rels_by_dep.get(dep_id, []):
                rel_manifest = rel_ev.location.file_path if rel_ev.location else None
                vuln_manifests = {
                    vev.location.file_path
                    for vev in vuln_evs
                    if vev.location and vev.location.file_path
                }
                if rel_manifest and rel_manifest in vuln_manifests:
                    memberships.append(
                        CorrelationMembershipDraft(
                            evidence_id=rel_ev.id,
                            entity_id=dep_ent.id,
                            relationship_role=CorrelationMembershipRole.DECLARED_IN_MANIFEST,
                            relationship_explanation=(
                                f"Dependency '{dep_ent.display_name}' is declared in manifest '{rel_manifest}' "
                                f"matching the vulnerable advisory."
                            ),
                            provenance_reference=_prov_ref(rel_ev),
                        )
                    )

            # Require either verified importing modules OR explicit shared manifest declaration
            if not importing_paths and not any(
                m.relationship_role == CorrelationMembershipRole.DECLARED_IN_MANIFEST for m in memberships
            ):
                continue

            draft = _make_group_draft(
                ctx=ctx,
                rule=self.definition,
                anchor_key=f"dep-source:{dep_ent.canonical_key}",
                title=f"Dependency Exposure: {dep_ent.display_name}",
                explanation=(
                    f"Verified dependency vulnerability for '{dep_ent.display_name}' correlates with "
                    + (
                        f"{len(importing_paths)} importing source module(s) ({', '.join(sorted(importing_paths)[:4])})"
                        if importing_paths
                        else "its declared manifest inventory"
                    )
                    + "."
                ),
                limitations=self.definition.limitations_template,
                relationship_strength="verified_import_edge" if importing_paths else "exact_entity_or_edge",
                memberships=memberships,
                metadata={
                    "dependency_entity_id": dep_ent.id,
                    "importing_modules": sorted(importing_paths),
                },
            )
            if draft is not None:
                groups.append(draft)

        return groups


class ArchitectureToCodeCorrelationRule(CorrelationRule):
    """Rule C: Correlate architectural cycles and policy violations to code/symbol evidence."""

    definition = CorrelationRuleDefinition(
        rule_id="CORR-RULE-C",
        rule_version="1.0.0",
        name="Architecture-to-Code Verified Structural Correlation",
        description=(
            "Connects architecture violations and dependency cycles to verified module findings "
            "and indexed code symbols, distinguishing module context from exact line-matched symbols."
        ),
        correlation_type=CorrelationType.ARCHITECTURE_TO_CODE,
        supported_evidence_categories=[
            EvidenceCategory.ARCHITECTURE_VIOLATION.value,
            EvidenceCategory.ARCHITECTURE_CYCLE.value,
            EvidenceCategory.STATIC_FINDING.value,
            EvidenceCategory.SYMBOL_EVIDENCE.value,
            EvidenceCategory.ARCHITECTURE_COUPLING_METRIC.value,
        ],
        required_entity_types=[
            EntityType.MODULE.value,
            EntityType.FUNCTION.value,
            EntityType.CLASS.value,
            EntityType.SYMBOL.value,
        ],
        required_relationship_conditions=[
            "Architecture violation references source/target modules OR cycle contains member modules with verified code evidence.",
        ],
        confidence_method=CorrelationConfidenceService.METHOD_NAME,
        max_confidence=0.90,
        is_contextual=False,
        explanation_template="Architecture evidence on module(s) connects to verified code evidence within those modules.",
        limitations_template=(
            "Separates exact violation-line symbol matches from module-level contextual findings; "
            "co-location in a violated or cyclic module does not imply identical root cause."
        ),
        minimum_evidence_count=2,
    )

    def evaluate(self, ctx: CorrelationEvaluationInput) -> List[CorrelationGroupDraft]:
        groups: List[CorrelationGroupDraft] = []

        # Map normalized path -> MODULE entity
        mod_by_path: Dict[str, NormalizedEntityContract] = {
            e.normalized_path: e
            for e in ctx.entities_by_id.values()
            if e.entity_type == EntityType.MODULE and e.normalized_path
        }

        # Index code evidence (static findings & indexed symbols) by normalized path
        code_evs_by_path: Dict[str, List[NormalizedEvidenceContract]] = defaultdict(list)
        for ev in ctx.evidence_by_id.values():
            if ev.evidence_category in (
                EvidenceCategory.STATIC_FINDING,
                EvidenceCategory.SYMBOL_EVIDENCE,
            ) and ev.location and ev.location.file_path:
                code_evs_by_path[ev.location.file_path].append(ev)

        # 1. Architecture Violations -> source_module / target_module + line-matched symbols / module findings
        for ev in sorted(ctx.evidence_by_id.values(), key=lambda x: x.id):
            if ev.evidence_category != EvidenceCategory.ARCHITECTURE_VIOLATION:
                continue

            viol_line = ev.location.start_line if ev.location else None
            memberships: List[CorrelationMembershipDraft] = []
            involved_paths: List[str] = []
            has_symbol_match = False

            for lk in ctx.links_by_evidence.get(ev.id, []):
                mod_ent = ctx.entities_by_id.get(lk.entity_id)
                if mod_ent is None or not mod_ent.normalized_path:
                    continue
                involved_paths.append(mod_ent.normalized_path)
                m_role = (
                    CorrelationMembershipRole.VIOLATION_SOURCE_MODULE
                    if lk.relationship_type == EntityReferenceRole.SOURCE_MODULE
                    else CorrelationMembershipRole.VIOLATION_TARGET_MODULE
                )
                memberships.append(
                    CorrelationMembershipDraft(
                        evidence_id=ev.id,
                        entity_id=mod_ent.id,
                        relationship_role=m_role,
                        relationship_explanation=(
                            f"Architecture violation '{ev.title}' references {lk.relationship_type.value} "
                            f"'{mod_ent.normalized_path}'."
                        ),
                        provenance_reference=_prov_ref(ev),
                    )
                )

                # Attach verified code evidence inside source/target module
                for cev in code_evs_by_path.get(mod_ent.normalized_path, []):
                    c_links = ctx.links_by_evidence.get(cev.id, [])
                    sym_ent = next(
                        (
                            ctx.entities_by_id[cl.entity_id]
                            for cl in c_links
                            if cl.entity_id in ctx.entities_by_id
                            and ctx.entities_by_id[cl.entity_id].entity_type
                            in (EntityType.FUNCTION, EntityType.CLASS, EntityType.SYMBOL)
                        ),
                        None,
                    )
                    if (
                        sym_ent is not None
                        and viol_line is not None
                        and cev.location is not None
                        and cev.location.start_line is not None
                        and cev.location.end_line is not None
                        and cev.location.start_line <= viol_line <= cev.location.end_line
                    ):
                        has_symbol_match = True
                        memberships.append(
                            CorrelationMembershipDraft(
                                evidence_id=cev.id,
                                entity_id=sym_ent.id,
                                relationship_role=CorrelationMembershipRole.LINE_MATCHED_SYMBOL,
                                relationship_explanation=(
                                    f"Symbol '{sym_ent.display_name}' spans violation line {viol_line} "
                                    f"in '{mod_ent.normalized_path}'."
                                ),
                                provenance_reference=_prov_ref(cev),
                            )
                        )
                    elif cev.evidence_category == EvidenceCategory.STATIC_FINDING:
                        memberships.append(
                            CorrelationMembershipDraft(
                                evidence_id=cev.id,
                                entity_id=mod_ent.id,
                                relationship_role=CorrelationMembershipRole.MODULE_LEVEL_CONTEXT,
                                relationship_explanation=(
                                    f"Static finding at line {cev.location.start_line if cev.location else '?'} "
                                    f"belongs to module '{mod_ent.normalized_path}' involved in boundary violation."
                                ),
                                provenance_reference=_prov_ref(cev),
                            )
                        )

            draft = _make_group_draft(
                ctx=ctx,
                rule=self.definition,
                anchor_key=f"arch-viol:{ev.evidence_key[:24]}",
                title=f"Architecture & Code Link: {ev.title}",
                explanation=(
                    f"Architecture violation on {', '.join(sorted(set(involved_paths)))} connects to "
                    + (
                        "exact line-matched symbol evidence and module findings."
                        if has_symbol_match
                        else "module-scoped code evidence."
                    )
                ),
                limitations=self.definition.limitations_template,
                relationship_strength=(
                    "verified_span_containment"
                    if has_symbol_match
                    else "verified_graph_cycle_or_violation"
                ),
                memberships=memberships,
                metadata={"violation_evidence_id": ev.id, "has_symbol_match": has_symbol_match},
            )
            if draft is not None:
                groups.append(draft)

        # 2. Architecture Cycles -> participating CYCLE_MEMBER modules & findings inside cyclic modules
        for ev in sorted(ctx.evidence_by_id.values(), key=lambda x: x.id):
            if ev.evidence_category != EvidenceCategory.ARCHITECTURE_CYCLE:
                continue

            memberships = []
            cycle_paths: List[str] = []
            for lk in ctx.links_by_evidence.get(ev.id, []):
                if lk.relationship_type != EntityReferenceRole.CYCLE_MEMBER:
                    continue
                mod_ent = ctx.entities_by_id.get(lk.entity_id)
                if mod_ent is None or not mod_ent.normalized_path:
                    continue
                cycle_paths.append(mod_ent.normalized_path)
                memberships.append(
                    CorrelationMembershipDraft(
                        evidence_id=ev.id,
                        entity_id=mod_ent.id,
                        relationship_role=CorrelationMembershipRole.CYCLE_PARTICIPANT,
                        relationship_explanation=(
                            f"Module '{mod_ent.normalized_path}' participates in verified cycle '{ev.title}'."
                        ),
                        provenance_reference=_prov_ref(ev),
                    )
                )
                for cev in code_evs_by_path.get(mod_ent.normalized_path, []):
                    if cev.evidence_category == EvidenceCategory.STATIC_FINDING:
                        memberships.append(
                            CorrelationMembershipDraft(
                                evidence_id=cev.id,
                                entity_id=mod_ent.id,
                                relationship_role=CorrelationMembershipRole.MODULE_LEVEL_CONTEXT,
                                relationship_explanation=(
                                    f"Static finding resides in cyclic module '{mod_ent.normalized_path}'."
                                ),
                                provenance_reference=_prov_ref(cev),
                            )
                        )

            # Also include module coupling metrics for cycle participants when available
            for c_path in cycle_paths:
                mod_ent = mod_by_path.get(c_path)
                if mod_ent is None:
                    continue
                for m_lk in ctx.links_by_entity.get(mod_ent.id, []):
                    mev = ctx.evidence_by_id.get(m_lk.evidence_id)
                    if mev and mev.evidence_category == EvidenceCategory.ARCHITECTURE_COUPLING_METRIC:
                        memberships.append(
                            CorrelationMembershipDraft(
                                evidence_id=mev.id,
                                entity_id=mod_ent.id,
                                relationship_role=CorrelationMembershipRole.CYCLE_PARTICIPANT,
                                relationship_explanation=(
                                    f"Coupling metric characterizes cycle participant module '{c_path}'."
                                ),
                                provenance_reference=_prov_ref(mev),
                            )
                        )

            draft = _make_group_draft(
                ctx=ctx,
                rule=self.definition,
                anchor_key=f"arch-cycle:{ev.evidence_key[:24]}",
                title=f"Cycle Correlation: {ev.title}",
                explanation=(
                    f"Architectural cycle across {', '.join(sorted(set(cycle_paths)))} connects cycle "
                    f"coupling/module metrics and code findings."
                ),
                limitations=self.definition.limitations_template,
                relationship_strength="verified_graph_cycle_or_violation",
                memberships=memberships,
                metadata={"cycle_evidence_id": ev.id, "cycle_modules": sorted(set(cycle_paths))},
            )
            if draft is not None:
                groups.append(draft)

        return groups


class CrossEngineEvidenceCorrelationRule(CorrelationRule):
    """Rule D: Correlate outputs from >= 2 distinct engines across verified modules, graph edges, or run provenance."""

    definition = CorrelationRuleDefinition(
        rule_id="CORR-RULE-D",
        rule_version="1.0.0",
        name="Multi-Engine Verified Cross-Relationship Correlation",
        description=(
            "Correlates findings from multiple distinct analysis engines when linked by verified "
            "internal architecture edges, shared module coupling/evidence, or health-assessment run provenance."
        ),
        correlation_type=CorrelationType.CROSS_ENGINE,
        supported_evidence_categories=[c.value for c in EvidenceCategory],
        required_entity_types=[
            EntityType.MODULE.value,
            EntityType.DEPENDENCY.value,
            EntityType.REPOSITORY_SNAPSHOT.value,
        ],
        required_relationship_conditions=[
            "At least two distinct SourceEngines participate.",
            "Relationship is grounded in verified internal graph edges, shared non-file entity, or explicit Health contributing_runs IDs.",
        ],
        confidence_method=CorrelationConfidenceService.METHOD_NAME,
        max_confidence=0.90,
        is_contextual=False,
        explanation_template="Distinct analysis engines ({engines}) produced verified connected evidence.",
        limitations_template=(
            "Shows verified structural or provenance-run linkage across engines; "
            "requires engineering review to determine causal priority."
        ),
        minimum_evidence_count=2,
    )

    def evaluate(self, ctx: CorrelationEvaluationInput) -> List[CorrelationGroupDraft]:
        groups: List[CorrelationGroupDraft] = []

        # 1. Verified internal module edges (source_path -> target_path) where DISTINCT engines have findings
        actionable_cats = {
            EvidenceCategory.STATIC_FINDING,
            EvidenceCategory.ARCHITECTURE_VIOLATION,
            EvidenceCategory.CICD_AUDIT_FINDING,
            EvidenceCategory.DEPENDENCY_VULNERABILITY,
        }
        mod_by_path: Dict[str, NormalizedEntityContract] = {
            e.normalized_path: e
            for e in ctx.entities_by_id.values()
            if e.entity_type == EntityType.MODULE and e.normalized_path
        }
        actionable_by_path: Dict[str, List[NormalizedEvidenceContract]] = defaultdict(list)
        for ev in ctx.evidence_by_id.values():
            if ev.evidence_category in actionable_cats and ev.location and ev.location.file_path:
                actionable_by_path[ev.location.file_path].append(ev)

        seen_edge_pairs: Set[Tuple[str, str]] = set()
        for edge in ctx.internal_edges:
            if not isinstance(edge, dict):
                continue
            src = normalize_repo_relative_path(edge.get("source_path"))
            tgt = normalize_repo_relative_path(edge.get("target_path"))
            if not src or not tgt or src == tgt:
                continue
            pair_key = (src, tgt)
            if pair_key in seen_edge_pairs:
                continue
            seen_edge_pairs.add(pair_key)

            src_mod = mod_by_path.get(src)
            tgt_mod = mod_by_path.get(tgt)
            if src_mod is None or tgt_mod is None:
                continue

            src_evs = actionable_by_path.get(src, [])
            tgt_evs = actionable_by_path.get(tgt, [])
            if not src_evs or not tgt_evs:
                continue

            combined_engines = {e.source_engine for e in src_evs + tgt_evs}
            if len(combined_engines) < 2:
                continue

            memberships: List[CorrelationMembershipDraft] = []
            for sev in src_evs:
                memberships.append(
                    CorrelationMembershipDraft(
                        evidence_id=sev.id,
                        entity_id=src_mod.id,
                        relationship_role=CorrelationMembershipRole.INTERNAL_EDGE_LINKED,
                        relationship_explanation=f"Evidence in '{src}', which directly imports '{tgt}'.",
                        provenance_reference=_prov_ref(sev),
                    )
                )
            for tev in tgt_evs:
                memberships.append(
                    CorrelationMembershipDraft(
                        evidence_id=tev.id,
                        entity_id=tgt_mod.id,
                        relationship_role=CorrelationMembershipRole.INTERNAL_EDGE_LINKED,
                        relationship_explanation=f"Evidence in imported module '{tgt}' referenced by '{src}'.",
                        provenance_reference=_prov_ref(tev),
                    )
                )

            draft = _make_group_draft(
                ctx=ctx,
                rule=self.definition,
                anchor_key=f"cross-edge:{src}->{tgt}",
                title=f"Cross-Engine Import Edge: {src} -> {tgt}",
                explanation=(
                    f"Findings across {len(combined_engines)} distinct engines ({', '.join(sorted(e.value for e in combined_engines))}) "
                    f"are connected by verified internal import edge '{src} -> {tgt}'."
                ),
                limitations=self.definition.limitations_template,
                relationship_strength="exact_entity_or_edge",
                memberships=memberships,
                metadata={"source_path": src, "target_path": tgt},
            )
            if draft is not None:
                groups.append(draft)

        # 2. CodebaseHealthAssessment contributing_runs exact source_run_id linkage across engines
        evs_by_source_run: Dict[str, List[NormalizedEvidenceContract]] = defaultdict(list)
        for ev in ctx.evidence_by_id.values():
            if ev.provenance.source_run_id and ev.evidence_category in actionable_cats:
                evs_by_source_run[ev.provenance.source_run_id].append(ev)

        snap_entity = next(
            (e for e in ctx.entities_by_id.values() if e.entity_type == EntityType.REPOSITORY_SNAPSHOT),
            None,
        )
        if snap_entity is not None:
            for hev in sorted(ctx.evidence_by_id.values(), key=lambda x: x.id):
                if hev.evidence_category != EvidenceCategory.HEALTH_OBSERVATION:
                    continue
                if hev.source_record_type != "HealthDimension":
                    continue
                contrib = (hev.metadata or {}).get("contributing_runs") or {}
                dim_key = str((hev.metadata or {}).get("dimension_key") or "")
                target_run_id = None
                if dim_key == "security_posture" or dim_key == "code_quality":
                    target_run_id = contrib.get("analysis_run_id")
                elif dim_key == "dependency_risk":
                    target_run_id = contrib.get("dependency_run_id")
                elif dim_key == "architectural_health":
                    target_run_id = contrib.get("architecture_run_id")

                if not target_run_id or target_run_id not in evs_by_source_run:
                    continue

                linked_findings = evs_by_source_run[target_run_id][:25]
                memberships = [
                    CorrelationMembershipDraft(
                        evidence_id=hev.id,
                        entity_id=snap_entity.id,
                        relationship_role=CorrelationMembershipRole.CONTRIBUTING_RUN_EVIDENCE,
                        relationship_explanation=(
                            f"Health dimension '{dim_key}' explicitly records input run ID '{target_run_id}'."
                        ),
                        provenance_reference=_prov_ref(hev),
                    )
                ]
                for lfv in linked_findings:
                    l_links = ctx.links_by_evidence.get(lfv.id, [])
                    ent_id = l_links[0].entity_id if l_links else snap_entity.id
                    memberships.append(
                        CorrelationMembershipDraft(
                            evidence_id=lfv.id,
                            entity_id=ent_id,
                            relationship_role=CorrelationMembershipRole.CONTRIBUTING_RUN_EVIDENCE,
                            relationship_explanation=(
                                f"Finding originates from contributing run '{target_run_id}' evaluated by '{dim_key}'."
                            ),
                            provenance_reference=_prov_ref(lfv),
                        )
                    )

                draft = _make_group_draft(
                    ctx=ctx,
                    rule=self.definition,
                    anchor_key=f"health-contrib:{dim_key}:{target_run_id}",
                    title=f"Health Provenance Correlation: {dim_key}",
                    explanation=(
                        f"Codebase Health '{dim_key}' directly ingested {len(linked_findings)} verified "
                        f"finding(s) from run '{target_run_id}'."
                    ),
                    limitations=self.definition.limitations_template,
                    relationship_strength="verified_contributing_run",
                    memberships=memberships,
                    metadata={"dimension_key": dim_key, "contributing_run_id": target_run_id},
                )
                if draft is not None:
                    groups.append(draft)

        return groups


class ContextualFileAssociationRule(CorrelationRule):
    """Rule E: Weak contextual co-location for findings in the same File without stronger proof."""

    definition = CorrelationRuleDefinition(
        rule_id="CORR-RULE-E",
        rule_version="1.0.0",
        name="Contextual File Co-Location Association",
        description=(
            "Groups multiple actionable findings referencing the same normalized File entity when "
            "no stronger symbol, import-edge, or architectural relationship connects them."
        ),
        correlation_type=CorrelationType.CONTEXTUAL_FILE_ASSOCIATION,
        supported_evidence_categories=[
            EvidenceCategory.STATIC_FINDING.value,
            EvidenceCategory.DEPENDENCY_VULNERABILITY.value,
            EvidenceCategory.CICD_AUDIT_FINDING.value,
        ],
        required_entity_types=[EntityType.FILE.value],
        required_relationship_conditions=[
            "Multiple findings reference the exact same normalized snapshot file path.",
        ],
        confidence_method=CorrelationConfidenceService.METHOD_NAME,
        max_confidence=0.45,
        is_contextual=True,
        explanation_template="Contextual association only: findings co-occur in file '{display_name}'.",
        limitations_template=(
            "Weak contextual co-location only: sharing a file path does not prove these findings share "
            "a root cause or symbol interaction."
        ),
        minimum_evidence_count=2,
    )

    def evaluate(self, ctx: CorrelationEvaluationInput) -> List[CorrelationGroupDraft]:
        groups: List[CorrelationGroupDraft] = []
        eligible_cats = {
            EvidenceCategory.STATIC_FINDING,
            EvidenceCategory.DEPENDENCY_VULNERABILITY,
            EvidenceCategory.CICD_AUDIT_FINDING,
        }

        for ent_id in sorted(ctx.entities_by_id.keys()):
            ent = ctx.entities_by_id[ent_id]
            if ent.entity_type != EntityType.FILE:
                continue

            memberships: List[CorrelationMembershipDraft] = []
            for lk in ctx.links_by_entity.get(ent.id, []):
                ev = ctx.evidence_by_id.get(lk.evidence_id)
                if ev is None or ev.evidence_category not in eligible_cats:
                    continue
                memberships.append(
                    CorrelationMembershipDraft(
                        evidence_id=ev.id,
                        entity_id=ent.id,
                        relationship_role=CorrelationMembershipRole.SAME_FILE_CONTEXTUAL,
                        relationship_explanation=(
                            f"Contextual co-location: finding references normalized file '{ent.display_name}'."
                        ),
                        provenance_reference=_prov_ref(ev),
                    )
                )

            draft = _make_group_draft(
                ctx=ctx,
                rule=self.definition,
                anchor_key=f"ctx-file:{ent.canonical_key}",
                title=f"Contextual Co-Location: {ent.display_name}",
                explanation=(
                    f"Contextual association only: {len({m.evidence_id for m in memberships})} findings "
                    f"reference the same file '{ent.display_name}' within snapshot '{ctx.snapshot_id[:8]}'."
                ),
                limitations=self.definition.limitations_template,
                relationship_strength="contextual_colocation",
                memberships=memberships,
                metadata={"file_entity_id": ent.id, "file_path": ent.normalized_path},
            )
            if draft is not None:
                groups.append(draft)

        return groups


class CorrelationRuleRegistry:
    """Central registry managing deterministic Phase 5.2 correlation rules."""

    def __init__(self, rules: Optional[Iterable[CorrelationRule]] = None) -> None:
        self._rules: Dict[str, CorrelationRule] = {}
        for rule in rules or ():
            self.register(rule)

    def register(self, rule: CorrelationRule) -> None:
        self._rules[rule.definition.rule_id] = rule

    def get(self, rule_id: str) -> Optional[CorrelationRule]:
        return self._rules.get(rule_id)

    def list_definitions(self) -> List[CorrelationRuleDefinition]:
        return [self._rules[k].definition for k in sorted(self._rules.keys())]

    def evaluate_all(
        self,
        ctx: CorrelationEvaluationInput,
        *,
        rule_ids: Optional[Sequence[str]] = None,
    ) -> Tuple[List[str], List[CorrelationGroupDraft]]:
        selected_ids = sorted(rule_ids) if rule_ids else sorted(self._rules.keys())
        groups: List[CorrelationGroupDraft] = []
        evaluated: List[str] = []
        for rid in selected_ids:
            rule = self._rules.get(rid)
            if rule is None:
                continue
            evaluated.append(rid)
            groups.extend(rule.evaluate(ctx))
        return evaluated, groups


DEFAULT_CORRELATION_RULE_REGISTRY = CorrelationRuleRegistry(
    rules=[
        ExactEntityCorrelationRule(),
        DependencyToSourceCorrelationRule(),
        ArchitectureToCodeCorrelationRule(),
        CrossEngineEvidenceCorrelationRule(),
        ContextualFileAssociationRule(),
    ]
)
