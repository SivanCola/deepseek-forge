"""Tool: deepseek.loop_status — Read forward-development loop state."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from . import config


LOOP_STATUS_SCHEMA = {
    "description": (
        "Read a deepseek-forge forward-development state.json without calling "
        "DeepSeek or running the loop."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "artifact_dir": {
                "type": "string",
                "description": "Exact artifact directory returned by a previous loop run.",
            },
            "artifact_base": {
                "type": "string",
                "description": "Artifact base directory used for the run.",
            },
            "thread_id": {
                "type": "string",
                "description": "Thread namespace used for the run.",
            },
            "run_id": {
                "type": "string",
                "description": "Run id used for the run.",
            },
            "include_state": {
                "type": "boolean",
                "description": "Include the full state.json payload.",
                "default": False,
            },
        },
    },
}


def _sanitize_path_component(value: str) -> str:
    sanitized = re.sub(r"[^A-Za-z0-9_.-]+", "-", value.strip())
    sanitized = sanitized.strip(".-")
    return sanitized or "run"


def _resolve_artifact_dir(arguments: dict) -> Path:
    if arguments.get("artifact_dir"):
        if any(arguments.get(k) for k in ("artifact_base", "thread_id", "run_id")):
            raise ValueError("artifact_dir cannot be combined with artifact_base, thread_id, or run_id")
        return Path(arguments["artifact_dir"]).expanduser().resolve()

    if not arguments.get("thread_id") or not arguments.get("run_id"):
        raise ValueError("Provide artifact_dir or both thread_id and run_id")

    if arguments.get("artifact_base"):
        base = Path(arguments["artifact_base"]).expanduser().resolve()
    else:
        env = os.environ.get("DEEPSEEK_FORGE_ARTIFACT_DIR")
        base = Path(env).expanduser().resolve() if env else Path("/tmp/deepseek-forge")

    return (
        base
        / config._repo_hash()
        / _sanitize_path_component(arguments["thread_id"])
        / _sanitize_path_component(arguments["run_id"])
    )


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


def _next_action(state: dict) -> str:
    status = state.get("status", "")
    todos = state.get("todos", [])
    open_bugs = [b for b in state.get("open_bugs", []) if b.get("status") == "open"]
    pending = [t for t in todos if t.get("status") in ("pending", "in_progress")]
    preview = [t for t in todos if t.get("status") == "preview"]

    if open_bugs:
        return "resume forward_development_loop to let DeepSeek generate fix patches"
    if status == "done":
        return "complete"
    if status == "preview_ready":
        return "review preview patches, then rerun forward_development_loop with dry_run=false if approved"
    if status == "failed":
        return "inspect bugs/check logs, adjust plan or rerun with fixes"
    if pending:
        return "resume forward_development_loop to continue pending todos"
    if preview:
        return "review preview patches before applying"
    return "inspect state and decide whether to resume or finish"


def _summary(state: dict) -> dict:
    todos = state.get("todos", [])
    bugs = state.get("open_bugs", [])
    patches = state.get("patches", [])
    checks = state.get("check_results", [])
    return {
        "status": state.get("status", ""),
        "run_id": state.get("run_id", ""),
        "thread_id": state.get("thread_id", ""),
        "loop_index": state.get("loop_index", 0),
        "plan_source": state.get("plan_source", "unknown"),
        "todo_counts": {
            "total": len(todos),
            "pending": sum(1 for t in todos if t.get("status") == "pending"),
            "in_progress": sum(1 for t in todos if t.get("status") == "in_progress"),
            "preview": sum(1 for t in todos if t.get("status") == "preview"),
            "done": sum(1 for t in todos if t.get("status") == "done"),
            "blocked": sum(1 for t in todos if t.get("status") == "blocked"),
        },
        "open_bug_count": sum(1 for b in bugs if b.get("status") == "open"),
        "patch_count": len(patches),
        "applied_patch_count": sum(1 for p in patches if p.get("applied")),
        "check_count": len(checks),
        "next_action": _next_action(state),
    }


def handle_loop_status(arguments: dict) -> dict:
    artifact_dir = _resolve_artifact_dir(arguments)
    state_path = artifact_dir / "state.json"
    artifacts = _artifact_paths(artifact_dir)

    if not state_path.is_file():
        return {
            "exists": False,
            "artifact_dir": str(artifact_dir),
            "state_path": str(state_path),
            "artifacts": artifacts,
            "summary": {},
        }

    state = json.loads(state_path.read_text(encoding="utf-8"))
    result = {
        "exists": True,
        "artifact_dir": str(artifact_dir),
        "state_path": str(state_path),
        "artifacts": artifacts,
        "summary": _summary(state),
    }
    if arguments.get("include_state", False):
        result["state"] = state
    return result
