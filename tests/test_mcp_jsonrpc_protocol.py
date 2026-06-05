"""Protocol-level smoke tests for the deepseek-forge MCP server."""

from __future__ import annotations

import io
import hashlib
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

import server  # noqa: E402


class TestMcpJsonRpcProtocol(unittest.TestCase):
    """Verify Codex App-facing JSON-RPC methods expose the loop tools."""

    def _request(self, payload: dict) -> dict:
        stdout = io.StringIO()
        with patch.object(server.sys, "stdout", stdout):
            server.handle_request(payload)
        output = stdout.getvalue().strip()
        self.assertTrue(output, "server did not write a JSON-RPC response")
        return json.loads(output)

    def _state(self) -> dict:
        return {
            "status": "preview_ready",
            "run_id": "run-protocol",
            "thread_id": "thread-protocol",
            "repo_root": "",
            "base_sha": "",
            "loop_index": 1,
            "todos": [{
                "id": "todo-1",
                "title": "Preview todo",
                "description": "",
                "files": [],
                "status": "preview",
            }],
            "open_bugs": [],
            "patches": [],
            "check_results": [],
            "failure_signatures": [],
            "acceptance": ["Works"],
            "plan": "",
            "plan_source": "codex_seeded",
            "max_loops": 5,
            "max_parallel_agents": 3,
        }

    def test_initialize_returns_server_identity(self) -> None:
        response = self._request({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {},
        })

        self.assertEqual(response["id"], 1)
        self.assertEqual(response["result"]["serverInfo"]["name"], "deepseek-forge-mcp")
        self.assertEqual(response["result"]["serverInfo"]["version"], "0.3.0")
        self.assertIn("tools", response["result"]["capabilities"])

    def test_tools_list_exposes_codex_deepseek_loop_tools(self) -> None:
        response = self._request({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/list",
            "params": {},
        })
        tools = {tool["name"]: tool for tool in response["result"]["tools"]}

        expected = {
            "deepseek.forward_development_loop",
            "deepseek.loop_status",
            "deepseek.record_review_bugs",
            "deepseek.health_check",
            "deepseek.fix_open_bugs",
            "deepseek.review_candidate_patch",
        }
        self.assertTrue(expected.issubset(tools), expected - set(tools))
        self.assertIn("inputSchema", tools["deepseek.record_review_bugs"])
        self.assertIn("description", tools["deepseek.forward_development_loop"])

    def test_tools_call_record_review_bugs_updates_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "repo-hash" / "thread-protocol" / "run-protocol"
            artifact_dir.mkdir(parents=True)
            state_path = artifact_dir / "state.json"
            state_path.write_text(json.dumps(self._state()), encoding="utf-8")

            response = self._request({
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "deepseek.record_review_bugs",
                    "arguments": {
                        "artifact_dir": str(artifact_dir),
                        "bugs": [{
                            "title": "Codex found a missing assertion",
                            "description": "The preview patch does not test the failure path.",
                        }],
                    },
                },
            })
            result_text = response["result"]["content"][0]["text"]
            result = json.loads(result_text)
            saved = json.loads(state_path.read_text(encoding="utf-8"))

        self.assertEqual(result["recorded_count"], 1)
        self.assertEqual(saved["open_bugs"][0]["title"], "Codex found a missing assertion")
        self.assertIn("resume forward_development_loop", result["summary"]["next_action"])
        self.assertTrue(result["resume_arguments"]["resume"])

    def test_unknown_tool_returns_jsonrpc_error(self) -> None:
        response = self._request({
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "deepseek.nope", "arguments": {}},
        })

        self.assertEqual(response["error"]["code"], -32601)
        self.assertIn("Tool not found", response["error"]["message"])


class TestMcpServerSubprocess(unittest.TestCase):
    """Verify the stdio server path used by Codex App works end to end."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.repo_root = Path(__file__).resolve().parent.parent
        cls.plugin_dir = cls.repo_root / "plugins" / "deepseek-forge"
        cls.server_path = cls.plugin_dir / "mcp" / "deepseek-mcp" / "server.py"

    def _start_server(self) -> subprocess.Popen:
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return subprocess.Popen(
            [sys.executable, str(self.server_path)],
            cwd=self.plugin_dir,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def _rpc(self, proc: subprocess.Popen, payload: dict) -> dict:
        assert proc.stdin is not None
        assert proc.stdout is not None
        proc.stdin.write(json.dumps(payload) + "\n")
        proc.stdin.flush()
        line = proc.stdout.readline()
        self.assertTrue(line, "server returned no stdout response")
        return json.loads(line)

    def _stop_server(self, proc: subprocess.Popen) -> None:
        if proc.stdin:
            proc.stdin.close()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        stderr = proc.stderr.read() if proc.stderr else ""
        if proc.stdout:
            proc.stdout.close()
        if proc.stderr:
            proc.stderr.close()
        self.assertEqual(proc.returncode, 0, stderr)

    def _state(self) -> dict:
        return {
            "status": "preview_ready",
            "run_id": "run-stdio",
            "thread_id": "thread-stdio",
            "repo_root": "",
            "base_sha": "",
            "loop_index": 1,
            "todos": [{
                "id": "todo-1",
                "title": "Preview todo",
                "description": "",
                "files": [],
                "status": "preview",
            }],
            "open_bugs": [],
            "patches": [],
            "check_results": [],
            "failure_signatures": [],
            "acceptance": ["Works"],
            "plan": "",
            "plan_source": "codex_seeded",
            "max_loops": 5,
            "max_parallel_agents": 3,
        }

    def test_stdio_tools_list_exposes_loop_tools(self) -> None:
        proc = self._start_server()
        try:
            response = self._rpc(proc, {
                "jsonrpc": "2.0",
                "id": 10,
                "method": "tools/list",
                "params": {},
            })
        finally:
            self._stop_server(proc)

        names = {tool["name"] for tool in response["result"]["tools"]}
        self.assertIn("deepseek.forward_development_loop", names)
        self.assertIn("deepseek.record_review_bugs", names)
        self.assertIn("deepseek.loop_status", names)

    def test_stdio_tools_call_records_review_bug(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            artifact_dir = Path(tmpdir) / "repo-hash" / "thread-stdio" / "run-stdio"
            artifact_dir.mkdir(parents=True)
            state_path = artifact_dir / "state.json"
            state_path.write_text(json.dumps(self._state()), encoding="utf-8")
            (artifact_dir / "task.md").write_text("Review subprocess preview", encoding="utf-8")

            proc = self._start_server()
            try:
                response = self._rpc(proc, {
                    "jsonrpc": "2.0",
                    "id": 11,
                    "method": "tools/call",
                    "params": {
                        "name": "deepseek.record_review_bugs",
                        "arguments": {
                            "artifact_dir": str(artifact_dir),
                            "bugs": [{
                                "title": "Subprocess smoke bug",
                                "description": "Codex review finding persisted over stdio.",
                            }],
                        },
                    },
                })
            finally:
                self._stop_server(proc)

            result = json.loads(response["result"]["content"][0]["text"])
            saved = json.loads(state_path.read_text(encoding="utf-8"))

        self.assertEqual(result["recorded_count"], 1)
        self.assertEqual(saved["open_bugs"][0]["title"], "Subprocess smoke bug")
        self.assertIn("resume forward_development_loop", result["summary"]["next_action"])
        self.assertEqual(result["resume_arguments"]["task"], "Review subprocess preview")

    def test_stdio_forward_loop_resumes_completed_state_without_api_call(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            repo_hash = hashlib.sha256(str(self.repo_root.resolve()).encode()).hexdigest()[:12]
            artifact_dir = Path(tmpdir) / repo_hash / "thread-stdio" / "run-stdio"
            artifact_dir.mkdir(parents=True)
            state = self._state()
            state["status"] = "done"
            state["todos"][0]["status"] = "done"
            state_path = artifact_dir / "state.json"
            state_path.write_text(json.dumps(state), encoding="utf-8")
            (artifact_dir / "task.md").write_text("Resume completed run", encoding="utf-8")

            proc = self._start_server()
            try:
                response = self._rpc(proc, {
                    "jsonrpc": "2.0",
                    "id": 12,
                    "method": "tools/call",
                    "params": {
                        "name": "deepseek.forward_development_loop",
                        "arguments": {
                            "task": "Resume completed run",
                            "artifact_dir": str(artifact_dir),
                            "resume": True,
                            "dry_run": True,
                            "timeout_seconds": 30,
                        },
                    },
                })
            finally:
                self._stop_server(proc)

            result = json.loads(response["result"]["content"][0]["text"])
            saved = json.loads(state_path.read_text(encoding="utf-8"))

        self.assertEqual(result["returncode"], 0)
        self.assertEqual(result["status"], "done")
        self.assertEqual(result["next_action"], "complete")
        self.assertEqual(result["summary"]["todo_counts"]["done"], 1)
        self.assertEqual(result["resume_arguments"]["artifact_dir"], str(artifact_dir.resolve()))
        self.assertTrue(result["resume_arguments"]["resume"])
        self.assertEqual(saved["status"], "done")
        self.assertIn("already done", result["stdout_tail"])


if __name__ == "__main__":
    unittest.main()
