# Changelog

All notable changes to **Meridian Workstation** are documented in this file.

## [0.1.0] - 2026-12-15

### Added
- **Modular Multi-Agent Core**: Replaced the single-file prototype (`legacy/lab.py`) with `meridian/` (`config`, `projects`, `storage`, `policy`, `llm`, `tools`, `orchestrator`, `server`, `cli`).
- **Human-in-the-Loop Governance**: `strict`, `guarded`, and `autonomous` approval modes, unified diff previews, Python AST syntax validation, atomic `.meridian/backups/` + `.meridian/trash/` with one-click UI/API recovery, and strict Offline Mode.
- **Project Isolation & Hybrid RAG**: Per-project SQLite WAL databases with FTS5 + dense vector RRF search, verbatim quote checking, multi-domain corroboration, and MD/DOCX/PDF report export.
- **3-Pane Web Workstation & CLI**: FastAPI + WebSocket UI with live streaming, pause/step/stop controls, direct `board.md` editor, workspace file upload, run replay + 5-star ratings, token telemetry, and Rich/Typer CLI (`serve`, `check`, `projects`, `link`, `runs`, `run`, `delete-project`).
- **Cross-Platform & CI**: GitHub Actions CI (`ubuntu-latest` & `windows-latest`, Python 3.11 & 3.12), GitHub Pages interactive live demo (`docs/index.html`), and automated tag-based release workflow.
