# Quality bar and honest limitations

CodeTrail should be judged by usefulness, not by the size of its graph. This document records what the MVP claims, what it does not claim, and how to measure it.

## What the MVP claims

- Imports, calls, inheritance, composition, and framework `handles` relationships found in Python source are extracted with exact file and line references.
- Every impact item is reached by a path from the selected symbol; the path and its evidence labels are included in the report.
- A single inferred edge downgrades the whole path to `potential`.
- Unresolved references are retained as review markers instead of being dropped.
- Related tests are linked by static graph edges first; naming/location conventions are marked `inferred`.
- Explanations are produced only from the graph evidence passed to local Ollama, and can be inspected without calling Ollama.

## What the MVP does not claim

- It does not execute repository code or collect runtime traces. `runtime` evidence is schema-ready but unused.
- It does not guarantee that a reduced test set covers every regression.
- It does not guarantee complete impact results for dynamic dispatch, reflection, dependency injection, plugin systems, or generated code.
- Python is the fully supported MVP language. Other languages are future work.
- Attribute calls and external package internals may remain `inferred` or `unresolved` when no local definition can be resolved.

## Measurement procedure

For each of 2-3 real Python repositories:

1. Check out a historical commit before a known change.
2. Run `codetrail analyze <repo>` and `codetrail pr-impact <repo> --base <parent> --head <commit> --format json`.
3. Treat the changed symbols in the diff as the change target.
4. Build the predicted file set from `changed_symbols` plus every `impacts[].affected[]` node's `file`.
5. Build the actual file set from the files changed in the commit and any follow-up fix commit.
6. Record:
   - `recall = |predicted ∩ actual| / |actual|`
   - `noise = |predicted - actual| / |predicted|`
7. Separate `direct`, `transitive`, and `potential` results. Do not count `potential` items as confirmed impact.
8. Record misses caused by unresolved dynamic behaviour as such; do not silently count them as correct.

The MVP target is to surface the majority of real co-changed files while keeping `potential` items visibly separate. Publish failures as well as successes.

## Regression checks in this repository

Run these before any release:

```powershell
.\.venv\Scripts\python.exe -m compileall codetrail
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check codetrail tests
cd web; npm run build
```

Smoke checks:

```powershell
.\.venv\Scripts\python.exe -m codetrail analyze . --format json
.\.venv\Scripts\python.exe -m codetrail impact analyze_repository . --format json
.\.venv\Scripts\python.exe -m codetrail tests analyze_repository . --format json
.\.venv\Scripts\python.exe -m codetrail explain analyze_repository . --evidence-only
.\.venv\Scripts\python.exe -m codetrail pr-impact . --base HEAD~1 --head HEAD --format markdown
```
