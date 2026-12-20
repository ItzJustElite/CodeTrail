from __future__ import annotations

from collections import defaultdict, deque
from dataclasses import dataclass

from codetrail.models import (
    Edge,
    EvidenceType,
    ImpactAffected,
    ImpactResult,
    ImpactTestRef,
    Node,
    UnresolvedMarker,
)

TIER_RANK = {"direct": 3, "transitive": 2, "potential": 1}


@dataclass(frozen=True)
class GraphIndex:
    nodes: dict[str, Node]
    outgoing: dict[str, list[Edge]]
    incoming: dict[str, list[Edge]]
    unresolved_by_node: dict[str, list[UnresolvedMarker]]


def build_index(
    nodes: list[Node], edges: list[Edge], unresolved: list[UnresolvedMarker]
) -> GraphIndex:
    nodes_by_id = {n.id: n for n in nodes}
    outgoing: dict[str, list[Edge]] = defaultdict(list)
    incoming: dict[str, list[Edge]] = defaultdict(list)
    unresolved_by_node: dict[str, list[UnresolvedMarker]] = defaultdict(list)
    for edge in edges:
        outgoing[edge.source].append(edge)
        incoming[edge.target].append(edge)
    for marker in unresolved:
        unresolved_by_node[marker.node].append(marker)
    return GraphIndex(
        nodes=nodes_by_id,
        outgoing=dict(outgoing),
        incoming=dict(incoming),
        unresolved_by_node=dict(unresolved_by_node),
    )


def find_target_node(index: GraphIndex, query: str) -> Node | None:
    if query in index.nodes:
        return index.nodes[query]
    q = query.replace("\\", "/")
    # exact file::symbol suffix / name match
    matches: list[Node] = []
    for node in index.nodes.values():
        node_qual = node.id.split("::", 1)[1] if "::" in node.id else ""
        if node.id == q or node.file == q or node.name == q or node_qual == q:
            matches.append(node)
        elif node.id.endswith("::" + q) or node.id.endswith(q):
            matches.append(node)
    if not matches:
        # case-insensitive fallback
        ql = q.lower()
        for node in index.nodes.values():
            if node.name.lower() == ql or node.id.lower().endswith("::" + ql):
                matches.append(node)
    # prefer function/class over file when ambiguous
    if not matches:
        return None
    matches.sort(key=lambda n: (0 if n.type in {"function", "class"} else 1, len(n.id)))
    return matches[0]


def compute_impact(index: GraphIndex, target_id: str) -> ImpactResult:
    result = ImpactResult(target=target_id)

    # Review items directly attached to target.
    result.review.extend(index.unresolved_by_node.get(target_id, []))
    target = index.nodes.get(target_id)
    if target is not None:
        unresolved_references = f"'{target.name}'"
        for markers in index.unresolved_by_node.values():
            for marker in markers:
                if marker.node != target_id and unresolved_references in marker.reason:
                    if marker not in result.review:
                        result.review.append(marker)

    # BFS over reverse dependencies (who points to target).
    # Path is stored as [target, ..., affected] in dependency direction.
    best: dict[str, ImpactAffected] = {}
    queue: deque[tuple[str, list[str], list[EvidenceType]]] = deque()

    for edge in index.incoming.get(target_id, []):
        source_node = index.nodes.get(edge.source)
        if source_node is not None and _is_test_candidate(source_node):
            continue
        queue.append((edge.source, [target_id, edge.source], [edge.evidence]))

    # Also include contained children (target composes child): changing target may affect children.
    for edge in index.outgoing.get(target_id, []):
        if edge.type == "composes":
            queue.append((edge.target, [target_id, edge.target], [edge.evidence]))

    while queue:
        current, path, evidences = queue.popleft()
        if current == target_id:
            continue

        tier = _tier_for_path(evidences, path)
        affected = ImpactAffected(node_id=current, tier=tier, path=path, evidence_path=evidences)
        existing = best.get(current)
        if existing is not None and (
            TIER_RANK[existing.tier] > TIER_RANK[affected.tier]
            or (
                TIER_RANK[existing.tier] == TIER_RANK[affected.tier]
                and len(existing.path) <= len(affected.path)
            )
        ):
            continue
        _keep_best(best, affected)

        # Add unresolved markers on this affected node as review context.
        for marker in index.unresolved_by_node.get(current, []):
            if marker not in result.review:
                result.review.append(marker)

        # Continue traversing dependants of current node (reverse edges).
        for edge in index.incoming.get(current, []):
            nxt = edge.source
            source_node = index.nodes.get(nxt)
            if source_node is not None and _is_test_candidate(source_node):
                continue
            if nxt in path:
                continue
            queue.append((nxt, path + [nxt], evidences + [edge.evidence]))

    # Any inferred edges directly touching target but not yielding a resolved dependant are review.
    for edge in index.incoming.get(target_id, []) + index.outgoing.get(target_id, []):
        if edge.evidence == "inferred":
            marker = UnresolvedMarker(
                node=target_id,
                file=edge.file,
                line=edge.line,
                reason=f"inferred {edge.type} edge: {edge.reason}",
            )
            if marker not in result.review:
                result.review.append(marker)

    result.affected = sorted(
        best.values(),
        key=lambda a: (-TIER_RANK[a.tier], len(a.path), a.node_id),
    )

    # Basic static test linkage: tests that call/import the target or affected nodes.
    result.tests = _collect_tests(index, target_id, {a.node_id for a in result.affected})
    statically_tested = _statically_tested_nodes(index)
    result.untested = [
        item.node_id for item in result.affected if item.node_id not in statically_tested
    ]
    return result


def _tier_for_path(evidences: list[EvidenceType], path: list[str]) -> str:
    # path includes target as first element; hops = len(evidences)
    if any(ev == "inferred" for ev in evidences):
        return "potential"
    if len(evidences) <= 1:
        return "direct"
    return "transitive"


def _keep_best(best: dict[str, ImpactAffected], candidate: ImpactAffected) -> None:
    existing = best.get(candidate.node_id)
    if existing is None or TIER_RANK[candidate.tier] > TIER_RANK[existing.tier]:
        best[candidate.node_id] = candidate
    elif TIER_RANK[candidate.tier] == TIER_RANK[existing.tier] and len(candidate.path) < len(
        existing.path
    ):
        best[candidate.node_id] = candidate


def collect_related_tests(
    index: GraphIndex, target_id: str, affected_ids: set[str] | None = None
) -> list[ImpactTestRef]:
    interesting = {target_id} | set(affected_ids or set())
    tests: dict[str, ImpactTestRef] = {}

    # Candidate test nodes: test files and functions declared in test files.
    candidate_ids = [
        node.id for node in index.nodes.values() if _is_test_candidate(node)
    ]

    # 1) Static/inferred graph links from test nodes to interesting nodes.
    for src in candidate_ids:
        for edge in index.outgoing.get(src, []):
            if edge.target in interesting:
                ref = ImpactTestRef(node_id=src, link_type=edge.type, evidence=edge.evidence)
                _keep_best_test(tests, ref)

    # 2) Naming/location convention fallback (inferred) when no stronger link exists.
    target = index.nodes.get(target_id)
    if target is not None:
        target_stem = target.file.rsplit("/", 1)[-1].removesuffix(".py")
        target_name = target.name.lower()
        for node in index.nodes.values():
            if node.type not in {"test", "function"}:
                continue
            if not (node.file.startswith("tests/") or node.name.startswith("test_")):
                continue
            name = node.name.lower()
            file = node.file.lower()
            if target_stem and (target_stem.lower() in file or target_stem.lower() in name):
                _keep_best_test(
                    tests,
                    ImpactTestRef(
                        node_id=node.id,
                        link_type="name_convention",
                        evidence="inferred",
                    ),
                )
            elif target_name and target_name != "" and target_name in name:
                _keep_best_test(
                    tests,
                    ImpactTestRef(
                        node_id=node.id,
                        link_type="name_convention",
                        evidence="inferred",
                    ),
                )

    return sorted(tests.values(), key=lambda t: (t.evidence != "static", t.node_id, t.link_type))


def _is_test_candidate(node: Node) -> bool:
    path_parts = node.file.replace("\\", "/").lower().split("/")
    is_test_path = "tests" in path_parts
    return (
        node.type == "test"
        or is_test_path
        or (node.type == "function" and node.name.startswith("test"))
    )


def _statically_tested_nodes(index: GraphIndex) -> set[str]:
    tested: set[str] = set()
    test_functions = [
        node.id
        for node in index.nodes.values()
        if node.type == "function"
        and _is_test_candidate(node)
        and node.name.startswith("test")
    ]
    for test_id in test_functions:
        queue = deque([test_id])
        seen = {test_id}
        while queue:
            current = queue.popleft()
            for edge in index.outgoing.get(current, []):
                if edge.type != "calls" or edge.evidence != "static" or edge.target in seen:
                    continue
                seen.add(edge.target)
                tested.add(edge.target)
                queue.append(edge.target)
    return tested


def _keep_best_test(tests: dict[str, ImpactTestRef], ref: ImpactTestRef) -> None:
    prev = tests.get(ref.node_id)
    if prev is None:
        tests[ref.node_id] = ref
        return
    # Prefer static over inferred; prefer direct call/import types over naming convention.
    prev_rank = (
        1 if prev.evidence == "static" else 0,
        0 if prev.link_type == "name_convention" else 1,
    )
    new_rank = (
        1 if ref.evidence == "static" else 0,
        0 if ref.link_type == "name_convention" else 1,
    )
    if new_rank > prev_rank:
        tests[ref.node_id] = ref


def _collect_tests(
    index: GraphIndex, target_id: str, affected_ids: set[str]
) -> list[ImpactTestRef]:
    return collect_related_tests(index, target_id, affected_ids)
