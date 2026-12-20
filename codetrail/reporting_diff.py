from __future__ import annotations

from codetrail.analysis.diff import ChangedSymbol
from codetrail.graph.impact import GraphIndex
from codetrail.models import ImpactResult
from codetrail.reporting import source_reference


def render_diff_impact_markdown(
    index: GraphIndex,
    impacts: list[tuple[ChangedSymbol, ImpactResult]],
    *,
    title: str = "CodeTrail PR impact",
) -> str:
    lines: list[str] = []
    lines.append(f"### {title}")
    lines.append("")
    if not impacts:
        lines.append("No changed Python symbols were mapped to analyzed graph nodes.")
        lines.append("")
        lines.append(
            "<sub>Static analysis only. This report does not guarantee that no other "
            "component is affected.</sub>"
        )
        return "\n".join(lines)

    total_direct = 0
    total_transitive = 0
    total_potential = 0
    total_tests: set[str] = set()
    total_untested: set[str] = set()
    total_review = 0
    for _, result in impacts:
        total_direct += sum(1 for a in result.affected if a.tier == "direct")
        total_transitive += sum(1 for a in result.affected if a.tier == "transitive")
        total_potential += sum(1 for a in result.affected if a.tier == "potential")
        total_tests.update(t.node_id for t in result.tests)
        total_untested.update(result.untested)
        total_review += len(result.review)

    lines.append(
        f"**Changed symbols:** {len(impacts)}  "
        f"**Impact:** {total_direct} direct · {total_transitive} transitive · "
        f"{total_potential} potential  "
        f"**Related tests:** {len(total_tests)}  "
        f"**Without static test coverage:** {len(total_untested)}  "
        f"**Review items:** {total_review}"
    )
    lines.append("")

    for symbol, result in impacts:
        direct = [a for a in result.affected if a.tier == "direct"]
        transitive = [a for a in result.affected if a.tier == "transitive"]
        potential = [a for a in result.affected if a.tier == "potential"]
        lines.append(f"#### `{symbol.name}` ({symbol.change_kind})")
        lines.append(source_reference(symbol.file, symbol.line_start, symbol.line_end))
        lines.append("")
        lines.append(
            f"- Direct: {len(direct)} · Transitive: {len(transitive)} · "
            f"Potential: {len(potential)} · Tests: {len(result.tests)} · "
            f"Untested: {len(result.untested)} · "
            f"Review: {len(result.review)}"
        )
        if result.affected:
            lines.append("")
            lines.append("| Tier | Component | Path | Evidence | Source |")
            lines.append("|---|---|---|---|---|")
            for affected in result.affected[:12]:
                node = index.nodes.get(affected.node_id)
                name = f"`{node.name}`" if node else f"`{affected.node_id}`"
                src = source_reference(node.file, node.line_start) if node else "`?`"
                path = " -> ".join(_short(p) for p in affected.path)
                evidence = ", ".join(affected.evidence_path) if affected.evidence_path else "?"
                lines.append(
                    f"| {affected.tier} | {name} | `{path}` | {evidence} | {src} |"
                )
            if len(result.affected) > 12:
                lines.append(f"| ... | {len(result.affected) - 12} more |  |  |  |")
        lines.append("")
        lines.append("**Related tests**")
        if result.tests:
            for test in result.tests:
                node = index.nodes.get(test.node_id)
                name = f"`{node.name}`" if node else f"`{test.node_id}`"
                location = source_reference(node.file, node.line_start) if node else "`?`"
                lines.append(f"- {name} ({test.evidence}, {test.link_type}) {location}")
        else:
            lines.append("- None found.")
        if result.untested:
            lines.append("")
            lines.append("**Affected components without static test coverage**")
            for node_id in result.untested[:10]:
                node = index.nodes.get(node_id)
                name = f"`{node.name}`" if node else f"`{node_id}`"
                location = source_reference(node.file, node.line_start) if node else "`?`"
                lines.append(f"- {name} {location}")
        if result.review:
            lines.append("")
            lines.append("Review:")
            for review in result.review[:5]:
                lines.append(f"- {source_reference(review.file, review.line)} {review.reason}")
        lines.append("")

    lines.append(
        "<sub>Static analysis only. Evidence is graph-derived. Potential items include "
        "inferred edges and require manual review.</sub>"
    )
    return "\n".join(lines)


def _short(node_id: str) -> str:
    if "::" in node_id:
        return node_id.split("::", 1)[1]
    return node_id.rsplit("/", 1)[-1]
