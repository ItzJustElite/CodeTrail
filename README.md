# CodeTrail

**Understand any codebase. Before you change anything.**

A hackathon project.

CodeTrail turns an unfamiliar repository into an explorable dependency graph, then uses that graph to predict what a change will affect, which tests matter, and what needs manual review. Every claim is tied to a source location and labelled with how it was found.

> Status: working Python-first MVP (analysis, impact, tests, dashboard, PR integration, local Ollama explanations).

## What this repo contains

- `codetrail/` — Python backend/engine (analysis, graph, API, CLI)
- `web/` — React + TypeScript dashboard (Vite + React Flow)
- `tests/` — automated tests
- `docs/` — architecture and quality notes
- `.github/workflows/` — CI and PR impact comment automation

## MVP scope

- **Primary language:** Python (functions, classes, imports, calls, inheritance, FastAPI/Flask endpoints)
- **Stretch:** TypeScript/JavaScript (future; not enabled in this MVP)
- **Core flow:** ingest repo → parse symbols/deps → build graph → impact report → tests/review areas → grounded explanation

## Interfaces

- **CLI:** `codetrail analyze|graph|ingest|profile|impact|tests|explain|pr-impact|serve`
- **API (FastAPI):** `/health`, `/version`, `/ingest`, `/analyze`, `/graph`, `/profile`, `/nodes`, `/source`, `/impact`, `/tests`, `/explain`, `/pr-impact`
- **Dashboard:** repository summary, interactive dependency map, source viewer, impact record, related tests, review items, and local Ollama assistant
- **GitHub Action:** posts/updates a PR comment with changed-symbol impact, tests, and review items

## Quick start

### Backend (Python)

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -U pip
python -m pip install -e ".[dev]"
python -m codetrail serve --reload
```

### CLI (local)

```powershell
.\.venv\Scripts\python.exe -m codetrail analyze .
.\.venv\Scripts\python.exe -m codetrail graph .
.\.venv\Scripts\python.exe -m codetrail profile .
.\.venv\Scripts\python.exe -m codetrail impact analyze_repository .
.\.venv\Scripts\python.exe -m codetrail impact analyze_repository . --format markdown
.\.venv\Scripts\python.exe -m codetrail tests analyze_repository .
.\.venv\Scripts\python.exe -m codetrail pr-impact . --base HEAD~1 --head HEAD --format markdown
```

Ingestion examples:

```powershell
# Local directory is analyzed directly; ZIP/GitHub are materialized under .codetrail/sources
.\.venv\Scripts\python.exe -m codetrail ingest .\repo-snapshot.zip --format json
.\.venv\Scripts\python.exe -m codetrail ingest https://github.com/owner/repo --format json
```

### Dashboard (web)

```powershell
cd web
npm install
npm run dev
```

Open `http://127.0.0.1:5173`. The web app expects the API at `http://127.0.0.1:8000` by default; set `VITE_API_BASE` in `web/.env` to override it. Start the API with `python -m codetrail serve --reload` or `uvicorn codetrail.api.main:app --reload`.

### Local LLM explanations (Ollama)

CodeTrail uses **Ollama** for explanation text. The graph/analysis engine remains the source of truth; Ollama only explains evidence returned by CodeTrail.

```powershell
# 1) Start Ollama and pull a model
ollama pull llama3.2

# 2) (Optional) configure CodeTrail
$env:CODETRAIL_OLLAMA_BASE_URL="http://localhost:11434"
$env:CODETRAIL_OLLAMA_MODEL="llama3.2"

# 3) Ask for a grounded explanation
.\.venv\Scripts\python.exe -m codetrail explain analyze_repository . --question "What does this do and what depends on it?"

# Evidence-only (no Ollama call)
.\.venv\Scripts\python.exe -m codetrail explain analyze_repository . --evidence-only
```

API equivalent: `POST /explain` with `{"path": ".", "symbol": "analyze_repository", "evidence_only": true}`.

### GitHub PR impact comment

`.github/workflows/codetrail-pr.yml` runs on PR open/update. It checks out the PR head with full history, installs CodeTrail, analyzes the repo, maps the PR diff to changed symbols, and upserts a Markdown impact comment. The workflow needs `pull-requests: write` (already configured).

## Development notes

- The graph/analysis engine is the source of truth; AI explanations must be grounded in graph results.
- LLM integration is **Ollama-only** for local explanations (no cloud LLM required).
- Evidence labels are first-class: `static`, `inferred`, `runtime` (`runtime` reserved for future tracing).
- Impact tiers are `direct`, `transitive`, and `potential`; inferred paths are never presented as confirmed.
- Repository code is parsed, never executed.
- See [`docs/architecture.md`](./docs/architecture.md) and [`docs/quality.md`](./docs/quality.md) for implementation and quality details.

## Docs

- Architecture: [`docs/architecture.md`](./docs/architecture.md)
- Quality: [`docs/quality.md`](./docs/quality.md)
