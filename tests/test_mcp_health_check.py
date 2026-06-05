"""Tests for the MCP health-check tool."""

from __future__ import annotations

import os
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
from tools import health_check  # noqa: E402


class TestMcpHealthCheck(unittest.TestCase):
    """Verify local readiness diagnostics are safe and useful."""

    def setUp(self) -> None:
        self._saved = {
            key: os.environ.get(key)
            for key in (
                "DEEPSEEK_API_KEY",
                "DEEPSEEK_MODEL",
                "DEEPSEEK_REASONING_EFFORT",
                "DEEPSEEK_ENABLE_1M_CONTEXT",
                "DEEPSEEK_FORGE_ARTIFACT_DIR",
                "DEEPSEEK_FORGE_DRY_RUN",
                "CODEX_THREAD_ID",
                "DEEPSEEK_FORGE_RUN_ID",
            )
        }
        for key in self._saved:
            os.environ.pop(key, None)

    def tearDown(self) -> None:
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_server_registers_health_check_tool(self) -> None:
        self.assertIn("deepseek.health_check", server.TOOLS)
        self.assertIn("inputSchema", server.TOOLS["deepseek.health_check"]["schema"])

    def test_missing_api_key_is_reported_without_secret_value(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            os.environ["DEEPSEEK_FORGE_ARTIFACT_DIR"] = tmpdir
            result = health_check.handle_health_check({
                "check_templates": False,
                "check_artifact_write": False,
            })

        self.assertFalse(result["ok"])
        self.assertFalse(result["config"]["api_key_configured"])
        api_key_checks = [c for c in result["checks"] if c["name"] == "api_key"]
        self.assertEqual(api_key_checks[0]["status"], "fail")
        self.assertNotIn("sk-", str(result))

    def test_valid_local_configuration_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            os.environ["DEEPSEEK_API_KEY"] = "sk-test-secret"
            os.environ["DEEPSEEK_FORGE_ARTIFACT_DIR"] = tmpdir
            os.environ["CODEX_THREAD_ID"] = "health-thread"
            os.environ["DEEPSEEK_FORGE_RUN_ID"] = "health-run"
            result = health_check.handle_health_check({})

        self.assertTrue(result["ok"], result["checks"])
        self.assertTrue(result["config"]["api_key_configured"])
        self.assertEqual(result["config"]["model"], "deepseek-v4-pro")
        self.assertEqual(result["config"]["reasoning_effort"], "max")
        self.assertTrue(result["config"]["enable_1m_context"])
        self.assertTrue(result["config"]["artifact_writable"])
        self.assertEqual(result["missing_scripts"], [])
        self.assertEqual(result["missing_templates"], [])
        self.assertNotIn("sk-test-secret", str(result))

    def test_blank_optional_env_values_use_defaults(self) -> None:
        os.environ["DEEPSEEK_API_KEY"] = "sk-test"
        os.environ["DEEPSEEK_MODEL"] = ""
        os.environ["DEEPSEEK_REASONING_EFFORT"] = ""
        os.environ["DEEPSEEK_ENABLE_1M_CONTEXT"] = ""

        result = health_check.handle_health_check({
            "check_templates": False,
            "check_artifact_write": False,
        })

        self.assertTrue(result["ok"], result["checks"])
        self.assertEqual(result["config"]["model"], "deepseek-v4-pro")
        self.assertEqual(result["config"]["reasoning_effort"], "max")
        self.assertTrue(result["config"]["enable_1m_context"])

    def test_invalid_reasoning_effort_fails_health_check(self) -> None:
        os.environ["DEEPSEEK_API_KEY"] = "sk-test"
        os.environ["DEEPSEEK_REASONING_EFFORT"] = "turbo"

        result = health_check.handle_health_check({
            "check_templates": False,
            "check_artifact_write": False,
        })

        self.assertFalse(result["ok"])
        effort_checks = [
            c for c in result["checks"] if c["name"] == "reasoning_effort"
        ]
        self.assertEqual(effort_checks[0]["status"], "fail")
        self.assertIn("turbo", effort_checks[0]["detail"])

    def test_missing_script_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            plugin_root = Path(tmpdir) / "plugin"
            skill_root = plugin_root / "skills" / "deepseek-forge"
            scripts_dir = skill_root / "scripts"
            scripts_dir.mkdir(parents=True)
            os.environ["DEEPSEEK_API_KEY"] = "sk-test"

            with patch.object(
                health_check,
                "_paths",
                return_value=(plugin_root, skill_root, scripts_dir),
            ):
                result = health_check.handle_health_check({
                    "check_templates": False,
                    "check_artifact_write": False,
                })

        self.assertFalse(result["ok"])
        self.assertIn("apply_patch_safe.py", result["missing_scripts"])


if __name__ == "__main__":
    unittest.main()
