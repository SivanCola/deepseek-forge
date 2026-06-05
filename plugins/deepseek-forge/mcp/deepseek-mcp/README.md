# deepseek-forge-mcp

MCP server used by `deepseek-forge`.

It exposes DeepSeek-backed tools for plan generation, code/text patch generation, fix patches, patch review, and forward-development loops.

## Configuration

Runtime configuration comes from environment variables, not from `config.example.toml`.
The plugin `.mcp.json` forwards the public DeepSeek env surface below. Blank
optional values fall back to defaults.

| Variable | Required | Default |
|---|---:|---|
| `DEEPSEEK_API_KEY` | Yes | none |
| `DEEPSEEK_MODEL` | No | `deepseek-v4-pro` |
| `DEEPSEEK_REASONING_EFFORT` | No | `max` |
| `DEEPSEEK_ENABLE_1M_CONTEXT` | No | `true` |

## Tools

| Tool | Purpose |
|---|---|
| `deepseek.plan` | Create an implementation plan. |
| `deepseek.implement` | Generate a code or text unified diff patch. `template=auto` selects `implement_text_patch` for docs/text edits. |
| `deepseek.fix_tests` | Generate a fix patch from failure logs. |
| `deepseek.review_patch` | Review a code or text patch. `template=auto` selects `review_text_patch` for docs/text edits. |
| `deepseek.explain_patch` | Explain a patch. |
| `deepseek.expand_plan` | Expand a task into acceptance criteria, plan, and todos. |
| `deepseek.implement_todo` | Generate a code or text patch for a todo. Uses `template=auto` by default. |
| `deepseek.review_candidate_patch` | Review a candidate code or text todo patch. Uses `template=auto` by default. |
| `deepseek.write_tests_for_todo` | Write tests for a todo item. |
| `deepseek.fix_open_bugs` | Generate a fix patch for open bugs. |
| `deepseek.final_acceptance_review` | Assess the final diff against acceptance criteria. |
| `deepseek.forward_development_loop` | Run the local Codex-regulated development loop. Accepts Codex-authored acceptance/plan/todos, defaults to dry-run preview, and returns state/artifact paths, `summary.next_action`, `resume_arguments`, and `apply_arguments`; pass returned `artifact_dir` with `resume=true` to continue. |
| `deepseek.health_check` | Run local plugin readiness diagnostics without calling the DeepSeek API or exposing secrets. |
| `deepseek.loop_status` | Read loop `state.json` by `artifact_dir` or `artifact_base` + `thread_id` + `run_id` without running DeepSeek. |
| `deepseek.record_review_bugs` | Append Codex review findings to loop `state.json` and `bugs.md`, returning reusable resume/apply arguments so a resumed loop can ask DeepSeek for fix patches. |

See the plugin [README.md](../../README.md) for normal usage.
