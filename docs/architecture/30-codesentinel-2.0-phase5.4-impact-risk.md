# CodeSentinel AI 2.0 — Phase 5.4: Impact Analysis & Risk Prioritization Engine

**Status:** Implemented  
**Phase:** 5.4  
**Design Identity:** Obsidian Sentinel — High-Precision Engineering Console

---

## 1. Architectural Separation: Impact vs. Risk

Phase 5.4 extends CodeSentinel AI 2.0 cleanly beyond Phase 5.1 (Normalized Entities & Evidence), Phase 5.2 (Cross-Engine Correlations), and Phase 5.3 (Root Cause Analysis) by strictly separating two distinct engineering decisions:

1. **Impact Analysis (`impact_propagation_v1.0.0`):** Estimates potential blast radius and structural reachability along verified dependencies, architecture cycles, and symbol containment edges without equating reachability with confirmed defect presence.
2. **Risk Prioritization (`risk_policy_v1.0.0`):** Ranks root causes deterministically by combining verified severity, deduplicated blast radius, structural reachability, epistemic verification posture, contradiction penalties, and uncertainty gaps—keeping **Risk Magnitude & Tier** strictly separate from **Epistemic Confidence**.

---

## 2. Database Schema & Migration (`0015_2_0_phase5_4`)

- **`impact_analyses`** (`backend/app/models/impact_risk.py`):
  - Snapshot-isolated aggregate per `(repository_id, snapshot_id, impact_key)` with CASCADE deletion on `RootCauseCandidate`.
  - Tracks `primary_classification` (`direct`, `indirect`, `contextual`, `unknown`), node/type counts, `max_propagation_depth`, `evidence_coverage_ratio`, `path_reliability_score`, `blast_radius_summary_json`, and `impact_paths_json`.
- **`impact_nodes`** (`backend/app/models/impact_risk.py`):
  - Relational node table uniquely constrained on `(impact_analysis_id, node_key)` enabling SQL-indexed filtering by `entity_type` and `impact_classification`.
- **`risk_assessments`** (`backend/app/models/impact_risk.py`):
  - Snapshot-isolated deterministic risk record per `(repository_id, snapshot_id, risk_key)` storing `risk_tier`, `risk_magnitude_score` (nullable when `unassessed`), `risk_confidence_score`, `confidence_tier`, `priority_rank`, `priority_score`, `contributing_factors_json`, `missing_information_json`, and `methodology_version`.

---

## 3. Impact Propagation Rules (`impact_propagation.py`)

Bounded BFS (`DEFAULT_MAX_IMPACT_DEPTH = 3`, `DEFAULT_MAX_IMPACT_NODES = 100`, `DEFAULT_MAX_IMPACT_PATHS = 80`) with cycle detection and duplicate-path elimination:

| Relationship Class | Origin & Propagation Rule |
| :--- | :--- |
| `verified_relationship` | `ArchitectureRun` AST `internal_edges` (reverse consumer propagation), `external_edges` (`dependency_imported_by`), `cycles` (`architectural_cycle_peer`), and `FILE <-> MODULE <-> SYMBOL` containment. |
| `evidence_supported` | Normalized Phase 5.1 entity links and manifest declarations (`declared_in_manifest`, non-transitive). |
| `inferred_impact` | Bounded depth-1 fallback inferences never promoted to verified classification. |
| `unknown_relationship` | Contextual/evidence-gap candidates (`RCA-RULE-E`) are strictly confined to `contextual`/`unknown` nodes and never propagate dependency blast radius. |

---

## 4. Risk Scoring & Prioritization Methodology (`risk_policy.py`, `risk_policy_v1.0.0`)

1. **Deduplication:** Collapses parallel correlated findings using `dedup_evidence_signature` before evaluating severity or penalties.
2. **Weighted Known Factors (`known_weight_sum` max `1.00`):**
   - `source_severity` (`0.30`): `critical=1.0`, `high=0.78`, `medium=0.52`, `low=0.25`, `info=0.10` (missing -> unknown).
   - `impact_magnitude` (`0.25`): saturating function of `direct_entity_count + 0.5 * indirect_entity_count` (missing impact or contextual-only -> unknown).
   - `dependency_reachability` (`0.15`): verified import edge (`0.85`), cycle/structural (`0.65`), cross-engine (`0.55–0.75`), symbol cluster (`0.50`), manifest-only (`0.35`).
   - `security_exposure_signal` (`0.10`): bounded `0.55` only when CVE/security advisory signal exists; runtime exploitability is never assumed.
   - `rca_evidence_strength` (`0.20`): mean of verification posture and RCA confidence.
3. **Penalties:** Independent contradicting evidence (`-0.12` each, cap `-0.36`) and plausible competing hypotheses (`-0.05`).
4. **Tier Boundaries:**
   - `unassessed`: insufficient evidence gap or missing both severity and impact (`risk_magnitude_score = None`).
   - `critical`: magnitude `>= 0.76`, source severity `>= high`, and verification is `independently_verified` or `evidence_supported` (not contradicted).
   - `high`: magnitude `>= 0.58`; `medium`: `>= 0.36`; `low`: `< 0.36`.
5. **Deterministic Priority Ordering:** Tier -> Verification Posture -> Magnitude -> Risk Confidence -> Candidate ID.

---

## 5. Orchestration, REST APIs & Frontend Integration

- **Orchestrator (`orchestrator.py`):** `_materialize_domain_and_correlations` runs Phases `5.1 -> 5.2 -> 5.3 -> 5.4` before terminal run commit, isolating Phase 5.4 failures so Phase 5.1–5.3 results are never lost.
- **Read-Only REST APIs (`/api/v1`):**
  - `GET /repositories/{repository_id}/snapshots/{snapshot_id}/impact`
  - `GET /repositories/{repository_id}/snapshots/{snapshot_id}/impact/{impact_id}`
  - `GET /repositories/{repository_id}/snapshots/{snapshot_id}/root-causes/{candidate_id}/impact`
  - `GET /intelligence-runs/{run_id}/impact`
  - `GET /repositories/{repository_id}/snapshots/{snapshot_id}/risks`
  - `GET /repositories/{repository_id}/snapshots/{snapshot_id}/risks/prioritized`
  - `GET /repositories/{repository_id}/snapshots/{snapshot_id}/risks/{risk_id}`
  - `GET /intelligence-runs/{run_id}/risks`
- **Frontend Console:** [ImpactRiskPanel.tsx](file:///C:/Users/Akhil/Projects/CodeSentinalAi/frontend/src/components/intelligence/ImpactRiskPanel.tsx) integrated inside `RepositoryIntelligenceView.tsx` below `RootCausePanel`.
