"""Tool: deepseek.record_review_bugs — Append Codex review bugs to loop state."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .loop_status import _artifact_paths, _resolve_artifact_dir, _summary


RECORD_REVIEW_BUGS_SCHEMA = {
    "description": (
        "Record bugs found by Codex review into a saved forward-development "
        "state.json so a resumed loop can ask DeepSeek to fix them."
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
            "bugs": {
                "type": "array",
                "description": "Review bugs to append to state.json.",
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "description": {"type": "string"},
                        "failure_signature": {"type": "string"},
                        "severity": {
                            "type": "string",
                            "description": "error or warning.",
                            "default": "error",
                        },
                        "source_loop": {"type": "integer"},
                    },
                    "required": ["title"],
                },
            },
            "task": {
                "type": "string",
                "description": (
                    "Optional task text to include in resume arguments when "
                    "artifact task.md is not available."
                ),
            },
            "dedupe": {
                "type": "boolean",
                "description": "Skip existing open bugs with the same signature or title/description.",
                "default": True,
            },
        },
        "required": ["bugs"],
    },
}


def _stable_signature(title: str, description: str) -> str:
    raw = f"{title}|{description}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _next_bug_id(open_bugs: list[dict[str, Any]]) -> str:
    max_id = 0
    for bug in open_bugs:
        match = re.fullmatch(r"bug-(\d+)", str(bug.get("id", "")))
        if match:
            max_id = max(max_id, int(match.group(1)))
    return f"bug-{max_id + 1}"


def _normalize_severity(value: Any) -> str:
    severity = str(value or "error").strip().lower()
    if severity not in {"error", "warning"}:
        return "error"
    return severity


def _is_duplicate(existing: list[dict[str, Any]], candidate: dict[str, Any]) -> bool:
    signature = candidate["failure_signature"]
    key = (
        candidate["title"].strip().lower(),
        candidate["description"].strip().lower(),
    )
    for bug in existing:
        if bug.get("status", "open") != "open":
            continue
        if signature and bug.get("failure_signature") == signature:
            return True
        existing_key = (
            str(bug.get("title", "")).strip().lower(),
            str(bug.get("description", "")).strip().lower(),
        )
        if existing_key == key:
            return True
    return False


def _write_bugs_md(state: dict[str, Any], artifact_dir: Path) -> None:
    lines = ["# Open Bugs", ""]
    open_bugs = [
        bug for bug in state.get("open_bugs", []) if bug.get("status", "open") == "open"
    ]
    if not open_bugs:
        lines.append("No open bugs.")
    for bug in open_bugs:
        lines.append(f"## {bug.get('id', '?')}: {bug.get('title', '')}")
        lines.append(f"- Severity: {bug.get('severity', 'error')}")
        lines.append(f"- Status: {bug.get('status', 'open')}")
        if bug.get("description"):
            lines.append(f"- Description: {bug['description']}")
        if bug.get("failure_signature"):
            lines.append(f"- Signature: `{bug['failure_signature']}`")
        lines.append("")
    (artifact_dir / "bugs.md").write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _write_state(path: Path, state: dict[str, Any]) -> None:
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp_path.replace(path)


def _resume_task(arguments: dict, artifact_dir: Path) -> str:
    task = str(arguments.get("task", "")).strip()
    if task:
        return task
    task_path = artifact_dir / "task.md"
    if task_path.is_file():
        return task_path.read_text(encoding="utf-8", errors="replace").strip()
    return "Resume deepseek-forge review bug fixes"


def _resume_arguments(arguments: dict, artifact_dir: Path) -> dict:
    args = {
        "task": _resume_task(arguments, artifact_dir),
        "artifact_dir": str(artifact_dir),
        "resume": True,
        "dry_run": True,
    }
    for key in ("model", "max_loops", "timeout_seconds"):
        if key in arguments:
            args[key] = arguments[key]
    return args


def handle_record_review_bugs(arguments: dict) -> dict:
    artifact_dir = _resolve_artifact_dir(arguments)
    state_path = artifact_dir / "state.json"
    if not state_path.is_file():
        raise FileNotFoundError(f"state.json not found: {state_path}")

    raw_bugs = arguments.get("bugs") or []
    if not isinstance(raw_bugs, list) or not raw_bugs:
        raise ValueError("bugs must be a non-empty array")

    state = json.loads(state_path.read_text(encoding="utf-8"))
    existing = state.setdefault("open_bugs", [])
    if not isinstance(existing, list):
        raise ValueError("state.json open_bugs must be an array")

    loop_index = int(state.get("loop_index", 0) or 0)
    dedupe = bool(arguments.get("dedupe", True))
    recorded: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for i, raw in enumerate(raw_bugs):
        if not isinstance(raw, dict):
            raise ValueError(f"bugs[{i}] must be an object")
        title = str(raw.get("title", "")).strip()
        if not title:
            raise ValueError(f"bugs[{i}].title must not be empty")
        description = str(raw.get("description", "")).strip()
        signature = str(raw.get("failure_signature", "")).strip()
        if not signature:
            signature = _stable_signature(title, description)
        source_loop = int(raw.get("source_loop", loop_index) or 0)
        bug = {
            "id": _next_bug_id(existing),
            "title": title,
            "description": description,
            "failure_signature": signature,
            "severity": _normalize_severity(raw.get("severity")),
            "status": "open",
            "source_loop": source_loop,
        }
        if dedupe and _is_duplicate(existing, bug):
            skipped.append({
                "title": title,
                "description": description,
                "failure_signature": signature,
                "reason": "duplicate_open_bug",
            })
            continue
        existing.append(bug)
        recorded.append(bug)

    if recorded:
        state["status"] = "reviewing"
        _write_state(state_path, state)
        _write_bugs_md(state, artifact_dir)

    resume_arguments = _resume_arguments(arguments, artifact_dir)
    apply_arguments = {
        **resume_arguments,
        "dry_run": False,
    }

    return {
        "exists": True,
        "artifact_dir": str(artifact_dir),
        "state_path": str(state_path),
        "recorded_count": len(recorded),
        "skipped_count": len(skipped),
        "recorded_bugs": recorded,
        "skipped_bugs": skipped,
        "artifacts": _artifact_paths(artifact_dir),
        "summary": _summary(state),
        "resume_arguments": resume_arguments,
        "apply_arguments": apply_arguments,
    }
