"""Tests for the MCP forward development loop orchestrator."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

MCP_PATH = (
    Path(__file__).resolve().parent.parent
    / "plugins"
    / "deepseek-forge"
    / "mcp"
    / "deepseek-mcp"
)
sys.path.insert(0, str(MCP_PATH))

from tools import forward_development_loop  # noqa: E402


class TestMcpForwardDevelopmentLoop(unittest.TestCase):
    """Verify the MCP tool invokes dev_loop.py with safe defaults."""

    def _state(self, *, status: str = "preview_ready") -> dict:
        return {
            "status": status,
            "run_id": "run-test",
            "thread_id": "thread-test",
            "loop_index": 1,
            "plan_source": "codex_seeded",
            "todos": [{"id": "todo-1", "status": "preview"}],
            "open_bugs": [],
            "patches": [{"id": "patch-todo-1-1", "applied": False}],
            "check_results": [],
            "acceptance": ["Patch is generated"],
        }

    def test_default_runs_as_dry_run_preview(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "artifacts"
            artifact_dir.mkdir()
            script_path = Path(tmpdir) / "dev_loop.py"
            script_path.write_text("# fake", encoding="utf-8")
            skill_root = Path(tmpdir) / "skill"
            captured = {}

            def fake_run(cmd, cwd, env, capture_output, text, timeout, check):
                captured["cmd"] = cmd
                captured["env"] = env
                (artifact_dir / "state.json").write_text(
                    json.dumps(self._state()), encoding="utf-8"
                )
                return subprocess.CompletedProcess(cmd, 0, "ok", "")

            with patch.object(
                forward_development_loop,
                "_tool_paths",
                return_value=(skill_root, script_path),
            ), patch.object(
                forward_development_loop,
                "_prepare_env",
                return_value=({"DEEPSEEK_FORGE_DRY_RUN": "1"}, artifact_dir),
            ), patch.object(
                forward_development_loop.subprocess,
                "run",
                side_effect=fake_run,
            ):
                result = forward_development_loop.handle_forward_development_loop({
                    "task": "Build a settings page",
                    "context": "# repo context",
                })

        self.assertEqual(result["returncode"], 0)
        self.assertEqual(result["status"], "preview_ready")
        self.assertTrue(result["dry_run"])
        self.assertIn("--dry-run", captured["cmd"])
        self.assertEqual(captured["env"]["DEEPSEEK_FORGE_DRY_RUN"], "1")
        self.assertIn("state_json", result["artifacts"])
        self.assertEqual(result["state"]["todos"][0]["status"], "preview")
        self.assertEqual(result["state"]["plan_source"], "codex_seeded")
        self.assertEqual(result["summary"]["todo_counts"]["preview"], 1)
        self.assertIn("review preview patches", result["next_action"])
        self.assertEqual(result["resume_arguments"]["artifact_dir"], str(artifact_dir))
        self.assertTrue(result["resume_arguments"]["resume"])
        self.assertTrue(result["resume_arguments"]["dry_run"])
        self.assertFalse(result["apply_arguments"]["dry_run"])

    def test_explicit_apply_mode_omits_dry_run_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "artifacts"
            artifact_dir.mkdir()
            script_path = Path(tmpdir) / "dev_loop.py"
            script_path.write_text("# fake", encoding="utf-8")
            skill_root = Path(tmpdir) / "skill"
            captured = {}

            def fake_run(cmd, cwd, env, capture_output, text, timeout, check):
                captured["cmd"] = cmd
                captured["env"] = env
                (artifact_dir / "state.json").write_text(
                    json.dumps(self._state(status="done")), encoding="utf-8"
                )
                return subprocess.CompletedProcess(cmd, 0, "done", "")

            with patch.object(
                forward_development_loop,
                "_tool_paths",
                return_value=(skill_root, script_path),
            ), patch.object(
                forward_development_loop,
                "_prepare_env",
                return_value=({"DEEPSEEK_FORGE_DRY_RUN": "0"}, artifact_dir),
            ), patch.object(
                forward_development_loop.subprocess,
                "run",
                side_effect=fake_run,
            ):
                result = forward_development_loop.handle_forward_development_loop({
                    "task": "Build a settings page",
                    "dry_run": False,
                })

        self.assertEqual(result["status"], "done")
        self.assertFalse(result["dry_run"])
        self.assertNotIn("--dry-run", captured["cmd"])
        self.assertEqual(captured["env"]["DEEPSEEK_FORGE_DRY_RUN"], "0")
        self.assertEqual(result["next_action"], "complete")
        self.assertFalse(result["resume_arguments"]["dry_run"])

    def test_codex_seeded_plan_is_passed_to_dev_loop(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "artifacts"
            artifact_dir.mkdir()
            script_path = Path(tmpdir) / "dev_loop.py"
            script_path.write_text("# fake", encoding="utf-8")
            skill_root = Path(tmpdir) / "skill"
            captured = {}

            def fake_run(cmd, cwd, env, capture_output, text, timeout, check):
                captured["cmd"] = cmd
                (artifact_dir / "state.json").write_text(
                    json.dumps(self._state()), encoding="utf-8"
                )
                return subprocess.CompletedProcess(cmd, 0, "ok", "")

            with patch.object(
                forward_development_loop,
                "_tool_paths",
                return_value=(skill_root, script_path),
            ), patch.object(
                forward_development_loop,
                "_prepare_env",
                return_value=({"DEEPSEEK_FORGE_DRY_RUN": "1"}, artifact_dir),
            ), patch.object(
                forward_development_loop.subprocess,
                "run",
                side_effect=fake_run,
            ):
                result = forward_development_loop.handle_forward_development_loop({
                    "task": "Build a settings page",
                    "acceptance": ["Settings can be saved"],
                    "plan": "Codex plan: add form state and persistence.",
                    "todos": [{
                        "id": "codex-todo-1",
                        "title": "Implement settings form",
                        "files": ["src/settings.ts"],
                    }],
                })

            self.assertEqual(result["status"], "preview_ready")
            self.assertIn("review preview patches", result["next_action"])
            self.assertEqual(result["resume_arguments"]["task"], "Build a settings page")
            self.assertIn("--acceptance", captured["cmd"])
            self.assertIn("--plan", captured["cmd"])
            self.assertIn("--todos", captured["cmd"])
            self.assertIn("seed_acceptance_json", result["artifacts"])
            self.assertIn("seed_plan_md", result["artifacts"])
            self.assertIn("seed_todos_json", result["artifacts"])
            acceptance_path = artifact_dir / "seed_acceptance.json"
            todos_path = artifact_dir / "seed_todos.json"
            plan_path = artifact_dir / "seed_plan.md"
            self.assertEqual(json.loads(acceptance_path.read_text()), ["Settings can be saved"])
            self.assertEqual(json.loads(todos_path.read_text())[0]["id"], "codex-todo-1")
            self.assertIn("Codex plan", plan_path.read_text())

    def test_partial_seed_plan_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "artifacts"
            artifact_dir.mkdir()
            script_path = Path(tmpdir) / "dev_loop.py"
            script_path.write_text("# fake", encoding="utf-8")
            skill_root = Path(tmpdir) / "skill"

            with patch.object(
                forward_development_loop,
                "_tool_paths",
                return_value=(skill_root, script_path),
            ), patch.object(
                forward_development_loop,
                "_prepare_env",
                return_value=({"DEEPSEEK_FORGE_DRY_RUN": "1"}, artifact_dir),
            ):
                with self.assertRaises(ValueError):
                    forward_development_loop.handle_forward_development_loop({
                        "task": "Build a settings page",
                        "acceptance": ["Settings can be saved"],
                    })

    def test_prepare_env_sets_stable_thread_run_and_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            saved = {
                key: os.environ.get(key)
                for key in (
                    "CODEX_THREAD_ID",
                    "DEEPSEEK_FORGE_RUN_ID",
                    "DEEPSEEK_FORGE_ARTIFACT_DIR",
                    "DEEPSEEK_FORGE_DRY_RUN",
                )
            }
            try:
                for key in saved:
                    os.environ.pop(key, None)
                env, artifact_dir = forward_development_loop._prepare_env({
                    "artifact_base": tmpdir,
                    "dry_run": True,
                    "max_loops": 2,
                })
            finally:
                for key, value in saved.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value

        self.assertEqual(env["DEEPSEEK_FORGE_DRY_RUN"], "1")
        self.assertEqual(env["DEEPSEEK_FORGE_MAX_LOOPS"], "2")
        self.assertIn("CODEX_THREAD_ID", env)
        self.assertIn("DEEPSEEK_FORGE_RUN_ID", env)
        self.assertTrue(str(artifact_dir).startswith(str(Path(tmpdir).resolve())))

    def test_prepare_env_accepts_explicit_thread_and_run_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            saved = {
                key: os.environ.get(key)
                for key in (
                    "CODEX_THREAD_ID",
                    "DEEPSEEK_FORGE_RUN_ID",
                    "DEEPSEEK_FORGE_ARTIFACT_DIR",
                )
            }
            try:
                for key in saved:
                    os.environ.pop(key, None)
                env, artifact_dir = forward_development_loop._prepare_env({
                    "artifact_base": tmpdir,
                    "thread_id": "thread 1",
                    "run_id": "run 1",
                })
            finally:
                for key, value in saved.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value

        self.assertEqual(env["CODEX_THREAD_ID"], "thread-1")
        self.assertEqual(env["DEEPSEEK_FORGE_RUN_ID"], "run-1")
        self.assertTrue(str(artifact_dir).endswith("/thread-1/run-1"))

    def test_prepare_env_accepts_exact_artifact_dir_for_resume(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            exact = (
                Path(tmpdir)
                / forward_development_loop.config._repo_hash()
                / "thread-A"
                / "run-A"
            )
            env, artifact_dir = forward_development_loop._prepare_env({
                "artifact_dir": str(exact),
                "resume": True,
            })

        self.assertEqual(artifact_dir, exact.resolve())
        self.assertEqual(env["DEEPSEEK_FORGE_ARTIFACT_DIR"], str(Path(tmpdir).resolve()))
        self.assertEqual(env["CODEX_THREAD_ID"], "thread-A")
        self.assertEqual(env["DEEPSEEK_FORGE_RUN_ID"], "run-A")

    def test_exact_artifact_dir_rejects_conflicting_locators(self) -> None:
        exact = Path("/tmp/deepseek-forge/repo/thread/run")
        with self.assertRaises(ValueError):
            forward_development_loop._prepare_env({
                "artifact_dir": str(exact),
                "artifact_base": "/tmp/other",
            })
        with self.assertRaises(ValueError):
            forward_development_loop._prepare_env({
                "artifact_dir": str(exact),
                "run_id": "other",
            })

    def test_resume_with_exact_artifact_dir_passes_output_dir_and_resume(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "repo-hash" / "thread-A" / "run-A"
            artifact_dir.mkdir(parents=True)
            script_path = Path(tmpdir) / "dev_loop.py"
            script_path.write_text("# fake", encoding="utf-8")
            skill_root = Path(tmpdir) / "skill"
            base = str(Path(tmpdir).resolve())
            captured = {}

            def fake_run(cmd, cwd, env, capture_output, text, timeout, check):
                captured["cmd"] = cmd
                captured["env"] = env
                (artifact_dir / "state.json").write_text(
                    json.dumps(self._state()), encoding="utf-8"
                )
                return subprocess.CompletedProcess(cmd, 0, "resumed", "")

            with patch.object(
                forward_development_loop,
                "_tool_paths",
                return_value=(skill_root, script_path),
            ), patch.object(
                forward_development_loop,
                "_prepare_env",
                return_value=({
                    "DEEPSEEK_FORGE_DRY_RUN": "1",
                    "DEEPSEEK_FORGE_ARTIFACT_DIR": base,
                    "CODEX_THREAD_ID": "thread-A",
                    "DEEPSEEK_FORGE_RUN_ID": "run-A",
                }, artifact_dir),
            ), patch.object(
                forward_development_loop.subprocess,
                "run",
                side_effect=fake_run,
            ):
                result = forward_development_loop.handle_forward_development_loop({
                    "task": "Build a settings page",
                    "artifact_dir": str(artifact_dir),
                    "resume": True,
                })

        self.assertEqual(result["status"], "preview_ready")
        self.assertIn("review preview patches", result["next_action"])
        self.assertEqual(result["resume_arguments"]["artifact_dir"], str(artifact_dir))
        self.assertIn("--resume", captured["cmd"])
        self.assertIn("--output-dir", captured["cmd"])
        self.assertIn(base, captured["cmd"])
        self.assertEqual(captured["env"]["CODEX_THREAD_ID"], "thread-A")
        self.assertEqual(captured["env"]["DEEPSEEK_FORGE_RUN_ID"], "run-A")


if __name__ == "__main__":
    unittest.main()
