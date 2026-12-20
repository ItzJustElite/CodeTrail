from __future__ import annotations

import os
from urllib.parse import quote

from codetrail.graph.impact import GraphIndex
from codetrail.models import ImpactResult, Node


def source_reference(file: str, line_start: int, line_end: int | None = None) -> str:
    label = f"{file}:{line_start}" if line_end is None else f"{file}:{line_start}-{line_end}"
    base = os.getenv("CODETRAIL_GITHUB_SOURCE_BASE")
    if not base:
        return f"`{label}`"
    path = quote(file.replace("\\", "/"), safe="/")
    return f"[`{label}`]({base.rstrip('/')}/{path}#L{line_start})"


def render_impact_markdown(index: GraphIndex, target: Node, result: ImpactResult) -> str:
    direct = [a for a in result.affected if a.tier == "direct"]
    transitive = [a for a in result.affected if a.tier == "transitive"]
    potential = [a for a in result.affected if a.tier == "potential"]

    lines: list[str] = []
    lines.append("### CodeTrail impact report")
    lines.append("")
    lines.append(
        f"**Target:** `{target.name}` (`{target.id}`)  "
        f"{source_reference(target.file, target.line_start, target.line_end)}"
    )
    lines.append(
        f"**Summary:** {len(direct)} direct · {len(transitive)} transitive · "
        f"{len(potential)} potential · {len(result.tests)} related tests · "
        f"{len(result.untested)} affected component(s) without static test coverage · "
        f"{len(result.review)} review item(s)"
    )
    lines.append("")

    lines.append("| Tier | Component | Relationship path | Evidence | Source |")
    lines.append("|---|---|---|---|---|")
    for item in result.affected:
        node = index.nodes.get(item.node_id)
        name = f"`{node.name}`" if node else f"`{item.node_id}`"
        source = source_reference(node.file, node.line_start) if node else "`?`"
        path = " -> ".join(_short_id(p) for p in item.path)
        evidence = ", ".join(item.evidence_path) if item.evidence_path else "?"
        lines.append(f"| {item.tier.capitalize()} | {name} | `{path}` | {evidence} | {source} |")
    if not result.affected:
        lines.append("| None | No affected components found | - | - | - |")
    lines.append("")

    lines.append("**Related tests**")
    if result.tests:
        for t in result.tests:
            node = index.nodes.get(t.node_id)
            name = f"`{node.name}`" if node else f"`{t.node_id}`"
            loc = source_reference(node.file, node.line_start) if node else "`?`"
            lines.append(f"- {name} ({t.evidence}, {t.link_type}) {loc}")
    else:
        lines.append("- None found (static/name-convention search only).")
    lines.append("")

    lines.append("**Affected components without static test coverage**")
    if result.untested:
        for node_id in result.untested:
            node = index.nodes.get(node_id)
            name = f"`{node.name}`" if node else f"`{node_id}`"
            loc = source_reference(node.file, node.line_start) if node else "`?`"
            lines.append(f"- {name} {loc}")
    else:
        lines.append("- None detected.")
    lines.append("")

    lines.append("**Needs review**")
    if result.review:
        for r in result.review[:20]:
            lines.append(f"- {source_reference(r.file, r.line)} {r.reason}")
        if len(result.review) > 20:
            lines.append(f"- ... {len(result.review) - 20} more")
    else:
        lines.append("- None.")
    lines.append("")
    lines.append(
        "<sub>Static analysis only. This report does not guarantee that no other component "
        "is affected.</sub>"
    )
    return "\n".join(lines)


def _short_id(node_id: str) -> str:
    if "::" in node_id:
        _, name = node_id.split("::", 1)
        return name
    return node_id.rsplit("/", 1)[-1]
