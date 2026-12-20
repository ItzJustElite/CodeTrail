from __future__ import annotations

import io
import zipfile
from pathlib import Path

from codetrail.analysis.diff import (
    collect_changed_impacts,
    map_ranges_to_nodes,
    parse_name_status,
    parse_unified_diff,
)
from codetrail.analysis.engine import analyze_repository
from codetrail.analysis.profile import detect_profile
from codetrail.analysis.scan import scan_repository
from codetrail.graph.impact import build_index, compute_impact
from codetrail.ingestion import ingest_repository


def test_parse_unified_diff_and_map_ranges(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "pkg" / "a.py").write_text(
        "def target():\n    return 1\n\n\ndef caller():\n    return target()\n",
        encoding="utf-8",
    )
    result = analyze_repository(tmp_path)
    index = build_index(result.nodes, result.edges, result.unresolved)

    diff = """diff --git a/pkg/a.py b/pkg/a.py
index 1111111..2222222 100644
--- a/pkg/a.py
+++ b/pkg/a.py
@@ -1,2 +1,3 @@
 def target():
+    # changed
     return 1
"""
    ranges = parse_unified_diff(diff)
    assert ranges
    assert ranges[0].path == "pkg/a.py"
    changed = map_ranges_to_nodes(index, ranges)
    names = {c.name for c in changed}
    assert "target" in names

    impacts = collect_changed_impacts(index, changed)
    assert any(sym.name == "target" for sym, _ in impacts)


def test_parse_name_status_rename_only() -> None:
    status = "R100\told_pkg/old_name.py\tpkg/new_name.py\n"
    renames = parse_name_status(status)
    assert len(renames) == 1
    assert renames[0].old_path == "old_pkg/old_name.py"
    assert renames[0].new_path == "pkg/new_name.py"
    assert renames[0].score == 100


def test_profile_detects_python_fastapi_and_entrypoint(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        """
[project]
name = "demo"
version = "0.1.0"
dependencies = ["fastapi>=0.100.0"]
""".strip(),
        encoding="utf-8",
    )
    (tmp_path / "main.py").write_text(
        "from fastapi import FastAPI\napp = FastAPI()\n\ndef main():\n    return 'ok'\n",
        encoding="utf-8",
    )
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    profile = detect_profile(tmp_path)
    assert "python" in profile.languages
    assert "fastapi" in profile.frameworks
    assert "main.py" in profile.entrypoints or any("main.py" in e for e in profile.entrypoints)
    assert "pkg" in profile.modules


def test_endpoint_extraction_fastapi(tmp_path: Path) -> None:
    (tmp_path / "api.py").write_text(
        """
from fastapi import FastAPI
app = FastAPI()

@app.get('/health')
def health():
    return {'ok': True}
""".lstrip(),
        encoding="utf-8",
    )
    result = analyze_repository(tmp_path)
    endpoints = [n for n in result.nodes if n.type == "endpoint"]
    assert endpoints
    ep = next(e for e in endpoints if e.name == "GET /health")
    assert ep.metadata.get("path") == "/health"
    assert ep.metadata.get("method") == "GET"
    handles = [e for e in result.edges if e.type == "handles" and e.source == ep.id]
    assert handles
    assert handles[0].evidence == "static"
    target = next(n for n in result.nodes if n.id == handles[0].target)
    assert target.name == "health"


def test_ingest_local_and_zip(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    (src / "a.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    local = ingest_repository(str(src))
    assert local.resolve() == src.resolve()

    zip_path = tmp_path / "repo.zip"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("repo/main.py", "def main():\n    return 1\n")
    zip_path.write_bytes(buf.getvalue())
    dest = tmp_path / "dest"
    extracted = ingest_repository(str(zip_path), destination_root=dest)
    assert extracted.exists()
    assert (extracted / "main.py").exists() or any(
        p.name == "main.py" for p in extracted.rglob("*.py")
    )


def test_ingest_rejects_zip_traversal(tmp_path: Path) -> None:
    zip_path = tmp_path / "bad.zip"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("../evil.py", "print('x')")
    zip_path.write_bytes(buf.getvalue())
    try:
        ingest_repository(str(zip_path), destination_root=tmp_path / "dest")
    except Exception as e:
        assert "traversal" in str(e).lower() or "unsafe" in str(e).lower()
    else:
        raise AssertionError("unsafe zip should have been rejected")


def test_unresolved_calls_are_reported_for_matching_impact_targets(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text(
        'def target():\n    return 1\n\n'
        'def caller(value):\n    return getattr(value, "target")()\n\n'
        "def missing():\n    return not_in_repository()\n",
        encoding="utf-8",
    )

    result = analyze_repository(tmp_path)
    target = next(node for node in result.nodes if node.name == "target")
    caller = next(node for node in result.nodes if node.name == "caller")
    unresolved_reasons = [marker.reason for marker in result.unresolved]

    target_markers = [
        marker
        for marker in result.unresolved
        if marker.node == caller.id and "'target'" in marker.reason
    ]
    assert len(target_markers) == 1
    assert any("'not_in_repository'" in reason for reason in unresolved_reasons)
    assert not any(edge.target == "symbol::not_in_repository" for edge in result.edges)

    impact = compute_impact(build_index(result.nodes, result.edges, result.unresolved), target.id)
    assert any(marker.node == caller.id for marker in impact.review)


def test_ambiguous_local_calls_remain_inferred_edges(tmp_path: Path) -> None:
    (tmp_path / "first.py").write_text("def helper():\n    return 1\n", encoding="utf-8")
    (tmp_path / "second.py").write_text("def helper():\n    return 2\n", encoding="utf-8")
    (tmp_path / "caller.py").write_text(
        "def caller():\n    return helper()\n",
        encoding="utf-8",
    )

    result = analyze_repository(tmp_path)
    caller = next(node for node in result.nodes if node.name == "caller")
    inferred = [
        edge
        for edge in result.edges
        if edge.source == caller.id and edge.type == "calls" and edge.evidence == "inferred"
    ]

    assert len(inferred) == 2
    assert all(not edge.target.startswith("symbol::") for edge in inferred)


def test_scan_classifies_vendor_generated_and_nested_test_files(tmp_path: Path) -> None:
    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor" / "lib.py").write_text("def external():\n    return 1\n", encoding="utf-8")
    (tmp_path / "generated").mkdir()
    (tmp_path / "generated" / "schema_pb2.py").write_text(
        "def generated():\n    return 1\n", encoding="utf-8"
    )
    (tmp_path / "src" / "tests").mkdir(parents=True)
    (tmp_path / "src" / "tests" / "test_api.py").write_text(
        "def test_endpoint():\n    return True\n", encoding="utf-8"
    )

    roles = {scanned.path: scanned.role for scanned in scan_repository(tmp_path)}

    assert roles == {
        "generated/schema_pb2.py": "generated",
        "src/tests/test_api.py": "test",
        "vendor/lib.py": "vendor",
    }
