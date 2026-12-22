"""Centralized deterministic Root Cause Analysis (RCA) Rule Registry (Phase 5.3)."""

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from backend.app.services.intelligence.contracts import (
    EntityType,
    EvidenceCategory,
    EvidenceEntityLinkContract,
    NormalizedEntityContract,
    NormalizedEvidenceContract,
    ProvenanceLinkStatus,
    SourceEngine,
)
from backend.app.services.intelligence.correlation_contracts import (
    CorrelationGroupDraft,
    CorrelationMembershipDraft,
    CorrelationType,
)
from backend.app.services.intelligence.rca_confidence import RootCauseConfidenceService
from backend.app.services.intelligence.rca_contracts import (
    AlternativeHypothesisItem,
    CausalGraphEdge,
    CausalGraphRelationshipClass,
    EvidenceChainStep,
    RootCauseCandidateDraft,
    RootCauseCandidateType,
    RootCauseEvidenceDraft,
    RootCauseEvidenceRole,
    RootCauseRuleDefinition,
    RootCauseStatus,
    VerificationStatus,
)
from backend.app.services.intelligence.rca_identity import (
    build_candidate_key,
    dedup_evidence_signature,
)
from backend.app.services.intelligence.causal_graph import CausalEvidenceGraphBuilder
from backend.app.services.intelligence.validation import sanitize_intelligence_metadata


@dataclass(frozen=True)
class RCAEvaluationContext:
    """Validated, snapshot-scoped inputs passed into deterministic RCA rules."""

    repository_id: str
    snapshot_id: str
    intelligence_run_id: Optional[str]
    entities_by_id: Dict[str, NormalizedEntityContract]
    evidence_by_id: Dict[str, NormalizedEvidenceContract]
    links_by_evidence: Dict[str, List[EvidenceEntityLinkContract]]
    links_by_entity: Dict[str, List[EvidenceEntityLinkContract]]
    correlations_by_id: Dict[str, CorrelationGroupDraft]
    verified_structural_edges: List[Tuple[str, str, str, str]]
    health_dimensions: Dict[str, NormalizedEvidenceContract]
    rejected_evidence_count: int


def _prov_ref(ev: NormalizedEvidenceContract) -> Dict[str, Any]:
    return {
        "source_engine": ev.source_engine.value,
        "source_record_type": ev.source_record_type,
        "source_record_id": ev.source_record_id,
        "source_run_id": ev.provenance.source_run_id,
        "snapshot_id": ev.snapshot_id,
        "link_status": ev.provenance.link_status.value,
    }


def _collect_contradicting_evidence(
    *,
    ctx: RCAEvaluationContext,
    supporting_evs: Sequence[NormalizedEvidenceContract],
    dimension_keys: Iterable[str],
) -> List[Tuple[NormalizedEvidenceContract, str]]:
    """Identify deterministic contradicting signals from persisted snapshot evidence."""
    contradictions: List[Tuple[NormalizedEvidenceContract, str]] = []
    seen_ids: Set[str] = set()
    supp_ids = {ev.id for ev in supporting_evs}

    # 1. Health dimension reporting HEALTHY while findings allege systemic issue in that dimension
    for dkey in dimension_keys:
        hev = ctx.health_dimensions.get(dkey)
        if hev is None or hev.id in supp_ids or hev.id in seen_ids:
            continue
        orig_status = str(hev.original_severity or "").upper()
        if orig_status == "HEALTHY":
            seen_ids.add(hev.id)
            contradictions.append(
                (
                    hev,
                    f"Codebase Health dimension '{dkey}' is recorded as HEALTHY ({hev.description}), "
                    f"partially contradicting severe causal risk claims.",
                )
            )

    # 2. Explicit LOW-confidence static findings weaken high-certainty defect attribution
    for ev in supporting_evs:
        if ev.id in seen_ids:
            continue
        conf = str((ev.metadata or {}).get("confidence") or "").upper()
        if conf == "LOW":
            seen_ids.add(ev.id)
            contradictions.append(
                (
                    ev,
                    f"Finding '{ev.title}' carries LOW static confidence metadata, reducing certainty of causal attribution.",
                )
            )

    return contradictions


def _build_evidence_links(
    *,
    supporting: List[Tuple[NormalizedEvidenceContract, Optional[str], RootCauseEvidenceRole, str]],
    contradicting: List[Tuple[NormalizedEvidenceContract, str]],
) -> Tuple[List[RootCauseEvidenceDraft], int, int]:
    """Build deduplicated RootCauseEvidenceDraft links distinguishing independent signals."""
    links: List[RootCauseEvidenceDraft] = []
    seen_sigs: Set[str] = set()
    seen_ev_role: Set[Tuple[str, str]] = set()
    independent_support = 0

    for ev, entity_id, role, explanation in supporting:
        if (ev.id, role.value) in seen_ev_role:
            continue
        seen_ev_role.add((ev.id, role.value))
        sig = dedup_evidence_signature(
            source_engine=ev.source_engine.value,
            source_record_type=ev.source_record_type,
            metadata=ev.metadata,
            file_path=ev.location.file_path if ev.location else None,
            start_line=ev.location.start_line if ev.location else None,
            evidence_id=ev.id,
        )
        is_indep = sig not in seen_sigs
        seen_sigs.add(sig)
        if is_indep:
            independent_support += 1
        strength = (
            1.0
            if (is_indep and role == RootCauseEvidenceRole.PRIMARY_SUPPORT)
            else (0.7 if (is_indep and role in (RootCauseEvidenceRole.SECONDARY_SUPPORT, RootCauseEvidenceRole.VERIFICATION)) else (0.4 if is_indep else 0.0))
        )
        links.append(
            RootCauseEvidenceDraft(
                evidence_id=ev.id,
                entity_id=entity_id,
                evidence_role=role,
                support_strength=strength,
                is_independent=is_indep,
                explanation=explanation if is_indep else f"[Duplicate signature ignored for corroboration] {explanation}",
                provenance_reference=_prov_ref(ev),
            )
        )

    contra_count = 0
    for cev, explanation in contradicting:
        if (cev.id, RootCauseEvidenceRole.CONTRADICTING.value) in seen_ev_role:
            continue
        seen_ev_role.add((cev.id, RootCauseEvidenceRole.CONTRADICTING.value))
        contra_count += 1
        links.append(
            RootCauseEvidenceDraft(
                evidence_id=cev.id,
                entity_id=None,
                evidence_role=RootCauseEvidenceRole.CONTRADICTING,
                support_strength=0.0,
                is_independent=True,
                explanation=explanation,
                provenance_reference=_prov_ref(cev),
            )
        )

    return links, independent_support, contra_count


def _assemble_candidate(
    *,
    ctx: RCAEvaluationContext,
    rule: RootCauseRuleDefinition,
    anchor_key: str,
    title: str,
    description: str,
    reasoning_summary: str,
    corr_groups: List[CorrelationGroupDraft],
    supporting: List[Tuple[NormalizedEvidenceContract, Optional[str], RootCauseEvidenceRole, str]],
    contradicting: List[Tuple[NormalizedEvidenceContract, str]],
    relationship_tier: str,
    seed_entity_ids: Iterable[str],
    hypothesized_edges: List[CausalGraphEdge],
    evidence_chain: List[EvidenceChainStep],
    alternatives: List[AlternativeHypothesisItem],
    missing_evidence: List[str],
    force_status: Optional[RootCauseStatus] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> Optional[RootCauseCandidateDraft]:
    supp_evs = [item[0] for item in supporting]
    for ev in supp_evs:
        if (
            ev.repository_id != ctx.repository_id
            or ev.snapshot_id != ctx.snapshot_id
            or ev.provenance.link_status != ProvenanceLinkStatus.VERIFIED
        ):
            return None

    contra_evs = [item[0] for item in contradicting]
    has_competing = any(
        a.relative_support in ("stronger", "plausible")
        for a in alternatives[1:]
    )

    assessment, verif_status = RootCauseConfidenceService.evaluate(
        rule=rule,
        supporting_evidence=supp_evs,
        contradicting_evidence=contra_evs,
        relationship_tier=relationship_tier,
        missing_evidence_count=len(missing_evidence),
        has_competing_strong_alternative=has_competing,
        repository_id=ctx.repository_id,
        snapshot_id=ctx.snapshot_id,
    )

    evidence_links, indep_count, contra_count = _build_evidence_links(
        supporting=supporting, contradicting=contradicting
    )

    if force_status is not None:
        status = force_status
    elif verif_status == VerificationStatus.CONTRADICTED:
        status = RootCauseStatus.REJECTED
    elif (
        rule.candidate_type == RootCauseCandidateType.EVIDENCE_GAP
        or verif_status == VerificationStatus.UNVERIFIED
    ):
        status = RootCauseStatus.PROPOSED
    elif verif_status == VerificationStatus.EVIDENCE_SUPPORTED and assessment.confidence_score >= 0.65:
        status = RootCauseStatus.SUPPORTED
    else:
        status = RootCauseStatus.UNDER_INVESTIGATION

    # Update hypothesis edges with scored confidence and verification state
    scored_hyp_edges = [
        e.model_copy(
            update={
                "confidence_assessment": assessment.confidence_score,
                "verification_status": verif_status.value,
                "rule_id": rule.rule_id,
            }
        )
        for e in hypothesized_edges
    ]

    graph = CausalEvidenceGraphBuilder.build_for_candidate(
        seed_entity_ids=seed_entity_ids,
        seed_evidence_ids=[ev.id for ev in supp_evs + contra_evs],
        entities_by_id=ctx.entities_by_id,
        evidence_by_id=ctx.evidence_by_id,
        links_by_entity=ctx.links_by_entity,
        links_by_evidence=ctx.links_by_evidence,
        verified_structural_edges=ctx.verified_structural_edges,
        hypothesized_edges=scored_hyp_edges,
    )

    candidate_key = build_candidate_key(
        repository_id=ctx.repository_id,
        snapshot_id=ctx.snapshot_id,
        rule_id=rule.rule_id,
        rule_version=rule.rule_version,
        candidate_type=rule.candidate_type,
        anchor_key=anchor_key,
        correlation_keys=[c.correlation_key for c in corr_groups],
        evidence_keys=[ev.evidence_key for ev in supp_evs],
    )

    # Preserve correlation IDs deterministically if already known in metadata
    corr_ids = [
        c.metadata.get("correlation_group_id")
        for c in corr_groups
        if c.metadata.get("correlation_group_id")
    ]
    primary_corr_id = corr_ids[0] if corr_ids else None

    return RootCauseCandidateDraft(
        repository_id=ctx.repository_id,
        snapshot_id=ctx.snapshot_id,
        intelligence_run_id=ctx.intelligence_run_id,
        correlation_group_id=primary_corr_id,
        correlation_group_ids=corr_ids,
        candidate_key=candidate_key,
        candidate_type=rule.candidate_type,
        title=title[:512],
        description=description,
        status=status,
        verification_status=verif_status,
        confidence_score=assessment.confidence_score,
        confidence_tier=assessment.confidence_tier,
        confidence_method=assessment.confidence_method,
        confidence_factors=assessment.factors,
        reasoning_summary=reasoning_summary,
        evidence_chain=evidence_chain,
        alternative_hypotheses=alternatives,
        causal_graph=graph,
        missing_evidence=missing_evidence,
        limitations=rule.limitations_template,
        rule_id=rule.rule_id,
        rule_version=rule.rule_version,
        evidence_links=evidence_links,
        supporting_evidence_count=indep_count,
        contradicting_evidence_count=contra_count,
        metadata=sanitize_intelligence_metadata(
            {
                "anchor_key": anchor_key,
                "duplicate_support_ignored": assessment.duplicate_support_ignored,
                "confidence_rationale": assessment.rationale,
                **(metadata or {}),
            }
        ),
    )


class RootCauseRule:
    """Base contract for deterministic RCA investigation rules."""

    definition: RootCauseRuleDefinition

    def evaluate(self, ctx: RCAEvaluationContext) -> List[RootCauseCandidateDraft]:
        raise NotImplementedError


class DependencyOriginRCARule(RootCauseRule):
    """RCA-RULE-A: Investigate dependency vulnerability exposure vs verified import usage."""

    definition = RootCauseRuleDefinition(
        rule_id="RCA-RULE-A",
        rule_version="1.0.0",
        name="Dependency-Origin Causal Investigation",
        description=(
            "Evaluates whether a vulnerable dependency with verified import edges explains "
            "exposure in consuming modules, while separating declaration from runtime reachability."
        ),
        candidate_type=RootCauseCandidateType.DEPENDENCY_ORIGIN,
        supported_evidence_categories=[
            EvidenceCategory.DEPENDENCY_VULNERABILITY.value,
            EvidenceCategory.DEPENDENCY_RELATIONSHIP.value,
            EvidenceCategory.STATIC_FINDING.value,
        ],
        required_relationship_conditions=[
            "CorrelationGroup is dependency_to_source or verified dependency vulnerability + manifest/import link exists.",
        ],
        supporting_evidence_requirements=[
            "Verified DependencyVulnerability record.",
            "Verified ArchitectureRun external_edges import OR matching manifest DependencyRelationship.",
        ],
        contradicting_evidence_conditions=[
            "Codebase Health dependency_risk dimension reports HEALTHY.",
            "Lack of verified importing source module in ArchitectureRun graph.",
        ],
        confidence_method=RootCauseConfidenceService.METHOD_NAME,
        max_confidence=0.88,
        limitations_template=(
            "Import edge confirms package dependency in source code; static or runtime execution "
            "of the specific vulnerable function inside the dependency is not dynamically verified."
        ),
    )

    def evaluate(self, ctx: RCAEvaluationContext) -> List[RootCauseCandidateDraft]:
        candidates: List[RootCauseCandidateDraft] = []
        for cid in sorted(ctx.correlations_by_id.keys()):
            corr = ctx.correlations_by_id[cid]
            if corr.correlation_type != CorrelationType.DEPENDENCY_TO_SOURCE:
                continue

            has_import_edge = any(
                m.relationship_role.value == "importing_module" for m in corr.memberships
            )
            supporting: List[Tuple[NormalizedEvidenceContract, Optional[str], RootCauseEvidenceRole, str]] = []
            seed_entities: Set[str] = set()
            vuln_titles: List[str] = []
            importing_mods: Set[str] = set()

            for m in corr.memberships:
                ev = ctx.evidence_by_id.get(m.evidence_id)
                if ev is None:
                    continue
                seed_entities.add(m.entity_id)
                ent = ctx.entities_by_id.get(m.entity_id)
                if m.relationship_role.value == "imported_dependency":
                    vuln_titles.append(ev.title)
                    supporting.append((ev, m.entity_id, RootCauseEvidenceRole.PRIMARY_SUPPORT, m.relationship_explanation))
                elif m.relationship_role.value == "importing_module":
                    if ent and ent.normalized_path:
                        importing_mods.add(ent.normalized_path)
                    supporting.append((ev, m.entity_id, RootCauseEvidenceRole.SYMPTOM, m.relationship_explanation))
                else:
                    supporting.append((ev, m.entity_id, RootCauseEvidenceRole.VERIFICATION, m.relationship_explanation))

            contradicting = _collect_contradicting_evidence(
                ctx=ctx,
                supporting_evs=[s[0] for s in supporting],
                dimension_keys=["dependency_risk"],
            )
            missing = [
                "Runtime or inter-procedural call-graph proof that importing modules invoke the specific vulnerable dependency API."
            ]
            if not has_import_edge:
                missing.insert(0, "Verified source-module import edge in ArchitectureRun external_edges.")

            dep_entity_id = next(iter(seed_entities), "dep")
            hyp_edges = [
                CausalGraphEdge(
                    source_node_id=f"entity:{dep_entity_id}",
                    target_node_id=f"entity:{m.entity_id}",
                    relationship_class=CausalGraphRelationshipClass.HYPOTHESIZED_CAUSAL,
                    relationship_type="may_expose_vulnerable_component",
                    description="Hypothesis: importing vulnerable dependency may expose consuming module.",
                    supporting_evidence_ids=[s[0].id for s in supporting],
                    contradicting_evidence_ids=[c[0].id for c in contradicting],
                )
                for m in corr.memberships
                if m.relationship_role.value == "importing_module"
            ]

            chain = [
                EvidenceChainStep(
                    step_order=1,
                    step_kind="observed",
                    statement=f"SCA detected vulnerability evidence: {', '.join(vuln_titles[:2]) or corr.title}.",
                    evidence_ids=[s[0].id for s in supporting if s[2] == RootCauseEvidenceRole.PRIMARY_SUPPORT],
                ),
                EvidenceChainStep(
                    step_order=2,
                    step_kind="verified_structure",
                    statement=(
                        f"Architecture graph verifies source import edge(s) from {', '.join(sorted(importing_mods))}."
                        if has_import_edge
                        else "Only manifest declaration matched; no verified source-code import edge exists."
                    ),
                    entity_ids=sorted(seed_entities),
                ),
                EvidenceChainStep(
                    step_order=3,
                    step_kind="inferred_hypothesis",
                    statement=(
                        "Dependency vulnerability is a plausible upstream exposure hypothesis for the importing module(s)."
                        if has_import_edge
                        else "Insufficient import evidence to confirm active source exposure."
                    ),
                    rule_id=self.definition.rule_id,
                ),
                EvidenceChainStep(
                    step_order=4,
                    step_kind="unknown_gap",
                    statement="; ".join(missing),
                ),
            ]

            alternatives = [
                AlternativeHypothesisItem(
                    hypothesis_id="alt-dep-exposure",
                    title="Active Vulnerable Dependency Exposure via Verified Import",
                    description="Consuming module imports and exercises vulnerable code path in third-party dependency.",
                    supporting_evidence_ids=[s[0].id for s in supporting],
                    contradicting_evidence_ids=[c[0].id for c in contradicting],
                    relative_support="stronger" if has_import_edge else "weaker",
                    distinguishing_evidence_needed="AST call-site / symbol import inspection of imported dependency APIs.",
                ),
                AlternativeHypothesisItem(
                    hypothesis_id="alt-unused-or-unreached",
                    title="Declared or Imported Package Without Triggering Vulnerable Code Path",
                    description="Package is listed in manifest or imported for unaffected functionality.",
                    supporting_evidence_ids=[],
                    contradicting_evidence_ids=[],
                    relative_support="plausible" if not has_import_edge else "weaker",
                    distinguishing_evidence_needed="Dynamic test execution or taint trace through third-party entrypoints.",
                ),
            ]

            draft = _assemble_candidate(
                ctx=ctx,
                rule=self.definition,
                anchor_key=f"rca-dep:{corr.correlation_key[:24]}",
                title=f"Dependency Exposure Hypothesis: {corr.title}",
                description=corr.explanation,
                reasoning_summary=(
                    f"Investigated '{corr.title}': "
                    + (
                        f"verified import relationship links advisory to {', '.join(sorted(importing_mods))}, "
                        if has_import_edge
                        else "manifest presence confirmed without source import proof, "
                    )
                    + "while runtime API reachability remains unproven."
                ),
                corr_groups=[corr],
                supporting=supporting,
                contradicting=contradicting,
                relationship_tier="verified_import_edge" if has_import_edge else "verified_manifest_only",
                seed_entity_ids=seed_entities,
                hypothesized_edges=hyp_edges,
                evidence_chain=chain,
                alternatives=alternatives,
                missing_evidence=missing,
            )
            if draft is not None:
                candidates.append(draft)
        return candidates


class ArchitecturalDependencyRCARule(RootCauseRule):
    """RCA-RULE-B: Investigate whether cycles or layer violations contribute to connected symptoms."""

    definition = RootCauseRuleDefinition(
        rule_id="RCA-RULE-B",
        rule_version="1.0.0",
        name="Architectural Coupling & Cycle Investigation",
        description=(
            "Evaluates whether verified circular dependencies or architectural boundary violations "
            "provide a plausible explanation for connected module symptoms alongside alternative independent defects."
        ),
        candidate_type=RootCauseCandidateType.ARCHITECTURAL_DEPENDENCY,
        supported_evidence_categories=[
            EvidenceCategory.ARCHITECTURE_CYCLE.value,
            EvidenceCategory.ARCHITECTURE_VIOLATION.value,
            EvidenceCategory.ARCHITECTURE_COUPLING_METRIC.value,
            EvidenceCategory.STATIC_FINDING.value,
            EvidenceCategory.SYMBOL_EVIDENCE.value,
        ],
        required_relationship_conditions=[
            "Verified ArchitectureCycle or ArchitectureViolation correlates with code/coupling evidence in participating modules.",
        ],
        supporting_evidence_requirements=[
            "Verified cycle or policy violation record.",
            "Verified participating module findings or symbol matches.",
        ],
        contradicting_evidence_conditions=[
            "Codebase Health architectural_health dimension reports HEALTHY.",
            "Findings carry LOW confidence or lack exact line overlap with boundary edge.",
        ],
        confidence_method=RootCauseConfidenceService.METHOD_NAME,
        max_confidence=0.84,
        limitations_template=(
            "Architectural coupling or cycles increase maintenance entanglement, but independent "
            "implementation defects inside those modules remain a competing alternative explanation."
        ),
    )

    def evaluate(self, ctx: RCAEvaluationContext) -> List[RootCauseCandidateDraft]:
        candidates: List[RootCauseCandidateDraft] = []
        for cid in sorted(ctx.correlations_by_id.keys()):
            corr = ctx.correlations_by_id[cid]
            if corr.correlation_type != CorrelationType.ARCHITECTURE_TO_CODE:
                continue

            supporting: List[Tuple[NormalizedEvidenceContract, Optional[str], RootCauseEvidenceRole, str]] = []
            seed_entities: Set[str] = set()
            has_line_symbol = False
            mod_names: Set[str] = set()

            for m in corr.memberships:
                ev = ctx.evidence_by_id.get(m.evidence_id)
                if ev is None:
                    continue
                seed_entities.add(m.entity_id)
                ent = ctx.entities_by_id.get(m.entity_id)
                if ent and ent.normalized_path:
                    mod_names.add(ent.normalized_path)
                if ev.evidence_category in (
                    EvidenceCategory.ARCHITECTURE_CYCLE,
                    EvidenceCategory.ARCHITECTURE_VIOLATION,
                ):
                    supporting.append((ev, m.entity_id, RootCauseEvidenceRole.PRIMARY_SUPPORT, m.relationship_explanation))
                elif m.relationship_role.value == "line_matched_symbol":
                    has_line_symbol = True
                    supporting.append((ev, m.entity_id, RootCauseEvidenceRole.VERIFICATION, m.relationship_explanation))
                elif ev.evidence_category == EvidenceCategory.ARCHITECTURE_COUPLING_METRIC:
                    supporting.append((ev, m.entity_id, RootCauseEvidenceRole.SECONDARY_SUPPORT, m.relationship_explanation))
                else:
                    supporting.append((ev, m.entity_id, RootCauseEvidenceRole.SYMPTOM, m.relationship_explanation))

            contradicting = _collect_contradicting_evidence(
                ctx=ctx,
                supporting_evs=[s[0] for s in supporting],
                dimension_keys=["architectural_health"],
            )
            missing = [
                "Refactor/commit evolution history proving defects emerged concurrently with structural coupling.",
            ]
            if not has_line_symbol:
                missing.append("Exact symbol-line overlap binding boundary import line to static defect.")

            hyp_edges = []
            if len(seed_entities) >= 2:
                ordered_ents = sorted(seed_entities)
                hyp_edges.append(
                    CausalGraphEdge(
                        source_node_id=f"entity:{ordered_ents[0]}",
                        target_node_id=f"entity:{ordered_ents[1]}",
                        relationship_class=CausalGraphRelationshipClass.HYPOTHESIZED_CAUSAL,
                        relationship_type="architectural_entanglement_hypothesis",
                        description="Hypothesis: cyclic or boundary coupling contributes to symptom concentration.",
                        supporting_evidence_ids=[s[0].id for s in supporting],
                        contradicting_evidence_ids=[c[0].id for c in contradicting],
                    )
                )

            chain = [
                EvidenceChainStep(
                    step_order=1,
                    step_kind="verified_structure",
                    statement=f"Architecture analysis verified structural issue across module(s): {', '.join(sorted(mod_names))}.",
                    entity_ids=sorted(seed_entities),
                ),
                EvidenceChainStep(
                    step_order=2,
                    step_kind="observed",
                    statement=(
                        "Static/symbol evidence includes exact violation line match plus module findings."
                        if has_line_symbol
                        else "Static findings appear in participating module(s) at separate lines from the architectural edge."
                    ),
                    evidence_ids=[s[0].id for s in supporting],
                ),
                EvidenceChainStep(
                    step_order=3,
                    step_kind="inferred_hypothesis",
                    statement="Structural entanglement may contribute to cross-module boundary or quality issues, though independent module defects remain plausible.",
                    rule_id=self.definition.rule_id,
                ),
                EvidenceChainStep(
                    step_order=4,
                    step_kind="unknown_gap",
                    statement="; ".join(missing),
                ),
            ]

            alternatives = [
                AlternativeHypothesisItem(
                    hypothesis_id="alt-arch-coupling",
                    title="Tight Module Coupling / Cycle Contributing to Violations",
                    description="Bidirectional dependencies or boundary crossings blur layer responsibilities.",
                    supporting_evidence_ids=[s[0].id for s in supporting],
                    contradicting_evidence_ids=[c[0].id for c in contradicting],
                    relative_support="stronger" if has_line_symbol else "plausible",
                    distinguishing_evidence_needed="Inspect commit blame for synchronized edits across coupled modules.",
                ),
                AlternativeHypothesisItem(
                    hypothesis_id="alt-independent-defects",
                    title="Independent Implementation Defects in Co-Located Modules",
                    description="Static findings inside participating modules stem from unrelated local logic defects rather than the cycle.",
                    supporting_evidence_ids=[s[0].id for s in supporting if s[2] == RootCauseEvidenceRole.SYMPTOM],
                    contradicting_evidence_ids=[],
                    relative_support="plausible" if not has_line_symbol else "weaker",
                    distinguishing_evidence_needed="Check whether findings persist if circular import is broken cleanly.",
                ),
            ]

            draft = _assemble_candidate(
                ctx=ctx,
                rule=self.definition,
                anchor_key=f"rca-arch:{corr.correlation_key[:24]}",
                title=f"Architectural Entanglement Hypothesis: {corr.title}",
                description=corr.explanation,
                reasoning_summary=(
                    f"Investigated '{corr.title}': verified structural relationship across {', '.join(sorted(mod_names))}; "
                    + ("line-level symbol alignment strengthens structural relevance." if has_line_symbol else "only module-level co-occurrence of separate findings observed.")
                ),
                corr_groups=[corr],
                supporting=supporting,
                contradicting=contradicting,
                relationship_tier="verified_symbol_and_structure" if has_line_symbol else "verified_cycle_structure",
                seed_entity_ids=seed_entities,
                hypothesized_edges=hyp_edges,
                evidence_chain=chain,
                alternatives=alternatives,
                missing_evidence=missing,
            )
            if draft is not None:
                candidates.append(draft)
        return candidates


class SharedSymbolRCARule(RootCauseRule):
    """RCA-RULE-C: Investigate multiple independent defects inside the exact same verified symbol."""

    definition = RootCauseRuleDefinition(
        rule_id="RCA-RULE-C",
        rule_version="1.0.0",
        name="Shared Symbol Defect Investigation",
        description=(
            "Investigates multiple independent non-inventory findings anchored inside the same verified "
            "Function, Class, or Symbol entity; rejects passive index-only or duplicate echoes."
        ),
        candidate_type=RootCauseCandidateType.SHARED_SYMBOL_DEFECT_CLUSTER,
        supported_evidence_categories=[
            EvidenceCategory.STATIC_FINDING.value,
            EvidenceCategory.CICD_AUDIT_FINDING.value,
            EvidenceCategory.SYMBOL_EVIDENCE.value,
        ],
        required_relationship_conditions=[
            "CorrelationGroup is exact_entity on FUNCTION, CLASS, or SYMBOL (never FILE alone).",
            "At least 2 independent non-passive findings exist inside the verified symbol span.",
        ],
        supporting_evidence_requirements=[
            "Verified AST symbol span (start_line..end_line).",
            "Multiple independent static or audit findings within the span.",
        ],
        contradicting_evidence_conditions=[
            "Findings have different unrelated rule categories or LOW confidence.",
        ],
        confidence_method=RootCauseConfidenceService.METHOD_NAME,
        max_confidence=0.82,
        limitations_template=(
            "Shared function or class span alone does not prove one root cause; distinct checks inside "
            "a large function may reflect independent bugs unless tied by dataflow."
        ),
    )

    def evaluate(self, ctx: RCAEvaluationContext) -> List[RootCauseCandidateDraft]:
        candidates: List[RootCauseCandidateDraft] = []
        for cid in sorted(ctx.correlations_by_id.keys()):
            corr = ctx.correlations_by_id[cid]
            if corr.correlation_type != CorrelationType.EXACT_ENTITY:
                continue

            entity_id = corr.metadata.get("entity_id")
            ent = ctx.entities_by_id.get(entity_id) if entity_id else None
            if ent is None or ent.entity_type not in (EntityType.FUNCTION, EntityType.CLASS, EntityType.SYMBOL):
                continue

            supporting: List[Tuple[NormalizedEvidenceContract, Optional[str], RootCauseEvidenceRole, str]] = []
            actionable_evs: List[NormalizedEvidenceContract] = []
            for m in corr.memberships:
                ev = ctx.evidence_by_id.get(m.evidence_id)
                if ev is None:
                    continue
                if ev.evidence_category == EvidenceCategory.SYMBOL_EVIDENCE:
                    supporting.append((ev, m.entity_id, RootCauseEvidenceRole.VERIFICATION, m.relationship_explanation))
                else:
                    actionable_evs.append(ev)
                    supporting.append((ev, m.entity_id, RootCauseEvidenceRole.PRIMARY_SUPPORT, m.relationship_explanation))

            indep_actionable, dup_ignored = RootCauseConfidenceService.deduplicate_independent_evidence(actionable_evs)
            if indep_actionable < 2:
                # Only 1 actionable finding + passive CodeChunk metadata -> do NOT fabricate defect cluster!
                continue

            contradicting = _collect_contradicting_evidence(
                ctx=ctx,
                supporting_evs=actionable_evs,
                dimension_keys=["security_posture", "code_quality"],
            )
            rule_categories = {str((ev.metadata or {}).get("category") or "") for ev in actionable_evs}
            mixed_cats = len([c for c in rule_categories if c]) > 1
            missing = [
                "Intra-procedural dataflow or AST control-flow slice proving findings share one faulty variable or branch."
            ]

            chain = [
                EvidenceChainStep(
                    step_order=1,
                    step_kind="verified_structure",
                    statement=f"Code index verifies exact symbol '{ent.display_name}' span.",
                    entity_ids=[ent.id],
                ),
                EvidenceChainStep(
                    step_order=2,
                    step_kind="observed",
                    statement=(
                        f"{indep_actionable} independent finding(s) fall within '{ent.display_name}'"
                        + (f" ({dup_ignored} duplicate finding ignored)." if dup_ignored else ".")
                    ),
                    evidence_ids=[ev.id for ev in actionable_evs],
                ),
                EvidenceChainStep(
                    step_order=3,
                    step_kind="inferred_hypothesis",
                    statement="Recurring defects inside one symbol may indicate missing validation/sanitization or excessive symbol responsibility.",
                    rule_id=self.definition.rule_id,
                ),
                EvidenceChainStep(
                    step_order=4,
                    step_kind="unknown_gap",
                    statement="; ".join(missing),
                ),
            ]

            alternatives = [
                AlternativeHypothesisItem(
                    hypothesis_id="alt-symbol-design",
                    title="Missing Input Guard or Concentrated Complexity Inside Shared Symbol",
                    description=f"Multiple findings inside '{ent.display_name}' reflect a common unsafe pattern or missing boundary check.",
                    supporting_evidence_ids=[ev.id for ev in actionable_evs],
                    contradicting_evidence_ids=[c[0].id for c in contradicting],
                    relative_support="stronger" if not mixed_cats else "plausible",
                    distinguishing_evidence_needed="Verify whether one refactor/guard resolves all reported lines.",
                ),
                AlternativeHypothesisItem(
                    hypothesis_id="alt-coincidental-lines",
                    title="Unrelated Line-Level Issues Inside a Large Function/Class",
                    description="Findings belong to distinct rule categories or separate branches sharing only function boundaries.",
                    supporting_evidence_ids=[ev.id for ev in actionable_evs],
                    contradicting_evidence_ids=[],
                    relative_support="plausible" if mixed_cats else "weaker",
                    distinguishing_evidence_needed="Inspect AST sub-blocks and variable def-use chains.",
                ),
            ]

            hyp_edges = [
                CausalGraphEdge(
                    source_node_id=f"entity:{ent.id}",
                    target_node_id=f"evidence:{actionable_evs[0].id}",
                    relationship_class=CausalGraphRelationshipClass.HYPOTHESIZED_CAUSAL,
                    relationship_type="shared_symbol_defect_hypothesis",
                    description=f"Hypothesis: defects within '{ent.display_name}' stem from concentrated symbol flaw.",
                    supporting_evidence_ids=[ev.id for ev in actionable_evs],
                    contradicting_evidence_ids=[c[0].id for c in contradicting],
                )
            ]

            draft = _assemble_candidate(
                ctx=ctx,
                rule=self.definition,
                anchor_key=f"rca-sym:{corr.correlation_key[:24]}",
                title=f"Shared Symbol Hypothesis: {ent.display_name}",
                description=corr.explanation,
                reasoning_summary=(
                    f"{indep_actionable} independent findings co-occur inside verified symbol '{ent.display_name}'; "
                    + ("mixed rule categories preserve plausible independent-defect alternative." if mixed_cats else "consistent rule category suggests plausible shared guard/pattern issue.")
                ),
                corr_groups=[corr],
                supporting=supporting,
                contradicting=contradicting,
                relationship_tier="verified_symbol_and_structure",
                seed_entity_ids=[ent.id],
                hypothesized_edges=hyp_edges,
                evidence_chain=chain,
                alternatives=alternatives,
                missing_evidence=missing,
            )
            if draft is not None:
                candidates.append(draft)
        return candidates


class CrossEngineFailureRCARule(RootCauseRule):
    """RCA-RULE-D: Investigate cross-engine correlations linked by verified internal edges or health runs."""

    definition = RootCauseRuleDefinition(
        rule_id="RCA-RULE-D",
        rule_version="1.0.0",
        name="Cross-Engine Structural Chain Investigation",
        description=(
            "Evaluates cross-engine correlations connected via verified internal import edges or explicit "
            "Health contributing_runs provenance without equating engine agreement count to causal certainty."
        ),
        candidate_type=RootCauseCandidateType.CROSS_ENGINE_FAILURE_CHAIN,
        supported_evidence_categories=[c.value for c in EvidenceCategory],
        required_relationship_conditions=[
            "CorrelationGroup is cross_engine backed by verified internal_edges or contributing_runs.",
        ],
        supporting_evidence_requirements=[
            ">= 2 distinct SourceEngines with verified provenance.",
        ],
        contradicting_evidence_conditions=[
            "Codebase Health dimension contradicts systemic severity claim.",
        ],
        confidence_method=RootCauseConfidenceService.METHOD_NAME,
        max_confidence=0.78,
        limitations_template=(
            "Agreement across multiple engines establishes verified provenance or import-edge connection, "
            "not proof of runtime failure propagation between modules."
        ),
    )

    def evaluate(self, ctx: RCAEvaluationContext) -> List[RootCauseCandidateDraft]:
        candidates: List[RootCauseCandidateDraft] = []
        for cid in sorted(ctx.correlations_by_id.keys()):
            corr = ctx.correlations_by_id[cid]
            if corr.correlation_type != CorrelationType.CROSS_ENGINE:
                continue

            supporting: List[Tuple[NormalizedEvidenceContract, Optional[str], RootCauseEvidenceRole, str]] = []
            seed_entities: Set[str] = set()
            for m in corr.memberships:
                ev = ctx.evidence_by_id.get(m.evidence_id)
                if ev is None:
                    continue
                seed_entities.add(m.entity_id)
                role = (
                    RootCauseEvidenceRole.VERIFICATION
                    if ev.evidence_category == EvidenceCategory.HEALTH_OBSERVATION
                    else RootCauseEvidenceRole.PRIMARY_SUPPORT
                )
                supporting.append((ev, m.entity_id, role, m.relationship_explanation))

            contradicting = _collect_contradicting_evidence(
                ctx=ctx,
                supporting_evs=[s[0] for s in supporting],
                dimension_keys=["security_posture", "architectural_health"],
            )
            missing = [
                "End-to-end call-chain / taint flow verifying upstream module defect triggers downstream finding."
            ]
            is_edge = any(m.relationship_role.value == "internal_edge_linked" for m in corr.memberships)
            rel_tier = "verified_import_edge" if is_edge else "verified_provenance_run"

            chain = [
                EvidenceChainStep(
                    step_order=1,
                    step_kind="verified_structure",
                    statement=corr.explanation,
                    entity_ids=sorted(seed_entities),
                ),
                EvidenceChainStep(
                    step_order=2,
                    step_kind="inferred_hypothesis",
                    statement="Connected cross-engine symptoms may reflect an upstream interface or security control weakness across linked modules.",
                    rule_id=self.definition.rule_id,
                ),
                EvidenceChainStep(
                    step_order=3,
                    step_kind="unknown_gap",
                    statement=missing[0],
                ),
            ]
            alternatives = [
                AlternativeHypothesisItem(
                    hypothesis_id="alt-cross-upstream",
                    title="Connected Structural / Multi-Pillar Weakness Across Linked Modules",
                    description="Findings across linked modules share a structural boundary or health-assessed run context.",
                    supporting_evidence_ids=[s[0].id for s in supporting],
                    contradicting_evidence_ids=[c[0].id for c in contradicting],
                    relative_support="plausible",
                    distinguishing_evidence_needed="Verify runtime call chain across internal import boundary.",
                ),
                AlternativeHypothesisItem(
                    hypothesis_id="alt-independent-pillars",
                    title="Independent Findings Evaluated in the Same Snapshot",
                    description="Different engines analyzed overlapping files cleanly without one defect causing the other.",
                    supporting_evidence_ids=[],
                    contradicting_evidence_ids=[],
                    relative_support="plausible",
                    distinguishing_evidence_needed="Inspect whether remediating one finding eliminates symptoms in the paired engine.",
                ),
            ]

            hyp_edges = []
            if len(seed_entities) >= 2:
                ents = sorted(seed_entities)
                hyp_edges.append(
                    CausalGraphEdge(
                        source_node_id=f"entity:{ents[0]}",
                        target_node_id=f"entity:{ents[1]}",
                        relationship_class=CausalGraphRelationshipClass.HYPOTHESIZED_CAUSAL,
                        relationship_type="cross_module_causal_hypothesis",
                        description="Hypothesis: connected findings across linked entities may share upstream design weakness.",
                        supporting_evidence_ids=[s[0].id for s in supporting],
                        contradicting_evidence_ids=[c[0].id for c in contradicting],
                    )
                )

            draft = _assemble_candidate(
                ctx=ctx,
                rule=self.definition,
                anchor_key=f"rca-cross:{corr.correlation_key[:24]}",
                title=f"Cross-Engine Chain Hypothesis: {corr.title}",
                description=corr.explanation,
                reasoning_summary=corr.explanation,
                corr_groups=[corr],
                supporting=supporting,
                contradicting=contradicting,
                relationship_tier=rel_tier,
                seed_entity_ids=seed_entities,
                hypothesized_edges=hyp_edges,
                evidence_chain=chain,
                alternatives=alternatives,
                missing_evidence=missing,
            )
            if draft is not None:
                candidates.append(draft)
        return candidates


class EvidenceGapRCARule(RootCauseRule):
    """RCA-RULE-E: Flag contextual correlations & evidence-starved clusters cleanly without claiming causality."""

    definition = RootCauseRuleDefinition(
        rule_id="RCA-RULE-E",
        rule_version="1.0.0",
        name="Evidence Gap & Unproven Correlation Investigation",
        description=(
            "Evaluates contextual co-location correlations or incomplete evidence chains where "
            "a responsible root cause cannot be established without missing verification data."
        ),
        candidate_type=RootCauseCandidateType.EVIDENCE_GAP,
        supported_evidence_categories=[c.value for c in EvidenceCategory],
        required_relationship_conditions=[
            "CorrelationGroup is contextual_file_association OR provenance/structural verification is incomplete.",
        ],
        supporting_evidence_requirements=[
            "Verified co-located file evidence clearly marked contextual.",
        ],
        contradicting_evidence_conditions=[
            "No symbol overlap, import edge, or structural bond connects the observations.",
        ],
        confidence_method=RootCauseConfidenceService.METHOD_NAME,
        max_confidence=0.35,
        limitations_template=(
            "Cannot establish causality: findings share only file proximity or lack verified "
            "structural edges. Explicitly enumerates missing evidence required for root-cause attribution."
        ),
    )

    def evaluate(self, ctx: RCAEvaluationContext) -> List[RootCauseCandidateDraft]:
        candidates: List[RootCauseCandidateDraft] = []
        for cid in sorted(ctx.correlations_by_id.keys()):
            corr = ctx.correlations_by_id[cid]
            if not corr.is_contextual and corr.correlation_type != CorrelationType.CONTEXTUAL_FILE_ASSOCIATION:
                continue

            supporting: List[Tuple[NormalizedEvidenceContract, Optional[str], RootCauseEvidenceRole, str]] = []
            seed_entities: Set[str] = set()
            for m in corr.memberships:
                ev = ctx.evidence_by_id.get(m.evidence_id)
                if ev is None:
                    continue
                seed_entities.add(m.entity_id)
                supporting.append((ev, m.entity_id, RootCauseEvidenceRole.CONTEXTUAL, m.relationship_explanation))

            missing = [
                "Indexed AST symbol span overlapping the correlated findings.",
                "Verified intra-file dataflow or control-flow edge linking finding coordinates.",
                "Verified architectural or dependency edge explaining cross-finding coupling.",
            ]
            if ctx.rejected_evidence_count > 0:
                missing.append(
                    f"Verified provenance for {ctx.rejected_evidence_count} rejected/unverified evidence record(s)."
                )

            chain = [
                EvidenceChainStep(
                    step_order=1,
                    step_kind="observed",
                    statement=f"Multiple findings appear in the same file context ({corr.title}).",
                    evidence_ids=[s[0].id for s in supporting],
                ),
                EvidenceChainStep(
                    step_order=2,
                    step_kind="unknown_gap",
                    statement="No verified symbol containment, import edge, or cycle links these findings causally.",
                ),
            ]
            alternatives = [
                AlternativeHypothesisItem(
                    hypothesis_id="alt-gap-independent",
                    title="Co-Located Independent Defects (Insufficient Evidence for Shared Cause)",
                    description="Findings share only a file path and likely require independent investigation.",
                    supporting_evidence_ids=[s[0].id for s in supporting],
                    contradicting_evidence_ids=[],
                    relative_support="insufficient_evidence",
                    distinguishing_evidence_needed="Re-run code indexing & static/architecture analysis or inspect AST blocks.",
                )
            ]

            draft = _assemble_candidate(
                ctx=ctx,
                rule=self.definition,
                anchor_key=f"rca-gap:{corr.correlation_key[:24]}",
                title=f"Insufficient Causal Evidence: {corr.title}",
                description=corr.explanation,
                reasoning_summary=(
                    "Contextual correlation only: co-location within one file is insufficient to establish "
                    "a root cause without symbol span, import, or dataflow verification."
                ),
                corr_groups=[corr],
                supporting=supporting,
                contradicting=[],
                relationship_tier="insufficient_gap",
                seed_entity_ids=seed_entities,
                hypothesized_edges=[],
                evidence_chain=chain,
                alternatives=alternatives,
                missing_evidence=missing,
                force_status=RootCauseStatus.PROPOSED,
                metadata={"is_evidence_gap": True},
            )
            if draft is not None:
                candidates.append(draft)
        return candidates


class RootCauseRuleRegistry:
    """Central registry managing deterministic Phase 5.3 RCA investigation rules."""

    def __init__(self, rules: Optional[Iterable[RootCauseRule]] = None) -> None:
        self._rules: Dict[str, RootCauseRule] = {}
        for rule in rules or ():
            self.register(rule)

    def register(self, rule: RootCauseRule) -> None:
        self._rules[rule.definition.rule_id] = rule

    def get(self, rule_id: str) -> Optional[RootCauseRule]:
        return self._rules.get(rule_id)

    def list_definitions(self) -> List[RootCauseRuleDefinition]:
        return [self._rules[k].definition for k in sorted(self._rules.keys())]

    def evaluate_all(
        self,
        ctx: RCAEvaluationContext,
        *,
        rule_ids: Optional[Sequence[str]] = None,
    ) -> Tuple[List[str], List[RootCauseCandidateDraft]]:
        selected_ids = sorted(rule_ids) if rule_ids else sorted(self._rules.keys())
        evaluated: List[str] = []
        drafts: List[RootCauseCandidateDraft] = []
        for rid in selected_ids:
            rule = self._rules.get(rid)
            if rule is None:
                continue
            evaluated.append(rid)
            drafts.extend(rule.evaluate(ctx))
        return evaluated, drafts


DEFAULT_RCA_RULE_REGISTRY = RootCauseRuleRegistry(
    rules=[
        DependencyOriginRCARule(),
        ArchitecturalDependencyRCARule(),
        SharedSymbolRCARule(),
        CrossEngineFailureRCARule(),
        EvidenceGapRCARule(),
    ]
)
