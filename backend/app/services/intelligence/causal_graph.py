"""Bounded, cycle-safe CausalEvidenceGraph builder keeping facts separate from hypotheses."""

from collections import deque
from typing import Dict, Iterable, List, Set, Tuple

from backend.app.services.intelligence.contracts import (
    EvidenceEntityLinkContract,
    NormalizedEntityContract,
    NormalizedEvidenceContract,
)
from backend.app.services.intelligence.rca_contracts import (
    CausalEvidenceGraphSnapshot,
    CausalGraphEdge,
    CausalGraphNode,
    CausalGraphRelationshipClass,
)

DEFAULT_MAX_GRAPH_DEPTH = 3
DEFAULT_MAX_GRAPH_NODES = 80
DEFAULT_MAX_GRAPH_EDGES = 120


class CausalEvidenceGraphBuilder:
    """Constructs bounded snapshot-scoped investigation graphs without a graph database."""

    @classmethod
    def build_for_candidate(
        cls,
        *,
        seed_entity_ids: Iterable[str],
        seed_evidence_ids: Iterable[str],
        entities_by_id: Dict[str, NormalizedEntityContract],
        evidence_by_id: Dict[str, NormalizedEvidenceContract],
        links_by_entity: Dict[str, List[EvidenceEntityLinkContract]],
        links_by_evidence: Dict[str, List[EvidenceEntityLinkContract]],
        verified_structural_edges: List[Tuple[str, str, str, str]],
        hypothesized_edges: List[CausalGraphEdge],
        max_depth: int = DEFAULT_MAX_GRAPH_DEPTH,
        max_nodes: int = DEFAULT_MAX_GRAPH_NODES,
        max_edges: int = DEFAULT_MAX_GRAPH_EDGES,
    ) -> CausalEvidenceGraphSnapshot:
        """Build a deterministic, cycle-safe bounded CausalEvidenceGraphSnapshot.

        verified_structural_edges: list of (src_entity_id, tgt_entity_id, rel_type, description)
        Strictly separates verified_relationships, evidence_associations, and hypothesized_causal_relationships.
        """
        nodes: Dict[str, CausalGraphNode] = {}
        verified_edges_map: Dict[Tuple[str, str, str], CausalGraphEdge] = {}
        assoc_edges_map: Dict[Tuple[str, str, str], CausalGraphEdge] = {}
        truncated = False

        # Build adjacency for verified structural edges (deterministic sorted order)
        adj: Dict[str, List[Tuple[str, str, str]]] = {}
        for src_id, tgt_id, rel_type, desc in sorted(verified_structural_edges):
            if src_id in entities_by_id and tgt_id in entities_by_id:
                adj.setdefault(src_id, []).append((tgt_id, rel_type, desc))

        visited_entities: Set[str] = set()
        queue: deque[Tuple[str, int]] = deque()
        for eid in sorted({x for x in seed_entity_ids if x in entities_by_id}):
            visited_entities.add(eid)
            queue.append((eid, 0))
            ent = entities_by_id[eid]
            nodes[f"entity:{ent.id}"] = CausalGraphNode(
                node_id=f"entity:{ent.id}",
                node_type="entity",
                label=f"{ent.entity_type.value}: {ent.display_name}",
                metadata={"entity_id": ent.id, "canonical_key": ent.canonical_key},
            )

        # Bounded cycle-safe BFS traversal across verified structural entity edges
        while queue:
            curr_ent_id, depth = queue.popleft()
            if depth >= max_depth:
                continue
            for tgt_id, rel_type, desc in adj.get(curr_ent_id, []):
                if len(nodes) >= max_nodes or len(verified_edges_map) >= max_edges:
                    truncated = True
                    break
                tgt_ent = entities_by_id[tgt_id]
                tgt_node_id = f"entity:{tgt_ent.id}"
                if tgt_node_id not in nodes:
                    nodes[tgt_node_id] = CausalGraphNode(
                        node_id=tgt_node_id,
                        node_type="entity",
                        label=f"{tgt_ent.entity_type.value}: {tgt_ent.display_name}",
                        metadata={"entity_id": tgt_ent.id, "canonical_key": tgt_ent.canonical_key},
                    )
                ek = (f"entity:{curr_ent_id}", tgt_node_id, rel_type)
                verified_edges_map[ek] = CausalGraphEdge(
                    source_node_id=f"entity:{curr_ent_id}",
                    target_node_id=tgt_node_id,
                    relationship_class=CausalGraphRelationshipClass.VERIFIED_RELATIONSHIP,
                    relationship_type=rel_type,
                    description=desc,
                )
                if tgt_id not in visited_entities:
                    visited_entities.add(tgt_id)
                    queue.append((tgt_id, depth + 1))

        # Attach bounded evidence nodes and evidence_associations (never promoted to verified structural)
        for ev_id in sorted({x for x in seed_evidence_ids if x in evidence_by_id}):
            if len(nodes) >= max_nodes:
                truncated = True
                break
            ev = evidence_by_id[ev_id]
            ev_node_id = f"evidence:{ev.id}"
            nodes[ev_node_id] = CausalGraphNode(
                node_id=ev_node_id,
                node_type="evidence",
                label=ev.title[:160],
                metadata={
                    "evidence_id": ev.id,
                    "source_engine": ev.source_engine.value,
                    "evidence_category": ev.evidence_category.value,
                    "severity": ev.severity.value if ev.severity else None,
                },
            )
            for lk in sorted(links_by_evidence.get(ev.id, []), key=lambda l: (l.entity_id, l.relationship_type.value)):
                if lk.entity_id not in entities_by_id:
                    continue
                ent = entities_by_id[lk.entity_id]
                ent_node_id = f"entity:{ent.id}"
                if ent_node_id not in nodes:
                    if len(nodes) >= max_nodes:
                        truncated = True
                        break
                    nodes[ent_node_id] = CausalGraphNode(
                        node_id=ent_node_id,
                        node_type="entity",
                        label=f"{ent.entity_type.value}: {ent.display_name}",
                        metadata={"entity_id": ent.id, "canonical_key": ent.canonical_key},
                    )
                if len(assoc_edges_map) >= max_edges:
                    truncated = True
                    break
                ak = (ev_node_id, ent_node_id, lk.relationship_type.value)
                assoc_edges_map[ak] = CausalGraphEdge(
                    source_node_id=ev_node_id,
                    target_node_id=ent_node_id,
                    relationship_class=CausalGraphRelationshipClass.EVIDENCE_ASSOCIATION,
                    relationship_type=lk.relationship_type.value,
                    description=f"Evidence {ev.source_record_type} associates with {ent.entity_type.value} '{ent.display_name}'.",
                    supporting_evidence_ids=[ev.id],
                )

        # Ensure hypothesized causal edges never leak into verified_relationships
        clean_hypotheses: List[CausalGraphEdge] = []
        for h in hypothesized_edges:
            if len(clean_hypotheses) >= max_edges:
                truncated = True
                break
            clean_hypotheses.append(
                h.model_copy(
                    update={"relationship_class": CausalGraphRelationshipClass.HYPOTHESIZED_CAUSAL}
                )
            )
            if h.source_node_id not in nodes and len(nodes) < max_nodes:
                nodes[h.source_node_id] = CausalGraphNode(
                    node_id=h.source_node_id,
                    node_type="hypothesis",
                    label=h.source_node_id,
                )

        return CausalEvidenceGraphSnapshot(
            nodes=[nodes[k] for k in sorted(nodes.keys())],
            verified_relationships=list(verified_edges_map.values()),
            evidence_associations=list(assoc_edges_map.values()),
            hypothesized_causal_relationships=clean_hypotheses,
            traversal_depth_limit=max_depth,
            truncated=truncated,
        )
