"""Human-in-the-loop security policy, path sandboxing, network guard, and atomic backups."""

from __future__ import annotations

import ast
import difflib
import json
import os
import re
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from .config import ApprovalMode, Budgets
from .projects import ProjectMeta
from .storage import ProjectStore

LOW_RISK_CATEGORIES = {"read", "search_local", "recall", "git_read", "status"}

_LOCAL_URL_RE = re.compile(r"https?://(?:localhost|127\.0\.0\.1|\[::1\])[^\s'\"<>)]*", re.I)
_NET_RE = re.compile(
    r"https?://|\b(?:requests|urllib\d?|httpx|aiohttp|socket|ftplib|smtplib|paramiko|selenium|playwright|"
    r"webbrowser|curl|wget|Invoke-WebRequest|Invoke-RestMethod|iwr|irm|winget|choco)\b|"
    r"\bgit\s+(?:clone|pull|fetch|push)\b|\bpip\d?\s+install\b|\bnpm\s+(?:install|i)\b|"
    r"\bollama\s+pull\b|\bapt(?:-get)?\s+install\b",
    re.I,
)


def detect_network_primitives(text: str) -> list[str]:
    cleaned = _LOCAL_URL_RE.sub("", text or "")
    return sorted({m.group(0).lower().strip() for m in _NET_RE.finditer(cleaned)})[:8]


@dataclass
class PendingApproval:
    request_id: str
    kind: str  # "approval" | "question"
    category: str
    actor: str
    title: str
    detail: str
    diff: str = ""
    event: threading.Event = field(default_factory=threading.Event)
    decision: str = "deny"  # "allow" | "always" | "deny"
    note: str = ""


class PolicyEngine:
    """Enforces sandboxing, offline mode, budgets, atomic backups, and human approval gates."""

    def __init__(
        self,
        project: ProjectMeta,
        store: ProjectStore,
        approval_mode: ApprovalMode = "guarded",
        offline_mode: bool = True,
        budgets: Optional[Budgets] = None,
        on_event: Optional[Callable[[str, dict], None]] = None,
        cli_prompt_fn: Optional[Callable[[PendingApproval], tuple[str, str]]] = None,
    ):
        self.project = project
        self.store = store
        self.approval_mode: ApprovalMode = approval_mode
        self.offline_mode: bool = offline_mode
        self.budgets = budgets or Budgets()
        self.on_event = on_event
        self.cli_prompt_fn = cli_prompt_fn

        self._lock = threading.RLock()
        self.always_allow: set[str] = set()
        self.pending: dict[str, PendingApproval] = {}
        self.net_used = 0
        self.dl_used = 0
        self.cancelled = False

    def reset_run_counters(self) -> None:
        with self._lock:
            self.net_used = 0
            self.dl_used = 0
            self.cancelled = False

    def cancel_pending(self, reason: str = "Run cancelled.") -> None:
        with self._lock:
            self.cancelled = True
            for req in list(self.pending.values()):
                req.decision = "deny"
                req.note = reason
                req.event.set()
            self.pending.clear()

    def resolve_approval(self, request_id: str, decision: str, note: str = "") -> bool:
        with self._lock:
            req = self.pending.get(request_id)
            if not req:
                return False
            req.decision = decision if decision in ("allow", "always", "deny") else "deny"
            req.note = note.strip()
            if req.decision == "always":
                self.always_allow.add(req.category)
            req.event.set()
            self.pending.pop(request_id, None)
        if self.on_event:
            self.on_event(
                "approval_resolved",
                {"request_id": request_id, "decision": req.decision, "note": req.note},
            )
        return True

    def list_pending(self) -> list[dict]:
        with self._lock:
            return [
                {
                    "request_id": r.request_id,
                    "kind": r.kind,
                    "category": r.category,
                    "actor": r.actor,
                    "title": r.title,
                    "detail": r.detail,
                    "diff": r.diff,
                }
                for r in self.pending.values()
            ]

    def needs_approval(self, category: str) -> bool:
        if self.approval_mode == "autonomous":
            return category in ("outside_workspace", "network", "download", "delete")
        if category in self.always_allow:
            return False
        if self.approval_mode == "guarded" and category in LOW_RISK_CATEGORIES:
            return False
        return True

    def request_approval(
        self,
        category: str,
        actor: str,
        title: str,
        detail: str,
        diff: str = "",
    ) -> tuple[bool, str]:
        if self.cancelled:
            return False, "Run was cancelled."
        if not self.needs_approval(category):
            return True, ""

        req = PendingApproval(
            request_id=uuid.uuid4().hex[:10],
            kind="approval",
            category=category,
            actor=actor,
            title=title,
            detail=detail,
            diff=diff,
        )
        if self.cli_prompt_fn is not None:
            decision, note = self.cli_prompt_fn(req)
            if decision == "always":
                self.always_allow.add(category)
            allowed = decision in ("allow", "always")
            self.store.log_audit(actor, category, title, "approved" if allowed else "denied", note)
            return allowed, note

        with self._lock:
            self.pending[req.request_id] = req
        if self.on_event:
            self.on_event(
                "approval_needed",
                {
                    "request_id": req.request_id,
                    "kind": req.kind,
                    "category": req.category,
                    "actor": req.actor,
                    "title": req.title,
                    "detail": req.detail,
                    "diff": req.diff,
                },
            )
        while not req.event.wait(timeout=0.3):
            if self.cancelled:
                with self._lock:
                    self.pending.pop(req.request_id, None)
                return False, "Run stopped by user."
        allowed = req.decision in ("allow", "always")
        self.store.log_audit(actor, category, title, "approved" if allowed else "denied", req.note)
        return allowed, req.note

    def ask_human(self, actor: str, question: str) -> str:
        if self.cancelled:
            return "(Run stopped by user.)"
        req = PendingApproval(
            request_id=uuid.uuid4().hex[:10],
            kind="question",
            category="question",
            actor=actor,
            title=f"Question from {actor}",
            detail=question,
        )
        if self.cli_prompt_fn is not None:
            decision, note = self.cli_prompt_fn(req)
            return note.strip() or "(No answer provided.)"
        with self._lock:
            self.pending[req.request_id] = req
        if self.on_event:
            self.on_event(
                "approval_needed",
                {
                    "request_id": req.request_id,
                    "kind": req.kind,
                    "category": req.category,
                    "actor": req.actor,
                    "title": req.title,
                    "detail": req.detail,
                    "diff": "",
                },
            )
        while not req.event.wait(timeout=0.3):
            if self.cancelled:
                with self._lock:
                    self.pending.pop(req.request_id, None)
                return "(Run stopped by user.)"
        if req.decision == "deny" and not req.note:
            return "(User declined to answer.)"
        return req.note or "(Empty answer.)"

    # ------------------------------------------------------------------
    # Network Guard
    # ------------------------------------------------------------------
    def check_network(self, actor: str, tool: str, target: str, is_download: bool = False) -> tuple[bool, str]:
        if self.offline_mode:
            self.store.log_audit(actor, "network", target, "blocked_offline", tool)
            return False, "Offline Mode is enabled. Use ask_human if online access is required."
        if is_download and self.dl_used >= self.budgets.max_downloads:
            self.store.log_audit(actor, "download", target, "blocked_budget", tool)
            return False, f"Download budget exhausted ({self.dl_used}/{self.budgets.max_downloads})."
        if self.net_used >= self.budgets.max_network_requests:
            self.store.log_audit(actor, "network", target, "blocked_budget", tool)
            return False, f"Network request budget exhausted ({self.net_used}/{self.budgets.max_network_requests})."

        category = "download" if is_download else "network"
        ok, note = self.request_approval(
            category=category,
            actor=actor,
            title=f"{tool}: {target[:100]}",
            detail=target,
        )
        if not ok:
            return False, f"Denied by user. {note}".strip()
        with self._lock:
            self.net_used += 1
            if is_download:
                self.dl_used += 1
        return True, note

    # ------------------------------------------------------------------
    # Path Sandbox & Backups
    # ------------------------------------------------------------------
    def resolve_path(self, raw_path: str, actor: str, write: bool = False) -> Path:
        cleaned = (raw_path or "").strip().strip('"').strip("'")
        if not cleaned:
            raise ValueError("Path cannot be empty.")
        ws = self.project.workspace_dir.resolve()
        candidate = (ws / cleaned).resolve() if not Path(cleaned).is_absolute() else Path(cleaned).resolve()

        try:
            inside = os.path.commonpath([str(candidate), str(ws)]) == str(ws)
        except ValueError:
            inside = False

        if candidate == ws and write:
            raise ValueError("Specify a file path inside the workspace, not the workspace root.")

        if not inside:
            if write:
                raise PermissionError(f"Write blocked outside project workspace: {candidate}")
            ok, note = self.request_approval(
                category="outside_workspace",
                actor=actor,
                title=f"Read external path: {candidate.name}",
                detail=f"{actor} requests read access outside workspace:\n{candidate}",
            )
            if not ok:
                raise PermissionError(f"Denied external read: {note}".strip())
        return candidate

    def backup_file(self, path: Path) -> Optional[str]:
        if not path.is_file():
            return None
        self.project.backups_dir.mkdir(parents=True, exist_ok=True)
        try:
            rel = str(path.relative_to(self.project.workspace_dir))
        except ValueError:
            rel = path.name
        safe_rel = re.sub(r"[^\w.\-]+", "__", rel)
        stamp = int(time.time() * 1000)
        dest = self.project.backups_dir / f"{safe_rel}.{stamp}.bak"
        while dest.exists():
            stamp += 1
            dest = self.project.backups_dir / f"{safe_rel}.{stamp}.bak"
        shutil.copy2(path, dest)
        self._record_recovery_index(self.project.backups_dir, dest.name, rel)
        return dest.name

    def trash_file(self, path: Path) -> Path:
        self.project.trash_dir.mkdir(parents=True, exist_ok=True)
        try:
            rel = path.relative_to(self.project.workspace_dir).as_posix()
        except ValueError:
            rel = path.name
        dest = self.project.trash_dir / f"{int(time.time() * 1000)}_{path.name}"
        while dest.exists():
            dest = self.project.trash_dir / f"{int(time.time() * 1000) + 1}_{path.name}"
        shutil.move(str(path), str(dest))
        self._record_recovery_index(self.project.trash_dir, dest.name, rel)
        return dest

    def _record_recovery_index(self, folder: Path, key: str, rel_path: str) -> None:
        idx_file = folder / "index.json"
        try:
            data = json.loads(idx_file.read_text(encoding="utf-8")) if idx_file.is_file() else {}
        except Exception:
            data = {}
        data[key] = rel_path.replace("\\", "/")
        idx_file.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def _read_recovery_index(self, folder: Path) -> dict[str, str]:
        idx_file = folder / "index.json"
        if not idx_file.is_file():
            return {}
        try:
            return json.loads(idx_file.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def list_backups(self, limit: int = 40) -> list[dict]:
        bdir = self.project.backups_dir
        if not bdir.is_dir():
            return []
        idx = self._read_recovery_index(bdir)
        files = sorted((p for p in bdir.iterdir() if p.is_file() and p.name.endswith(".bak")), key=lambda p: p.stat().st_mtime, reverse=True)
        out = []
        for p in files[:limit]:
            rel = idx.get(p.name) or re.sub(r"\.\d+\.bak$", "", p.name).replace("__", "/")
            out.append({"name": p.name, "rel_path": rel, "size": p.stat().st_size, "mtime": int(p.stat().st_mtime)})
        return out

    def restore_backup(self, name: str) -> str:
        bdir = self.project.backups_dir
        src = (bdir / Path(name).name).resolve()
        if not src.is_file() or os.path.commonpath([str(src), str(bdir.resolve())]) != str(bdir.resolve()):
            raise FileNotFoundError(f"Backup '{name}' not found.")
        idx = self._read_recovery_index(bdir)
        rel = idx.get(src.name) or re.sub(r"\.\d+\.bak$", "", src.name).replace("__", "/")
        target = self.resolve_path(rel, "Human", write=True)
        if target.is_file():
            self.backup_file(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
        self.store.log_audit("Human", "restore", rel, "ok", f"from={src.name}")
        return rel

    def list_trash(self, limit: int = 40) -> list[dict]:
        tdir = self.project.trash_dir
        if not tdir.is_dir():
            return []
        idx = self._read_recovery_index(tdir)
        files = sorted((p for p in tdir.iterdir() if p.is_file() and p.name != "index.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        out = []
        for p in files[:limit]:
            rel = idx.get(p.name) or re.sub(r"^\d+_", "", p.name)
            out.append({"name": p.name, "rel_path": rel, "size": p.stat().st_size, "mtime": int(p.stat().st_mtime)})
        return out

    def restore_trash(self, name: str) -> str:
        tdir = self.project.trash_dir
        src = (tdir / Path(name).name).resolve()
        if not src.is_file() or os.path.commonpath([str(src), str(tdir.resolve())]) != str(tdir.resolve()):
            raise FileNotFoundError(f"Trashed item '{name}' not found.")
        idx = self._read_recovery_index(tdir)
        rel = idx.get(src.name) or re.sub(r"^\d+_", "", src.name)
        target = self.resolve_path(rel, "Human", write=True)
        if target.is_file():
            self.backup_file(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(target))
        self.store.log_audit("Human", "restore_trash", rel, "ok", f"from={src.name}")
        return rel

    @staticmethod
    def validate_python_syntax(path: Path, content: str) -> Optional[str]:
        if path.suffix.lower() != ".py":
            return None
        try:
            ast.parse(content)
            return None
        except (SyntaxError, ValueError) as e:
            return f"Python syntax error on line {getattr(e, 'lineno', '?')}: {getattr(e, 'msg', e)}"

    @staticmethod
    def unified_diff(old: str, new: str, filename: str, max_lines: int = 120) -> str:
        lines = list(
            difflib.unified_diff(
                old.splitlines(keepends=True),
                new.splitlines(keepends=True),
                fromfile=f"a/{filename}",
                tofile=f"b/{filename}",
                n=2,
            )
        )
        if not lines:
            return "(no textual diff)"
        clipped = lines[:max_lines]
        suffix = "\n... [diff truncated]" if len(lines) > max_lines else ""
        return "".join(clipped) + suffix
