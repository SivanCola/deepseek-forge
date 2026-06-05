"""Tool: deepseek.health_check — Local plugin readiness diagnostics."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from . import config


HEALTH_CHECK_SCHEMA = {
    "description": (
        "Check local deepseek-forge plugin readiness without calling the DeepSeek API. "
        "Reports missing env, script/template path problems, and artifact writeability."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "check_templates": {
                "type": "boolean",
                "description": "Verify required prompt templates are readable.",
                "default": True,
            },
            "check_artifact_write": {
                "type": "boolean",
                "description": "Verify the artifact directory is writable.",
                "default": True,
            },
        },
    },
}


REQUIRED_TEMPLATES = [
    "implement_patch",
    "implement_text_patch",
    "fix_tests",
    "review_patch",
    "review_text_patch",
    "expand_plan",
    "implement_todo",
    "review_candidate_patch",
    "write_tests_for_todo",
    "fix_open_bugs",
    "final_acceptance_review",
]

REQUIRED_SCRIPTS = [
    "apply_patch_safe.py",
    "collect_context.py",
    "deepseek_worker.py",
    "dev_loop.py",
    "forge_config.py",
    "run_checks.sh",
    "state.py",
    "task_classifier.py",
]


def _add(checks: list[dict], name: str, status: str, detail: str) -> None:
    checks.append({"name": name, "status": status, "detail": detail})


def _paths() -> tuple[Path, Path, Path]:
    tool_path = Path(__file__).resolve()
    plugin_root = tool_path.parents[3]
    skill_root = plugin_root / "skills" / "deepseek-forge"
    scripts_dir = skill_root / "scripts"
    return plugin_root, skill_root, scripts_dir


def _check_templates(checks: list[dict]) -> list[str]:
    missing: list[str] = []
    for template_name in REQUIRED_TEMPLATES:
        try:
            config.read_template(template_name)
        except Exception as exc:  # pragma: no cover - detail matters more than type
            missing.append(template_name)
            _add(checks, f"template:{template_name}", "fail", str(exc))
    if not missing:
        _add(checks, "templates", "pass", f"{len(REQUIRED_TEMPLATES)} templates readable")
    return missing


def _check_scripts(checks: list[dict], scripts_dir: Path) -> list[str]:
    missing: list[str] = []
    for script_name in REQUIRED_SCRIPTS:
        if not (scripts_dir / script_name).is_file():
            missing.append(script_name)
    if missing:
        _add(checks, "scripts", "fail", "Missing scripts: " + ", ".join(missing))
    else:
        _add(checks, "scripts", "pass", f"{len(REQUIRED_SCRIPTS)} scripts present")
    return missing


def _check_artifact_write(checks: list[dict]) -> tuple[str, bool]:
    artifact_dir = config.get_artifact_dir()
    try:
        artifact_dir.mkdir(parents=True, exist_ok=True)
        probe = artifact_dir / ".health_check"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
    except Exception as exc:
        _add(checks, "artifact_write", "fail", str(exc))
        return str(artifact_dir), False
    _add(checks, "artifact_write", "pass", str(artifact_dir))
    return str(artifact_dir), True


def handle_health_check(arguments: dict) -> dict:
    checks: list[dict] = []
    plugin_root, skill_root, scripts_dir = _paths()

    api_key_configured = bool(os.environ.get("DEEPSEEK_API_KEY", "").strip())
    if api_key_configured:
        _add(checks, "api_key", "pass", "DEEPSEEK_API_KEY is configured")
    else:
        _add(checks, "api_key", "fail", "DEEPSEEK_API_KEY is not set")

    model = config._env_str("DEEPSEEK_MODEL", "deepseek-v4-pro")
    raw_effort = config._env_str("DEEPSEEK_REASONING_EFFORT", "max")
    try:
        reasoning_effort = config._normalize_reasoning_effort(raw_effort)
        _add(checks, "reasoning_effort", "pass", reasoning_effort)
    except ValueError as exc:
        reasoning_effort = raw_effort
        _add(checks, "reasoning_effort", "fail", str(exc))

    enable_1m_context = config._env_bool("DEEPSEEK_ENABLE_1M_CONTEXT", True)
    dry_run_env = config._env_bool("DEEPSEEK_FORGE_DRY_RUN", False)

    missing_scripts = _check_scripts(checks, scripts_dir)
    missing_templates: list[str] = []
    if arguments.get("check_templates", True):
        missing_templates = _check_templates(checks)

    artifact_dir = str(config.get_artifact_dir())
    artifact_writable = None
    if arguments.get("check_artifact_write", True):
        artifact_dir, artifact_writable = _check_artifact_write(checks)

    failed = [check for check in checks if check["status"] == "fail"]

    return {
        "ok": not failed,
        "server": "deepseek-forge-mcp",
        "python": sys.version.split()[0],
        "cwd": str(Path.cwd()),
        "config": {
            "api_key_configured": api_key_configured,
            "model": model,
            "reasoning_effort": reasoning_effort,
            "enable_1m_context": enable_1m_context,
            "dry_run_env": dry_run_env,
            "artifact_dir": artifact_dir,
            "artifact_writable": artifact_writable,
        },
        "paths": {
            "plugin_root": str(plugin_root),
            "skill_root": str(skill_root),
            "scripts_dir": str(scripts_dir),
        },
        "missing_scripts": missing_scripts,
        "missing_templates": missing_templates,
        "checks": checks,
    }
