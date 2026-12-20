# CodeTrail architecture (MVP)

CodeTrail is local-first: analysis, graph storage, impact computation, test selection, and explanations all run on the user's machine. The graph engine is the source of truth. Ollama is used only to phrase explanations from evidence supplied by CodeTrail.

## Flow

```text
local directory / ZIP / GitHub URL
        |
        v
ingestion -> file scan -> Python AST extraction
        |
        v
knowledge graph (.codetrail/graph.json)
        |
        +-> graph index -> impact tiers -> test links -> review markers
        |
        +-> API / CLI / dashboard / GitHub Action
        |
        +-> evidence prompt -> local Ollama (optional explanation text)
```

## Packages

- `codetrail/analysis/`: scanning, Python extraction, local symbol/import resolution, diff mapping, profile detection.
- `codetrail/graph/`: graph index, reverse-dependency traversal, tier rules, related-test collection.
- `codetrail/api/`: FastAPI endpoints used by the dashboard and CI.
- `codetrail/cli.py`: terminal entrypoint for every MVP workflow.
- `codetrail/reporting.py`, `codetrail/reporting_diff.py`: Markdown renderers for CLI/API/PR comments.
- `codetrail/llm.py`: Ollama client and evidence-only prompt assembly (no cloud LLM).
- `codetrail/storage.py`: JSON graph persistence under `.codetrail/`.

## Data model

The graph payload contains:

- `nodes`: `file`, `module`, `class`, `function`, `endpoint`, `test` with source paths and line ranges.
- `edges`: `imports`, `calls`, `inherits`, `composes`, `handles`, `tests`, each with `evidence`, `confidence`, and a source location.
- `unresolved`: references that cannot be statically resolved; they become review items.
- `profile`: detected languages, frameworks, entry points, and modules.
- `stats`: counts used by the dashboard and health checks.

Evidence values are `static`, `inferred`, and `runtime` (reserved for future tracing). Impact tiers are `direct` (one static hop), `transitive` (all-static path of two or more hops), and `potential` (path includes an inferred edge or unresolved marker).

## Interfaces

- CLI: `analyze`, `graph`, `ingest`, `profile`, `impact`, `tests`, `explain`, `pr-impact`, `serve`.
- API: health/version, ingest, analyze, graph, profile, nodes, source, impact, tests, explain, pr-impact.
- Dashboard: repository summary, symbol filter, interactive dependency map, impact record, source viewer, related tests, review items, and evidence-backed Ollama explanations.
- GitHub Action: on PR open/update, analyze the head commit, map diff lines to changed symbols, and upsert an impact comment.

## Safety

- Repository code is parsed, never executed.
- ZIP ingestion rejects traversal, absolute paths, and symlinks.
- GitHub ingestion clones only `https://github.com/...` URLs with `git clone --depth 1`.
- Source snippets are served only from inside the analyzed repository root.
- Explanations are grounded in graph evidence and can be inspected with `--evidence-only` / `evidence_only`.
