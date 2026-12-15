# Meridian Workstation

[![CI](https://github.com/Alphalite07/Local-AI-Workbench/actions/workflows/ci.yml/badge.svg)](https://github.com/Alphalite07/Local-AI-Workbench/actions/workflows/ci.yml)
[![Live Demo](https://img.shields.io/badge/Live%20Demo-GitHub%20Pages-0ea5e9.svg)](https://alphalite07.github.io/Local-AI-Workbench/)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

> **Try it in your browser:** [**Interactive Live Demo**](https://alphalite07.github.io/Local-AI-Workbench/) · [**Changelog**](CHANGELOG.md) · [**Releases**](https://github.com/Alphalite07/Local-AI-Workbench/releases)

**Meridian** is a local-first, human-gated multi-agent workstation for software engineering and scholarly research. It coordinates three specialized roles—**Director**, **Engineer**, and **Reviewer**—inside isolated project workspaces backed by SQLite FTS5 + vector hybrid RAG, verbatim evidence verification, diff-previewed approval gates, and a real-time FastAPI + WebSocket web UI.

---

## Key Capabilities

- **Role-Scoped Multi-Agent Orchestration**
  - **Director**: Inspects the workspace, maintains `board.md`, and delegates structured milestones.
  - **Engineer**: Implements code or gathers scholarly literature, runs tests, indexes sources, and records findings.
  - **Reviewer**: Independently runs verification suites, audits claims against primary sources, logs lessons, and issues final completion.
- **Human-in-the-Loop Governance**
  - Three policy modes: `strict` (approve every action), `guarded` (auto-allow reads, gate writes/commands/network), and `autonomous` (auto-allow workspace operations, still gate destructive deletes, external reads, and network access).
  - Unified diff previews before file writes/edits, Python AST syntax validation, atomic `.meridian/backups/` snapshots, and `.meridian/trash/` soft deletes.
  - **Offline Mode** blocks outbound network tools and shell network primitives (`curl`, `wget`, `pip install`, `git push`, etc.) while still permitting local loopback (`localhost` / `127.0.0.1`).
- **Project-Scoped Isolation**
  - Each project has its own workspace directory, `meridian.db` SQLite WAL database, evidence ledger, memory facts, operational lessons, and run history—eliminating cross-project bleed.
- **Hybrid RAG & Verbatim Evidence Ledger**
  - Indexes PDF, DOCX, PPTX, XLSX, HTML, CSV, JSON, and Markdown files into chunked SQLite FTS5 + dense vector embeddings fused via Reciprocal Rank Fusion (RRF).
  - Enforces **verbatim quote matching** against indexed sources and **2+ independent domains** before a finding can be marked `verified`.
  - Exports structured reports directly to Markdown (`.md`), Word (`.docx`), and PDF (`.pdf`).
- **Real-Time 3-Pane Web Workstation & Rich CLI**
  - Live WebSocket token/tool streaming, pause/resume/step/stop controls, live user interjection, direct `board.md` editing, workspace file upload, backup/trash rollback recovery, full run replay & 5-star rating, session token telemetry, model/provider settings UI, and zero external CDN dependencies.

---

## Architecture

```mermaid
flowchart LR
    UI["Web UI / CLI"] <-->|HTTP + WebSocket| API["FastAPI Server (server.py)"]
    API --> Orch["Orchestrator State Machine"]
    Orch --> Pol["Policy & Sandbox Engine"]
    Orch --> Tools["Role-Scoped ToolContext"]
    Orch --> LLM["LLMClient (Ollama / OpenAI-Compat)"]
    Tools --> Store["ProjectStore (SQLite WAL + FTS5 + Vectors)"]
    Pol --> Store
```

| Module | Responsibility |
| --- | --- |
| [`meridian/config.py`](meridian/config.py) | Typed Pydantic configuration, `.env` loading, and persistent `settings.json` |
| [`meridian/projects.py`](meridian/projects.py) | Isolated project workspaces, metadata, and active-project tracking |
| [`meridian/storage.py`](meridian/storage.py) | SQLite WAL store, FTS5 + vector RRF search, Evidence Ledger, run logs, audit trail |
| [`meridian/policy.py`](meridian/policy.py) | Human approval broker, diff previews, offline guard, path sandbox, backups/trash |
| [`meridian/llm.py`](meridian/llm.py) | `httpx` streaming client for Ollama & OpenAI-compatible APIs, embeddings, vision |
| [`meridian/tools.py`](meridian/tools.py) | Filesystem, shell, Git, PDF/Office extraction, scholarly APIs, and report export |
| [`meridian/orchestrator.py`](meridian/orchestrator.py) | Bounded multi-agent turn loop with `handoff_to` / `complete_task` and pause/step controls |
| [`meridian/server.py`](meridian/server.py) | Localhost FastAPI server, REST endpoints, and WebSocket event stream |
| [`meridian/cli.py`](meridian/cli.py) | Typer + Rich CLI (`serve`, `check`, `projects`, `link`, `runs`, `run`, `delete-project`) |

---

## Quick Start

### 1. Install

```powershell
# Create and activate a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# Install Meridian in editable mode (add [docs,search,dev] for full document/search/test extras)
pip install -e ".[docs,search,dev]"
```

On Linux / macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[docs,search,dev]"
```

### 2. Configure

```bash
cp .env.example .env
```

Edit `.env` to point at your local [Ollama](https://ollama.com) instance (default `http://localhost:11434`) or set `MERIDIAN_PROVIDER=openai_compat` with `OPENAI_BASE_URL` and `OPENAI_API_KEY`.

### 3. Verify Environment & Launch

```bash
# Check LLM endpoint and configured models
meridian check

# Launch the web workstation at http://127.0.0.1:8420
meridian serve
```

---

## CLI Reference

| Command | Description |
| --- | --- |
| `meridian --version` | Display installed Meridian version |
| `meridian check` | Verify Ollama / OpenAI-compatible endpoint connectivity and model availability |
| `meridian serve [--host 127.0.0.1] [--port 8420] [--no-browser]` | Start the local web workstation |
| `meridian projects` | List all isolated projects and active workspace paths |
| `meridian link <name> <dir> [--mode engineering\|research]` | Attach an existing directory as an isolated Meridian project |
| `meridian runs [--project slug] [--limit 15]` | Inspect recent orchestration runs for a project |
| `meridian run "<objective>" [--mode ...] [--approval guarded] [--online]` | Execute a headless multi-agent session directly in the terminal |
| `meridian delete-project <slug>` | Remove a non-default project's metadata and database |

---

## Repository Layout

```text
.
├── .github/workflows/ci.yml   # Automated CI test matrix
├── .env.example               # Documented environment variable template
├── .gitignore                 # Excludes venvs, .env, runtime data/, and local workspaces
├── ARCHITECTURE.md            # Deep-dive technical specification
├── CONTRIBUTING.md            # Development & contribution guidelines
├── LICENSE                    # MIT License
├── pyproject.toml             # Package configuration & dependencies
├── README.md
├── meridian/                  # Core Python package & static web UI
│   ├── static/                # Zero-dependency HTML/CSS/JS workstation UI
│   └── *.py                   # Modular backend subsystems
├── tests/                     # Unit & integration test suite
└── legacy/                    # Archived v0 single-file prototype (lab.py)
```

---

## Running Tests

```bash
python -m unittest discover -s tests -v
# or with pytest:
pytest -v
```

---

## License

Released under the [MIT License](LICENSE).
