"""Modular tool suite with explicit role scoping, safe execution, and scholarly research."""

from __future__ import annotations

import hashlib
import html as htmllib
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable, Optional

from .config import MeridianConfig, WorkMode
from .llm import LLMClient, function_to_tool_schema
from .policy import PolicyEngine, detect_network_primitives
from .projects import ProjectMeta
from .storage import ProjectStore

_USER_AGENT = {"User-Agent": "MeridianWorkstation/0.1 (local-first research tool)"}


@dataclass
class HandoffSignal:
    target_role: str
    instruction: str


@dataclass
class CompleteSignal:
    summary: str


_PDF_TRANS = str.maketrans(
    {
        "—": "--",
        "–": "-",
        "“": '"',
        "”": '"',
        "‘": "'",
        "’": "'",
        "•": "*",
        "·": "-",
        "…": "...",
        "≤": "<=",
        "≥": ">=",
        "±": "+/-",
        "×": "x",
        "÷": "/",
        "°": " deg",
        "α": "alpha",
        "β": "beta",
        "γ": "gamma",
        "δ": "delta",
        "μ": "u",
        "→": "->",
        "←": "<-",
    }
)


def sanitize_pdf_text(text: str) -> str:
    """Transliterate common Unicode punctuation and math symbols cleanly for Helvetica PDF output."""
    return (text or "").translate(_PDF_TRANS).encode("latin-1", "replace").decode("latin-1")


class _HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in ("script", "style", "noscript", "svg"):
            self.skip += 1
        elif tag in ("p", "br", "div", "li", "h1", "h2", "h3", "h4", "tr", "pre"):
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "noscript", "svg") and self.skip:
            self.skip -= 1

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.parts.append(data)


def extract_document_text(path: Path) -> tuple[str, str]:
    """Extract text from PDF, DOCX, PPTX, XLSX, HTML, or plain UTF-8 files."""
    ext = path.suffix.lower()
    if ext == ".pdf":
        try:
            from pypdf import PdfReader

            reader = PdfReader(str(path))
            txt = "\n\n".join(
                f"[page {i + 1}]\n" + (pg.extract_text() or "")
                for i, pg in enumerate(reader.pages[:400])
            )
            if len(re.sub(r"\[page \d+\]|\s", "", txt)) >= 10:
                return txt, ""
        except ImportError:
            pass
        try:
            import fitz

            doc = fitz.open(str(path))
            txt = "\n\n".join(
                f"[page {i + 1}]\n" + pg.get_text()
                for i, pg in enumerate(doc)
                if i < 400
            )
            if len(re.sub(r"\[page \d+\]|\s", "", txt)) >= 10:
                return txt, ""
            return "", "Scanned PDF (no selectable text); use describe_image."
        except ImportError:
            return "", "Install pypdf or pymupdf to read PDF files."

    if ext == ".docx":
        try:
            import docx

            d = docx.Document(str(path))
            parts = [p.text for p in d.paragraphs]
            for tbl in d.tables:
                for row in tbl.rows:
                    parts.append("\t".join(c.text for c in row.cells))
            return "\n".join(parts), ""
        except Exception as e:
            return "", f"DOCX read error: {e}"

    if ext == ".pptx":
        try:
            with zipfile.ZipFile(path) as zf:
                slides = sorted(
                    (n for n in zf.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                    key=lambda n: int(re.findall(r"\d+", n)[0]),
                )
                out: list[str] = []
                for name in slides:
                    num = re.findall(r"\d+", name)[0]
                    xml_txt = zf.read(name).decode("utf-8", "replace")
                    texts = [htmllib.unescape(t) for t in re.findall(r"<a:t>(.*?)</a:t>", xml_txt)]
                    out.append(f"[slide {num}]\n" + "\n".join(texts))
                return "\n\n".join(out), ""
        except Exception as e:
            return "", f"PPTX read error: {e}"

    if ext in (".xlsx", ".xlsm"):
        try:
            import openpyxl

            wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
            out = []
            for ws in wb.worksheets[:10]:
                out.append(f"[sheet {ws.title}]")
                for idx, row in enumerate(ws.iter_rows(values_only=True)):
                    if idx >= 2000:
                        out.append("...[truncated]")
                        break
                    out.append("\t".join("" if c is None else str(c) for c in row))
            return "\n".join(out), ""
        except Exception as e:
            return "", f"XLSX read error: {e}"

    try:
        raw = path.read_bytes()[:20_000_000]
        if b"\x00" in raw[:4000]:
            return "", f"{path.name} is a binary file."
        txt = raw.decode("utf-8", errors="replace")
        if ext in (".html", ".htm", ".xhtml") or txt.lstrip()[:120].lower().startswith(("<!doctype html", "<html")):
            parser = _HTMLTextExtractor()
            parser.feed(txt)
            txt = "".join(parser.parts)
        return re.sub(r"\n\s*\n+", "\n\n", txt).strip(), ""
    except Exception as e:
        return "", f"Read error: {e}"


def find_python_executable(workspace_dir: Path) -> str:
    """Locate the cleanest Python virtual environment near the workspace or fallback to sys.executable."""
    env_py = os.getenv("MERIDIAN_PYTHON")
    if env_py and Path(env_py).is_file():
        return str(Path(env_py))
    candidates = [
        workspace_dir / ".venv" / "Scripts" / "python.exe",
        workspace_dir / ".venv" / "bin" / "python",
        workspace_dir / "venv" / "Scripts" / "python.exe",
        workspace_dir / "venv" / "bin" / "python",
        Path(__file__).resolve().parents[1] / "ai_env" / "Scripts" / "python.exe",
        Path(__file__).resolve().parents[1] / "ai_env" / "bin" / "python",
    ]
    for c in candidates:
        if c.is_file():
            return str(c)
    return sys.executable


class ToolContext:
    """Binds tools to a project, store, policy engine, and current active role."""

    def __init__(
        self,
        config: MeridianConfig,
        project: ProjectMeta,
        store: ProjectStore,
        policy: PolicyEngine,
        llm: LLMClient,
        on_event: Optional[Callable[[str, dict[str, Any]], None]] = None,
    ):
        self.config = config
        self.project = project
        self.store = store
        self.policy = policy
        self.llm = llm
        self.on_event = on_event
        self.current_role = "Director"
        self.handoff_signal: Optional[HandoffSignal] = None
        self.complete_signal: Optional[CompleteSignal] = None
        self.consecutive_cmd_failures = 0

    def reset_turn_signals(self) -> None:
        self.handoff_signal = None
        self.complete_signal = None

    def visible_files(self, subfolder: str = "") -> list[str]:
        """Return sorted relative POSIX paths for visible files in the project workspace."""
        ws = self.project.workspace_dir
        skip = {".meridian", ".git", "__pycache__", "node_modules", ".venv", "venv"}
        out: list[str] = []
        for root, dirs, files in os.walk(ws):
            dirs[:] = sorted(d for d in dirs if d not in skip and not d.startswith("."))
            for fn in sorted(files):
                rel = Path(root, fn).relative_to(ws).as_posix()
                if subfolder:
                    pre = subfolder.strip("/\\").replace("\\", "/") + "/"
                    if not (rel == pre.rstrip("/") or rel.startswith(pre)):
                        continue
                out.append(rel)
        return out

    def _visible_files(self, subfolder: str = "") -> list[str]:
        return self.visible_files(subfolder)

    # ------------------------------------------------------------------
    # Filesystem & Board Tools
    # ------------------------------------------------------------------
    def list_files(self, subfolder: str = "") -> str:
        """List files in the active project workspace."""
        ok, note = self.policy.request_approval("read", self.current_role, f"List files ({subfolder or '.'})", subfolder or ".")
        if not ok:
            return f"Denied: {note}"
        files = self._visible_files(subfolder)
        if not files:
            return "Workspace is empty."
        lines = []
        for rel in files[:200]:
            size = (self.project.workspace_dir / rel).stat().st_size
            lines.append(f"{rel} ({size} bytes)")
        more = f"\n... ({len(files) - 200} more)" if len(files) > 200 else ""
        return "\n".join(lines) + more

    def read_file(self, path: str, start_line: int = 1, num_lines: int = 200) -> str:
        """Read UTF-8 text lines from a file inside the workspace."""
        try:
            target = self.policy.resolve_path(path, self.current_role, write=False)
        except Exception as e:
            return f"Error: {e}"
        if not target.is_file():
            return f"Error: {path} does not exist."
        ok, note = self.policy.request_approval("read", self.current_role, f"Read {path}", f"Lines {start_line}..{start_line + num_lines - 1}")
        if not ok:
            return f"Denied: {note}"
        try:
            lines = target.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            return f"Error: {path} is not UTF-8 text. Use read_document for binary office/PDF files."
        s = max(1, int(start_line))
        n = max(1, min(int(num_lines), 400))
        chunk = lines[s - 1 : s - 1 + n]
        body = "\n".join(f"{s + i}: {ln}" for i, ln in enumerate(chunk))
        if len(body) > 10000:
            body = body[:10000] + "\n... [clipped]"
        return f"{path} (lines {s}-{s + len(chunk) - 1} of {len(lines)}):\n{body}"

    def search_files(self, pattern: str, subfolder: str = "") -> str:
        """Search workspace UTF-8 files with a regular expression or plain text query."""
        ok, note = self.policy.request_approval("search_local", self.current_role, f"Search files: {pattern}", subfolder or ".")
        if not ok:
            return f"Denied: {note}"
        try:
            rx = re.compile(pattern, re.I)
        except re.error:
            rx = re.compile(re.escape(pattern), re.I)
        hits: list[str] = []
        for rel in self._visible_files(subfolder):
            fp = self.project.workspace_dir / rel
            if fp.stat().st_size > 1_500_000:
                continue
            try:
                text = fp.read_text(encoding="utf-8")
            except Exception:
                continue
            for idx, line in enumerate(text.splitlines(), 1):
                if rx.search(line):
                    hits.append(f"{rel}:{idx}: {line[:180]}")
                    if len(hits) >= 80:
                        return "\n".join(hits) + "\n... [truncated at 80 matches]"
        return "\n".join(hits) if hits else "No matches found."

    def write_file(self, path: str, content: str) -> str:
        """Create or overwrite a file in the project workspace with syntax check, diff preview, and backup."""
        try:
            target = self.policy.resolve_path(path, self.current_role, write=True)
        except Exception as e:
            return f"Error: {e}"
        syntax_err = self.policy.validate_python_syntax(target, content)
        if syntax_err:
            return f"Rejected: {syntax_err}"
        exists = target.is_file()
        if exists:
            try:
                old = target.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                return "Error: existing file is binary; refusing overwrite."
            diff = self.policy.unified_diff(old, content, path)
            title = f"Overwrite {path}"
            detail = f"Overwrite {path} ({len(content)} chars)"
        else:
            diff = self.policy.unified_diff("", content, path)
            title = f"Create {path}"
            detail = f"Create {path} ({len(content)} chars)"

        ok, note = self.policy.request_approval("write", self.current_role, title, detail, diff=diff)
        if not ok:
            return f"Denied: {note}"
        bak = self.policy.backup_file(target) if exists else None
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        self.store.log_audit(self.current_role, "write", path, "ok", f"backup={bak or 'none'}")
        if self.on_event:
            self.on_event("workspace_changed", {"path": path})
        return f"Wrote {path} ({len(content)} chars)." + (f" Backup: {bak}." if bak else "")

    def edit_file(self, path: str, search_text: str, replace_text: str) -> str:
        """Replace one unique exact snippet in an existing workspace file with diff preview and backup."""
        try:
            target = self.policy.resolve_path(path, self.current_role, write=True)
        except Exception as e:
            return f"Error: {e}"
        if not target.is_file():
            return f"Error: {path} does not exist."
        if not search_text:
            return "Error: search_text cannot be empty."
        try:
            with target.open("r", encoding="utf-8", newline="") as f:
                old = f.read()
        except UnicodeDecodeError:
            return "Error: file is not UTF-8 text."
        count = old.count(search_text)
        if count == 0 and ("\r\n" in old or "\r\n" in search_text):
            # Fallback match normalizing CRLF <-> LF while preserving original file line endings
            eol = "\r\n" if "\r\n" in old else "\n"
            norm_old = old.replace("\r\n", "\n")
            norm_search = search_text.replace("\r\n", "\n")
            norm_replace = replace_text.replace("\r\n", "\n")
            norm_count = norm_old.count(norm_search)
            if norm_count == 1:
                new_norm = norm_old.replace(norm_search, norm_replace, 1)
                new = new_norm.replace("\n", eol) if eol == "\r\n" else new_norm
                count = 1
            elif norm_count > 1:
                return f"Error: search_text matched {norm_count} locations. Include more context."
            else:
                new = ""
        else:
            new = old.replace(search_text, replace_text, 1) if count == 1 else ""
        if count == 0:
            return "Error: search_text not found verbatim. Call read_file first."
        if count > 1:
            return f"Error: search_text matched {count} locations. Include more context."
        if new == old:
            return "No change."
        syntax_err = self.policy.validate_python_syntax(target, new)
        if syntax_err:
            return f"Rejected: {syntax_err}"
        diff = self.policy.unified_diff(old, new, path)
        ok, note = self.policy.request_approval("write", self.current_role, f"Edit {path}", f"Patch {path}", diff=diff)
        if not ok:
            return f"Denied: {note}"
        bak = self.policy.backup_file(target)
        with target.open("w", encoding="utf-8", newline="") as f:
            f.write(new)
        self.store.log_audit(self.current_role, "edit", path, "ok", f"backup={bak}")
        if self.on_event:
            self.on_event("workspace_changed", {"path": path})
        return f"Edited {path}. Backup: {bak}."

    def delete_file(self, path: str) -> str:
        """Move a workspace file safely to .meridian/trash/."""
        try:
            target = self.policy.resolve_path(path, self.current_role, write=True)
        except Exception as e:
            return f"Error: {e}"
        if not target.is_file():
            return f"Error: {path} does not exist."
        ok, note = self.policy.request_approval("delete", self.current_role, f"Delete {path}", f"Move {path} to trash")
        if not ok:
            return f"Denied: {note}"
        trashed = self.policy.trash_file(target)
        self.store.log_audit(self.current_role, "delete", path, "trashed", str(trashed.name))
        if self.on_event:
            self.on_event("workspace_changed", {"path": path})
        return f"Moved {path} to trash ({trashed.name})."

    def update_board(self, content: str) -> str:
        """Update the project plan and checklist in board.md."""
        res = self.write_file("board.md", content)
        if res.startswith("Wrote ") and self.on_event:
            self.on_event("board_updated", {"content": content})
        return res

    def read_board(self) -> str:
        """Read the current board.md plan and checklist."""
        if not self.project.board_path.is_file():
            return "board.md has not been created yet."
        return self.project.board_path.read_text(encoding="utf-8")[:8000]

    # ------------------------------------------------------------------
    # Execution & Git Tools
    # ------------------------------------------------------------------
    def detect_environment(self) -> str:
        """Report the Python interpreter, OS, and workspace path."""
        py = find_python_executable(self.project.workspace_dir)
        return (
            f"OS: {sys.platform}\n"
            f"Workspace: {self.project.workspace_dir}\n"
            f"Python: {py}\n"
            f"Example command: & '{py}' script.py" if os.name == "nt" else f"Example command: '{py}' script.py"
        )

    def run_command(self, command: str, working_dir: str = "", timeout_sec: int = 120) -> str:
        """Run a shell command inside the project workspace (PowerShell on Windows, bash on POSIX)."""
        ws = self.project.workspace_dir
        cwd = (ws / working_dir).resolve() if working_dir else ws
        try:
            inside = os.path.commonpath([str(cwd), str(ws)]) == str(ws)
        except ValueError:
            inside = False
        if not inside or not cwd.is_dir():
            return f"Error: invalid working_dir inside workspace: {working_dir}"

        net_hits = detect_network_primitives(command)
        if self.policy.offline_mode and net_hits:
            self.store.log_audit(self.current_role, "exec", command[:180], "blocked_offline", ", ".join(net_hits))
            return f"Blocked: command references network tools ({', '.join(net_hits)}) while Offline Mode is ON."

        timeout = max(5, min(int(timeout_sec), self.config.budgets.command_timeout_sec))
        detail = f"cwd: {cwd}\ntimeout: {timeout}s\n" + (f"network primitives: {', '.join(net_hits)}\n" if net_hits else "")
        ok, note = self.policy.request_approval("exec", self.current_role, f"Run command", detail, diff=f"$ {command}")
        if not ok:
            return f"Denied: {note}"

        args = (
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", command]
            if os.name == "nt"
            else ["bash", "-lc", command]
        )
        try:
            proc = subprocess.run(
                args,
                cwd=str(cwd),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            self.consecutive_cmd_failures += 1
            self.store.log_audit(self.current_role, "exec", command[:180], "timeout", f"{timeout}s")
            return f"Error: command timed out after {timeout}s."
        except Exception as e:
            self.consecutive_cmd_failures += 1
            return f"Error: {e}"

        if proc.returncode == 0:
            self.consecutive_cmd_failures = 0
        else:
            self.consecutive_cmd_failures += 1
        self.store.log_audit(self.current_role, "exec", command[:180], f"exit:{proc.returncode}", "")
        output = ((proc.stdout or "") + (proc.stderr or "")).strip()
        if len(output) > 8000:
            output = "... [earlier output clipped]\n" + output[-8000:]
        if self.on_event:
            self.on_event("workspace_changed", {"path": "."})
        return f"exit code {proc.returncode}\n{output}"

    def git_status(self) -> str:
        """Check git status in the project workspace."""
        ok, note = self.policy.request_approval("git_read", self.current_role, "Git status", str(self.project.workspace_dir))
        if not ok:
            return f"Denied: {note}"
        r = subprocess.run(["git", "status", "-s"], cwd=str(self.project.workspace_dir), capture_output=True, text=True)
        return (r.stdout + r.stderr).strip() or "Working tree clean (or git not initialized)."

    def git_diff(self) -> str:
        """Check git diff in the project workspace."""
        ok, note = self.policy.request_approval("git_read", self.current_role, "Git diff", str(self.project.workspace_dir))
        if not ok:
            return f"Denied: {note}"
        r = subprocess.run(["git", "diff"], cwd=str(self.project.workspace_dir), capture_output=True, text=True)
        out = (r.stdout + r.stderr).strip()
        return out[:8000] if out else "No unstaged diff."

    def git_log(self, limit: int = 10) -> str:
        """Show recent git commit history in the project workspace."""
        ok, note = self.policy.request_approval("git_read", self.current_role, "Git log", str(self.project.workspace_dir))
        if not ok:
            return f"Denied: {note}"
        n = max(1, min(int(limit), 30))
        r = subprocess.run(
            ["git", "log", f"-n{n}", "--oneline"],
            cwd=str(self.project.workspace_dir),
            capture_output=True,
            text=True,
        )
        return (r.stdout + r.stderr).strip() or "No commits (or git not initialized)."

    # ------------------------------------------------------------------
    # Documents, Vision & Local RAG
    # ------------------------------------------------------------------
    def read_document(self, path: str, start: int = 0, max_chars: int = 8000) -> str:
        """Extract and read text from PDF, DOCX, PPTX, XLSX, HTML, CSV, or text files."""
        try:
            target = self.policy.resolve_path(path, self.current_role, write=False)
        except Exception as e:
            return f"Error: {e}"
        if not target.is_file():
            return f"Error: {path} does not exist."
        ok, note = self.policy.request_approval("read", self.current_role, f"Read document {path}", path)
        if not ok:
            return f"Denied: {note}"
        txt, err = extract_document_text(target)
        if err and not txt:
            return f"Error: {err}"
        s0 = max(0, int(start))
        n = max(500, min(int(max_chars), 20000))
        chunk = txt[s0 : s0 + n]
        more = f"\n... [chars {s0}-{s0 + len(chunk)} of {len(txt)}; call again with start={s0 + len(chunk)}]" if s0 + n < len(txt) else ""
        return f"{path} ({len(txt)} chars):\n{chunk}{more}"

    def library_add(self, source: str = "", title: str = "", text: str = "") -> str:
        """Index a workspace file or raw text into the project's searchable FTS5 + vector library."""
        url = ""
        if (text or "").strip():
            body = text.strip()
            ttl = title or body.splitlines()[0][:70]
            src = source or "inline_text"
        elif (source or "").strip():
            try:
                target = self.policy.resolve_path(source, self.current_role, write=False)
            except Exception as e:
                return f"Error: {e}"
            if not target.is_file():
                return f"Error: {source} does not exist."
            body, err = extract_document_text(target)
            if err and not body:
                return f"Error: {err}"
            ttl = title or target.name
            src = source
        else:
            return "Error: provide source (file path) or text."

        ok, note = self.policy.request_approval("read", self.current_role, f"Index source: {ttl}", src)
        if not ok:
            return f"Denied: {note}"
        sid, n_chunks, has_vec, existed = self.store.add_doc(ttl, src, url, body[:2_000_000])
        if existed:
            return f"Already indexed as S{sid}."
        return f"Indexed as S{sid} ('{ttl}', {n_chunks} chunks, embeddings={'yes' if has_vec else 'fts5-only'})."

    def index_workspace(self, subfolder: str = "") -> str:
        """Bulk-index supported documents from the project workspace into the library."""
        ok, note = self.policy.request_approval("read", self.current_role, f"Bulk index {subfolder or '.'}", "Up to 150 documents")
        if not ok:
            return f"Denied: {note}"
        exts = {".txt", ".md", ".pdf", ".docx", ".pptx", ".xlsx", ".csv", ".html", ".htm", ".json"}
        indexed = 0
        skipped = 0
        for rel in self._visible_files(subfolder):
            fp = self.project.workspace_dir / rel
            if fp.suffix.lower() not in exts or fp.stat().st_size > 25 * 1024 * 1024:
                continue
            if indexed >= 150:
                skipped += 1
                continue
            txt, _ = extract_document_text(fp)
            if txt:
                _, _, _, existed = self.store.add_doc(fp.name, rel, f"file://{rel}", txt[:2_000_000])
                if not existed:
                    indexed += 1
            else:
                skipped += 1
        return f"Indexed {indexed} new document(s) ({skipped} skipped)."

    def library_search(self, query: str, top_k: int = 6) -> str:
        """Search this project's indexed library using hybrid FTS5 + semantic vector retrieval."""
        results, mode = self.store.search_chunks(query, max(1, min(int(top_k), 12)))
        if not results:
            return f"No matching passages ({mode})."
        lines = [f"Search mode: {mode}"]
        for item in results:
            doc = item.get("doc") or {}
            lines.append(
                f"S{item['sid']} ({doc.get('title', 'untitled')}, chunk {item['idx']}, score={item['rrf_score']}):\n"
                f"{item['text'][:700]}"
            )
        return "\n\n".join(lines)[:8000]

    def describe_image(self, path: str, question: str = "Describe this image in detail.", page: int = 1) -> str:
        """Analyze an image or rendered PDF page using the local vision model."""
        try:
            target = self.policy.resolve_path(path, self.current_role, write=False)
        except Exception as e:
            return f"Error: {e}"
        if not target.is_file():
            return f"Error: {path} does not exist."
        ok, note = self.policy.request_approval("read", self.current_role, f"Vision inspect {path}", question)
        if not ok:
            return f"Denied: {note}"
        try:
            if target.suffix.lower() == ".pdf":
                import fitz

                doc = fitz.open(str(target))
                pg = doc[max(0, min(int(page) - 1, len(doc) - 1))]
                img_bytes = pg.get_pixmap(dpi=130).tobytes("png")
            else:
                img_bytes = target.read_bytes()[:15_000_000]
            return self.llm.describe_image(img_bytes, question)
        except Exception as e:
            return f"Vision error: {e}"

    # ------------------------------------------------------------------
    # Online Scholarly & Web Research (strictly gated)
    # ------------------------------------------------------------------
    def _http_get_json(self, url: str) -> Any:
        req = urllib.request.Request(url, headers=_USER_AGENT)
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.loads(r.read().decode("utf-8", "replace"))

    def search_literature(self, query: str, source: str = "arxiv", max_results: int = 5) -> str:
        """Search scholarly databases or the web: arxiv, pubmed, crossref, openalex, semantic_scholar, wikipedia, web."""
        src = (source or "arxiv").strip().lower()
        allowed = ("arxiv", "pubmed", "crossref", "openalex", "semantic_scholar", "wikipedia", "web")
        if src not in allowed:
            return f"Error: source must be one of {', '.join(allowed)}"
        ok, note = self.policy.check_network(self.current_role, f"search:{src}", query)
        if not ok:
            return note
        n = max(1, min(int(max_results), 10))
        try:
            items = self._run_searcher(src, query, n)
        except Exception as e:
            return f"Search failed ({src}): {e}"
        if not items:
            return "No results found."
        lines = []
        for i, it in enumerate(items, 1):
            meta = " | ".join(x for x in (it.get("authors"), str(it.get("year") or ""), it.get("venue")) if x)
            lines.append(
                f"{i}. {it.get('title', '(no title)')}"
                + (f"\n   {meta}" if meta else "")
                + (f"\n   {it['url']}" if it.get("url") else "")
                + (f"\n   {it['abstract'][:500]}" if it.get("abstract") else "")
            )
        return "\n".join(lines)[:7000]

    def _run_searcher(self, src: str, q: str, n: int) -> list[dict[str, Any]]:
        if src == "web":
            from ddgs import DDGS

            with DDGS() as ddgs:
                res = list(ddgs.text(q, max_results=n))
            return [{"title": r.get("title", ""), "url": r.get("href", ""), "abstract": r.get("body", "")} for r in res]

        if src == "arxiv":
            url = f"https://export.arxiv.org/api/query?{urllib.parse.urlencode({'search_query': f'all:{q}', 'max_results': n})}"
            xml_raw = urllib.request.urlopen(urllib.request.Request(url, headers=_USER_AGENT), timeout=25).read()
            root = ET.fromstring(xml_raw)
            ns = {"a": "http://www.w3.org/2005/Atom"}
            out = []
            for e in root.findall("a:entry", ns):
                out.append({
                    "title": (e.findtext("a:title", "", ns) or "").strip().replace("\n", " "),
                    "url": (e.findtext("a:id", "", ns) or "").strip(),
                    "authors": ", ".join((a.findtext("a:name", "", ns) or "") for a in e.findall("a:author", ns)[:4]),
                    "year": (e.findtext("a:published", "", ns) or "")[:4],
                    "abstract": (e.findtext("a:summary", "", ns) or "").strip().replace("\n", " "),
                })
            return out

        if src == "openalex":
            url = f"https://api.openalex.org/works?{urllib.parse.urlencode({'search': q, 'per-page': n})}"
            data = self._http_get_json(url)
            out = []
            for w in data.get("results", []):
                out.append({
                    "title": w.get("title") or "",
                    "url": w.get("doi") or w.get("id") or "",
                    "authors": ", ".join((a.get("author") or {}).get("display_name", "") for a in (w.get("authorships") or [])[:4]),
                    "year": w.get("publication_year") or "",
                    "venue": ((w.get("primary_location") or {}).get("source") or {}).get("display_name", ""),
                })
            return out

        if src == "crossref":
            url = f"https://api.crossref.org/works?{urllib.parse.urlencode({'query': q, 'rows': n})}"
            data = self._http_get_json(url)
            out = []
            for it in (data.get("message") or {}).get("items", []):
                out.append({
                    "title": (it.get("title") or [""])[0],
                    "url": it.get("URL") or "",
                    "authors": ", ".join(f"{a.get('given', '')} {a.get('family', '')}".strip() for a in (it.get("author") or [])[:4]),
                    "year": (((it.get("issued") or {}).get("date-parts") or [[""]])[0] or [""])[0],
                    "venue": (it.get("container-title") or [""])[0],
                })
            return out

        if src == "pubmed":
            esearch = self._http_get_json(
                f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?{urllib.parse.urlencode({'db': 'pubmed', 'term': q, 'retmax': n, 'retmode': 'json'})}"
            )
            ids = (esearch.get("esearchresult") or {}).get("idlist") or []
            if not ids:
                return []
            esum = self._http_get_json(
                f"https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?{urllib.parse.urlencode({'db': 'pubmed', 'id': ','.join(ids), 'retmode': 'json'})}"
            ).get("result") or {}
            out = []
            for pid in ids:
                rec = esum.get(pid) or {}
                out.append({
                    "title": rec.get("title") or "",
                    "url": f"https://pubmed.ncbi.nlm.nih.gov/{pid}/",
                    "authors": ", ".join(a.get("name", "") for a in (rec.get("authors") or [])[:4]),
                    "year": (rec.get("pubdate") or "")[:4],
                    "venue": rec.get("fulljournalname") or "",
                })
            return out

        if src == "semantic_scholar":
            url = f"https://api.semanticscholar.org/graph/v1/paper/search?{urllib.parse.urlencode({'query': q, 'limit': n, 'fields': 'title,authors,year,venue,url,abstract'})}"
            data = self._http_get_json(url)
            return [
                {
                    "title": p.get("title") or "",
                    "url": p.get("url") or "",
                    "authors": ", ".join(a.get("name", "") for a in (p.get("authors") or [])[:4]),
                    "year": p.get("year") or "",
                    "venue": p.get("venue") or "",
                    "abstract": p.get("abstract") or "",
                }
                for p in data.get("data", [])
            ]

        # wikipedia
        url = f"https://en.wikipedia.org/w/api.php?{urllib.parse.urlencode({'action': 'query', 'list': 'search', 'srsearch': q, 'srlimit': n, 'format': 'json'})}"
        data = self._http_get_json(url)
        return [
            {
                "title": r.get("title", ""),
                "url": f"https://en.wikipedia.org/wiki/{urllib.parse.quote(r.get('title', '').replace(' ', '_'))}",
                "abstract": re.sub(r"<[^>]+>", "", r.get("snippet", "")),
            }
            for r in (data.get("query") or {}).get("search", [])
        ]

    def fetch_url(self, url: str, max_chars: int = 8000, index_to_library: bool = True) -> str:
        """Fetch and extract readable text from an HTTP(S) URL, optionally indexing it into the library."""
        u = (url or "").strip()
        parsed = urllib.parse.urlparse(u)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return "Error: url must be http:// or https://"
        ok, note = self.policy.check_network(self.current_role, "fetch_url", u)
        if not ok:
            return note
        try:
            req = urllib.request.Request(u, headers=_USER_AGENT)
            with urllib.request.urlopen(req, timeout=30) as resp:
                ctype = (resp.headers.get("Content-Type") or "").lower()
                charset = resp.headers.get_content_charset() or "utf-8"
                raw = resp.read(3_000_000)
            if ctype and not any(k in ctype for k in ("text", "json", "xml", "html", "javascript")):
                return f"Binary content ({ctype}). Use download_file instead."
            text = raw.decode(charset, errors="replace")
            if "html" in ctype:
                parser = _HTMLTextExtractor()
                parser.feed(text)
                text = "".join(parser.parts)
            text = re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", text)).strip()
            tag = ""
            if index_to_library and text:
                sid, chunks_n, _, existed = self.store.add_doc(parsed.netloc + parsed.path[:60], u, u, text[:1_500_000])
                tag = f"\n[Library: {'existing' if existed else 'added'} S{sid}, {chunks_n} chunks]"
            n = max(500, min(int(max_chars), 20000))
            return f"{u}{tag}\n\n{text[:n]}"
        except Exception as e:
            return f"Fetch failed: {e}"

    def download_file(self, url: str, filename: str = "") -> str:
        """Download a file into workspace/downloads/ with SHA-256 verification."""
        u = (url or "").strip()
        parsed = urllib.parse.urlparse(u)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            return "Error: invalid URL."
        ok, note = self.policy.check_network(self.current_role, "download_file", u, is_download=True)
        if not ok:
            return note
        dl_dir = self.project.workspace_dir / "downloads"
        dl_dir.mkdir(parents=True, exist_ok=True)
        name = Path(filename or urllib.parse.unquote(parsed.path) or "download").name
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name) or "download"
        dest = dl_dir / name
        if dest.exists():
            dest = dl_dir / f"{dest.stem}_{int(time.time())}{dest.suffix}"
        limit = self.config.budgets.max_download_mb * 1024 * 1024
        h = hashlib.sha256()
        size = 0
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers=_USER_AGENT), timeout=60) as resp, dest.open("wb") as f:
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > limit:
                        raise ValueError("File exceeds download limit.")
                    h.update(chunk)
                    f.write(chunk)
            rel = dest.relative_to(self.project.workspace_dir).as_posix()
            return f"Downloaded {rel} ({size / 1048576:.2f} MB, sha256={h.hexdigest()[:16]})."
        except Exception as e:
            dest.unlink(missing_ok=True)
            return f"Download failed: {e}"

    # ------------------------------------------------------------------
    # Evidence Ledger & Reporting
    # ------------------------------------------------------------------
    def add_finding(
        self,
        claim: str = "",
        source_ids: str = "",
        quote: str = "",
        confidence: str = "medium",
        finding_id: int = 0,
    ) -> str:
        """Record or extend a factual finding backed by library source IDs (S#) and a verbatim quote."""
        try:
            f = self.store.add_finding(
                claim=claim,
                source_ids=source_ids,
                quote=quote,
                confidence=confidence,
                author=self.current_role,
                finding_id=int(finding_id or 0),
            )
            if self.on_event:
                self.on_event("findings_updated", {"fid": f["fid"]})
            return (
                f"Finding F{f['fid']} saved (status={f['status']}, domains={len(f['domains'])}, "
                f"quote_verified={f['quote_ok']})."
            )
        except Exception as e:
            return f"Rejected: {e}"

    def review_findings(self, status: str = "") -> str:
        """List recorded findings in this project's evidence ledger."""
        items = self.store.list_findings(status.strip() or None)
        if not items:
            return "No findings recorded yet."
        lines = []
        for f in items:
            lines.append(
                f"F{f['fid']} [{f['status']}] conf={f['confidence']} domains={len(f['domains'])} ({', '.join(f['domains'])}) "
                f"quote_ok={f['quote_ok']}\n  claim: {f['claim']}\n  refs: {', '.join(f['refs'])}"
                + (f"\n  quote: {f['quote'][:240]}" if f["quote"] else "")
                + (f"\n  note: {f['note']}" if f["note"] else "")
            )
        return "\n".join(lines)[:8000]

    def verify_finding(self, finding_id: int, verdict: str, note: str) -> str:
        """Record the Reviewer's ruling on a finding (verified | disputed | needs_more_sources)."""
        try:
            f = self.store.verify_finding(int(finding_id), verdict, note)
            if self.on_event:
                self.on_event("findings_updated", {"fid": f["fid"]})
            return f"F{f['fid']} marked '{f['status']}'."
        except Exception as e:
            return f"Verification refused: {e}"

    def export_report(self, title: str, summary: str, format: str = "md") -> str:
        """Compile recorded findings and citations into a structured report in workspace/reports/."""
        fmt = (format or "md").strip().lower()
        if fmt not in ("md", "docx", "pdf"):
            return "Error: format must be md, docx, or pdf."
        findings = self.store.list_findings()
        cite_nums: dict[str, int] = {}
        sources_list: list[str] = []

        def cite(ref: str) -> str:
            if ref not in cite_nums:
                cite_nums[ref] = len(cite_nums) + 1
                if re.fullmatch(r"S\d+", ref):
                    d = self.store.get_doc(int(ref[1:])) or {}
                    sources_list.append(f"[{cite_nums[ref]}] {d.get('title', ref)} ({d.get('url') or d.get('source', '')})")
                else:
                    sources_list.append(f"[{cite_nums[ref]}] {ref}")
            return f"[{cite_nums[ref]}]"

        groups = [
            ("verified", "Verified Findings"),
            ("unverified", "Pending Verification"),
            ("needs_more_sources", "Needs Additional Sources"),
            ("disputed", "Disputed"),
        ]
        sections: list[str] = []
        for status_key, heading in groups:
            matched = [f for f in findings if f["status"] == status_key]
            if not matched:
                continue
            sections.append(f"### {heading} ({len(matched)})")
            for f in matched:
                cites = "".join(cite(r) for r in f["refs"])
                sections.append(f"- **F{f['fid']}** {f['claim']} {cites} _(confidence: {f['confidence']})_")
                if f["quote"]:
                    sections.append(f"  > {f['quote'][:400]}")
            sections.append("")

        from datetime import datetime, timezone

        generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        verified_n = sum(1 for f in findings if f["status"] == "verified")
        md = "\n".join(
            [
                f"# {title}",
                "",
                f"_Project: {self.project.name} · Generated: {generated_at} · Findings: {len(findings)} ({verified_n} verified)_",
                "",
                "## Executive Summary",
                summary.strip(),
                "",
                "## Evidence Ledger",
                *(sections or ["No findings recorded."]),
                "## References",
                *(sources_list or ["(none)"]),
            ]
        )
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:48] or "report"
        self.project.reports_dir.mkdir(parents=True, exist_ok=True)
        v = 1
        while any((self.project.reports_dir / f"{slug}_v{v}.{ext}").exists() for ext in ("md", "docx", "pdf")):
            v += 1
        base = self.project.reports_dir / f"{slug}_v{v}"
        rel = base.relative_to(self.project.workspace_dir).as_posix()

        ok, note = self.policy.request_approval("write", self.current_role, f"Export report {rel}.{fmt}", f"Write report ({len(md)} chars)", diff=md[:3000])
        if not ok:
            return f"Denied: {note}"

        if fmt == "docx":
            import docx

            doc = docx.Document()
            for ln in md.splitlines():
                if ln.startswith("# "):
                    doc.add_heading(ln[2:], level=1)
                elif ln.startswith("## "):
                    doc.add_heading(ln[3:], level=2)
                elif ln.startswith("### "):
                    doc.add_heading(ln[4:], level=3)
                elif ln.startswith("- "):
                    doc.add_paragraph(ln[2:].replace("**", ""), style="List Bullet")
                elif ln.strip():
                    doc.add_paragraph(ln.replace("**", "").lstrip("> "))
            doc.save(str(base.with_suffix(".docx")))
            return f"Report saved: {rel}.docx"

        if fmt == "pdf":
            from fpdf import FPDF

            pdf = FPDF()
            pdf.set_auto_page_break(True, 15)
            pdf.add_page()
            for ln in md.splitlines():
                if ln.startswith("#"):
                    pdf.set_font("Helvetica", "B", 14 if ln.startswith("# ") else 12)
                    ln = ln.lstrip("# ")
                else:
                    pdf.set_font("Helvetica", size=10)
                pdf.multi_cell(0, 6, sanitize_pdf_text(ln.replace("**", "")) or " ")
            pdf.output(str(base.with_suffix(".pdf")))
            return f"Report saved: {rel}.pdf"

        base.with_suffix(".md").write_text(md, encoding="utf-8")
        return f"Report saved: {rel}.md"

    # ------------------------------------------------------------------
    # Memory & Lessons
    # ------------------------------------------------------------------
    def remember(self, text: str, kind: str = "note", tags: str = "") -> str:
        """Save a project-scoped factual note, architectural decision, or gotcha."""
        fid = self.store.add_fact(self.current_role, text, kind=kind, tags=tags)
        return f"Saved project memory #{fid}."

    def recall(self, query: str = "", limit: int = 8) -> str:
        """Search this project's memory."""
        facts = self.store.search_facts(query, int(limit))
        if not facts:
            return "No matching project memories."
        return "\n".join(f"#{f['id']} [{f['kind']}] ({f['author']}) {f['text']}" for f in facts)

    def add_lesson(self, role: str, lesson: str) -> str:
        """Record a concrete operational rule or bug prevention check for a role (Director, Engineer, Reviewer)."""
        norm_role = (role or "").strip().capitalize()
        if norm_role not in ("Director", "Engineer", "Reviewer"):
            return "Error: role must be Director, Engineer, or Reviewer."
        lid = self.store.add_lesson(norm_role, lesson, self.current_role)
        return f"Lesson #{lid} saved for {norm_role}." if lid else "Duplicate lesson ignored."

    # ------------------------------------------------------------------
    # Explicit Orchestration Handoffs
    # ------------------------------------------------------------------
    def handoff_to(self, role: str, instruction: str) -> str:
        """Transfer execution to another team role (Director, Engineer, or Reviewer) with a concrete instruction."""
        target = (role or "").strip().capitalize()
        if target not in ("Director", "Engineer", "Reviewer"):
            return "Error: role must be Director, Engineer, or Reviewer."
        if target == self.current_role:
            return "Error: hand off to a different role, or continue your own tool calls."
        self.handoff_signal = HandoffSignal(target_role=target, instruction=instruction.strip())
        return f"Handoff queued to {target}."

    def complete_task(self, summary: str) -> str:
        """Mark the current objective complete and return control to the user (Reviewer or Director only)."""
        if self.current_role == "Engineer":
            return "Rejected: Engineer must hand off to Reviewer before completing the task."
        self.complete_signal = CompleteSignal(summary=summary.strip())
        return "Task completion registered."

    def ask_human(self, question: str) -> str:
        """Ask the human user a clarifying question and wait for their response."""
        return self.policy.ask_human(self.current_role, question)

    # ------------------------------------------------------------------
    # Role Tool Registries
    # ------------------------------------------------------------------
    def tools_for_role(self, role: str, mode: WorkMode) -> dict[str, Callable[..., Any]]:
        if mode == "engineering":
            mapping: dict[str, list[Callable[..., Any]]] = {
                "Director": [
                    self.list_files,
                    self.read_file,
                    self.search_files,
                    self.read_board,
                    self.update_board,
                    self.recall,
                    self.remember,
                    self.ask_human,
                    self.handoff_to,
                    self.complete_task,
                ],
                "Engineer": [
                    self.list_files,
                    self.read_file,
                    self.search_files,
                    self.write_file,
                    self.edit_file,
                    self.delete_file,
                    self.read_board,
                    self.update_board,
                    self.detect_environment,
                    self.run_command,
                    self.git_status,
                    self.git_diff,
                    self.git_log,
                    self.read_document,
                    self.library_search,
                    self.describe_image,
                    self.search_literature,
                    self.fetch_url,
                    self.remember,
                    self.recall,
                    self.ask_human,
                    self.handoff_to,
                ],
                "Reviewer": [
                    self.list_files,
                    self.read_file,
                    self.search_files,
                    self.read_board,
                    self.detect_environment,
                    self.run_command,
                    self.git_status,
                    self.git_diff,
                    self.git_log,
                    self.describe_image,
                    self.remember,
                    self.recall,
                    self.add_lesson,
                    self.ask_human,
                    self.handoff_to,
                    self.complete_task,
                ],
            }
        else:
            mapping = {
                "Director": [
                    self.list_files,
                    self.read_file,
                    self.read_board,
                    self.update_board,
                    self.library_search,
                    self.review_findings,
                    self.recall,
                    self.remember,
                    self.ask_human,
                    self.handoff_to,
                    self.complete_task,
                ],
                "Engineer": [
                    self.list_files,
                    self.read_file,
                    self.write_file,
                    self.edit_file,
                    self.read_board,
                    self.update_board,
                    self.read_document,
                    self.index_workspace,
                    self.library_add,
                    self.library_search,
                    self.search_literature,
                    self.fetch_url,
                    self.download_file,
                    self.add_finding,
                    self.review_findings,
                    self.export_report,
                    self.detect_environment,
                    self.run_command,
                    self.describe_image,
                    self.remember,
                    self.recall,
                    self.ask_human,
                    self.handoff_to,
                ],
                "Reviewer": [
                    self.list_files,
                    self.read_file,
                    self.read_board,
                    self.read_document,
                    self.library_search,
                    self.fetch_url,
                    self.review_findings,
                    self.verify_finding,
                    self.run_command,
                    self.remember,
                    self.recall,
                    self.add_lesson,
                    self.ask_human,
                    self.handoff_to,
                    self.complete_task,
                ],
            }
        return {fn.__name__: fn for fn in mapping[role]}

    def tool_schemas_for_role(self, role: str, mode: WorkMode) -> list[dict[str, Any]]:
        return [function_to_tool_schema(fn) for fn in self.tools_for_role(role, mode).values()]
