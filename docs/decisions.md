# Key decisions

## Local-first analysis

Repository code is parsed and indexed locally. The engine never executes the code it analyzes. This keeps the MVP safe for unfamiliar repositories and matches the privacy principle in the product spec.

## Graph engine is the source of truth

Impact, tests, review items, and explanations all start from the stored graph. The LLM does not discover relationships; it only phrases evidence returned by CodeTrail. `static` and `inferred` evidence remain separate, and `potential` impact is never presented as confirmed.

## Ollama-only explanations

No cloud LLM is used. `codetrail/llm.py` calls Ollama's local HTTP API with a low-temperature, evidence-only system prompt. Every explanation path also has an evidence-only mode that does not call a model, so the ground truth can be inspected offline.

## Dashboard visual direction

The dashboard uses a restrained graphite-and-amber palette, clear typography, and consistent spacing. The dependency map and panels follow the same visual rules.

## JSON graph store

The MVP persists the graph as `.codetrail/graph.json`. It keeps every node, edge, unresolved marker, profile, and statistic in one portable file shared by CLI, API, dashboard, and GitHub Action. A database can be introduced later without changing the public data model.

## PR comments are upserted

The PR workflow uses a stable HTML marker to find and update its existing comment instead of adding a new comment on every push. This keeps PR discussion readable across `synchronize` events.
