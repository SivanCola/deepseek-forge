"""Tests for the MCP forward-loop status tool."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

MCP_PATH = (
    Path(__file__).resolve().parent.parent
    / "plugins"
    / "deepseek-forge"
    / "mcp"
    / "deepseek-mcp"
)
sys.path.insert(0, str(MCP_PATH))

import server  # noqa: E402
from tools import loop_status  # noqa: E402


class TestMcpLoopStatus(unittest.TestCase):
    """Verify loop status can inspect state without running DeepSeek."""

    def _state(self) -> dict:
        return {
            "status": "preview_ready",
            "run_id": "run-A",
            "thread_id": "thread-A",
            "loop_index": 2,
            "plan_source": "codex_seeded",
            "todos": [
                {"id": "todo-1", "status": "done"},
                {"id": "todo-2", "status": "preview"},
                {"id": "todo-3", "status": "pending"},
            ],
            "open_bugs": [
                {"id": "bug-1", "status": "open"},
                {"id": "bug-2", "status": "fixed"},
            ],
            "patches": [
                {"id": "patch-1", "applied": True},
                {"id": "patch-2", "applied": False},
            ],
            "check_results": [{"loop_index": 1, "passed": True}],
            "acceptance": ["Works"],
        }

    def test_server_registers_loop_status(self) -> None:
        self.assertIn("deepseek.loop_status", server.TOOLS)
        self.assertIn("inputSchema", server.TOOLS["deepseek.loop_status"]["schema"])

    def test_reads_state_from_exact_artifact_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "repo-hash" / "thread-A" / "run-A"
            artifact_dir.mkdir(parents=True)
            (artifact_dir / "state.json").write_text(
                json.dumps(self._state()), encoding="utf-8"
            )
            (artifact_dir / "todo.md").write_text("# Todo", encoding="utf-8")

            result = loop_status.handle_loop_status({
                "artifact_dir": str(artifact_dir),
            })

        self.assertTrue(result["exists"])
        self.assertEqual(result["summary"]["status"], "preview_ready")
        self.assertEqual(result["summary"]["plan_source"], "codex_seeded")
        self.assertEqual(result["summary"]["todo_counts"]["total"], 3)
        self.assertEqual(result["summary"]["todo_counts"]["preview"], 1)
        self.assertEqual(result["summary"]["open_bug_count"], 1)
        self.assertEqual(result["summary"]["patch_count"], 2)
        self.assertEqual(result["summary"]["applied_patch_count"], 1)
        self.assertIn("resume forward_development_loop", result["summary"]["next_action"])
        self.assertIn("todo_md", result["artifacts"])
        self.assertNotIn("state", result)

    def test_preview_without_open_bugs_prompts_review(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "repo-hash" / "thread-A" / "run-A"
            artifact_dir.mkdir(parents=True)
            state = self._state()
            state["open_bugs"] = []
            (artifact_dir / "state.json").write_text(
                json.dumps(state), encoding="utf-8"
            )

            result = loop_status.handle_loop_status({
                "artifact_dir": str(artifact_dir),
            })

        self.assertIn("review preview patches", result["summary"]["next_action"])

    def test_open_bugs_take_priority_over_done_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "repo-hash" / "thread-A" / "run-A"
            artifact_dir.mkdir(parents=True)
            state = self._state()
            state["status"] = "done"
            (artifact_dir / "state.json").write_text(
                json.dumps(state), encoding="utf-8"
            )

            result = loop_status.handle_loop_status({
                "artifact_dir": str(artifact_dir),
            })

        self.assertIn("resume forward_development_loop", result["summary"]["next_action"])

    def test_include_state_returns_full_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "repo-hash" / "thread-A" / "run-A"
            artifact_dir.mkdir(parents=True)
            (artifact_dir / "state.json").write_text(
                json.dumps(self._state()), encoding="utf-8"
            )

            result = loop_status.handle_loop_status({
                "artifact_dir": str(artifact_dir),
                "include_state": True,
            })

        self.assertTrue(result["exists"])
        self.assertEqual(result["state"]["run_id"], "run-A")

    def test_resolves_from_base_thread_and_run_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = (
                Path(tmpdir)
                / loop_status.config._repo_hash()
                / "thread-A"
                / "run-A"
            )
            artifact_dir.mkdir(parents=True)
            (artifact_dir / "state.json").write_text(
                json.dumps(self._state()), encoding="utf-8"
            )

            result = loop_status.handle_loop_status({
                "artifact_base": tmpdir,
                "thread_id": "thread A",
                "run_id": "run A",
            })

        self.assertTrue(result["exists"])
        self.assertEqual(result["summary"]["run_id"], "run-A")
        self.assertTrue(result["artifact_dir"].endswith("/thread-A/run-A"))

    def test_missing_state_returns_exists_false(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "repo-hash" / "thread-A" / "run-A"
            artifact_dir.mkdir(parents=True)

            result = loop_status.handle_loop_status({
                "artifact_dir": str(artifact_dir),
            })

        self.assertFalse(result["exists"])
        self.assertEqual(result["summary"], {})

    def test_requires_locator(self) -> None:
        with self.assertRaises(ValueError):
            loop_status.handle_loop_status({})

    def test_rejects_conflicting_locators(self) -> None:
        with self.assertRaises(ValueError):
            loop_status.handle_loop_status({
                "artifact_dir": "/tmp/deepseek-forge/repo/thread/run",
                "run_id": "run",
            })


if __name__ == "__main__":
    unittest.main()
