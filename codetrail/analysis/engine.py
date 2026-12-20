from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from codetrail.analysis.profile import ProjectProfile, detect_profile
from codetrail.analysis.python_extractor import extract_python_file
from codetrail.analysis.scan import scan_repository
from codetrail.models import Edge, Node, UnresolvedMarker


@dataclass
class AnalysisResult:
    root: str
    files_scanned: int
    nodes: list[Node] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)
    unresolved: list[UnresolvedMarker] = field(default_factory=list)
    errors: list[dict[str, str]] = field(default_factory=list)
    profile: ProjectProfile | None = None

    def to_dict(self) -> dict:
        profile = self.profile or ProjectProfile()
        return {
            "root": self.root,
            "files_scanned": self.files_scanned,
            "nodes": [n.model_dump() for n in self.nodes],
            "edges": [e.model_dump() for e in self.edges],
            "unresolved": [u.model_dump() for u in self.unresolved],
            "errors": self.errors,
            "profile": profile.model_dump(),
            "stats": {
                "node_count": len(self.nodes),
                "edge_count": len(self.edges),
                "unresolved_count": len(self.unresolved),
                "error_count": len(self.errors),
            },
        }


def analyze_repository(root: Path | str, *, language: str = "python") -> AnalysisResult:
    root_path = Path(root).resolve()
    scanned = scan_repository(root_path, language=language)
    result = AnalysisResult(
        root=str(root_path),
        files_scanned=len(scanned),
        profile=detect_profile(root_path),
    )

    for sf in scanned:
        try:
            extracted = extract_python_file(root_path, sf.abs_path, role=sf.role)
        except SyntaxError as e:
            result.errors.append(
                {
                    "file": sf.path,
                    "error": f"SyntaxError: {e.msg}",
                    "line": str(e.lineno or ""),
                }
            )
            continue
        except OSError as e:
            result.errors.append({"file": sf.path, "error": f"OSError: {e}", "line": ""})
            continue
        result.nodes.extend(extracted.nodes)
        result.edges.extend(extracted.edges)
        result.unresolved.extend(extracted.unresolved)

    result = _resolve_local_symbols(result)
    return result


def _resolve_local_symbols(result: AnalysisResult) -> AnalysisResult:
    # Index simple names to node IDs for same-repo resolution (best-effort, Python MVP).
    by_simple: dict[str, list[str]] = {}
    by_qual: dict[str, list[str]] = {}
    for node in result.nodes:
        if node.type not in {"function", "class"}:
            continue
        by_simple.setdefault(node.name, []).append(node.id)
        qual = node.id.split("::", 1)[1] if "::" in node.id else node.name
        by_qual.setdefault(qual, []).append(node.id)
        # also index Class.method as method short name and full qual
        if "." in qual:
            by_simple.setdefault(qual.split(".")[-1], []).append(node.id)

    new_edges: list[Edge] = []
    for edge in result.edges:
        if edge.type in {"calls", "inherits"} and edge.target.startswith("symbol::"):
            name = edge.target.removeprefix("symbol::")
            candidates = _pick_targets(name, by_qual, by_simple)
            if len(candidates) == 1:
                new_edges.append(
                    edge.model_copy(
                        update={
                            "target": candidates[0],
                            "evidence": "static",
                            "confidence": 1.0,
                            "reason": f"resolved '{name}' to {candidates[0]}",
                        }
                    )
                )
                continue
            if candidates:
                for candidate in candidates:
                    new_edges.append(
                        edge.model_copy(
                            update={
                                "target": candidate,
                                "evidence": "inferred",
                                "confidence": 0.4,
                                "reason": f"ambiguous local target for '{name}'",
                            }
                        )
                    )
                continue
            marker = UnresolvedMarker(
                node=edge.source,
                file=edge.file,
                line=edge.line,
                reason=f"unresolved {edge.type} reference to '{name}'",
            )
            if marker not in result.unresolved:
                result.unresolved.append(marker)
            continue
        new_edges.append(edge)

    result.edges = new_edges
    result = _resolve_local_imports(result)
    return result


def _pick_targets(
    name: str, by_qual: dict[str, list[str]], by_simple: dict[str, list[str]]
) -> list[str]:
    if name in by_qual:
        return list(dict.fromkeys(by_qual[name]))
    # try last segment for attribute calls like self.foo / module.func
    tail = name.split(".")[-1]
    if tail in by_qual:
        return list(dict.fromkeys(by_qual[tail]))
    return list(dict.fromkeys(by_simple.get(tail, [])))


def _resolve_local_imports(result: AnalysisResult) -> AnalysisResult:
    # Map module names to local file node IDs (best-effort, Python MVP).
    module_to_file: dict[str, str] = {}
    file_modules: dict[str, str] = {}
    for node in result.nodes:
        if node.type not in {"file", "test"} or not node.file.endswith(".py"):
            continue
        mod = _module_name_for_file(node.file)
        module_to_file[mod] = node.id
        file_modules[node.file] = mod
        # also map package __init__ as package module
        if node.file.endswith("/__init__.py"):
            pkg = node.file[: -len("/__init__.py")].replace("/", ".")
            module_to_file[pkg] = node.id

    new_edges: list[Edge] = []
    for edge in result.edges:
        if edge.type != "imports" or not edge.target.startswith("module::"):
            new_edges.append(edge)
            continue
        raw = edge.target.removeprefix("module::")
        resolved = _resolve_module_target(raw, edge.file, module_to_file, file_modules)
        if resolved and resolved != edge.source:
            new_edges.append(
                edge.model_copy(
                    update={
                        "target": resolved,
                        "evidence": "static",
                        "confidence": 1.0,
                        "reason": f"{edge.reason} (resolved to local file)",
                    }
                )
            )
        else:
            new_edges.append(edge)
    result.edges = new_edges
    return result


def _module_name_for_file(file_path: str) -> str:
    p = file_path.replace("\\", "/")
    if p.endswith(".py"):
        p = p[: -len(".py")]
    return p.replace("/", ".")


def _resolve_module_target(
    raw: str,
    source_file: str,
    module_to_file: dict[str, str],
    file_modules: dict[str, str],
) -> str | None:
    if not raw:
        return None
    # Relative import: .foo, ..foo, .
    if raw.startswith("."):
        src_mod = file_modules.get(source_file.replace("\\", "/"))
        if not src_mod:
            return None
        # source module for file foo/bar.py is foo.bar; for __init__.py it's foo
        src_parts = src_mod.split(".")
        if source_file.replace("\\", "/").endswith("/__init__.py"):
            package_parts = src_parts
        else:
            package_parts = src_parts[:-1]
        level = len(raw) - len(raw.lstrip("."))
        remainder = raw[level:]
        # level=1 means current package
        up = level - 1
        if up > len(package_parts):
            return None
        base_parts = package_parts[: len(package_parts) - up] if up else package_parts
        if remainder:
            base_parts = base_parts + [p for p in remainder.split(".") if p]
        candidate = ".".join(base_parts)
    else:
        candidate = raw

    # Try exact module, then progressively strip imported symbol names.
    parts = candidate.split(".")
    for i in range(len(parts), 0, -1):
        probe = ".".join(parts[:i])
        if probe in module_to_file:
            return module_to_file[probe]
    return None
