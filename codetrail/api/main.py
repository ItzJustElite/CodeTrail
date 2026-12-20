from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from codetrail import __version__
from codetrail.analysis.diff import collect_changed_impacts, get_changed_ranges, map_ranges_to_nodes
from codetrail.analysis.engine import analyze_repository
from codetrail.analysis.profile import detect_profile
from codetrail.graph.impact import (
    build_index,
    collect_related_tests,
    compute_impact,
    find_target_node,
)
from codetrail.ingestion import IngestionError, ingest_repository_details
from codetrail.llm import OllamaError, build_explain_prompt, explain_with_ollama
from codetrail.reporting import render_impact_markdown
from codetrail.reporting_diff import render_diff_impact_markdown
from codetrail.storage import load_graph, load_graph_models, save_graph

app = FastAPI(title="CodeTrail API", version=__version__)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class AnalyzeRequest(BaseModel):
    path: str = "."


class ExplainRequest(BaseModel):
    path: str = "."
    symbol: str
    question: str | None = None
    evidence_only: bool = False


class IngestRequest(BaseModel):
    source: str
    dest: str | None = None


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/version")
def version() -> dict[str, str]:
    return {"version": __version__}


@app.post("/ingest")
def ingest(req: IngestRequest) -> dict:
    try:
        result = ingest_repository_details(req.source, destination_root=req.dest)
    except IngestionError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"source": result.source, "kind": result.kind, "root": str(result.root)}


@app.post("/analyze")
def analyze(req: AnalyzeRequest) -> dict:
    root = Path(req.path).resolve()
    result = analyze_repository(root)
    save_graph(root, result.to_dict())
    return result.to_dict()


@app.get("/graph")
def graph(path: str = Query("."), full: bool = Query(False)) -> dict:
    root = Path(path).resolve()
    try:
        payload = load_graph(root)
    except FileNotFoundError as e:
        raise HTTPException(
            status_code=404, detail=f"No graph found for {root}. Run analyze first."
        ) from e
    if full:
        return payload
    return {
        "root": payload.get("root"),
        "stats": payload.get("stats", {}),
        "files_scanned": payload.get("files_scanned"),
        "profile": payload.get("profile", {}),
        "errors": payload.get("errors", []),
    }


@app.get("/profile")
def profile(path: str = Query(".")) -> dict:
    root = Path(path).resolve()
    try:
        payload = load_graph(root)
        raw = payload.get("profile")
        if isinstance(raw, dict):
            return {"root": str(root), "source": "graph", "profile": raw}
    except FileNotFoundError:
        pass
    return {"root": str(root), "source": "filesystem", "profile": detect_profile(root).model_dump()}


@app.get("/nodes")
def nodes(
    path: str = Query("."),
    q: str | None = Query(None),
    type: str | None = Query(None),
    limit: int = Query(100, ge=1, le=500),
) -> dict:
    root = Path(path).resolve()
    try:
        payload = load_graph(root)
    except FileNotFoundError as e:
        raise HTTPException(
            status_code=404, detail=f"No graph found for {root}. Run analyze first."
        ) from e
    items = payload.get("nodes", [])
    if type:
        items = [n for n in items if n.get("type") == type]
    if q:
        ql = q.lower()
        items = [
            n
            for n in items
            if ql in str(n.get("id", "")).lower()
            or ql in str(n.get("name", "")).lower()
            or ql in str(n.get("file", "")).lower()
        ]
    return {"total": len(items), "items": items[:limit]}


@app.get("/source")
def source(
    path: str = Query("."),
    file: str = Query(..., description="Repo-relative file path"),
    line_start: int = Query(1, ge=1),
    line_end: int | None = Query(None, ge=1),
) -> dict:
    root = Path(path).resolve()
    target = (root / file).resolve()
    if root not in target.parents and target != root:
        raise HTTPException(status_code=400, detail="Invalid file path")
    if not target.exists() or not target.is_file():
        raise HTTPException(status_code=404, detail=f"File not found: {file}")
    try:
        text = target.read_text(encoding="utf-8")
    except UnicodeDecodeError as e:
        raise HTTPException(status_code=415, detail="File is not UTF-8 text") from e
    lines = text.splitlines()
    start = max(1, line_start)
    end = line_end or min(len(lines), start + 200)
    end = max(start, min(end, len(lines) if lines else 1))
    snippet = []
    for i in range(start, end + 1):
        if 1 <= i <= len(lines):
            snippet.append({"line": i, "text": lines[i - 1]})
    return {
        "root": str(root),
        "file": file.replace("\\", "/"),
        "line_start": start,
        "line_end": end,
        "total_lines": len(lines),
        "lines": snippet,
    }


@app.get("/impact")
def impact(
    target: str = Query(...),
    path: str = Query("."),
    format: str = Query("json", pattern="^(json|markdown)$"),
):
    root = Path(path).resolve()
    try:
        nodes, edges, unresolved, _payload = load_graph_models(root)
    except FileNotFoundError as e:
        raise HTTPException(
            status_code=404, detail=f"No graph found for {root}. Run analyze first."
        ) from e
    index = build_index(nodes, edges, unresolved)
    node = find_target_node(index, target)
    if node is None:
        raise HTTPException(status_code=404, detail=f"Target not found: {target}")
    result = compute_impact(index, node.id)
    if format == "markdown":
        return PlainTextResponse(render_impact_markdown(index, node, result))
    return {"target": node.model_dump(), "impact": result.model_dump()}


@app.get("/tests")
def tests(
    target: str = Query(...),
    path: str = Query("."),
    include_affected: bool = Query(True),
) -> dict:
    root = Path(path).resolve()
    try:
        nodes, edges, unresolved, _payload = load_graph_models(root)
    except FileNotFoundError as e:
        raise HTTPException(
            status_code=404, detail=f"No graph found for {root}. Run analyze first."
        ) from e
    index = build_index(nodes, edges, unresolved)
    node = find_target_node(index, target)
    if node is None:
        raise HTTPException(status_code=404, detail=f"Target not found: {target}")
    affected_ids: set[str] = set()
    if include_affected:
        impact_result = compute_impact(index, node.id)
        affected_ids = {a.node_id for a in impact_result.affected}
    related = collect_related_tests(index, node.id, affected_ids)
    return {
        "target": node.model_dump(),
        "include_affected": include_affected,
        "tests": [t.model_dump() for t in related],
    }


@app.get("/pr-impact")
def pr_impact(
    path: str = Query("."),
    base: str | None = Query(None),
    head: str | None = Query(None),
    staged: bool = Query(False),
    format: str = Query("json", pattern="^(json|markdown)$"),
):
    root = Path(path).resolve()
    try:
        nodes, edges, unresolved, _payload = load_graph_models(root)
    except FileNotFoundError as e:
        raise HTTPException(
            status_code=404, detail=f"No graph found for {root}. Run analyze first."
        ) from e
    try:
        ranges = get_changed_ranges(root, base=base, head=head, staged=staged)
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=f"Failed to read git diff: {e}") from e

    index = build_index(nodes, edges, unresolved)
    changed = map_ranges_to_nodes(index, ranges)
    impacts = collect_changed_impacts(index, changed)
    if format == "markdown":
        return PlainTextResponse(render_diff_impact_markdown(index, impacts))
    return {
        "root": str(root),
        "base": base,
        "head": head,
        "staged": staged,
        "changed_ranges": [r.__dict__ for r in ranges],
        "changed_symbols": [s.__dict__ for s in changed],
        "impacts": [{"symbol": s.__dict__, "impact": impact.model_dump()} for s, impact in impacts],
    }


@app.post("/explain")
def explain(req: ExplainRequest) -> dict:
    root = Path(req.path).resolve()
    try:
        nodes, edges, unresolved, _payload = load_graph_models(root)
    except FileNotFoundError as e:
        raise HTTPException(
            status_code=404, detail=f"No graph found for {root}. Run analyze first."
        ) from e
    index = build_index(nodes, edges, unresolved)
    node = find_target_node(index, req.symbol)
    if node is None:
        raise HTTPException(status_code=404, detail=f"Target not found: {req.symbol}")
    impact_result = compute_impact(index, node.id)

    evidence_lines = [
        f"Target: {node.name} ({node.type}) {node.file}:{node.line_start}-{node.line_end}"
    ]
    for e in index.incoming.get(node.id, [])[:20]:
        evidence_lines.append(
            f"IN {e.type} {e.source} -> {e.target} [{e.evidence}] {e.file}:{e.line} ({e.reason})"
        )
    for e in index.outgoing.get(node.id, [])[:20]:
        evidence_lines.append(
            f"OUT {e.type} {e.source} -> {e.target} [{e.evidence}] {e.file}:{e.line} ({e.reason})"
        )
    for a in impact_result.affected[:20]:
        evidence_lines.append(f"AFFECTED {a.tier} {a.node_id} via {' -> '.join(a.path)}")
    for r in impact_result.review[:20]:
        evidence_lines.append(f"REVIEW {r.file}:{r.line} {r.reason}")

    evidence = "\n".join(evidence_lines)
    question = req.question or f"Explain {node.name} and what depends on it."
    prompt = build_explain_prompt(question=question, evidence=evidence)
    if req.evidence_only:
        return {"target": node.model_dump(), "question": question, "evidence": evidence}

    try:
        answer = explain_with_ollama(prompt)
    except OllamaError as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    return {
        "target": node.model_dump(),
        "question": question,
        "answer": answer,
        "evidence": evidence,
    }
