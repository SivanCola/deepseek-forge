"""Tests for MCP text-template routing in implementation tools."""

from __future__ import annotations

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

from tools import implement, implement_todo, review_candidate_patch, review_patch  # noqa: E402


VALID_DIFF = (
    "--- a/README.md\n"
    "+++ b/README.md\n"
    "@@ -1,2 +1,2 @@\n"
    " # Title\n"
    "-old text\n"
    "+new text\n"
)


class TestMcpTextTemplateRouting(unittest.TestCase):
    """Verify MCP implementation tools choose the text-editing template."""

    def _fake_config(self) -> dict:
        return {
            "model": "deepseek-v4-pro",
            "reasoning_effort": "max",
            "endpoint": "https://api.deepseek.com/chat/completions",
            "api_key": "sk-test",
            "timeout": 30,
        }

    def test_implement_auto_uses_text_template_for_readme(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            output = str(Path(tmpdir) / "patch.diff")
            with patch.object(implement.config, "get_config", return_value=self._fake_config()), \
                 patch.object(implement.config, "read_template", return_value="TEXT TEMPLATE") as mock_template, \
                 patch.object(implement.config, "build_request_body", return_value={}), \
                 patch.object(implement.config, "call_api", return_value=VALID_DIFF), \
                 patch.object(implement.config, "extract_diff", return_value=VALID_DIFF), \
                 patch.object(implement.config, "validate_output_path", side_effect=lambda p: p), \
                 patch.object(implement.config, "ensure_output_dir"):
                result = implement.handle_implement({
                    "task": "Update README onboarding text",
                    "context": "# README.md\nold text",
                    "output": output,
                    "template": "auto",
                })

        mock_template.assert_called_once_with("implement_text_patch")
        self.assertEqual(result["template"], "implement_text_patch")

    def test_review_patch_auto_uses_text_review_template_for_readme(self):
        response = '{"approved": true, "findings": [], "summary": "ok"}'
        with patch.object(review_patch.config, "get_config", return_value=self._fake_config()), \
             patch.object(review_patch.config, "read_template", return_value="TEXT REVIEW") as mock_template, \
             patch.object(review_patch.config, "build_request_body", return_value={}), \
             patch.object(review_patch.config, "call_api", return_value=response):
            result = review_patch.handle_review_patch({
                "task": "Review README update",
                "patch": VALID_DIFF,
                "template": "auto",
            })

        mock_template.assert_called_once_with("review_text_patch")
        self.assertEqual(result["template"], "review_text_patch")

    def test_review_candidate_auto_uses_text_review_template_for_markdown_patch(self):
        response = {"approved": True, "findings": [], "summary": "ok"}
        with patch.object(review_candidate_patch.config, "get_config", return_value=self._fake_config()), \
             patch.object(review_candidate_patch.config, "read_template", return_value="TEXT REVIEW") as mock_template, \
             patch.object(review_candidate_patch.config, "build_request_body", return_value={}), \
             patch.object(review_candidate_patch.config, "call_api", return_value='{"approved": true, "findings": [], "summary": "ok"}'), \
             patch.object(review_candidate_patch.config, "extract_json", return_value=response):
            result = review_candidate_patch.handle_review_candidate_patch({
                "todo_id": "todo-docs",
                "todo_title": "Update setup docs",
                "todo_description": "Rewrite the setup text",
                "acceptance": ["Docs explain setup clearly"],
                "patch": VALID_DIFF,
                "context": "# README.md\nold text",
                "template": "auto",
            })

        mock_template.assert_called_once_with("review_text_patch")
        self.assertEqual(result["template"], "review_text_patch")

    def test_implement_todo_auto_uses_text_template_for_markdown_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            output = str(Path(tmpdir) / "patch.diff")
            with patch.object(implement_todo.config, "get_config", return_value=self._fake_config()), \
                 patch.object(implement_todo.config, "read_template", return_value="TEXT TEMPLATE") as mock_template, \
                 patch.object(implement_todo.config, "build_request_body", return_value={}), \
                 patch.object(implement_todo.config, "call_api", return_value=VALID_DIFF), \
                 patch.object(implement_todo.config, "extract_diff", return_value=VALID_DIFF), \
                 patch.object(implement_todo.config, "validate_output_path", side_effect=lambda p: p), \
                 patch.object(implement_todo.config, "ensure_output_dir"):
                result = implement_todo.handle_implement_todo({
                    "todo_id": "todo-docs",
                    "todo_title": "Update setup docs",
                    "todo_description": "Rewrite the setup text",
                    "todo_files": ["docs/setup.md"],
                    "acceptance": ["Docs explain setup clearly"],
                    "context": "# docs/setup.md\nold text",
                    "output": output,
                    "template": "auto",
                })

        mock_template.assert_called_once_with("implement_text_patch")
        self.assertEqual(result["template"], "implement_text_patch")


if __name__ == "__main__":
    unittest.main()
