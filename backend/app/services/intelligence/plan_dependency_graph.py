"""Pure Dependency DAG Validation, Cycle Detection & Wave Ordering Engine (Phase 5.5.3a)."""

from collections import defaultdict
import heapq
from typing import Dict, List, Optional, Sequence, Set, Tuple

from backend.app.services.intelligence.plan_contracts import (
    PLAN_TASK_TYPE_PRIORITY,
    PlanDependencyEdge,
    PlanDependencyType,
    PlanGraphResult,
    PlanTaskDraft,
)


class PlanGraphError(ValueError):
    """Base domain exception raised when a RemediationPlan dependency DAG is invalid."""


class PlanGraphReferenceError(PlanGraphError):
    """Raised on duplicate keys, dangling edges, self-loops, or cross-plan references."""


class PlanGraphCycleError(PlanGraphError):
    """Raised when deterministic DFS detects a directed dependency cycle."""

    def __init__(self, message: str, *, cycle_path: Tuple[str, ...]) -> None:
        super().__init__(message)
        self.cycle_path = cycle_path


class PlanDependencyGraph:
    """Stateless pure DAG validator, topological sorter, and parallel-wave calculator."""

    @classmethod
    def validate_and_order(
        cls,
        tasks: Sequence[PlanTaskDraft],
        edges: Sequence[PlanDependencyEdge],
        *,
        expected_plan_key: Optional[str] = None,
    ) -> PlanGraphResult:
        """Validate task DAG integrity and compute deterministic topological order & parallel waves.

        Does NOT mutate input PlanTaskDraft instances.
        """
        task_by_key: Dict[str, PlanTaskDraft] = {}
        for task in tasks:
            if expected_plan_key is not None and task.plan_key != expected_plan_key:
                raise PlanGraphReferenceError(
                    f"Cross-plan task reference '{task.task_key}' (plan_key={task.plan_key}) "
                    f"rejected for expected plan_key={expected_plan_key}."
                )
            if task.task_key in task_by_key:
                raise PlanGraphReferenceError(
                    f"Duplicate task_key '{task.task_key}' in RemediationPlan graph."
                )
            task_by_key[task.task_key] = task

        # 1. Validate edges (self-loops, duplicates, unresolved/dangling references)
        seen_pairs: Set[Tuple[str, str]] = set()
        validated_edges: List[PlanDependencyEdge] = []
        adj: Dict[str, List[PlanDependencyEdge]] = defaultdict(list)
        all_indegree: Dict[str, int] = {k: 0 for k in task_by_key}
        hard_adj: Dict[str, List[str]] = defaultdict(list)
        hard_indegree: Dict[str, int] = {k: 0 for k in task_by_key}

        sorted_edges = sorted(
            edges,
            key=lambda e: (e.upstream_task_key, e.downstream_task_key, e.dependency_type.value),
        )
        for edge in sorted_edges:
            u = edge.upstream_task_key
            v = edge.downstream_task_key
            if u == v:
                raise PlanGraphReferenceError(
                    f"Self-dependency loop on task_key '{u}'."
                )
            if u not in task_by_key:
                raise PlanGraphReferenceError(
                    f"Dangling upstream_task_key '{u}' in dependency edge to '{v}'."
                )
            if v not in task_by_key:
                raise PlanGraphReferenceError(
                    f"Dangling downstream_task_key '{v}' in dependency edge from '{u}'."
                )
            pair = (u, v)
            if pair in seen_pairs:
                raise PlanGraphReferenceError(
                    f"Duplicate dependency edge from '{u}' to '{v}'."
                )
            seen_pairs.add(pair)
            validated_edges.append(edge)
            adj[u].append(edge)
            all_indegree[v] += 1
            if edge.dependency_type in (
                PlanDependencyType.BLOCKING,
                PlanDependencyType.CONDITIONAL,
            ):
                hard_adj[u].append(v)
                hard_indegree[v] += 1

        # Verify task.depends_on_task_keys contains no dangling or undeclared references
        for task in tasks:
            for dep_key in task.depends_on_task_keys:
                if dep_key == task.task_key:
                    raise PlanGraphReferenceError(
                        f"Task '{task.task_key}' lists itself in depends_on_task_keys."
                    )
                if dep_key not in task_by_key:
                    raise PlanGraphReferenceError(
                        f"Task '{task.task_key}' references unresolved dependency '{dep_key}' in depends_on_task_keys."
                    )
                if (dep_key, task.task_key) not in seen_pairs:
                    raise PlanGraphReferenceError(
                        f"Task '{task.task_key}' declares dependency '{dep_key}' missing from validated edge list."
                    )

        # 2. Three-color DFS cycle detection (WHITE=0, GRAY=1, BLACK=2) in deterministic key order
        cls._detect_cycles_dfs(task_keys=sorted(task_by_key.keys()), adj=adj)

        # 3. Compute parallelizable DAG waves strictly from BLOCKING + CONDITIONAL barriers
        # Soft-ordering edges enforce deterministic sequence without forcing separate parallel waves.
        task_waves: Dict[str, int] = {k: 0 for k in task_by_key}
        hard_q: List[str] = sorted(k for k, deg in hard_indegree.items() if deg == 0)
        hard_deg_work = dict(hard_indegree)
        idx_q = 0
        while idx_q < len(hard_q):
            u = hard_q[idx_q]
            idx_q += 1
            for v in sorted(hard_adj.get(u, ())):
                if task_waves[v] < task_waves[u] + 1:
                    task_waves[v] = task_waves[u] + 1
                hard_deg_work[v] -= 1
                if hard_deg_work[v] == 0:
                    hard_q.append(v)

        # 4. Kahn topological sort across ALL edges using deterministic heap tie-breaker:
        #    (earliest hard DAG wave, canonical task_type priority, stable task_key)
        def _heap_key(tk: str) -> Tuple[int, int, str]:
            t = task_by_key[tk]
            return (
                task_waves[tk],
                PLAN_TASK_TYPE_PRIORITY.get(t.task_type, 999),
                tk,
            )

        ready_heap: List[Tuple[int, int, str]] = [
            _heap_key(k) for k, deg in all_indegree.items() if deg == 0
        ]
        heapq.heapify(ready_heap)
        all_deg_work = dict(all_indegree)
        ordered_keys: List[str] = []

        while ready_heap:
            _, _, u = heapq.heappop(ready_heap)
            ordered_keys.append(u)
            for edge in adj.get(u, ()):
                v = edge.downstream_task_key
                all_deg_work[v] -= 1
                if all_deg_work[v] == 0:
                    heapq.heappush(ready_heap, _heap_key(v))

        if len(ordered_keys) != len(task_by_key):
            # Defensive guard; DFS already raises PlanGraphCycleError cleanly
            raise PlanGraphCycleError(
                "Topological sort failed due to cyclic dependency graph.",
                cycle_path=(),
            )

        # 5. Group parallelizable waves cleanly in deterministic task order
        max_wave = max(task_waves.values(), default=-1)
        parallel_groups: List[Tuple[str, ...]] = []
        ordered_pos = {k: i for i, k in enumerate(ordered_keys)}
        for w in range(max_wave + 1):
            wave_nodes = tuple(
                sorted(
                    (k for k, kw in task_waves.items() if kw == w),
                    key=lambda k: ordered_pos[k],
                )
            )
            if wave_nodes:
                parallel_groups.append(wave_nodes)

        outdegree: Dict[str, int] = {k: len(adj.get(k, ())) for k in task_by_key}
        roots = tuple(k for k in ordered_keys if all_indegree[k] == 0)
        leaves = tuple(k for k in ordered_keys if outdegree[k] == 0)

        edge_counts: Dict[str, int] = {dt.value: 0 for dt in PlanDependencyType}
        for edge in validated_edges:
            edge_counts[edge.dependency_type.value] += 1

        return PlanGraphResult(
            validated_edges=tuple(validated_edges),
            ordered_task_keys=tuple(ordered_keys),
            task_waves=task_waves,
            parallel_groups=tuple(parallel_groups),
            root_task_keys=roots,
            leaf_task_keys=leaves,
            edge_counts_by_type=edge_counts,
            is_acyclic=True,
        )

    @staticmethod
    def _detect_cycles_dfs(
        *,
        task_keys: Sequence[str],
        adj: Dict[str, List[PlanDependencyEdge]],
    ) -> None:
        WHITE, GRAY, BLACK = 0, 1, 2
        color: Dict[str, int] = {k: WHITE for k in task_keys}
        stack: List[str] = []

        def _visit(u: str) -> None:
            color[u] = GRAY
            stack.append(u)
            for edge in adj.get(u, ()):
                v = edge.downstream_task_key
                c = color[v]
                if c == GRAY:
                    cycle_start = stack.index(v)
                    cycle = tuple(stack[cycle_start:] + [v])
                    raise PlanGraphCycleError(
                        f"Directed dependency cycle detected in RemediationPlan graph: {' -> '.join(cycle)}",
                        cycle_path=cycle,
                    )
                if c == WHITE:
                    _visit(v)
            stack.pop()
            color[u] = BLACK

        for root in task_keys:
            if color[root] == WHITE:
                _visit(root)
