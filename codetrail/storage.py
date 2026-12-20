from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from codetrail.models import Edge, Node, UnresolvedMarker

DEFAULT_DATA_DIR = ".codetrail"
GRAPH_FILE = "graph.json"


def data_dir(root: Path | str) -> Path:
    return Path(root).resolve() / DEFAULT_DATA_DIR


def graph_path(root: Path | str) -> Path:
    return data_dir(root) / GRAPH_FILE


def save_graph(root: Path | str, payload: dict[str, Any]) -> Path:
    path = graph_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def load_graph(root: Path | str) -> dict[str, Any]:
    path = graph_path(root)
    return json.loads(path.read_text(encoding="utf-8"))


def load_graph_models(
    root: Path | str,
) -> tuple[list[Node], list[Edge], list[UnresolvedMarker], dict[str, Any]]:
    payload = load_graph(root)
    nodes = [Node.model_validate(n) for n in payload.get("nodes", [])]
    edges = [Edge.model_validate(e) for e in payload.get("edges", [])]
    unresolved = [UnresolvedMarker.model_validate(u) for u in payload.get("unresolved", [])]
    return nodes, edges, unresolved, payload
