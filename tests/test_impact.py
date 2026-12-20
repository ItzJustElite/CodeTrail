from codetrail.graph.impact import build_index, collect_related_tests, compute_impact
from codetrail.models import Edge, Node, UnresolvedMarker


def _node(node_id: str, *, type="function", name=None, file="src/app.py", line_start=1, line_end=2):
    return Node(
        id=node_id,
        type=type,
        name=name or node_id.split("::")[-1],
        file=file,
        line_start=line_start,
        line_end=line_end,
        language="python",
    )


def test_impact_tiers_direct_transitive_potential() -> None:
    nodes = [
        _node("src/app.py::target"),
        _node("src/app.py::direct_caller"),
        _node("src/app.py::transitive_caller"),
        _node("src/app.py::potential_caller"),
    ]
    edges = [
        Edge(
            source="src/app.py::direct_caller",
            target="src/app.py::target",
            type="calls",
            evidence="static",
            confidence=1.0,
            file="src/app.py",
            line=10,
            reason="direct static call",
        ),
        Edge(
            source="src/app.py::transitive_caller",
            target="src/app.py::direct_caller",
            type="calls",
            evidence="static",
            confidence=1.0,
            file="src/app.py",
            line=20,
            reason="static call",
        ),
        Edge(
            source="src/app.py::potential_caller",
            target="src/app.py::target",
            type="calls",
            evidence="inferred",
            confidence=0.5,
            file="src/app.py",
            line=30,
            reason="dynamic dispatch",
        ),
    ]
    index = build_index(nodes, edges, [])
    result = compute_impact(index, "src/app.py::target")

    tiers = {a.node_id: a.tier for a in result.affected}
    assert tiers["src/app.py::direct_caller"] == "direct"
    assert tiers["src/app.py::transitive_caller"] == "transitive"
    assert tiers["src/app.py::potential_caller"] == "potential"
    assert any("dynamic dispatch" in r.reason for r in result.review)


def test_collect_related_tests_prefers_static() -> None:
    nodes = [
        _node("src/app.py::target"),
        _node("tests/test_app.py", type="test", name="test_app.py", file="tests/test_app.py"),
        _node(
            "tests/test_app.py::test_calls_target",
            file="tests/test_app.py",
            line_start=5,
            line_end=7,
        ),
    ]
    edges = [
        Edge(
            source="tests/test_app.py::test_calls_target",
            target="src/app.py::target",
            type="calls",
            evidence="static",
            confidence=1.0,
            file="tests/test_app.py",
            line=6,
            reason="test calls target",
        )
    ]
    index = build_index(nodes, edges, [])
    tests = collect_related_tests(index, "src/app.py::target")
    assert tests
    assert tests[0].node_id == "tests/test_app.py::test_calls_target"
    assert tests[0].evidence == "static"


def test_unresolved_marker_is_reported_in_review() -> None:
    nodes = [_node("src/app.py::target")]
    unresolved = [
        UnresolvedMarker(
            node="src/app.py::target",
            file="src/app.py",
            line=9,
            reason="dynamic dispatch",
        )
    ]
    index = build_index(nodes, [], unresolved)
    result = compute_impact(index, "src/app.py::target")
    assert result.review[0].reason == "dynamic dispatch"


def test_impact_marks_affected_nodes_without_static_test_coverage() -> None:
    target = _node("src/app.py::target")
    caller = _node("src/app.py::caller")
    edge = Edge(
        source=caller.id,
        target=target.id,
        type="calls",
        evidence="static",
        confidence=1.0,
        file=caller.file,
        line=3,
        reason="static call",
    )

    result = compute_impact(build_index([target, caller], [edge], []), target.id)

    assert result.untested == [caller.id]


def test_static_test_coverage_follows_helper_calls() -> None:
    target = _node("src/app.py::target")
    helper = _node("src/app.py::helper")
    test = _node(
        "tests/test_app.py::test_target",
        file="tests/test_app.py",
        line_start=1,
        line_end=2,
    )
    edges = [
        Edge(
            source=helper.id,
            target=target.id,
            type="calls",
            evidence="static",
            confidence=1.0,
            file=helper.file,
            line=3,
            reason="helper calls target",
        ),
        Edge(
            source=test.id,
            target=helper.id,
            type="calls",
            evidence="static",
            confidence=1.0,
            file=test.file,
            line=2,
            reason="test calls helper",
        ),
    ]

    result = compute_impact(build_index([target, helper, test], edges, []), target.id)

    assert result.untested == []


def test_impact_keeps_strongest_shortest_path_without_revisiting_weaker_paths() -> None:
    target = _node("src/app.py::target")
    middle = _node("src/app.py::middle")
    longer = _node("src/app.py::longer")
    source = _node("src/app.py::source")
    edges = [
        Edge(
            source=middle.id,
            target=target.id,
            type="calls",
            evidence="static",
            confidence=1.0,
            file=middle.file,
            line=3,
            reason="static call",
        ),
        Edge(
            source=longer.id,
            target=target.id,
            type="calls",
            evidence="static",
            confidence=1.0,
            file=longer.file,
            line=4,
            reason="static call",
        ),
        Edge(
            source=source.id,
            target=middle.id,
            type="calls",
            evidence="static",
            confidence=1.0,
            file=source.file,
            line=5,
            reason="static call",
        ),
        Edge(
            source=source.id,
            target=longer.id,
            type="calls",
            evidence="inferred",
            confidence=0.4,
            file=source.file,
            line=6,
            reason="ambiguous call",
        ),
        Edge(
            source=source.id,
            target=target.id,
            type="calls",
            evidence="inferred",
            confidence=0.4,
            file=source.file,
            line=7,
            reason="ambiguous call",
        ),
    ]

    result = compute_impact(build_index([target, middle, longer, source], edges, []), target.id)
    source_impact = next(item for item in result.affected if item.node_id == source.id)

    assert source_impact.tier == "transitive"
    assert source_impact.path == [target.id, middle.id, source.id]
    assert source_impact.evidence_path == ["static", "static"]
