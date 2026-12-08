"""Typer + Rich CLI for Meridian Workstation."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer
import uvicorn
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table

from . import __version__
from .config import ApprovalMode, MeridianConfig, WorkMode
from .llm import LLMClient
from .orchestrator import Orchestrator
from .policy import PendingApproval, PolicyEngine
from .projects import ProjectManager
from .server import create_app
from .storage import ProjectStore

app = typer.Typer(name="meridian", help="Meridian local-first multi-agent workstation.", add_completion=False)
console = Console()


def _version_callback(value: bool) -> None:
    if value:
        console.print(f"Meridian Workstation v{__version__}")
        raise typer.Exit()


@app.callback()
def _root_options(
    version: bool = typer.Option(
        False,
        "--version",
        "-V",
        callback=_version_callback,
        is_eager=True,
        help="Show version and exit.",
    ),
) -> None:
    """Meridian local-first multi-agent workstation CLI."""


def _cli_prompt(req: PendingApproval) -> tuple[str, str]:
    console.print()
    console.print(
        Panel(
            f"[bold]{req.title}[/bold]\n{req.detail}" + (f"\n\n{req.diff}" if req.diff else ""),
            title=f"Gate: {req.actor} ({req.category})",
            border_style="yellow",
        )
    )
    if req.kind == "question":
        ans = Prompt.ask("Answer")
        return ("allow", ans) if ans.strip() else ("deny", "")
    choice = Prompt.ask("Decision", choices=["allow", "always", "deny"], default="allow")
    note = ""
    if choice == "deny":
        note = Prompt.ask("Reason (optional)", default="")
    return choice, note


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", help="Bind host (keep 127.0.0.1 for local-only)"),
    port: int = typer.Option(8420, help="Port to bind"),
    no_browser: bool = typer.Option(False, help="Do not auto-open browser"),
) -> None:
    """Launch the Meridian web workstation."""
    cfg = MeridianConfig()
    cfg.apply_saved_settings()
    cfg.host = host
    cfg.port = port
    cfg.ensure_dirs()
    url = f"http://{host}:{port}"
    console.print(f"[bold cyan]Meridian Workstation v{__version__}[/bold cyan] starting at [link={url}]{url}[/link]")
    if not no_browser:
        import threading
        import webbrowser

        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run(create_app(cfg), host=host, port=port, log_level="warning")


@app.command()
def check() -> None:
    """Verify LLM endpoint connectivity and configured models."""
    cfg = MeridianConfig()
    cfg.apply_saved_settings()
    llm = LLMClient(cfg)
    health = llm.check_health()
    table = Table(title=f"Meridian Environment Check ({health['provider']})")
    table.add_column("Component", style="bold")
    table.add_column("Model / Target")
    table.add_column("Status")

    table.add_row(
        "LLM Endpoint",
        health["endpoint"],
        "[green]OK[/green]" if health["reachable"] else "[red]UNREACHABLE[/red]",
    )
    for role, info in health["roles"].items():
        table.add_row(
            f"Role: {role.title()}",
            info["model"],
            "[green]Available[/green]" if info["installed"] else "[red]Missing[/red]",
        )
    table.add_row(
        "Embeddings",
        health["embed_model"]["model"],
        "[green]Available[/green]" if health["embed_model"]["installed"] else "[yellow]Missing[/yellow]",
    )
    table.add_row(
        "Vision",
        health["vision_model"]["model"],
        "[green]Available[/green]" if health["vision_model"]["installed"] else "[yellow]Missing[/yellow]",
    )
    console.print(table)


@app.command()
def projects() -> None:
    """List isolated Meridian projects."""
    cfg = MeridianConfig()
    pm = ProjectManager(cfg.home_dir)
    active = pm.get_active_project().slug
    table = Table(title="Meridian Projects")
    table.add_column("Active")
    table.add_column("Slug", style="bold")
    table.add_column("Mode")
    table.add_column("Workspace")
    for p in pm.list_projects():
        table.add_row("*" if p.slug == active else "", p.slug, p.mode, str(p.workspace_dir))
    console.print(table)


@app.command()
def link(
    name: str = typer.Argument(..., help="Display name for the project"),
    workspace_dir: Path = typer.Argument(..., help="Existing directory to attach as workspace"),
    mode: WorkMode = typer.Option("engineering", help="engineering or research"),
) -> None:
    """Attach an existing local directory as an isolated Meridian project."""
    cfg = MeridianConfig()
    pm = ProjectManager(cfg.home_dir)
    proj = pm.create_project(name=name, mode=mode, workspace_dir=workspace_dir)
    console.print(f"[green]Linked project[/green] '{proj.name}' ({proj.slug}) -> {proj.workspace_dir}")


@app.command("delete-project")
def delete_project(
    slug: str = typer.Argument(..., help="Project slug to remove (cannot be 'default')"),
) -> None:
    """Remove a Meridian project configuration and database (preserves external workspaces)."""
    cfg = MeridianConfig()
    pm = ProjectManager(cfg.home_dir)
    try:
        pm.delete_project(slug, delete_workspace=False)
    except Exception as e:
        console.print(f"[red]Error:[/red] {e}")
        raise typer.Exit(code=1)
    console.print(f"[green]Deleted project[/green] '{slug}'.")


@app.command()
def runs(
    project: Optional[str] = typer.Option(None, help="Project slug (defaults to active)"),
    limit: int = typer.Option(15, help="Maximum recent runs to display"),
) -> None:
    """Show recent orchestration runs for a project."""
    cfg = MeridianConfig()
    pm = ProjectManager(cfg.home_dir)
    proj = pm.get_project(project) if project else pm.get_active_project()
    store = ProjectStore(proj.db_path)
    try:
        items = store.list_runs(limit)
    finally:
        store.close()
    table = Table(title=f"Recent Runs — {proj.name} ({proj.slug})")
    table.add_column("ID", style="bold")
    table.add_column("Status")
    table.add_column("Mode")
    table.add_column("Rounds")
    table.add_column("Duration")
    table.add_column("Objective")
    for r in items:
        table.add_row(
            f"#{r['id']}",
            r["status"],
            r["mode"],
            str(r["rounds"]),
            f"{r['duration_sec']}s",
            r["objective"][:60],
        )
    console.print(table)


@app.command()
def run(
    objective: str = typer.Argument(..., help="Objective for the team"),
    project: Optional[str] = typer.Option(None, help="Project slug (defaults to active)"),
    mode: Optional[WorkMode] = typer.Option(None, help="Override project mode (engineering|research)"),
    approval: ApprovalMode = typer.Option("guarded", help="strict|guarded|autonomous"),
    online: bool = typer.Option(False, help="Allow gated outbound network access"),
) -> None:
    """Execute a headless multi-agent run directly in the terminal."""
    cfg = MeridianConfig(approval_mode=approval, offline_mode=not online)
    cfg.apply_saved_settings()
    cfg.approval_mode = approval
    cfg.offline_mode = not online
    pm = ProjectManager(cfg.home_dir)
    proj = pm.set_active_slug(project) if project else pm.get_active_project()
    llm = LLMClient(cfg)
    store = ProjectStore(proj.db_path, embed_fn=llm.embed_texts)

    def on_event(ev: str, data: dict) -> None:
        role = data.get("role", "")
        if ev == "turn_start":
            console.print(f"\n[bold cyan]── {role} (round {data.get('round')}) ──[/bold cyan]")
        elif ev == "token":
            console.print(data.get("text", ""), end="", markup=False)
        elif ev == "tool_call":
            console.print(f"\n[dim]→ {data.get('tool')}({data.get('args')})[/dim]")
        elif ev == "tool_result":
            console.print(f"[dim]← {str(data.get('result', ''))[:300]}[/dim]")
        elif ev == "error":
            console.print(f"\n[red]Error: {data.get('message')}[/red]")
        elif ev == "run_finished":
            console.print(
                f"\n[bold green]Finished ({data.get('status')})[/bold green] "
                f"in {data.get('duration_sec')}s: {data.get('summary')}"
            )

    policy = PolicyEngine(
        project=proj,
        store=store,
        approval_mode=approval,
        offline_mode=not online,
        budgets=cfg.budgets,
        on_event=on_event,
        cli_prompt_fn=_cli_prompt,
    )
    orch = Orchestrator(cfg, proj, store, policy, llm, on_event=on_event)
    try:
        orch.run(objective, mode=mode or proj.mode)
    finally:
        store.close()


def main() -> None:
    app()


if __name__ == "__main__":
    main()
