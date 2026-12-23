"""Bounded, cycle-safe Impact Propagation Service for Phase 5.4."""

from collections import defaultdict, deque
import hashlib
from typing import Dict, List, Optional, Set, Tuple

from backend.app.services.intelligence.contracts import (
    EntityType,
    EvidenceEntityLinkContract,
    NormalizedEntityContract,
    NormalizedEvidenceContract,
    ProvenanceLinkStatus,
)
from backend.app.services.intelligence.impact_contracts import (
    BlastRadiusSummaryContract,
    IMPACT_METHODOLOGY_VERSION,
    ImpactAnalysisDraft,
    ImpactClassification,
    ImpactNodeDraft,
    ImpactPathDraft,
    ImpactPathStep,
    ImpactRelationshipClass,
    ImpactStatus,
)
from backend.app.services.intelligence.impact_identity import (
    build_impact_key,
    build_impact_node_key,
)
from backend.app.services.intelligence.rca_contracts import (
    RootCauseCandidateType,
    RootCauseEvidenceRole,
)

DEFAULT_MAX_IMPACT_DEPTH = 3
DEFAULT_MAX_IMPACT_NODES = 100
DEFAULT_MAX_IMPACT_PATHS = 80

_CLASS_PRIORITY = {
    ImpactClassification.DIRECT: 4,
    ImpactClassification.INDIRECT: 3,
    ImpactClassification.CONTEXTUAL: 2,
    ImpactClassification.UNKNOWN: 1,
}

_REL_STRICTNESS = {
    ImpactRelationshipClass.VERIFIED_RELATIONSHIP: 4,
    ImpactRelationshipClass.EVIDENCE_SUPPORTED: 3,
    ImpactRelationshipClass.INFERRED_IMPACT: 2,
    ImpactRelationshipClass.UNKNOWN_RELATIONSHIP: 1,
}

_REL_RELIABILITY = {
    ImpactRelationshipClass.VERIFIED_RELATIONSHIP: 0.92,
    ImpactRelationshipClass.EVIDENCE_SUPPORTED: 0.72,
    ImpactRelationshipClass.INFERRED_IMPACT: 0.45,
    ImpactRelationshipClass.UNKNOWN_RELATIONSHIP: 0.15,
}


def _weaker_relationship(
    a: ImpactRelationshipClass,
    b: ImpactRelationshipClass,
) -> ImpactRelationshipClass:
    return a if _REL_STRICTNESS[a] <= _REL_STRICTNESS[b] else b


class ImpactPropagationEdge:
    """Internal immutable directed propagation edge carrying classification & evidence."""

    __slots__ = (
        "source_entity_id",
        "target_entity_id",
        "relationship_type",
        "relationship_class",
        "explanation",
        "evidence_ids",
        "transitive",
    )

    def __init__(
        self,
        *,
        source_entity_id: str,
        target_entity_id: str,
        relationship_type: str,
        relationship_class: ImpactRelationshipClass,
        explanation: str,
        evidence_ids: Optional[List[str]] = None,
        transitive: bool = True,
    ) -> None:
        self.source_entity_id = source_entity_id
        self.target_entity_id = target_entity_id
        self.relationship_type = relationship_type
        self.relationship_class = relationship_class
        self.explanation = explanation
        self.evidence_ids = sorted(set(evidence_ids or []))
        self.transitive = transitive


class ImpactPropagationService:
    """Evaluates bounded, evidence-backed impact paths without unbounded graph walks."""

    @classmethod
    def build_snapshot_adjacency(
        cls,
        *,
        entities_by_id: Dict[str, NormalizedEntityContract],
        evidence_by_id: Dict[str, NormalizedEvidenceContract],
        links_by_evidence: Dict[str, List[EvidenceEntityLinkContract]],
        internal_edges: List[Dict[str, object]],
        external_edges: List[Dict[str, object]],
        cycles: List[Dict[str, object]],
        normalizer_path_fn,
    ) -> Dict[str, List[ImpactPropagationEdge]]:
        """Construct deterministic directed propagation edges strictly from verified snapshot facts."""
        adj: Dict[str, List[ImpactPropagationEdge]] = defaultdict(list)
        seen_edge_keys: Set[Tuple[str, str, str, str]] = set()

        def _add_edge(edge: ImpactPropagationEdge) -> None:
            if (
                edge.source_entity_id not in entities_by_id
                or edge.target_entity_id not in entities_by_id
                or edge.source_entity_id == edge.target_entity_id
            ):
                return
            ek = (
                edge.source_entity_id,
                edge.target_entity_id,
                edge.relationship_type,
                edge.relationship_class.value,
            )
            if ek in seen_edge_keys:
                return
            seen_edge_keys.add(ek)
            adj[edge.source_entity_id].append(edge)

        module_by_path: Dict[str, NormalizedEntityContract] = {}
        file_by_path: Dict[str, NormalizedEntityContract] = {}
        dep_by_name: Dict[str, List[NormalizedEntityContract]] = defaultdict(list)

        for ent in entities_by_id.values():
            if ent.entity_type == EntityType.MODULE and ent.normalized_path:
                module_by_path[ent.normalized_path] = ent
            elif ent.entity_type == EntityType.FILE and ent.normalized_path:
                file_by_path[ent.normalized_path] = ent
            elif ent.entity_type == EntityType.DEPENDENCY:
                pkg_name = str((ent.metadata or {}).get("package_name") or "").lower().strip()
                if pkg_name:
                    dep_by_name[pkg_name].append(ent)
                if ent.display_name:
                    dep_by_name[ent.display_name.lower().strip()].append(ent)

        # 1. Verified reverse import propagation: if A imports B, defect/risk in B can propagate -> A
        for raw in internal_edges:
            if not isinstance(raw, dict):
                continue
            src = normalizer_path_fn(raw.get("source_path"))
            tgt = normalizer_path_fn(raw.get("target_path"))
            if src in module_by_path and tgt in module_by_path:
                _add_edge(
                    ImpactPropagationEdge(
                        source_entity_id=module_by_path[tgt].id,
                        target_entity_id=module_by_path[src].id,
                        relationship_type="imported_by_module",
                        relationship_class=ImpactRelationshipClass.VERIFIED_RELATIONSHIP,
                        explanation=f"Verified AST import: '{src}' imports '{tgt}'.",
                        transitive=True,
                    )
                )

        # 2. Verified external dependency consumption: if module M imports package P, P -> M
        for raw in external_edges:
            if not isinstance(raw, dict):
                continue
            src = normalizer_path_fn(raw.get("source_path"))
            tgt_raw = str(raw.get("target_path") or raw.get("specifier") or "").lower().strip()
            pkg_base = tgt_raw.split(".")[0].split("/")[0]
            mod_ent = module_by_path.get(src)
            if mod_ent is None or not pkg_base:
                continue
            for dep_ent in dep_by_name.get(pkg_base, []) + dep_by_name.get(tgt_raw, []):
                _add_edge(
                    ImpactPropagationEdge(
                        source_entity_id=dep_ent.id,
                        target_entity_id=mod_ent.id,
                        relationship_type="dependency_imported_by",
                        relationship_class=ImpactRelationshipClass.VERIFIED_RELATIONSHIP,
                        explanation=f"Verified external import: module '{src}' imports dependency '{dep_ent.display_name}'.",
                        transitive=True,
                    )
                )

        # 3. Verified architectural cycles: bidirectional propagation among verified cycle members
        for cyc in cycles:
            if not isinstance(cyc, dict):
                continue
            mods = [
                normalizer_path_fn(m)
                for m in (cyc.get("modules") or [])
                if normalizer_path_fn(m) in module_by_path
            ]
            for i, m1 in enumerate(mods):
                for j, m2 in enumerate(mods):
                    if i != j:
                        _add_edge(
                            ImpactPropagationEdge(
                                source_entity_id=module_by_path[m1].id,
                                target_entity_id=module_by_path[m2].id,
                                relationship_type="architectural_cycle_peer",
                                relationship_class=ImpactRelationshipClass.VERIFIED_RELATIONSHIP,
                                explanation=f"Verified architectural cycle connects '{m1}' and '{m2}'.",
                                transitive=True,
                            )
                        )

        # 4. Verified file <-> module <-> symbol structural containment
        for path, mod_ent in module_by_path.items():
            f_ent = file_by_path.get(path)
            if f_ent is not None:
                _add_edge(
                    ImpactPropagationEdge(
                        source_entity_id=mod_ent.id,
                        target_entity_id=f_ent.id,
                        relationship_type="implemented_in_file",
                        relationship_class=ImpactRelationshipClass.VERIFIED_RELATIONSHIP,
                        explanation=f"Module '{path}' is implemented in file '{f_ent.display_name}'.",
                        transitive=False,
                    )
                )
                _add_edge(
                    ImpactPropagationEdge(
                        source_entity_id=f_ent.id,
                        target_entity_id=mod_ent.id,
                        relationship_type="defines_module",
                        relationship_class=ImpactRelationshipClass.VERIFIED_RELATIONSHIP,
                        explanation=f"File '{f_ent.display_name}' defines module '{path}'.",
                        transitive=True,
                    )
                )

        for ent in entities_by_id.values():
            if ent.entity_type in (EntityType.FUNCTION, EntityType.CLASS, EntityType.SYMBOL):
                if ent.normalized_path and ent.normalized_path in module_by_path:
                    mod_ent = module_by_path[ent.normalized_path]
                    # Symbol -> enclosing module (local/evidence-backed behavioral impact, non-transitive or verified)
                    _add_edge(
                        ImpactPropagationEdge(
                            source_entity_id=ent.id,
                            target_entity_id=mod_ent.id,
                            relationship_type="symbol_defined_in_module",
                            relationship_class=ImpactRelationshipClass.VERIFIED_RELATIONSHIP,
                            explanation=f"Symbol '{ent.display_name}' is defined inside module '{mod_ent.display_name}'.",
                            transitive=True,
                        )
                    )

        # 5. Evidence-supported manifest -> dependency relationship (non-transitive bounded inference if no AST edge)
        for ev in evidence_by_id.values():
            if ev.provenance.link_status != ProvenanceLinkStatus.VERIFIED:
                continue
            ev_links = links_by_evidence.get(ev.id, [])
            deps_in_ev = [
                lk.entity_id
                for lk in ev_links
                if lk.entity_id in entities_by_id
                and entities_by_id[lk.entity_id].entity_type == EntityType.DEPENDENCY
            ]
            manifests_in_ev = [
                lk.entity_id
                for lk in ev_links
                if lk.entity_id in entities_by_id
                and entities_by_id[lk.entity_id].entity_type in (EntityType.FILE,)
                and str(lk.relationship_type.value) == "manifest_file"
            ]
            for d_id in deps_in_ev:
                for m_id in manifests_in_ev:
                    _add_edge(
                        ImpactPropagationEdge(
                            source_entity_id=d_id,
                            target_entity_id=m_id,
                            relationship_type="declared_in_manifest",
                            relationship_class=ImpactRelationshipClass.EVIDENCE_SUPPORTED,
                            explanation="Dependency vulnerability is declared in repository manifest.",
                            evidence_ids=[ev.id],
                            transitive=False,
                        )
                    )

        # Sort adjacency lists deterministically
        for k in list(adj.keys()):
            adj[k].sort(
                key=lambda e: (
                    -_REL_STRICTNESS[e.relationship_class],
                    e.target_entity_id,
                    e.relationship_type,
                )
            )
        return adj

    @classmethod
    def analyze_candidate(
        cls,
        *,
        repository_id: str,
        snapshot_id: str,
        intelligence_run_id: Optional[str],
        candidate_id: str,
        candidate_type: str,
        candidate_title: str,
        evidence_links: List[Tuple[str, Optional[str], str]],  # (evidence_id, entity_id, evidence_role)
        entities_by_id: Dict[str, NormalizedEntityContract],
        evidence_by_id: Dict[str, NormalizedEvidenceContract],
        links_by_evidence: Dict[str, List[EvidenceEntityLinkContract]],
        adjacency: Dict[str, List[ImpactPropagationEdge]],
        max_depth: int = DEFAULT_MAX_IMPACT_DEPTH,
        max_nodes: int = DEFAULT_MAX_IMPACT_NODES,
        max_paths: int = DEFAULT_MAX_IMPACT_PATHS,
    ) -> ImpactAnalysisDraft:
        """Trace bounded impact propagation paths for one non-rejected RootCauseCandidate."""
        # Collect strictly verified supporting evidence & seed entities (never from contradicting signals)
        supporting_ev_ids: List[str] = []
        seed_evidence_by_entity: Dict[str, Set[str]] = defaultdict(set)

        for ev_id, ent_id, role in evidence_links:
            if role == RootCauseEvidenceRole.CONTRADICTING.value:
                continue
            ev = evidence_by_id.get(ev_id)
            if ev is None or ev.provenance.link_status != ProvenanceLinkStatus.VERIFIED:
                continue
            supporting_ev_ids.append(ev_id)
            if ent_id and ent_id in entities_by_id:
                seed_evidence_by_entity[ent_id].add(ev_id)
            for lk in links_by_evidence.get(ev_id, []):
                if lk.entity_id in entities_by_id:
                    seed_evidence_by_entity[lk.entity_id].add(ev_id)

        supporting_ev_ids = sorted(set(supporting_ev_ids))
        is_contextual_gap = candidate_type == RootCauseCandidateType.EVIDENCE_GAP.value

        # Track best node state keyed by deterministic node_key
        best_nodes: Dict[str, ImpactNodeDraft] = {}
        collected_paths: List[ImpactPathDraft] = []
        truncated = False

        def _record_node(
            *,
            ent: NormalizedEntityContract,
            classification: ImpactClassification,
            rel_class: ImpactRelationshipClass,
            depth: int,
            explanation: str,
            ev_ids: Set[str],
            path_labels: List[str],
        ) -> bool:
            nonlocal truncated
            node_key = build_impact_node_key(
                entity_id=ent.id,
                entity_canonical_key=ent.canonical_key,
            )
            reliability = round(_REL_RELIABILITY[rel_class] * max(0.55, 1.0 - depth * 0.12), 4)
            is_verif = (
                rel_class == ImpactRelationshipClass.VERIFIED_RELATIONSHIP
                and classification in (ImpactClassification.DIRECT, ImpactClassification.INDIRECT)
            )
            existing = best_nodes.get(node_key)
            if existing is None:
                if len(best_nodes) >= max_nodes:
                    truncated = True
                    return False
                best_nodes[node_key] = ImpactNodeDraft(
                    node_key=node_key,
                    entity_id=ent.id,
                    entity_type=ent.entity_type.value,
                    entity_display_name=ent.display_name,
                    entity_canonical_key=ent.canonical_key,
                    normalized_path=ent.normalized_path,
                    impact_classification=classification,
                    relationship_classification=rel_class,
                    propagation_depth=depth,
                    is_verified_reach=is_verif,
                    path_reliability=reliability,
                    explanation=explanation,
                    supporting_evidence_ids=sorted(ev_ids),
                    propagation_path=path_labels,
                )
                return True

            # Upgrade only if strictly stronger classification or shorter depth at equal classification
            new_pri = (_CLASS_PRIORITY[classification], -depth, _REL_STRICTNESS[rel_class])
            old_pri = (
                _CLASS_PRIORITY[existing.impact_classification],
                -existing.propagation_depth,
                _REL_STRICTNESS[existing.relationship_classification],
            )
            merged_evs = sorted(set(existing.supporting_evidence_ids) | ev_ids)
            if new_pri > old_pri:
                best_nodes[node_key] = ImpactNodeDraft(
                    node_key=node_key,
                    entity_id=ent.id,
                    entity_type=ent.entity_type.value,
                    entity_display_name=ent.display_name,
                    entity_canonical_key=ent.canonical_key,
                    normalized_path=ent.normalized_path,
                    impact_classification=classification,
                    relationship_classification=rel_class,
                    propagation_depth=depth,
                    is_verified_reach=is_verif,
                    path_reliability=reliability,
                    explanation=explanation,
                    supporting_evidence_ids=merged_evs,
                    propagation_path=path_labels,
                )
            else:
                best_nodes[node_key] = existing.model_copy(
                    update={"supporting_evidence_ids": merged_evs}
                )
            return True

        # Contextual/evidence-gap candidates MUST NOT propagate inferred dependency impact across graph edges
        if is_contextual_gap:
            for eid in sorted(seed_evidence_by_entity.keys()):
                ent = entities_by_id[eid]
                ev_set = seed_evidence_by_entity[eid]
                recorded = _record_node(
                    ent=ent,
                    classification=ImpactClassification.CONTEXTUAL
                    if len(seed_evidence_by_entity) > 0
                    else ImpactClassification.UNKNOWN,
                    rel_class=ImpactRelationshipClass.UNKNOWN_RELATIONSHIP,
                    depth=0,
                    explanation=(
                        f"Co-located context entity '{ent.display_name}': no verified dependency or call-graph propagation edge establishes downstream impact."
                    ),
                    ev_ids=ev_set,
                    path_labels=[ent.display_name],
                )
                if recorded and len(collected_paths) < max_paths:
                    pid = hashlib.sha256(f"{candidate_id}|ctx|{ent.id}".encode("utf-8")).hexdigest()[:16]
                    collected_paths.append(
                        ImpactPathDraft(
                            path_id=pid,
                            target_entity_id=ent.id,
                            target_label=ent.display_name,
                            target_entity_type=ent.entity_type.value,
                            impact_classification=ImpactClassification.CONTEXTUAL,
                            relationship_classification=ImpactRelationshipClass.UNKNOWN_RELATIONSHIP,
                            propagation_depth=0,
                            path_reliability=_REL_RELIABILITY[ImpactRelationshipClass.UNKNOWN_RELATIONSHIP],
                            steps=[
                                ImpactPathStep(
                                    step_order=1,
                                    source_entity_id=ent.id,
                                    source_label=candidate_title,
                                    target_entity_id=ent.id,
                                    target_label=ent.display_name,
                                    relationship_type="contextual_co_location",
                                    relationship_classification=ImpactRelationshipClass.UNKNOWN_RELATIONSHIP,
                                    supporting_evidence_ids=sorted(ev_set),
                                    explanation="Contextual association only; propagation not inferred from filename proximity.",
                                )
                            ],
                            supporting_evidence_ids=sorted(ev_set),
                        )
                    )
        else:
            # Bounded cycle-safe BFS across verified & evidence-supported edges
            queue: deque[
                Tuple[
                    str,
                    int,
                    ImpactRelationshipClass,
                    List[ImpactPathStep],
                    List[str],
                    Set[str],
                    Set[str],
                ]
            ] = deque()

            for eid in sorted(seed_evidence_by_entity.keys()):
                ent = entities_by_id[eid]
                # Repository/Snapshot scope entities are provenance anchors, not impacted code targets
                if ent.entity_type in (EntityType.REPOSITORY, EntityType.REPOSITORY_SNAPSHOT):
                    continue
                ev_set = seed_evidence_by_entity[eid]
                direct_rel_class = ImpactRelationshipClass.EVIDENCE_SUPPORTED
                direct_step = ImpactPathStep(
                    step_order=1,
                    source_entity_id=None,
                    source_label=candidate_title[:120],
                    target_entity_id=ent.id,
                    target_label=ent.display_name,
                    relationship_type="direct_root_cause_subject",
                    relationship_classification=direct_rel_class,
                    supporting_evidence_ids=sorted(ev_set),
                    explanation=f"Normalized evidence links root cause directly to '{ent.display_name}'.",
                )
                recorded = _record_node(
                    ent=ent,
                    classification=ImpactClassification.DIRECT,
                    rel_class=direct_rel_class,
                    depth=0,
                    explanation=f"Directly implicated {ent.entity_type.value} '{ent.display_name}' from verified candidate evidence.",
                    ev_ids=ev_set,
                    path_labels=[ent.display_name],
                )
                if recorded and len(collected_paths) < max_paths:
                    pid = hashlib.sha256(f"{candidate_id}|seed|{ent.id}".encode("utf-8")).hexdigest()[:16]
                    collected_paths.append(
                        ImpactPathDraft(
                            path_id=pid,
                            target_entity_id=ent.id,
                            target_label=ent.display_name,
                            target_entity_type=ent.entity_type.value,
                            impact_classification=ImpactClassification.DIRECT,
                            relationship_classification=direct_rel_class,
                            propagation_depth=0,
                            path_reliability=_REL_RELIABILITY[direct_rel_class],
                            steps=[direct_step],
                            supporting_evidence_ids=sorted(ev_set),
                        )
                    )
                queue.append(
                    (
                        eid,
                        0,
                        direct_rel_class,
                        [direct_step],
                        [ent.display_name],
                        set(ev_set),
                        {eid},
                    )
                )

            best_visit_depth: Dict[str, int] = {eid: 0 for eid in seed_evidence_by_entity}

            while queue:
                curr_id, depth, path_rel_class, steps, path_labels, path_evs, visited_on_path = (
                    queue.popleft()
                )
                if depth >= max_depth:
                    continue

                for edge in adjacency.get(curr_id, []):
                    tgt_id = edge.target_entity_id
                    if tgt_id in visited_on_path:
                        continue
                    next_depth = depth + 1
                    # Skip already explored entity at equal or shallower depth (duplicate-path elimination)
                    prev_d = best_visit_depth.get(tgt_id)
                    if prev_d is not None and prev_d <= next_depth:
                        continue
                    best_visit_depth[tgt_id] = next_depth

                    tgt_ent = entities_by_id[tgt_id]
                    if tgt_ent.entity_type in (EntityType.REPOSITORY, EntityType.REPOSITORY_SNAPSHOT):
                        continue

                    # Combined relationship classification preserves strict verified vs inferred rule
                    if depth == 0 and edge.relationship_class == ImpactRelationshipClass.VERIFIED_RELATIONSHIP:
                        combined_rel = ImpactRelationshipClass.VERIFIED_RELATIONSHIP
                    else:
                        combined_rel = _weaker_relationship(path_rel_class, edge.relationship_class)

                    if next_depth == 1 and edge.relationship_class == ImpactRelationshipClass.VERIFIED_RELATIONSHIP and entities_by_id[curr_id].entity_type == EntityType.DEPENDENCY:
                        imp_class = ImpactClassification.DIRECT
                    elif combined_rel == ImpactRelationshipClass.INFERRED_IMPACT:
                        imp_class = ImpactClassification.INDIRECT
                    else:
                        imp_class = ImpactClassification.INDIRECT

                    next_evs = set(path_evs) | set(edge.evidence_ids)
                    step = ImpactPathStep(
                        step_order=len(steps) + 1,
                        source_entity_id=curr_id,
                        source_label=entities_by_id[curr_id].display_name,
                        target_entity_id=tgt_id,
                        target_label=tgt_ent.display_name,
                        relationship_type=edge.relationship_type,
                        relationship_classification=edge.relationship_class,
                        supporting_evidence_ids=edge.evidence_ids,
                        explanation=edge.explanation,
                    )
                    next_steps = [*steps, step]
                    next_labels = [*path_labels, tgt_ent.display_name]

                    recorded = _record_node(
                        ent=tgt_ent,
                        classification=imp_class,
                        rel_class=combined_rel,
                        depth=next_depth,
                        explanation=edge.explanation,
                        ev_ids=next_evs,
                        path_labels=next_labels,
                    )
                    if not recorded:
                        break

                    if len(collected_paths) < max_paths:
                        pid = hashlib.sha256(
                            f"{candidate_id}|{'->'.join(next_labels)}".encode("utf-8")
                        ).hexdigest()[:16]
                        collected_paths.append(
                            ImpactPathDraft(
                                path_id=pid,
                                target_entity_id=tgt_id,
                                target_label=tgt_ent.display_name,
                                target_entity_type=tgt_ent.entity_type.value,
                                impact_classification=imp_class,
                                relationship_classification=combined_rel,
                                propagation_depth=next_depth,
                                path_reliability=round(
                                    _REL_RELIABILITY[combined_rel] * max(0.55, 1.0 - next_depth * 0.12),
                                    4,
                                ),
                                steps=next_steps,
                                supporting_evidence_ids=sorted(next_evs),
                            )
                        )
                    else:
                        truncated = True

                    if edge.transitive and next_depth < max_depth:
                        queue.append(
                            (
                                tgt_id,
                                next_depth,
                                combined_rel,
                                next_steps,
                                next_labels,
                                next_evs,
                                visited_on_path | {tgt_id},
                            )
                        )

        nodes_list = sorted(
            best_nodes.values(),
            key=lambda n: (n.propagation_depth, -_CLASS_PRIORITY[n.impact_classification], n.entity_canonical_key),
        )

        # Compute defensible blast-radius counts
        direct_c = sum(1 for n in nodes_list if n.impact_classification == ImpactClassification.DIRECT)
        indirect_c = sum(1 for n in nodes_list if n.impact_classification == ImpactClassification.INDIRECT)
        ctx_c = sum(1 for n in nodes_list if n.impact_classification == ImpactClassification.CONTEXTUAL)
        unk_c = sum(1 for n in nodes_list if n.impact_classification == ImpactClassification.UNKNOWN)

        files = sorted({n.normalized_path or n.entity_display_name for n in nodes_list if n.entity_type == EntityType.FILE.value})
        modules = sorted({n.normalized_path or n.entity_display_name for n in nodes_list if n.entity_type == EntityType.MODULE.value})
        symbols = sorted({n.entity_display_name for n in nodes_list if n.entity_type in (EntityType.SYMBOL.value, EntityType.FUNCTION.value, EntityType.CLASS.value)})
        packages = sorted(
            {
                (
                    entities_by_id[n.entity_id].metadata.get("package_name")
                    if n.entity_id and n.entity_id in entities_by_id and entities_by_id[n.entity_id].metadata.get("package_name")
                    else n.entity_display_name.split("@")[0]
                )
                for n in nodes_list
                if n.entity_type == EntityType.DEPENDENCY.value
            }
        )
        deps = sorted({n.entity_display_name for n in nodes_list if n.entity_type == EntityType.DEPENDENCY.value})

        max_seen_depth = max((n.propagation_depth for n in nodes_list), default=0)
        unverified_reach = sum(1 for n in nodes_list if not n.is_verified_reach)

        if not nodes_list:
            primary_class = ImpactClassification.UNKNOWN
            unk_c = 1
        elif direct_c > 0:
            primary_class = ImpactClassification.DIRECT
        elif indirect_c > 0:
            primary_class = ImpactClassification.INDIRECT
        elif ctx_c > 0:
            primary_class = ImpactClassification.CONTEXTUAL
        else:
            primary_class = ImpactClassification.UNKNOWN

        covered_nodes = sum(1 for n in nodes_list if len(n.supporting_evidence_ids) > 0)
        coverage_ratio = round(covered_nodes / len(nodes_list), 4) if nodes_list else 0.0
        avg_rel = (
            round(sum(n.path_reliability for n in nodes_list) / len(nodes_list), 4)
            if nodes_list
            else 0.10
        )

        derivation = (
            f"Evaluated {len(nodes_list)} entity node(s) up to depth {max_seen_depth} "
            f"(direct={direct_c}, indirect={indirect_c}, contextual={ctx_c}, unverified_reach={unverified_reach}). "
            "Contextual correlations remain restricted to contextual/unknown classification."
        )

        blast_summary = BlastRadiusSummaryContract(
            verified_direct_components=sum(
                1
                for n in nodes_list
                if n.impact_classification == ImpactClassification.DIRECT
                and n.relationship_classification in (ImpactRelationshipClass.VERIFIED_RELATIONSHIP, ImpactRelationshipClass.EVIDENCE_SUPPORTED)
            ),
            indirectly_reachable_components=indirect_c,
            contextual_associations=ctx_c,
            unverified_potential_reach=unverified_reach,
            affected_files=files[:40],
            affected_modules=modules[:40],
            affected_symbols=symbols[:40],
            affected_packages=packages[:40],
            affected_dependencies=deps[:40],
            derivation_explanation=derivation,
        )

        impact_key = build_impact_key(
            repository_id=repository_id,
            snapshot_id=snapshot_id,
            root_cause_candidate_id=candidate_id,
            methodology_version=IMPACT_METHODOLOGY_VERSION,
        )

        limitations = (
            "Static dependency & AST import traversal bounds reachability at depth <= 3 without runtime execution traces or dynamic reflection calls. "
            "A reachable component is potentially exposed rather than guaranteed defective."
        )
        if truncated:
            limitations += f" Traversal was deterministically truncated at node/path limit ({max_nodes}/{max_paths})."

        return ImpactAnalysisDraft(
            repository_id=repository_id,
            snapshot_id=snapshot_id,
            root_cause_candidate_id=candidate_id,
            intelligence_run_id=intelligence_run_id,
            impact_key=impact_key,
            title=f"Impact Surface: {candidate_title}",
            summary=derivation,
            status=ImpactStatus.ACTIVE,
            primary_classification=primary_class,
            direct_entity_count=direct_c,
            indirect_entity_count=indirect_c,
            contextual_entity_count=ctx_c,
            unknown_entity_count=unk_c,
            affected_files_count=len(files),
            affected_symbols_count=len(symbols),
            affected_modules_count=len(modules),
            affected_packages_count=len(packages),
            affected_dependencies_count=len(deps),
            max_propagation_depth=max_seen_depth,
            evidence_coverage_ratio=coverage_ratio,
            path_reliability_score=avg_rel,
            blast_radius_summary=blast_summary,
            impact_paths=collected_paths[:max_paths],
            nodes=nodes_list,
            limitations=limitations,
            methodology_version=IMPACT_METHODOLOGY_VERSION,
            metadata={"truncated": truncated, "supporting_evidence_count": len(supporting_ev_ids)},
        )
