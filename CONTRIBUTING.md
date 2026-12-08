# Contributing to Meridian

Thank you for your interest in contributing to **Meridian Workstation**!

## Development Setup

```bash
git clone https://github.com/Alphalite07/Local-AI-Workbench.git
cd Local-AI-Workbench
python -m venv .venv
# Windows: .\.venv\Scripts\Activate.ps1
# POSIX:   source .venv/bin/activate
pip install -e ".[docs,search,dev]"
```

## Running Tests & Checks

```bash
# Run full test suite (no external network or Ollama required)
python -m unittest discover -s tests -v

# Optional: run with pytest and ruff
pytest -v
ruff check meridian tests
```

## Guidelines

1. **Keep tests self-contained**: Tests must run completely offline using `tempfile.TemporaryDirectory()` and scripted/mocked LLMs so CI never depends on external APIs or local Ollama daemons.
2. **Preserve sandboxing invariants**: Any new filesystem or network tool must route through `PolicyEngine.resolve_path()` or `PolicyEngine.check_network()` and log to `audit_log`.
3. **Zero external UI CDNs**: Keep `meridian/static/` self-contained so the web workstation functions cleanly in air-gapped offline environments.
4. **Update documentation & tests** alongside feature changes.
