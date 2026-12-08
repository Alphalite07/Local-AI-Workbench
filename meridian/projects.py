"""Project-scoped workspace and database isolation."""

from __future__ import annotations

import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from pydantic import BaseModel

from .config import WorkMode


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")
    return slug[:48] or "project"


class ProjectMeta(BaseModel):
    slug: str
    name: str
    mode: WorkMode = "engineering"
    workspace_dir: Path
    data_dir: Path
    description: str = ""
    created_at: str

    @property
    def db_path(self) -> Path:
        return self.data_dir / "meridian.db"

    @property
    def internal_dir(self) -> Path:
        return self.workspace_dir / ".meridian"

    @property
    def backups_dir(self) -> Path:
        return self.internal_dir / "backups"

    @property
    def trash_dir(self) -> Path:
        return self.internal_dir / "trash"

    @property
    def reports_dir(self) -> Path:
        return self.workspace_dir / "reports"

    @property
    def board_path(self) -> Path:
        return self.workspace_dir / "board.md"


class ProjectManager:
    """Manages isolated project workspaces, metadata, and databases."""

    def __init__(self, home_dir: Path):
        self.home_dir = home_dir.resolve()
        self.projects_dir = self.home_dir / "projects"
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        self.state_file = self.home_dir / "active_project.txt"
        self._ensure_default()

    def _meta_file(self, slug: str) -> Path:
        return self.projects_dir / slug / "project.json"

    def _ensure_default(self) -> None:
        if not list(self.projects_dir.iterdir()):
            self.create_project(
                name="Default Workspace",
                slug="default",
                mode="engineering",
                description="Primary local engineering and research workspace.",
            )

    def _init_project_dirs(self, meta: ProjectMeta) -> None:
        meta.data_dir.mkdir(parents=True, exist_ok=True)
        meta.workspace_dir.mkdir(parents=True, exist_ok=True)
        meta.internal_dir.mkdir(parents=True, exist_ok=True)
        meta.backups_dir.mkdir(parents=True, exist_ok=True)
        meta.trash_dir.mkdir(parents=True, exist_ok=True)
        meta.reports_dir.mkdir(parents=True, exist_ok=True)

    def list_projects(self) -> list[ProjectMeta]:
        items: list[ProjectMeta] = []
        for entry in sorted(self.projects_dir.iterdir()):
            mf = entry / "project.json"
            if mf.is_file():
                try:
                    raw = json.loads(mf.read_text(encoding="utf-8"))
                    items.append(ProjectMeta.model_validate(raw))
                except Exception:
                    continue
        return items

    def get_project(self, slug: str) -> ProjectMeta:
        mf = self._meta_file(slug)
        if not mf.is_file():
            raise KeyError(f"Unknown project: {slug}")
        raw = json.loads(mf.read_text(encoding="utf-8"))
        meta = ProjectMeta.model_validate(raw)
        self._init_project_dirs(meta)
        return meta

    def create_project(
        self,
        name: str,
        mode: WorkMode = "engineering",
        workspace_dir: Optional[Path] = None,
        description: str = "",
        slug: Optional[str] = None,
    ) -> ProjectMeta:
        base_slug = _slugify(slug or name)
        candidate = base_slug
        idx = 2
        while self._meta_file(candidate).exists():
            candidate = f"{base_slug}-{idx}"
            idx += 1

        data_dir = (self.projects_dir / candidate).resolve()
        ws_dir = (
            workspace_dir.expanduser().resolve()
            if workspace_dir
            else (data_dir / "workspace").resolve()
        )
        meta = ProjectMeta(
            slug=candidate,
            name=name.strip() or candidate,
            mode=mode,
            workspace_dir=ws_dir,
            data_dir=data_dir,
            description=description.strip(),
            created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
        self._init_project_dirs(meta)
        self._meta_file(candidate).write_text(
            meta.model_dump_json(indent=2), encoding="utf-8"
        )
        self.set_active_slug(candidate)
        return meta

    def update_project_mode(self, slug: str, mode: WorkMode) -> ProjectMeta:
        return self.update_project(slug, mode=mode)

    def update_project(
        self,
        slug: str,
        name: Optional[str] = None,
        mode: Optional[WorkMode] = None,
        description: Optional[str] = None,
    ) -> ProjectMeta:
        meta = self.get_project(slug)
        if name is not None and name.strip():
            meta.name = name.strip()
        if mode is not None:
            meta.mode = mode
        if description is not None:
            meta.description = description.strip()
        self._meta_file(slug).write_text(meta.model_dump_json(indent=2), encoding="utf-8")
        return meta

    def get_active_project(self) -> ProjectMeta:
        if self.state_file.is_file():
            slug = self.state_file.read_text(encoding="utf-8").strip()
            if slug and self._meta_file(slug).is_file():
                return self.get_project(slug)
        projects = self.list_projects()
        if not projects:
            self._ensure_default()
            projects = self.list_projects()
        self.set_active_slug(projects[0].slug)
        return projects[0]

    def set_active_slug(self, slug: str) -> ProjectMeta:
        meta = self.get_project(slug)
        self.state_file.write_text(meta.slug, encoding="utf-8")
        return meta

    def delete_project(self, slug: str, delete_workspace: bool = False) -> None:
        if slug == "default":
            raise ValueError("Cannot delete the default project.")
        meta = self.get_project(slug)
        if delete_workspace and meta.workspace_dir.exists():
            shutil.rmtree(meta.workspace_dir, ignore_errors=True)
        shutil.rmtree(meta.data_dir, ignore_errors=True)
        if self.state_file.is_file() and self.state_file.read_text(encoding="utf-8").strip() == slug:
            self.set_active_slug("default")
