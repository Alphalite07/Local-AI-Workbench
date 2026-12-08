# Meridian Technical Architecture

## 1. Execution State Machine

Meridian executes tasks using a bounded, turn-based state machine (`meridian/orchestrator.py`):

1. **Initialization**: `Orchestrator.run()` records a new row in `runs`, resets policy counters (`net_used`, `dl_used`, `consecutive_cmd_failures`), and initializes the conversation with the user objective.
2. **Pre-Turn Gates**: Before each agent turn, `_wait_gates()` checks `pause_event`, `stop_event`, and `step_mode` (`step_gate`), allowing live human pause, step-by-step inspection, or mid-run interjection (`inject_message`).
3. **Role Prompt Assembly**: `_build_system_prompt()` combines the mode-specific role instructions (`engineering` or `research`), active workspace path, top-5 relevant project memories (`facts`), operational `lessons` for that role, network policy status, and (in research mode) Evidence Ledger statistics.
4. **Tool-Calling Inner Loop**: Up to 10 hops per turn using `trim_conversation()`, which preserves atomic `(assistant tool_calls -> tool responses)` message groups so history compaction never creates orphaned tool messages.
5. **Explicit Handoffs**: Agents transfer control via `handoff_to(role, instruction)` or finish via `complete_task(summary)` (restricted to `Director` and `Reviewer`).

```mermaid
stateDiagram-v2
    [*] --> Director
    Director --> Engineer : handoff_to("Engineer")
    Engineer --> Reviewer : handoff_to("Reviewer")
    Reviewer --> Engineer : handoff_to("Engineer") [gaps found]
    Reviewer --> [*] : complete_task(summary)
    Director --> [*] : complete_task(summary)
```

---

## 2. Security & Policy Model

All sensitive actions pass through `PolicyEngine` (`meridian/policy.py`):

- **Path Sandboxing**: `resolve_path()` resolves symlinks and relative segments and validates containment via `os.path.commonpath`. Writes outside the workspace are unconditionally blocked; external reads require explicit human approval.
- **HTTP File Route Safety**: `/api/files/content` and `/api/files/download` enforce strict containment (`_is_within`) rather than string prefix matching.
- **Offline Network Guard**: When `offline_mode` is enabled, `search_literature`, `fetch_url`, `download_file`, and shell commands matching external network primitives (`detect_network_primitives`) are blocked while preserving `localhost` / `127.0.0.1` / `[::1]` access.
- **Syntax & File Safety**: `.py` files undergo `ast.parse()` validation before disk writes. Existing files are backed up to `.meridian/backups/` before modification, and deletions move files to `.meridian/trash/`.

---

## 3. Storage & Evidence Verification

Each project owns an isolated SQLite WAL database (`meridian.db`) managed by `ProjectStore` (`meridian/storage.py`):

- **`docs` & `chunks` + `chunks_fts`**: Content-addressed documents (`sha256`) split into overlapping chunks, indexed in FTS5 (`porter unicode61`) with optional float32 embedding BLOBs.
- **Hybrid Retrieval (RRF)**: `search_chunks()` combines BM25 lexical rankings and normalized cosine similarity rankings via Reciprocal Rank Fusion (`1 / (60 + rank)`).
- **`findings` Ledger**: Enforces verbatim normalized substring verification (`quote_ok`) against referenced `S#` sources and requires 2+ distinct base domains before `verify_finding()` allows status `verified`.
- **`facts`, `lessons`, `runs`, `run_events`, `audit_log`**: Complete project memory, deduplicated role lessons, replayable run event logs, run ratings, and security audit trail.
