from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from codetrail.graph.impact import GraphIndex, compute_impact, find_target_node
from codetrail.models import ImpactResult, Node


@dataclass(frozen=True)
class ChangedRange:
    path: str
    start: int
    end: int
    kind: str  # added | deleted | modified | renamed
    old_path: str | None = None


@dataclass(frozen=True)
class ChangedSymbol:
    node_id: str
    name: str
    file: str
    line_start: int
    line_end: int
    change_kind: str
    changed_line: int
    old_path: str | None = None


@dataclass(frozen=True)
class RenameEntry:
    old_path: str
    new_path: str
    score: int = 100


def _run_git(args: list[str], cwd: Path) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout or "git command failed").strip()
        raise RuntimeError(msg)
    return proc.stdout


def get_changed_ranges(
    root: Path, *, base: str | None = None, head: str | None = None, staged: bool = False
) -> list[ChangedRange]:
    root = Path(root).resolve()
    diff_args = ["diff", "--unified=0", "--no-color", "--no-ext-diff", "-M"]
    status_args = ["diff", "--name-status", "-M", "--no-color", "--no-ext-diff"]
    if staged:
        diff_args.append("--cached")
        status_args.append("--cached")
    if base and head:
        diff_args.extend([base, head])
        status_args.extend([base, head])
    elif base:
        diff_args.append(base)
        status_args.append(base)

    out = _run_git(diff_args, cwd=root)
    ranges = parse_unified_diff(out)

    try:
        status_out = _run_git(status_args, cwd=root)
        renames = parse_name_status(status_out)
    except RuntimeError:
        renames = []

    ranged_paths = {r.path for r in ranges}
    for ren in renames:
        # For rename-only changes there are no hunk ranges; surface as renamed.
        if ren.new_path not in ranged_paths:
            ranges.append(
                ChangedRange(
                    path=ren.new_path,
                    start=1,
                    end=10**9,
                    kind="renamed",
                    old_path=ren.old_path,
                )
            )
    return ranges


_HUNK_RE = re.compile(r"^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@")


def parse_unified_diff(diff_text: str) -> list[ChangedRange]:
    ranges: list[ChangedRange] = []
    current_path: str | None = None
    current_old_path: str | None = None
    current_is_delete = False
    for line in diff_text.splitlines():
        if line.startswith("--- "):
            path = line[4:].strip()
            if path == "/dev/null":
                current_old_path = None
            elif path.startswith("a/"):
                current_old_path = path[2:].replace("\\", "/")
            else:
                current_old_path = path.replace("\\", "/")
            current_is_delete = False
            continue
        if line.startswith("+++ "):
            path = line[4:].strip()
            if path == "/dev/null":
                # deleted file: use old path as target
                current_path = current_old_path
                current_is_delete = True
            elif path.startswith("b/"):
                current_path = path[2:].replace("\\", "/")
                current_is_delete = False
            else:
                current_path = path.replace("\\", "/")
                current_is_delete = False
            continue
        if line.startswith("@@ "):
            if not current_path:
                continue
            match = _HUNK_RE.match(line)
            if not match:
                continue
            old_start = int(match.group(1))
            old_count = int(match.group(2) or "1")
            new_start = int(match.group(3))
            new_count = int(match.group(4) or "1")

            if current_is_delete or new_count == 0:
                start = old_start if old_count > 0 else max(1, new_start)
                end = old_start + max(old_count, 1) - 1
                ranges.append(
                    ChangedRange(
                        path=current_path,
                        start=start,
                        end=end,
                        kind="deleted",
                        old_path=current_old_path if current_is_delete else None,
                    )
                )
            elif old_count > 0 and new_count > 0:
                ranges.append(
                    ChangedRange(
                        path=current_path,
                        start=new_start,
                        end=new_start + max(new_count, 1) - 1,
                        kind="modified",
                    )
                )
            else:
                ranges.append(
                    ChangedRange(
                        path=current_path,
                        start=new_start,
                        end=new_start + max(new_count, 1) - 1,
                        kind="added",
                    )
                )
    return ranges


def parse_name_status(status_text: str) -> list[RenameEntry]:
    renames: list[RenameEntry] = []
    for raw in status_text.splitlines():
        line = raw.strip()
        if not line:
            continue
        parts = line.split("\t")
        if not parts:
            continue
        status = parts[0].strip()
        if status.startswith("R") and len(parts) >= 3:
            score = 100
            m = re.match(r"R(\d+)", status)
            if m:
                score = int(m.group(1))
            renames.append(
                RenameEntry(
                    old_path=parts[1].replace("\\", "/"),
                    new_path=parts[2].replace("\\", "/"),
                    score=score,
                )
            )
    return renames


def map_ranges_to_nodes(index: GraphIndex, ranges: list[ChangedRange]) -> list[ChangedSymbol]:
    by_file: dict[str, list[Node]] = {}
    for node in index.nodes.values():
        if node.type not in {"function", "class"}:
            continue
        by_file.setdefault(node.file.replace("\\", "/"), []).append(node)
    for nodes in by_file.values():
        nodes.sort(key=lambda n: (n.line_start, -(n.line_end - n.line_start)))

    found: dict[str, ChangedSymbol] = {}
    for changed in ranges:
        file_nodes = by_file.get(changed.path, [])
        matched = False
        for node in file_nodes:
            if _overlaps(changed.start, changed.end, node.line_start, node.line_end):
                matched = True
                previous = found.get(node.id)
                if previous is None or _kind_rank(changed.kind) > _kind_rank(previous.change_kind):
                    found[node.id] = ChangedSymbol(
                        node_id=node.id,
                        name=node.name,
                        file=node.file,
                        line_start=node.line_start,
                        line_end=node.line_end,
                        change_kind=changed.kind,
                        changed_line=changed.start if changed.start < 10**8 else node.line_start,
                        old_path=changed.old_path,
                    )
        if not matched:
            file_node = index.nodes.get(changed.path)
            if file_node is not None and file_node.id not in found:
                found[file_node.id] = ChangedSymbol(
                    node_id=file_node.id,
                    name=file_node.name,
                    file=file_node.file,
                    line_start=file_node.line_start,
                    line_end=file_node.line_end,
                    change_kind=changed.kind,
                    changed_line=changed.start if changed.start < 10**8 else file_node.line_start,
                    old_path=changed.old_path,
                )
    return sorted(found.values(), key=lambda s: (s.file, s.line_start, s.name))


def _overlaps(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    return a_start <= b_end and b_start <= a_end


def _kind_rank(kind: str) -> int:
    return {"renamed": 4, "deleted": 3, "modified": 2, "added": 1}.get(kind, 0)


def collect_changed_impacts(
    index: GraphIndex, changed: list[ChangedSymbol]
) -> list[tuple[ChangedSymbol, ImpactResult]]:
    out: list[tuple[ChangedSymbol, ImpactResult]] = []
    for symbol in changed:
        node = index.nodes.get(symbol.node_id)
        if node is None:
            node = find_target_node(index, symbol.node_id)
        if node is None:
            continue
        out.append((symbol, compute_impact(index, node.id)))
    return out
