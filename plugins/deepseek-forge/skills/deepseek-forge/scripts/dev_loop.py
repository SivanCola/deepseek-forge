#!/usr/bin/env python3
"""Forward development loop orchestrator for deepseek-forge.

Reads a task description (or existing ``plan.md`` / ``todo.md``), expands it
into acceptance criteria + plan + todos via DeepSeek, then iterates:

1. Implement pending todos (parallel sub-agents)
2. Review candidate patches
3. Apply patches safely (--check gate)
4. Run project checks
5. If checks fail: write bugs, fix, re-check
6. Final acceptance review

DeepSeek produces diffs and JSON reports.  Codex is the sole executor that
applies patches, runs checks, and judges bugs/acceptance.

Environment variables override defaults (see :mod:`forge_config`).

Usage::

    python3 dev_loop.py \\
        --task task.md \\
        --model deepseek-v4-pro \\
        [--output-dir /tmp/my-run] \\
        [--max-loops 5]

Uses only stdlib — no external dependencies.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

# Ensure sibling scripts are importable.
_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from forge_config import (
    get_artifact_dir,
    get_max_loops,
    get_max_parallel_agents,
    is_dry_run_enabled,
)
from state import (
    LoopState,
    TodoItem,
    BugItem,
    PatchRecord,
    CheckResult,
    create_state,
    save_state,
    load_state,
    get_pending_todos,
    get_open_bugs,
    add_bug,
    close_bug,
    mark_todo_status,
    all_todos_done,
    record_patch,
    should_stop_loop,
    should_split_todo,
    is_patch_too_large,
    has_failure_oscillation,
    record_failure,
    _failure_signature,
)


# ---------------------------------------------------------------------------
# DeepSeek API helpers (copied / adapted from deepseek_worker.py for standalone use)
# ---------------------------------------------------------------------------

def _resolve_template_path() -> Path:
    """Locate ``references/prompt_templates.md``."""
    from forge_config import get_forge_home
    path = get_forge_home() / "references" / "prompt_templates.md"
    if path.is_file():
        return path
    fallback = _SCRIPT_DIR.parent / "references" / "prompt_templates.md"
    return fallback


_TEMPLATE_PATH = _resolve_template_path()


def _read_template(template_name: str) -> str:
    """Extract a named template section from the templates file."""
    import re
    content = _TEMPLATE_PATH.read_text(encoding="utf-8", errors="replace")
    escaped = re.escape(template_name)
    heading_pat = re.compile(
        r"^#{2,4}\s+Template:\s+`?" + escaped + r"`?", re.MULTILINE
    )
    match = heading_pat.search(content)
    if match is None:
        raise ValueError(f"Template '{template_name}' not found")
    start = match.end()
    if start < len(content) and content[start] == "\n":
        start += 1
    next_heading = re.compile(r"^#{2,4}\s+Template:", re.MULTILINE)
    next_match = next_heading.search(content, start)
    end = next_match.start() if next_match else len(content)
    return content[start:end].strip()


def _call_deepseek(
    model: str,
    system_prompt: str,
    user_message: str,
    api_key: str | None = None,
    endpoint: str = "https://api.deepseek.com/chat/completions",
    temperature: float = 0.2,
    timeout: int = 180,
    reasoning_effort: str | None = None,
) -> str:
    """Call the DeepSeek API and return the assistant's text response."""
    import json as _json
    import urllib.error
    import urllib.request

    key = api_key or os.environ.get("DEEPSEEK_API_KEY", "")
    if not key:
        raise RuntimeError("DEEPSEEK_API_KEY not set")

    _REASONING_MODEL_PATTERNS = ("v4-pro", "reasoner")

    body_dict: dict = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
        "temperature": temperature,
    }

    if reasoning_effort and any(p in model for p in _REASONING_MODEL_PATTERNS):
        body_dict["reasoning_effort"] = reasoning_effort

    body = _json.dumps(body_dict).encode("utf-8")

    req = urllib.request.Request(
        endpoint,
        data=body,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = _json.loads(resp.read().decode("utf-8"))
            return data["choices"][0]["message"]["content"]
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"DeepSeek API HTTP {e.code}: {body[:500]}"
        )
    except (TimeoutError, OSError) as e:
        raise RuntimeError(f"DeepSeek API request failed: {e}")


# ---------------------------------------------------------------------------
# Diff extraction (from deepseek_worker.py)
# ---------------------------------------------------------------------------

def _extract_diff(response_text: str) -> str:
    """Extract and validate a unified diff from a model response."""
    lines = response_text.splitlines()

    # Remove markdown fences
    start_idx: int | None = None
    end_idx: int | None = None
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("```") and start_idx is None:
            start_idx = i
        elif stripped == "```" and start_idx is not None:
            end_idx = i
            break

    if start_idx is not None:
        raw = "\n".join(lines[start_idx + 1:end_idx]).strip() if end_idx is not None else "\n".join(lines[start_idx + 1:]).strip()
    else:
        raw = response_text.strip()

    raw_lines = raw.splitlines()

    first_diff = None
    for i, line in enumerate(raw_lines):
        if line.startswith("--- a/") or line.startswith("--- /dev/null"):
            first_diff = i
            break

    if first_diff is None:
        raise ValueError("Response contains no valid unified diff")

    def _is_diff_line(line: str) -> bool:
        if not line:
            return True
        return line[0] in ("+", "-", " ", "@", "\\")

    last_diff = first_diff
    for i in range(len(raw_lines) - 1, first_diff - 1, -1):
        if _is_diff_line(raw_lines[i]):
            last_diff = i
            break

    diff_lines = raw_lines[first_diff:last_diff + 1]
    result = "\n".join(diff_lines).strip()

    if not result or "--- " not in result:
        raise ValueError("Response contains no valid unified diff")

    return result


def _extract_json(response_text: str) -> dict:
    """Extract a JSON object from a model response (handles fences)."""
    text = response_text.strip()
    if text.startswith("```json"):
        text = text[len("```json"):].strip()
    elif text.startswith("```"):
        text = text[len("```"):].strip()
    if text.endswith("```"):
        text = text[:-3].strip()
    return json.loads(text)


def _is_text_patch_task(text: str, files: list[str] | None = None) -> bool:
    """Return True when a task/todo appears to edit repository text files."""
    combined = text.lower()
    if files:
        combined += "\n" + "\n".join(files).lower()
    patterns = [
        r"\bdocs?\b",
        r"\bdocumentation\b",
        r"\breadme\b",
        r"\bchangelog\b",
        r"\brelease notes?\b",
        r"\bcopywriting\b",
        r"\brewrite text\b",
        r"\bedit text\b",
        r"\bdraft text\b",
        r"\bmarkdown file\b",
        r"\.md\b",
        r"\.mdx\b",
        r"\.txt\b",
        r"\.rst\b",
        r"文档",
        r"文案",
        r"文本",
        r"发布说明",
    ]
    import re as _re
    return any(_re.search(pattern, combined) for pattern in patterns)


def _patch_touches_text_files(patch: str) -> bool:
    """Return True if a unified diff touches docs/text-like file paths."""
    files: list[str] = []
    for line in patch.splitlines():
        if line.startswith("--- a/") or line.startswith("+++ b/"):
            files.append(line[6:])
    return _is_text_patch_task("", files)


# ---------------------------------------------------------------------------
# Plan expansion
# ---------------------------------------------------------------------------

def expand_plan(
    task: str,
    context: str = "",
    model: str = "deepseek-v4-pro",
    reasoning_effort: str | None = None,
) -> dict:
    """Call DeepSeek to expand a task into acceptance criteria, plan, and todos."""
    template = _read_template("expand_plan")
    user = f"# Task\n\n{task}"
    if context:
        user += f"\n\n# Repository Context\n\n{context}"
    response = _call_deepseek(model, template, user, reasoning_effort=reasoning_effort)
    return _extract_json(response)


# ---------------------------------------------------------------------------
# Todo implementation (single)
# ---------------------------------------------------------------------------

def implement_todo(
    todo: TodoItem,
    acceptance: list[str],
    context: str,
    state_json: str = "",
    model: str = "deepseek-v4-pro",
    reasoning_effort: str | None = None,
) -> str:
    """Call DeepSeek to generate a patch for a single todo item."""
    todo_text = f"{todo.title}\n{todo.description}"
    template_name = "implement_text_patch" if _is_text_patch_task(todo_text, todo.files) else "implement_todo"
    template = _read_template(template_name)
    user = (
        f"# Acceptance Criteria\n\n" + "\n".join(f"- {a}" for a in acceptance) +
        f"\n\n# Todo Item\n\n"
        f"**ID:** {todo.id}\n"
        f"**Title:** {todo.title}\n"
        f"**Description:** {todo.description}\n"
        f"**Files:** {', '.join(todo.files)}\n"
        f"\n# Repository Context\n\n{context}"
    )
    if state_json:
        user += f"\n\n# Current State\n\n{state_json}"
    response = _call_deepseek(model, template, user, reasoning_effort=reasoning_effort)
    return _extract_diff(response)


# ---------------------------------------------------------------------------
# Review candidate patch
# ---------------------------------------------------------------------------

def review_candidate_patch(
    todo: TodoItem,
    acceptance: list[str],
    patch: str,
    context: str = "",
    model: str = "deepseek-v4-pro",
    reasoning_effort: str | None = None,
) -> dict:
    """Call DeepSeek to review a candidate implementation patch."""
    todo_text = f"{todo.title}\n{todo.description}"
    template_name = (
        "review_text_patch"
        if _is_text_patch_task(todo_text, todo.files) or _patch_touches_text_files(patch)
        else "review_candidate_patch"
    )
    template = _read_template(template_name)
    user = (
        f"# Todo Item\n\n"
        f"**ID:** {todo.id}\n**Title:** {todo.title}\n**Description:** {todo.description}\n"
        f"\n# Acceptance Criteria\n\n" + "\n".join(f"- {a}" for a in acceptance) +
        f"\n\n# Candidate Patch\n\n{patch}"
    )
    if context:
        user += f"\n\n# Repository Context\n\n{context}"
    response = _call_deepseek(model, template, user, reasoning_effort=reasoning_effort)
    return _extract_json(response)


# ---------------------------------------------------------------------------
# Write tests for todo
# ---------------------------------------------------------------------------

def write_tests_for_todo(
    todo: TodoItem,
    acceptance: list[str],
    implementation_patch: str,
    context: str = "",
    model: str = "deepseek-v4-pro",
    reasoning_effort: str | None = None,
) -> str:
    """Call DeepSeek to generate tests for a todo."""
    template = _read_template("write_tests_for_todo")
    user = (
        f"# Todo Item\n\n"
        f"**ID:** {todo.id}\n**Title:** {todo.title}\n**Description:** {todo.description}\n"
        f"\n# Acceptance Criteria\n\n" + "\n".join(f"- {a}" for a in acceptance) +
        f"\n\n# Implementation Patch\n\n{implementation_patch}"
    )
    if context:
        user += f"\n\n# Repository Context\n\n{context}"
    response = _call_deepseek(model, template, user, reasoning_effort=reasoning_effort)
    return _extract_diff(response)


# ---------------------------------------------------------------------------
# Fix open bugs
# ---------------------------------------------------------------------------

def fix_open_bugs(
    bugs: list[BugItem],
    acceptance: list[str],
    context: str,
    patch_history: str = "",
    model: str = "deepseek-v4-pro",
    reasoning_effort: str | None = None,
) -> str:
    """Call DeepSeek to generate a fix patch for open bugs."""
    template = _read_template("fix_open_bugs")
    bugs_text = "\n".join(
        f"- **{b.id}** [{b.severity}] {b.title}\n  {b.description}"
        for b in bugs
    )
    user = (
        f"# Open Bugs\n\n{bugs_text}\n\n"
        f"# Acceptance Criteria\n\n" + "\n".join(f"- {a}" for a in acceptance)
    )
    if context:
        user += f"\n\n# Repository Context\n\n{context}"
    if patch_history:
        user += f"\n\n# Patch History\n\n{patch_history}"
    response = _call_deepseek(model, template, user, reasoning_effort=reasoning_effort)
    return _extract_diff(response)


# ---------------------------------------------------------------------------
# Final acceptance review
# ---------------------------------------------------------------------------

def final_acceptance_review(
    acceptance: list[str],
    full_diff: str,
    check_log: str,
    model: str = "deepseek-v4-pro",
    reasoning_effort: str | None = None,
) -> dict:
    """Call DeepSeek for final acceptance assessment."""
    template = _read_template("final_acceptance_review")
    user = (
        f"# Acceptance Criteria\n\n" + "\n".join(f"- {a}" for a in acceptance) +
        f"\n\n# Full Implementation Diff\n\n{full_diff}\n\n"
        f"# Check Results\n\n{check_log}"
    )
    response = _call_deepseek(model, template, user, reasoning_effort=reasoning_effort)
    return _extract_json(response)


# ---------------------------------------------------------------------------
# Local script runners (Codex-executed operations)
# ---------------------------------------------------------------------------

def _apply_patch_check(patch_path: str) -> tuple[bool, str]:
    """Run ``apply_patch_safe.py --check``.  Returns (passed, output)."""
    script = _SCRIPT_DIR / "apply_patch_safe.py"
    try:
        result = subprocess.run(
            [sys.executable, str(script), "--patch", patch_path, "--check"],
            capture_output=True, text=True, timeout=60,
        )
        return result.returncode == 0, result.stdout + result.stderr
    except (subprocess.TimeoutExpired, OSError) as e:
        return False, str(e)


def _apply_patch(patch_path: str) -> tuple[bool, str]:
    """Run ``apply_patch_safe.py --apply``.  Returns (passed, output)."""
    script = _SCRIPT_DIR / "apply_patch_safe.py"
    try:
        result = subprocess.run(
            [sys.executable, str(script), "--patch", patch_path, "--apply"],
            capture_output=True, text=True, timeout=60,
        )
        return result.returncode == 0, result.stdout + result.stderr
    except (subprocess.TimeoutExpired, OSError) as e:
        return False, str(e)


def _run_checks(state: LoopState) -> tuple[bool, str]:
    """Run project checks and return (all_passed, output_log)."""
    check_script = _SCRIPT_DIR / "run_checks.sh"
    try:
        result = subprocess.run(
            ["bash", str(check_script)],
            capture_output=True, text=True, timeout=300,
            cwd=state.repo_root,
        )
    except (subprocess.TimeoutExpired, OSError) as e:
        return False, str(e)

    output = result.stdout + "\n" + result.stderr
    # Write check log
    log_path = get_artifact_dir() / f"check_{state.loop_index}.log"
    log_path.write_text(output, encoding="utf-8")

    passed = result.returncode == 0
    state.check_results.append(CheckResult(
        loop_index=state.loop_index,
        command=f"bash {check_script}",
        exit_code=result.returncode,
        output_path=str(log_path),
        passed=passed,
    ))
    return passed, output


def _get_diff_since_base(state: LoopState) -> str:
    """Get the full diff since the base commit."""
    try:
        result = subprocess.run(
            ["git", "diff", state.base_sha],
            capture_output=True, text=True, timeout=30,
            cwd=state.repo_root,
        )
        return result.stdout
    except (subprocess.TimeoutExpired, OSError, FileNotFoundError):
        return ""


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------

def run_forward_development_loop(
    task: str,
    context: str = "",
    model: str = "deepseek-v4-pro",
    state: LoopState | None = None,
    dry_run: bool | None = None,
    seed_acceptance: list[str] | None = None,
    seed_plan: str = "",
    seed_todos: list[dict] | list[TodoItem] | None = None,
) -> LoopState:
    """Execute the full forward development loop.

    Parameters
    ----------
    task : str
        The task description.
    context : str
        Pre-collected repository context (if empty, a minimal snapshot is used).
    model : str
        DeepSeek model name.
    state : LoopState or None
        Resume from an existing state, or create a fresh one.
    seed_acceptance : list[str] or None
        Codex-authored acceptance criteria. Requires ``seed_todos`` when set.
    seed_plan : str
        Codex-authored implementation plan.
    seed_todos : list[dict] or list[TodoItem] or None
        Codex-authored todo list. Requires ``seed_acceptance`` when set.

    Returns
    -------
    LoopState
        The final state after the loop completes or stops.
    """
    artifact_dir = get_artifact_dir()
    artifact_dir.mkdir(parents=True, exist_ok=True)

    resumed_existing_state = state is not None
    seeded = seed_acceptance is not None or seed_todos is not None or bool(seed_plan)
    if state is None:
        if seeded:
            if not seed_acceptance or not seed_todos:
                raise ValueError("seed_acceptance and seed_todos are required when seeding the plan")
            state = create_state(
                acceptance=list(seed_acceptance),
                plan=seed_plan,
                plan_source="codex_seeded",
                todos=_coerce_seed_todos(seed_todos),
            )
            print(
                f"[dev_loop] Using Codex-seeded plan: "
                f"{len(state.acceptance)} criteria, {len(state.todos)} todos."
            )
        else:
            state = create_state()
    # Resolve reasoning effort once, so all DeepSeek calls in this run use it
    raw_effort = os.environ.get("DEEPSEEK_REASONING_EFFORT", "").strip()
    reasoning_effort = raw_effort if raw_effort else None

    max_parallel = state.max_parallel_agents
    dry_run_enabled = is_dry_run_enabled() if dry_run is None else dry_run
    if dry_run_enabled:
        print("[dev_loop] Dry-run mode enabled: patches will be generated and checked but not applied.")

    if (
        resumed_existing_state
        and state.status == "done"
        and not get_pending_todos(state)
        and not get_open_bugs(state)
    ):
        print("[dev_loop] Resumed state is already done; no work remains.")
        _write_acceptance_md(state, artifact_dir)
        _write_plan_md(state, artifact_dir)
        _write_todo_md(state, artifact_dir)
        save_state(state)
        return state

    # ---- Phase 1: Expand plan -------------------------------------------
    if not state.acceptance or not state.todos:
        state.status = "planning"
        save_state(state)
        print(f"[dev_loop] Loop {state.loop_index}: expanding plan...")
        try:
            expansion = expand_plan(task, context, model, reasoning_effort)
            state.acceptance = expansion.get("acceptance", [])
            state.plan = expansion.get("plan", "")
            state.plan_source = "deepseek_expand_plan"
            todo_dicts = expansion.get("todos", [])
            state.todos = [
                TodoItem(
                    id=t.get("id", f"todo-{i + 1}"),
                    title=t.get("title", ""),
                    description=t.get("description", ""),
                    files=t.get("files", []),
                    status="pending",
                )
                for i, t in enumerate(todo_dicts)
            ]
        except Exception as e:
            print(f"[dev_loop] ERROR: Plan expansion failed: {e}", file=sys.stderr)
            state.status = "failed"
            save_state(state)
            return state
    else:
        if state.plan_source == "unknown":
            state.plan_source = "resumed"
        print(
            f"[dev_loop] Resuming existing plan: "
            f"{len(state.acceptance)} criteria, {len(state.todos)} todos "
            f"(source={state.plan_source})."
        )

    # Write human-readable artifacts
    _write_acceptance_md(state, artifact_dir)
    _write_plan_md(state, artifact_dir)
    _write_todo_md(state, artifact_dir)

    save_state(state)

    if dry_run_enabled and _get_preview_patch_records(state):
        state.status = "preview_ready"
        _write_todo_md(state, artifact_dir)
        save_state(state)
        print("[dev_loop] Resumed dry-run preview is ready. Skipping project checks and final acceptance.")
        return state

    # ---- Phase 2/3: Development plus final acceptance retry loop --------
    while True:
        # ---- Phase 2: Development loop ---------------------------------
        while True:
            stop, reason = should_stop_loop(state)
            if stop:
                print(f"[dev_loop] Stopping: {reason}")
                state.status = "failed"
                save_state(state)
                return state

            pending = get_pending_todos(state)
            preview_records = _get_preview_patch_records(state)
            if not pending and not get_open_bugs(state) and not preview_records:
                print("[dev_loop] All todos done, no open bugs.")
                break

            state.loop_index += 1
            state.status = "implementing"
            print(f"[dev_loop] --- Loop {state.loop_index}/{state.max_loops} ---")

            # ---- Phase 2a: Apply Codex-approved preview patches --------
            if preview_records and not dry_run_enabled:
                _apply_preview_patches(state)
                save_state(state)

            # ---- Phase 2a: Implement pending todos (parallel) ----------
            if pending:
                _implement_todos_parallel(state, pending, context, model, max_parallel, reasoning_effort)

            # ---- Phase 2b: Fix already-known bugs ----------------------
            if not pending and get_open_bugs(state):
                state.status = "fixing"
                _attempt_open_bug_fix(
                    state,
                    context,
                    model,
                    reasoning_effort,
                    apply_changes=not dry_run_enabled,
                )
                save_state(state)

            # ---- Phase 2c: Review & apply patches ----------------------
            _review_and_apply(
                state,
                context,
                model,
                reasoning_effort,
                apply_changes=not dry_run_enabled,
            )

            if not dry_run_enabled and get_open_bugs(state):
                print("[dev_loop] Open bugs remain after implementation/fix attempt. Continuing loop before checks.")
                save_state(state)
                continue

            if dry_run_enabled:
                state.status = "preview_ready"
                _write_todo_md(state, artifact_dir)
                save_state(state)
                print("[dev_loop] Dry-run preview ready. Skipping project checks and final acceptance.")
                return state

            # ---- Phase 2d: Run checks ----------------------------------
            print(f"[dev_loop] Running project checks...")
            checks_passed, check_log = _run_checks(state)

            if checks_passed:
                state.status = "verifying"
                save_state(state)
                print("[dev_loop] Checks passed.")
                # Only mark in_progress todos as done if they have an applied patch
                applied_todo_ids = {p.todo_id for p in state.patches if p.applied}
                for t in state.todos:
                    if t.status == "in_progress":
                        if t.id in applied_todo_ids:
                            mark_todo_status(state, t.id, "done")
                        else:
                            # Patch was never applied — rewind to pending for retry
                            mark_todo_status(state, t.id, "pending")
                break

            state.status = "fixing"
            _handle_check_failure(state, check_log, context, model, reasoning_effort)
            save_state(state)

        # ---- Phase 3: Final acceptance review --------------------------
        state.status = "verifying"
        save_state(state)

        full_diff = _get_diff_since_base(state)
        all_checks = "\n\n".join(
            f"Loop {c.loop_index} ({'PASS' if c.passed else 'FAIL'}):\n"
            f"{Path(c.output_path).read_text(encoding='utf-8', errors='replace') if c.output_path and Path(c.output_path).is_file() else '(no log)'}"
            for c in state.check_results
        )

        print("[dev_loop] Running final acceptance review...")
        try:
            review = final_acceptance_review(state.acceptance, full_diff, all_checks, model, reasoning_effort)
            if review.get("accepted", False):
                state.status = "done"
                print("[dev_loop] ACCEPTED: All criteria met.")
                save_state(state)
                return state

            recommendation = review.get("recommendation", "manual_review")
            remaining = review.get("remaining_issues", [])
            print(f"[dev_loop] NOT ACCEPTED: recommendation={recommendation}, issues={remaining}")

            if recommendation == "retry" and state.loop_index < state.max_loops:
                queued = _queue_acceptance_retry_todos(state, remaining)
                if queued:
                    print(f"[dev_loop] Queued {queued} final-review retry todo(s).")
                    _write_todo_md(state, artifact_dir)
                    save_state(state)
                    continue

            state.status = "failed"
        except Exception as e:
            print(f"[dev_loop] Final review failed: {e}", file=sys.stderr)
            state.status = "failed"

        save_state(state)
        return state


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _coerce_seed_todos(seed_todos: list[dict] | list[TodoItem]) -> list[TodoItem]:
    """Convert Codex-provided todo dictionaries to ``TodoItem`` objects."""
    todos: list[TodoItem] = []
    for i, raw in enumerate(seed_todos):
        if isinstance(raw, TodoItem):
            todos.append(raw)
            continue
        if not isinstance(raw, dict):
            raise ValueError(f"seed todo #{i + 1} must be an object")
        files = raw.get("files", [])
        if files is None:
            files = []
        if not isinstance(files, list):
            raise ValueError(f"seed todo #{i + 1} files must be a list")
        todos.append(TodoItem(
            id=str(raw.get("id") or f"todo-{i + 1}"),
            title=str(raw.get("title") or f"Todo {i + 1}"),
            description=str(raw.get("description") or ""),
            files=[str(f) for f in files],
            status=str(raw.get("status") or "pending"),
        ))
    return todos


def _write_acceptance_md(state: LoopState, artifact_dir: Path) -> None:
    """Write ``acceptance.md``."""
    lines = ["# Acceptance Criteria\n"]
    for i, a in enumerate(state.acceptance, 1):
        lines.append(f"{i}. {a}")
    lines.append("")
    (artifact_dir / "acceptance.md").write_text("\n".join(lines), encoding="utf-8")


def _write_plan_md(state: LoopState, artifact_dir: Path) -> None:
    """Write ``plan.md``."""
    (artifact_dir / "plan.md").write_text(state.plan or "# Plan\n\n(empty)\n", encoding="utf-8")


def _write_todo_md(state: LoopState, artifact_dir: Path) -> None:
    """Write ``todo.md``."""
    lines = ["# Todo List\n"]
    for t in state.todos:
        status_icon = {
            "pending": " ",
            "in_progress": "~",
            "preview": "?",
            "done": "x",
            "blocked": "!",
        }.get(t.status, " ")
        lines.append(f"- [{status_icon}] **{t.id}**: {t.title}")
        if t.description:
            lines.append(f"  {t.description}")
        if t.files:
            lines.append(f"  Files: {', '.join(t.files)}")
    lines.append("")
    (artifact_dir / "todo.md").write_text("\n".join(lines), encoding="utf-8")


def _write_bugs_md(state: LoopState, artifact_dir: Path) -> None:
    """Write ``bugs.md``."""
    lines = ["# Open Bugs\n"]
    bugs = get_open_bugs(state)
    if not bugs:
        lines.append("No open bugs.\n")
    else:
        for b in bugs:
            lines.append(f"## {b.id}: {b.title}")
            lines.append(f"- Severity: {b.severity}")
            lines.append(f"- Status: {b.status}")
            if b.description:
                lines.append(f"- Description: {b.description}")
            if b.failure_signature:
                lines.append(f"- Signature: `{b.failure_signature}`")
            lines.append("")
    (artifact_dir / "bugs.md").write_text("\n".join(lines), encoding="utf-8")


def _queue_acceptance_retry_todos(state: LoopState, remaining_issues: list) -> int:
    """Convert final-review retry issues into pending implementation todos."""
    issues = remaining_issues or ["Final acceptance review requested another implementation pass."]
    existing_pending = {
        t.description
        for t in state.todos
        if t.status in ("pending", "in_progress")
    }
    initial_count = len(state.todos)
    queued = 0

    for issue in issues:
        if isinstance(issue, (dict, list)):
            issue_text = json.dumps(issue, ensure_ascii=False, sort_keys=True)
        else:
            issue_text = str(issue).strip()
        if not issue_text:
            continue

        description = (
            "Final acceptance review returned recommendation=retry. "
            f"Address this remaining issue: {issue_text}"
        )
        if description in existing_pending:
            continue

        title_text = issue_text.replace("\n", " ")
        if len(title_text) > 96:
            title_text = title_text[:93].rstrip() + "..."
        todo_id = f"acceptance-retry-{initial_count + queued + 1}"
        state.todos.append(TodoItem(
            id=todo_id,
            title=f"Address final acceptance issue: {title_text}",
            description=description,
            files=[],
            status="pending",
        ))
        existing_pending.add(description)
        queued += 1

    return queued


def _implement_todos_parallel(
    state: LoopState,
    todos: list[TodoItem],
    context: str,
    model: str,
    max_parallel: int,
    reasoning_effort: str | None = None,
) -> None:
    """Call DeepSeek in parallel to implement pending todos."""
    import json as _json

    state_json = _json.dumps({
        "loop_index": state.loop_index,
        "completed_todos": [t.id for t in state.todos if t.status == "done"],
        "open_bugs": [b.id for b in get_open_bugs(state)],
    }, indent=2)

    artifact_dir = get_artifact_dir()

    def _implement_one(todo: TodoItem) -> tuple[str, str, str] | None:
        """Return (todo_id, patch_path, diff_content) or None on failure."""
        try:
            print(f"[dev_loop]   Implementing {todo.id}: {todo.title}")
            diff = implement_todo(todo, state.acceptance, context, state_json, model, reasoning_effort)
            patch_path = artifact_dir / f"patch_{todo.id}_{state.loop_index}.diff"
            patch_path.write_text(diff, encoding="utf-8")
            mark_todo_status(state, todo.id, "in_progress")
            return (todo.id, str(patch_path), diff)
        except Exception as e:
            print(f"[dev_loop]   ERROR implementing {todo.id}: {e}", file=sys.stderr)
            return None

    with ThreadPoolExecutor(max_workers=min(max_parallel, len(todos))) as executor:
        futures = {executor.submit(_implement_one, todo): todo for todo in todos}
        for future in as_completed(futures):
            result = future.result()
            if result is None:
                todo = futures[future]
                mark_todo_status(state, todo.id, "blocked")
                add_bug(state, f"Implementation failed for {todo.id}", f"DeepSeek failed to generate patch for {todo.title}")
                _write_bugs_md(state, artifact_dir)

    save_state(state)


def _get_preview_patch_records(state: LoopState) -> list[PatchRecord]:
    """Return dry-run preview patches that are ready to apply."""
    return [
        patch
        for patch in state.patches
        if (
            not patch.applied
            and patch.check_result == "dry_run"
            and patch.template in ("implement_todo", "fix_open_bugs")
        )
    ]


def _apply_preview_patches(state: LoopState) -> bool:
    """Apply previously reviewed dry-run preview patches."""
    artifact_dir = get_artifact_dir()
    applied_any = False

    for patch in _get_preview_patch_records(state):
        patch_path = Path(patch.path)
        print(f"[dev_loop]   Applying preview patch {patch.id}...")
        if not patch_path.is_file():
            add_bug(state, f"Preview patch missing: {patch.id}", str(patch_path))
            patch.check_result = "failed"
            _write_bugs_md(state, artifact_dir)
            continue

        ok, output = _apply_patch_check(patch_path)
        if not ok:
            add_bug(state, f"Preview patch validation failed: {patch.id}", output)
            patch.check_result = "failed"
            _write_bugs_md(state, artifact_dir)
            continue

        ok2, output2 = _apply_patch(patch_path)
        if not ok2:
            add_bug(state, f"Preview patch apply failed: {patch.id}", output2)
            patch.check_result = "failed"
            _write_bugs_md(state, artifact_dir)
            continue

        patch.applied = True
        patch.check_result = "pending"
        applied_any = True
        if patch.todo_id:
            mark_todo_status(state, patch.todo_id, "in_progress")
        if patch.template == "fix_open_bugs":
            for bug in get_open_bugs(state):
                close_bug(state, bug.id)
            _write_bugs_md(state, artifact_dir)
        print(f"[dev_loop]   Applied preview patch {patch.id}")

    _write_todo_md(state, artifact_dir)
    save_state(state)
    return applied_any


def _review_and_apply(state: LoopState, context: str, model: str,
                      reasoning_effort: str | None = None,
                      apply_changes: bool = True) -> None:
    """Review candidate patches and apply those that pass review."""
    artifact_dir = get_artifact_dir()

    for todo in state.todos:
        if todo.status not in ("in_progress",):
            continue
        if any(p.todo_id == todo.id and p.applied for p in state.patches):
            continue

        patch_path = artifact_dir / f"patch_{todo.id}_{state.loop_index}.diff"
        if not patch_path.is_file():
            continue

        # Check patch size
        too_large, fc, lc = is_patch_too_large(patch_path)
        if too_large:
            print(f"[dev_loop]   Patch {todo.id} too large ({fc} files, {lc} lines). Stopping todo.")
            mark_todo_status(state, todo.id, "blocked")
            add_bug(state, f"Patch too large for {todo.id}",
                    f"Patch has {fc} files and {lc} lines (limits: 8 files, 500 lines). Split this todo into smaller items.")
            _write_bugs_md(state, artifact_dir)
            continue

        patch_content = patch_path.read_text(encoding="utf-8", errors="replace")

        # Review
        print(f"[dev_loop]   Reviewing {todo.id}...")
        try:
            review = review_candidate_patch(todo, state.acceptance, patch_content, context, model, reasoning_effort)
        except Exception as e:
            print(f"[dev_loop]   Review failed for {todo.id}: {e}", file=sys.stderr)
            add_bug(state, f"Review failed for {todo.id}", str(e))
            _write_bugs_md(state, artifact_dir)
            continue

        approved = review.get("approved", False)
        safety_flags = review.get("safety_flags", [])

        if safety_flags:
            for flag in safety_flags:
                add_bug(state, f"Safety flag: {flag}", flag, severity="error")
            _write_bugs_md(state, artifact_dir)
            continue

        if not approved:
            findings = review.get("findings", [])
            for f in findings:
                if f.get("severity") == "error":
                    add_bug(state, f.get("message", str(f)), str(f), severity="error")
            _write_bugs_md(state, artifact_dir)
            print(f"[dev_loop]   Review rejected {todo.id}: {review.get('summary', '')}")
            continue

        # Validate patch safety
        ok, output = _apply_patch_check(patch_path)
        if not ok:
            print(f"[dev_loop]   Patch check failed for {todo.id}: {output[:200]}")
            add_bug(state, f"Safety check failed for {todo.id}", output)
            _write_bugs_md(state, artifact_dir)
            continue

        if not apply_changes:
            print(f"[dev_loop]   Dry-run approved {todo.id}; patch not applied.")
            record_patch(
                state,
                patch_id=f"patch-{todo.id}-{state.loop_index}",
                path=str(patch_path),
                template="implement_todo",
                todo_id=todo.id,
                file_count=patch_content.count("--- a/"),
                line_count=len(patch_content.splitlines()),
                applied=False,
                check_result="dry_run",
            )
            mark_todo_status(state, todo.id, "preview")
            continue

        # Apply patch
        print(f"[dev_loop]   Applying {todo.id}...")
        ok, output = _apply_patch(patch_path)
        if ok:
            record_patch(
                state,
                patch_id=f"patch-{todo.id}-{state.loop_index}",
                path=str(patch_path),
                template="implement_todo",
                todo_id=todo.id,
                file_count=patch_content.count("--- a/"),
                line_count=len(patch_content.splitlines()),
                applied=True,
                check_result="pending",
            )
            print(f"[dev_loop]   Applied {todo.id}")
        else:
            add_bug(state, f"Apply failed for {todo.id}", output)
            _write_bugs_md(state, artifact_dir)

    save_state(state)


def _attempt_open_bug_fix(state: LoopState, context: str, model: str,
                          reasoning_effort: str | None = None,
                          apply_changes: bool = True) -> bool:
    """Generate, validate, and apply a fix patch for currently open bugs."""
    artifact_dir = get_artifact_dir()
    open_bugs = get_open_bugs(state)
    if not open_bugs:
        print("[dev_loop]   No open bugs to fix.")
        return False

    print(f"[dev_loop]   Attempting fix for {len(open_bugs)} open bugs...")
    patch_history = "\n".join(
        f"- {p.id}: {'applied' if p.applied else 'not applied'} ({p.file_count} files, {p.line_count} lines)"
        for p in state.patches[-5:]  # last 5 patches
    )

    try:
        fix_diff = fix_open_bugs(open_bugs, state.acceptance, context, patch_history, model, reasoning_effort)
        fix_path = artifact_dir / f"fix_{state.loop_index}.diff"
        fix_path.write_text(fix_diff, encoding="utf-8")

        ok, output = _apply_patch_check(fix_path)
        if ok:
            if not apply_changes:
                record_patch(
                    state,
                    patch_id=f"fix-{state.loop_index}",
                    path=str(fix_path),
                    template="fix_open_bugs",
                    file_count=fix_diff.count("--- a/"),
                    line_count=len(fix_diff.splitlines()),
                    applied=False,
                    check_result="dry_run",
                )
                print(f"[dev_loop]   Dry-run fix ready for loop {state.loop_index}; patch not applied.")
                _write_bugs_md(state, artifact_dir)
                save_state(state)
                return True

            ok2, output2 = _apply_patch(fix_path)
            if ok2:
                record_patch(
                    state,
                    patch_id=f"fix-{state.loop_index}",
                    path=str(fix_path),
                    template="fix_open_bugs",
                    file_count=fix_diff.count("--- a/"),
                    line_count=len(fix_diff.splitlines()),
                    applied=True,
                    check_result="pending",
                )
                for bug in open_bugs:
                    close_bug(state, bug.id)
                print(f"[dev_loop]   Fix applied for loop {state.loop_index}")
                _write_bugs_md(state, artifact_dir)
                save_state(state)
                return True
            add_bug(state, f"Fix apply failed (loop {state.loop_index})", output2)
        else:
            add_bug(state, f"Fix validation failed (loop {state.loop_index})", output)
    except Exception as e:
        print(f"[dev_loop]   Fix generation failed: {e}", file=sys.stderr)
        add_bug(state, f"Fix generation failed (loop {state.loop_index})", str(e))

    _write_bugs_md(state, artifact_dir)
    save_state(state)
    return False


def _handle_check_failure(state: LoopState, check_log: str, context: str, model: str,
                           reasoning_effort: str | None = None) -> None:
    """Process a check failure: record bugs and attempt fix."""
    artifact_dir = get_artifact_dir()

    # Parse check log for failure signatures
    sig = _failure_signature(message=check_log[:500])

    if has_failure_oscillation(state, sig):
        print(f"[dev_loop]   Oscillation detected (signature {sig} repeated). Stopping fix loop.")
        state.status = "failed"
        save_state(state)
        return

    record_failure(state, sig)

    # Parse common failure patterns (ordered: most specific first)
    import re as _re
    for line in check_log.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        # Test-runner / assertion failures
        if _re.search(r'\b(?:FAILED|FAIL)\b', stripped):
            add_bug(state, f"Check failure: {stripped[:120]}", stripped[:500], stripped)
        # Error markers (word-level, not substring)
        elif _re.search(r'\b(?:ERROR|Error|error)\b', stripped):
            add_bug(state, f"Error: {stripped[:120]}", stripped[:500], stripped)
        # Traceback / assertion markers
        elif "Traceback" in stripped or "AssertionError" in stripped:
            add_bug(state, f"Traceback/Assertion: {stripped[:120]}", stripped[:500], stripped)

    _write_bugs_md(state, artifact_dir)
    save_state(state)

    open_bugs = get_open_bugs(state)
    if not open_bugs:
        print("[dev_loop]   No bugs to fix, but checks failed. Manual investigation needed.")
        return

    _attempt_open_bug_fix(state, context, model, reasoning_effort)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Forward development loop orchestrator for deepseek-forge.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--task", required=True, help="Path to the task description file.")
    parser.add_argument("--model", default=None, help="DeepSeek model name (default: $DEEPSEEK_MODEL or deepseek-v4-pro).")
    parser.add_argument("--context", default=None, help="Path to pre-collected context file (optional).")
    parser.add_argument("--acceptance", default=None, help="Path to Codex-authored acceptance JSON array.")
    parser.add_argument("--plan", default=None, help="Path to Codex-authored plan Markdown.")
    parser.add_argument("--todos", default=None, help="Path to Codex-authored todos JSON array.")
    parser.add_argument("--output-dir", default=None, help="Override artifact directory base.")
    parser.add_argument("--max-loops", type=int, default=None, help="Max loop iterations (default: $DEEPSEEK_FORGE_MAX_LOOPS or 5).")
    parser.add_argument("--resume", action="store_true", help="Resume from existing state.json if found.")
    parser.add_argument(
        "--dry-run",
        "--no-apply",
        action="store_true",
        default=None,
        help="Generate, review, and validate patches without applying them or running final checks.",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = _build_parser()
    args = parser.parse_args(argv)

    task_path = Path(args.task)
    if not task_path.is_file():
        print(f"Error: task file not found: {task_path}", file=sys.stderr)
        sys.exit(1)
    task = task_path.read_text(encoding="utf-8", errors="replace")

    context = ""
    if args.context:
        ctx_path = Path(args.context)
        if ctx_path.is_file():
            context = ctx_path.read_text(encoding="utf-8", errors="replace")

    seed_acceptance = None
    seed_plan = ""
    seed_todos = None
    if args.acceptance:
        seed_acceptance = json.loads(Path(args.acceptance).read_text(encoding="utf-8"))
    if args.plan:
        plan_path = Path(args.plan)
        if plan_path.is_file():
            seed_plan = plan_path.read_text(encoding="utf-8", errors="replace")
    if args.todos:
        seed_todos = json.loads(Path(args.todos).read_text(encoding="utf-8"))

    if args.output_dir:
        os.environ["DEEPSEEK_FORGE_ARTIFACT_DIR"] = args.output_dir

    model = args.model or os.environ.get("DEEPSEEK_MODEL", "deepseek-v4-pro")

    if args.max_loops is not None:
        os.environ["DEEPSEEK_FORGE_MAX_LOOPS"] = str(args.max_loops)

    state = None
    if args.resume:
        state = load_state()
        if state is not None:
            print(f"[dev_loop] Resuming from state: run={state.run_id}, loop={state.loop_index}")

    result = run_forward_development_loop(
        task,
        context,
        model,
        state,
        dry_run=args.dry_run,
        seed_acceptance=seed_acceptance,
        seed_plan=seed_plan,
        seed_todos=seed_todos,
    )

    print(f"\n[dev_loop] Final status: {result.status}")
    print(f"[dev_loop] Todos: {sum(1 for t in result.todos if t.status == 'done')}/{len(result.todos)} done")
    print(f"[dev_loop] Open bugs: {len(get_open_bugs(result))}")
    print(f"[dev_loop] Artifacts: {get_artifact_dir()}")


if __name__ == "__main__":
    main()
