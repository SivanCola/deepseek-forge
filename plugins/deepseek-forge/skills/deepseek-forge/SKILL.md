---
name: deepseek-forge
license: MIT
description: >
  Orchestrates Codex planning with DeepSeek implementation. When a user asks
  Codex to implement features, fix bugs, or generate code patches using DeepSeek,
  this skill coordinates the workflow: Codex plans the work, DeepSeek generates
  unified diff patches, Codex reviews and applies them safely, runs checks,
  and manages the fix-retry loop.
---

# deepseek-forge Skill

Codex plans the work; DeepSeek outputs unified diffs. Codex is the sole executor.

---

## Mandatory Output Fields

Every output from DeepSeek (patch, fix plan, or branch surgery report) MUST include
these four dimensions. Codex must verify all four are present before proceeding.

| # | Dimension | Patch Mode | Branch Surgery Mode |
|---|---|---|---|
| 1 | **涉及 PR / Head Ref** | File paths in the diff (`--- a/`, `+++ b/`) | PR number, head ref, base ref, head SHA |
| 2 | **验证命令** | `run_checks.sh` output | `git log`, `git diff --stat`, `gh pr view --json` commands |
| 3 | **风险点** | No dangerous operations (shell, git, file deletion) | Force-push risk, shared-head risk, cherry-pick conflict risk, fork remote risk |
| 4 | **回滚方案** | `git apply -R` or `git checkout -- <file>` | Backup branch creation + `git push --force-with-lease` restore |

### Codex Verification Checklist

After receiving any DeepSeek output, Codex MUST verify:

- [ ] All affected PRs / files are explicitly listed
- [ ] Verification commands are present and copy-paste runnable
- [ ] Risk points are explicitly stated (not implied)
- [ ] Rollback plan exists and is executable

If any dimension is missing, Codex must request a re-generation or supplement the output
manually before proceeding.

---

## Trigger Scenarios

Activate this skill when the user:

- Asks Codex to implement code using DeepSeek
- Wants to generate a patch with DeepSeek
- Wants DeepSeek to edit docs, README files, changelogs, release notes,
  Markdown files, or other repository text files
- Needs to fix test failures with DeepSeek assistance
- Asks for a patch review from DeepSeek
- Needs to split or restructure PR branches (shared head, stacked branches)
- Wants to generate a branch split plan for multiple PRs
- Needs to fix chat, Markdown, LaTeX, KaTeX, inline-code, or fenced-code rendering
- Says "use deepseek" or "delegate to deepseek"

---

## Branch Surgery Workflow

This mode handles PR branch topology tasks — when multiple PRs share the same head SHA and need to be split into independent branches.

### When to Enter This Mode

- The task is classified as `pr_branch_topology_task` by `scripts/task_classifier.py`
- Multiple PRs point at the same commit SHA on a common base ref
- The user asks to split, restructure, or untangle stacked/chained PR branches

### Step-by-Step

1. **Classify the task.** Run task classification to detect the topology scenario. `pr_branch_topology_task` routes to this workflow instead of the standard patch workflow.

2. **Collect lightweight context.** Use `collect_context.py --mode pr-branch-topology` to gather only git/PR metadata — no source code. This keeps the context payload small and focused.

3. **Detect shared heads and generate split plan.** `scripts/branch_surgery.py` analyzes the branch topology, computes per-PR commit ranges and file lists, and produces safe push commands with `--force-with-lease`.

4. **Review the plan.** Inspect each split command. Verify the expected SHA, target branch name, and commit range are correct. **Never execute commands automatically.**

5. **Execute manually.** Run each push command after confirming it matches expectations. Each command uses `--force-with-lease=<remote-ref>:<expected-sha>` for safety.

6. **Post-push verification.** Run the verification checklist:
   - Check commits on each pushed branch match the plan
   - Verify files changed match the plan
   - Confirm head SHA and base ref are correct

**Mandatory output validation:** Before proceeding past the plan stage, verify the
report contains all four mandatory output fields. See [Mandatory Output Fields](#mandatory-output-fields).

### Safety Rules for Branch Surgery

- **Dry-run only.** `branch_surgery.py` never auto-executes git mutations. No commits, no pushes.
- **Force-with-lease is mandatory.** Every push command uses `--force-with-lease=<remote-ref>:<expected-sha>`. Plain `--force` is never emitted.
- **Human-in-the-loop.** All generated commands require manual review and execution.
- **No automatic git writes of any kind.** Branches, tags, and reflogs are never modified by the script.

### Branch Surgery Commands

```bash
# Classify the task (returns task type and routing info)
python3 ${DEEPSEEK_FORGE_HOME}/scripts/task_classifier.py \
  "$(cat task.md)"

# Collect lightweight git/PR context (no source code)
python3 ${DEEPSEEK_FORGE_HOME}/scripts/collect_context.py \
  --mode pr-branch-topology \
  --task task.md \
  --output .deepseek-forge/repo_context.md

# Generate the branch split plan
python3 ${DEEPSEEK_FORGE_HOME}/scripts/branch_surgery.py \
  --output .deepseek-forge/branch_surgery.md
```

### pr_branch_topology_task Handling Notes

When a task is classified as `pr_branch_topology_task`:

- Does **NOT** call `implement_patch`. The standard deepseek_worker patch generation step is skipped.
- Does **NOT** require DeepSeek to produce a unified diff. The output is a branch split plan, not a code patch.
- For full GitHub review tasks (PR comments, inline reviews, approval workflows), prefer using `gh-pr-review-resolver` instead. `deepseek-forge` branch surgery focuses on git topology restructuring, not code-level PR review.

---

## Standard Workflow

Follow these steps in order. Do not skip safety steps.

1. **Understand the task.** Read the user's request. Create a plan document at `.deepseek-forge/plan.md` that captures the scope, affected files, and expected behavior.

2. **Collect repository context.** Run `scripts/collect_context.py` to gather relevant source files, project configs, and git state into a single Markdown file. This prevents sending irrelevant or oversized files to DeepSeek.

3. **Generate the patch.** Run `scripts/deepseek_worker.py` with the `implement_patch` template for code tasks or `implement_text_patch` for docs/text tasks. `--template auto` may be used to choose between them. DeepSeek receives the task, plan, and repository context, and must produce a unified diff.

**3a. Validate mandatory fields.** After the patch is generated, verify all four
mandatory output dimensions are present. See [Mandatory Output Fields](#mandatory-output-fields).
If the patch output is incomplete, re-generate with more specific instructions.

4. **Validate the patch.** Run `scripts/apply_patch_safe.py --check` to run all safety validations and `git apply --check` without modifying the working tree.

5. **Review the patch.** As Codex, inspect the diff contents. Check for correctness, completeness, and safety before any application.

6. **Apply the patch.** Run `scripts/apply_patch_safe.py --apply`. This re-runs all checks and then applies the diff.

7. **Run project checks.** Execute `scripts/run_checks.sh` to auto-detect and run the project's test suite, linter, and type checker.

8. **If checks pass:** Proceed to the Codex Final Review Checklist.

9. **If checks fail:** Enter the Fix Loop.

---

## Fix Loop

When `run_checks.sh` fails, attempt automated repair with DeepSeek:

1. Run `scripts/deepseek_worker.py` with `--template fix_tests --failure-log .deepseek-forge/check.log`.

2. Validate the fix patch with `scripts/apply_patch_safe.py --check`.

3. Apply the fix patch with `scripts/apply_patch_safe.py --apply`.

4. Re-run `scripts/run_checks.sh`.

5. **Maximum 3 automatic fix attempts.** If all 3 fail:
   - Stop all automated repair.
   - Report the last failure reason.
   - Point the user to the last patch at `.deepseek-forge/fix.patch.diff`.

---

## Forward Development Loop

When a task requires building a feature from scratch (classified as
`forward_development_task`), deepseek-forge enters a Codex-regulated development
cycle instead of a single-patch workflow.

### Trigger

Tasks with keywords like "forward development", "build from scratch",
"acceptance criteria", or "正向开发" / "开发循环" are classified as
`forward_development_task`.

### Loop Phases

```text
acceptance.md → plan.md → todo.md → implement → review → bugs.md → fix → verify
```

1. **Seed or expand plan.** Prefer Codex-authored acceptance criteria, plan,
   and todos. When those are unavailable, DeepSeek reads the task and generates
   them as a fallback (`expand_plan` template).

2. **Implement todos.** DeepSeek generates patches for pending todo items in
   parallel (up to `DEEPSEEK_FORGE_MAX_PARALLEL_AGENTS`, default 3).

3. **Review.** Each candidate patch is reviewed by DeepSeek
   (`review_candidate_patch` template). Unsafe or incorrect patches are rejected
   and recorded as bugs.
   Documentation/text patches use `review_text_patch`, which checks factual
   accuracy, Markdown safety, links, commands, tone, and mirrored-doc consistency.

4. **Apply.** Codex applies approved patches via `apply_patch_safe.py --check`
   then `--apply`.
   In dry-run mode (`--dry-run`, `--no-apply`, or `DEEPSEEK_FORGE_DRY_RUN=1`),
   Codex stops after patch generation, review, and `--check`; patches are
   recorded as preview artifacts and are not applied.

5. **Check.** Codex runs project checks. Failures are recorded in `bugs.md` and
   `state.json`.

6. **Fix.** DeepSeek generates a fix patch for all open bugs
   (`fix_open_bugs` template). Codex validates, applies, and re-checks.
   If open bugs already exist from Codex or DeepSeek review and no pending
   todos remain, Codex runs this fixer before the next check.

7. **Verify.** DeepSeek performs a final acceptance review
   (`final_acceptance_review` template), checking the full diff and check log
   against acceptance criteria.

8. **Retry acceptance gaps.** If final review returns `recommendation="retry"`,
   Codex converts each remaining issue into a new pending todo and runs another
   implementation/review/check pass until acceptance succeeds or loop guards stop.

### Anti-Oscillation Guards

- **Max loops:** Default 5 (`DEEPSEEK_FORGE_MAX_LOOPS`).
- **Failure signature dedup:** Same failure 2× in a row stops the loop.
- **Patch size limit:** >8 files or >500 lines stops and requests todo split.
- **Dry-run preview:** `--dry-run` / `--no-apply` records approved,
  `apply_patch_safe.py --check`-clean patches without mutating the worktree.
- **Apply preview:** resuming the same run with `dry_run=false` applies the
  already-reviewed preview patches, then runs checks and final acceptance. Do
  not regenerate the same implementation merely to leave preview mode.
- **Known bug fixing:** Open review bugs are sent to `fix_open_bugs` even when
  no pending todo remains.
- **Acceptance retry:** Final-review `retry` issues become pending todos; they
  are not just logged and abandoned.

### Manual Commands

```bash
# Run the full forward development loop
python3 ${DEEPSEEK_FORGE_HOME}/scripts/dev_loop.py \
  --task task.md \
  --model deepseek-v4-pro

# Run from a Codex-authored plan without DeepSeek task expansion
python3 ${DEEPSEEK_FORGE_HOME}/scripts/dev_loop.py \
  --task task.md \
  --acceptance codex_acceptance.json \
  --plan codex_plan.md \
  --todos codex_todos.json \
  --model deepseek-v4-pro

# Preview generated patches without applying them
python3 ${DEEPSEEK_FORGE_HOME}/scripts/dev_loop.py \
  --task task.md \
  --model deepseek-v4-pro \
  --dry-run

# Resume from a saved state
python3 ${DEEPSEEK_FORGE_HOME}/scripts/dev_loop.py \
  --task task.md \
  --resume
```

MCP callers may use `deepseek.forward_development_loop` to launch the same
local loop from Codex App. That tool defaults to dry-run preview so plugin use
can inspect generated patches and `state.json` before mutating the workspace;
pass `dry_run=false` only when the user explicitly wants Codex to apply
approved patches and run checks. To keep Codex responsible for planning, pass
`acceptance`, `plan`, and `todos`; the tool writes seed files and skips
DeepSeek `expand_plan`. The result includes `summary` and top-level
`next_action`; Codex should use that signal to choose between reviewing
preview patches, recording review bugs, resuming the loop, or completing.
The result also includes `resume_arguments` and `apply_arguments`; reuse those
objects when continuing the same run instead of reconstructing locator
arguments by hand.

For resumable MCP loops, preserve the returned `artifact_dir`. Pass that exact
directory back with `resume=true` to continue the same run. If Codex wants to
choose the location up front, provide a stable `artifact_base`, `thread_id`,
and `run_id`.

Use `deepseek.loop_status` when Codex needs to inspect a saved run without
calling DeepSeek or running the loop. It reads `state.json`, summarizes todo
counts, open bug count, patches, checks, and returns a suggested next action.

Use `deepseek.record_review_bugs` when Codex review finds a bug in a preview
patch or final result. Pass the same `artifact_dir`; the tool appends open bugs
to `state.json`, updates `bugs.md`, and returns a next action that should be to
resume `deepseek.forward_development_loop` so DeepSeek generates a fix patch.
It also returns `resume_arguments` and `apply_arguments`; reuse them for the
next loop call.

Use `deepseek.health_check` after installation or when a DeepSeek tool fails
before generation. It verifies local env, script paths, template availability,
and artifact writeability without calling the DeepSeek API or exposing secret
values.

### Artifact Isolation

By default, artifacts are written to:

```text
/tmp/deepseek-forge/{repo_hash}/{CODEX_THREAD_ID}/{run_id}/
```

Set `DEEPSEEK_FORGE_ARTIFACT_DIR` to override the base path.
Set `DEEPSEEK_FORGE_REPO_LOCAL_ARTIFACTS=true` to use `.deepseek-forge/` instead.

Key artifacts:
| File | Purpose |
|---|---|
| `state.json` | Machine-readable loop state (todos, bugs, patches, signatures) |
| `acceptance.md` | Human-readable acceptance criteria |
| `plan.md` | Implementation plan |
| `todo.md` | Todo list with status |
| `bugs.md` | Open bugs (written by Codex/check results only) |
| `patch_{todo_id}_{loop}.diff` | Per-todo implementation patches |
| `fix_{loop}.diff` | Fix patches |
| `check_{loop}.log` | Check run output |

### Multi-Agent Parallelism

v1 uses multiple parallel DeepSeek API calls within the plugin process, each
playing a different sub-role:

| Sub-role | Template | Output |
|---|---|---|
| `implementer` | `implement_todo` | Unified diff |
| `reviewer` | `review_candidate_patch` | JSON review |
| `tester` | `write_tests_for_todo` | Unified diff |
| `fixer` | `fix_open_bugs` | Unified diff |
| `mcp-orchestrator` | `forward_development_loop` | State/artifact summary plus next action |
| `diagnostic` | `health_check` | Local readiness report |
| `status-reader` | `loop_status` | Read-only loop state summary |
| `review-bug-recorder` | `record_review_bugs` | State/artifact summary |

### State JSON Schema

`state.json` records the full loop lifecycle:

```json
{
  "run_id": "run-1717000000-a1b2c3",
  "thread_id": "abc123",
  "repo_root": "/path/to/repo",
  "base_sha": "abc123...",
  "loop_index": 2,
  "status": "implementing",
  "acceptance": ["..."],
  "plan": "...",
  "plan_source": "codex_seeded",
  "todos": [
    {"id": "todo-1", "title": "...", "description": "...", "files": [...], "status": "done"}
  ],
  "open_bugs": [
    {"id": "bug-1", "title": "...", "description": "...", "failure_signature": "...", "severity": "error", "status": "open", "source_loop": 2}
  ],
  "patches": [
    {"id": "patch-todo-1-1", "path": "...", "template": "implement_todo", "todo_id": "todo-1", "loop_index": 1, "file_count": 2, "line_count": 45, "applied": true, "check_result": "passed"}
  ],
  "check_results": [
    {"loop_index": 1, "command": "bash run_checks.sh", "exit_code": 0, "output_path": "...", "passed": true}
  ],
  "failure_signatures": ["a1b2c3d4e5f6a7b8"],
  "max_loops": 5,
  "max_parallel_agents": 3
}
```

### Compatibility

- Existing `patch_task`, `patch_review_task`, `pr_branch_topology_task`, and
  `fix_tests` workflows are unchanged.
- `forward_development_task` triggers the new loop; all other classifications
  use the existing single-patch or branch-surgery flows.

---

## Safety Rules

These constraints are non-negotiable and apply to every interaction:

- **DeepSeek only outputs unified diffs.** It never executes commands. It never accesses the filesystem.
- **DeepSeek never runs git commit or any shell command.** Git operations are Codex's exclusive domain.
- **DeepSeek never deletes files directly.** If file deletion is warranted, DeepSeek must request Codex confirmation. The MVP does not automatically apply deletions.
- **Codex is the sole executor.** Only Codex applies patches, runs commands, modifies the repository, and commits.
- **All patches MUST pass `apply_patch_safe.py --check` before any application.** No exceptions.
- **No git commit happens automatically.** Codex makes the final decision on whether and when to commit.
- **Dry-run preview is non-mutating.** When dry-run is enabled, do not run
  `apply_patch_safe.py --apply`, project checks, or final acceptance review.
  Report the patch paths and leave the state as `preview_ready`.
- **Concurrent write operations are locked.** `apply_patch_safe.py --apply` and `run_checks.sh` acquire the repository lock (`.git/deepseek-forge.lock` by default). If the lock is held, stop and tell the user another session is active instead of bypassing it.

## Concurrent Sessions

Multiple Codex conversations may use the installed plugin at the same time.
Different repositories or different git worktrees are safe by default. For the
same worktree, use the repository lock and keep artifacts separated:

```bash
export DEEPSEEK_FORGE_SESSION_ID="codex-$(date +%Y%m%d-%H%M%S)"
```

If the user explicitly sets `DEEPSEEK_FORGE_ARTIFACT_DIR=.deepseek-forge`, warn
that multiple conversations in the same worktree may overwrite artifact files
unless they use different subdirectories.

---

## Codex Final Review Checklist

After a patch is applied and checks pass, conduct the following before considering the task complete:

```bash
# Check for whitespace issues
git diff --check

# See which files changed and the extent of changes
git diff --stat

# Review every changed line
git diff
```

During review, verify:

- [ ] No hidden shell execution or command injection
- [ ] No dangerous file operations (absolute paths, `..` traversal, `.git/` modifications)
- [ ] No credential leaks, API keys, or secrets in the diff
- [ ] No modifications to unrelated files outside the task scope
- [ ] No file deletions (unless explicitly requested and confirmed)
- [ ] No test bypasses, relaxed assertions, or reduced validation
- [ ] No obvious bugs, type errors, or missing edge cases
- [ ] **Mandatory fields present:** Affected PRs/files, verification commands, risk points, rollback plan

### Specialized Review: Desktop / WebView / Media Preview Changes

When a patch touches desktop webviews, asset servers, file preview, attachment
handling, or local media paths, Codex must perform an additional review before
commit or PR creation:

- Prefer controlled local URLs or streamed handlers for large media. Avoid
  moving large binary payloads through JSON IPC or base64 unless the file is
  intentionally small, such as clipboard image paste previews.
- Keep similar-looking data paths separate. For example, workspace file preview
  media URLs are not the same feature as Composer clipboard `dataUrl` handling.
  Do not remove a `dataUrl` reference until the owning workflow is identified.
- Verify path confinement and token design: generated URLs must not expose
  absolute paths, must resolve only to files already validated inside the active
  workspace, and must expire or be bounded by an eviction policy.
- Escape every browser-visible filename and header value. Check URL path
  escaping and `Content-Disposition` formatting for spaces, quotes, and
  non-ASCII names.
- Require protocol-level tests for `GET`, `HEAD`, invalid tokens, wrong methods,
  missing files, and range requests when PDF/video/large-file viewers are in
  scope.
- If a full test suite fails on an unrelated flaky test, re-run the specific
  target and record the exact full-suite failure in the final report or PR body
  instead of hiding it.

### Specialized Review: LLM Markdown / Math Rendering Changes

When a patch touches chat message Markdown, inline code, fenced code, math,
LaTeX, KaTeX, syntax highlighting, or streaming message rendering, Codex must
load `references/llm_markdown_rendering.md` and verify:

- Markdown delimiter handling happens at an AST/token boundary where possible,
  not through broad raw-string rewrites across the entire message.
- Math normalization runs only on confirmed math source. Code spans, code
  fences, shell commands, paths, URLs, currency, and prose remain literal.
- Inline and fenced code classifiers preserve real code while rendering only
  conservative math-like model artifacts as math.
- LaTeX-to-renderer compatibility is covered, especially bare `#`, `%`, `&`,
  `_`, `$`, `^`, and `~` inside text-like commands such as `\text{...}`.
- Render failures are non-fatal and expose raw source or copy affordances.
- Performance stays bounded for long messages and large fenced blocks.
- Golden tests cover delimiters, normalization, inline classifier, single-dollar
  gating, fenced-code classification, fallback behavior, and at least one
  complex mixed Markdown case.

## Delivery and PR Hygiene

For tasks where the user asks to push or open a PR, Codex owns the complete
delivery loop after the final review:

- Create or switch to a task branch with the `codex/` prefix unless the user
  requested a different branch name.
- If the active worktree has unrelated user changes, publish from a clean
  temporary worktree based on the intended base branch and carry over only the
  verified task commit.
- Stage only files that belong to the task. Use `git diff --cached --stat` and
  `git diff --cached --check` before committing.
- Run the narrow verification commands that prove the changed behavior. Run the
  broader suite when feasible; if it fails for an unrelated reason, capture the
  exact failure and run the relevant isolated test.
- Push to the official remote first when the user asks for an official PR. If
  permission is denied, push to the fork and create the PR against the official
  base branch.
- If the base moved, verify the final PR commit on the latest base and preserve
  current-base behavior found during conflict resolution.
- Write PR bodies through a file or stdin (`--body-file`) when they contain
  Markdown backticks, shell snippets, or command output. Do not pass long
  Markdown bodies through a double-quoted shell argument.
- After PR creation, read the PR back with `gh pr view --json title,body,url`
  and correct malformed bodies immediately.

---

## Reference Documents

Read these files when the situation demands deeper context:

- **`references/workflow.md`**: Detailed workflow steps, examples, and edge case handling. Read when the standard workflow needs clarification or when debugging unexpected behavior.

- **`references/prompt_templates.md`**: The exact prompt templates sent to DeepSeek (`implement_patch`, `implement_text_patch`, `fix_tests`, `review_patch`, `review_text_patch`, `expand_plan`, `implement_todo`, `review_candidate_patch`, `write_tests_for_todo`, `fix_open_bugs`, `final_acceptance_review`). Read when tweaking template behavior or troubleshooting DeepSeek output quality.

- **`references/llm_markdown_rendering.md`**: Chat Markdown, inline/fenced code, LaTeX/KaTeX compatibility, renderer fallback, performance, and golden-test guidance. Read when a task touches message rendering or model-output formatting.

---

## Quick Start Commands

The canonical MVP command sequence. Run all of these from the repository root.

When deepseek-forge is installed as a plugin, use ``${DEEPSEEK_FORGE_HOME}`` to locate the scripts:

```bash
# Prepare the runtime directory
mkdir -p .deepseek-forge

# Step 1: Collect repository context
python3 ${DEEPSEEK_FORGE_HOME}/scripts/collect_context.py \
  --task task.md \
  --output .deepseek-forge/repo_context.md

# Step 2: Generate patch via DeepSeek
python3 ${DEEPSEEK_FORGE_HOME}/scripts/deepseek_worker.py \
  --model deepseek-v4-pro \
  --task task.md \
  --context .deepseek-forge/repo_context.md \
  --output .deepseek-forge/patch.diff

# Step 3: Validate the patch before applying
python3 ${DEEPSEEK_FORGE_HOME}/scripts/apply_patch_safe.py \
  --patch .deepseek-forge/patch.diff \
  --check

# Step 4: Apply the validated patch
python3 ${DEEPSEEK_FORGE_HOME}/scripts/apply_patch_safe.py \
  --patch .deepseek-forge/patch.diff \
  --apply

# Step 5: Run the project's test and lint suite
bash ${DEEPSEEK_FORGE_HOME}/scripts/run_checks.sh
```

**Note:** Runtime artifacts are written to ``DEEPSEEK_FORGE_ARTIFACT_DIR`` (defaults to ``/tmp/deepseek-forge-{pid}/``, or ``/tmp/deepseek-forge-{session}-{pid}/`` when ``DEEPSEEK_FORGE_SESSION_ID`` is set). To keep artifacts in the target repo, set ``DEEPSEEK_FORGE_ARTIFACT_DIR=.deepseek-forge``. If using ``.deepseek-forge/`` as the artifact directory, consider adding it to ``.git/info/exclude``:

```bash
echo '.deepseek-forge/' >> .git/info/exclude
```


---

## Fix Loop Commands

When `run_checks.sh` fails, use this sequence:

```bash
# Generate a fix patch using failure log
python3 ${DEEPSEEK_FORGE_HOME}/scripts/deepseek_worker.py \
  --model deepseek-v4-pro \
  --task task.md \
  --context .deepseek-forge/repo_context.md \
  --output .deepseek-forge/fix.patch.diff \
  --template fix_tests \
  --failure-log .deepseek-forge/check.log

# Validate the fix patch
python3 ${DEEPSEEK_FORGE_HOME}/scripts/apply_patch_safe.py \
  --patch .deepseek-forge/fix.patch.diff \
  --check

# Apply the fix patch
python3 ${DEEPSEEK_FORGE_HOME}/scripts/apply_patch_safe.py \
  --patch .deepseek-forge/fix.patch.diff \
  --apply

# Re-run checks
bash ${DEEPSEEK_FORGE_HOME}/scripts/run_checks.sh
```
