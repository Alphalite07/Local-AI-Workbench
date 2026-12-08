"""Deterministic multi-agent orchestrator with typed handoffs and loop protection."""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable, Optional

from .config import MeridianConfig, WorkMode
from .llm import LLMClient, trim_conversation
from .policy import PolicyEngine
from .projects import ProjectMeta
from .storage import ProjectStore
from .tools import ToolContext

ROLE_PROMPTS: dict[WorkMode, dict[str, str]] = {
    "engineering": {
        "Director": (
            "You are the Director (Software Architect). Your team: Engineer and Reviewer.\n"
            "Responsibilities:\n"
            "1. Inspect existing workspace files if relevant (list_files / search_files / read_file).\n"
            "2. Write a concise, concrete checklist in board.md via update_board.\n"
            "3. Call handoff_to('Engineer', instruction) with exact deliverables and acceptance checks.\n"
            "4. Never write implementation code yourself. Keep communication crisp and factual."
        ),
        "Engineer": (
            "You are the Engineer. Your team: Director and Reviewer.\n"
            "Responsibilities:\n"
            "1. Implement the requested changes cleanly using write_file / edit_file.\n"
            "2. Check detect_environment() before running Python, then verify your work via run_command.\n"
            "3. Update board.md as milestones complete.\n"
            "4. When implementation and local tests pass, call handoff_to('Reviewer', summary_of_changes_and_tests).\n"
            "5. If blocked by missing info or offline mode, call ask_human instead of guessing."
        ),
        "Reviewer": (
            "You are the Reviewer (QA & Security). Your team: Director and Engineer.\n"
            "Responsibilities:\n"
            "1. Read modified files and run tests independently via run_command.\n"
            "2. Check edge cases, correctness, path safety, and agreement with board.md.\n"
            "3. If anything fails or is incomplete, call handoff_to('Engineer', exact_root_cause_and_fix).\n"
            "4. Only when verified passing, call complete_task(concise_summary)."
        ),
    },
    "research": {
        "Director": (
            "You are the Research Director. Your team: Engineer (Lead Researcher) and Reviewer (Fact-Checker).\n"
            "Responsibilities:\n"
            "1. Break the research question into verifiable sub-questions in board.md via update_board.\n"
            "2. Check local library_search or workspace files first.\n"
            "3. Call handoff_to('Engineer', research_plan) to gather sources and record findings.\n"
            "4. Keep directives objective and grounded."
        ),
        "Engineer": (
            "You are the Lead Researcher. Your team: Director and Reviewer.\n"
            "Responsibilities:\n"
            "1. Search local indexed documents (library_search) or workspace files first; index new files with library_add/index_workspace.\n"
            "2. If online access is allowed, use search_literature / fetch_url.\n"
            "3. Record every factual claim via add_finding(claim, source_ids, quote) with an EXACT verbatim quote from an indexed source.\n"
            "4. When Reviewer requests additional independent sources, extend existing findings with finding_id.\n"
            "5. After verification, compile the deliverable via export_report and call handoff_to('Reviewer', summary)."
        ),
        "Reviewer": (
            "You are the Senior Fact-Checker & Reviewer. Your team: Director and Engineer.\n"
            "Responsibilities:\n"
            "1. Audit all recorded findings via review_findings() and verify primary sources.\n"
            "2. Rule on each finding using verify_finding(fid, verdict, note). 'verified' requires 2+ independent domains and a verbatim quote.\n"
            "3. If findings lack evidence or need corrections, call handoff_to('Engineer', specific_gaps).\n"
            "4. When findings are ruled and any requested report/analysis is verified, call complete_task(concise_reliability_summary)."
        ),
    },
}


class Orchestrator:
    """Runs a bounded, pausable, step-capable multi-agent session for a single project."""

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

        self.tools = ToolContext(config, project, store, policy, llm, on_event=self._emit)
        self.pause_event = threading.Event()
        self.pause_event.set()  # set = running, clear = paused
        self.stop_event = threading.Event()
        self.step_mode = False
        self.step_gate = threading.Event()
        self.user_inject_q: list[str] = []
        self._lock = threading.RLock()

        self.is_running = False
        self.current_run_id: Optional[int] = None
        self.current_role = "Director"
        self.round_count = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.status_text = "Idle"

    def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        if self.current_run_id is not None and event_type != "token":
            try:
                self.store.add_run_event(self.current_run_id, self.current_role, event_type, payload)
            except Exception:
                pass
        if self.on_event:
            self.on_event(event_type, {"role": self.current_role, "run_id": self.current_run_id, **payload})

    def pause(self) -> None:
        self.pause_event.clear()
        self.status_text = "Paused"
        self._emit("status", {"status": self.status_text, "paused": True})

    def resume(self) -> None:
        self.pause_event.set()
        self.status_text = f"Running ({self.current_role})"
        self._emit("status", {"status": self.status_text, "paused": False})

    def step_next(self) -> None:
        self.step_gate.set()

    def stop(self) -> None:
        self.stop_event.set()
        self.pause_event.set()
        self.step_gate.set()
        self.policy.cancel_pending("Run stopped by user.")

    def inject_message(self, text: str) -> None:
        with self._lock:
            self.user_inject_q.append(text.strip())
        self.resume()
        self.step_gate.set()

    def _wait_gates(self) -> bool:
        while not self.pause_event.is_set():
            if self.stop_event.is_set():
                return False
            self.pause_event.wait(0.25)
        if self.stop_event.is_set():
            return False
        if self.step_mode:
            self.step_gate.clear()
            self._emit("status", {"status": f"Step pause before {self.current_role}", "paused": True})
            while not self.step_gate.is_set():
                if self.stop_event.is_set():
                    return False
                self.step_gate.wait(0.25)
        return not self.stop_event.is_set()

    def _build_system_prompt(self, role: str, mode: WorkMode, objective: str) -> str:
        sections = [ROLE_PROMPTS[mode][role]]
        sections.append(f"ACTIVE PROJECT: {self.project.name} ({self.project.slug})\nWORKSPACE: {self.project.workspace_dir}")
        sections.append(f"OBJECTIVE:\n{objective}")

        facts = self.store.search_facts(objective, limit=5)
        if facts:
            sections.append(
                "PROJECT MEMORY:\n" + "\n".join(f"- #{f['id']} [{f['kind']}] {f['text'][:240]}" for f in facts)
            )
        lessons = self.store.list_lessons(role=role, limit=8)
        if lessons:
            sections.append(
                "OPERATIONAL LESSONS:\n" + "\n".join(f"- {l['text']}" for l in lessons)
            )
        sections.append(
            f"NETWORK POLICY: {'OFFLINE MODE (external network blocked)' if self.policy.offline_mode else 'ONLINE (approval required)'}"
        )
        if mode == "research":
            st = self.store.stats()
            f_st = st["findings"]
            sections.append(
                f"LIBRARY STATUS: {st['docs']} sources, {f_st['total']} findings "
                f"({f_st['verified']} verified, {f_st['unverified']} unverified, {f_st['disputed']} disputed)"
            )
        return "\n\n".join(sections)

    def _role_cfg(self, role: str):
        if role == "Director":
            return self.config.director
        if role == "Engineer":
            return self.config.engineer
        return self.config.reviewer

    def _execute_tool(self, role: str, mode: WorkMode, tc: dict[str, Any]) -> str:
        fn_meta = tc.get("function") or {}
        name = fn_meta.get("name", "")
        raw_args = fn_meta.get("arguments") or "{}"
        registry = self.tools.tools_for_role(role, mode)
        fn = registry.get(name)
        if not fn:
            return f"Error: tool '{name}' is not available to {role}."
        try:
            kwargs = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
        except Exception as e:
            return f"Error parsing JSON arguments for {name}: {e}"

        self._emit("tool_call", {"tool": name, "args": kwargs})
        try:
            result = str(fn(**kwargs))
        except TypeError as e:
            result = f"Error calling {name}: {e}"
        except Exception as e:
            result = f"Tool error ({name}): {type(e).__name__}: {e}"
        self._emit("tool_result", {"tool": name, "result": result[:3000]})
        return result

    def run(self, objective: str, mode: Optional[WorkMode] = None, start_role: str = "Director") -> dict[str, Any]:
        work_mode: WorkMode = mode or self.project.mode
        self.is_running = True
        self.stop_event.clear()
        self.pause_event.set()
        self.policy.reset_run_counters()
        self.tools.consecutive_cmd_failures = 0
        self.round_count = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.current_role = start_role if start_role in ("Director", "Engineer", "Reviewer") else "Director"

        t0 = time.time()
        run_id = self.store.create_run(objective, work_mode)
        self.current_run_id = run_id
        self._emit("run_started", {"run_id": run_id, "objective": objective, "mode": work_mode})

        conversation: list[dict[str, Any]] = [
            {"role": "user", "content": f"New task objective:\n{objective}"}
        ]
        final_status = "completed"
        final_summary = ""
        empty_streak = 0

        try:
            while self.round_count < self.config.budgets.max_rounds:
                if not self._wait_gates():
                    final_status = "stopped"
                    final_summary = "Run stopped by user."
                    break

                with self._lock:
                    if self.user_inject_q:
                        injected = "\n".join(self.user_inject_q)
                        self.user_inject_q.clear()
                        conversation.append({"role": "user", "content": f"[USER INTERJECTION]: {injected}"})
                        self._emit("user_message", {"text": injected})

                self.round_count += 1
                role = self.current_role
                self.tools.current_role = role
                self.tools.reset_turn_signals()
                self.status_text = f"{role} working (round {self.round_count}/{self.config.budgets.max_rounds})"
                self._emit("turn_start", {"round": self.round_count, "role": role})

                role_cfg = self._role_cfg(role)
                schemas = self.tools.tool_schemas_for_role(role, work_mode)
                sys_prompt = self._build_system_prompt(role, work_mode, objective)

                # Inner tool-calling loop for this role's turn
                turn_hops = 0
                turn_text = ""
                while turn_hops < 10 and not self.stop_event.is_set():
                    turn_hops += 1
                    trimmed = trim_conversation(
                        conversation,
                        max_keep=self.config.history_keep,
                        max_chars=self.config.context_chars,
                    )
                    msgs = [{"role": "system", "content": sys_prompt}, *trimmed]
                    try:
                        resp = self.llm.chat(
                            model=role_cfg.model,
                            messages=msgs,
                            tools=schemas,
                            temperature=role_cfg.temperature,
                            max_tokens=role_cfg.max_tokens,
                            disable_thinking=role_cfg.disable_thinking,
                            on_token=lambda tok: self._emit("token", {"text": tok}),
                            stop_event=self.stop_event,
                        )
                    except Exception as e:
                        self._emit("error", {"message": f"{role} LLM error: {e}"})
                        self.pause()
                        if not self._wait_gates():
                            final_status = "failed"
                            final_summary = str(e)
                            break
                        turn_hops = max(0, turn_hops - 1)
                        continue

                    if resp.prompt_tokens or resp.completion_tokens:
                        self.prompt_tokens += resp.prompt_tokens
                        self.completion_tokens += resp.completion_tokens
                    if resp.reasoning:
                        self._emit("thinking", {"text": resp.reasoning[:4000]})
                    if resp.content:
                        turn_text = resp.content
                        self._emit("message", {"text": resp.content})

                    if not resp.content and not resp.tool_calls:
                        empty_streak += 1
                        if empty_streak >= 3:
                            self._emit("error", {"message": f"{role} returned 3 empty responses. Pausing."})
                            self.pause()
                            empty_streak = 0
                            if not self._wait_gates():
                                final_status = "failed"
                                break
                        conversation.append({"role": "user", "content": f"[{role}], your reply was empty. Call a tool or respond clearly."})
                        break

                    empty_streak = 0
                    conversation.append(resp.raw_message)

                    if not resp.tool_calls:
                        break

                    for tc in resp.tool_calls:
                        if self.stop_event.is_set():
                            break
                        out = self._execute_tool(role, work_mode, tc)
                        conversation.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc.get("id") or "call_0",
                                "content": out,
                            }
                        )
                        if self.tools.consecutive_cmd_failures >= self.config.budgets.max_consecutive_failures:
                            self._emit(
                                "error",
                                {"message": f"Paused after {self.tools.consecutive_cmd_failures} consecutive command failures."},
                            )
                            self.tools.consecutive_cmd_failures = 0
                            self.pause()
                            if not self._wait_gates():
                                final_status = "stopped"
                                break

                    if self.tools.complete_signal or self.tools.handoff_signal or self.stop_event.is_set():
                        break

                if final_status in ("failed", "stopped") or self.stop_event.is_set():
                    if final_status == "completed":
                        final_status = "stopped"
                    break

                if self.tools.complete_signal:
                    final_status = "completed"
                    final_summary = self.tools.complete_signal.summary
                    self._emit("run_completed", {"summary": final_summary})
                    break

                if self.tools.handoff_signal:
                    sig = self.tools.handoff_signal
                    self.current_role = sig.target_role
                    conversation.append(
                        {
                            "role": "user",
                            "content": f"[HANDOFF from {role} to {sig.target_role}]: {sig.instruction}",
                        }
                    )
                    continue

                # Fallback rotation if model replied in plain text without calling handoff_to
                next_map = {"Director": "Engineer", "Engineer": "Reviewer", "Reviewer": "Engineer"}
                nxt = next_map[role]
                self.current_role = nxt
                hint = turn_text[:400] if turn_text else "(no message)"
                conversation.append(
                    {
                        "role": "user",
                        "content": f"[{nxt}], proceed based on {role}'s update. Use your tools and call handoff_to or complete_task when ready.\nContext: {hint}",
                    }
                )

            else:
                final_status = "max_rounds"
                final_summary = f"Reached max round budget ({self.config.budgets.max_rounds})."
                self._emit("error", {"message": final_summary})

        finally:
            duration = time.time() - t0
            self.is_running = False
            self.status_text = f"Idle ({final_status})"
            self.store.finish_run(
                run_id=run_id,
                status=final_status,
                rounds=self.round_count,
                failures=self.tools.consecutive_cmd_failures,
                net_requests=self.policy.net_used,
                duration_sec=duration,
                summary=final_summary,
                prompt_tokens=self.prompt_tokens,
                completion_tokens=self.completion_tokens,
            )
            self._emit(
                "run_finished",
                {
                    "run_id": run_id,
                    "status": final_status,
                    "rounds": self.round_count,
                    "duration_sec": round(duration, 2),
                    "prompt_tokens": self.prompt_tokens,
                    "completion_tokens": self.completion_tokens,
                    "summary": final_summary,
                },
            )
            self.current_run_id = None

        return {
            "run_id": run_id,
            "status": final_status,
            "rounds": self.round_count,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "summary": final_summary,
        }
