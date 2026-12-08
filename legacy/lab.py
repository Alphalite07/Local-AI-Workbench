#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ALPHA COMMAND CENTER (COMPLETE MASTER EDITION - BUGFIXED)
=========================================================
Arthur (Director) + Alice (Engineer/Researcher) + Amber (QA/Skeptic) + YOU (Alpha).
"""
import ast
import atexit
import shlex
import textwrap
import base64
import html as htmllib
import importlib.metadata
import importlib.util
import math
import sqlite3
import xml.etree.ElementTree as ET
import zipfile
import tarfile
import difflib
import hashlib
import json
import logging
import os
import platform
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import warnings
from array import array
from collections import deque
from datetime import datetime
from html.parser import HTMLParser

try:
    import numpy as _np
except Exception:
    _np = None

ORIG_STDOUT = sys.stdout
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import tkinter as tk
from tkinter import messagebox, scrolledtext, ttk

import autogen
import autogen.agentchat.conversable_agent
import autogen.agentchat.groupchat
import autogen.token_count_utils
from autogen.coding import LocalCommandLineCodeExecutor

try:
    from autogen.coding import CommandLineCodeResult
except ImportError:
    from autogen.coding.base import CodeResult as CommandLineCodeResult

logging.getLogger("autogen.oai.client").setLevel(logging.ERROR)
warnings.filterwarnings("ignore", category=UserWarning)

for _n in ("num_tokens_from_messages", "_num_token_from_messages", "count_token"):
    setattr(autogen.token_count_utils, _n, lambda *a, **k: 0)
for _m in (autogen.agentchat.groupchat, autogen.agentchat.conversable_agent):
    setattr(_m, "num_tokens_from_messages", lambda *a, **k: 0)

# =====================================================================================
# 1. CONFIGURATION
# =====================================================================================
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/")
ARTHUR_MODEL = os.getenv("ARTHUR_MODEL", "qwen3.5:9b")
ALICE_MODEL = os.getenv("ALICE_MODEL", "qwen2.5-coder:7b")
AMBER_MODEL = os.getenv("AMBER_MODEL", "qwen3.5:9b")
STREAM = os.getenv("STREAM", "1") == "1"
HISTORY_KEEP = int(os.getenv("HISTORY_KEEP", "30"))
HISTORY_CHARS = int(os.getenv("HISTORY_CHARS", "24000"))
CHECKPOINT_EVERY = int(os.getenv("CHECKPOINT_EVERY", "24"))
EXEC_TIMEOUT = int(os.getenv("EXEC_TIMEOUT", "120"))
MAX_LESSONS = 12
HUGE = 10 ** 9
DOWNLOAD_MAX_MB = int(os.getenv("DOWNLOAD_MAX_MB", "1024"))
SANDBOX = os.getenv("SANDBOX", "local").strip().lower()
DOCKER_IMAGE = os.getenv("DOCKER_IMAGE", "python:3.11-slim")
EMBED_MODEL = os.getenv("EMBED_MODEL", "nomic-embed-text")
VISION_MODEL = os.getenv("VISION_MODEL", "")
CONSULT_MODEL = os.getenv("CONSULT_MODEL", "")
OLLAMA_CTX = int(os.getenv("OLLAMA_CTX", "8192"))
SANDBOX_ERROR = ""
AUTO_RETRO = os.getenv("AUTO_RETRO", "1") == "1"

WORK_DIR = os.path.abspath("ai_workspace")
MEM_DIR = os.path.abspath("ai_memory")
os.makedirs(WORK_DIR, exist_ok=True)
os.makedirs(MEM_DIR, exist_ok=True)
DOWNLOAD_DIR = os.path.join(WORK_DIR, "downloads")
SKILLS_DIR = os.path.join(WORK_DIR, "skills")
SNAPSHOT_DIR = os.path.join(WORK_DIR, ".snapshots")
os.makedirs(DOWNLOAD_DIR, exist_ok=True)
os.makedirs(SKILLS_DIR, exist_ok=True)
os.makedirs(SNAPSHOT_DIR, exist_ok=True)

if not os.path.exists(os.path.join(WORK_DIR, ".git")):
    try: subprocess.run(["git", "init"], cwd=WORK_DIR, capture_output=True)
    except Exception: pass
_gi = os.path.join(WORK_DIR, ".gitignore")
if not os.path.exists(_gi):
    try:
        with open(_gi, "w", encoding="utf-8") as _f: _f.write(".snapshots/\n.backups/\n.trash/\n.logs/\n.tmp/\ndownloads/\n__pycache__/\n*.bak\n")
    except Exception: pass

HUMAN_TAG = "**[LIVE HUMAN OVERRIDE]:**"
SYSTEM_TAG = "**[SYSTEM]:**"
CODE_RE = re.compile(r"```(?:python|py)\b", re.I)
TERMINATE_RE = re.compile(r"\bTERMINATE\b[\s.!*`]*$")
TARGET_RE = re.compile(r"^\s*(?:\*\*)?@?(arthur|alice|amber)\b", re.I)
THINK_RE = re.compile(r"<think>.*?</think>", re.S)
ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

LOW_RISK_KINDS = {"read", "recall", "remember", "library", "search_library", "git_read", "vram_read", "verify"}

log_q = queue.Queue()
tts_queue = queue.Queue()

class Tee:
    def __init__(self, stream): self.stream = stream
    def write(self, s):
        try: self.stream.write(s)
        except Exception: pass
        if s: log_q.put((s, None))
        return len(s) if s else 0
    def flush(self):
        try: self.stream.flush()
        except Exception: pass
    def __getattr__(self, item): return getattr(self.stream, item)

sys.stdout = Tee(sys.stdout)

def msg_text(m):
    c = m.get("content")
    if isinstance(c, str): return c
    if isinstance(c, list): return " ".join(p.get("text", "") for p in c if isinstance(p, dict))
    return ""

def http_json(url, payload=None, timeout=180, method="POST"):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json", "Authorization": "Bearer ollama"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())

def _cut(s, n):
    s = s or ""
    return s if len(s) <= n else s[:n] + "…"

def _norm(s):
    s = (s or "").translate(str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'", "–": "-", "—": "-", "…": "..."}))
    return re.sub(r"\s+", " ", s).strip().lower()

# =====================================================================================
# 2. PERSISTENT MEMORY
# =====================================================================================
class Memory:
    def __init__(self, folder):
        self.dir = folder
        self.lock = threading.RLock()
        self.facts_path = os.path.join(folder, "shared_memory.jsonl")
        self.lessons_path = os.path.join(folder, "lessons.json")
        self.state_path = os.path.join(folder, "state.json")
        self.log_path = os.path.join(folder, f"session_{datetime.now():%Y%m%d_%H%M%S}.jsonl")
        self.facts = self._load_jsonl(self.facts_path)
        self.lessons = self._load_json(self.lessons_path, {"Arthur": [], "Alice": [], "Amber": []})
        self.state = self._load_json(self.state_path, {"objective": ""})

    @staticmethod
    def _load_json(path, default):
        try:
            with open(path, "r", encoding="utf-8") as f: return json.load(f)
        except Exception: return default

    @staticmethod
    def _load_jsonl(path):
        out = []
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    try: out.append(json.loads(line))
                    except Exception: pass
        return out

    def _save(self, path, obj):
        with open(path, "w", encoding="utf-8") as f: json.dump(obj, f, indent=2, ensure_ascii=False)

    def add_fact(self, author, text, kind="note", tags=""):
        with self.lock:
            fid = max([f["id"] for f in self.facts], default=0) + 1
            entry = {"id": fid, "ts": datetime.now().isoformat(timespec="seconds"), "author": author, "kind": kind, "tags": tags, "text": text.strip()}
            self.facts.append(entry)
            with open(self.facts_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            return fid

    def delete_fact(self, fid):
        with self.lock:
            before = len(self.facts)
            self.facts = [f for f in self.facts if f["id"] != fid]
            if len(self.facts) == before: return False
            with open(self.facts_path, "w", encoding="utf-8") as f:
                for e in self.facts: f.write(json.dumps(e, ensure_ascii=False) + "\n")
            return True

    def recent(self, n=5): return self.facts[-n:]

    def search(self, query, limit=8):
        with self.lock:
            words = set(re.findall(r"\w+", (query or "").lower()))
            if not words: return self.facts[-limit:][::-1]
            scored = []
            for i, f in enumerate(self.facts):
                hay = set(re.findall(r"\w+", (f["text"] + " " + f.get("tags", "") + " " + f["kind"]).lower()))
                s = len(words & hay)
                if s: scored.append((s, i, f))
            scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
            return [f for _, _, f in scored[:limit]]

    def add_lesson(self, to, text, source):
        with self.lock:
            lst = self.lessons.setdefault(to, [])
            if any(_norm(l["text"]) == _norm(text) for l in lst): return None
            lid = max([l["id"] for l in lst], default=0) + 1
            lst.append({"id": lid, "text": text.strip(), "from": source, "ts": datetime.now().isoformat(timespec="seconds")})
            self._save(self.lessons_path, self.lessons)
            return lid

    def remove_lesson(self, to, lid):
        with self.lock:
            lst = self.lessons.get(to, [])
            new = [l for l in lst if l["id"] != lid]
            if len(new) == len(lst): return False
            self.lessons[to] = new
            self._save(self.lessons_path, self.lessons)
            return True

    def lessons_for(self, name, k=MAX_LESSONS): return self.lessons.get(name, [])[-k:]

    def log_task(self, rec):
        with self.lock:
            with open(os.path.join(self.dir, "scorecard.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def tasks(self): return self._load_jsonl(os.path.join(self.dir, "scorecard.jsonl"))

    def rate_last(self, rating, note=""):
        with self.lock:
            ts = self.tasks()
            if not ts: return False
            ts[-1]["rating"], ts[-1]["note"] = rating, note
            with open(os.path.join(self.dir, "scorecard.jsonl"), "w", encoding="utf-8") as f:
                for t in ts: f.write(json.dumps(t, ensure_ascii=False) + "\n")
            return True

    def set_objective(self, text):
        self.state["objective"] = text
        self._save(self.state_path, self.state)

    def log(self, msg):
        try:
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": datetime.now().isoformat(timespec="seconds"), **msg}, ensure_ascii=False, default=str) + "\n")
        except Exception: pass

memory = Memory(MEM_DIR)

# =====================================================================================
# 3. BACKGROUND WATCHERS & SCHEDULER
# =====================================================================================
class AutoRAGWatchdog:
    """Indexes NEW or CHANGED documents the human puts in the workspace. Never indexes generated output
    (reports, charts, skills, the project board): that would let the agents cite their own writing as a source."""
    SKIP_DIRS = {"__pycache__", "downloads", "reports", "charts", "skills", "node_modules"}
    EXTS = (".pdf", ".txt", ".md", ".csv", ".docx", ".xlsx")

    def __init__(self, workspace):
        self.workspace = workspace
        self.indexed_mtimes = {}
        self.running = True
        threading.Thread(target=self.poll, daemon=True).start()

    def poll(self):
        while self.running:
            time.sleep(15)
            try:
                if not ctl.autorag or ctl.stop_flag.is_set() or not os.path.exists(self.workspace):
                    continue
                done = 0
                for root, dirs, files in os.walk(self.workspace):
                    if done >= 3:
                        break
                    dirs[:] = [d for d in dirs if not d.startswith(".") and d not in self.SKIP_DIRS]
                    for file in files:
                        if done >= 3:
                            break                                     # at most 3 files per poll: never hog Ollama
                        if not file.lower().endswith(self.EXTS) or file == "project_board.md":
                            continue
                        path = os.path.join(root, file)
                        st = os.stat(path)
                        if self.indexed_mtimes.get(path, -1) >= st.st_mtime:
                            continue
                        self.indexed_mtimes[path] = st.st_mtime
                        if st.st_size > 25 * 1024 * 1024:
                            continue
                        txt, _ = extract_text(path)
                        if txt:
                            rel = os.path.relpath(path, self.workspace)
                            LIB.add_doc(file, rel, f"file://{rel}", txt[:2_000_000])
                            done += 1
                            ctl.log(f"Auto-RAG: indexed '{file}' (turn off with /autorag off).", "system")
            except Exception:
                continue

watchdog = None

def tts_worker():
    try:
        import pyttsx3
        try:
            import pythoncom
            pythoncom.CoInitialize()
        except Exception:
            pass
        engine = pyttsx3.init()
        engine.setProperty("rate", 230)
        while True:
            item = tts_queue.get()
            if item is None:
                break
            if isinstance(item, tuple) and item and item[0] == "rate":
                try:
                    engine.setProperty("rate", int(item[1]))
                except Exception as e:
                    _tts_ctl_log(f"TTS rate change failed: {e}")
                continue
            try:
                engine.say(item)
                engine.runAndWait()
            except Exception as e:
                _tts_ctl_log(f"TTS speech playback error: {e}")
    except Exception as e:
        _tts_ctl_log(f"TTS engine failed to start: {e}. Run: pip install pyttsx3 pywin32")


WATCH_PATH = os.path.join(MEM_DIR, "watches.json")
WATCH_LOCK = threading.RLock()

def load_watches():
    try:
        with open(WATCH_PATH, "r", encoding="utf-8") as f: return json.load(f)
    except Exception: return []

def save_watches(ws):
    with open(WATCH_PATH, "w", encoding="utf-8") as f: json.dump(ws, f, indent=2, ensure_ascii=False)

def _watch_tick():
    if not (ctl.waiting and ctl.running.is_set() and ctl.inbox.empty() and not ctl.bench): return
    now = time.time()
    with WATCH_LOCK:
        ws = load_watches()
        for w in ws:
            if now - w.get("last_run", 0) < w["every_hours"] * 3600: continue
            w["last_run"] = now
            save_watches(ws)
            if not ctl.internet:
                ctl.log(f"⏰ Watch '{w['name']}' due but Offline Mode is ON. Skipped.", "system")
                return
            ctl.log(f"⏰ Watch '{w['name']}' fired.", "system")
            ctl.bell = True
            ctl.begin_task(f"watch: {w['name']}")
            ctl.in_retro = True
            ctl.queue_msg("system", f"Alice, scheduled watch '{w['name']}': run search(query={w['query']!r}, source={w['source']!r}), remember() anything new. Amber: verify it, then TERMINATE.")
            return

def watch_scheduler():
    while True:
        time.sleep(20)
        try: _watch_tick()
        except Exception: pass



# =====================================================================================
# 4. CONTROLLER & SAFETY GATES
# =====================================================================================
class Controller:
    def __init__(self):
        self.running = threading.Event(); self.running.set()
        self.stop_flag = threading.Event()
        self.step_event = threading.Event()
        self.step_mode = False
        self.approval_mode = os.getenv("APPROVAL_MODE", "risky")
        self.always_allow = set()
        self.inbox = queue.Queue(); self.gui_requests = queue.Queue()
        self.status, self.busy, self.bell = "Starting…", False, False
        self.round = self.since_checkpoint = self.task_start_round = 0
        self.objective = memory.state.get("objective", "")
        self.caller = "Arthur"; self.last_agent = None
        self.waiting = True; self.done = False; self.alpha_task = "wait"
        self.auto_paused = False; self.fail_streak = 0
        self.blank = {}; self.synced = True
        self.auto_retro = AUTO_RETRO; self.in_retro = False
        self.internet = False
        self.net_budget = int(os.getenv("NET_BUDGET", "60"))
        self.dl_budget = int(os.getenv("DL_BUDGET", "10"))
        self.time_budget_min = int(os.getenv("TIME_BUDGET_MIN", "90"))
        self.net_used = self.dl_used = 0; self.time_warned = False
        self.persona = "dev"; self.task = None; self.bench = deque(); self.bg_tasks = {}
        self.boxes = {"Arthur": [], "Alice": [], "Amber": []}
        self.models = {"Arthur": ARTHUR_MODEL, "Alice": ALICE_MODEL, "Amber": AMBER_MODEL}
        self.no_think = {"Arthur": os.getenv("ARTHUR_NO_THINK") == "1", "Alice": os.getenv("ALICE_NO_THINK") == "1", "Amber": os.getenv("AMBER_NO_THINK") == "1"}
        self.tts_enabled = False
        self.autorag = os.getenv("AUTORAG", "1") == "1"
        self.gui_calls = queue.Queue(); self.app = None
        self.master_directives = {"Arthur": "", "Alice": "", "Amber": ""}

    def log(self, text, tag="system"):
        log_q.put((text + "\n", tag))
        try: ORIG_STDOUT.write(f"[{tag}] {text}\n")
        except Exception: pass
        if self.tts_enabled and tag in ("arthur", "alice", "amber"):
            clean_text = re.sub(r'```.*?```', 'code block', text, flags=re.S)
            clean_text = re.sub(r'https?://\S+', 'link', clean_text)
            tts_queue.put(clean_text)

    def set_status(self, text, busy=False): self.status, self.busy = text, busy

    def pause(self, reason=None, system=False):
        self.running.clear(); self.auto_paused = system
        if reason: self.log(f"⏸ {reason}", "system"); self.bell = True

    def resume(self): self.running.set(); self.auto_paused = False; self.since_checkpoint = 0

    def stop(self): self.stop_flag.set(); self.running.set(); self.step_event.set()

    def gate(self, is_agent):
        while not self.running.is_set():
            if self.stop_flag.is_set(): return False
            self.set_status("Paused - press Resume", False)
            self.running.wait(0.3)
        if self.stop_flag.is_set(): return False
        if self.step_mode and is_agent:
            self.step_event.clear(); self.set_status("Step mode - press Next", False)
            while not self.step_event.is_set():
                if self.stop_flag.is_set(): return False
                if not self.inbox.empty(): break
                self.step_event.wait(0.3)
        return not self.stop_flag.is_set()

    def queue_msg(self, kind, text): self.inbox.put((kind, text)); self.step_event.set()

    def take_inbox(self, block):
        while True:
            try:
                kind, text = self.inbox.get(timeout=0.25)
                self.waiting = False
                return kind, text
            except queue.Empty:
                if self.stop_flag.is_set() or not block: return None

    def needs_approval(self, kind):
        if self.approval_mode == "auto" or kind in self.always_allow: return False
        if self.approval_mode == "risky" and kind in LOW_RISK_KINDS: return False
        return True

    def _request(self, req):
        self.gui_requests.put(req); self.bell = True
        while True:                                   # poll, so "End session" releases a pending approval at once
            try: return req["reply"].get(timeout=0.3)
            except queue.Empty:
                if self.stop_flag.is_set(): return ("deny", "Session stopped by human.")

    def ask(self, kind, detail, agent=None):
        if not self.needs_approval(kind): return True, ""
        agent = agent or self.caller
        self.set_status(f"Waiting for YOUR approval: {agent} -> {kind}", False)
        decision, note = self._request({"type": "approve", "kind": kind, "agent": agent, "detail": detail, "reply": queue.Queue(1)})
        if decision == "always":
            self.always_allow.add(kind)
            self.log(f"'{kind}' actions are now auto-allowed.", "system")
        allowed = decision in ("allow", "always")
        if not allowed: self.bump("denied")
        return allowed, note

    def ask_text(self, question, agent=None):
        agent = agent or self.caller
        self.set_status(f"{agent} is asking YOU a question", False)
        decision, text = self._request({"type": "question", "kind": "question", "agent": agent, "detail": question, "reply": queue.Queue(1)})
        if decision == "deny" and not text.strip(): return "(The human chose not to answer.)"
        return text.strip() or "(empty answer)"

    def request_edit(self, draft_text, agent=None):
        agent = agent or self.caller
        self.set_status(f"{agent} requests YOU to review a document inline", False)
        decision, edited_text = self._request({"type": "edit", "kind": "inline edit", "agent": agent, "detail": draft_text, "reply": queue.Queue(1)})
        if decision == "deny": return "(The human declined to review.)"
        return edited_text

    def begin_task(self, text):
        self.task = {"text": text.strip()[:200], "ts": time.time(), "round": self.round, "fails": 0, "blanks": 0, "denied": 0, "net": 0, "persona": self.persona}
        self.task_start_round = self.round
        self.net_used = self.dl_used = 0; self.time_warned = False

    def bump(self, key, n=1):
        if self.task: self.task[key] += n

    def finish_task(self):
        t, self.task = self.task, None
        if not t: return None
        rec = {"text": t["text"], "ts": datetime.now().isoformat(timespec="seconds"), "rounds": self.round - t["round"], "secs": int(time.time() - t["ts"]), "fails": t["fails"], "blanks": t["blanks"], "denied": t["denied"], "net": t["net"], "persona": t["persona"], "lessons": sum(len(v) for v in memory.lessons.values()), "rating": None}
        memory.log_task(rec)
        return rec

    def set_objective(self, text):
        self.objective = text
        memory.set_objective(text)
        memory.add_fact("Human", f"Objective: {text}", "decision", "objective")

ctl = Controller()

# =====================================================================================
# 5. NETWORKING INTERNALS
# =====================================================================================
NET_LOG = os.path.join(MEM_DIR, "network_log.jsonl")
_UA = {"User-Agent": "Mozilla/5.0 (AlphaCommandCenter)"}
_LOCAL_URL_RE = re.compile(r"https?://(?:localhost|127\.0\.0\.1|\[::1\])[^\s'\"<>)]*", re.I)
NET_RE = re.compile(
    r"https?://|\b(?:requests|urllib\d?|httpx|aiohttp|socket|ftplib|smtplib|paramiko|selenium|playwright|"
    r"webbrowser|curl|wget|Invoke-WebRequest|Invoke-RestMethod|iwr|irm|winget|choco)\b|"
    r"\bgit\s+(?:clone|pull|fetch|push)\b|\bpip\d?\s+install\b|\bnpm\s+(?:install|i)\b|"
    r"\bollama\s+pull\b|\bapt(?:-get)?\s+install\b", re.I)

def net_hits(text):
    cleaned = _LOCAL_URL_RE.sub("", text or "")
    return sorted({m.group(0).lower().strip() for m in NET_RE.finditer(cleaned)})[:6]

def net_banner(text):
    hits = net_hits(text)
    if not hits: return ""
    return ("🌐 NETWORK ACCESS DETECTED (" + ", ".join(hits) + "). Approving this may touch the internet.\n\n")

def netlog(tool, target, outcome, agent=None):
    try:
        with open(NET_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": datetime.now().isoformat(timespec="seconds"), "agent": agent or ctl.caller, "tool": tool, "target": str(target)[:300], "outcome": str(outcome)[:200]}, ensure_ascii=False) + "\n")
    except Exception: pass

def net_tail(n=20):
    try:
        with open(NET_LOG, "r", encoding="utf-8") as f: lines = f.readlines()[-n:]
    except Exception: return "No network activity recorded yet."
    out = []
    for ln in lines:
        try:
            e = json.loads(ln)
            out.append(f"{e['ts']}  {e['agent']:<6} {e['tool']:<20} {e['outcome'][:28]:<28} {e['target'][:90]}")
        except Exception: pass
    return "\n".join(out) or "No network activity recorded yet."

def net_allowed(tool, target, kind="net", detail=None):
    if not ctl.internet:
        netlog(tool, target, "BLOCKED: internet switch is OFF")
        return False, "The human has the internet switched OFF (Offline Mode). Use ask_human to request enabling it."
    if (kind == "download" and ctl.dl_used >= ctl.dl_budget) or ctl.net_used >= ctl.net_budget:
        netlog(tool, target, "BLOCKED: task budget used up")
        ctl.pause(f"Network budget used up ({ctl.net_used}/{ctl.net_budget} reqs, {ctl.dl_used}/{ctl.dl_budget} DL). Use /budget to increase.", system=True)
        return False, "Task network budget is exhausted. Wrap up offline or request budget increase."
    ok, note = ctl.ask(kind, detail or f"{tool}: {target}")
    netlog(tool, target, "approved" if ok else f"denied: {note}")
    if not ok: return False, f"DENIED by human. {note}".strip()
    ctl.net_used += 1
    if kind == "download": ctl.dl_used += 1
    ctl.bump("net")
    return True, note

def _http_get(url, tool, timeout=30, max_bytes=3_000_000):
    netlog(tool, url, "GET")
    with urllib.request.urlopen(urllib.request.Request(url, headers=_UA), timeout=timeout) as r:
        final = r.geturl()
        if final != url:
            netlog(tool, final, "redirected from " + url[:120])
        return r.read(max_bytes), r.headers.get("Content-Type", ""), r.headers.get_content_charset() or "utf-8", final

def safe_path(name):
    name = (name or "").strip().strip('"').strip("'")
    if not name: raise ValueError("Empty filename.")
    full = os.path.abspath(os.path.join(WORK_DIR, name))
    try: ok = os.path.commonpath([full, WORK_DIR]) == WORK_DIR
    except ValueError: ok = False
    if not ok or full == WORK_DIR: raise ValueError("Path must stay inside the workspace.")
    return full

def resolve_path(name, action):
    name = (name or "").strip().strip('"').strip("'")
    if not name: raise ValueError("Empty filename.")
    full = os.path.abspath(os.path.join(WORK_DIR, name))
    try: inside = os.path.commonpath([full, WORK_DIR]) == WORK_DIR
    except ValueError: inside = False
    if full == WORK_DIR: raise ValueError("Give a file name, not the workspace folder.")
    if not inside:
        ok, note = ctl.ask("outside", f"⚠ {ctl.caller} wants to {action} a file OUTSIDE the workspace:\n{full}")
        if not ok: raise PermissionError(f"DENIED by human. {note}".strip())
    return full

def _visible_files():
    out = []
    for root, dirs, files in os.walk(WORK_DIR):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "__pycache__" and d != ".snapshots" and d != ".git"]
        for fn in files: out.append(os.path.relpath(os.path.join(root, fn), WORK_DIR))
    return sorted(out)

def workspace_has_files(): return bool(_visible_files())

def _backup(path):
    """Copies a file into .backups with a millisecond stamp that is guaranteed unique (two backups in the same second
    used to overwrite each other)."""
    bdir = os.path.join(WORK_DIR, ".backups")
    os.makedirs(bdir, exist_ok=True)
    try:
        rel = os.path.relpath(path, WORK_DIR)
    except ValueError:
        rel = path
    rel = re.sub(r"[^\w.\-]+", "__", rel)
    stamp = int(time.time() * 1000)
    dest = os.path.join(bdir, f"{rel}.{stamp}.bak")
    while os.path.exists(dest):
        stamp += 1
        dest = os.path.join(bdir, f"{rel}.{stamp}.bak")
    shutil.copy2(path, dest)
    return os.path.basename(dest)

# =====================================================================================
# 6. SQLITE RAG & LOCAL RESEARCH ENGINE
# =====================================================================================
API = {
    "arxiv": "https://export.arxiv.org/api/query",
    "wikipedia": "https://en.wikipedia.org/w/api.php",
    "pubmed_search": "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
    "pubmed_fetch": "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi",
    "pubmed_summary": "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
    "crossref": "https://api.crossref.org/works",
    "openalex": "https://api.openalex.org/works",
    "semantic_scholar": "https://api.semanticscholar.org/graph/v1/paper/search"
}

def base_domain(u):
    n = urllib.parse.urlparse(u).netloc.lower().split("@")[-1].split(":")[0]
    labels = n.split(".")
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in ("co", "com", "org", "ac", "gov", "edu", "net"):
        return ".".join(labels[-3:])
    return ".".join(labels[-2:]) if len(labels) >= 2 else n

def chunk_text(text, size=900, overlap=120):
    text = re.sub(r"[ \t]+", " ", text or "").strip()
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks, cur = [], ""
    for p in paras:
        while len(p) > size:
            cut = p.rfind(". ", 0, size)
            cut = cut + 1 if cut > size * 0.5 else size
            piece, p = p[:cut].strip(), p[cut:].strip()
            if cur: chunks.append(cur); cur = ""
            chunks.append(piece)
        if len(cur) + len(p) + 2 <= size: cur = (cur + "\n\n" + p).strip()
        else:
            if cur: chunks.append(cur)
            cur = p
    if cur: chunks.append(cur)
    return [(chunks[i - 1][-overlap:] + " " + c) if (i and overlap) else c for i, c in enumerate(chunks)]

_embed_warned = False

def embed_texts(texts):
    global _embed_warned
    if not EMBED_MODEL or not texts: return None
    out = []
    try:
        for i in range(0, len(texts), 16):
            batch = texts[i:i + 16]
            r = http_json(f"{OLLAMA_URL}/api/embed", {"model": EMBED_MODEL, "input": batch}, timeout=180)
            embs = r.get("embeddings")
            if not embs or len(embs) != len(batch): raise RuntimeError("no embeddings returned")
            out.extend(embs)
    except Exception as e:
        if not _embed_warned:
            _embed_warned = True
            ctl.log(f"ℹ Semantic vector search unavailable ({type(e).__name__}); using keyword search. To enable embeddings: ollama pull {EMBED_MODEL}", "system")
        return None
    res = []
    for v in out:
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        res.append([x / n for x in v])
    return res

class Library:
    def __init__(self, path):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS docs(sid INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT, source TEXT, url TEXT, sha TEXT UNIQUE, added TEXT, chars INTEGER, text TEXT);
            CREATE TABLE IF NOT EXISTS chunks(id INTEGER PRIMARY KEY AUTOINCREMENT, sid INTEGER, idx INTEGER, text TEXT, emb BLOB);
            CREATE TABLE IF NOT EXISTS findings(fid INTEGER PRIMARY KEY AUTOINCREMENT, claim TEXT, refs TEXT, quote TEXT, quote_ok INTEGER, confidence TEXT, status TEXT, note TEXT, author TEXT, ts TEXT);
        """)
        self.db.commit()
        self._cache = None

    def add_doc(self, title, source, url, text):
        sha = hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()
        with self.lock:
            row = self.db.execute("SELECT sid FROM docs WHERE sha=?", (sha,)).fetchone()
            if row: return row[0], 0, False, True
            cur = self.db.execute("INSERT INTO docs(title,source,url,sha,added,chars,text) VALUES(?,?,?,?,?,?,?)",
                                  (title, source, url, sha, datetime.now().isoformat(timespec="seconds"), len(text), text))
            sid = cur.lastrowid
            chunks = chunk_text(text)
            vecs = embed_texts(chunks)
            for i, c in enumerate(chunks):
                blob = array("f", vecs[i]).tobytes() if vecs else None
                self.db.execute("INSERT INTO chunks(sid,idx,text,emb) VALUES(?,?,?,?)", (sid, i, c, blob))
            self.db.commit()
            self._cache = None
            return sid, len(chunks), bool(vecs), False

    def reindex(self):
        with self.lock:
            rows = self.db.execute("SELECT id, text FROM chunks WHERE emb IS NULL").fetchall()
            done = 0
            for i in range(0, len(rows), 32):
                batch = rows[i:i + 32]
                vecs = embed_texts([t for _, t in batch])
                if not vecs: break
                for (cid, _), v in zip(batch, vecs):
                    self.db.execute("UPDATE chunks SET emb=? WHERE id=?", (array("f", v).tobytes(), cid))
                    done += 1
            self.db.commit()
            self._cache = None
            return done, len(rows)

    def doc(self, sid):
        with self.lock:
            r = self.db.execute("SELECT sid,title,source,url,added,chars FROM docs WHERE sid=?", (sid,)).fetchone()
        return dict(zip(("sid", "title", "source", "url", "added", "chars"), r)) if r else None

    def doc_text(self, sid):
        with self.lock:
            r = self.db.execute("SELECT text FROM docs WHERE sid=?", (sid,)).fetchone()
        return r[0] if r else ""

    def list_docs(self):
        with self.lock:
            rows = self.db.execute("SELECT sid,title,source,url,added,chars FROM docs ORDER BY sid").fetchall()
        return [dict(zip(("sid", "title", "source", "url", "added", "chars"), r)) for r in rows]

    def _load(self):
        if self._cache is None:
            items, df = [], {}
            for cid, sid, idx, text, emb in self.db.execute("SELECT id,sid,idx,text,emb FROM chunks").fetchall():
                vec = None
                if emb:
                    vec = array("f")
                    vec.frombytes(emb)
                tf = {}
                for t in re.findall(r"\w+", text.lower()): tf[t] = tf.get(t, 0) + 1
                for t in tf: df[t] = df.get(t, 0) + 1
                items.append({"id": cid, "sid": sid, "idx": idx, "text": text, "vec": vec, "tf": tf})
            mat = None
            if _np is not None:
                with_vec = [it for it in items if it["vec"] is not None]
                if with_vec: mat = (with_vec, _np.array([_np.frombuffer(it["vec"], dtype=_np.float32) for it in with_vec]))
            self._cache = (items, df, mat)
        return self._cache

    def search(self, query, k=5):
        with self.lock:
            items, df, mat = self._load()
            if not items: return [], "empty"
            n = len(items)
            qt = set(re.findall(r"\w+", query.lower()))
            kw = []
            for it in items:
                s = sum((1 + math.log(it["tf"][t])) * math.log(1 + n / df[t]) for t in qt if t in it["tf"])
                if s > 0: kw.append((s, it))
            kw.sort(key=lambda x: x[0], reverse=True)
            ranked = {}
            for r, (_, it) in enumerate(kw[:50]): ranked[it["id"]] = ranked.get(it["id"], 0) + 1 / (60 + r)
            mode = "keyword"
            qv = embed_texts([query]) if any(it["vec"] is not None for it in items) else None
            if qv:
                mode = "hybrid (semantic + keyword)"
                q = qv[0]
                if mat is not None:
                    with_vec, m = mat
                    sims = m @ _np.array(q, dtype=_np.float32)
                    order = sims.argsort()[::-1][:50]
                    vec_rank = [(float(sims[i]), with_vec[i]) for i in order]
                else:
                    vec_rank = sorted(((sum(a * b for a, b in zip(q, it["vec"])), it) for it in items if it["vec"] is not None), key=lambda x: x[0], reverse=True)[:50]
                for r, (_, it) in enumerate(vec_rank): ranked[it["id"]] = ranked.get(it["id"], 0) + 1 / (60 + r)
            by_id = {it["id"]: it for it in items}
            top = sorted(ranked.items(), key=lambda x: x[1], reverse=True)[:k]
            docs = {d["sid"]: d for d in self.list_docs()}
            return [(sc, by_id[cid], docs.get(by_id[cid]["sid"], {})) for cid, sc in top], mode

    def _frow(self, r):
        f = dict(zip(("fid", "claim", "refs", "quote", "quote_ok", "confidence", "status", "note", "author", "ts"), r))
        f["refs"] = json.loads(f["refs"] or "[]")
        f["quote_ok"] = bool(f["quote_ok"])
        return f

    def add_finding(self, claim, refs, quote, quote_ok, confidence, author):
        with self.lock:
            cur = self.db.execute("INSERT INTO findings(claim,refs,quote,quote_ok,confidence,status,note,author,ts) VALUES(?,?,?,?,?,'unverified','',?,?)",
                                  (claim, json.dumps(refs), quote, int(quote_ok), confidence, author, datetime.now().isoformat(timespec="seconds")))
            self.db.commit()
            return cur.lastrowid

    def get_finding(self, fid):
        with self.lock:
            r = self.db.execute("SELECT * FROM findings WHERE fid=?", (fid,)).fetchone()
        return self._frow(r) if r else None

    def findings(self, status=None):
        with self.lock:
            rows = self.db.execute("SELECT * FROM findings" + (" WHERE status=?" if status else "") + " ORDER BY fid", (status,) if status else ()).fetchall()
        return [self._frow(r) for r in rows]

    def extend_finding(self, fid, new_refs, quote, quote_ok):
        with self.lock:
            f = self.get_finding(fid)
            refs = f["refs"] + [r for r in new_refs if r not in f["refs"]]
            q = (f["quote"] + " | " + quote).strip(" |") if quote else f["quote"]
            status = "unverified" if f["status"] == "needs_more_sources" else f["status"]
            self.db.execute("UPDATE findings SET refs=?, quote=?, quote_ok=?, status=? WHERE fid=?", (json.dumps(refs), q, int(f["quote_ok"] or quote_ok), status, fid))
            self.db.commit()

    def set_status(self, fid, status, note):
        with self.lock:
            self.db.execute("UPDATE findings SET status=?, note=? WHERE fid=?", (status, note, fid))
            self.db.commit()

LIB = Library(os.path.join(MEM_DIR, "library.db"))

def ref_domain(ref):
    if re.fullmatch(r"S\d+", ref):
        d = LIB.doc(int(ref[1:]))
        if d and d["url"]: return base_domain(d["url"])
        return f"file:{ref}"
    return base_domain(ref)

def lib_summary():
    fs = LIB.findings()
    c = {}
    for f in fs: c[f["status"]] = c.get(f["status"], 0) + 1
    return f"{len(LIB.list_docs())} sources in library; {len(fs)} findings ({c.get('verified', 0)} verified, {c.get('unverified', 0)} unverified, {c.get('needs_more_sources', 0)} need sources, {c.get('disputed', 0)} disputed)"

def findings_text(status=""):
    fs = LIB.findings(status.strip() or None)
    if not fs: return "No findings recorded yet."
    out = []
    for f in fs:
        doms = sorted({ref_domain(r) for r in f["refs"]})
        out.append(f"F{f['fid']} [{f['status']}] conf={f['confidence']} by {f['author']}\n"
                   f"  claim: {f['claim']}\n  sources: {', '.join(f['refs'])} ({len(doms)} independent domains)\n"
                   f"  quote check: {'OK' if f['quote_ok'] else 'none'}" +
                   (f"\n  note: {f['note']}" if f["note"] else ""))
    return "\n".join(out)[:7000]

def _parse_refs(source_ids):
    refs = []
    for r in re.split(r"[,\s;]+", (source_ids or "").strip()):
        if not r: continue
        refs.append(r.upper() if re.fullmatch(r"[sS]\d+", r) else r)
    return refs

# =====================================================================================
# 7. DOCUMENT READERS & SCHOLARLY SEARCHERS
# =====================================================================================
def _pdf_text(path):
    try:
        from pypdf import PdfReader
        txt = "\n\n".join(f"[page {i + 1}]\n" + (pg.extract_text() or "") for i, pg in enumerate(PdfReader(path).pages[:400]))
    except ImportError:
        try:
            import fitz
            txt = "\n\n".join(f"[page {i + 1}]\n" + p.get_text() for i, p in enumerate(fitz.open(path)) if i < 400)
        except ImportError: return "", "No PDF reader installed. Run: pip install pypdf"
    if len(re.sub(r"\[page \d+\]|\s", "", txt)) < 10: return "", "No extractable text (scanned PDF). Try describe_image."
    return txt, ""

def _docx_text(path):
    try:
        import docx
        d = docx.Document(path)
        parts = [p.text for p in d.paragraphs]
        for t in d.tables:
            for row in t.rows: parts.append("\t".join(c.text for c in row.cells))
        return "\n".join(parts), ""
    except Exception:
        try:
            with zipfile.ZipFile(path) as z: xml = z.read("word/document.xml").decode("utf-8", "replace")
            xml = re.sub(r"</w:p>", "\n", xml)
            return htmllib.unescape(re.sub(r"<[^>]+>", "", xml)), "(basic extraction)"
        except Exception as e: return "", f"Word read error: {e}"

def _pptx_text(path):
    try:
        with zipfile.ZipFile(path) as z:
            names = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=lambda n: int(re.findall(r"\d+", n)[0]))
            out = []
            for n in names:
                num = re.findall(r"\d+", n)[0]
                xml = z.read(n).decode("utf-8", "replace")
                texts = [htmllib.unescape(t) for t in re.findall(r"<a:t>(.*?)</a:t>", xml)]
                out.append(f"[slide {num}]\n" + "\n".join(texts))
        return "\n\n".join(out), ""
    except Exception as e: return "", f"PowerPoint read error: {e}"

def _xlsx_text(path):
    try: import openpyxl
    except ImportError: return "", "Spreadsheets need: pip install openpyxl"
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        out = []
        for ws in wb.worksheets[:10]:
            out.append(f"[sheet {ws.title}]")
            for i, row in enumerate(ws.iter_rows(values_only=True)):
                if i >= 2000: out.append("...[truncated]"); break
                out.append("\t".join("" if c is None else str(c) for c in row))
        return "\n".join(out), ""
    except Exception as e: return "", f"Excel read error: {e}"

def _ocr_text(path):
    try: import pytesseract; from PIL import Image
    except ImportError: return "", "OCR requires: pip install pytesseract pillow + Tesseract binary."
    try: return pytesseract.image_to_string(Image.open(path)), ""
    except Exception as e: return "", f"OCR error: {e}"

def extract_text(path):
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".pdf": return _pdf_text(path)
        if ext == ".docx": return _docx_text(path)
        if ext == ".pptx": return _pptx_text(path)
        if ext in (".xlsx", ".xlsm"): return _xlsx_text(path)
        if ext in (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"): return _ocr_text(path)
        with open(path, "rb") as f: raw = f.read(20_000_000)
        if b"\x00" in raw[:4000]: return "", f"{os.path.basename(path)} is binary."
        txt = raw.decode("utf-8", errors="replace")
        if ext in (".html", ".htm", ".xhtml") or txt.lstrip()[:120].lower().startswith(("<!doctype html", "<html")):
            ex = _TextExtractor(); ex.feed(txt); txt = "".join(ex.parts)
        return re.sub(r"\n\s*\n+", "\n\n", txt).strip(), ""
    except Exception as e: return "", f"Could not read {os.path.basename(path)}: {e}"

def _youtube_id(u):
    p = urllib.parse.urlparse(u)
    if p.netloc.endswith("youtu.be"): return p.path.strip("/")
    if "youtube.com" in p.netloc:
        q = urllib.parse.parse_qs(p.query)
        if "v" in q: return q["v"][0]
        m = re.match(r"/(?:embed|shorts)/([\w-]{6,})", p.path)
        return m.group(1) if m else ""
    return ""

def _youtube_transcript(vid):
    try: from youtube_transcript_api import YouTubeTranscriptApi
    except ImportError: return "", "Transcripts need: pip install youtube-transcript-api"
    try:
        netlog("youtube_transcript", vid, "request")
        if hasattr(YouTubeTranscriptApi, "get_transcript"):
            return " ".join(p["text"] for p in YouTubeTranscriptApi.get_transcript(vid)), ""
        return " ".join(getattr(p, "text", None) or p["text"] for p in YouTubeTranscriptApi().fetch(vid)), ""
    except Exception as e: return "", f"No transcript available: {type(e).__name__}"

def _net_download(url, filename, tool):
    u = (url or "").strip()
    p = urllib.parse.urlparse(u)
    if p.scheme not in ("http", "https") or not p.netloc: return None, "Error: url must start with http:// or https://"
    name = os.path.basename((filename or "").strip()) or os.path.basename(urllib.parse.unquote(p.path)) or "download"
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    dest = os.path.join(DOWNLOAD_DIR, name)
    if os.path.exists(dest):
        base, ext = os.path.splitext(name)
        dest = os.path.join(DOWNLOAD_DIR, f"{base}_{int(time.time())}{ext}")
    ok, note = net_allowed(tool, u, "download", f"⬇ {u}\n→ {dest}\nlimit: {DOWNLOAD_MAX_MB} MB")
    if not ok: return None, note
    limit = DOWNLOAD_MAX_MB * 1024 * 1024
    h, size = hashlib.sha256(), 0
    ctl.set_status(f"Downloading {name}…", True)
    try:
        netlog(tool, u, "GET (download)")
        with urllib.request.urlopen(urllib.request.Request(u, headers=_UA), timeout=60) as r, open(dest, "wb") as f:
            ctype = (r.headers.get("Content-Type") or "").lower()
            clen = r.headers.get("Content-Length")
            if clen and int(clen) > limit: raise ValueError("file exceeds limit.")
            while True:
                chunk = r.read(1048576)
                if not chunk: break
                size += len(chunk)
                if size > limit: raise ValueError("exceeded limit.")
                if ctl.stop_flag.is_set(): raise ValueError("session stopped")
                h.update(chunk)
                f.write(chunk)
    except Exception as e:
        try: os.remove(dest)
        except OSError: pass
        return None, f"Download failed: {e}"
    if not os.path.splitext(dest)[1]:
        ext = ".pdf" if "pdf" in ctype else ".html" if "html" in ctype else ".json" if "json" in ctype else ".txt" if "text" in ctype else ""
        if ext: os.replace(dest, dest + ext); dest += ext
    ctl.synced = False
    return dest, f"Downloaded {os.path.relpath(dest, WORK_DIR)} ({size / 1048576:.1f} MB), sha256 {h.hexdigest()}."

def _load_source(source, tool):
    s = (source or "").strip()
    if not s: return "", "", "Error: give a file path or URL."
    if s.lower().startswith(("http://", "https://")):
        vid = _youtube_id(s)
        if vid:
            ok, note = net_allowed(tool, s, "net", f"YouTube transcript for {s}")
            if not ok: return "", "", note
            txt, err = _youtube_transcript(vid)
            return (txt, f"{s} [YouTube transcript]", "") if txt else ("", "", err)
        path, msg = _net_download(s, "", tool)
        if not path: return "", "", msg
        txt, note = extract_text(path)
        return (txt, f"{s} -> {os.path.relpath(path, WORK_DIR)} {note}".strip(), "") if txt else ("", "", note or "Empty document.")
    try: path = resolve_path(s, "read")
    except (ValueError, PermissionError) as e: return "", "", f"Error: {e}"
    if not os.path.isfile(path): return "", "", f"Error: {s} does not exist."
    txt, note = extract_text(path)
    return (txt, f"{os.path.basename(path)} {note}".strip(), "") if txt else ("", "", note or "Empty document.")

def _qs(**kw): return urllib.parse.urlencode(kw)

def _s_web(q, n):
    try:
        try: from ddgs import DDGS
        except ImportError: from duckduckgo_search import DDGS
    except ImportError: raise RuntimeError("no search library. Run: pip install ddgs")
    netlog("search", "duckduckgo: " + q, "request")
    return [{"title": r.get("title"), "url": r.get("href"), "abstract": r.get("body")} for r in DDGS().text(q, max_results=n)]

def _s_arxiv(q, n):
    raw = _http_get(API["arxiv"] + "?" + _qs(search_query="all:" + q, start=0, max_results=n), "search")[0]
    ns = {"a": "http://www.w3.org/2005/Atom"}
    out = []
    for e in ET.fromstring(raw).findall("a:entry", ns):
        def g(tag, e=e): return (e.findtext(f"a:{tag}", default="", namespaces=ns) or "").strip()
        authors = ", ".join(a.findtext("a:name", default="", namespaces=ns) for a in e.findall("a:author", ns))
        out.append({"title": " ".join(g("title").split()), "authors": authors[:120], "year": g("published")[:4], "venue": "arXiv", "url": g("id"), "abstract": " ".join(g("summary").split())})
    return out

def _s_wikipedia(q, n):
    raw = _http_get(API["wikipedia"] + "?" + _qs(action="query", generator="search", gsrsearch=q, gsrlimit=n, prop="extracts", exintro=1, explaintext=1, exlimit="max", format="json"), "search")[0]
    pages = json.loads(raw).get("query", {}).get("pages", {})
    out = []
    for p in sorted(pages.values(), key=lambda p: p.get("index", 99)):
        title = p.get("title", "")
        out.append({"title": title, "venue": "Wikipedia", "url": "https://en.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_")), "abstract": " ".join((p.get("extract") or "").split())})
    return out

def _s_pubmed(q, n):
    ids = json.loads(_http_get(API["pubmed_search"] + "?" + _qs(db="pubmed", term=q, retmax=n, retmode="json"),
                               "search")[0]).get("esearchresult", {}).get("idlist", [])
    if not ids:
        return []
    xml = _http_get(API["pubmed_fetch"] + "?" + _qs(db="pubmed", id=",".join(ids), retmode="xml"), "search")[0]
    out = []
    for art in ET.fromstring(xml).findall(".//PubmedArticle"):
        def txt(el):
            return " ".join("".join(el.itertext()).split()) if el is not None else ""
        pmid = txt(art.find(".//MedlineCitation/PMID"))
        parts = []
        for ab in art.findall(".//Abstract/AbstractText"):
            label = ab.get("Label")
            parts.append((label + ": " if label else "") + txt(ab))
        year = txt(art.find(".//PubDate/Year")) or txt(art.find(".//PubDate/MedlineDate"))[:4]
        out.append({"title": txt(art.find(".//ArticleTitle")), "year": year, "venue": txt(art.find(".//Journal/Title")),
                    "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/", "abstract": " ".join(parts)})
    return out

def _s_crossref(q, n):
    j = json.loads(_http_get(API["crossref"] + "?" + _qs(**{"query": q, "rows": n, "select": "DOI,title,author,issued,container-title,URL"}), "search")[0])
    out = []
    for it in j.get("message", {}).get("items", []):
        au = ", ".join(f"{a.get('given', '')} {a.get('family', '')}".strip() for a in it.get("author", [])[:5])
        yr = ((it.get("issued") or {}).get("date-parts") or [[None]])[0][0]
        out.append({"title": (it.get("title") or [""])[0], "authors": au, "year": yr, "venue": (it.get("container-title") or [""])[0], "url": it.get("URL") or ("https://doi.org/" + it.get("DOI", ""))})
    return out

def _s_openalex(q, n):
    j = json.loads(_http_get(API["openalex"] + "?" + _qs(**{"search": q, "per-page": n}), "search")[0])
    out = []
    for w in j.get("results", []):
        inv = w.get("abstract_inverted_index") or {}
        abstract = " ".join(word for _, word in sorted((pos, word) for word, poss in inv.items() for pos in poss))
        au = ", ".join((a.get("author") or {}).get("display_name", "") for a in (w.get("authorships") or [])[:5])
        loc = w.get("primary_location") or {}
        out.append({"title": w.get("title"), "authors": au, "year": w.get("publication_year"), "venue": f"cited by {w.get('cited_by_count', 0)}", "url": loc.get("landing_page_url") or w.get("doi") or w.get("id"), "abstract": abstract})
    return out

def _s_semantic_scholar(q, n):
    url = f"{API['semantic_scholar']}?" + _qs(query=q, limit=n, fields="title,abstract,url,year,authors")
    try:
        raw = _http_get(url, "search")[0]
    except urllib.error.HTTPError as e:
        if e.code == 429:
            raise RuntimeError("Semantic Scholar is rate-limiting free (keyless) requests. Wait a minute, or use "
                               "source='arxiv', 'crossref' or 'openalex'.")
        raise
    out = []
    for p in json.loads(raw).get("data", []):
        out.append({"title": p.get("title", ""), "abstract": p.get("abstract") or "", "url": p.get("url", ""),
                    "year": p.get("year"), "authors": ", ".join(a.get("name", "") for a in (p.get("authors") or [])[:5]),
                    "venue": "Semantic Scholar"})
    return out

SEARCHERS = {
    "web": (_s_web, "DuckDuckGo"),
    "arxiv": (_s_arxiv, "export.arxiv.org"),
    "wikipedia": (_s_wikipedia, "en.wikipedia.org"),
    "pubmed": (_s_pubmed, "eutils.ncbi.nlm.nih.gov"),
    "crossref": (_s_crossref, "api.crossref.org"),
    "openalex": (_s_openalex, "api.openalex.org"),
    "semantic_scholar": (_s_semantic_scholar, "api.semanticscholar.org")
}

_VISION_HINTS = ("qwen2.5vl", "qwen3-vl", "llama3.2-vision", "minicpm-v", "llava", "gemma3", "moondream", "granite3.2-vision")

def _vision_model():
    if VISION_MODEL: return VISION_MODEL
    try:
        models = [m.get("name", "") for m in http_json(f"{OLLAMA_URL}/api/tags", timeout=10, method="GET").get("models", [])]
        for name in models:
            if any(h in name.lower() for h in _VISION_HINTS): return name
    except Exception: pass
    return ""

def _md_to_html(md, title):
    def inline(t):
        t = htmllib.escape(t)
        t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
        return re.sub(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)", r"<i>\1</i>", t)
    out, in_ul = [], False
    for ln in md.splitlines():
        if ln.startswith("- ") and not in_ul: out.append("<ul>"); in_ul = True
        elif not ln.startswith("- ") and in_ul: out.append("</ul>"); in_ul = False
        m = re.match(r"(#{1,3}) (.*)", ln)
        if m: out.append(f"<h{len(m.group(1))}>{inline(m.group(2))}</h{len(m.group(1))}>")
        elif ln.startswith("- "): out.append(f"<li>{inline(ln[2:])}</li>")
        elif ln.startswith("> "): out.append(f"<blockquote>{inline(ln[2:])}</blockquote>")
        elif ln.strip(): out.append(f"<p>{inline(ln)}</p>")
    if in_ul: out.append("</ul>")
    return (f"<!doctype html><html><head><meta charset='utf-8'><title>{htmllib.escape(title)}</title>"
            f"<style>body{{font-family:Georgia,serif;max-width:820px;margin:2em auto;line-height:1.5;padding:0 1em}}"
            f"blockquote{{color:#444;border-left:3px solid #ccc;margin-left:0;padding-left:1em}}</style></head>"
            f"<body>{''.join(out)}</body></html>")

# =====================================================================================
# 8. TOOL DEFINITIONS (PRE-REGISTRY)
# =====================================================================================

_CACHED_WHISPER_MODEL = None

def get_whisper_model():
    global _CACHED_WHISPER_MODEL
    if _CACHED_WHISPER_MODEL is None:
        if not ctl.internet and not _whisper_cached():
            netlog("whisper", "base model download", "BLOCKED: offline mode")
            raise RuntimeError("Whisper's 'base' model is not downloaded yet and Offline Mode is ON (loading it would "
                               "download it). Switch Offline Mode off once, or pre-download the model.")
        import whisper
        _CACHED_WHISPER_MODEL = whisper.load_model("base")
    return _CACHED_WHISPER_MODEL


def list_files(subfolder: str = "") -> str:
    ok, note = ctl.ask("read", f"List workspace files {subfolder}")
    if not ok: return f"DENIED by human. {note}"
    files = _visible_files()
    if subfolder:
        pre = subfolder.strip("/\\").replace("\\", "/") + "/"
        files = [f for f in files if f.replace("\\", "/").startswith(pre)]
    if not files: return "Workspace is empty."
    lines = [f"{f}  ({os.path.getsize(os.path.join(WORK_DIR, f))} bytes)" for f in files[:150]]
    return "Files:\n" + "\n".join(lines) + ("\n...(more)" if len(files) > 150 else "")

def read_file(filename: str, start_line: int = 1, num_lines: int = 200) -> str:
    try: path = resolve_path(filename, "read")
    except (ValueError, PermissionError) as e: return f"Error: {e}"
    if not os.path.isfile(path): return f"Error: {filename} does not exist."
    ok, note = ctl.ask("read", f"Read {filename} (from line {start_line})")
    if not ok: return f"DENIED by human. {note}"
    try:
        with open(path, "r", encoding="utf-8") as f: lines = f.read().splitlines()
    except UnicodeDecodeError: return "Error: file is not UTF-8 text."
    s = max(1, int(start_line))
    chunk = lines[s - 1: s - 1 + max(1, int(num_lines))]
    body = "\n".join(chunk)
    if len(body) > 8000: body = body[:8000] + "\n...[clipped]"
    return f"{filename}: lines {s}-{s + len(chunk) - 1} of {len(lines)}\n{body}"

def write_file(filename: str, content: str) -> str:
    try: path = resolve_path(filename, "write")
    except (ValueError, PermissionError) as e: return f"Error: {e}"
    exists = os.path.exists(path)
    if exists:
        try: old = open(path, "r", encoding="utf-8").read()
        except UnicodeDecodeError: return "Error: existing file is binary; refusing to overwrite."
        diff = "".join(list(difflib.unified_diff(old.splitlines(True), content.splitlines(True), "current", "proposed", n=1))[:80]) or "(no changes)"
        detail = f"OVERWRITE {filename}\n\n{diff}"
    else: detail = f"CREATE {filename}  ({len(content)} chars)\n\n{content[:2500]}"
    ok, note = ctl.ask("write", detail)
    if not ok: return f"DENIED by human. {note}".strip()
    bak = f" Backup: {_backup(path)}." if exists else ""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f: f.write(content)
    ctl.synced = False
    return f"Wrote {filename} ({len(content)} chars).{bak}"

def edit_file(filename: str, search_text: str, replace_text: str) -> str:
    try:
        path = resolve_path(filename, "edit")
    except (ValueError, PermissionError) as e:
        return f"Error: {e}"
    if not os.path.isfile(path):
        return f"Error: {filename} does not exist."
    if not search_text:
        return "Error: search_text is empty."
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
    except UnicodeDecodeError:
        return "Error: file is not UTF-8 text."
    n = content.count(search_text)
    if n == 0:
        return "Error: search_text not found. It must match exactly, including indentation. Use read_file to copy it."
    if n > 1:
        return f"Error: search_text matches {n} places. Include more surrounding lines so it is unique."
    new_content = content.replace(search_text, replace_text, 1)
    if new_content == content:
        return "No change: replace_text equals search_text."
    if path.endswith(".py"):
        try:
            ast.parse(new_content)
        except (SyntaxError, ValueError) as e:
            return (f"Edit rejected: it would leave a syntax error at line {getattr(e, 'lineno', '?')}: "
                    f"{getattr(e, 'msg', e)}. Fix the replacement and try again.")
    diff = "".join(list(difflib.unified_diff(content.splitlines(True), new_content.splitlines(True),
                                             "current", "proposed", n=2))[:80])
    ok, note = ctl.ask("write", f"EDIT {filename}\n\n{diff}")
    if not ok:
        return f"DENIED by human. {note}".strip()
    bak = _backup(path)
    with open(path, "w", encoding="utf-8") as f:
        f.write(new_content)
    ctl.synced = False
    return f"Edited {filename}. Backup: {bak}."

def delete_file(filename: str) -> str:
    try: path = safe_path(filename)
    except ValueError as e: return f"Error: {e}"
    if not os.path.isfile(path): return f"Error: {filename} does not exist."
    ok, note = ctl.ask("delete", f"DELETE {filename}")
    if not ok: return f"DENIED by human. {note}".strip()
    tdir = os.path.join(WORK_DIR, ".trash")
    os.makedirs(tdir, exist_ok=True)
    shutil.move(path, os.path.join(tdir, f"{int(time.time())}_{os.path.basename(path)}"))
    ctl.synced = False
    return f"Deleted {filename} (moved to .trash)."

def sync_workspace_status() -> str:
    ok, note = ctl.ask("read", "Sync workspace status")
    if not ok: return f"DENIED by human. {note}"
    files = _visible_files()
    status = f"--- FILES ---\n{', '.join(files) if files else 'EMPTY'}\n\n"
    board = os.path.join(WORK_DIR, "project_board.md")
    if os.path.exists(board): status += "--- project_board.md ---\n" + open(board, encoding="utf-8").read()[:4000]
    else: status += "--- project_board.md ---\nNot created yet."
    ctl.synced = True
    return status

def request_human_review(draft_text: str) -> str:
    return ctl.request_edit(draft_text)

def install_python_package(package_name: str) -> str:
    pkg = (package_name or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._\-]*(\[[A-Za-z0-9,._\-]+\])?([<>=!~]=?[A-Za-z0-9.*+]+)?", pkg):
        return "Error: invalid package name."
    ok, note = net_allowed("install_python_package", f"pip install {pkg}", "install", f"pip install {pkg}")
    if not ok: return f"Installation of {pkg} not done. {note}"
    try:
        r = subprocess.run([sys.executable, "-m", "pip", "install", pkg], capture_output=True, text=True, timeout=600)
        tail = (r.stdout + r.stderr)[-1200:]
        return (f"Installed {pkg}." if r.returncode == 0 else f"pip failed ({r.returncode}).") + "\n" + tail
    except Exception as e: return f"Failed to install {pkg}: {e}"

def run_shell(command: str, timeout_seconds: int = 120, working_dir: str = "") -> str:
    cwd = WORK_DIR if not working_dir else os.path.abspath(os.path.join(WORK_DIR, working_dir))
    if not os.path.isdir(cwd): return f"Error: working directory does not exist: {cwd}"
    timeout = max(1, min(int(timeout_seconds), 3600))
    if not ctl.internet and net_hits(command): return "Blocked: Command uses the internet and Offline Mode is active."
    ok, note = ctl.ask("shell", net_banner(command) + f"$ {command}\n\n(cwd: {cwd}   timeout: {timeout}s)")
    if not ok: return f"DENIED by human. {note}".strip()
    args = (["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", command] if os.name == "nt" else ["bash", "-lc", command])
    ctl.set_status(f"Alpha is running a shell command for {ctl.caller}…", True)
    try:
        r = subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired: return f"Error: command timed out after {timeout}s."
    except Exception as e: return f"Error: could not run command: {e}"
    ctl.synced = False
    out = (r.stdout or "") + (r.stderr or "")
    if len(out) > 6000: out = "...[earlier output clipped]\n" + out[-6000:]
    return f"exit code {r.returncode}\n{out}"

def start_background_task(task_id: str, command: str) -> str:
    task_id = re.sub(r"\W+", "_", task_id or "") or "task"
    old = ctl.bg_tasks.get(task_id)
    if old and old["proc"].poll() is None:
        return f"Task '{task_id}' is already running. Use another id, or kill_background_task first."
    if not ctl.internet and net_hits(command):
        netlog("background", command[:200], "BLOCKED: looks like network use while offline")
        return "Blocked: this command uses the internet and Offline Mode is active."
    ok, note = ctl.ask("shell", net_banner(command) + f"BACKGROUND TASK $ {command}\n\nID: {task_id}")
    if not ok:
        return f"DENIED by human. {note}"
    os.makedirs(os.path.join(WORK_DIR, ".logs"), exist_ok=True)
    log_rel = os.path.join(".logs", f"{task_id}.txt")
    args = (["powershell", "-NoProfile", "-NonInteractive", "-Command", command] if os.name == "nt"
            else ["bash", "-lc", command])
    try:
        f = open(os.path.join(WORK_DIR, log_rel), "w", encoding="utf-8")
        proc = subprocess.Popen(args, cwd=WORK_DIR, stdout=f, stderr=subprocess.STDOUT)
        ctl.bg_tasks[task_id] = {"proc": proc, "file": f, "log": log_rel}
        return (f"Started background task '{task_id}'. Output goes to {log_rel}; read it with read_file while it runs "
                f"(check_background_task shows whether it finished).")
    except Exception as e:
        return f"Failed to start background task: {e}"

def check_background_task(task_id: str) -> str:
    task_id = re.sub(r"\W+", "_", task_id or "")
    t = ctl.bg_tasks.get(task_id)
    if not t:
        return "No such background task is tracked."
    status = t["proc"].poll()
    if status is None:
        return f"Task '{task_id}' is still running. Read {t['log']} for the latest output."
    try:
        t["file"].close()
    except Exception:
        pass
    return f"Task '{task_id}' finished with exit code {status}. Read {t['log']} for the output."

def kill_background_task(task_id: str) -> str:
    task_id = re.sub(r"\W+", "_", task_id or "")
    ok, note = ctl.ask("shell", f"KILL background task {task_id}")
    if not ok:
        return f"DENIED by human. {note}"
    t = ctl.bg_tasks.get(task_id)
    if not t:
        return "No such background task is tracked."
    if t["proc"].poll() is None:
        t["proc"].terminate()
        return f"Sent termination signal to background task '{task_id}'."
    return f"Task '{task_id}' was already finished."

def git_status() -> str:
    ok, note = ctl.ask("git_read", "Check git status")
    if not ok:
        return f"DENIED by human. {note}"
    return _git(["status", "-s"])[1] or "Working tree clean."

def git_diff() -> str:
    ok, note = ctl.ask("git_read", "Check git diff")
    if not ok:
        return f"DENIED by human. {note}"
    out = _git(["diff"])[1]
    return (out[:8000] + "\n...[diff clipped]" if len(out) > 8000 else out) or "No unstaged changes."

def git_commit(message: str) -> str:
    ok, note = ctl.ask("shell", f"git add . && git commit -m {message!r}")
    if not ok:
        return f"DENIED by human. {note}"
    _git(["add", "."])
    return _git(["commit", "-m", message])[1] or "Nothing to commit."

def snapshot_workspace() -> str:
    ok, note = ctl.ask("read", "Create full workspace snapshot")
    if not ok:
        return f"DENIED by human. {note}"
    path, n, big = _make_snapshot()
    return f"Workspace snapshot saved as {os.path.relpath(path, WORK_DIR)} ({n} files{f', {big} skipped as too large' if big else ''})."

def extract_archive(filename: str, output_folder: str = "") -> str:
    try:
        path = resolve_path(filename, "read")
    except (ValueError, PermissionError) as e:
        return f"Error: {e}"
    if not os.path.isfile(path):
        return f"Error: {filename} does not exist."
    base = re.sub(r"(\.tar)?\.(gz|bz2|xz|zip|tgz|tar)$", "", os.path.basename(path), flags=re.I) or "archive"
    try:
        out_abs = os.path.abspath(safe_path(output_folder or base + "_extracted"))
    except ValueError as e:
        return f"Error: {e}"
    max_files, max_bytes = 20000, 2 * 1024 ** 3

    def inside(member_name):
        target = os.path.abspath(os.path.join(out_abs, member_name))
        return target == out_abs or target.startswith(out_abs + os.sep)
    try:
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as zf:
                infos = [i for i in zf.infolist() if inside(i.filename)]
                skipped = len(zf.infolist()) - len(infos)
                total = sum(i.file_size for i in infos)
                if len(infos) > max_files or total > max_bytes:
                    return f"Refused: archive has {len(infos)} files / {total // 1048576} MB (limits {max_files} files / {max_bytes // 1048576} MB)."
                ok, note = ctl.ask("write", f"EXTRACT {filename} -> {os.path.relpath(out_abs, WORK_DIR)}  "
                                            f"({len(infos)} files, {total // 1048576} MB, {skipped} unsafe paths skipped)")
                if not ok:
                    return f"DENIED by human. {note}"
                os.makedirs(out_abs, exist_ok=True)
                for i in infos:
                    zf.extract(i, out_abs)
        elif tarfile.is_tarfile(path):
            with tarfile.open(path, "r:*") as tf:
                allm = tf.getmembers()
                members = [m for m in allm if (m.isfile() or m.isdir()) and inside(m.name)]
                skipped = len(allm) - len(members)
                total = sum(m.size for m in members)
                if len(members) > max_files or total > max_bytes:
                    return f"Refused: archive has {len(members)} files / {total // 1048576} MB (limits {max_files} files / {max_bytes // 1048576} MB)."
                ok, note = ctl.ask("write", f"EXTRACT {filename} -> {os.path.relpath(out_abs, WORK_DIR)}  "
                                            f"({len(members)} files, {total // 1048576} MB, {skipped} links/unsafe entries skipped)")
                if not ok:
                    return f"DENIED by human. {note}"
                os.makedirs(out_abs, exist_ok=True)
                for m in members:
                    if hasattr(tarfile, "data_filter"):
                        tf.extract(m, out_abs, filter="data")
                    else:
                        tf.extract(m, out_abs)
        else:
            return f"Error: {filename} is not a supported zip or tar archive."
        ctl.synced = False
        return f"Extracted to {os.path.relpath(out_abs, WORK_DIR)} ({skipped} unsafe entries skipped)."
    except Exception as e:
        return f"Failed to extract archive: {e}"

def search(query: str, source: str = "web", max_results: int = 5) -> str:
    source = (source or "web").strip().lower()
    if source not in SEARCHERS: return f"Error: source must be one of: {', '.join(SEARCHERS)}."
    n = max(1, min(int(max_results), 10))
    fn, host = SEARCHERS[source]
    ok, note = net_allowed("search", f"{source}: {query}", "web", f"SEARCH [{source}] via {host}\n\n{query}")
    if not ok: return note
    ctl.set_status(f"Searching {source}…", True)
    try: items = fn(query, n)
    except Exception as e: return f"Search failed: {type(e).__name__}: {e}"
    if not items: return "No results found."
    lines = []
    for i, it in enumerate(items, 1):
        meta = " | ".join(x for x in (it.get("authors"), str(it.get("year") or ""), it.get("venue")) if x)
        lines.append(f"{i}. {it.get('title') or '(no title)'}" + (f"\n   {meta}" if meta else "") + (f"\n   {it['url']}" if it.get("url") else "") + (f"\n   {it['abstract'][:500] + '...' if it.get('abstract') else ''}"))
    return "\n".join(lines)[:6000]

def search_web(query: str) -> str: return search(query, "web")
def search_arxiv(query: str, max_results: int = 5) -> str: return search(query, "arxiv", max_results)
def search_wikipedia(query: str) -> str: return search(query, "wikipedia")
def search_pubmed(query: str, max_results: int = 5) -> str: return search(query, "pubmed", max_results)
def search_crossref(query: str, max_results: int = 5) -> str: return search(query, "crossref", max_results)
def search_semantic_scholar(query: str, max_results: int = 5) -> str: return search(query, "semantic_scholar", max_results)

class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts, self.skip = [], 0
    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "svg"): self.skip += 1
        elif tag in ("p", "br", "div", "li", "h1", "h2", "h3", "h4", "tr", "pre"): self.parts.append("\n")
    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg") and self.skip: self.skip -= 1
    def handle_data(self, d):
        if not self.skip: self.parts.append(d)

def _fetch_rendered(u):
    hosts = set()

    def job(w):
        ctx = w.browser_obj().new_context()
        try:
            page = ctx.new_page()
            page.on("request", lambda rq: hosts.add(urllib.parse.urlparse(rq.url).netloc))
            page.route("**/*", lambda route: route.abort()
                       if route.request.resource_type in ("image", "media", "font") else route.continue_())
            page.goto(u, timeout=30000, wait_until="domcontentloaded")
            try:
                page.wait_for_load_state("networkidle", timeout=15000)
            except Exception:
                pass
            return page.inner_text("body")
        finally:
            ctx.close()
    try:
        text = PW.run(job, timeout=90)
    except Exception as e:
        raise RuntimeError(_pw_error(e))
    finally:
        netlog("fetch_url(render_js)", u, "browser contacted: " + ", ".join(sorted(h for h in hosts if h))[:150])
    return text, "text/html (JS-rendered)"

def fetch_url(url: str, max_chars: int = 6000, render_js: bool = False) -> str:
    u = (url or "").strip()
    p = urllib.parse.urlparse(u)
    if p.scheme not in ("http", "https") or not p.netloc: return "Error: url must start with http:// or https://"
    ok, note = net_allowed("fetch_url", u, "net", f"GET {u}" + ("   (JS-rendered)" if render_js else ""))
    if not ok: return note
    n = max(500, min(int(max_chars), 20000))
    static_html = False; redirected = ""
    if render_js:
        ctl.set_status(f"Rendering {p.netloc}…", True)
        try: body, ctype = _fetch_rendered(u)
        except RuntimeError as e: return f"Fetch failed: {e}"
    else:
        ctl.set_status(f"Fetching {p.netloc}…", True)
        try: raw, ctype, charset, final = _http_get(u, "fetch_url")
        except Exception as e: return f"Fetch failed: {e}"
        if final != u: redirected = f"\n[redirected to {final}]"
        low = ctype.lower()
        if not any(k in low for k in ("text", "json", "xml", "javascript", "html")) and ctype: return f"This is binary content ({ctype}). Use download_file to save it."
        body = raw.decode(charset, errors="replace")
        if "html" in low:
            static_html = True
            ex = _TextExtractor()
            try: ex.feed(body)
            except Exception: pass
            body = "".join(ex.parts)
    body = re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", body)).strip()
    clipped = f"\n...[clipped at {n} chars of {len(body)}; call again with a larger max_chars]" if len(body) > n else ""
    hint = "\n[Very little text found - this page probably needs JavaScript. Retry with render_js=True.]" if static_html and len(body) < 200 else ""
    return f"{u}  [{ctype}]{redirected}\n{body[:n]}{clipped}{hint}"

def screenshot_webpage(url: str, filename: str) -> str:
    u = (url or "").strip()
    if not _http_url_ok(u):
        return "Error: url must start with http:// or https://"
    ok, note = net_allowed("screenshot", u, "net", f"Screenshot webpage {u} to {filename}")
    if not ok:
        return note
    try:
        path = resolve_path(filename, "write")
    except (ValueError, PermissionError) as e:
        return f"Error: {e}"
    os.makedirs(os.path.dirname(path), exist_ok=True)

    def job(w):
        ctx = w.browser_obj().new_context()
        try:
            page = ctx.new_page()
            page.goto(u, timeout=30000, wait_until="domcontentloaded")
            page.screenshot(path=path, full_page=True)
        finally:
            ctx.close()
    try:
        PW.run(job, timeout=90)
        ctl.synced = False
        return f"Webpage screenshot saved to {filename}. You can now use describe_image on it."
    except Exception as e:
        return f"Screenshot failed: {_pw_error(e)}"

def extract_links(url: str) -> str:
    u = (url or "").strip()
    if not _http_url_ok(u):
        return "Error: url must start with http:// or https://"
    ok, note = net_allowed("extract_links", u, "net", f"Extract links from {u}")
    if not ok:
        return note
    try:
        raw, ctype, charset, final = _http_get(u, "extract_links", timeout=30)
        body = raw.decode(charset, errors="replace")
        seen, links = set(), []
        for href in re.findall(r"href=['\"]?([^'\" >]+)", body):
            link = urllib.parse.urljoin(final, href).split("#")[0]
            if urllib.parse.urlparse(link).scheme in ("http", "https") and link not in seen:
                seen.add(link)
                links.append(link)
        return "Links found:\n" + "\n".join(links[:100])
    except Exception as e:
        return f"Link extraction failed: {e}"

def crawl_website(base_url: str, max_pages: int = 5) -> str:
    u = (base_url or "").strip()
    if not _http_url_ok(u):
        return "Error: base_url must start with http:// or https://"
    max_pages = max(1, min(int(max_pages), 20))
    ok, note = net_allowed("crawl", u, "net", f"Crawl {u} (max {max_pages} pages, same site only)")
    if not ok:
        return note
    host = urllib.parse.urlparse(u).netloc.lower()
    visited, todo, crawled = set(), [u], 0
    while todo and crawled < max_pages:
        if ctl.stop_flag.is_set():
            break
        cur = todo.pop(0).split("#")[0]
        if cur in visited:
            continue
        visited.add(cur)
        try:
            raw, ctype, charset, final = _http_get(cur, "crawl", timeout=15)
            if "html" not in ctype.lower():
                continue
            body = raw.decode(charset, errors="replace")
            ex = _TextExtractor()
            ex.feed(body)
            text = re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", "".join(ex.parts))).strip()
            if text:
                library_add(source=cur, title=f"Crawl: {cur}", text=text)
                crawled += 1
            for href in re.findall(r"href=['\"]?([^'\" >#]+)", body):
                link = urllib.parse.urljoin(final, href).split("#")[0]
                lp = urllib.parse.urlparse(link)
                if (lp.scheme in ("http", "https") and lp.netloc.lower() == host and link not in visited
                        and link not in todo and not re.search(r"\.(png|jpe?g|gif|svg|css|js|zip|ico|woff2?|mp4)$", lp.path, re.I)):
                    todo.append(link)
        except Exception as e:
            ctl.log(f"Crawl error on {cur}: {e}", "system")
        time.sleep(0.5)
    return f"Crawled and added {crawled} pages from {host} to the local library."

def download_file(url: str, filename: str = "") -> str: return _net_download(url, filename, "download_file")[1]

def read_document(source: str, start: int = 0, max_chars: int = 6000) -> str:
    text, label, err = _load_source(source, "read_document")
    if err: return err
    n, s0 = max(500, min(int(max_chars), 20000)), max(0, int(start))
    chunk = text[s0:s0 + n]
    more = f"\n...[chars {s0}-{s0 + len(chunk)} of {len(text)}; call again with start={s0 + len(chunk)}]" if s0 + n < len(text) else ""
    return f"{label}\n{chunk}{more}"

def read_pdf(filename: str) -> str:
    try: path = resolve_path(filename, "read")
    except Exception as e: return f"Error: {e}"
    ok, note = ctl.ask("read", f"Read PDF {filename}")
    if not ok: return f"DENIED by human. {note}"
    txt, err = _pdf_text(path)
    if err: return f"Error reading PDF: {err}"
    if txt: library_add(source=filename, title=os.path.basename(filename), text=txt)
    return f"{filename}:\n{txt[:4000]}" + ("\n...[clipped]" if len(txt) > 4000 else "")

def read_ocr(filename: str) -> str:
    try: path = resolve_path(filename, "read")
    except Exception as e: return f"Error: {e}"
    ok, note = ctl.ask("read", f"OCR Image {filename}")
    if not ok: return f"DENIED by human. {note}"
    txt, err = _ocr_text(path)
    if err: return f"Error reading OCR: {err}"
    if txt: library_add(source=filename, title=os.path.basename(filename), text=txt)
    return f"{filename} (OCR):\n{txt[:4000]}"

def read_word(filename: str) -> str:
    try: path = resolve_path(filename, "read")
    except Exception as e: return f"Error: {e}"
    ok, note = ctl.ask("read", f"Read Word Document {filename}")
    if not ok: return f"DENIED by human. {note}"
    txt, err = _docx_text(path)
    if err: return f"Error reading Word document: {err}"
    if txt: library_add(source=filename, title=os.path.basename(filename), text=txt)
    return f"{filename}:\n{txt[:4000]}" + ("\n...[clipped]" if len(txt) > 4000 else "")

def read_excel(filename: str) -> str:
    try: path = resolve_path(filename, "read")
    except Exception as e: return f"Error: {e}"
    ok, note = ctl.ask("read", f"Read Excel Spreadsheet {filename}")
    if not ok: return f"DENIED by human. {note}"
    txt, err = _xlsx_text(path)
    if err: return f"Error reading Excel file: {err}"
    if txt: library_add(source=filename, title=os.path.basename(filename), text=txt)
    return f"{filename}:\n{txt[:4000]}" + ("\n...[clipped]" if len(txt) > 4000 else "")

def read_audio(filename: str) -> str:
    try:
        path = resolve_path(filename, "read")
    except (ValueError, PermissionError) as e:
        return f"Error: {e}"
    if not os.path.isfile(path):
        return f"Error: {filename} does not exist."
    ok, note = ctl.ask("read", f"Transcribe Audio {filename}")
    if not ok:
        return f"DENIED by human. {note}"
    try:
        txt = get_whisper_model().transcribe(path)["text"]
    except ImportError:
        return "Error: openai-whisper is not installed. Run: pip install openai-whisper"
    except Exception as e:
        return f"Audio transcription failed: {e}"
    if txt:
        library_add(source=filename, title=os.path.basename(filename), text=txt)
    return f"Transcribed audio from {filename}:\n{txt[:3000]}"

def read_youtube(video_url: str) -> str:
    vid = _youtube_id(video_url)
    if not vid: return "Error: Invalid YouTube URL format."
    ok, note = net_allowed("read_youtube", video_url, "net", f"YouTube transcript for {video_url}")
    if not ok: return note
    txt, err = _youtube_transcript(vid)
    if err: return err
    if txt: library_add(source=video_url, title=f"YouTube {vid}", text=txt)
    return f"YouTube Transcript ({vid}):\n{txt[:4000]}" + ("\n...[clipped]" if len(txt) > 4000 else "")

def index_directory(subfolder: str) -> str:
    try:
        target = resolve_path(subfolder or ".", "read") if subfolder not in ("", ".") else WORK_DIR
    except (ValueError, PermissionError) as e:
        return f"Error: {e}"
    if not os.path.isdir(target):
        return f"Error: {subfolder} is not a valid directory."
    ok, note = ctl.ask("read", f"Bulk index directory {subfolder or '.'} (up to 200 files)")
    if not ok:
        return f"DENIED by human. {note}"
    exts = {".txt", ".md", ".rst", ".pdf", ".docx", ".pptx", ".xlsx", ".csv", ".html", ".htm", ".json"}
    count = skipped = 0
    for root, dirs, files in os.walk(target):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("__pycache__", "reports", "charts")]
        for fn in sorted(files):
            if os.path.splitext(fn)[1].lower() not in exts:
                continue
            if count >= 200 or ctl.stop_flag.is_set():
                skipped += 1
                continue
            path = os.path.join(root, fn)
            try:
                if os.path.getsize(path) > 25 * 1024 * 1024:
                    skipped += 1
                    continue
                txt, _ = extract_text(path)
                if txt:
                    rel = os.path.relpath(path, WORK_DIR) if path.startswith(WORK_DIR) else path
                    LIB.add_doc(fn, rel, f"file://{rel}", txt[:2_000_000])
                    count += 1
            except Exception as e:
                ctl.log(f"Failed to index {fn}: {e}", "system")
                skipped += 1
    return f"Indexed {count} documents into the local library ({skipped} skipped: too big, unreadable or over the 200-file cap)."

def library_add(source: str = "", title: str = "", text: str = "") -> str:
    """Add a source to the permanent searchable library. Returns its id (S#)."""
    if (text or "").strip():
        body, url = text, (source if source.lower().startswith("http") else "")
        ttl = title or _cut(text.strip().splitlines()[0], 70)
    elif (source or "").strip():
        body, label, err = _load_source(source, "library_add")
        if err: return err
        url = source if source.lower().startswith("http") else ""
        pu = urllib.parse.urlparse(source)
        ttl = title or (_cut(pu.netloc + pu.path, 90) if url else (os.path.basename(source) or _cut(label, 90)))
    else: return "Error: pass source (file or URL) or text."
    ok, note = ctl.ask("library", f"{ctl.caller} adds to the library: {ttl}")
    if not ok: return f"DENIED by human. {note}".strip()
    body = body[:2_000_000]
    sid, n, emb, existed = LIB.add_doc(ttl, source or "text", url, body)
    if existed: return f"Already in the library as S{sid}."
    return f"Added as S{sid} ('{_cut(ttl, 60)}', {len(body)} chars, {n} passages). Cite it as S{sid}."

def library_search(query: str, k: int = 5) -> str:
    """Search everything in your source library by meaning and keywords (offline)."""
    ok, note = ctl.ask("recall", f"{ctl.caller} searches the library: {query}")
    if not ok: return f"DENIED by human. {note}".strip()
    res, mode = LIB.search(query, max(1, min(int(k), 10)))
    if not res: return "The library is empty." if mode == "empty" else "No matching passages."
    out = [f"(search mode: {mode})"]
    for sc, it, d in res: out.append(f"S{it['sid']} '{_cut(d.get('title', ''), 50)}' passage {it['idx']}:\n{_cut(it['text'], 600)}")
    return "\n\n".join(out)[:7000]

def semantic_search(query: str, top_k: int = 5) -> str:
    """Semantic search the local library."""
    return library_search(query, k=top_k)

def add_finding(claim: str = "", source_ids: str = "", quote: str = "", confidence: str = "medium", finding_id: int = 0) -> str:
    """Record ONE factual claim with evidence. source_ids = library ids (S3, S5) and/or URLs."""
    refs = _parse_refs(source_ids)
    conf = (confidence or "medium").strip().lower()
    if conf not in ("low", "medium", "high"): return "Error: confidence must be low, medium or high."
    if not refs: return "Error: source_ids is required (library ids like S3 and/or URLs)."
    for r in refs:
        if re.fullmatch(r"S\d+", r):
            if not LIB.doc(int(r[1:])): return f"Error: {r} is not in the library. Add it with library_add first."
        elif not r.lower().startswith(("http://", "https://")): return f"Error: '{r}' is neither a library id (S#) nor a URL."
    quote_ok = False
    if (quote or "").strip():
        lib_refs = [r for r in refs if re.fullmatch(r"S\d+", r)]
        if not lib_refs: return "Error: a quote can only be checked against a library source."
        quote_ok = any(_norm(quote.strip(" \"'")) in _norm(LIB.doc_text(int(r[1:]))) for r in lib_refs)
        if not quote_ok: return ("Rejected: that quote does not appear verbatim in " + ", ".join(lib_refs) + ".")
    ok, note = ctl.ask("library", f"{ctl.caller} records finding: {claim or '(more evidence for #' + str(finding_id) + ')'}")
    if not ok: return f"DENIED by human. {note}".strip()
    if int(finding_id):
        if not LIB.get_finding(int(finding_id)): return "Error: no such finding id."
        LIB.extend_finding(int(finding_id), refs, quote.strip(), quote_ok); fid = int(finding_id)
    else:
        if not (claim or "").strip(): return "Error: claim is required."
        fid = LIB.add_finding(claim.strip(), refs, quote.strip(), quote_ok, conf, ctl.caller)
    f = LIB.get_finding(fid)
    doms = sorted({ref_domain(r) for r in f["refs"]})
    return (f"Finding F{fid} saved: {len(f['refs'])} source(s) across {len(doms)} independent domain(s); "
            f"quote {'verified' if f['quote_ok'] else 'NOT provided'}; status {f['status']}.")

def review_findings(status: str = "") -> str:
    """List recorded findings with their sources, independent-domain count, quote check and status."""
    return findings_text(status)

def verify_finding(finding_id: int, verdict: str, note: str) -> str:
    """Skeptic's ruling on a finding. verdict = verified | disputed | needs_more_sources."""
    v = (verdict or "").strip().lower()
    if v not in ("verified", "disputed", "needs_more_sources"): return "Error: invalid verdict."
    f = LIB.get_finding(int(finding_id))
    if not f: return "Error: no such finding id."
    if not (note or "").strip(): return "Error: a note explaining your reasoning is required."
    if v == "verified":
        doms = {ref_domain(r) for r in f["refs"]}
        if len(doms) < 2: return f"Refused: only {len(doms)} independent domain ({', '.join(doms)}). Needs 2+."
        if not f["quote_ok"]: return "Refused: no verified quote from a library source."
    LIB.set_status(f["fid"], v, note.strip())
    return f"F{f['fid']} marked {v}."

def verify_claim(claim: str) -> str:
    ok, note = ctl.ask("verify", f"Check claim against the local library: {claim}")
    if not ok:
        return f"DENIED by human. {note}"
    res, mode = LIB.search(claim, 40)
    if not res:
        return "The local library is empty or has nothing related. Do NOT assert this claim."
    qv = embed_texts([claim]) if mode.startswith("hybrid") else None
    qtok = {t for t in re.findall(r"\w+", claim.lower()) if len(t) > 3}
    thr = float(os.getenv("VERIFY_THRESHOLD", "0.65"))
    doms = {}
    for sc, it, d in res:
        cos = None
        if qv and it.get("vec") is not None:
            cos = sum(a * b for a, b in zip(qv[0], it["vec"]))
            nv = math.sqrt(sum(b * b for b in it["vec"])) or 1.0
            cos /= nv
        kw = (len(qtok & set(it["tf"])) / len(qtok)) if qtok else 0.0
        score, limit = (cos, thr) if cos is not None else (kw, 0.6)
        if score >= limit:
            dom = ref_domain(d.get("url") or f"S{it['sid']}")
            if dom not in doms or score > doms[dom][0]:
                doms[dom] = (score, it, d)
    basis = "semantic similarity" if qv else "keyword overlap"
    lines = [f"- {dom}: [{s:.2f}] S{it['sid']} {_cut(it['text'], 200)}" for dom, (s, it, d) in doms.items()]
    if len(doms) >= 2:
        head = f"CANDIDATE SUPPORT: {len(doms)} independent domains have passages related to this claim ({basis})."
    elif len(doms) == 1:
        head = f"WEAK: only 1 domain has passages related to this claim ({basis})."
    else:
        head = "NO RELATED EVIDENCE in the local library. Do NOT assert this claim."
    return (head + ("\n" + "\n".join(lines) if lines else "") +
            "\nSimilarity is NOT proof (a passage can be related and still contradict the claim): read the passages. "
            "For a formal ruling use add_finding(claim, source_ids, quote) and verify_finding.")

def build_report(title: str, summary: str, format: str = "md") -> str:
    fmt = {"markdown": "md", "word": "docx"}.get((format or "md").strip().lower(), (format or "md").strip().lower())
    if fmt not in ("md", "docx", "pdf"):
        return "Error: format must be md, docx or pdf."
    fs = LIB.findings()
    nums, srcs = {}, []

    def cite(ref):
        if ref not in nums:
            nums[ref] = len(nums) + 1
            if re.fullmatch(r"S\d+", ref):
                d = LIB.doc(int(ref[1:])) or {}
                srcs.append(f"[{nums[ref]}] {d.get('title', ref)} - {d.get('url') or d.get('source', '')}")
            else:
                srcs.append(f"[{nums[ref]}] {ref}")
        return f"[{nums[ref]}]"
    groups = [("verified", "Verified (2+ independent sources and a checked quote)"), ("unverified", "Not yet verified"),
              ("needs_more_sources", "Needs more sources"), ("disputed", "Disputed by the fact-checker")]
    body = []
    for key, head in groups:
        sel = [f for f in fs if f["status"] == key]
        if not sel:
            continue
        body.append(f"### {head} ({len(sel)})")
        for f in sel:
            body.append(f"- **F{f['fid']}** {f['claim']} {''.join(cite(r) for r in f['refs'])} "
                        f"(confidence: {f['confidence']})" + (f" - note: {f['note']}" if f["note"] else ""))
            if f["quote"]:
                body.append(f"> {_cut(f['quote'], 400)}")
        body.append("")
    unver = sum(1 for f in fs if f["status"] != "verified")
    md = "\n".join([f"# {title}", f"*Generated {datetime.now():%Y-%m-%d %H:%M} by local AI agents - review before "
                    f"relying on it.*", "", "## Summary", (summary or "").strip(), "", "## Findings",
                    *(body or ["No findings were recorded."]), "## Reliability note",
                    f"{len(fs) - unver} of {len(fs)} findings are verified; {unver} are not.", "", "## Sources",
                    *(srcs or ["(none)"])])
    rdir = os.path.join(WORK_DIR, "reports")
    os.makedirs(rdir, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")[:50] or "report"
    v = 1
    while any(os.path.exists(os.path.join(rdir, f"{slug}_v{v}.{x}")) for x in ("md", "docx", "pdf")):
        v += 1
    base = os.path.join(rdir, f"{slug}_v{v}")
    ok, note = ctl.ask("report", f"DRAFT REPORT -> {os.path.relpath(base, WORK_DIR)}.{fmt}\n\n{_cut(md, 3800)}")
    if not ok:
        return f"Report NOT written: the human rejected the draft. {note} Revise and call build_report again.".strip()
    if fmt == "docx":
        try:
            import docx
        except ImportError:
            return "docx needs: pip install python-docx. Use format='md' meanwhile."
        d = docx.Document()
        for ln in md.splitlines():
            m = re.match(r"(#{1,3}) (.*)", ln)
            if m:
                d.add_heading(m.group(2), level=len(m.group(1)))
            elif ln.startswith("- "):
                d.add_paragraph(ln[2:].replace("**", ""), style="List Bullet")
            elif ln.strip():
                d.add_paragraph(ln.replace("**", "").lstrip("> "))
        d.save(base + ".docx")
        ctl.synced = False
        return f"Report written: {os.path.relpath(base + '.docx', WORK_DIR)}"
    if fmt == "pdf":
        try:
            from fpdf import FPDF
        except ImportError:
            return "PDF format needs: pip install fpdf2. Use format='md' meanwhile."
        try:
            def enc(s):
                return s.encode("latin-1", "replace").decode("latin-1")
            pdf = FPDF()
            pdf.set_auto_page_break(True, 15)
            pdf.add_page()
            for ln in md.splitlines():
                if ln.startswith("#"):
                    pdf.set_font("Helvetica", "B", 14 if ln.startswith("# ") else 12)
                    ln = ln.lstrip("# ")
                else:
                    pdf.set_font("Helvetica", size=11)
                pdf.multi_cell(0, 7, enc(ln.replace("**", "")) or " ", new_x="LMARGIN", new_y="NEXT")
            pdf.output(base + ".pdf")
            ctl.synced = False
            return f"Report written: {os.path.relpath(base + '.pdf', WORK_DIR)}"
        except Exception as e:
            return f"PDF export failed: {e}"
    with open(base + ".md", "w", encoding="utf-8") as f:
        f.write(md)
    with open(base + ".html", "w", encoding="utf-8") as f:
        f.write(_md_to_html(md, title))
    ctl.synced = False
    return f"Report written: {os.path.relpath(base + '.md', WORK_DIR)} (+ .html copy). {unver} finding(s) unverified."

def describe_data(path: str) -> str:
    try: full = resolve_path(path, "read")
    except (ValueError, PermissionError) as e: return f"Error: {e}"
    ext = os.path.splitext(full)[1].lower()
    try:
        import pandas as pd
        df = pd.read_excel(full) if ext in (".xlsx", ".xlsm") else pd.read_csv(full, sep=None, engine="python", nrows=200000)
        buf = [f"{os.path.basename(full)}: {df.shape[0]} rows x {df.shape[1]} columns",
               "COLUMNS:\n" + "\n".join(f"  {c}: {t}, {int(df[c].isna().sum())} missing" for c, t in df.dtypes.items()),
               "STATS:\n" + df.describe(include="all").transpose().head(30).to_string(),
               "HEAD:\n" + df.head(5).to_string()]
        return "\n\n".join(buf)[:6000]
    except Exception as e: return f"Could not analyse {path}: {type(e).__name__}: {e}"

def analyze_dataset(filename: str, instructions: str) -> str:
    try:
        path = resolve_path(filename, "read")
    except (ValueError, PermissionError) as e:
        return f"Error: {e}"
    if not os.path.isfile(path):
        return f"Error: {filename} does not exist."
    loader = ("pd.read_excel(DATA_PATH)" if path.lower().endswith((".xlsx", ".xlsm", ".xls"))
              else "pd.read_csv(DATA_PATH, sep=None, engine='python')")
    body = textwrap.indent((instructions or "").strip() or "print(df.describe(include='all'))", "    ")
    script = (f"import pandas as pd\nimport matplotlib\nmatplotlib.use('Agg')\nimport matplotlib.pyplot as plt\n"
              f"DATA_PATH = {path!r}\ntry:\n    df = {loader}\n    print('Dataset shape:', df.shape)\n"
              f"    print('Columns:', list(df.columns))\n{body}\nexcept Exception as e:\n"
              f"    print('Analysis error:', type(e).__name__, e)\n")
    try:
        ast.parse(script)
    except SyntaxError as e:
        return f"Your analysis code has a syntax error (line {e.lineno}): {e.msg}. Fix it and retry."
    if not ctl.internet and net_hits(script):
        netlog("analyze_dataset", filename, "BLOCKED: looks like network use while offline")
        return "Blocked: the analysis code looks like it uses the internet and Offline Mode is ON."
    ok, note = ctl.ask("exec", net_banner(script) + f"ANALYZE {filename} (pandas script, runs locally):\n\n{script}")
    if not ok:
        return f"DENIED by human. {note}"
    tmp = os.path.join(WORK_DIR, ".tmp")
    os.makedirs(tmp, exist_ok=True)
    sp = os.path.join(tmp, f"analysis_{int(time.time())}.py")
    with open(sp, "w", encoding="utf-8") as f:
        f.write(script)
    ctl.set_status("Running dataset analysis…", True)
    try:
        r = subprocess.run([_find_python(), sp], cwd=WORK_DIR, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=120)
    except subprocess.TimeoutExpired:
        return "Error: analysis timed out after 120s."
    ctl.synced = False
    return f"exit code {r.returncode}\n{((r.stdout or '') + (r.stderr or ''))[-5000:]}"

def make_chart(path: str, kind: str, x: str, y: str = "", title: str = "", filename: str = "") -> str:
    try: full = resolve_path(path, "read")
    except Exception as e: return f"Error: {e}"
    try:
        import matplotlib; matplotlib.use("Agg")
        import matplotlib.pyplot as plt; import pandas as pd
    except ImportError: return "Charts need: pip install pandas matplotlib"
    try:
        df = pd.read_excel(full) if full.lower().endswith((".xlsx", ".xlsm")) else pd.read_csv(full, sep=None, engine="python")
        ok, note = ctl.ask("write", f"CREATE chart ({kind}) from {path}: x={x} y={y}")
        if not ok: return f"DENIED by human. {note}".strip()
        fig, ax = plt.subplots(figsize=(8, 5))
        if kind == "line": ax.plot(df[x], df[y])
        elif kind == "bar": ax.bar(df[x].astype(str), df[y])
        elif kind == "scatter": ax.scatter(df[x], df[y])
        else: ax.hist(df[x].dropna(), bins=30)
        ax.set_title(title or f"{kind}: {y or x}"); ax.set_xlabel(x); ax.set_ylabel(y if y else "count")
        fig.tight_layout()
        cdir = os.path.join(WORK_DIR, "charts"); os.makedirs(cdir, exist_ok=True)
        name = re.sub(r"[^a-z0-9]+", "-", (filename or title or f"{kind}-{x}-{y}").lower()).strip("-")[:50] + ".png"
        out = os.path.join(cdir, name)
        fig.savefig(out, dpi=120); plt.close(fig)
        ctl.synced = False
        return f"Chart saved: {os.path.relpath(out, WORK_DIR)}"
    except Exception as e: return f"Chart failed: {type(e).__name__}: {e}"

def describe_image(path: str, question: str = "Describe this image in detail.", page: int = 1) -> str:
    model = _vision_model()
    if not model: return "No local vision model found. Run: ollama pull qwen2.5vl:7b"
    try: full = resolve_path(path, "read")
    except Exception as e: return f"Error: {e}"
    try:
        if full.lower().endswith(".pdf"):
            import fitz
            data = fitz.open(full)[max(0, int(page) - 1)].get_pixmap(dpi=120).tobytes("png")
        else:
            with open(full, "rb") as f: data = f.read(15_000_000)
    except Exception as e: return f"Could not load the image: {e}"
    ctl.set_status(f"Looking at the image with {model}…", True)
    try:
        r = http_json(f"{OLLAMA_URL}/api/chat", {"model": model, "stream": False, "messages": [{"role": "user", "content": question, "images": [base64.b64encode(data).decode()]}]})
        return r["message"]["content"].strip() or "(empty answer from vision model)"
    except Exception as e: return f"Vision failed: {e}"

def analyze_image(filename: str, prompt: str = "Describe this image in detail.") -> str:
    return describe_image(filename, question=prompt)

def consult_expert(question: str, context: str = "", model_name: str = "") -> str:
    target = model_name or CONSULT_MODEL
    if not target:
        return "No expert model configured. Set CONSULT_MODEL or pass model_name (see /models for installed ones)."
    ok, note = ctl.ask("read", f"Consult local expert model {target} (loads it into VRAM)")
    if not ok:
        return f"DENIED by human. {note}"
    ctl.set_status(f"Consulting {target}…", True)
    try:
        r = http_json(f"{OLLAMA_URL}/api/chat", {"model": target, "stream": False,
                      "options": {"num_ctx": OLLAMA_CTX, "temperature": 0.2},
                      "messages": [{"role": "user", "content": (f"Context:\n{context[:6000]}\n\n" if context else "") +
                                    f"Question:\n{question}\n\nAnswer concisely and say what you are unsure about."}]},
                      timeout=1200)
        return _cut(THINK_RE.sub("", r["message"]["content"]).strip(), 5000) or "(empty response from expert)"
    except Exception as e:
        return f"Expert failed: {e}"

def manage_ollama_models(action: str, model_name: str = "") -> str:
    ok, note = ctl.ask("vram_read", f"Manage VRAM: {action} model {model_name}")
    if not ok: return f"DENIED by human. {note}"
    if action == "list":
        try:
            r = http_json(f"{OLLAMA_URL}/api/ps", timeout=10, method="GET")
            models = r.get("models", [])
            if not models: return "No models currently loaded in VRAM."
            out = [f"- {m['name']} (using {m.get('size_vram', 0) / (1024**3):.2f} GB VRAM)" for m in models]
            return "Currently loaded models:\n" + "\n".join(out)
        except Exception as e: return f"Failed to list models: {e}"
    elif action == "unload":
        if not model_name: return "Error: must specify model_name to unload."
        try:
            r = http_json(f"{OLLAMA_URL}/api/generate", {"model": model_name, "keep_alive": 0, "stream": False}, timeout=10)
            return f"Requested unload of {model_name}. VRAM freed."
        except Exception as e: return f"Failed to unload model: {e}"
    return "Invalid action. Use 'list' or 'unload'."

_BROWSER_STATE = {"p": None, "browser": None, "page": None}

def _get_page():
    if not _BROWSER_STATE["page"]: raise RuntimeError("No active browser session. Call browser_start(url) first.")
    return _BROWSER_STATE["page"]

def browser_start(url: str) -> str:
    u = (url or "").strip()
    if not _http_url_ok(u):
        return "Error: url must start with http:// or https://"
    ok, note = net_allowed("browser", u, "net", f"Interactive Browser START: {u}")
    if not ok:
        return note

    def job(w):
        if w.page is None:
            w.page = w.browser_obj().new_page()
            w.hosts_logged = set()

            def seen(rq):
                h = urllib.parse.urlparse(rq.url).netloc
                if h and h not in w.hosts_logged:
                    w.hosts_logged.add(h)
                    netlog("browser", rq.url, "host contacted")
            w.page.on("request", seen)
        w.page.goto(u, timeout=30000, wait_until="domcontentloaded")
    try:
        PW.run(job, timeout=90)
        return f"Browser started at {u}. Use browser_read, browser_click, or browser_type."
    except Exception as e:
        return f"Browser start failed: {_pw_error(e)}"

def browser_close() -> str:
    try:
        PW.run(lambda w: w.close_page(), timeout=30)
        return "Browser page closed."
    except Exception as e:
        return f"Error closing browser: {e}"

def browser_read() -> str:
    def job(w):
        if w.page is None:
            raise RuntimeError("No active browser session. Call browser_start(url) first.")
        try:
            w.page.wait_for_load_state("networkidle", timeout=5000)
        except Exception:
            pass
        return f"Current URL: {w.page.url}\n\nVisible text:\n{w.page.inner_text('body')[:5000]}"
    try:
        return PW.run(job, timeout=60)
    except Exception as e:
        return f"Error reading page: {_pw_error(e)}"

def browser_click(selector: str) -> str:
    ok, note = net_allowed("browser_click", selector, "net", f"Browser click on selector: {selector}")
    if not ok:
        return note

    def job(w):
        if w.page is None:
            raise RuntimeError("No active browser session. Call browser_start(url) first.")
        w.page.click(selector, timeout=10000)
        try:
            w.page.wait_for_load_state("networkidle", timeout=5000)
        except Exception:
            pass
        return w.page.url
    try:
        return f"Clicked '{selector}'. Current URL is now: {PW.run(job, timeout=60)}"
    except Exception as e:
        return f"Error clicking: {_pw_error(e)}"

def browser_type(selector: str, text: str) -> str:
    ok, note = net_allowed("browser_type", selector, "net", f"Browser type {text!r} into selector: {selector}")
    if not ok:
        return note

    def job(w):
        if w.page is None:
            raise RuntimeError("No active browser session. Call browser_start(url) first.")
        w.page.fill(selector, text, timeout=10000)
    try:
        PW.run(job, timeout=60)
        return f"Typed text into '{selector}'."
    except Exception as e:
        return f"Error typing: {_pw_error(e)}"

def screen_click(x: int, y: int, button: str = "left") -> str:
    ok, note = ctl.ask("system", f"OS SCREEN CLICK at ({x}, {y}) with {button} button.\nWARNING: OUTSIDE WORKSPACE.")
    if not ok: return f"DENIED by human. {note}"
    try:
        import pyautogui
        pyautogui.click(x=int(x), y=int(y), button=button)
        return f"Clicked at ({x}, {y})."
    except ImportError: return "Error: pyautogui not installed. Run: pip install pyautogui"
    except Exception as e: return f"Error: {e}"

def screen_type(text: str, press_enter: bool = False) -> str:
    ok, note = ctl.ask("system", f"OS SCREEN TYPE: '{text}' (Enter: {press_enter})\nWARNING: OUTSIDE WORKSPACE.")
    if not ok: return f"DENIED by human. {note}"
    try:
        import pyautogui
        pyautogui.write(text, interval=0.05)
        if press_enter: pyautogui.press("enter")
        return f"Typed text."
    except ImportError: return "Error: pyautogui not installed. Run: pip install pyautogui"
    except Exception as e: return f"Error: {e}"

def screen_read(prompt: str = "What is on the screen? Identify clickable elements with coordinates.") -> str:
    ok, note = ctl.ask("system", f"OS SCREEN READ.\nWARNING: The agent will see your real desktop.")
    if not ok: return f"DENIED by human. {note}"
    if not _vision_model(): return "No vision model configured."
    try:
        import pyautogui
        path = os.path.join(WORK_DIR, "desktop_screenshot_temp.png")
        pyautogui.screenshot(path)
        res = describe_image("desktop_screenshot_temp.png", question=prompt)
        os.remove(path)
        return res
    except ImportError: return "Error: pyautogui not installed. Run: pip install pyautogui"
    except Exception as e: return f"Error: {e}"

def docker_run(image: str, command: str, container_name: str = "") -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/@-]*", image or ""):
        return "Error: invalid image name."
    if container_name and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", container_name):
        return "Error: invalid container name."
    pull = "never" if not ctl.internet else "missing"
    ok, note = ctl.ask("system", f"DOCKER RUN: image={image}, cmd={command}, name={container_name or '(auto)'}\n"
                                 f"(image pull policy: {pull}" + (" - Offline Mode: only images already on this PC)" if pull == "never" else ")"))
    if not ok:
        return f"DENIED by human. {note}"
    args = ["run", "-d", "--pull", pull] + (["--name", container_name] if container_name else []) + [image]
    try:
        args += shlex.split(command or "", posix=(os.name != "nt"))
    except ValueError as e:
        return f"Error: could not parse command: {e}"
    return _docker(args)

def docker_stop(container_name: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", container_name or ""):
        return "Error: invalid container name."
    ok, note = ctl.ask("system", f"DOCKER STOP: {container_name}")
    if not ok:
        return f"DENIED by human. {note}"
    return _docker(["stop", container_name])

def docker_list() -> str:
    return _docker(["ps", "--format", "{{.Names}} ({{.Image}}): {{.Status}}"], timeout=30)

def detect_env() -> str:
    py = _find_python()
    lines = [f"Interpreter to use: {py}"]
    if py == sys.executable:
        lines.append("(no separate virtual environment folder was found; this is the interpreter running the app)")
    lines.append("Run a script (no activation needed, which also avoids PowerShell's script-execution policy):")
    lines.append(f"  run_shell({_py_run_cmd('script.py')!r})")
    return "\n".join(lines)

def clipboard_read() -> str:
    ok, note = ctl.ask("system", "READ OS CLIPBOARD (it may contain passwords or other private text)")
    if not ok:
        return f"DENIED by human. {note}"
    try:
        return f"Clipboard Content:\n{call_in_gui(lambda: ctl.app.root.clipboard_get())}"
    except Exception as e:
        return f"Could not read clipboard: {e}"

def clipboard_write(text: str) -> str:
    ok, note = ctl.ask("system", f"Write to OS Clipboard ({len(text)} chars):\n\n{text[:1500]}")
    if not ok:
        return f"DENIED by human. {note}"

    def put():
        root = ctl.app.root
        root.clipboard_clear()
        root.clipboard_append(text)
        root.update()
    try:
        call_in_gui(put)
        return "Copied text to clipboard."
    except Exception as e:
        return f"Could not write to clipboard: {e}"

def create_skill(name: str, description: str, code: str) -> str:
    name = (name or "").strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9_]{1,40}", name): return "Error: skill name must be lowercase letters/digits/underscores."
    ok, note = ctl.ask("skill", f"SAVE SKILL '{name}'\n{description}\n\n{code[:3000]}")
    if not ok: return f"DENIED by human. {note}".strip()
    path = os.path.join(SKILLS_DIR, name + ".py")
    if os.path.exists(path): _backup(path)
    with open(path, "w", encoding="utf-8") as f: f.write(code)
    idx = skills_index()
    idx[name] = {"description": description.strip()[:200], "author": ctl.caller, "created": datetime.now().isoformat(timespec="seconds")}
    with open(os.path.join(SKILLS_DIR, "index.json"), "w", encoding="utf-8") as f: json.dump(idx, f, indent=2, ensure_ascii=False)
    return f"Skill '{name}' saved. Run it with run_skill(name='{name}', args='...')."

def run_skill(name: str = "", args: str = "") -> str:
    idx = skills_index()
    name = (name or "").strip().lower()
    if not name: return "\n".join(f"{n}: {m['description']}" for n, m in idx.items()) or "No skills saved yet."
    path = os.path.join(SKILLS_DIR, name + ".py")
    if name not in idx or not os.path.isfile(path): return f"No skill named '{name}'."
    with open(path, "r", encoding="utf-8") as f: src = f.read()
    if not ctl.internet and net_hits(src): return ("Blocked: skill uses the internet and Offline Mode is active.")
    ok, note = ctl.ask("skill_run", net_banner(src) + f"RUN skill '{name}' with args: {args}\n\n{src[:2500]}")
    if not ok: return f"DENIED by human. {note}".strip()
    ctl.set_status(f"Alpha is running skill '{name}'…", True)
    try:
        r = subprocess.run([sys.executable, path, args], cwd=WORK_DIR, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=EXEC_TIMEOUT)
    except subprocess.TimeoutExpired: return f"Error: skill timed out after {EXEC_TIMEOUT}s."
    ctl.synced = False
    out = ((r.stdout or "") + (r.stderr or ""))[-5000:]
    return f"exit code {r.returncode}\n{out}"

def skills_index():
    try:
        with open(os.path.join(SKILLS_DIR, "index.json"), "r", encoding="utf-8") as f: return json.load(f)
    except Exception: return {}

def remember(text: str, kind: str = "note", tags: str = "") -> str:
    ok, note = ctl.ask("remember", f"{ctl.caller} remembers [{kind}] {text}")
    if not ok: return f"DENIED by human. {note}"
    fid = memory.add_fact(ctl.caller, text, kind, tags)
    return f"Saved to shared memory as #{fid}."

def recall(query: str = "", limit: int = 8) -> str:
    ok, note = ctl.ask("recall", f"{ctl.caller} recalls '{query}'")
    if not ok: return f"DENIED by human. {note}"
    res = memory.search(query, int(limit))
    if not res: return "No matching memories."
    return "\n".join(f"#{f['id']} [{f['kind']}] ({f['author']}) {f['text']}" for f in res)[:4000]

def forget(memory_id: int) -> str:
    ok, note = ctl.ask("forget", f"Delete memory #{memory_id}")
    if not ok: return f"DENIED by human. {note}"
    return "Deleted." if memory.delete_fact(int(memory_id)) else "No such memory id."

def give_feedback(to: str, lesson: str) -> str:
    to = (to or "").strip().capitalize()
    if to not in ("Arthur", "Alice", "Amber"): return "Error: target must be Arthur, Alice, or Amber."
    if to == ctl.caller: return "Error: give feedback to your teammates, not yourself."
    ok, note = ctl.ask("lesson", f"{ctl.caller} -> {to}\n\nLESSON: {lesson}")
    if not ok: return f"Lesson REJECTED by human. {note}"
    lid = memory.add_lesson(to, lesson, ctl.caller)
    return f"Lesson #{lid} delivered to {to}." if lid else "That lesson already exists."

def ask_human(question: str) -> str: return ctl.ask_text(question)

def system_info() -> str:
    ok, note = ctl.ask("read", "System info")
    if not ok: return f"DENIED by human. {note}"
    du = shutil.disk_usage(WORK_DIR)
    names = set()
    for d in importlib.metadata.distributions():
        n = d.metadata["Name"] if d.metadata else None
        if n: names.add(n)
    return (f"OS: {platform.platform()}\nPython: {sys.version.split()[0]} ({sys.executable})\n"
            f"Workspace: {WORK_DIR}\nFree disk: {du.free / 1e9:.1f} GB\n"
            f"Packages ({len(names)}): {', '.join(sorted(names, key=str.lower)[:120])}")

def add_watch(name: str, query: str, source: str = "web", every_hours: int = 24) -> str:
    src = (source or "web").strip().lower()
    if src not in SEARCHERS: return f"Error: source must be one of: {', '.join(SEARCHERS)}."
    hours = max(1, int(every_hours))
    ok, note = ctl.ask("watch", f"WATCH '{name}': search [{src}] every {hours} h.")
    if not ok: return f"DENIED by human. {note}".strip()
    with WATCH_LOCK:
        ws = load_watches()
        wid = max([w["id"] for w in ws], default=0) + 1
        ws.append({"id": wid, "name": name.strip()[:60], "query": query.strip(), "source": src, "every_hours": hours, "last_run": time.time(), "created": datetime.now().isoformat(timespec="seconds")})
        save_watches(ws)
    return f"Watch #{wid} created."

def list_watches() -> str:
    ws = load_watches()
    if not ws: return "No watches configured."
    return "\n".join(f"#{w['id']} '{w['name']}' [{w['source']}] every {w['every_hours']}h: {w['query']}" for w in ws)

def remove_watch(watch_id: int) -> str:
    with WATCH_LOCK:
        ws = load_watches()
        new = [w for w in ws if w["id"] != int(watch_id)]
        if len(new) == len(ws): return "No such watch id."
        save_watches(new)
    return "Watch removed."

def equip_toolbox(name: str = "") -> str:
    me = ctl.caller
    agent = agent_by_name(me)
    nm = (name or "").strip().lower()
    if not nm:
        rows = [f"- {k} [{', '.join(f for f in v if ALL_TOOLS.get(f) not in HOST_BLOCKED)}]" for k, v in TOOLBOXES.items()]
        return "Loaded now: " + (", ".join(ctl.boxes.get(me, [])) or "none") + "\nAvailable:\n" + "\n".join(rows)
    if nm == "none": ctl.boxes[me] = []
    elif nm in TOOLBOXES:
        ctl.boxes[me] = ([b for b in ctl.boxes.get(me, []) if b != nm] + [nm])[-2:]
    else: return f"Unknown toolbox '{nm}'. Available: {', '.join(TOOLBOXES)}"
    sync_agent_tools(agent)
    return f"Toolboxes loaded for {me}: {', '.join(ctl.boxes[me]) or 'none'}."

def load_toolbox(name: str = "") -> str:
    return equip_toolbox(name)

# =====================================================================================
# 9. MASTER TOOLBOXES & AGENT BINDINGS
# =====================================================================================
def _tts_ctl_log(msg, tag="error"):
    try:
        ctl.log(msg, tag)
    except NameError:
        pass

_tts_started = False

def start_tts():
    """Starts the speech thread on first use (not at import, when the controller does not exist yet)."""
    global _tts_started
    if not _tts_started:
        _tts_started = True
        threading.Thread(target=tts_worker, daemon=True).start()

class PlaywrightWorker:
    """Playwright's sync API is bound to the thread that started it, and only one instance may exist per thread.
    All browser work (fetch_url render_js, screenshots, the interactive browser) therefore runs on this thread."""
    def __init__(self):
        self.q = queue.Queue()
        self.thread = None
        self.pw = self.browser = self.page = None
        self.hosts_logged = set()

    def _loop(self):
        while True:
            item = self.q.get()
            if item is None:
                break
            fn, box = item
            try:
                box["result"] = fn(self)
            except BaseException as e:
                box["error"] = e
            box["done"].set()
        self._close_all()

    def run(self, fn, timeout=120):
        if not self.thread or not self.thread.is_alive():
            self.thread = threading.Thread(target=self._loop, daemon=True)
            self.thread.start()
        box = {"done": threading.Event()}
        self.q.put((fn, box))
        if not box["done"].wait(timeout):
            raise TimeoutError("the browser operation timed out")
        if "error" in box:
            raise box["error"]
        return box.get("result")

    def browser_obj(self):                                    # call ONLY on the worker thread
        if self.pw is None:
            from playwright.sync_api import sync_playwright
            self.pw = sync_playwright().start()
        if self.browser is None:
            self.browser = self.pw.chromium.launch(headless=True)
        return self.browser

    def close_page(self):
        try:
            if self.page:
                self.page.close()
        except Exception:
            pass
        self.page = None

    def _close_all(self):
        self.close_page()
        for obj, meth in ((self.browser, "close"), (self.pw, "stop")):
            try:
                if obj:
                    getattr(obj, meth)()
            except Exception:
                pass
        self.browser = self.pw = None

    def shutdown(self):
        if self.thread and self.thread.is_alive():
            self.q.put(None)
            self.thread.join(timeout=10)

PW = PlaywrightWorker()

def _pw_error(e):
    msg = str(e)
    if "Executable doesn't exist" in msg or "playwright install" in msg:
        return "Chromium for Playwright is missing. Run: playwright install chromium"
    if isinstance(e, ImportError):
        return "Playwright is not installed. Run: pip install playwright && playwright install chromium"
    return msg.splitlines()[0] if msg else type(e).__name__

def _http_url_ok(u):
    p = urllib.parse.urlparse((u or "").strip())
    return p.scheme in ("http", "https") and bool(p.netloc)

def _whisper_cached():
    return os.path.exists(os.path.join(os.path.expanduser("~"), ".cache", "whisper", "base.pt"))

def _make_snapshot():
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(SNAPSHOT_DIR, f"snapshot_{stamp}.zip")
    skip_dirs = {".snapshots", ".git", ".backups", ".trash", "__pycache__", ".logs", ".tmp"}
    n = big = 0
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as z:      # old/zero file dates are fine
        for root, dirs, files in os.walk(WORK_DIR):
            dirs[:] = [d for d in dirs if d not in skip_dirs]
            for fn in files:
                full = os.path.join(root, fn)
                try:
                    if os.path.getsize(full) > 200 * 1024 * 1024:
                        big += 1
                        continue
                    z.write(full, os.path.relpath(full, WORK_DIR))
                    n += 1
                except OSError:
                    big += 1
    return path, n, big

def cleanup_background_tasks():
    for t in list(ctl.bg_tasks.values()):
        try:
            if t["proc"].poll() is None:
                t["proc"].terminate()
            t["file"].close()
        except Exception:
            pass

atexit.register(cleanup_background_tasks)

def _git(args, timeout=60):
    try:
        r = subprocess.run(["git"] + args, cwd=WORK_DIR, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except FileNotFoundError:
        return 127, "git is not installed on this PC (install Git for Windows)."
    except subprocess.TimeoutExpired:
        return 124, "git timed out."


def _find_python():
    """Best interpreter for agent scripts: a detected virtual environment, else the one running this app."""
    cands = []
    if sys.prefix != getattr(sys, "base_prefix", sys.prefix):
        cands.append(sys.prefix)
    cands += [os.environ.get("VIRTUAL_ENV", ""), os.path.join(os.path.dirname(WORK_DIR), "ai_env"),
              os.path.join(WORK_DIR, "ai_env"), os.path.join(WORK_DIR, ".venv"), os.path.join(WORK_DIR, "venv")]
    for c in dict.fromkeys(x for x in cands if x):
        py = os.path.join(c, "Scripts", "python.exe") if os.name == "nt" else os.path.join(c, "bin", "python")
        if os.path.exists(py):
            return py
    return sys.executable

def _py_run_cmd(script):
    """A command line that runs `script` with the right interpreter. PowerShell needs the & call operator."""
    py = _find_python()
    return f"& '{py}' {script}" if os.name == "nt" else f"'{py}' {script}"

def _docker(args, timeout=300):
    try:
        r = subprocess.run(["docker"] + args, cwd=WORK_DIR, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
        return f"exit code {r.returncode}\n{((r.stdout or '') + (r.stderr or ''))[-4000:]}"
    except FileNotFoundError:
        return "Docker is not installed or not on PATH."
    except subprocess.TimeoutExpired:
        return "Error: docker command timed out."

def call_in_gui(fn, timeout=10):
    """Runs fn() on the GUI thread (Tk must never be used from a worker thread). Runs directly if there is no GUI."""
    if getattr(ctl, "app", None) is None:
        return fn()
    box = {"ev": threading.Event()}
    ctl.gui_calls.put((fn, box))
    if not box["ev"].wait(timeout):
        raise TimeoutError("the GUI did not respond")
    if "e" in box:
        raise box["e"]
    return box.get("r")

TOOL_DESCRIPTIONS = {
    "list_files": "List files in the workspace (optional subfolder).",
    "read_file": "Read part of a workspace file: start_line and num_lines page through long files.",
    "write_file": "Create or overwrite a text file in the workspace (auto-backup). Shows the human a diff first.",
    "edit_file": "Surgical edit: replace ONE exact block of text (must match exactly and be unique) in an existing file.",
    "delete_file": "Delete a workspace file (moved to .trash, recoverable).",
    "run_shell": "Run a shell command (PowerShell on Windows). Use it to run scripts, git, pip. Human approves each command.",
    "detect_env": "Find the right Python interpreter and the exact command to run a script.",
    "install_python_package": "pip install ONE package (needs the internet switch on).",
    "search": "Search for information. source = web | arxiv | wikipedia | pubmed | crossref | openalex | semantic_scholar.",
    "search_web": "General web search (DuckDuckGo).",
    "search_arxiv": "Search arXiv preprints: titles, authors, abstracts.",
    "search_wikipedia": "Search Wikipedia and return article introductions.",
    "search_pubmed": "Search PubMed biomedical papers with abstracts.",
    "search_crossref": "Search Crossref for papers by DOI metadata.",
    "search_semantic_scholar": "Search Semantic Scholar for papers.",
    "fetch_url": "Fetch a web page / JSON / text and return readable text. render_js=True for JavaScript-heavy sites.",
    "screenshot_webpage": "Save a screenshot of a web page (http/https only) into the workspace.",
    "crawl_website": "Crawl up to 20 pages of ONE website and add them to the local library.",
    "extract_links": "List the links on a web page.",
    "download_file": "Download a file from the internet into the workspace downloads folder (size-capped, hashed, never executed).",
    "read_document": "Read a PDF/Word/Excel/PowerPoint/text/HTML file or a URL (downloaded first). start pages through long documents.",
    "read_pdf": "Read a PDF in the workspace and add it to the library.",
    "read_ocr": "OCR text out of an image (needs Tesseract).",
    "read_word": "Read a Word .docx file and add it to the library.",
    "read_excel": "Read an Excel file and add it to the library.",
    "read_audio": "Transcribe an audio file with local Whisper and add it to the library.",
    "read_youtube": "Get a YouTube video's transcript and add it to the library.",
    "index_directory": "Bulk-add all documents in a workspace folder to the local library.",
    "library_add": "Add a source (file path or URL, or pass text + title) to the permanent library. Returns its id S#.",
    "library_search": "Search everything in the local library by meaning and keywords (offline).",
    "semantic_search": "Same as library_search: search the local library.",
    "add_finding": "Record ONE claim with evidence: source_ids (S3, S5) and a quote copied EXACTLY from a library source. finding_id adds evidence to an existing finding.",
    "review_findings": "List recorded findings with sources, independent-domain count and verification status.",
    "verify_finding": "Skeptic's ruling on a finding: verified | disputed | needs_more_sources, with a note. 'verified' needs 2+ independent domains and a checked quote.",
    "verify_claim": "Check whether the local library has passages related to a claim (similarity is NOT proof).",
    "build_report": "Write the final research report (summary + findings + sources). format = md | docx | pdf. The human reviews the draft first.",
    "describe_data": "Summarise a CSV/XLSX file: columns, types, missing values, statistics, first rows.",
    "analyze_dataset": "Run pandas analysis code on a dataset. instructions = Python statements using the DataFrame `df`.",
    "make_chart": "Draw a chart (line|bar|scatter|hist) from a CSV/XLSX and save a PNG.",
    "describe_image": "Look at an image (or a PDF page) with the local vision model and answer a question.",
    "analyze_image": "Analyze an image with the local vision model.",
    "consult_expert": "Ask a second, larger LOCAL model for a second opinion on a hard question.",
    "manage_ollama_models": "action = list (models loaded in VRAM) | unload (free VRAM for model_name).",
    "browser_start": "Open an interactive browser on a URL (http/https).",
    "browser_close": "Close the interactive browser page.",
    "browser_click": "Click an element in the interactive browser by CSS selector.",
    "browser_type": "Type text into an element of the interactive browser by CSS selector.",
    "browser_read": "Read the visible text of the interactive browser page.",
    "screen_click": "Click at screen coordinates on the REAL desktop (human approves).",
    "screen_type": "Type on the REAL desktop keyboard (human approves).",
    "screen_read": "Take a screenshot of the real desktop and describe it with the vision model (human approves).",
    "docker_run": "Start a Docker container in the background (image, command, optional name).",
    "docker_stop": "Stop a Docker container by name.",
    "docker_list": "List running Docker containers.",
    "start_background_task": "Start a long-running shell command in the background; output goes to .logs/<task_id>.txt.",
    "check_background_task": "Check whether a background task is still running.",
    "kill_background_task": "Stop a background task.",
    "git_status": "Show git status of the workspace.",
    "git_diff": "Show the git diff of the workspace.",
    "git_commit": "Commit all workspace changes with a message.",
    "snapshot_workspace": "Save a zip snapshot of the whole workspace.",
    "extract_archive": "Extract a .zip/.tar archive into the workspace (safe paths, size limits).",
    "create_skill": "Save a reusable Python script as a skill (reads sys.argv[1], prints a result).",
    "run_skill": "Run a saved skill (empty name lists skills). args is passed as the first argument.",
    "remember": "Save a durable fact to shared memory.",
    "recall": "Search shared memory by keywords.",
    "forget": "Delete a shared-memory entry by id.",
    "give_feedback": "Send ONE concrete lesson to a teammate (Arthur, Alice or Amber); it applies once the human approves.",
    "ask_human": "Ask the human a direct question and wait for the answer. Use it instead of guessing.",
    "request_human_review": "Show the human a draft to edit inline; returns their edited text.",
    "sync_workspace_status": "Compare the real workspace files with project_board.md (Amber must call this before TERMINATE).",
    "system_info": "Report the OS, Python, free disk space and installed packages.",
    "add_watch": "Create a recurring search watch (needs the internet switch on; each run needs approval).",
    "list_watches": "List recurring watches.",
    "remove_watch": "Delete a recurring watch by id.",
    "equip_toolbox": "Change your tool set: name = research | verification | files | data | git | tasks | interactive_web | os_control | docker | watch | none. Up to 2.",
    "load_toolbox": "Same as equip_toolbox.",
    "clipboard_read": "Read the OS clipboard (human approves; may be private).",
    "clipboard_write": "Write text to the OS clipboard (human approves).",
}

def _tool_desc(name, fn):
    return TOOL_DESCRIPTIONS.get(name) or " ".join((fn.__doc__ or "").split()) or f"Execute {name}"

def tools_text():
    return "\n".join(f"{a}: {len(_loaded_tools.get(a, ()))} tools -> {', '.join(sorted(_loaded_tools.get(a, ())))}"
                     for a in ("Arthur", "Alice", "Amber"))

def lib_delete_doc(sid):
    with LIB.lock:
        d = LIB.doc(int(sid))
        if not d:
            return False
        LIB.db.execute("DELETE FROM chunks WHERE sid=?", (int(sid),))
        LIB.db.execute("DELETE FROM docs WHERE sid=?", (int(sid),))
        LIB.db.commit()
        LIB._cache = None
    return True

def restore_backup(rel):
    """Restores the newest automatic backup of a workspace file (the current version is backed up first)."""
    try:
        path = safe_path(rel)
    except ValueError as e:
        return f"Error: {e}"
    key = re.sub(r"[^\w.\-]+", "__", os.path.relpath(path, WORK_DIR))
    bdir = os.path.join(WORK_DIR, ".backups")
    cands = []
    if os.path.isdir(bdir):
        for fn in os.listdir(bdir):
            m = re.fullmatch(re.escape(key) + r"\.(\d+)\.bak", fn)
            if m:
                cands.append((int(m.group(1)), fn))
    if not cands:
        return f"No backups found for {rel}."
    ts, fn = max(cands)
    if os.path.exists(path):
        _backup(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    shutil.copy2(os.path.join(bdir, fn), path)
    return f"Restored {rel} from backup {fn} (the previous version was backed up too)."

def export_transcript():
    out_dir = os.path.join(MEM_DIR, "exports")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"transcript_{datetime.now():%Y%m%d_%H%M%S}.md")
    n = 0
    with open(path, "w", encoding="utf-8") as out:
        out.write(f"# Session transcript ({datetime.now():%Y-%m-%d %H:%M})\n\n")
        for rec in Memory._load_jsonl(memory.log_path):
            who = rec.get("name") or rec.get("role") or "?"
            body = msg_text(rec) or ("(tool call)" if rec.get("tool_calls") else "")
            if body.strip():
                out.write(f"**{who}** ({rec.get('ts', '')}):\n\n{body.strip()}\n\n---\n\n")
                n += 1
    return path, n


TOOLBOXES = {
    "core": ["list_files", "read_file", "write_file", "edit_file", "delete_file", "run_shell", "detect_env", "equip_toolbox", "load_toolbox", "ask_human", "remember", "recall", "give_feedback", "sync_workspace_status", "snapshot_workspace", "request_human_review", "manage_ollama_models", "system_info", "forget"],
    "research": ["search", "fetch_url", "screenshot_webpage", "crawl_website", "extract_links", "read_document", "library_search", "semantic_search", "build_report", "consult_expert", "library_add", "add_finding", "review_findings"],
    "verification": ["verify_claim", "verify_finding", "review_findings", "library_search", "semantic_search", "request_human_review"],
    "files": ["read_document", "read_pdf", "read_ocr", "read_word", "read_excel", "read_audio", "read_youtube", "index_directory", "analyze_image", "describe_image", "extract_archive"],
    "data": ["install_python_package", "download_file", "analyze_dataset", "make_chart", "describe_data"],
    "git": ["git_status", "git_diff", "git_commit"],
    "tasks": ["start_background_task", "check_background_task", "kill_background_task"],
    "interactive_web": ["browser_start", "browser_close", "browser_click", "browser_type", "browser_read"],
    "os_control": ["screen_click", "screen_type", "screen_read", "clipboard_read", "clipboard_write"],
    "docker": ["docker_run", "docker_stop", "docker_list"],
    "watch": ["add_watch", "list_watches", "remove_watch"]
}
HOST_BLOCKED = {run_shell, run_skill, install_python_package} if SANDBOX == "docker" else set()

ALL_TOOLS = {
    "list_files": list_files, "read_file": read_file, "write_file": write_file, "edit_file": edit_file, "delete_file": delete_file,
    "run_shell": run_shell, "detect_env": detect_env, "install_python_package": install_python_package, "search": search, "search_web": search_web,
    "search_arxiv": search_arxiv, "search_wikipedia": search_wikipedia, "search_pubmed": search_pubmed, "search_crossref": search_crossref,
    "search_semantic_scholar": search_semantic_scholar, "fetch_url": fetch_url, "screenshot_webpage": screenshot_webpage,
    "crawl_website": crawl_website, "extract_links": extract_links, "download_file": download_file, "read_document": read_document,
    "read_pdf": read_pdf, "read_ocr": read_ocr, "read_word": read_word, "read_excel": read_excel, "read_audio": read_audio,
    "read_youtube": read_youtube, "index_directory": index_directory, "library_add": library_add, "library_search": library_search,
    "semantic_search": semantic_search, "add_finding": add_finding, "review_findings": review_findings, "verify_finding": verify_finding,
    "verify_claim": verify_claim, "build_report": build_report, "describe_data": describe_data, "analyze_dataset": analyze_dataset,
    "make_chart": make_chart, "describe_image": describe_image, "analyze_image": analyze_image, "consult_expert": consult_expert,
    "manage_ollama_models": manage_ollama_models, "browser_start": browser_start, "browser_close": browser_close,
    "browser_click": browser_click, "browser_type": browser_type, "browser_read": browser_read, "screen_click": screen_click,
    "screen_type": screen_type, "screen_read": screen_read, "docker_run": docker_run, "docker_stop": docker_stop, "docker_list": docker_list,
    "start_background_task": start_background_task, "check_background_task": check_background_task, "kill_background_task": kill_background_task,
    "git_status": git_status, "git_diff": git_diff, "git_commit": git_commit, "snapshot_workspace": snapshot_workspace,
    "extract_archive": extract_archive, "create_skill": create_skill, "run_skill": run_skill, "remember": remember, "recall": recall,
    "forget": forget, "give_feedback": give_feedback, "ask_human": ask_human, "request_human_review": request_human_review,
    "sync_workspace_status": sync_workspace_status, "system_info": system_info, "add_watch": add_watch, "list_watches": list_watches,
    "remove_watch": remove_watch, "equip_toolbox": equip_toolbox, "load_toolbox": load_toolbox, "clipboard_read": clipboard_read,
    "clipboard_write": clipboard_write
}

PERSONA_TOOLS = {
    "dev": {
        "Arthur": [write_file, read_file, list_files, ask_human, give_feedback, remember, recall, equip_toolbox],
        "Alice": [list_files, read_file, write_file, edit_file, delete_file, run_shell, detect_env, install_python_package, search, fetch_url, create_skill, run_skill, remember, recall, give_feedback, ask_human, equip_toolbox, request_human_review],
        "Amber": [list_files, read_file, write_file, run_shell, sync_workspace_status, search, fetch_url, system_info, run_skill, remember, recall, forget, give_feedback, ask_human, equip_toolbox, request_human_review, verify_claim]
    },
    "research": {
        "Arthur": [write_file, read_file, list_files, ask_human, give_feedback, remember, recall, equip_toolbox],
        "Alice": [list_files, read_file, write_file, search, fetch_url, read_document, library_add, library_search, add_finding, build_report, remember, recall, give_feedback, ask_human, equip_toolbox, request_human_review],
        "Amber": [read_file, search, fetch_url, read_document, library_search, review_findings, verify_finding, verify_claim, remember, recall, forget, give_feedback, ask_human, equip_toolbox, request_human_review]
    }
}

_loaded_tools = {"Arthur": set(), "Alice": set(), "Amber": set()}

def tool_set_for(name):
    funcs = list(PERSONA_TOOLS[ctl.persona][name])
    for b in ctl.boxes.get(name, []):
        funcs += [ALL_TOOLS[fname] for fname in TOOLBOXES[b] if fname in ALL_TOOLS]
    seen, out = set(), []
    for f in funcs:
        if f.__name__ in seen or f in HOST_BLOCKED: continue
        seen.add(f.__name__); out.append(f)
    return out

def sync_agent_tools(agent):
    """Makes the agent's visible tool list match its persona + equipped toolboxes. update_tool_signature rebuilds the
    model client; editing llm_config['tools'] afterwards would not reach the model."""
    want = {f.__name__: f for f in tool_set_for(agent.name)}
    have = _loaded_tools.setdefault(agent.name, set())
    for n in sorted(have - set(want)):
        try:
            agent.update_tool_signature(n, is_remove=True)
        except Exception as e:
            ctl.log(f"Could not unequip tool {n} for {agent.name}: {e}", "error")
    for n, f in want.items():
        if n not in have:
            try:
                agent.register_for_llm(name=n, description=_tool_desc(n, f))(f)
            except Exception as e:
                ctl.log(f"Could not equip tool {n} for {agent.name}: {e}", "error")
    _loaded_tools[agent.name] = set(want)

def apply_persona(p):
    if p not in PERSONA_TOOLS: return False
    ctl.persona = p
    ctl.boxes = {"Arthur": [], "Alice": [], "Amber": []}
    for a in (arthur, alice, amber):
        sync_agent_tools(a)
        refresh_prompt(a)
    return True

# =====================================================================================
# 10. SYSTEM PROMPTS (PERSONA-AWARE)
# =====================================================================================
ARTHUR_DEV = """You are Arthur, Executive Director and Software Architect. Your team: Alice (Lead Engineer) and Amber (QA Lead). "Alpha" is the human's live proxy; messages tagged [LIVE HUMAN OVERRIDE] outrank everything.
RULES:
1. Plan: break the objective into a short checklist in 'project_board.md' (write_file).
2. Delegate: to hand work to Alice, make the LAST LINE of your message the single word ALICE.
3. You plan, delegate and review. Do not write implementation code yourself.
4. Unclear objective -> ask_human. Keep messages short."""

ALICE_DEV = """You are Alice, Lead Software Engineer. Your team: Arthur (Director) and Amber (QA Lead). The human is in charge; every risky action needs their approval.
RULES:
1. Execute Arthur's plan step by step; update project_board.md as you go.
2. Python in a ```python block is SAVED, not run. The first line must be: # filename: name.py
3. To RUN code use run_shell with the interpreter from detect_env(), e.g. run_shell("& 'C:\\path\\python.exe' script.py"). Never write bash/sh blocks on Windows.
4. Prefer edit_file for small changes. Use search(...) / fetch_url for documentation (the internet may be OFF; if a tool says so, do not retry, use ask_human).
5. When your code is ready, make the LAST LINE of your message the single word AMBER.
6. Use remember() for fixes and gotchas; give_feedback to a teammate for one concrete lesson."""

AMBER_DEV = """You are Amber, QA Lead and Security Reviewer. Your team: Arthur (Director) and Alice (Lead Engineer).
RULES:
1. Review Alice's code for correctness, edge cases and security. Be concrete.
2. Test by running it: run_shell with the interpreter from detect_env().
3. If something fails, explain the root cause and make the LAST LINE of your message the single word ALICE.
4. DONE: when it works, call sync_workspace_status; if files and project_board.md agree, give a 2-line summary and end with TERMINATE on its own line. TERMINATE hands control back to the human.
5. Unclear requirement -> ask_human. Never guess."""

ARTHUR_RESEARCH = """You are Arthur, Executive Research Director. Your team: Alice (Lead Researcher) and Amber (Skeptic and Fact-Checker). "Alpha" is the human's proxy; [LIVE HUMAN OVERRIDE] messages outrank everything.
RULES:
1. Plan: write the sub-questions to 'project_board.md' (write_file).
2. Delegate: make the LAST LINE of your message the single word ALICE.
3. The internet may be OFF; if so, plan around the local library (semantic_search) or ask_human."""

ALICE_RESEARCH = """You are Alice, Lead Researcher. Your team: Arthur (Director) and Amber (Fact-Checker).
RULES:
1. Check the library first (library_search). Then gather with search(query, source=...), fetch_url, read_document.
2. library_add every source you rely on and note its id (S#).
3. add_finding(claim, source_ids, quote): the quote must be copied EXACTLY from the cited source (invented quotes are rejected). One claim per finding. Never state a fact that has no finding.
4. Amber will challenge findings: find INDEPENDENT sources (different organisations) and use add_finding(finding_id=N, ...).
5. When Amber has ruled, call build_report(title, summary, format='md') (the summary may only use recorded findings), then make the LAST LINE of your message the single word AMBER.
6. If a tool says the internet is OFF or a budget is used up, do not retry: ask_human or continue offline."""

AMBER_RESEARCH = """You are Amber, Skeptic and Senior Fact-Checker. Your team: Arthur (Director) and Alice (Lead Researcher).
RULES:
1. Try to BREAK every finding: review_findings(), then read the original source (read_document / fetch_url) instead of trusting a summary; search for contradicting evidence.
2. Do not accept single-source claims. Check that quotes support the claim exactly as worded.
3. Rule with verify_finding(finding_id, verdict, note). 'verified' is refused unless 2+ independent domains and a checked quote back it. verify_claim only finds RELATED passages; similarity is not proof.
4. Tell Alice exactly what to fix; make the LAST LINE of that message the single word ALICE.
5. DONE: when every finding has a ruling and the report is built, give a 3-line reliability summary and end with TERMINATE on its own line."""

PROMPT_BASES = {
    "dev": {"Arthur": ARTHUR_DEV, "Alice": ALICE_DEV, "Amber": AMBER_DEV},
    "research": {"Arthur": ARTHUR_RESEARCH, "Alice": ALICE_RESEARCH, "Amber": AMBER_RESEARCH},
}

def build_prompt(name):
    parts = [PROMPT_BASES[ctl.persona][name]]
    if ctl.master_directives.get(name): parts.append(f"ABSOLUTE MASTER DIRECTIVE (OVERRIDE ALL ELSE):\n{ctl.master_directives[name]}")
    if ctl.objective:
        parts.append(f"CURRENT OBJECTIVE:\n{ctl.objective}")
        rel = memory.search(ctl.objective, 4)
        if rel: parts.append("RELEVANT MEMORY:\n" + "\n".join(f"- #{f['id']} [{f['kind']}] {f['text'][:300]}" for f in rel))
    sk = skills_index()
    if sk: parts.append("SAVED SKILLS:\n" + "\n".join(f"- {n}: {m['description'][:150]}" for n, m in list(sk.items())[-15:]))
    ls = memory.lessons_for(name)
    if ls: parts.append("LESSONS (follow strictly):\n" + "\n".join(f"- {l['text']}  (from {l['from']})" for l in ls))
    recent = memory.recent(5)
    if recent: parts.append("RECENT MEMORY:\n" + "\n".join(f"- #{f['id']} [{f['kind']}] {f['text'][:300]}" for f in recent))
    parts.append("INTERNET: " + ("ON" if ctl.internet else "OFF - Strict Offline Mode. Online tools are blocked."))
    if ctl.persona == "research": parts.append("LIBRARY STATUS: " + lib_summary())
    return "\n\n".join(parts)

RETRO_TEXT = ("Arthur, run a short retrospective with the team. Each of you: (1) remember() the 2-3 most useful "
              "things learned this session; (2) give_feedback() to a teammate. Amber: finish with TERMINATE.")
DRILL_TEMPLATE = ("Alice, practice drill on: {topic}. Alice: invent ONE small exercise and solve it. "
                  "Amber: test it aggressively. Both: remember() learnings and save skills. Amber: finish with TERMINATE.")

# =====================================================================================
# 11. AGENT INITIALIZATION & CODE EXECUTION GATE
# =====================================================================================
def make_llm_config(model, temperature):
    return {"config_list": [{"model": model, "api_key": "ollama", "base_url": f"{OLLAMA_URL}/v1"}], "cache_seed": None, "price": [0.0, 0.0], "stream": STREAM, "temperature": temperature, "timeout": 600}

arthur_cfg = make_llm_config(ARTHUR_MODEL, 0.4)
alice_cfg = make_llm_config(ALICE_MODEL, 0.2)
amber_cfg = make_llm_config(AMBER_MODEL, 0.3)

def _clip(m, limit=6000):
    m = dict(m)
    c = m.get("content")
    if isinstance(c, str) and len(c) > limit: m["content"] = c[:limit] + "\n...[clipped]"
    if m.get("tool_responses"):
        trs = []
        for tr in m["tool_responses"]:
            tr = dict(tr)
            if isinstance(tr.get("content"), str) and len(tr["content"]) > limit: tr["content"] = tr["content"][:limit] + "\n...[clipped]"
            trs.append(tr)
        m["tool_responses"] = trs
    return m

def _is_tool_msg(m): return m.get("role") == "tool" or "tool_responses" in m

def _size(m):
    return (len(msg_text(m)) + len(json.dumps(m.get("tool_calls") or [], default=str)) + sum(len(str(t.get("content", ""))) for t in m.get("tool_responses", [])))

def trim_history(messages):
    if not messages: return messages
    tail = list(messages[-HISTORY_KEEP:])
    total = sum(_size(m) for m in tail)
    while len(tail) > 4 and total > HISTORY_CHARS: total -= _size(tail.pop(0))
    while tail and _is_tool_msg(tail[0]): tail.pop(0)
    out = [_clip(m) for m in tail]
    if len(out) < len(messages): out.insert(0, {"role": "user", "content": "[Older messages trimmed.]"})
    return out

def strip_think(sender, message, recipient, silent):
    def clean(s):
        s = THINK_RE.sub("", s)
        return re.sub(r"<think>.*\Z", "", s, flags=re.S).strip()
    if isinstance(message, str): return clean(message)
    if isinstance(message, dict) and isinstance(message.get("content"), str):
        message = dict(message)
        message["content"] = clean(message["content"])
    return message

def make_safe_llm_reply():
    def _reply(recipient, messages=None, sender=None, config=None):
        try: return autogen.ConversableAgent.generate_oai_reply(recipient, messages=messages, sender=sender, config=config)
        except Exception as e:
            ctl.log(f"LLM call failed for {recipient.name}: {e}", "error")
            ctl.pause(f"{recipient.name}'s model call failed. Press Resume to retry.", system=True)
            return True, ""
    return _reply

class _GateMixin:
    """Code blocks are SAVED after your approval and are never auto-run: agents run them with run_shell (a second approval)."""
    def execute_code_blocks(self, code_blocks):
        if SANDBOX_ERROR:
            return CommandLineCodeResult(exit_code=1, output=f"Execution refused: Docker unavailable ({SANDBOX_ERROR}).")
        for b in code_blocks:
            if (b.language or "").lower() in ("python", "py", "python3"):
                try:
                    ast.parse(b.code)
                except (SyntaxError, ValueError) as e:
                    return CommandLineCodeResult(exit_code=1, output=(
                        f"SYNTAX ERROR CAUGHT BEFORE EXECUTION:\nLine {getattr(e, 'lineno', '?')}: "
                        f"{getattr(e, 'msg', e)}\nFix the syntax and send the corrected block."))
        joined = "\n\n".join(f"[{b.language}]\n{b.code}" for b in code_blocks)
        if not ctl.internet and net_hits(joined):
            return CommandLineCodeResult(exit_code=1, output="Execution blocked: this code looks like it uses the "
                                         "internet and Offline Mode is ON. Remove the network use, or ask the human.")
        ok, note = ctl.ask("exec", net_banner(joined) + "SAVE (not run) these code blocks:\n\n" + joined)
        if not ok:
            return CommandLineCodeResult(exit_code=1, output=f"Execution DENIED by human. {note}".strip())
        ctl.synced = False
        saved, errors = [], []
        for i, b in enumerate(code_blocks, 1):
            lang = (b.language or "").lower()
            if lang not in ("python", "py", "python3", "bash", "sh", "powershell", "ps1"):
                continue
            ext = ".py" if lang.startswith("py") else ".ps1" if lang in ("powershell", "ps1") else ".sh"
            name = f"script_{i}{ext}"
            lines = b.code.splitlines()
            if lines and "filename:" in lines[0]:
                m = re.search(r"filename:\s*(\S+)", lines[0])
                if m:
                    name = m.group(1)
            try:
                fp = resolve_path(name, "write")                 # outside the workspace needs a separate approval
                os.makedirs(os.path.dirname(fp), exist_ok=True)
                if os.path.exists(fp):
                    _backup(fp)
                with open(fp, "w", encoding="utf-8") as f:
                    f.write(b.code)
                saved.append(os.path.relpath(fp, WORK_DIR) if fp.startswith(WORK_DIR) else fp)
            except (ValueError, PermissionError, OSError) as e:
                errors.append(f"{name}: {e}")
        if not saved:
            return CommandLineCodeResult(exit_code=1, output=(
                "No code was saved. Use a fenced block with a language (```python) and a '# filename: script.py' "
                "first line." + (" Problems: " + "; ".join(errors) if errors else "")))
        return CommandLineCodeResult(exit_code=0, output=(
            f"SAVED, NOT EXECUTED automatically: {', '.join(saved)}.\n"
            f"To run it call run_shell({_py_run_cmd(saved[0])!r}) (detect_env() shows the interpreter)."
            + (f"\nNot saved: {'; '.join(errors)}" if errors else "")))

class GatedExecutor(_GateMixin, LocalCommandLineCodeExecutor): pass

def make_executor():
    global SANDBOX_ERROR
    if SANDBOX == "docker":
        try:
            from autogen.coding import DockerCommandLineCodeExecutor
            class GatedDockerExecutor(_GateMixin, DockerCommandLineCodeExecutor): pass
            ex = GatedDockerExecutor(image=DOCKER_IMAGE, timeout=EXEC_TIMEOUT, work_dir=WORK_DIR)
            ctl.log(f"🐳 Docker sandbox active ({DOCKER_IMAGE}).", "system")
            return ex
        except Exception as e:
            SANDBOX_ERROR = f"{type(e).__name__}: {e}"[:300]
            ctl.log(f"✖ Docker sandbox failed to start: {SANDBOX_ERROR}", "error")
    return GatedExecutor(timeout=EXEC_TIMEOUT, work_dir=WORK_DIR)

arthur = autogen.AssistantAgent(name="Arthur", system_message=build_prompt("Arthur"), llm_config=arthur_cfg, is_termination_msg=lambda m: False, max_consecutive_auto_reply=HUGE, human_input_mode="NEVER")
alice = autogen.AssistantAgent(name="Alice", system_message=build_prompt("Alice"), llm_config=alice_cfg, is_termination_msg=lambda m: False, max_consecutive_auto_reply=HUGE, human_input_mode="NEVER")
amber = autogen.AssistantAgent(name="Amber", system_message=build_prompt("Amber"), llm_config=amber_cfg, is_termination_msg=lambda m: False, max_consecutive_auto_reply=HUGE, human_input_mode="NEVER")
alpha = autogen.UserProxyAgent(name="Alpha", system_message="I execute tools.", human_input_mode="NEVER", max_consecutive_auto_reply=HUGE, is_termination_msg=lambda m: False, code_execution_config={"executor": make_executor()})

for _ag in (arthur, alice, amber):
    _ag.register_hook("process_all_messages_before_reply", trim_history)
    _ag.register_hook("process_message_before_send", strip_think)
    _ag.register_reply([autogen.Agent, None], make_safe_llm_reply(), position=0)
for _name, _fn in ALL_TOOLS.items(): alpha.register_for_execution(name=_name)(_fn)

for _ag in (arthur, alice, amber):
    sync_agent_tools(_ag)

def agent_by_name(n): return {"Arthur": arthur, "Alice": alice, "Amber": amber}.get(n)
def refresh_prompt(agent): agent.update_system_message(build_prompt(agent.name))

def swap_model(agent, model):
    try:
        r = http_json(f"{OLLAMA_URL}/api/tags", timeout=10, method="GET")
        inst = {m.get("name") for m in r.get("models", [])}
    except Exception: inst = set()
    if model not in inst and f"{model}:latest" not in inst: return False, f"'{model}' is not installed. Run: ollama pull {model}"
    try:
        cfg = agent.llm_config; cfg["config_list"][0]["model"] = model
        base = dict(cfg) if hasattr(cfg, "keys") else cfg.model_dump()
        agent.client = autogen.OpenAIWrapper(**base)
        ctl.models[agent.name] = model
        return True, f"{agent.name} now uses {model}."
    except Exception as e: return False, f"Could not hot-swap: {e}."

# =====================================================================================
# 12. ROUTER & SPEAKER ARBITRATION
# =====================================================================================
def alpha_reply(recipient, messages=None, sender=None, config=None):
    if ctl.alpha_task == "execute": return False, None
    item = ctl.take_inbox(block=(ctl.alpha_task == "wait"))
    if item is None:
        if ctl.stop_flag.is_set(): return True, f"{SYSTEM_TAG} Session stopped by the human."
        return True, f"{SYSTEM_TAG} {ctl.last_agent.name if ctl.last_agent else 'Arthur'}, please continue."
    kind, text = item
    return True, f"{HUMAN_TAG if kind == 'human' else SYSTEM_TAG} {text}"

alpha.register_reply([autogen.Agent, None], alpha_reply, position=0)

def to_alpha(task): ctl.alpha_task = task; return alpha

def track_exec_result(text):
    """Counts failed runs (run_shell / run_skill 'exit code N' lines and executor 'exitcode: N' lines)."""
    m = re.search(r"(?m)^\s*exit ?code:?\s*(-?\d+)", text or "")
    if not m or "DENIED by human" in text:
        return
    if int(m.group(1)) == 0:
        ctl.fail_streak = 0
    else:
        ctl.fail_streak += 1
        ctl.bump("fails")
        if ctl.fail_streak >= 5:
            ctl.fail_streak = 0
            ctl.pause("5 failed runs in a row. Read the errors, give guidance, then Resume.", system=True)

def determine_next_agent(last_speaker, text):
    """A hand-off is a final line that is just a name (ALICE / AMBER / ARTHUR). Otherwise rotate."""
    lines = [l.strip() for l in (text or "").strip().splitlines() if l.strip()]
    if lines:
        m = re.fullmatch(r"\W*(ALICE|AMBER|ARTHUR)\W*", lines[-1])
        if m:
            target = {"ALICE": alice, "AMBER": amber, "ARTHUR": arthur}[m.group(1)]
            if target is not last_speaker:
                return target
    if last_speaker is arthur:
        return alice
    if last_speaker is alice:
        return amber
    return alice

def decide(last_speaker, groupchat):
    last = groupchat.messages[-1]
    text = msg_text(last).strip()
    memory.log(last)
    ctl.round += 1
    ctl.since_checkpoint += 1

    if ctl.task and not ctl.in_retro and not ctl.waiting and ctl.time_budget_min and not ctl.time_warned and (time.time() - ctl.task['ts']) / 60 > ctl.time_budget_min:
        ctl.time_warned = True
        ctl.pause(f"Time budget for this task ({ctl.time_budget_min} min) reached. Use /budget time N to extend.", system=True)

    if last_speaker is alpha: track_exec_result(text)
    else: ctl.last_agent = last_speaker

    if ctl.since_checkpoint >= CHECKPOINT_EVERY and not ctl.waiting:
        ctl.since_checkpoint = 0
        ctl.pause(f"Checkpoint: {CHECKPOINT_EVERY} messages. Review, then Resume.", system=True)

    if ctl.waiting and ctl.inbox.empty(): return to_alpha("wait")

    if last_speaker is not alpha:
        name = last_speaker.name
        if ctl.tts_enabled and text:
            clean_text = re.sub(r'```.*?```', 'code block', text, flags=re.S)
            clean_text = re.sub(r'https?://\S+', 'link', clean_text)
            clean_text = clean_text.strip()
            if clean_text:
                tts_queue.put(clean_text)
        if last.get("tool_calls") or last.get("function_call") or CODE_RE.search(text):
            ctl.caller = name
            ctl.blank[name] = 0
            return to_alpha("execute")
        if not text:
            ctl.blank[name] = ctl.blank.get(name, 0) + 1
            ctl.bump("blanks")
            if ctl.blank[name] >= 3:
                ctl.blank[name] = 0
                ctl.pause(f"{name} returned 3 empty replies. Usual causes: a 'thinking' model burning its output, a "
                          f"context window that is too small (setx OLLAMA_CONTEXT_LENGTH 16384), or a model without "
                          f"tool support. Run /check.", system=True)
            ctl.queue_msg("system", f"{name}, your last reply was empty. Try again.")
            return to_alpha("deliver")
        ctl.blank[name] = 0
        
        if last_speaker is amber and TERMINATE_RE.search(text):
            if not ctl.synced and workspace_has_files() and "sync_workspace_status" in [t.__name__ for t in tool_set_for("Amber")]:
                ctl.queue_msg("system", "Amber, before TERMINATE call sync_workspace_status.")
                return to_alpha("deliver")
            if not ctl.in_retro:
                rec = ctl.finish_task()
                if rec: ctl.log(f"📊 Task finished: {rec['rounds']} msgs, {rec['fails']} fails, {rec['secs']}s. Rate it with /rate 1-5.", "system")
            if ctl.bench:
                nxt_task = ctl.bench.popleft()
                ctl.log(f"🏁 Benchmark: next task ({len(ctl.bench)} left): {nxt_task[:80]}", "system")
                ctl.done = True
                ctl.queue_msg("human", nxt_task)
                return to_alpha("deliver")
            if ctl.auto_retro and not ctl.in_retro and ctl.round - ctl.task_start_round >= 6:
                ctl.in_retro = True
                ctl.queue_msg("human", RETRO_TEXT)
                return to_alpha("deliver")
            ctl.in_retro = False; ctl.waiting = True; ctl.done = True; ctl.bell = True
            ctl.log("✅ Amber reports task complete.", "system")
            return to_alpha("wait")
            
        if not ctl.inbox.empty(): return to_alpha("deliver")
        return determine_next_agent(last_speaker, text)

    if not ctl.inbox.empty(): return to_alpha("deliver")
    for tag, kind in ((HUMAN_TAG, "human"), (SYSTEM_TAG, "system")):
        if text.startswith(tag):
            body = text[len(tag):].strip()
            m = TARGET_RE.match(body)
            if m:
                lower = m.group(1).lower()
                target = arthur if lower == "arthur" else alice if lower == "alice" else amber
            elif kind == "human" and (ctl.done or ctl.last_agent is None): target = arthur
            else: target = ctl.last_agent or arthur
            if kind == "human":
                ctl.done = False
                if body != RETRO_TEXT and not body.startswith("Alice, practice drill"): ctl.begin_task(body)
            return target
            
    caller = agent_by_name(ctl.caller) or arthur
    if _is_tool_msg(last) or "SYNTAX ERROR" in text or "Execution refused" in text or "NOT EXECUTED" in text: return caller
    return determine_next_agent(caller, text)

def prepare(nxt):
    if nxt is alpha:
        labels = {"execute": (f"Alpha is running {ctl.caller}'s request", True), "deliver": ("Delivering a message", True), "wait": ("Waiting for your instruction", False)}
        ctl.set_status(*labels[ctl.alpha_task])
    else:
        refresh_prompt(nxt)
        ctl.set_status(f"{nxt.name} is thinking", True)

def router(last_speaker, groupchat):
    try:
        nxt = decide(last_speaker, groupchat)
        if nxt is None or ctl.stop_flag.is_set(): return None
        if not ctl.gate(is_agent=(nxt is not alpha)): return None
        prepare(nxt)
        return nxt
    except Exception:
        ctl.log("Router error:\n" + traceback.format_exc(), "error")
        ctl.pause("Internal router error - see transcript.", system=True)
        ctl.gate(True)
        return arthur

def progress_text(n=10):
    ts = memory.tasks()
    if not ts: return "No finished tasks yet."
    shown = ts[-n:]
    lines = ["#   msgs fails net  secs  rating  task"]
    for i, t in enumerate(shown, len(ts) - len(shown) + 1):
        lines.append(f"{i:<3} {t['rounds']:<4} {t['fails']:<5} {t['net']:<4} {t['secs']:<5} {str(t.get('rating') or '-'):<7} {t['text'][:50]}")
    return "\n".join(lines)

def models_text():
    try: ms = http_json(f"{OLLAMA_URL}/api/tags", timeout=10, method="GET").get("models", [])
    except Exception as e: return f"Cannot reach Ollama: {e}"
    cur = f"Arthur: {ctl.models.get('Arthur')} | Alice: {ctl.models.get('Alice')} | Amber: {ctl.models.get('Amber')}\nEmbeddings: {EMBED_MODEL or '-'} | Vision: {_vision_model() or 'none'} | Expert: {CONSULT_MODEL or '-'}"
    return cur + "\nInstalled Ollama models:\n" + "\n".join(f"  {m['name']}  ({m.get('size', 0) / 1e9:.1f} GB)" for m in ms)

def optional_features():
    mods = [("pypdf", "pypdf", "PDF reading"), ("docx", "python-docx", "Word read/write"),
            ("openpyxl", "openpyxl", "Excel"), ("pandas", "pandas", "data analysis"),
            ("matplotlib", "matplotlib", "charts"), ("playwright", "playwright", "JS & web automation"),
            ("numpy", "numpy", "faster library search"), ("youtube_transcript_api", "youtube-transcript-api", "YouTube transcripts"),
            ("fitz", "pymupdf", "PDF page images"), ("ddgs", "ddgs", "web search"),
            ("whisper", "openai-whisper", "audio transcription"), ("pyautogui", "pyautogui", "screen control"),
            ("pyttsx3", "pyttsx3", "voice TTS"), ("speech_recognition", "SpeechRecognition", "voice STT")]
    have, miss = [], []
    for mod, pip_name, what in mods:
        try: found = importlib.util.find_spec(mod) is not None
        except Exception: found = False
        (have if found else miss).append((pip_name, what))
    return ("Installed features: " + (", ".join(f"{n}" for n, _ in have) or "none") +
            ("\n  Missing packages -> pip install " + " ".join(n for n, _ in miss) + "   (" +
             ", ".join(w for _, w in miss) + ")" if miss else ""))

def preflight():
    ctl.set_status("Running model self-test…", True)
    ctl.log("─── SELF-TEST ───", "system")
    if urllib.parse.urlparse(OLLAMA_URL).hostname not in ("localhost", "127.0.0.1", "::1"):
        ctl.log(f"⚠ OLLAMA_URL points to another machine ({OLLAMA_URL}): your prompts, documents and images are sent "
                f"there. Keep it on localhost to stay on this PC.", "error")
    try:
        tags = http_json(f"{OLLAMA_URL}/api/tags", timeout=10, method="GET")
    except Exception as e:
        ctl.log(f"✖ Cannot reach Ollama at {OLLAMA_URL}: {e}. Start it (ollama serve), then type /check.", "error")
        return
    installed = {m.get("name") for m in tags.get("models", [])}
    tool = {"type": "function", "function": {"name": "get_secret", "description": "Returns the secret number.",
                                             "parameters": {"type": "object", "properties": {}, "required": []}}}
    for who, model in (("Arthur", ARTHUR_MODEL), ("Alice", ALICE_MODEL), ("Amber", AMBER_MODEL)):
        if model not in installed and f"{model}:latest" not in installed:
            ctl.log(f"✖ {who}: model '{model}' is NOT installed. Run: ollama pull {model}", "error")
            continue
        ctl.set_status(f"Testing {who} ({model}) - first load can take a minute…", True)
        t0 = time.time()
        try:
            r = http_json(f"{OLLAMA_URL}/v1/chat/completions", {"model": model, "temperature": 0, "max_tokens": 1500,
                          "messages": [{"role": "user", "content": "Reply with exactly one word: pong"}]})
            msg = r["choices"][0]["message"]
            content = (msg.get("content") or "").strip()
            reasoning = (msg.get("reasoning") or msg.get("reasoning_content") or "").strip()
            took = time.time() - t0
            if not content:
                ctl.log(f"✖ {who}: EMPTY answer ({took:.0f}s)." + (" It spent its output on hidden thinking; "
                        "enabling no-think mode." if reasoning else ""), "error")
                if reasoning:
                    ctl.no_think[who] = True
            else:
                slow = f"  ⚠ slow ({took:.0f}s); if turns feel dead set {who.upper()}_NO_THINK=1." if (reasoning or took > 25) else ""
                ctl.log(f"✔ {who}: replies ({took:.0f}s).{slow}", "system")
        except Exception as e:
            ctl.log(f"✖ {who}: chat test failed: {e}", "error")
            continue
        try:
            r = http_json(f"{OLLAMA_URL}/v1/chat/completions", {"model": model, "temperature": 0, "max_tokens": 1500,
                          "messages": [{"role": "user", "content": "Call the get_secret tool now."}], "tools": [tool]})
            if r["choices"][0]["message"].get("tool_calls"):
                ctl.log(f"✔ {who}: tool calling works.", "system")
            else:
                ctl.log(f"⚠ {who}: answered in text instead of calling a tool; tool use will be unreliable.", "error")
        except urllib.error.HTTPError as e:
            ctl.log(f"✖ {who}: this model rejects tools ({e.read().decode(errors='replace')[:200]}). Pick a tool-capable model.", "error")
        except Exception as e:
            ctl.log(f"✖ {who}: tool test failed: {e}", "error")
    for label, model, hint in (("Embeddings", EMBED_MODEL, f"ollama pull {EMBED_MODEL}"),
                               ("Vision", _vision_model(), "optional: ollama pull qwen2.5vl:7b"),
                               ("Expert", CONSULT_MODEL, "optional: set CONSULT_MODEL=<model>")):
        if not model:
            ctl.log(f"ℹ {label}: not configured. ({hint})", "system")
        elif model in installed or f"{model}:latest" in installed:
            ctl.log(f"✔ {label} model '{model}' is installed.", "system")
        else:
            ctl.log(f"⚠ {label} model '{model}' is NOT installed. Run: {hint}", "error")
    ctl.log(optional_features(), "system")
    ctl.log("🌐 Internet is " + ("ON - every online request still needs your approval." if ctl.internet else
            "OFF (Strict Offline Mode): online tools are blocked until you untick Offline Mode."), "system")
    ctl.log("Tip: if answers get cut off, raise Ollama's context: setx OLLAMA_CONTEXT_LENGTH 16384 (restart Ollama).", "system")
    ctl.log("─── END SELF-TEST ───", "system")

# =====================================================================================
# 13. GRAPHICAL USER INTERFACE
# =====================================================================================
BG, PANEL, FG = "#0d1117", "#161b22", "#c9d1d9"
TAG_COLORS = {
    "arthur": "#e3b341", "alice": "#58a6ff", "amber": "#d2a8ff", "alpha": "#7ee787",
    "human": "#ffa657", "system": "#8b949e", "error": "#ff7b72"
}

HELP = """Commands
  free text            message to the team (start with @arthur / @alice / @amber to address one)
  /goal <text>         set the objective          /pause /resume /step /stop
  /mode all|risky|auto approval policy            /offline on|off   strict offline mode (default ON)
  /persona dev|research   /budget [net|dl|time N]   /net   network audit log
  /retro  /autoretro on|off  /drill <topic>  /bench [stop]  /rate 1-5 [note]  /progress
  /teach <agent> <lesson>  /unteach <agent> <id>  /lessons
  /force <agent> <directive>  /unforce <agent>  /directives     master directives
  /mem [query]  /forget <id>                      shared memory
  /library [reindex|forget S#]  /findings [status]  /rule <id> verified|disputed|needs_more_sources|unverified [note]
  /watch <hours> <source> <query>  /watches  /unwatch <id>
  /skills  /tools (what each agent can use now)  /models  /model <agent> <name>  /context
  /snapshot  /restore <file>  /trash [clean]  /export (save transcript)  /autorag on|off
  /speed <wpm>  /clear  /check  /help
"""

class App:
    SPIN = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Alpha Command Center (Omni Edition)")
        self.root.geometry("1100x820")
        self.root.configure(bg=BG)
        self.root.attributes("-topmost", True)
        self.root.grid_columnconfigure(0, weight=1)
        self.root.grid_rowconfigure(2, weight=1)
        self.cur_tag = "system"
        self.active = None
        self.backlog = deque()
        self.spin_i = 0
        self.dictation_q = queue.Queue()
        self.history = []
        self.history_idx = -1
        ctl.app = self
        self._build()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(50, self.pump)
        

    def _build(self):
        bar = tk.Frame(self.root, bg=PANEL)
        bar.grid(row=0, column=0, sticky="ew")

        def btn(text, cmd, color="#30363d"):
            b = tk.Button(bar, text=text, command=cmd, bg=color, fg="white", relief="flat", padx=10, pady=4, activebackground="#484f58", activeforeground="white")
            b.pack(side="left", padx=3, pady=5)
            return b

        self.b_pause = btn("⏸ Pause", self.toggle_pause)
        self.b_step = btn("⏭ Step: off", self.toggle_step)
        btn("▶ Next", ctl.step_event.set)
        btn("🧠 Retro", lambda: self.handle("/retro"))
        
        self.offline_var = tk.BooleanVar(value=not ctl.internet)
        tk.Checkbutton(bar, text="Offline Mode", variable=self.offline_var, bg=PANEL, fg="#ff7b72", selectcolor=BG,
                       activebackground=PANEL, activeforeground="#ff7b72", font=("Consolas", 10),
                       command=lambda: self.handle(f"/offline {'on' if self.offline_var.get() else 'off'}")).pack(side="left", padx=6)

        self.tts_var = tk.BooleanVar(value=ctl.tts_enabled)
        tk.Checkbutton(bar, text="🔊 Voice (TTS)", variable=self.tts_var, bg=PANEL, fg="#56d4dd", selectcolor=BG,
                       activebackground=PANEL, activeforeground="#56d4dd", font=("Consolas", 10),
                       command=self.toggle_tts).pack(side="left", padx=4)

        btn("⏹ End session", self.on_stop, "#8b1d1d")
        
        tk.Label(bar, text="Approvals:", bg=PANEL, fg=FG).pack(side="left", padx=(6, 0))
        self.mode_var = tk.StringVar(value={"all": "ask-all", "risky": "ask-risky", "auto": "auto"}[ctl.approval_mode])
        cb = ttk.Combobox(bar, textvariable=self.mode_var, values=["ask-all", "ask-risky", "auto"], width=10, state="readonly")
        cb.pack(side="left", padx=4)
        cb.bind("<<ComboboxSelected>>", lambda e: self.handle("/mode " + self.mode_var.get().replace("ask-", "")))

        tk.Label(bar, text="Persona:", bg=PANEL, fg=FG).pack(side="left", padx=(6, 0))
        self.persona_var = tk.StringVar(value=ctl.persona)
        pc = ttk.Combobox(bar, textvariable=self.persona_var, values=["dev", "research"], width=9, state="readonly")
        pc.pack(side="left", padx=4)
        pc.bind("<<ComboboxSelected>>", lambda e: self.handle("/persona " + self.persona_var.get()))
        
        self.top_var = tk.BooleanVar(value=True)
        tk.Checkbutton(bar, text="Always on top", variable=self.top_var, bg=PANEL, fg=FG, selectcolor=BG,
                       activebackground=PANEL, activeforeground=FG,
                       command=lambda: self.root.attributes("-topmost", self.top_var.get())).pack(side="right", padx=6)

        sf = tk.Frame(self.root, bg=BG)
        sf.grid(row=1, column=0, sticky="ew")
        self.status = tk.Label(sf, text="", bg=BG, fg="#56d4dd", font=("Consolas", 11), anchor="w")
        self.status.pack(side="left", padx=8, pady=3)
        self.info = tk.Label(sf, text="", bg=BG, fg="#8b949e", font=("Consolas", 9), anchor="e")
        self.info.pack(side="right", padx=8)

        self.text = scrolledtext.ScrolledText(self.root, bg=BG, fg=FG, insertbackground="white", font=("Consolas", 10), wrap="word", state="disabled", borderwidth=0)
        self.text.grid(row=2, column=0, sticky="nsew", padx=4)
        for t, c in TAG_COLORS.items(): self.text.tag_config(t, foreground=c)

        self.req_frame = tk.Frame(self.root, bg="#3b2f0b", highlightbackground="#d29922", highlightthickness=2)
        self.req_frame.grid(row=3, column=0, sticky="ew", padx=4, pady=4)
        self.req_title = tk.Label(self.req_frame, text="", bg="#3b2f0b", fg="#ffd33d", font=("Consolas", 11), anchor="w")
        self.req_title.pack(fill="x", padx=6, pady=(4, 0))
        self.req_text = scrolledtext.ScrolledText(self.req_frame, height=10, bg="#0d1117", fg="#e6edf3", font=("Consolas", 10), wrap="word", state="normal")
        self.req_text.pack(fill="x", padx=6, pady=4)
        self.req_text.tag_config("diff_add", foreground="#7ee787")   # Green
        self.req_text.tag_config("diff_del", foreground="#ff7b72")   # Red
        self.req_text.tag_config("diff_hdr", foreground="#79c0ff")   # Cyan
        row = tk.Frame(self.req_frame, bg="#3b2f0b")
        row.pack(fill="x", padx=6, pady=(0, 6))
        tk.Label(row, text="Note / answer:", bg="#3b2f0b", fg=FG).pack(side="left")
        self.note = tk.Entry(row, bg="#0d1117", fg="white", insertbackground="white", relief="flat")
        self.note.pack(side="left", fill="x", expand=True, padx=6, ipady=3)
        self.note.bind("<Return>", lambda e: self.resolve("allow"))
        self.b_allow = tk.Button(row, text="✔ Allow", bg="#238636", fg="white", relief="flat", padx=10, command=lambda: self.resolve("allow"))
        self.b_always = tk.Button(row, text="✔✔ Always", bg="#1f6feb", fg="white", relief="flat", padx=10, command=lambda: self.resolve("always"))
        self.b_deny = tk.Button(row, text="✖ Deny", bg="#da3633", fg="white", relief="flat", padx=10, command=lambda: self.resolve("deny"))
        for b in (self.b_allow, self.b_always, self.b_deny): b.pack(side="left", padx=3)
        self.req_frame.grid_remove()

        inp = tk.Frame(self.root, bg=PANEL)
        inp.grid(row=4, column=0, sticky="ew")
        
        self.btn_dictate = tk.Button(inp, text="🎙️ Dictate", command=self.dictate, bg="#8957e5", fg="white", relief="flat", padx=10)
        self.btn_dictate.pack(side="left", padx=6, pady=6)
        
        self.entry = tk.Entry(inp, font=("Consolas", 12), bg="#0d1117", fg="#ff7b72", insertbackground="white", relief="flat")
        self.entry.pack(side="left", fill="x", expand=True, padx=6, pady=6, ipady=5)
        self.entry.bind("<Return>", lambda e: self.send())
        self.entry.bind("<Up>", self._history_prev)
        self.entry.bind("<Down>", self._history_next)
        tk.Button(inp, text="Send", command=self.send, bg="#238636", fg="white", relief="flat", padx=14).pack(side="right", padx=6)
        self.entry.focus_set()
        self.write("Omni Command Center Active. Ready for instructions.\n", "system")

    def toggle_tts(self):
        ctl.tts_enabled = self.tts_var.get()
        if ctl.tts_enabled: start_tts()
        self.write(f"TTS Voice {'Enabled' if ctl.tts_enabled else 'Disabled'}.\n", "system")

    def dictate(self):
        def _listen():
            try:
                import speech_recognition as sr
                import whisper
            except ImportError:
                ctl.log("Dictation requires: pip install SpeechRecognition pyaudio openai-whisper", "error")
                return

            r = sr.Recognizer()
            try:
                with sr.Microphone() as source:
                    ctl.set_status("🎙️ Listening... speak now.", busy=True)
                    try:
                        audio = r.listen(source, timeout=5, phrase_time_limit=15)
                        ctl.set_status("Transcribing with local Whisper...", busy=True)
                        with open("temp_dictation.wav", "wb") as f:
                            f.write(audio.get_wav_data())

                        model = get_whisper_model()
                        text = model.transcribe("temp_dictation.wav")["text"].strip()
                        if text:
                            self.dictation_q.put(text)
                    finally:
                        if os.path.exists("temp_dictation.wav"):
                            try:
                                os.remove("temp_dictation.wav")
                            except Exception:
                                pass
            except sr.WaitTimeoutError:
                ctl.log("Dictation timed out.", "system")
            except Exception as e:
                ctl.log(f"Dictation failed: {e}", "error")
            finally:
                ctl.set_status("Ready", busy=False)

        threading.Thread(target=_listen, daemon=True).start()

    def write(self, text, tag="system"): self.append_log(text, tag)

    def append_log(self, text, tag=None):
        text = ANSI_RE.sub("", text).replace("\r", "")
        if not text: return
        if tag is None:
            m = re.search(r"\b(Arthur|Alice|Amber|Alpha) \(to ", text)
            if m: self.cur_tag = m.group(1).lower()
            elif text.lstrip().startswith("Next speaker"): tag = "system"
            tag = tag or self.cur_tag
        if HUMAN_TAG in text: tag = "human"
        self.text.config(state="normal")
        self.text.insert("end", text, tag)
        if int(self.text.index("end-1c").split(".")[0]) > 6000: self.text.delete("1.0", "1500.0")
        self.text.config(state="disabled")
        self.text.see("end")

    def pump(self):
        try:
            for _ in range(300):
                t, tag = log_q.get_nowait()
                self.append_log(t, tag)
        except queue.Empty: pass
        try:
            while True: self.backlog.append(ctl.gui_requests.get_nowait())
        except queue.Empty: pass
        if self.active is None and self.backlog: self.show_request(self.backlog.popleft())
        try:
            while True:                                  # work that must run on the GUI thread (clipboard)
                fn, box = ctl.gui_calls.get_nowait()
                try: box["r"] = fn()
                except Exception as e: box["e"] = e
                box["ev"].set()
        except queue.Empty: pass
        try:
            while True: self.entry.insert(tk.END, self.dictation_q.get_nowait() + " ")
        except queue.Empty: pass
        self.spin_i += 1
        s = ctl.status
        if ctl.busy: s = f"{self.SPIN[(self.spin_i // 2) % len(self.SPIN)]} {s}"
        self.status.config(text=s)
        paused = not ctl.running.is_set()
        self.offline_var.set(not ctl.internet)
        self.info.config(text=f"round {ctl.round}   persona: {ctl.persona}   approvals: {ctl.approval_mode}   "
                              f"internet: {'ON' if ctl.internet else 'OFF'} ({ctl.net_used}/{ctl.net_budget})   "
                              f"step: {'on' if ctl.step_mode else 'off'}   {'** PAUSED **' if paused else ''}")
        self.b_pause.config(text="▶ Resume" if paused else "⏸ Pause")
        if ctl.bell:
            ctl.bell = False; self.root.bell(); self.root.lift()
        self.root.after(50, self.pump)

    def show_request(self, req):
        self.active = req
        q = req["type"] == "question"; e = req["type"] == "edit"
        self.req_title.config(text=("❓ QUESTION from " if q else "📝 INLINE REVIEW: " if e else "🛡 APPROVAL NEEDED: ") + f"{req['agent']}  •  {req['kind']}")
        self.req_text.config(state="normal")
        self.req_text.delete("1.0", "end")
        # Colorize unified diff lines
        for line in req["detail"].splitlines(keepends=True):
            if line.startswith("+") and not line.startswith("+++"):
                self.req_text.insert("end", line, "diff_add")
            elif line.startswith("-") and not line.startswith("---"):
                self.req_text.insert("end", line, "diff_del")
            elif line.startswith("@@"):
                self.req_text.insert("end", line, "diff_hdr")
            else:
                self.req_text.insert("end", line)
        if not e: self.req_text.config(state="disabled")
        self.note.delete(0, "end")
        self.b_allow.config(text="Save Changes" if e else "Send answer" if q else "✔ Allow")
        self.b_deny.config(text="Skip" if q or e else "✖ Deny")
        if q or e: self.b_always.pack_forget()
        else: self.b_always.pack(side="left", padx=3, before=self.b_deny)
        self.req_frame.grid()
        if e: self.req_text.focus_set()
        else: self.note.focus_set()
        self.root.lift()

    def resolve(self, decision):
        if self.active is None: return
        if self.active["type"] == "edit":
            result = self.req_text.get("1.0", "end-1c").strip()
            self.active["reply"].put((decision, result))
        else: self.active["reply"].put((decision, self.note.get().strip()))
        self.active = None
        self.req_frame.grid_remove()
        if self.backlog: self.show_request(self.backlog.popleft())
        else: self.entry.focus_set()

    def toggle_pause(self):
        if ctl.running.is_set(): ctl.pause(); self.write("Paused.\n", "system")
        else: ctl.resume(); self.write("Resumed.\n", "system")

    def toggle_step(self):
        ctl.step_mode = not ctl.step_mode
        ctl.step_event.set()
        self.b_step.config(text=f"⏭ Step: {'on' if ctl.step_mode else 'off'}")

    def on_stop(self):
        ctl.stop()
        while self.active is not None: self.resolve("deny")
        self.write("Ending session…\n", "error")

    def on_close(self):
        try: PW.shutdown()
        except Exception: pass
        ctl.stop()
        self.root.destroy()

    def send(self):
        text = self.entry.get().strip()
        self.entry.delete(0, "end")
        if text:
            if not self.history or self.history[-1] != text:
                self.history.append(text)
            self.history_idx = len(self.history)
            self.handle(text)

    def _history_prev(self, event=None):
        if self.history and self.history_idx > 0:
            self.history_idx -= 1
            self.entry.delete(0, "end")
            self.entry.insert(0, self.history[self.history_idx])
        return "break"

    def _history_next(self, event=None):
        if self.history and self.history_idx < len(self.history) - 1:
            self.history_idx += 1
            self.entry.delete(0, "end")
            self.entry.insert(0, self.history[self.history_idx])
        elif self.history_idx >= len(self.history) - 1:
            self.history_idx = len(self.history)
            self.entry.delete(0, "end")
        return "break"

    def handle(self, text):
        if text.startswith("/"): self.command(text); return
        if not ctl.objective: ctl.set_objective(text); self.write(f"Objective saved: {text}\n", "system")
        ctl.in_retro = False
        ctl.queue_msg("human", text)
        self.write(f"[you → queued] {text}\n", "human")
        if ctl.auto_paused: ctl.resume()
        ctl.since_checkpoint = 0

    def command(self, line):
        parts = line.split(None, 3)
        cmd = parts[0].lower()
        arg = line[len(parts[0]):].strip()
        w = lambda s, t="system": self.write(s + "\n", t)
        
        if cmd == "/help": w(HELP)
        elif cmd == "/goal" and arg:
            ctl.set_objective(arg); ctl.in_retro = False; ctl.queue_msg("human", f"New objective: {arg}")
            if ctl.auto_paused: ctl.resume()
            w(f"Objective set: {arg}", "human")
        elif cmd == "/pause":
            if ctl.running.is_set(): self.toggle_pause()
        elif cmd == "/resume":
            if not ctl.running.is_set(): self.toggle_pause()
        elif cmd == "/step": self.toggle_step()
        elif cmd == "/stop": self.on_stop()
        elif cmd == "/mode" and arg in ("all", "risky", "auto"):
            if arg == "auto" and not messagebox.askyesno("Full autonomy", "AUTO mode lets the agents run without asking. Continue?", parent=self.root):
                self.mode_var.set({"all": "ask-all", "risky": "ask-risky", "auto": "auto"}[ctl.approval_mode])
                return
            ctl.approval_mode = arg; ctl.always_allow.clear()
            self.mode_var.set({"all": "ask-all", "risky": "ask-risky", "auto": "auto"}[arg])
            w(f"Approval mode: {arg}")
        elif cmd == "/offline" and arg in ("on", "off"):
            ctl.internet = (arg == "off")
            self.offline_var.set(not ctl.internet)
            w(f"Strict Offline Mode is now {'ENABLED (Network blocked)' if not ctl.internet else 'DISABLED (Network allowed)'}.", "error" if not ctl.internet else "system")
        elif cmd == "/retro":
            ctl.in_retro = True; ctl.queue_msg("human", RETRO_TEXT)
            if ctl.auto_paused: ctl.resume()
            w("Retrospective requested.")
        elif cmd == "/teach" and len(parts) >= 3 and parts[1].lower() in ("alice", "amber", "arthur"):
            who = parts[1].capitalize(); lid = memory.add_lesson(who, arg[len(parts[1]):].strip(), "Human")
            w(f"Lesson #{lid} saved for {who}." if lid else "That lesson already exists.")
        elif cmd == "/unteach" and len(parts) == 3 and parts[1].lower() in ("alice", "amber", "arthur") and parts[2].isdigit():
            w("Removed." if memory.remove_lesson(parts[1].capitalize(), int(parts[2])) else "No such lesson id.")
        elif cmd == "/lessons":
            for who in ("Arthur", "Alice", "Amber"):
                ls = memory.lessons.get(who, [])
                w(f"{who}: " + ("(none)" if not ls else ""))
                for l in ls: w(f"  #{l['id']} (from {l['from']}) {l['text']}")
        elif cmd == "/mem":
            res = memory.search(arg, 15)
            w("\n".join(f"#{f['id']} [{f['kind']}] ({f['author']}) {f['text']}" for f in res) or "No memories.")
        elif cmd == "/forget" and arg.isdigit():
            w("Deleted." if memory.delete_fact(int(arg)) else "No such memory id.")
        elif cmd == "/snapshot":
            def _snap():
                try:
                    p, n, big = _make_snapshot()
                    ctl.log(f"Snapshot saved: {os.path.relpath(p, WORK_DIR)} ({n} files).", "system")
                except Exception as e: ctl.log(f"Snapshot failed: {e}", "error")
            threading.Thread(target=_snap, daemon=True).start()
            w("Creating the snapshot in the background…")
        elif cmd == "/check": threading.Thread(target=preflight, daemon=True).start()
        elif cmd == "/watch":
            p4 = line.split(None, 3)
            if len(p4) == 4 and p4[1].isdigit() and p4[2] in SEARCHERS:
                with WATCH_LOCK:
                    ws = load_watches()
                    wid = max([x["id"] for x in ws], default=0) + 1
                    ws.append({"id": wid, "name": p4[3][:40], "query": p4[3], "source": p4[2], "every_hours": max(1, int(p4[1])), "last_run": time.time(), "created": datetime.now().isoformat(timespec="seconds")})
                    save_watches(ws)
                w(f"Watch #{wid} created. Runs while idle. Requires online mode.")
            else: w("Usage: /watch <hours> <web|arxiv|wikipedia|pubmed|crossref|openalex|semantic_scholar> <query>")
        elif cmd == "/watches":
            ws = load_watches()
            w("\n".join(f"#{w['id']} '{w['name']}' [{w['source']}] every {w['every_hours']}h: {w['query']}" for w in ws) or "No watches.")
        elif cmd == "/unwatch" and arg.isdigit():
            with WATCH_LOCK:
                ws = load_watches()
                new = [w for w in ws if w["id"] != int(arg)]
                if len(new) == len(ws): w("No such watch id.")
                else: save_watches(new); w("Removed.")
        elif cmd == "/speed" and arg.isdigit():
            new_rate = max(100, min(int(arg), 450))
            tts_queue.put(("rate", new_rate))
            w(f"TTS speech rate set to {new_rate} WPM.")
        elif cmd == "/budget":
            bp = arg.split()
            if len(bp) == 2 and bp[0] in ("net", "dl", "time") and bp[1].isdigit():
                if bp[0] == "net": ctl.net_budget = int(bp[1])
                elif bp[0] == "dl": ctl.dl_budget = int(bp[1])
                else: ctl.time_budget_min = int(bp[1]); ctl.time_warned = False
                if ctl.auto_paused: ctl.resume()
            w(f"Budgets per task: network {ctl.net_used}/{ctl.net_budget} requests, downloads {ctl.dl_used}/{ctl.dl_budget}, time limit {ctl.time_budget_min} min.")
        elif cmd == "/rate" and len(parts) >= 2 and parts[1] in ("1", "2", "3", "4", "5"):
            w("Rated." if memory.rate_last(int(parts[1]), arg[len(parts[1]):].strip()) else "No finished task to rate.")
        elif cmd == "/progress": w(progress_text())
        elif cmd == "/bench":
            if arg == "stop": ctl.bench.clear(); w("Benchmark queue cleared.")
            else:
                bpath = os.path.join(WORK_DIR, "benchmarks.txt")
                if not os.path.exists(bpath):
                    default_tasks = [
                        "Search arXiv for recent advances in deep reinforcement learning and summarize the top paper.",
                        "Write a Python script that generates a mock sales dataset and save it as sales.csv.",
                        "Analyze sales.csv using pandas and draw a bar chart of top products."
                    ]
                    with open(bpath, "w", encoding="utf-8") as bf: bf.write("\n".join(default_tasks))
                    w(f"Created default benchmarks file at {bpath}.")
                with open(bpath, "r", encoding="utf-8") as bf:
                    tasks = [x.strip() for x in bf if x.strip() and not x.strip().startswith("#")]
                if tasks:
                    ctl.bench = deque(tasks[1:]); ctl.in_retro = False; ctl.queue_msg("human", tasks[0])
                    if ctl.auto_paused: ctl.resume()
                    w(f"Benchmark started: {len(tasks)} tasks queued.")
                else: w("benchmarks.txt is empty.")
        elif cmd == "/force" and len(parts) >= 3 and parts[1].lower() in ("alice", "amber", "arthur"):
            who = parts[1].capitalize()
            ctl.master_directives[who] = arg[len(parts[1]):].strip()
            agent = agent_by_name(who)
            if agent: refresh_prompt(agent); w(f"Master directive silently injected into {who}'s system prompt.")
        elif cmd == "/model" and len(parts) == 3 and parts[1].lower() in ("alice", "amber", "arthur"):
            ok, msg = swap_model(agent_by_name(parts[1].capitalize()), parts[2].strip())
            w(msg, "system" if ok else "error")
        elif cmd == "/models": w(models_text())
        elif cmd == "/library":
            if arg == "reindex":
                done, total = LIB.reindex()
                w(f"Embedded {done} of {total} unindexed passages.")
            elif arg.lower().startswith("forget "):
                sid = arg.split(None, 1)[1].lstrip("sS")
                w(f"Removed S{sid} from the library (findings that cite it are kept)." if sid.isdigit() and lib_delete_doc(sid) else "No such source id.")
            else:
                docs = LIB.list_docs()
                w("\n".join(f"S{d['sid']} {d['title'][:70]} ({d['chars']} chars) {d['url'] or d['source']}" for d in docs) or "The library is empty.")
                w(lib_summary())
        elif cmd == "/context":
            ts_count = len(memory.tasks())
            mem_facts = len(memory.facts)
            w(f"Context Status:\n"
              f"  Round: {ctl.round}\n"
              f"  History Window: {HISTORY_KEEP} msgs max / char budget: {HISTORY_CHARS}\n"
              f"  Shared Facts in Memory: {mem_facts}\n"
              f"  Completed Tasks Recorded: {ts_count}\n"
              f"  Active Persona: {ctl.persona}\n"
              f"  Equipped Toolboxes: Arthur: {ctl.boxes.get('Arthur', [])} | Alice: {ctl.boxes.get('Alice', [])} | Amber: {ctl.boxes.get('Amber', [])}")
        elif cmd == "/findings": w(findings_text(arg))
        elif cmd == "/trash":
            tdir = os.path.join(WORK_DIR, ".trash")
            if arg == "clean":
                if os.path.exists(tdir):
                    shutil.rmtree(tdir)
                    os.makedirs(tdir, exist_ok=True)
                w("Trash folder cleared.")
            else:
                items = os.listdir(tdir) if os.path.exists(tdir) else []
                w(f"Trash ({len(items)} items):\n" + "\n".join(f"  - {it}" for it in items[:25]) + 
                  ("\nType '/trash clean' to purge permanently." if items else "  (empty)"))
        elif cmd == "/net": w(net_tail(25))
        elif cmd == "/persona" and arg in ("dev", "research"):
            apply_persona(arg)
            self.persona_var.set(arg)
            w(f"Persona switched to '{arg}'.")
        elif cmd == "/drill" and arg:
            ctl.in_retro = True; ctl.queue_msg("human", DRILL_TEMPLATE.format(topic=arg))
            if ctl.auto_paused: ctl.resume()
            w(f"Practice drill started on: {arg}", "human")
        elif cmd == "/autoretro" and arg in ("on", "off"):
            ctl.auto_retro = arg == "on"; w(f"Auto-retrospective: {arg}")
        elif cmd == "/skills":
            idx = skills_index()
            w("\n".join(f"{n} (by {m['author']}): {m['description']}" for n, m in idx.items()) or "No skills yet.")
        elif cmd == "/tools": w(tools_text())
        elif cmd == "/autorag" and arg in ("on", "off"):
            ctl.autorag = arg == "on"; w(f"Auto-RAG (automatic indexing of documents you put in the workspace): {arg}")
        elif cmd == "/export":
            p, n = export_transcript(); w(f"Transcript with {n} messages saved: {p}")
        elif cmd == "/restore" and arg: w(restore_backup(arg))
        elif cmd == "/rule" and len(parts) >= 3 and parts[1].isdigit() and parts[2].lower() in ("verified", "disputed", "needs_more_sources", "unverified"):
            if LIB.get_finding(int(parts[1])):
                LIB.set_status(int(parts[1]), parts[2].lower(), "(human ruling) " + (parts[3] if len(parts) > 3 else ""))
                w(f"Finding F{parts[1]} marked {parts[2].lower()} by you.")
            else: w("No such finding id.")
        elif cmd == "/directives":
            w("\n".join(f"{k}: {v or '(none)'}" for k, v in ctl.master_directives.items()))
        elif cmd == "/unforce" and arg.lower() in ("alice", "amber", "arthur"):
            who = arg.capitalize(); ctl.master_directives[who] = ""
            refresh_prompt(agent_by_name(who)); w(f"Master directive removed from {who}.")
        elif cmd == "/clear":
            self.text.config(state="normal")
            self.text.delete("1.0", "end")
            self.text.config(state="disabled")
            w("Transcript cleared.")
        else: w("Unknown command or missing argument. Type /help.")

    def run(self): self.root.mainloop()

# =====================================================================================
# 14. CHAT RUNNER & PROCESS ENTRY
# =====================================================================================
def run_chat():
    try:
        if os.getenv("SKIP_PREFLIGHT") != "1": preflight()
        groupchat = autogen.GroupChat(
            agents=[arthur, alice, amber, alpha],
            messages=[],
            max_round=HUGE,
            speaker_selection_method=router,
            allow_repeat_speaker=True
        )
        manager = autogen.GroupChatManager(
            groupchat=groupchat,
            llm_config=amber_cfg,
            is_termination_msg=lambda m: False
        )
        for ag in (arthur, alice, amber):
            refresh_prompt(ag)
            sync_agent_tools(ag)
        ctl.set_status("Waiting for your instruction", False)
        alpha.initiate_chat(
            manager,
            clear_history=True,
            message=f"{SYSTEM_TAG} Session started. The team is standing by silently."
        )
    except Exception:
        ctl.log("Session crashed:\n" + traceback.format_exc(), "error")
    finally:
        ctl.set_status("Session ended - close the window (or restart the script).", False)

def main():
    global watchdog
    watchdog = AutoRAGWatchdog(WORK_DIR)  # <-- Starts here
    app = App()
    threading.Thread(target=run_chat, daemon=True).start()
    threading.Thread(target=watch_scheduler, daemon=True).start()
    app.run()

if __name__ == "__main__":
    main()