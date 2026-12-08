"""Typed configuration, environment loading, and persistent user settings for Meridian."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Literal

from dotenv import load_dotenv
from pydantic import BaseModel, Field

ApprovalMode = Literal["strict", "guarded", "autonomous"]
WorkMode = Literal["engineering", "research"]
ProviderMode = Literal["ollama", "openai_compat"]


def _load_env_files() -> None:
    """Load .env from MERIDIAN_ENV, cwd, or project root if present."""
    candidates = [
        os.getenv("MERIDIAN_ENV"),
        Path.cwd() / ".env",
        Path(__file__).resolve().parents[1] / ".env",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            load_dotenv(candidate, override=False)
            break


_load_env_files()


def _env_bool(name: str, default: bool) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int, lo: int, hi: int) -> int:
    val = os.getenv(name)
    if val is None:
        return default
    try:
        return max(lo, min(hi, int(val.strip())))
    except ValueError:
        return default


def _default_home() -> Path:
    env_home = os.getenv("MERIDIAN_HOME")
    if env_home:
        return Path(env_home).expanduser().resolve()
    return (Path(__file__).resolve().parents[1] / "data").resolve()


class RoleConfig(BaseModel):
    model: str
    temperature: float = 0.2
    max_tokens: int = 4096
    disable_thinking: bool = False


class Budgets(BaseModel):
    max_rounds: int = Field(default_factory=lambda: _env_int("MERIDIAN_MAX_ROUNDS", 24, 4, 100), ge=4, le=100)
    max_consecutive_failures: int = Field(default=4, ge=2, le=20)
    max_network_requests: int = Field(default=40, ge=1, le=500)
    max_downloads: int = Field(default=10, ge=1, le=100)
    max_download_mb: int = Field(default=256, ge=1, le=2048)
    command_timeout_sec: int = Field(
        default_factory=lambda: _env_int("MERIDIAN_COMMAND_TIMEOUT", 120, 5, 3600), ge=5, le=3600
    )


def _default_provider() -> ProviderMode:
    raw = (os.getenv("MERIDIAN_PROVIDER") or "ollama").strip().lower()
    return "openai_compat" if raw in ("openai", "openai_compat", "groq", "openrouter", "vllm") else "ollama"


def _default_approval() -> ApprovalMode:
    raw = (os.getenv("MERIDIAN_APPROVAL_MODE") or "guarded").strip().lower()
    if raw in ("strict", "guarded", "autonomous"):
        return raw  # type: ignore[return-value]
    return "guarded"


class MeridianConfig(BaseModel):
    home_dir: Path = Field(default_factory=_default_home)
    ollama_url: str = Field(
        default_factory=lambda: os.getenv("OLLAMA_URL", "http://localhost:11434").rstrip("/")
    )
    provider: ProviderMode = Field(default_factory=_default_provider)
    api_key: str = Field(default_factory=lambda: os.getenv("OPENAI_API_KEY", "ollama"))
    api_base_url: str = Field(
        default_factory=lambda: os.getenv("OPENAI_BASE_URL", "")
    )
    context_chars: int = Field(default=28000, ge=4000, le=200000)
    history_keep: int = Field(default=28, ge=6, le=120)

    director: RoleConfig = Field(
        default_factory=lambda: RoleConfig(
            model=os.getenv("MERIDIAN_DIRECTOR_MODEL", os.getenv("ARTHUR_MODEL", "qwen3.5:9b")),
            temperature=0.3,
        )
    )
    engineer: RoleConfig = Field(
        default_factory=lambda: RoleConfig(
            model=os.getenv("MERIDIAN_ENGINEER_MODEL", os.getenv("ALICE_MODEL", "qwen2.5-coder:7b")),
            temperature=0.15,
        )
    )
    reviewer: RoleConfig = Field(
        default_factory=lambda: RoleConfig(
            model=os.getenv("MERIDIAN_REVIEWER_MODEL", os.getenv("AMBER_MODEL", "qwen3.5:9b")),
            temperature=0.2,
        )
    )
    embed_model: str = Field(
        default_factory=lambda: os.getenv("MERIDIAN_EMBED_MODEL", os.getenv("EMBED_MODEL", "nomic-embed-text"))
    )
    vision_model: str = Field(
        default_factory=lambda: os.getenv("MERIDIAN_VISION_MODEL", os.getenv("VISION_MODEL", "qwen2.5vl:7b"))
    )

    approval_mode: ApprovalMode = Field(default_factory=_default_approval)
    offline_mode: bool = Field(default_factory=lambda: _env_bool("MERIDIAN_OFFLINE_MODE", True))
    budgets: Budgets = Field(default_factory=Budgets)
    host: str = Field(default_factory=lambda: os.getenv("MERIDIAN_HOST", "127.0.0.1"))
    port: int = Field(default_factory=lambda: _env_int("MERIDIAN_PORT", 8420, 1, 65535))

    def chat_base_url(self) -> str:
        if self.provider == "openai_compat" and self.api_base_url:
            return self.api_base_url.rstrip("/")
        return f"{self.ollama_url}/v1"

    def settings_path(self) -> Path:
        return self.home_dir / "settings.json"

    def ensure_dirs(self) -> None:
        self.home_dir.mkdir(parents=True, exist_ok=True)
        (self.home_dir / "projects").mkdir(parents=True, exist_ok=True)

    def save_settings(self) -> None:
        """Persist non-secret user preferences to home_dir/settings.json."""
        self.ensure_dirs()
        payload: dict[str, Any] = {
            "provider": self.provider,
            "ollama_url": self.ollama_url,
            "api_base_url": self.api_base_url,
            "approval_mode": self.approval_mode,
            "offline_mode": self.offline_mode,
            "max_rounds": self.budgets.max_rounds,
            "director_model": self.director.model,
            "engineer_model": self.engineer.model,
            "reviewer_model": self.reviewer.model,
            "embed_model": self.embed_model,
            "vision_model": self.vision_model,
        }
        self.settings_path().write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def apply_saved_settings(self) -> None:
        """Overlay persisted settings.json preferences if present."""
        sp = self.settings_path()
        if not sp.is_file():
            return
        try:
            raw = json.loads(sp.read_text(encoding="utf-8"))
        except Exception:
            return
        if raw.get("provider") in ("ollama", "openai_compat"):
            self.provider = raw["provider"]
        if raw.get("ollama_url"):
            self.ollama_url = str(raw["ollama_url"]).rstrip("/")
        if "api_base_url" in raw:
            self.api_base_url = str(raw["api_base_url"] or "").rstrip("/")
        if raw.get("approval_mode") in ("strict", "guarded", "autonomous"):
            self.approval_mode = raw["approval_mode"]
        if isinstance(raw.get("offline_mode"), bool):
            self.offline_mode = raw["offline_mode"]
        if isinstance(raw.get("max_rounds"), int) and 4 <= raw["max_rounds"] <= 100:
            self.budgets.max_rounds = raw["max_rounds"]
        if raw.get("director_model"):
            self.director.model = str(raw["director_model"])
        if raw.get("engineer_model"):
            self.engineer.model = str(raw["engineer_model"])
        if raw.get("reviewer_model"):
            self.reviewer.model = str(raw["reviewer_model"])
        if raw.get("embed_model"):
            self.embed_model = str(raw["embed_model"])
        if raw.get("vision_model"):
            self.vision_model = str(raw["vision_model"])
