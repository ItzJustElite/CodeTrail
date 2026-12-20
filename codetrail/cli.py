from __future__ import annotations

import argparse
import json
from pathlib import Path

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


def _cmd_analyze(args: argparse.Namespace) -> int:
    target = Path(args.path).resolve()
    result = analyze_repository(target)
    out = save_graph(target, result.to_dict())
    stats = result.to_dict()["stats"]
    if args.format == "json":
        print(json.dumps({"root": result.root, "graph": str(out), **stats}, indent=2))
    else:
        print(f"Analyzed: {result.root}")
        print(f"Files scanned: {result.files_scanned}")
        print(f"Nodes: {stats['node_count']}")
        print(f"Edges: {stats['edge_count']}")
        print(f"Unresolved: {stats['unresolved_count']}")
        print(f"Errors: {stats['error_count']}")
        print(f"Graph saved: {out}")
    return 0


def _cmd_graph(args: argparse.Namespace) -> int:
    root = Path(args.path).resolve()
    try:
        payload = load_graph(root)
    except FileNotFoundError:
        print(f"No graph found. Run `codetrail analyze {root}` first.")
        return 1
    stats = payload.get("stats", {})
    if args.format == "json":
        print(json.dumps({"root": payload.get("root"), **stats}, indent=2))
    else:
        print(f"Graph: {root}")
        print(f"Nodes: {stats.get('node_count', 0)}")
        print(f"Edges: {stats.get('edge_count', 0)}")
        print(f"Unresolved: {stats.get('unresolved_count', 0)}")
    return 0


def _cmd_impact(args: argparse.Namespace) -> int:
    root = Path(args.path).resolve()
    try:
        nodes, edges, unresolved, _payload = load_graph_models(root)
    except FileNotFoundError:
        print(f"No graph found. Run `codetrail analyze {root}` first.")
        return 1
    index = build_index(nodes, edges, unresolved)
    target = find_target_node(index, args.target)
    if target is None:
        print(f"Target not found in graph: {args.target}")
        return 1
    result = compute_impact(index, target.id)
    if args.format == "json":
        print(json.dumps(result.model_dump(), indent=2))
        return 0
    if args.format == "markdown":
        print(render_impact_markdown(index, target, result))
        return 0

    direct = [a for a in result.affected if a.tier == "direct"]
    transitive = [a for a in result.affected if a.tier == "transitive"]
    potential = [a for a in result.affected if a.tier == "potential"]
    print(f"Target   {target.name}  {target.file}:{target.line_start}-{target.line_end}")
    print(
        "Summary  "
        f"{len(direct)} direct, {len(transitive)} transitive, {len(potential)} potential"
    )
    _print_impact_group("DIRECT", direct, index)
    _print_impact_group("TRANSITIVE", transitive, index)
    _print_impact_group("POTENTIAL", potential, index)
    print(f"Tests    {len(result.tests)} statically linked")
    print(f"Untested {len(result.untested)} affected component(s) without static test coverage")
    for node_id in result.untested[:10]:
        node = index.nodes.get(node_id)
        if node:
            print(f"  - {node.name} {node.file}:{node.line_start}")
    print(f"Review   {len(result.review)} item(s)")
    for item in result.review[:10]:
        print(f"  - {item.file}:{item.line} {item.reason}")
    return 0


def _print_impact_group(title: str, items, index) -> None:
    if not items:
        return
    print(f"\n{title} ({len(items)})")
    for item in items[:20]:
        node = index.nodes.get(item.node_id)
        label = node.name if node else item.node_id
        loc = f"{node.file}:{node.line_start}" if node else "?"
        evidences = ",".join(item.evidence_path) if item.evidence_path else "?"
        print(f"  {label:<32} [{evidences}]  {loc}")


def _cmd_tests(args: argparse.Namespace) -> int:
    root = Path(args.path).resolve()
    try:
        nodes, edges, unresolved, _payload = load_graph_models(root)
    except FileNotFoundError:
        print(f"No graph found. Run `codetrail analyze {root}` first.")
        return 1
    index = build_index(nodes, edges, unresolved)
    target = find_target_node(index, args.target)
    if target is None:
        print(f"Target not found in graph: {args.target}")
        return 1

    include_affected = not args.direct_only
    affected_ids: set[str] = set()
    if include_affected:
        impact = compute_impact(index, target.id)
        affected_ids = {a.node_id for a in impact.affected}

    tests = collect_related_tests(index, target.id, affected_ids)
    if args.format == "json":
        print(
            json.dumps(
                {
                    "target": target.id,
                    "include_affected": include_affected,
                    "tests": [t.model_dump() for t in tests],
                },
                indent=2,
            )
        )
        return 0

    print(f"Target  {target.name}  {target.file}:{target.line_start}-{target.line_end}")
    print(f"Tests   {len(tests)} related")
    for t in tests:
        node = index.nodes.get(t.node_id)
        loc = f"{node.file}:{node.line_start}-{node.line_end}" if node else "?"
        name = node.name if node else t.node_id
        print(f"  - {name:<28} [{t.evidence}/{t.link_type}] {loc}")
    if not tests:
        print("  (no statically linked tests found; naming fallback also found none)")
    return 0


def _cmd_explain(args: argparse.Namespace) -> int:
    root = Path(args.path).resolve()
    try:
        nodes, edges, unresolved, _payload = load_graph_models(root)
    except FileNotFoundError:
        print(f"No graph found. Run `codetrail analyze {root}` first.")
        return 1
    index = build_index(nodes, edges, unresolved)
    target = find_target_node(index, args.symbol)
    if target is None:
        print(f"Target not found in graph: {args.symbol}")
        return 1

    impact = compute_impact(index, target.id)
    evidence = _build_explain_evidence(index, target, impact)
    question = args.question or f"Explain what `{target.name}` does and what depends on it."
    prompt = build_explain_prompt(question=question, evidence=evidence)

    if args.evidence_only:
        if args.format == "json":
            print(
                json.dumps(
                    {
                        "target": target.model_dump(),
                        "question": question,
                        "evidence": evidence,
                    },
                    indent=2,
                )
            )
        else:
            print(evidence)
        return 0

    try:
        answer = explain_with_ollama(prompt)
    except OllamaError as e:
        if args.format == "json":
            print(
                json.dumps(
                    {"target": target.model_dump(), "error": str(e), "evidence": evidence},
                    indent=2,
                )
            )
        else:
            print(str(e))
            print("\nTip: set CODETRAIL_OLLAMA_BASE_URL / CODETRAIL_OLLAMA_MODEL if needed.")
            print("You can rerun with --evidence-only to see the grounded graph evidence.")
        return 2

    if args.format == "json":
        print(json.dumps({"target": target.model_dump(), "answer": answer}, indent=2))
    else:
        print(answer)
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run(
        "codetrail.api.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
    )
    return 0


def _cmd_ingest(args: argparse.Namespace) -> int:
    try:
        result = ingest_repository_details(args.source, destination_root=args.dest)
    except IngestionError as e:
        print(str(e))
        return 2
    if args.format == "json":
        print(
            json.dumps(
                {"source": result.source, "kind": result.kind, "root": str(result.root)},
                indent=2,
            )
        )
    else:
        print(str(result.root))
    return 0


def _cmd_profile(args: argparse.Namespace) -> int:
    root = Path(args.path).resolve()
    profile = None
    source = "analyzed"
    try:
        payload = load_graph(root)
        raw = payload.get("profile")
        if isinstance(raw, dict):
            profile = raw
            source = "graph"
    except FileNotFoundError:
        profile = None
    if profile is None:
        profile = detect_profile(root).model_dump()
        source = "filesystem"

    if args.format == "json":
        print(json.dumps({"root": str(root), "source": source, "profile": profile}, indent=2))
    else:
        print(f"Profile: {root} ({source})")
        print(f"Languages:  {', '.join(profile.get('languages', [])) or '-'}")
        print(f"Frameworks: {', '.join(profile.get('frameworks', [])) or '-'}")
        print(f"Entrypoints: {', '.join(profile.get('entrypoints', [])) or '-'}")
        print(f"Modules:    {', '.join(profile.get('modules', [])) or '-'}")
    return 0


def _cmd_pr_impact(args: argparse.Namespace) -> int:
    root = Path(args.path).resolve()
    try:
        nodes, edges, unresolved, _payload = load_graph_models(root)
    except FileNotFoundError:
        print(f"No graph found. Run `codetrail analyze {root}` first.")
        return 1

    try:
        ranges = get_changed_ranges(root, base=args.base, head=args.head, staged=args.staged)
    except RuntimeError as e:
        print(f"Failed to read git diff: {e}")
        return 2

    index = build_index(nodes, edges, unresolved)
    changed = map_ranges_to_nodes(index, ranges)
    impacts = collect_changed_impacts(index, changed)

    payload = {
        "root": str(root),
        "base": args.base,
        "head": args.head,
        "staged": args.staged,
        "changed_ranges": [r.__dict__ for r in ranges],
        "changed_symbols": [s.__dict__ for s in changed],
        "impacts": [
            {"symbol": s.__dict__, "impact": impact.model_dump()} for s, impact in impacts
        ],
    }

    if args.format == "json":
        output = json.dumps(payload, indent=2)
    else:
        output = render_diff_impact_markdown(index, impacts)

    if args.output:
        out_text = output if output.endswith("\n") else output + "\n"
        Path(args.output).write_text(out_text, encoding="utf-8")
    print(output)
    return 0


def _build_explain_evidence(index, target, impact) -> str:
    lines: list[str] = []
    lines.append(
        "Target: "
        f"{target.name} ({target.type}) at {target.file}:{target.line_start}-{target.line_end} "
        f"id={target.id}"
    )
    # direct relationships
    incoming = [e for e in index.incoming.get(target.id, [])[:15]]
    outgoing = [e for e in index.outgoing.get(target.id, [])[:15]]
    if incoming:
        lines.append("Incoming edges:")
        for e in incoming:
            src = index.nodes.get(e.source)
            src_name = src.name if src else e.source
            lines.append(
                f"- {e.type} from {src_name} ({e.source}) [{e.evidence}] "
                f"at {e.file}:{e.line} | {e.reason}"
            )
    if outgoing:
        lines.append("Outgoing edges:")
        for e in outgoing:
            dst = index.nodes.get(e.target)
            dst_name = dst.name if dst else e.target
            lines.append(
                f"- {e.type} to {dst_name} ({e.target}) [{e.evidence}] "
                f"at {e.file}:{e.line} | {e.reason}"
            )
    if impact.affected:
        lines.append("Impact summary:")
        for a in impact.affected[:15]:
            n = index.nodes.get(a.node_id)
            name = n.name if n else a.node_id
            loc = f"{n.file}:{n.line_start}-{n.line_end}" if n else "?"
            lines.append(f"- {a.tier}: {name} ({loc}) path={' -> '.join(a.path)}")
    if impact.review:
        lines.append("Review/unresolved markers:")
        for r in impact.review[:10]:
            lines.append(f"- {r.file}:{r.line} {r.reason}")
    if not incoming and not outgoing and not impact.affected and not impact.review:
        lines.append("No graph relationships found for this symbol.")
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="codetrail", description="CodeTrail CLI (MVP)")
    parser.add_argument("--version", action="version", version=f"codetrail {__version__}")

    sub = parser.add_subparsers(dest="command", required=True)

    p_analyze = sub.add_parser("analyze", help="Analyze a repository and save graph")
    p_analyze.add_argument("path", nargs="?", default=".")
    p_analyze.add_argument("--format", choices=["json", "text"], default="text")
    p_analyze.set_defaults(func=_cmd_analyze)

    p_graph = sub.add_parser("graph", help="Show saved graph summary")
    p_graph.add_argument("path", nargs="?", default=".")
    p_graph.add_argument("--format", choices=["json", "text"], default="text")
    p_graph.set_defaults(func=_cmd_graph)

    p_impact = sub.add_parser("impact", help="Run impact analysis for a symbol/path")
    p_impact.add_argument("target")
    p_impact.add_argument("path", nargs="?", default=".")
    p_impact.add_argument("--format", choices=["json", "text", "markdown"], default="text")
    p_impact.set_defaults(func=_cmd_impact)

    p_tests = sub.add_parser("tests", help="List related tests for a symbol/path")
    p_tests.add_argument("target")
    p_tests.add_argument("path", nargs="?", default=".")
    p_tests.add_argument("--format", choices=["json", "text"], default="text")
    p_tests.add_argument(
        "--direct-only",
        action="store_true",
        help="Only tests linked to the target itself (skip affected dependants)",
    )
    p_tests.set_defaults(func=_cmd_tests)

    p_explain = sub.add_parser(
        "explain", help="Explain a symbol using graph evidence + local Ollama"
    )
    p_explain.add_argument("symbol")
    p_explain.add_argument("path", nargs="?", default=".")
    p_explain.add_argument("--question", help="Specific question to ask about the symbol")
    p_explain.add_argument("--format", choices=["json", "text"], default="text")
    p_explain.add_argument(
        "--evidence-only",
        action="store_true",
        help="Print grounded graph evidence without calling Ollama",
    )
    p_explain.set_defaults(func=_cmd_explain)

    p_serve = sub.add_parser("serve", help="Run local CodeTrail API server (FastAPI)")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8000)
    p_serve.add_argument("--reload", action="store_true")
    p_serve.set_defaults(func=_cmd_serve)

    p_ingest = sub.add_parser("ingest", help="Ingest a local dir, zip, or GitHub repo URL")
    p_ingest.add_argument("source")
    p_ingest.add_argument("--dest", help="Destination root for extracted/cloned sources")
    p_ingest.add_argument("--format", choices=["json", "text"], default="text")
    p_ingest.set_defaults(func=_cmd_ingest)

    p_profile = sub.add_parser("profile", help="Show detected project profile")
    p_profile.add_argument("path", nargs="?", default=".")
    p_profile.add_argument("--format", choices=["json", "text"], default="text")
    p_profile.set_defaults(func=_cmd_profile)

    p_pr = sub.add_parser("pr-impact", help="Map git diff changes to impacted symbols")
    p_pr.add_argument("path", nargs="?", default=".")
    p_pr.add_argument("--base", help="Base git ref/sha")
    p_pr.add_argument("--head", help="Head git ref/sha")
    p_pr.add_argument("--staged", action="store_true", help="Use staged diff")
    p_pr.add_argument("--format", choices=["json", "markdown"], default="markdown")
    p_pr.add_argument("--output", help="Write report to file")
    p_pr.set_defaults(func=_cmd_pr_impact)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
