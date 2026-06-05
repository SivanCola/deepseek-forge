"""Tests for recording Codex review bugs into loop state."""

from __future__ import annotations

import json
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
from tools import record_review_bugs  # noqa: E402


class TestMcpRecordReviewBugs(unittest.TestCase):
    """Verify Codex can persist review findings for a resumed fix loop."""

    def _state(self) -> dict:
        return {
            "status": "preview_ready",
            "run_id": "run-A",
            "thread_id": "thread-A",
            "loop_index": 2,
            "plan_source": "codex_seeded",
            "todos": [{"id": "todo-1", "status": "preview"}],
            "open_bugs": [
                {
                    "id": "bug-3",
                    "title": "Existing bug",
                    "description": "Already recorded",
                    "failure_signature": "existing-sig",
                    "severity": "error",
                    "status": "open",
                    "source_loop": 1,
                }
            ],
            "patches": [],
            "check_results": [],
            "acceptance": ["Works"],
        }

    def test_server_registers_record_review_bugs(self) -> None:
        self.assertIn("deepseek.record_review_bugs", server.TOOLS)
        self.assertIn(
            "inputSchema",
            server.TOOLS["deepseek.record_review_bugs"]["schema"],
        )

    def test_records_review_bug_by_exact_artifact_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "repo-hash" / "thread-A" / "run-A"
            artifact_dir.mkdir(parents=True)
            state_path = artifact_dir / "state.json"
            state_path.write_text(json.dumps(self._state()), encoding="utf-8")
            (artifact_dir / "task.md").write_text("Build the preview feature", encoding="utf-8")

            result = record_review_bugs.handle_record_review_bugs({
                "artifact_dir": str(artifact_dir),
                "bugs": [{
                    "title": "Preview patch misses validation",
                    "description": "Codex review found the generated patch accepts empty names.",
                    "severity": "warning",
                }],
            })
            saved = json.loads(state_path.read_text(encoding="utf-8"))

        self.assertEqual(result["recorded_count"], 1)
        self.assertEqual(result["skipped_count"], 0)
        self.assertEqual(saved["status"], "reviewing")
        self.assertEqual(saved["open_bugs"][-1]["id"], "bug-4")
        self.assertEqual(saved["open_bugs"][-1]["severity"], "warning")
        self.assertEqual(saved["open_bugs"][-1]["source_loop"], 2)
        self.assertIn("resume forward_development_loop", result["summary"]["next_action"])
        self.assertEqual(result["resume_arguments"]["task"], "Build the preview feature")
        self.assertEqual(result["resume_arguments"]["artifact_dir"], str(artifact_dir.resolve()))
        self.assertTrue(result["resume_arguments"]["resume"])
        self.assertTrue(result["resume_arguments"]["dry_run"])
        self.assertFalse(result["apply_arguments"]["dry_run"])
        self.assertIn("bugs_md", result["artifacts"])

    def test_resume_arguments_can_use_explicit_task_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "repo-hash" / "thread-A" / "run-A"
            artifact_dir.mkdir(parents=True)
            state_path = artifact_dir / "state.json"
            state_path.write_text(json.dumps(self._state()), encoding="utf-8")

            result = record_review_bugs.handle_record_review_bugs({
                "artifact_dir": str(artifact_dir),
                "task": "Explicit resume task",
                "max_loops": 2,
                "timeout_seconds": 60,
                "bugs": [{"title": "Bug"}],
            })

        self.assertEqual(result["resume_arguments"]["task"], "Explicit resume task")
        self.assertEqual(result["resume_arguments"]["max_loops"], 2)
        self.assertEqual(result["resume_arguments"]["timeout_seconds"], 60)

    def test_dedupes_existing_open_bug_by_signature(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "repo-hash" / "thread-A" / "run-A"
            artifact_dir.mkdir(parents=True)
            state_path = artifact_dir / "state.json"
            state_path.write_text(json.dumps(self._state()), encoding="utf-8")

            result = record_review_bugs.handle_record_review_bugs({
                "artifact_dir": str(artifact_dir),
                "bugs": [{
                    "title": "Existing bug with new wording",
                    "description": "Already recorded",
                    "failure_signature": "existing-sig",
                }],
            })
            saved = json.loads(state_path.read_text(encoding="utf-8"))

        self.assertEqual(result["recorded_count"], 0)
        self.assertEqual(result["skipped_count"], 1)
        self.assertEqual(len(saved["open_bugs"]), 1)

    def test_can_disable_dedupe(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "repo-hash" / "thread-A" / "run-A"
            artifact_dir.mkdir(parents=True)
            state_path = artifact_dir / "state.json"
            state_path.write_text(json.dumps(self._state()), encoding="utf-8")

            result = record_review_bugs.handle_record_review_bugs({
                "artifact_dir": str(artifact_dir),
                "dedupe": False,
                "bugs": [{
                    "title": "Existing bug with new wording",
                    "description": "Already recorded",
                    "failure_signature": "existing-sig",
                }],
            })
            saved = json.loads(state_path.read_text(encoding="utf-8"))

        self.assertEqual(result["recorded_count"], 1)
        self.assertEqual(len(saved["open_bugs"]), 2)

    def test_requires_existing_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "repo-hash" / "thread-A" / "run-A"
            artifact_dir.mkdir(parents=True)

            with self.assertRaises(FileNotFoundError):
                record_review_bugs.handle_record_review_bugs({
                    "artifact_dir": str(artifact_dir),
                    "bugs": [{"title": "Bug"}],
                })

    def test_rejects_empty_bug_list(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "repo-hash" / "thread-A" / "run-A"
            artifact_dir.mkdir(parents=True)
            (artifact_dir / "state.json").write_text(
                json.dumps(self._state()), encoding="utf-8"
            )

            with self.assertRaises(ValueError):
                record_review_bugs.handle_record_review_bugs({
                    "artifact_dir": str(artifact_dir),
                    "bugs": [],
                })


if __name__ == "__main__":
    unittest.main()
