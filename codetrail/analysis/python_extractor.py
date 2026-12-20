from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path

from codetrail.models import Edge, Node, UnresolvedMarker

BUILTIN_CALL_NAMES = {
    "print",
    "len",
    "str",
    "int",
    "float",
    "bool",
    "list",
    "dict",
    "set",
    "tuple",
    "range",
    "enumerate",
    "zip",
    "min",
    "max",
    "sum",
    "sorted",
    "any",
    "all",
    "isinstance",
    "open",
    "super",
    "type",
    "repr",
}

_HTTP_METHOD_DECORATORS = {"get", "post", "put", "delete", "patch", "options", "head"}
_ROUTE_DECORATOR_NAMES = {"route", "api_route", *_HTTP_METHOD_DECORATORS}
_DYNAMIC_ATTRIBUTE_CALLS = {"getattr", "setattr", "hasattr"}


@dataclass
class FileExtraction:
    nodes: list[Node] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)
    unresolved: list[UnresolvedMarker] = field(default_factory=list)


def _node_id(file_path: str, qualname: str | None = None) -> str:
    return f"{file_path}::{qualname}" if qualname else file_path


def _end_line(node: ast.AST) -> int:
    return int(getattr(node, "end_lineno", getattr(node, "lineno", 1)))


def _add_unresolved(out: FileExtraction, marker: UnresolvedMarker) -> None:
    if marker not in out.unresolved:
        out.unresolved.append(marker)


def extract_python_file(repo_root: Path, abs_path: Path, *, role: str = "source") -> FileExtraction:
    repo_root = repo_root.resolve()
    rel = abs_path.resolve().relative_to(repo_root).as_posix()
    source = abs_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=rel)
    out = FileExtraction()

    file_type = "test" if role == "test" else "file"
    out.nodes.append(
        Node(
            id=_node_id(rel),
            type=file_type,
            name=Path(rel).name,
            file=rel,
            line_start=1,
            line_end=max(1, len(source.splitlines())),
            language="python",
            metadata={"role": role},
        )
    )

    # module-level imports (file -> module target as unresolved-or-named edge)
    for stmt in tree.body:
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                target = alias.name
                out.edges.append(
                    Edge(
                        source=_node_id(rel),
                        target=f"module::{target}",
                        type="imports",
                        evidence="static",
                        confidence=1.0,
                        file=rel,
                        line=stmt.lineno,
                        reason=f"import {target}",
                    )
                )
        elif isinstance(stmt, ast.ImportFrom):
            mod = "." * stmt.level + (stmt.module or "")
            for alias in stmt.names:
                target = f"{mod}.{alias.name}" if mod else alias.name
                out.edges.append(
                    Edge(
                        source=_node_id(rel),
                        target=f"module::{target}",
                        type="imports",
                        evidence="static",
                        confidence=1.0,
                        file=rel,
                        line=stmt.lineno,
                        reason=f"from {mod or '.'} import {alias.name}",
                    )
                )

    # symbol defs
    for stmt in tree.body:
        if isinstance(stmt, ast.ClassDef):
            class_id = _node_id(rel, stmt.name)
            out.nodes.append(
                Node(
                    id=class_id,
                    type="class",
                    name=stmt.name,
                    file=rel,
                    line_start=stmt.lineno,
                    line_end=_end_line(stmt),
                    language="python",
                )
            )
            out.edges.append(
                Edge(
                    source=class_id,
                    target=_node_id(rel),
                    type="imports",
                    evidence="static",
                    confidence=1.0,
                    file=rel,
                    line=stmt.lineno,
                    reason="class defined in file",
                )
            )
            for base in stmt.bases:
                base_name = _name_from_expr(base)
                if base_name:
                    out.edges.append(
                        Edge(
                            source=class_id,
                            target=f"symbol::{base_name}",
                            type="inherits",
                            evidence="inferred",
                            confidence=0.6,
                            file=rel,
                            line=getattr(base, "lineno", stmt.lineno),
                            reason=f"base class '{base_name}' not resolved to a file",
                        )
                    )
                else:
                    _add_unresolved(
                        out,
                        UnresolvedMarker(
                            node=class_id,
                            file=rel,
                            line=getattr(base, "lineno", stmt.lineno),
                            reason="unresolvable base class expression",
                        )
                    )
            _extract_functions(stmt.body, rel, class_id, out)
        elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _extract_function(stmt, rel, _node_id(rel), out)

    return out


def _extract_functions(
    body: list[ast.stmt], rel: str, parent_id: str, out: FileExtraction
) -> None:
    for stmt in body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            _extract_function(stmt, rel, parent_id, out)


def _extract_function(
    stmt: ast.FunctionDef | ast.AsyncFunctionDef, rel: str, parent_id: str, out: FileExtraction
) -> None:
    qual = stmt.name if "::" not in parent_id else f"{parent_id.split('::', 1)[1]}.{stmt.name}"
    func_id = _node_id(rel, qual)
    is_method = parent_id != _node_id(rel)
    out.nodes.append(
        Node(
            id=func_id,
            type="function",
            name=stmt.name,
            file=rel,
            line_start=stmt.lineno,
            line_end=_end_line(stmt),
            language="python",
            metadata={
                "kind": "method" if is_method else "function",
                "async": isinstance(stmt, ast.AsyncFunctionDef),
            },
        )
    )
    # containment edge (parent -> function) as 'composes' for now
    out.edges.append(
        Edge(
            source=parent_id,
            target=func_id,
            type="composes",
            evidence="static",
            confidence=1.0,
            file=rel,
            line=stmt.lineno,
            reason="function defined in scope",
        )
    )

    _extract_endpoint_decorators(stmt, rel, func_id, out)

    for call in _collect_calls(stmt):
        name = _name_from_expr(call.func)
        if name is None:
            _add_unresolved(
                out,
                UnresolvedMarker(
                    node=func_id,
                    file=rel,
                    line=getattr(call, "lineno", stmt.lineno),
                    reason="dynamic or unresolvable call expression",
                )
            )
            continue
        if name in _DYNAMIC_ATTRIBUTE_CALLS:
            target_index = 1
            target_name = None
            if len(call.args) > target_index:
                target = call.args[target_index]
                if isinstance(target, ast.Constant) and isinstance(target.value, str):
                    target_name = target.value
            reference = f" to '{target_name}'" if target_name else ""
            _add_unresolved(
                out,
                UnresolvedMarker(
                    node=func_id,
                    file=rel,
                    line=getattr(call, "lineno", stmt.lineno),
                    reason=f"dynamic attribute lookup{reference} via {name}",
                )
            )
            continue
        if name in BUILTIN_CALL_NAMES:
            continue
        out.edges.append(
            Edge(
                source=func_id,
                target=f"symbol::{name}",
                type="calls",
                evidence="inferred",
                confidence=0.5,
                file=rel,
                line=getattr(call, "lineno", stmt.lineno),
                reason=f"call to '{name}' not resolved to a definition",
            )
        )


def _extract_endpoint_decorators(
    stmt: ast.FunctionDef | ast.AsyncFunctionDef,
    rel: str,
    func_id: str,
    out: FileExtraction,
) -> None:
    seen: set[tuple[str, str]] = set()
    for deco in stmt.decorator_list:
        for method, path, framework in _endpoint_specs_from_decorator(deco):
            key = (method, path)
            if key in seen:
                continue
            seen.add(key)
            endpoint_name = f"{method} {path}"
            endpoint_id = _node_id(rel, f"endpoint:{method}:{path}")
            if any(n.id == endpoint_id for n in out.nodes):
                # still ensure edge exists
                pass
            else:
                out.nodes.append(
                    Node(
                        id=endpoint_id,
                        type="endpoint",
                        name=endpoint_name,
                        file=rel,
                        line_start=getattr(deco, "lineno", stmt.lineno),
                        line_end=getattr(deco, "end_lineno", getattr(deco, "lineno", stmt.lineno)),
                        language="python",
                        metadata={"path": path, "method": method, "framework": framework},
                    )
                )
            edge_exists = any(
                e.source == endpoint_id and e.target == func_id and e.type == "handles"
                for e in out.edges
            )
            if edge_exists:
                continue
            out.edges.append(
                Edge(
                    source=endpoint_id,
                    target=func_id,
                    type="handles",
                    evidence="static",
                    confidence=1.0,
                    file=rel,
                    line=getattr(deco, "lineno", stmt.lineno),
                    reason=f"{framework} route handler",
                )
            )


def _endpoint_specs_from_decorator(deco: ast.expr) -> list[tuple[str, str, str]]:
    if not isinstance(deco, ast.Call):
        return []
    func = deco.func
    if not isinstance(func, ast.Attribute):
        return []
    decorator_name = func.attr.lower()
    if decorator_name not in _ROUTE_DECORATOR_NAMES:
        return []

    owner = _name_from_expr(func.value) or ""
    framework = _framework_from_owner(owner)
    path = _extract_route_path(deco)
    if path is None:
        return []

    methods = _extract_route_methods(deco, decorator_name)
    return [(method, path, framework) for method in methods]


def _framework_from_owner(owner: str) -> str:
    owner_l = owner.lower()
    if owner_l == "router" or owner_l.endswith(".router"):
        return "fastapi"
    prefixes = ("app", "router", "bp", "blueprint")
    if owner_l.startswith(prefixes):
        # ambiguous; FastAPI/Flask share patterns.
        return "fastapi/flask"
    return "python-web"


def _extract_route_path(call: ast.Call) -> str | None:
    if call.args:
        first = call.args[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            return first.value
    for kw in call.keywords:
        if kw.arg in {"path", "rule"} and isinstance(kw.value, ast.Constant):
            if isinstance(kw.value.value, str):
                return kw.value.value
    return None


def _extract_route_methods(call: ast.Call, decorator_name: str) -> list[str]:
    if decorator_name in _HTTP_METHOD_DECORATORS:
        return [decorator_name.upper()]

    # route()/api_route() may specify methods=[...]
    for kw in call.keywords:
        if kw.arg == "methods":
            methods = _literal_str_list(kw.value)
            if methods:
                return [m.upper() for m in methods]
    return ["GET"]


def _literal_str_list(node: ast.AST) -> list[str]:
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        out: list[str] = []
        for elt in node.elts:
            if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                out.append(elt.value)
        return out
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    return []


def _collect_calls(node: ast.AST) -> list[ast.Call]:
    calls: list[ast.Call] = []
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            calls.append(child)
    return calls


def _name_from_expr(expr: ast.AST | None) -> str | None:
    if expr is None:
        return None
    if isinstance(expr, ast.Name):
        return expr.id
    if isinstance(expr, ast.Attribute):
        base = _name_from_expr(expr.value)
        return f"{base}.{expr.attr}" if base else expr.attr
    if isinstance(expr, ast.Call):
        return _name_from_expr(expr.func)
    return None
