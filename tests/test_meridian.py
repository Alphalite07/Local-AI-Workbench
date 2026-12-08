"""Comprehensive verification suite for Meridian Workstation."""

from __future__ import annotations

import base64
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any, Optional

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from meridian.cli import app as cli_app
from meridian.config import Budgets, MeridianConfig
from meridian.llm import LLMClient, LLMResponse, function_to_tool_schema, trim_conversation
from meridian.orchestrator import Orchestrator
from meridian.policy import PolicyEngine, detect_network_primitives
from meridian.projects import ProjectManager
from meridian.server import create_app
from meridian.storage import ProjectStore
from meridian.tools import ToolContext, sanitize_pdf_text


class TestConfigAndProjects(unittest.TestCase):
    def test_settings_persistence_and_provider_urls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = MeridianConfig(
                home_dir=Path(tmp),
                provider="openai_compat",
                api_base_url="https://api.example.com/v1/",
                offline_mode=False,
            )
            self.assertEqual(cfg.chat_base_url(), "https://api.example.com/v1")
            cfg.director.model = "custom-director"
            cfg.save_settings()

            cfg2 = MeridianConfig(home_dir=Path(tmp))
            cfg2.apply_saved_settings()
            self.assertEqual(cfg2.provider, "openai_compat")
            self.assertEqual(cfg2.director.model, "custom-director")
            self.assertFalse(cfg2.offline_mode)

    def test_projects_have_isolated_stores_and_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pm = ProjectManager(Path(tmp))
            p1 = pm.create_project("Bioinformatics", mode="research")
            p2 = pm.create_project("Paleo", mode="research")

            s1 = ProjectStore(p1.db_path)
            s2 = ProjectStore(p2.db_path)
            try:
                s1.add_fact("Engineer", "GAMFNet uses heterogeneous graphs", kind="fact")
                s1.add_lesson("Engineer", "Check tensor shapes", "Reviewer")

                self.assertEqual(len(s1.search_facts("GAMFNet")), 1)
                self.assertEqual(len(s2.search_facts("GAMFNet")), 0)
                self.assertEqual(len(s2.list_lessons("Engineer")), 0)
            finally:
                s1.close()
                s2.close()

            updated = pm.update_project(p2.slug, name="Paleo v2", description="Updated")
            self.assertEqual(updated.name, "Paleo v2")
            self.assertEqual(updated.description, "Updated")

            with self.assertRaises(ValueError):
                pm.delete_project("default")
            pm.delete_project(p2.slug)
            self.assertEqual(pm.get_active_project().slug, "default")


class TestStorageAndEvidence(unittest.TestCase):
    def test_fts5_and_hybrid_search(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            def fake_embed(texts: list[str]) -> list[list[float]]:
                return [[1.0, 0.0] if "cochlear" in t.lower() else [0.0, 1.0] for t in texts]

            store = ProjectStore(Path(tmp) / "test.db", embed_fn=fake_embed)
            try:
                sid, n_chunks, has_vec, existed = store.add_doc(
                    "Gleich 2005",
                    "gleich.pdf",
                    "https://example.org/gleich",
                    "Cochlear duct length predicts best hearing frequency in archosaurs.",
                )
                self.assertEqual(sid, 1)
                self.assertEqual(n_chunks, 1)
                self.assertTrue(has_vec)
                self.assertFalse(existed)

                res, mode = store.search_chunks("cochlear frequency")
                self.assertIn("hybrid", mode)
                self.assertEqual(len(res), 1)
                self.assertEqual(res[0]["sid"], 1)

                full = store.get_doc(sid, include_text=True)
                self.assertIsNotNone(full)
                self.assertIn("Cochlear duct length", full["text"])
                self.assertTrue(store.delete_doc(sid))
                self.assertIsNone(store.get_doc(sid))
            finally:
                store.close()

    def test_quote_and_multi_domain_enforcement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ProjectStore(Path(tmp) / "ev.db")
            try:
                store.add_doc("Source A", "a.txt", "https://alpha.org/paper1", "Theropod hearing cutoff stays below 5 kHz.")
                store.add_doc("Source B", "b.txt", "https://beta.edu/paper2", "Mammaliaformes evolved high-frequency hearing above 7 kHz.")

                with self.assertRaises(ValueError):
                    store.add_finding("Theropods hear below 5 kHz", "S1", quote="invented quote text")

                f = store.add_finding("Theropods hear below 5 kHz", "S1", quote="Theropod hearing cutoff stays below 5 kHz.")
                self.assertTrue(f["quote_ok"])
                self.assertEqual(f["status"], "unverified")

                with self.assertRaises(ValueError):
                    store.verify_finding(f["fid"], "verified", "Looks good")

                f2 = store.add_finding(finding_id=f["fid"], source_ids="S2", claim="")
                self.assertEqual(len(f2["domains"]), 2)
                verified = store.verify_finding(f["fid"], "verified", "Confirmed across 2 domains")
                self.assertEqual(verified["status"], "verified")
            finally:
                store.close()

    def test_run_rating_and_replay_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = ProjectStore(Path(tmp) / "runs.db")
            try:
                rid = store.create_run("Build demo", "engineering")
                store.add_run_event(rid, "Director", "turn_start", {"round": 1})
                store.finish_run(rid, "completed", 1, 0, 0, 0.4, "Done", prompt_tokens=120, completion_tokens=45)
                rated = store.rate_run(rid, 5, "Clean run")
                self.assertEqual(rated["rating"], 5)
                self.assertEqual(rated["rating_note"], "Clean run")
                self.assertEqual(rated["prompt_tokens"], 120)
                self.assertEqual(rated["completion_tokens"], 45)
                self.assertEqual(len(store.get_run_events(rid)), 1)
                with self.assertRaises(ValueError):
                    store.rate_run(rid, 9)
            finally:
                store.close()


class TestPolicyAndSandbox(unittest.TestCase):
    def test_offline_and_path_sandbox(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pm = ProjectManager(Path(tmp))
            proj = pm.get_active_project()
            store = ProjectStore(proj.db_path)
            try:
                policy = PolicyEngine(
                    project=proj,
                    store=store,
                    approval_mode="autonomous",
                    offline_mode=True,
                )
                ok, msg = policy.check_network("Engineer", "fetch_url", "https://example.com")
                self.assertFalse(ok)
                self.assertIn("Offline Mode", msg)

                self.assertEqual(detect_network_primitives("curl http://127.0.0.1:8000"), ["curl"])
                self.assertEqual(detect_network_primitives("http://localhost:11434/api/tags"), [])

                with self.assertRaises(PermissionError):
                    policy.resolve_path("../outside.txt", "Engineer", write=True)

                err = policy.validate_python_syntax(Path("bad.py"), "def broken(:\n  pass")
                self.assertIsNotNone(err)
                self.assertIsNone(policy.validate_python_syntax(Path("good.py"), "x = 1 + 2\n"))
            finally:
                store.close()


class TestLLMUtilities(unittest.TestCase):
    def test_trim_preserves_tool_groups(self) -> None:
        msgs = [
            {"role": "user", "content": "start"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "a", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "res1"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c2", "type": "function", "function": {"name": "b", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c2", "content": "res2"},
            {"role": "assistant", "content": "done"},
        ]
        trimmed = trim_conversation(msgs, max_keep=3, max_chars=20000)
        non_notice = [m for m in trimmed if m.get("content") != "[Earlier conversation history compacted.]"]
        self.assertNotEqual(non_notice[0]["role"], "tool")

    def test_schema_generation(self) -> None:
        def sample(path: str, count: int = 5, dry_run: bool = False) -> str:
            """Inspect sample file."""
            return path

        schema = function_to_tool_schema(sample)
        fn = schema["function"]
        self.assertEqual(fn["name"], "sample")
        self.assertEqual(fn["parameters"]["required"], ["path"])
        self.assertEqual(fn["parameters"]["properties"]["count"]["type"], "integer")
        self.assertEqual(fn["parameters"]["properties"]["dry_run"]["type"], "boolean")


class _ScriptedLLM(LLMClient):
    """Deterministic mock LLM for testing full Director -> Engineer -> Reviewer orchestration."""

    def __init__(self, cfg: MeridianConfig):
        super().__init__(cfg)
        self.step = 0

    def chat(self, model: str, messages: list[dict[str, Any]], tools: Optional[list[dict[str, Any]]] = None, **kwargs: Any) -> LLMResponse:
        self.step += 1
        if self.step == 1:
            tcs = [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "update_board", "arguments": json.dumps({"content": "# Plan\n- [ ] Build calc.py\n"})},
                },
                {
                    "id": "call_2",
                    "type": "function",
                    "function": {"name": "handoff_to", "arguments": json.dumps({"role": "Engineer", "instruction": "Create calc.py and verify it."})},
                },
            ]
            return LLMResponse(content="Plan ready.", tool_calls=tcs, raw_message={"role": "assistant", "content": "Plan ready.", "tool_calls": tcs}, prompt_tokens=50, completion_tokens=20)

        if self.step == 2:
            tcs = [
                {
                    "id": "call_3",
                    "type": "function",
                    "function": {"name": "write_file", "arguments": json.dumps({"path": "calc.py", "content": "def add(a, b):\n    return a + b\nprint(add(2, 3))\n"})},
                },
                {
                    "id": "call_4",
                    "type": "function",
                    "function": {"name": "handoff_to", "arguments": json.dumps({"role": "Reviewer", "instruction": "Review calc.py"})},
                },
            ]
            return LLMResponse(content="Implemented calc.py.", tool_calls=tcs, raw_message={"role": "assistant", "content": "Implemented calc.py.", "tool_calls": tcs}, prompt_tokens=70, completion_tokens=30)

        tcs = [
            {
                "id": "call_5",
                "type": "function",
                "function": {"name": "complete_task", "arguments": json.dumps({"summary": "calc.py implemented and verified."})},
            }
        ]
        return LLMResponse(content="Verified.", tool_calls=tcs, raw_message={"role": "assistant", "content": "Verified.", "tool_calls": tcs}, prompt_tokens=40, completion_tokens=15)


class TestOrchestratorAndAPI(unittest.TestCase):
    def test_end_to_end_orchestration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = MeridianConfig(home_dir=Path(tmp), approval_mode="autonomous", offline_mode=True, budgets=Budgets(max_rounds=10))
            pm = ProjectManager(cfg.home_dir)
            proj = pm.get_active_project()
            store = ProjectStore(proj.db_path)
            try:
                policy = PolicyEngine(proj, store, approval_mode="autonomous", offline_mode=True, budgets=cfg.budgets)
                orch = Orchestrator(cfg, proj, store, policy, _ScriptedLLM(cfg))
                result = orch.run("Build calc.py")
                self.assertEqual(result["status"], "completed")
                self.assertEqual(result["rounds"], 3)
                self.assertEqual(result["prompt_tokens"], 160)
                self.assertEqual(result["completion_tokens"], 65)
                self.assertTrue((proj.workspace_dir / "board.md").is_file())
                self.assertTrue((proj.workspace_dir / "calc.py").is_file())
                runs = store.list_runs()
                self.assertEqual(len(runs), 1)
                self.assertEqual(runs[0]["status"], "completed")
                self.assertGreaterEqual(len(store.get_run_events(runs[0]["id"])), 3)
            finally:
                store.close()

    def test_fastapi_endpoints_full(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = MeridianConfig(home_dir=Path(tmp))
            app = create_app(cfg)
            with TestClient(app) as client:
                r = client.get("/")
                self.assertEqual(r.status_code, 200)
                self.assertIn("Meridian Workstation", r.text)

                st = client.get("/api/state").json()
                self.assertEqual(st["project"]["slug"], "default")
                self.assertTrue(st["offline_mode"])

                # Create, update, and delete project
                created = client.post(
                    "/api/projects",
                    json={"name": "Paleo Study", "mode": "research", "description": "Test"},
                )
                self.assertEqual(created.status_code, 200)
                slug = created.json()["project"]["slug"]
                self.assertEqual(created.json()["project"]["mode"], "research")

                patched = client.patch(f"/api/projects/{slug}", json={"description": "Bioacoustics"})
                self.assertEqual(patched.status_code, 200)
                self.assertEqual(patched.json()["project"]["description"], "Bioacoustics")

                # Board update & file retrieval + path traversal block
                b = client.put("/api/board", json={"content": "# Plan\n- [x] Init\n"})
                self.assertEqual(b.status_code, 200)
                fc = client.get("/api/files/content", params={"path": "board.md"})
                self.assertEqual(fc.status_code, 200)
                self.assertIn("Init", fc.json()["content"])
                dl = client.get("/api/files/download", params={"path": "board.md"})
                self.assertEqual(dl.status_code, 200)

                trav = client.get("/api/files/content", params={"path": "../project.json"})
                self.assertEqual(trav.status_code, 404)

                # File upload with auto-indexing
                raw_b64 = base64.b64encode(b"Bioacoustic cochlear scaling note.\n").decode("ascii")
                up = client.post(
                    "/api/files/upload",
                    json={"filename": "../notes.txt", "content_base64": raw_b64, "auto_index": True},
                )
                self.assertEqual(up.status_code, 200)
                self.assertEqual(up.json()["path"], "notes.txt")
                self.assertIsNotNone(up.json()["indexed_sid"])

                # Backup & recovery API after overwriting board.md
                b2 = client.put("/api/board", json={"content": "# Plan v2\n"})
                self.assertEqual(b2.status_code, 200)
                rec = client.get("/api/recovery").json()
                self.assertGreaterEqual(len(rec["backups"]), 1)
                restored = client.post("/api/recovery/restore-backup", json={"name": rec["backups"][0]["name"]})
                self.assertEqual(restored.status_code, 200)
                self.assertEqual(restored.json()["restored"], "board.md")
                self.assertIn("Init", client.get("/api/files/content", params={"path": "board.md"}).json()["content"])

                # Library, facts, lessons, report export
                lib = client.post("/api/library/add", json={"title": "Note", "text": "Archosaur cochlear duct scaling"})
                self.assertEqual(lib.status_code, 200)
                sid = lib.json()["sid"]
                srch = client.post("/api/library/search", json={"query": "cochlear", "top_k": 5})
                self.assertEqual(srch.status_code, 200)
                self.assertEqual(len(srch.json()["results"]), 2)
                self.assertEqual(client.get(f"/api/library/{sid}").status_code, 200)

                fact = client.post("/api/facts", json={"text": "Use FTS5", "kind": "decision"})
                self.assertEqual(fact.status_code, 200)
                lesson = client.post("/api/lessons", json={"role": "Engineer", "text": "Always run unit tests"})
                self.assertEqual(lesson.status_code, 200)

                exp = client.post("/api/reports/export", json={"title": "Summary", "format": "md"})
                self.assertEqual(exp.status_code, 200)
                self.assertTrue(exp.json()["path"].endswith(".md"))

                # Settings update & persistence
                upd = client.post("/api/settings", json={"max_rounds": 16, "director_model": "llama3.2:latest"})
                self.assertEqual(upd.status_code, 200)
                self.assertEqual(upd.json()["max_rounds"], 16)
                self.assertEqual(upd.json()["models"]["director"], "llama3.2:latest")

                # Delete non-default project
                deleted = client.delete(f"/api/projects/{slug}")
                self.assertEqual(deleted.status_code, 200)
                self.assertEqual(deleted.json()["project"]["slug"], "default")

                ev = client.get("/api/evidence").json()
                self.assertIn("findings", ev)
                aud = client.get("/api/audit").json()
                self.assertIn("runs", aud)

    def test_tool_edit_backup_trash_and_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = MeridianConfig(home_dir=Path(tmp), approval_mode="autonomous", offline_mode=True)
            pm = ProjectManager(cfg.home_dir)
            proj = pm.get_active_project()
            store = ProjectStore(proj.db_path)
            gated_categories: list[str] = []

            def auto_approve(req: Any) -> tuple[str, str]:
                gated_categories.append(req.category)
                return ("allow", "approved in test")

            try:
                policy = PolicyEngine(
                    proj,
                    store,
                    approval_mode="autonomous",
                    offline_mode=True,
                    cli_prompt_fn=auto_approve,
                )
                tools = ToolContext(cfg, proj, store, policy, LLMClient(cfg))
                wres = tools.write_file("mod.py", "VAL = 1\n")
                self.assertIn("Wrote mod.py", wres)
                eres = tools.edit_file("mod.py", "VAL = 1", "VAL = 2")
                self.assertIn("Edited mod.py", eres)
                self.assertTrue(list(proj.backups_dir.glob("mod.py.*.bak")))
                dres = tools.delete_file("mod.py")
                self.assertIn("Moved mod.py to trash", dres)
                self.assertIn("delete", gated_categories)
                self.assertFalse((proj.workspace_dir / "mod.py").exists())
                self.assertTrue(list(proj.trash_dir.glob("*_mod.py")))

                # Trash recovery & backup rollback
                trash_items = policy.list_trash()
                self.assertEqual(len(trash_items), 1)
                self.assertEqual(policy.restore_trash(trash_items[0]["name"]), "mod.py")
                self.assertTrue((proj.workspace_dir / "mod.py").is_file())
                self.assertEqual((proj.workspace_dir / "mod.py").read_text(encoding="utf-8"), "VAL = 2\n")

                # CRLF-resilient editing & git_log & PDF sanitization
                crlf_path = proj.workspace_dir / "win_crlf.py"
                crlf_path.write_bytes(b"A = 1\r\nB = 2\r\n")
                crlf_res = tools.edit_file("win_crlf.py", "A = 1\nB = 2", "A = 10\nB = 20")
                self.assertIn("Edited win_crlf.py", crlf_res)
                self.assertEqual(crlf_path.read_bytes(), b"A = 10\r\nB = 20\r\n")
                self.assertIn("git", tools.git_log(5).lower())
                self.assertEqual(sanitize_pdf_text("α ≤ β — 5 μm"), "alpha <= beta -- 5 um")
            finally:
                store.close()

        runner = CliRunner()
        res = runner.invoke(cli_app, ["--help"])
        self.assertEqual(res.exit_code, 0)
        self.assertIn("serve", res.stdout)
        self.assertIn("runs", res.stdout)

        ver = runner.invoke(cli_app, ["--version"])
        self.assertEqual(ver.exit_code, 0)
        self.assertIn("Meridian Workstation", ver.stdout)


if __name__ == "__main__":
    unittest.main()
