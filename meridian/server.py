"""FastAPI backend and WebSocket event stream for the Meridian workstation."""

from __future__ import annotations

import asyncio
import base64
import mimetypes
import os
import re
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .config import ApprovalMode, MeridianConfig, ProviderMode, WorkMode
from .llm import LLMClient
from .orchestrator import Orchestrator
from .policy import PolicyEngine
from .projects import ProjectManager, ProjectMeta
from .storage import ProjectStore
from .tools import extract_document_text, sanitize_pdf_text


class CreateProjectBody(BaseModel):
    name: str
    mode: WorkMode = "engineering"
    workspace_dir: Optional[str] = None
    description: str = ""


class UpdateProjectBody(BaseModel):
    name: Optional[str] = None
    mode: Optional[WorkMode] = None
    description: Optional[str] = None


class SelectProjectBody(BaseModel):
    slug: str


class RunBody(BaseModel):
    objective: str
    mode: Optional[WorkMode] = None


class InjectBody(BaseModel):
    text: str


class RateRunBody(BaseModel):
    rating: int = Field(ge=1, le=5)
    note: str = ""


class BoardBody(BaseModel):
    content: str


class SettingsBody(BaseModel):
    approval_mode: Optional[ApprovalMode] = None
    offline_mode: Optional[bool] = None
    mode: Optional[WorkMode] = None
    step_mode: Optional[bool] = None
    provider: Optional[ProviderMode] = None
    ollama_url: Optional[str] = None
    api_base_url: Optional[str] = None
    api_key: Optional[str] = None
    max_rounds: Optional[int] = Field(default=None, ge=4, le=100)
    director_model: Optional[str] = None
    engineer_model: Optional[str] = None
    reviewer_model: Optional[str] = None
    embed_model: Optional[str] = None
    vision_model: Optional[str] = None
    persist: bool = True


class ApprovalBody(BaseModel):
    decision: str
    note: str = ""


class FindingRulingBody(BaseModel):
    verdict: str
    note: str = "Human ruling"


class LibraryAddBody(BaseModel):
    title: str = ""
    source: str = "manual_note"
    url: str = ""
    text: str


class LibrarySearchBody(BaseModel):
    query: str
    top_k: int = Field(default=8, ge=1, le=20)


class FactBody(BaseModel):
    text: str
    kind: str = "note"
    tags: str = ""


class LessonBody(BaseModel):
    role: str
    text: str


class ExportReportBody(BaseModel):
    title: str
    summary: str = ""
    format: str = "md"


class UploadFileBody(BaseModel):
    filename: str
    content_base64: str
    auto_index: bool = False


class RecoveryItemBody(BaseModel):
    name: str


def _is_within(base: Path, target: Path) -> bool:
    try:
        return os.path.commonpath([str(base.resolve()), str(target.resolve())]) == str(base.resolve())
    except ValueError:
        return False


class WorkstationRuntime:
    """Thread-safe container holding the active project, store, policy, and orchestrator."""

    def __init__(self, config: MeridianConfig):
        self.config = config
        self.config.ensure_dirs()
        self.lock = threading.RLock()
        self.pm = ProjectManager(config.home_dir)
        self.llm = LLMClient(config)
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.ws_clients: set[WebSocket] = set()
        self.worker_thread: Optional[threading.Thread] = None

        self.project: ProjectMeta = self.pm.get_active_project()
        self.store = self._open_store(self.project)
        self.policy = self._make_policy(self.project, self.store)
        self.orchestrator = self._make_orchestrator(self.project, self.store, self.policy)

    def _open_store(self, proj: ProjectMeta) -> ProjectStore:
        return ProjectStore(proj.db_path, embed_fn=self.llm.embed_texts)

    def _make_policy(self, proj: ProjectMeta, store: ProjectStore) -> PolicyEngine:
        return PolicyEngine(
            project=proj,
            store=store,
            approval_mode=self.config.approval_mode,
            offline_mode=self.config.offline_mode,
            budgets=self.config.budgets,
            on_event=self.broadcast,
        )

    def _make_orchestrator(self, proj: ProjectMeta, store: ProjectStore, policy: PolicyEngine) -> Orchestrator:
        return Orchestrator(
            config=self.config,
            project=proj,
            store=store,
            policy=policy,
            llm=self.llm,
            on_event=self.broadcast,
        )

    def broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        if not self.loop or not self.ws_clients:
            return
        msg = {"type": event_type, "data": payload}
        for ws in list(self.ws_clients):
            asyncio.run_coroutine_threadsafe(self._safe_send(ws, msg), self.loop)

    async def _safe_send(self, ws: WebSocket, msg: dict[str, Any]) -> None:
        try:
            await ws.send_json(msg)
        except Exception:
            self.ws_clients.discard(ws)

    def switch_project(self, slug: str) -> ProjectMeta:
        with self.lock:
            if self.orchestrator.is_running:
                raise RuntimeError("Stop the active run before switching projects.")
            proj = self.pm.set_active_slug(slug)
            self.store.close()
            self.project = proj
            self.store = self._open_store(proj)
            self.policy = self._make_policy(proj, self.store)
            self.orchestrator = self._make_orchestrator(proj, self.store, self.policy)
            return proj

    def state_snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "version": __version__,
                "project": self.project.model_dump(mode="json"),
                "projects": [p.model_dump(mode="json") for p in self.pm.list_projects()],
                "running": self.orchestrator.is_running,
                "paused": not self.orchestrator.pause_event.is_set(),
                "step_mode": self.orchestrator.step_mode,
                "status": self.orchestrator.status_text,
                "current_run_id": self.orchestrator.current_run_id,
                "current_role": self.orchestrator.current_role,
                "round": self.orchestrator.round_count,
                "max_rounds": self.config.budgets.max_rounds,
                "prompt_tokens": self.orchestrator.prompt_tokens,
                "completion_tokens": self.orchestrator.completion_tokens,
                "approval_mode": self.policy.approval_mode,
                "offline_mode": self.policy.offline_mode,
                "net_used": self.policy.net_used,
                "net_budget": self.config.budgets.max_network_requests,
                "provider": self.config.provider,
                "ollama_url": self.config.ollama_url,
                "api_base_url": self.config.api_base_url,
                "models": {
                    "director": self.config.director.model,
                    "engineer": self.config.engineer.model,
                    "reviewer": self.config.reviewer.model,
                    "embed": self.config.embed_model,
                    "vision": self.config.vision_model,
                },
                "pending_approvals": self.policy.list_pending(),
                "stats": self.store.stats(),
            }


def create_app(config: Optional[MeridianConfig] = None) -> FastAPI:
    cfg = config or MeridianConfig()
    rt = WorkstationRuntime(cfg)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        rt.loop = asyncio.get_running_loop()
        try:
            yield
        finally:
            rt.orchestrator.stop()
            rt.store.close()

    app = FastAPI(title="Meridian Workstation", version=__version__, lifespan=lifespan)
    app.state.runtime = rt

    static_dir = Path(__file__).resolve().parent / "static"
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/", response_class=HTMLResponse)
    async def index() -> HTMLResponse:
        return HTMLResponse((static_dir / "index.html").read_text(encoding="utf-8"))

    @app.get("/api/state")
    async def get_state() -> dict[str, Any]:
        return rt.state_snapshot()

    @app.get("/api/health")
    async def get_health() -> dict[str, Any]:
        return rt.llm.check_health()

    # ------------------------------------------------------------------
    # Projects
    # ------------------------------------------------------------------
    @app.post("/api/projects")
    async def create_project(body: CreateProjectBody) -> dict[str, Any]:
        if not body.name.strip():
            raise HTTPException(status_code=400, detail="Project name cannot be empty.")
        ws_path = Path(body.workspace_dir).expanduser() if body.workspace_dir else None
        if rt.orchestrator.is_running:
            raise HTTPException(status_code=409, detail="Stop the active run before creating/switching projects.")
        proj = rt.pm.create_project(
            name=body.name,
            mode=body.mode,
            workspace_dir=ws_path,
            description=body.description,
        )
        rt.switch_project(proj.slug)
        rt.broadcast("state_changed", rt.state_snapshot())
        return rt.state_snapshot()

    @app.patch("/api/projects/{slug}")
    async def update_project(slug: str, body: UpdateProjectBody) -> dict[str, Any]:
        try:
            updated = rt.pm.update_project(slug, name=body.name, mode=body.mode, description=body.description)
        except KeyError as e:
            raise HTTPException(status_code=404, detail=str(e))
        if rt.project.slug == slug:
            rt.project = updated
            rt.orchestrator.project = updated
        rt.broadcast("state_changed", rt.state_snapshot())
        return rt.state_snapshot()

    @app.delete("/api/projects/{slug}")
    async def delete_project(slug: str) -> dict[str, Any]:
        with rt.lock:
            if rt.orchestrator.is_running:
                raise HTTPException(status_code=409, detail="Stop the active run before deleting a project.")
            if slug == "default":
                raise HTTPException(status_code=400, detail="Cannot delete the default project.")
            switching = rt.project.slug == slug
            if switching:
                rt.switch_project("default")
            try:
                rt.pm.delete_project(slug, delete_workspace=False)
            except KeyError as e:
                raise HTTPException(status_code=404, detail=str(e))
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
            snap = rt.state_snapshot()
        rt.broadcast("state_changed", snap)
        return snap

    @app.post("/api/projects/select")
    async def select_project(body: SelectProjectBody) -> dict[str, Any]:
        try:
            rt.switch_project(body.slug)
        except KeyError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except RuntimeError as e:
            raise HTTPException(status_code=409, detail=str(e))
        snap = rt.state_snapshot()
        rt.broadcast("state_changed", snap)
        return snap

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------
    @app.post("/api/settings")
    async def update_settings(body: SettingsBody) -> dict[str, Any]:
        with rt.lock:
            if body.approval_mode is not None:
                rt.config.approval_mode = body.approval_mode
                rt.policy.approval_mode = body.approval_mode
                rt.policy.always_allow.clear()
            if body.offline_mode is not None:
                rt.config.offline_mode = body.offline_mode
                rt.policy.offline_mode = body.offline_mode
            if body.mode is not None:
                rt.project = rt.pm.update_project_mode(rt.project.slug, body.mode)
                rt.orchestrator.project = rt.project
            if body.step_mode is not None:
                rt.orchestrator.step_mode = body.step_mode
                rt.orchestrator.step_gate.set()
            if body.provider is not None:
                rt.config.provider = body.provider
            if body.ollama_url is not None and body.ollama_url.strip():
                rt.config.ollama_url = body.ollama_url.strip().rstrip("/")
            if body.api_base_url is not None:
                rt.config.api_base_url = body.api_base_url.strip().rstrip("/")
            if body.api_key is not None and body.api_key.strip():
                rt.config.api_key = body.api_key.strip()
            if body.max_rounds is not None:
                rt.config.budgets.max_rounds = body.max_rounds
                rt.policy.budgets.max_rounds = body.max_rounds
            if body.director_model and body.director_model.strip():
                rt.config.director.model = body.director_model.strip()
            if body.engineer_model and body.engineer_model.strip():
                rt.config.engineer.model = body.engineer_model.strip()
            if body.reviewer_model and body.reviewer_model.strip():
                rt.config.reviewer.model = body.reviewer_model.strip()
            if body.embed_model is not None and body.embed_model.strip():
                rt.config.embed_model = body.embed_model.strip()
            if body.vision_model is not None and body.vision_model.strip():
                rt.config.vision_model = body.vision_model.strip()
            if body.persist:
                rt.config.save_settings()
            snap = rt.state_snapshot()
        rt.broadcast("state_changed", snap)
        return snap

    # ------------------------------------------------------------------
    # Orchestrator Run Control & Replay
    # ------------------------------------------------------------------
    @app.post("/api/run/start")
    async def start_run(body: RunBody) -> dict[str, Any]:
        if not body.objective.strip():
            raise HTTPException(status_code=400, detail="Objective cannot be empty.")
        with rt.lock:
            if rt.orchestrator.is_running:
                rt.orchestrator.inject_message(body.objective)
                return {"status": "injected"}

            objective = body.objective.strip()
            work_mode = body.mode or rt.project.mode

            def _worker() -> None:
                rt.orchestrator.run(objective, mode=work_mode)

            rt.orchestrator.is_running = True
            rt.worker_thread = threading.Thread(target=_worker, daemon=True)
            rt.worker_thread.start()
            return {"status": "started"}

    @app.post("/api/run/inject")
    async def inject_run(body: InjectBody) -> dict[str, Any]:
        if not rt.orchestrator.is_running:
            raise HTTPException(status_code=400, detail="No active run.")
        rt.orchestrator.inject_message(body.text)
        return {"status": "ok"}

    @app.post("/api/run/pause")
    async def pause_run() -> dict[str, Any]:
        if rt.orchestrator.pause_event.is_set():
            rt.orchestrator.pause()
        else:
            rt.orchestrator.resume()
        return {"paused": not rt.orchestrator.pause_event.is_set()}

    @app.post("/api/run/step")
    async def step_run() -> dict[str, Any]:
        rt.orchestrator.step_next()
        return {"status": "stepped"}

    @app.post("/api/run/stop")
    async def stop_run() -> dict[str, Any]:
        rt.orchestrator.stop()
        return {"status": "stopping"}

    @app.get("/api/runs/{run_id}")
    async def get_run_detail(run_id: int) -> dict[str, Any]:
        run = rt.store.get_run(run_id)
        if not run:
            raise HTTPException(status_code=404, detail=f"Run #{run_id} not found.")
        return {"run": run, "events": rt.store.get_run_events(run_id)}

    @app.post("/api/runs/{run_id}/rate")
    async def rate_run(run_id: int, body: RateRunBody) -> dict[str, Any]:
        try:
            run = rt.store.rate_run(run_id, body.rating, body.note)
            return {"run": run}
        except ValueError as e:
            raise HTTPException(status_code=404, detail=str(e))

    @app.post("/api/approvals/{request_id}")
    async def resolve_approval(request_id: str, body: ApprovalBody) -> dict[str, Any]:
        ok = rt.policy.resolve_approval(request_id, body.decision, body.note)
        if not ok:
            raise HTTPException(status_code=404, detail="Pending approval not found.")
        return {"ok": True}

    # ------------------------------------------------------------------
    # Workspace Files & Board
    # ------------------------------------------------------------------
    @app.get("/api/files")
    async def list_workspace_files() -> dict[str, Any]:
        files = rt.orchestrator.tools.visible_files()
        out = []
        for rel in files[:500]:
            fp = rt.project.workspace_dir / rel
            out.append({"path": rel, "size": fp.stat().st_size if fp.is_file() else 0})
        return {"files": out}

    @app.get("/api/files/content")
    async def read_workspace_file(path: str) -> Any:
        ws = rt.project.workspace_dir.resolve()
        target = (ws / path).resolve()
        if not _is_within(ws, target) or not target.is_file():
            raise HTTPException(status_code=404, detail="File not found inside workspace.")
        ext = target.suffix.lower()
        if ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"):
            mime = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            return FileResponse(str(target), media_type=mime)
        try:
            text = target.read_text(encoding="utf-8")
            return {"path": path, "kind": "text", "content": text[:150_000], "truncated": len(text) > 150_000}
        except UnicodeDecodeError:
            return {"path": path, "kind": "binary", "content": f"Binary file ({target.stat().st_size} bytes)."}

    @app.get("/api/files/download")
    async def download_workspace_file(path: str) -> FileResponse:
        ws = rt.project.workspace_dir.resolve()
        target = (ws / path).resolve()
        if not _is_within(ws, target) or not target.is_file():
            raise HTTPException(status_code=404, detail="File not found inside workspace.")
        return FileResponse(str(target), filename=target.name)

    @app.post("/api/files/upload")
    async def upload_workspace_file(body: UploadFileBody) -> dict[str, Any]:
        raw_name = Path((body.filename or "").strip()).name
        safe_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", raw_name).strip(". ")
        if not safe_name:
            raise HTTPException(status_code=400, detail="Invalid filename.")
        try:
            payload = base64.b64decode(body.content_base64, validate=True)
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid base64 payload.")
        if len(payload) > 25 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Uploaded file exceeds 25 MB limit.")

        ws = rt.project.workspace_dir.resolve()
        target = (ws / safe_name).resolve()
        if not _is_within(ws, target):
            raise HTTPException(status_code=400, detail="Target path outside workspace.")
        if target.is_file():
            rt.policy.backup_file(target)
        target.write_bytes(payload)
        rt.store.log_audit("Human", "upload", safe_name, "ok", f"{len(payload)} bytes")

        indexed_sid: Optional[int] = None
        if body.auto_index:
            txt, _ = extract_document_text(target)
            if txt:
                sid, _, _, _ = rt.store.add_doc(safe_name, safe_name, f"file://{safe_name}", txt[:2_000_000])
                indexed_sid = sid

        rt.broadcast("workspace_changed", {"path": safe_name})
        return {"path": safe_name, "size": len(payload), "indexed_sid": indexed_sid}

    @app.get("/api/recovery")
    async def list_recovery() -> dict[str, Any]:
        return {
            "backups": rt.policy.list_backups(),
            "trash": rt.policy.list_trash(),
        }

    @app.post("/api/recovery/restore-backup")
    async def restore_backup(body: RecoveryItemBody) -> dict[str, Any]:
        try:
            rel = rt.policy.restore_backup(body.name)
        except FileNotFoundError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except PermissionError as e:
            raise HTTPException(status_code=403, detail=str(e))
        rt.broadcast("workspace_changed", {"path": rel})
        return {"restored": rel}

    @app.post("/api/recovery/restore-trash")
    async def restore_trash(body: RecoveryItemBody) -> dict[str, Any]:
        try:
            rel = rt.policy.restore_trash(body.name)
        except FileNotFoundError as e:
            raise HTTPException(status_code=404, detail=str(e))
        except PermissionError as e:
            raise HTTPException(status_code=403, detail=str(e))
        rt.broadcast("workspace_changed", {"path": rel})
        return {"restored": rel}

    @app.put("/api/board")
    async def update_board_direct(body: BoardBody) -> dict[str, Any]:
        board = rt.project.board_path
        if board.is_file():
            rt.policy.backup_file(board)
        board.parent.mkdir(parents=True, exist_ok=True)
        board.write_text(body.content, encoding="utf-8")
        rt.store.log_audit("Human", "write", "board.md", "ok", "UI board update")
        rt.broadcast("board_updated", {"content": body.content})
        rt.broadcast("workspace_changed", {"path": "board.md"})
        return {"ok": True, "content": body.content}

    # ------------------------------------------------------------------
    # Library, Evidence, Memory, Lessons & Reports
    # ------------------------------------------------------------------
    @app.post("/api/library/index")
    async def index_workspace() -> dict[str, Any]:
        exts = {".txt", ".md", ".pdf", ".docx", ".pptx", ".xlsx", ".csv", ".html", ".htm", ".json"}
        indexed = 0
        for rel in rt.orchestrator.tools.visible_files():
            fp = rt.project.workspace_dir / rel
            if fp.suffix.lower() not in exts or fp.stat().st_size > 25 * 1024 * 1024:
                continue
            txt, _ = extract_document_text(fp)
            if txt:
                _, _, _, existed = rt.store.add_doc(fp.name, rel, f"file://{rel}", txt[:2_000_000])
                if not existed:
                    indexed += 1
        snap = rt.state_snapshot()
        rt.broadcast("state_changed", snap)
        return {"indexed": indexed, "stats": snap["stats"]}

    @app.post("/api/library/add")
    async def add_library_source(body: LibraryAddBody) -> dict[str, Any]:
        text = body.text.strip()
        if not text:
            raise HTTPException(status_code=400, detail="Source text cannot be empty.")
        title = body.title.strip() or text.splitlines()[0][:80]
        sid, n_chunks, has_vec, existed = rt.store.add_doc(
            title, body.source.strip() or "manual_note", body.url.strip(), text[:2_000_000]
        )
        return {"sid": sid, "chunks": n_chunks, "has_vec": has_vec, "existed": existed}

    @app.post("/api/library/search")
    async def search_library(body: LibrarySearchBody) -> dict[str, Any]:
        results, mode = rt.store.search_chunks(body.query, body.top_k)
        return {"mode": mode, "results": results}

    @app.get("/api/library/{sid}")
    async def get_library_source(sid: int) -> dict[str, Any]:
        doc = rt.store.get_doc(sid, include_text=True)
        if not doc:
            raise HTTPException(status_code=404, detail=f"Source S{sid} not found.")
        return {"doc": doc}

    @app.delete("/api/library/{sid}")
    async def delete_library_source(sid: int) -> dict[str, Any]:
        ok = rt.store.delete_doc(sid)
        if not ok:
            raise HTTPException(status_code=404, detail=f"Source S{sid} not found.")
        return {"ok": True}

    @app.get("/api/evidence")
    async def get_evidence() -> dict[str, Any]:
        return {
            "docs": rt.store.list_docs(),
            "findings": rt.store.list_findings(),
            "facts": rt.store.search_facts(limit=40),
            "lessons": rt.store.list_lessons(limit=40),
        }

    @app.post("/api/findings/{fid}/rule")
    async def rule_finding(fid: int, body: FindingRulingBody) -> dict[str, Any]:
        try:
            f = rt.store.verify_finding(fid, body.verdict, f"(human) {body.note}", require_multi_domain=False)
            return {"finding": f}
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/api/facts")
    async def create_fact(body: FactBody) -> dict[str, Any]:
        if not body.text.strip():
            raise HTTPException(status_code=400, detail="Fact text cannot be empty.")
        fid = rt.store.add_fact("Human", body.text, kind=body.kind, tags=body.tags)
        return {"id": fid}

    @app.delete("/api/facts/{fact_id}")
    async def remove_fact(fact_id: int) -> dict[str, Any]:
        if not rt.store.delete_fact(fact_id):
            raise HTTPException(status_code=404, detail=f"Memory #{fact_id} not found.")
        return {"ok": True}

    @app.post("/api/lessons")
    async def create_lesson(body: LessonBody) -> dict[str, Any]:
        role = body.role.strip().capitalize()
        if role not in ("Director", "Engineer", "Reviewer"):
            raise HTTPException(status_code=400, detail="Role must be Director, Engineer, or Reviewer.")
        if not body.text.strip():
            raise HTTPException(status_code=400, detail="Lesson text cannot be empty.")
        lid = rt.store.add_lesson(role, body.text, "Human")
        return {"id": lid, "duplicate": lid is None}

    @app.delete("/api/lessons/{lesson_id}")
    async def remove_lesson(lesson_id: int) -> dict[str, Any]:
        if not rt.store.delete_lesson(lesson_id):
            raise HTTPException(status_code=404, detail=f"Lesson #{lesson_id} not found.")
        return {"ok": True}

    @app.post("/api/reports/export")
    async def export_report_direct(body: ExportReportBody) -> dict[str, Any]:
        fmt = body.format.strip().lower()
        if fmt not in ("md", "docx", "pdf"):
            raise HTTPException(status_code=400, detail="Format must be md, docx, or pdf.")
        title = body.title.strip() or f"{rt.project.name} Research Report"
        findings = rt.store.list_findings()
        cite_nums: dict[str, int] = {}
        sources_list: list[str] = []

        def cite(ref: str) -> str:
            if ref not in cite_nums:
                cite_nums[ref] = len(cite_nums) + 1
                if re.fullmatch(r"S\d+", ref):
                    d = rt.store.get_doc(int(ref[1:])) or {}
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

        generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        verified_n = sum(1 for f in findings if f["status"] == "verified")
        md = "\n".join(
            [
                f"# {title}",
                "",
                f"_Project: {rt.project.name} · Generated: {generated_at} · Findings: {len(findings)} ({verified_n} verified)_",
                "",
                "## Executive Summary",
                body.summary.strip() or "Compiled directly from the Meridian Evidence Ledger.",
                "",
                "## Evidence Ledger",
                *(sections or ["No findings recorded."]),
                "## References",
                *(sources_list or ["(none)"]),
            ]
        )
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:48] or "report"
        rt.project.reports_dir.mkdir(parents=True, exist_ok=True)
        v = 1
        while any((rt.project.reports_dir / f"{slug}_v{v}.{ext}").exists() for ext in ("md", "docx", "pdf")):
            v += 1
        base = rt.project.reports_dir / f"{slug}_v{v}"
        rel = base.relative_to(rt.project.workspace_dir).as_posix()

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
            out_path = base.with_suffix(".docx")
            doc.save(str(out_path))
        elif fmt == "pdf":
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
            out_path = base.with_suffix(".pdf")
            pdf.output(str(out_path))
        else:
            out_path = base.with_suffix(".md")
            out_path.write_text(md, encoding="utf-8")

        rel_out = out_path.relative_to(rt.project.workspace_dir).as_posix()
        rt.store.log_audit("Human", "export", rel_out, "ok", fmt)
        rt.broadcast("workspace_changed", {"path": rel_out})
        return {"path": rel_out, "format": fmt}

    @app.get("/api/audit")
    async def get_audit() -> dict[str, Any]:
        return {
            "runs": rt.store.list_runs(30),
            "audit": rt.store.list_audit(80),
        }

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket) -> None:
        await ws.accept()
        rt.ws_clients.add(ws)
        await ws.send_json({"type": "state_changed", "data": rt.state_snapshot()})
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            rt.ws_clients.discard(ws)
        except Exception:
            rt.ws_clients.discard(ws)

    return app
