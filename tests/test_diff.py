from __future__ import annotations

from codetrail.analysis.diff import (
    ChangedRange,
    collect_changed_impacts,
    map_ranges_to_nodes,
    parse_name_status,
    parse_unified_diff,
)
from codetrail.graph.impact import build_index
from codetrail.models import Edge, Node


def _node(node_id: str, *, type="function", name=None, file="pkg/a.py", line_start=1, line_end=2):
    return Node(
        id=node_id,
        type=type,
        name=name or node_id.split("::")[-1],
        file=file,
        line_start=line_start,
        line_end=line_end,
        language="python",
    )


def test_parse_unified_diff_added_modified_deleted() -> None:
    diff = """
diff --git a/pkg/a.py b/pkg/a.py
--- a/pkg/a.py
+++ b/pkg/a.py
@@ -1,0 +2,2 @@
+def added():
+    return 1
@@ -10,2 +12,2 @@
-def old():
-    return 1
+def old():
+    return 2
diff --git a/pkg/old.py b/pkg/old.py
--- a/pkg/old.py
+++ /dev/null
@@ -1,2 +0,0 @@
-def gone():
-    pass
""".lstrip()
    ranges = parse_unified_diff(diff)
    kinds = [(r.path, r.kind) for r in ranges]
    assert ("pkg/a.py", "added") in kinds
    assert ("pkg/a.py", "modified") in kinds
    assert ("pkg/old.py", "deleted") in kinds


def test_parse_name_status_rename() -> None:
    status = "R100\tpkg/old_name.py\tpkg/new_name.py\nM\tpkg/other.py\n"
    renames = parse_name_status(status)
    assert len(renames) == 1
    assert renames[0].old_path == "pkg/old_name.py"
    assert renames[0].new_path == "pkg/new_name.py"
    assert renames[0].score == 100


def test_map_ranges_to_nodes_and_collect_impacts_with_rename() -> None:
    nodes = [
        _node(
            "pkg/new_name.py",
            type="file",
            name="new_name.py",
            file="pkg/new_name.py",
            line_start=1,
            line_end=20,
        ),
        _node("pkg/new_name.py::target", file="pkg/new_name.py", line_start=2, line_end=5),
        _node("pkg/b.py::caller", file="pkg/b.py", line_start=1, line_end=3),
    ]
    edges = [
        Edge(
            source="pkg/b.py::caller",
            target="pkg/new_name.py::target",
            type="calls",
            evidence="static",
            confidence=1.0,
            file="pkg/b.py",
            line=2,
            reason="calls target",
        )
    ]
    index = build_index(nodes, edges, [])
    ranges = [
        ChangedRange(
            path="pkg/new_name.py",
            start=1,
            end=10**9,
            kind="renamed",
            old_path="pkg/old_name.py",
        )
    ]
    changed = map_ranges_to_nodes(index, ranges)

    assert changed
    by_id = {c.node_id: c for c in changed}
    assert "pkg/new_name.py::target" in by_id
    assert by_id["pkg/new_name.py::target"].change_kind == "renamed"
    assert by_id["pkg/new_name.py::target"].old_path == "pkg/old_name.py"

    impacts = collect_changed_impacts(index, changed)
    target_impacts = [i for s, i in impacts if s.node_id == "pkg/new_name.py::target"]
    assert target_impacts
    affected = {a.node_id for a in target_impacts[0].affected}
    assert "pkg/b.py::caller" in affected
