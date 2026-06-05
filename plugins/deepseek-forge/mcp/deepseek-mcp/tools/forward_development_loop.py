"""Tool: deepseek.forward_development_loop — Run the Codex-regulated dev loop."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from . import config
from .loop_status import _summary


FORWARD_DEVELOPMENT_LOOP_SCHEMA = {
    "description": (
        "Run the local forward development loop. Codex remains the executor; "
        "DeepSeek expands plans, generates patches, reviews patches, and fixes "
        "bugs through dev_loop.py. Dry-run preview is enabled by default."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "task": {
                "type": "string",
                "description": "Feature, bug fix, or text-editing task to implement.",
            },
            "context": {
                "type": "string",
                "description": "Optional pre-collected repository context.",
                "default": "",
            },
            "model": {
                "type": "string",
                "description": "Optional DeepSeek model override.",
            },
            "acceptance": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Optional Codex-authored acceptance criteria. Provide with "
                    "todos to skip DeepSeek plan expansion."
                ),
            },
            "plan": {
                "type": "string",
                "description": "Optional Codex-authored implementation plan Markdown.",
            },
            "todos": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string"},
                        "title": {"type": "string"},
                        "description": {"type": "string"},
                        "files": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                    },
                    "required": ["title"],
                },
                "description": (
                    "Optional Codex-authored todo list. Provide with acceptance "
                    "to skip DeepSeek plan expansion."
                ),
            },
            "artifact_base": {
                "type": "string",
                "description": (
                    "Optional artifact base directory. Isolation subdirectories "
                    "are still appended by dev_loop.py."
                ),
            },
            "artifact_dir": {
                "type": "string",
                "description": (
                    "Exact artifact directory from a previous result. Use this "
                    "with resume=true to continue the same run."
                ),
            },
            "thread_id": {
                "type": "string",
                "description": "Optional artifact thread namespace override.",
            },
            "run_id": {
                "type": "string",
                "description": "Optional artifact run-id override for stable resume.",
            },
            "max_loops": {
                "type": "integer",
                "description": "Optional maximum loop iterations.",
                "minimum": 1,
                "maximum": 20,
            },
            "resume": {
                "type": "boolean",
                "description": "Resume from the existing state.json in the artifact directory.",
                "default": False,
            },
            "dry_run": {
                "type": "boolean",
                "description": (
                    "Generate, review, and validate patches without applying them. "
                    "Defaults to true for MCP safety."
                ),
                "default": True,
            },
            "timeout_seconds": {
                "type": "integer",
                "description": "Subprocess timeout for dev_loop.py.",
                "minimum": 30,
                "maximum": 7200,
                "default": 3600,
            },
        },
        "required": ["task"],
    },
}


def _sanitize_path_component(value: str) -> str:
    sanitized = re.sub(r"[^A-Za-z0-9_.-]+", "-", value.strip())
    sanitized = sanitized.strip(".-")
    return sanitized or "run"


def _tail(text: str, limit: int = 4000) -> str:
    if len(text) <= limit:
        return text
    return text[-limit:]


def _tool_paths() -> tuple[Path, Path]:
    tool_path = Path(__file__).resolve()
    plugin_root = tool_path.parents[3]
    skill_root = plugin_root / "skills" / "deepseek-forge"
    script_path = skill_root / "scripts" / "dev_loop.py"
    if not script_path.is_file():
        raise FileNotFoundError(f"dev_loop.py not found: {script_path}")
    return skill_root, script_path


def _prepare_env(arguments: dict) -> tuple[dict[str, str], Path]:
    env = os.environ.copy()

    exact_artifact_dir = None
    if arguments.get("artifact_dir"):
        exact_artifact_dir = Path(arguments["artifact_dir"]).expanduser().resolve()
        if len(exact_artifact_dir.parts) < 4:
            raise ValueError("artifact_dir must include base/repo_hash/thread_id/run_id components")
        env["DEEPSEEK_FORGE_ARTIFACT_DIR"] = str(exact_artifact_dir.parents[2])
        env["CODEX_THREAD_ID"] = exact_artifact_dir.parent.name
        env["DEEPSEEK_FORGE_RUN_ID"] = exact_artifact_dir.name

    if arguments.get("artifact_base"):
        if exact_artifact_dir is not None:
            raise ValueError("artifact_base and artifact_dir cannot be used together")
        env["DEEPSEEK_FORGE_ARTIFACT_DIR"] = str(Path(arguments["artifact_base"]).expanduser())

    if arguments.get("thread_id"):
        if exact_artifact_dir is not None:
            raise ValueError("thread_id cannot be used with artifact_dir")
        env["CODEX_THREAD_ID"] = _sanitize_path_component(arguments["thread_id"])

    if arguments.get("run_id"):
        if exact_artifact_dir is not None:
            raise ValueError("run_id cannot be used with artifact_dir")
        env["DEEPSEEK_FORGE_RUN_ID"] = _sanitize_path_component(arguments["run_id"])

    env.setdefault("CODEX_THREAD_ID", f"mcp-{os.getpid()}")
    env.setdefault(
        "DEEPSEEK_FORGE_RUN_ID",
        _sanitize_path_component(f"mcp-{int(time.time())}"),
    )

    dry_run = arguments.get("dry_run", True)
    env["DEEPSEEK_FORGE_DRY_RUN"] = "1" if dry_run else "0"

    if arguments.get("max_loops") is not None:
        max_loops = int(arguments["max_loops"])
        if max_loops < 1 or max_loops > 20:
            raise ValueError("max_loops must be between 1 and 20")
        env["DEEPSEEK_FORGE_MAX_LOOPS"] = str(max_loops)

    if exact_artifact_dir is not None:
        artifact_dir = exact_artifact_dir
        artifact_dir.mkdir(parents=True, exist_ok=True)
        return env, artifact_dir

    repo_local = env.get("DEEPSEEK_FORGE_REPO_LOCAL_ARTIFACTS", "false")
    if repo_local.lower() in ("true", "1"):
        root = config._find_git_root() or Path.cwd().resolve()
        base = root / ".deepseek-forge"
    elif env.get("DEEPSEEK_FORGE_ARTIFACT_DIR"):
        base = Path(env["DEEPSEEK_FORGE_ARTIFACT_DIR"]).expanduser().resolve()
    else:
        base = Path("/tmp/deepseek-forge")

    artifact_dir = (
        base
        / config._repo_hash()
        / env["CODEX_THREAD_ID"]
        / env["DEEPSEEK_FORGE_RUN_ID"]
    )
    artifact_dir.mkdir(parents=True, exist_ok=True)
    return env, artifact_dir


def _artifact_paths(artifact_dir: Path) -> dict[str, str]:
    names = [
        "state.json",
        "acceptance.md",
        "plan.md",
        "todo.md",
        "bugs.md",
        "task.md",
        "context.md",
        "seed_acceptance.json",
        "seed_plan.md",
        "seed_todos.json",
    ]
    return {
        name.replace(".", "_"): str(artifact_dir / name)
        for name in names
        if (artifact_dir / name).exists()
    }


def _load_state(state_path: Path) -> dict:
    if not state_path.is_file():
        return {}
    return json.loads(state_path.read_text(encoding="utf-8"))


def _load_state_summary(state_path: Path) -> dict:
    state = _load_state(state_path)
    if not state:
        return {}
    return {
        "status": state.get("status", ""),
        "run_id": state.get("run_id", ""),
        "thread_id": state.get("thread_id", ""),
        "loop_index": state.get("loop_index", 0),
        "plan_source": state.get("plan_source", "unknown"),
        "todos": state.get("todos", []),
        "open_bugs": state.get("open_bugs", []),
        "patches": state.get("patches", []),
        "check_results": state.get("check_results", []),
        "acceptance": state.get("acceptance", []),
    }


def _resume_arguments(
    *,
    task: str,
    artifact_dir: Path,
    dry_run: bool,
    arguments: dict,
) -> dict:
    """Return safe arguments Codex can reuse to resume this loop."""
    args = {
        "task": task,
        "artifact_dir": str(artifact_dir),
        "resume": True,
        "dry_run": dry_run,
    }
    for key in ("model", "max_loops", "timeout_seconds"):
        if key in arguments:
            args[key] = arguments[key]
    return args


def handle_forward_development_loop(arguments: dict) -> dict:
    task = arguments["task"].strip()
    if not task:
        raise ValueError("task must not be empty")

    context = arguments.get("context", "")
    dry_run = arguments.get("dry_run", True)
    timeout_seconds = int(arguments.get("timeout_seconds", 3600))
    if timeout_seconds < 30 or timeout_seconds > 7200:
        raise ValueError("timeout_seconds must be between 30 and 7200")

    skill_root, script_path = _tool_paths()
    env, artifact_dir = _prepare_env(arguments)
    env["DEEPSEEK_FORGE_HOME"] = str(skill_root)

    task_path = artifact_dir / "task.md"
    task_path.write_text(task, encoding="utf-8")

    cmd = [sys.executable or "python3", str(script_path), "--task", str(task_path)]

    if context:
        context_path = artifact_dir / "context.md"
        context_path.write_text(context, encoding="utf-8")
        cmd.extend(["--context", str(context_path)])

    if arguments.get("model"):
        cmd.extend(["--model", arguments["model"]])

    has_seed_plan = any(key in arguments for key in ("acceptance", "plan", "todos"))
    if has_seed_plan:
        acceptance = arguments.get("acceptance")
        todos = arguments.get("todos")
        if not acceptance or not todos:
            raise ValueError("acceptance and todos are required for Codex-seeded planning")
        acceptance_path = artifact_dir / "seed_acceptance.json"
        todos_path = artifact_dir / "seed_todos.json"
        plan_path = artifact_dir / "seed_plan.md"
        acceptance_path.write_text(json.dumps(acceptance, indent=2), encoding="utf-8")
        todos_path.write_text(json.dumps(todos, indent=2), encoding="utf-8")
        plan_path.write_text(arguments.get("plan", ""), encoding="utf-8")
        cmd.extend([
            "--acceptance", str(acceptance_path),
            "--todos", str(todos_path),
            "--plan", str(plan_path),
        ])

    if arguments.get("artifact_base"):
        cmd.extend(["--output-dir", env["DEEPSEEK_FORGE_ARTIFACT_DIR"]])

    if arguments.get("artifact_dir"):
        cmd.extend(["--output-dir", env["DEEPSEEK_FORGE_ARTIFACT_DIR"]])

    if arguments.get("max_loops") is not None:
        cmd.extend(["--max-loops", str(int(arguments["max_loops"]))])

    if arguments.get("resume", False):
        cmd.append("--resume")

    if dry_run:
        cmd.append("--dry-run")

    result = subprocess.run(
        cmd,
        cwd=Path.cwd(),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout_seconds,
        check=False,
    )

    state_path = artifact_dir / "state.json"
    state = _load_state(state_path)
    state_summary = _load_state_summary(state_path)
    summary = _summary(state) if state else {}
    resume_arguments = _resume_arguments(
        task=task,
        artifact_dir=artifact_dir,
        dry_run=dry_run,
        arguments=arguments,
    )
    apply_arguments = {
        **resume_arguments,
        "dry_run": False,
    }

    return {
        "returncode": result.returncode,
        "status": state_summary.get("status", "failed" if result.returncode else ""),
        "dry_run": dry_run,
        "artifact_dir": str(artifact_dir),
        "artifacts": _artifact_paths(artifact_dir),
        "state": state_summary,
        "summary": summary,
        "next_action": summary.get("next_action", ""),
        "resume_arguments": resume_arguments,
        "apply_arguments": apply_arguments,
        "stdout_tail": _tail(result.stdout),
        "stderr_tail": _tail(result.stderr),
    }
