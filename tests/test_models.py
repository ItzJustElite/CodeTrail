from codetrail.models import Edge, ImpactResult, Node


def test_node_and_edge_models_construct() -> None:
    node = Node(
        id="src/app.py::main",
        type="function",
        name="main",
        file="src/app.py",
        line_start=1,
        line_end=3,
        language="python",
    )
    edge = Edge(
        source="src/app.py::main",
        target="src/lib.py::run",
        type="calls",
        evidence="static",
        confidence=1.0,
        file="src/app.py",
        line=2,
        reason="Direct call resolved in AST",
    )
    result = ImpactResult(target=node.id)

    assert node.name == "main"
    assert edge.evidence == "static"
    assert result.target == "src/app.py::main"
