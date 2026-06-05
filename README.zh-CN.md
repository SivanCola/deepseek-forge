<div align="center">

# deepseek-forge

**让 Codex 把 DeepSeek 当作安全的 patch 生成器使用。**

Codex 负责计划和验证。DeepSeek 返回 unified diff。最终控制权仍在本地。

<a href="./README.md">English</a> · <strong>简体中文</strong>

![plugin](https://img.shields.io/badge/codex-plugin-24292f)
![version](https://img.shields.io/badge/version-v0.3.0-blue)
![python](https://img.shields.io/badge/python-%3E%3D3.11-3776ab)
![tests](https://img.shields.io/badge/tests-551%20passing-2ea44f)
![license](https://img.shields.io/badge/license-MIT-6f42c1)

</div>

## 快速开始

1. 从 Git marketplace 安装：

```bash
codex plugin marketplace add https://github.com/SivanCola/deepseek-forge.git --ref main
codex plugin add deepseek-forge@deepseek-forge
```

这是普通使用时的推荐安装方式，因为 Codex 可以刷新 Git marketplace snapshot。

安装完成后，可以在 Codex 插件菜单中看到 DeepSeek Forge：

![Codex 插件菜单中的 DeepSeek Forge](./docs/assets/codex-plugin-picker.svg)

如果是本地开发插件，请 clone 仓库并从本地 marketplace 重装：

```bash
git clone git@github.com:SivanCola/deepseek-forge.git
cd deepseek-forge
scripts/reinstall-local-plugin.sh
```

如果你在开发时使用 Codex App 的插件管理界面，请导入 clone 下来的仓库根目录。

2. 设置 DeepSeek API Key：

写入到 `~/.zshrc`：

```bash
echo 'export DEEPSEEK_API_KEY="your-deepseek-api-key"' >> ~/.zshrc
echo 'export DEEPSEEK_MODEL="deepseek-v4-pro"' >> ~/.zshrc
echo 'export DEEPSEEK_REASONING_EFFORT="max"' >> ~/.zshrc
echo 'export DEEPSEEK_ENABLE_1M_CONTEXT="true"' >> ~/.zshrc
source ~/.zshrc
```

或者写入 `~/.profile`：

```bash
echo 'export DEEPSEEK_API_KEY="your-deepseek-api-key"' >> ~/.profile
echo 'export DEEPSEEK_MODEL="deepseek-v4-pro"' >> ~/.profile
echo 'export DEEPSEEK_REASONING_EFFORT="max"' >> ~/.profile
echo 'export DEEPSEEK_ENABLE_1M_CONTEXT="true"' >> ~/.profile
source ~/.profile
```

3. 在目标仓库里打开 Codex，然后输入：

```text
Use the deepseek-forge skill to implement:
<描述功能或 bug 修复需求>
```

Codex 会收集上下文、让 DeepSeek 生成 patch、校验并审查 patch、应用改动、运行检查；如果检查失败，会请求 DeepSeek 生成修复 patch。

## 触发用法

为了稳定触发，请明确提到 `deepseek-forge` 或 `DeepSeek`：

```text
用 deepseek-forge 处理这个任务：
<任务描述>
```

也可以使用这些说法：

- `use deepseek`
- `delegate this to DeepSeek`
- `让 DeepSeek 生成 patch`
- `用 DeepSeek 修复这些测试失败`
- `让 DeepSeek review 这个 patch`
- `DeepSeek 只生成 patch，Codex 负责审查、应用和测试`
- `让 DeepSeek 修改文档 / README / changelog / 文案，Codex 审查并应用`

## 配置

只有 `DEEPSEEK_API_KEY` 必填。

| 变量 | 必填 | 默认值 | 用途 |
|---|---:|---|---|
| `DEEPSEEK_API_KEY` | 是 | 无 | DeepSeek API Key。 |
| `DEEPSEEK_MODEL` | 否 | `deepseek-v4-pro` | 用于生成 patch 的模型。 |
| `DEEPSEEK_REASONING_EFFORT` | 否 | `max` | `high` 或 `max`。兼容值：`low` / `medium` -> `high`，`xhigh` -> `max`。 |
| `DEEPSEEK_ENABLE_1M_CONTEXT` | 否 | `true` | 启用更大的上下文收集。设为 `false` 可降低成本和延迟。 |
| `DEEPSEEK_FORGE_HOME` | 否 | 已安装插件中的 `skills/deepseek-forge` | deepseek-forge 的 skill 根目录，也就是包含 `SKILL.md` 和 `references/prompt_templates.md` 的目录。 |
| `DEEPSEEK_FORGE_SESSION_ID` | 否 | 无 | 可选的单次对话命名空间，用于默认产物路径。 |
| `DEEPSEEK_FORGE_ARTIFACT_DIR` | 否 | `/tmp/deepseek-forge/` | 运行时产物基础目录；会自动追加 repo/thread/run 隔离子目录。设置为 `.deepseek-forge` 可把产物保留在目标仓库中。 |
| `DEEPSEEK_FORGE_LOCK_PATH` | 否 | `.git/deepseek-forge.lock` | apply/check 等操作使用的仓库级锁目录。 |
| `DEEPSEEK_FORGE_DISABLE_REPO_LOCK` | 否 | 未设置 | 只有明确确认安全时，才设为 `1` 绕过仓库锁。 |
| `DEEPSEEK_FORGE_DRY_RUN` | 否 | 未设置 | 为 truthy 时，正向开发循环只生成、审查和校验 patch，不应用到工作区。 |

启用 1M 上下文时，默认收集上限为 200 个文件、500,000 字节。关闭后默认上限为 80 个文件、120,000 字节。

Codex App 的 MCP 配置会显式转交公开 DeepSeek 环境变量：
`DEEPSEEK_API_KEY`、`DEEPSEEK_MODEL`、`DEEPSEEK_REASONING_EFFORT`、
`DEEPSEEK_ENABLE_1M_CONTEXT`。可选变量为空时会回退到上表默认值，不会让
MCP server 因空字符串配置失败。

## 执行流程

```text
1. Codex 生成计划。
2. Codex 对任务分类：patch、patch review 或 PR branch topology。
3. Codex 收集仓库上下文：按模式收集完整源码或轻量元数据。
4. patch 任务中，DeepSeek 返回 unified diff；topology 任务中，本地脚本生成 dry-run 分支拆分计划。
5. Codex 校验并审查输出。
6. Codex 安全地应用结果：patch 或分支命令。
7. Codex 运行检查。
8. 如果检查失败，Codex 把脱敏日志发给 DeepSeek 生成修复 patch。
9. 如果 Codex 或 DeepSeek review 已记录 open bugs，且没有 pending todos，
   Codex 会先调用 `fix_open_bugs` 生成修复 patch，再继续检查。
10. 如果最终验收建议 `retry`，Codex 会把剩余问题排成新的 pending todos，
   再进入下一轮实施，直到验收通过或达到最大循环次数。
```

DeepSeek 不执行命令、不编辑文件、不应用 patch、不提交代码。它只返回文本 diff。

## 交付纪律

当任务要求推送分支或创建 PR 时，deepseek-forge 会把交付视为 patch 验证之后
由 Codex 独立负责的阶段：

- 创建范围明确的任务分支，默认使用 `codex/` 前缀。
- 如果当前 worktree 有无关用户改动，从目标 base 创建临时干净 worktree 发布。
- 只 stage 本任务相关文件，commit 前检查 `git diff --cached --stat` 和
  `git diff --cached --check`。
- 对改动行为运行 targeted checks；可行时再运行更大的测试/构建。若大套件因
  无关 flaky 失败，要记录精确失败，并单独重跑该失败测试。
- 用户要求官方 PR 时，优先推送官方 remote；只有权限不足时才退回 fork head。
- 如果 base branch 已经前进，最终 PR commit 必须在最新 base 上重新验证，而不是
  只验证旧本地分支。
- PR body 中包含 Markdown 反引号或命令输出时，用 `--body-file` 或 stdin 创建，
  不要把长 Markdown 放进双引号 shell 参数；创建后用 `gh pr view` 读回确认。

对于 desktop / webview / media preview 类任务，Codex 还需要额外安全审查：
大型本地媒体应使用受控 URL 或 streaming handler，避免通过 base64 JSON IPC
搬运；发放 URL 前必须确认 workspace 路径约束；token 必须有过期或容量边界；
文件名和响应头要用结构化 API 转义；涉及 PDF 等大文件 viewer 时，测试应覆盖
`GET`、`HEAD`、无效 token、错误 method，以及 range request。

## LLM 输出渲染纪律

聊天 Markdown 会被当作 parser / renderer 契约处理，而不是普通 UI 样式问题。
当任务涉及 Markdown、inline code、fenced code、LaTeX、KaTeX 或数学公式渲染时，
deepseek-forge 会进入额外审查路径：

- 优先保护代码字面量：shell 命令、路径、`$PATH`、URL、JSON、SQL、
  JavaScript、Go、文件名和货币金额不能被误判为 math。
- 在 Markdown AST、token 或组件边界识别 math，避免对整段原始消息做大范围
  字符串重写。
- 只对已确认的 math source 做 normalize，包括 `\text{baryon #}` 这类
  LaTeX 到 KaTeX 的兼容转换。
- math renderer 失败时必须非致命，并保留 source / copy 能力。
- 必须补 golden tests：delimiter stripping、normalization、inline code vs math
  分类、单美元符号 gating、fenced code 检测，以及大代码块性能边界。

## Patch Review

使用 `deepseek.review_patch` MCP 工具，或通过 `patch_review_task` 分类，让 DeepSeek 审查已有 patch。该流程和标准 patch 生成流程一致，但会使用 `review_patch` prompt 模板。DeepSeek 会返回结构化 review，包括正确性问题、风格建议和安全标记。

## PR 分支拓扑模式

当多个 PR 共享同一个 head SHA，例如堆叠分支或串联分支需要拆成独立 review 时，deepseek-forge 可以检测拓扑并生成安全的分支拆分计划。

### 适用场景

- 多个 PR 指向同一个 commit SHA 和同一个 base ref
- 需要把一个累计分支拆成多个可独立 review 的 PR 分支
- 需要通过 branch surgery 隔离每个 PR 的文件改动

### 工作流

1. **任务分类。** `task_classifier.py` 检测 `pr_branch_topology_task` 并路由到 branch surgery 模式。
2. **轻量上下文。** `collect_context.py --mode pr-branch-topology` 只收集 Git/PR 元数据，不包含源码，从而保持 payload 较小。
3. **拆分计划生成。** `branch_surgery.py` 分析共享 head、计算每个 PR 的 commit 范围和文件列表，并生成安全 push 命令。
4. **人工审查。** 生成的计划仅为 dry-run。执行前需要人工审查每条拆分命令。
5. **推送后验证。** checklist 会逐个 PR 确认 commits、files、head SHA 和 base ref。

### 安全保证

- **只生成 dry-run。** `branch_surgery.py` 不会自动执行 Git 变更。不会 commit，也不会 push。
- **Force-with-lease。** 每条 push 命令都使用 `--force-with-lease=<remote-ref>:<expected-sha>`，确保远端 ref 和预期一致后才允许覆盖。
- **Manual-review fallback。** 如果多个 PR 同时共享 base 和 head，commit 隔离不可能自动完成；cherry-pick 和 push 命令会被注释，直到人工确认拆分。
- **Shell-safe 命令渲染。** 生成 shell 命令前会校验 PR refs、commit SHAs、PR numbers 和 remotes；分支名使用保守 ref 白名单。
- **Fork-aware push 和 rollback。** fork PR 会使用解析出的 fork remote 或 SSH URL 生成 fetch、push 和 rollback 指令。
- **Human-in-the-loop。** 所有命令都需要审查后手动执行。

### 手动用法

```bash
# 检测共享 head 并生成拆分计划（通过 gh CLI 自动获取 PR）
python3 ${DEEPSEEK_FORGE_HOME}/scripts/branch_surgery.py \
  --output .deepseek-forge/branch_surgery.md

# 也可以预先收集 PR 数据并显式传入
python3 ${DEEPSEEK_FORGE_HOME}/scripts/collect_context.py \
  --mode pr-branch-topology \
  --task task.md \
  --output .deepseek-forge/repo_context.md

python3 ${DEEPSEEK_FORGE_HOME}/scripts/branch_surgery.py \
  --output .deepseek-forge/branch_surgery.md \
  --pr-list "$(gh pr list --json number,title,headRefName,baseRefName,headRefOid,baseRefOid,state,url,headRepository,headRepositoryOwner --state open --limit 50)"
```

## 生成文件

运行时文件写入 `DEEPSEEK_FORGE_ARTIFACT_DIR`，默认 `/tmp/deepseek-forge-{pid}/`；如果设置了 `DEEPSEEK_FORGE_SESSION_ID`，则默认路径为 `/tmp/deepseek-forge-{session}-{pid}/`。设置 `DEEPSEEK_FORGE_ARTIFACT_DIR=.deepseek-forge` 可将产物保留在目标仓库中，也可以设置成任意自定义路径。

## 并发使用

多个 Codex 对话可以同时使用已安装的插件。如果它们操作的是不同仓库或不同 git worktree，通常不需要额外配置。

如果多个对话操作同一个 repository worktree，deepseek-forge 会用仓库级锁保护写操作。默认锁目录是 `.git/deepseek-forge.lock`；非 Git 目录下会退回到 `.deepseek-forge/deepseek-forge.lock`。`apply_patch_safe.py --apply` 和 `run_checks.sh` 会获取这个锁，避免多个会话同时 apply patch 或覆盖 check log。

为了让不同对话的产物路径更清晰，可以设置单次会话 id：

```bash
export DEEPSEEK_FORGE_SESSION_ID="codex-$(date +%Y%m%d-%H%M%S)"
```

如果使用 `.deepseek-forge/` 作为产物目录，建议把它加入 `.git/info/exclude`，避免进入版本控制：

```bash
echo '.deepseek-forge/' >> .git/info/exclude
```

| 文件 | 用途 |
|---|---|
| `plan.md` | Codex 生成的实现计划。 |
| `acceptance.md` | 正向开发的人类可读验收标准。 |
| `todo.md` | 正向开发 todo 列表和状态。 |
| `seed_acceptance.json` / `seed_plan.md` / `seed_todos.json` | 传给 `deepseek.forward_development_loop` 的 Codex-authored seed plan 文件。 |
| `bugs.md` | 正向开发 open bugs，由 Codex / 检查结果写入。 |
| `state.json` | 正向开发机器可读状态。 |
| `repo_context.md` | 发送给 DeepSeek 的上下文。 |
| `patch.diff` | 主 patch。 |
| `patch_{todo_id}_{loop}.diff` | 正向开发的 per-todo patch。 |
| `fix.patch.diff` / `fix_{loop}.diff` | 检查失败后生成的修复 patch。 |
| `check.log` / `check_{loop}.log` | 测试、lint、typecheck 输出。 |

## 可选：手动调试

大多数情况下应让 Codex 自动运行 Skill。插件开发或排障时，可以手动运行同样的步骤。

当 deepseek-forge 作为插件安装时，使用 ``${DEEPSEEK_FORGE_HOME}`` 定位脚本：

```bash
mkdir -p .deepseek-forge

python3 ${DEEPSEEK_FORGE_HOME}/scripts/collect_context.py \
  --task task.md \
  --output .deepseek-forge/repo_context.md

python3 ${DEEPSEEK_FORGE_HOME}/scripts/deepseek_worker.py \
  --model deepseek-v4-pro \
  --task task.md \
  --context .deepseek-forge/repo_context.md \
  --output .deepseek-forge/patch.diff

python3 ${DEEPSEEK_FORGE_HOME}/scripts/dev_loop.py \
  --task task.md \
  --model deepseek-v4-pro \
  --dry-run

# 使用 Codex 已写好的验收标准、计划和 todo，跳过 DeepSeek 任务展开
python3 ${DEEPSEEK_FORGE_HOME}/scripts/dev_loop.py \
  --task task.md \
  --acceptance codex_acceptance.json \
  --plan codex_plan.md \
  --todos codex_todos.json \
  --model deepseek-v4-pro \
  --dry-run

python3 ${DEEPSEEK_FORGE_HOME}/scripts/apply_patch_safe.py --patch .deepseek-forge/patch.diff --check
python3 ${DEEPSEEK_FORGE_HOME}/scripts/apply_patch_safe.py --patch .deepseek-forge/patch.diff --apply
bash ${DEEPSEEK_FORGE_HOME}/scripts/run_checks.sh
```

MCP 调用方应保存 `deepseek.forward_development_loop` 返回的 `artifact_dir`。
后续传回同一个 `artifact_dir` 并设置 `resume=true`，即可继续同一个 run。
也可以同时传稳定的 `artifact_base`、`thread_id` 和 `run_id`。
返回结果包含 `summary` 和顶层 `next_action`，Codex 可以据此决定下一步是
review preview patches、记录 review bugs、resume bug fixing，还是完成任务。
返回结果也包含 `resume_arguments` 和 `apply_arguments`，Codex 可以直接传回
`deepseek.forward_development_loop` 继续同一个 run。
使用 `dry_run=false` resume 时，循环会应用已经通过审查的 preview patch，
然后运行项目检查和最终验收；不会要求 DeepSeek 重新生成同一份实现。

如果 Codex 审查 preview patch 或最终结果时发现 bug，调用
`deepseek.record_review_bugs` 并传入同一个 `artifact_dir`。该工具会把 open
bugs 追加到 `state.json` 并更新 `bugs.md`；随后 resume
`deepseek.forward_development_loop`，让 DeepSeek 在 Codex 控制下生成修复
patch。该工具也会返回 `resume_arguments` 和 `apply_arguments`，方便 Codex
继续同一个 run，而不用手动重组 locator 参数。

如果是在 deepseek-forge 仓库内部开发或调试，请使用插件包内的 skill 脚本路径：

```bash
mkdir -p .deepseek-forge

python3 plugins/deepseek-forge/skills/deepseek-forge/scripts/collect_context.py \
  --task task.md \
  --output .deepseek-forge/repo_context.md

python3 plugins/deepseek-forge/skills/deepseek-forge/scripts/deepseek_worker.py \
  --model deepseek-v4-pro \
  --task task.md \
  --context .deepseek-forge/repo_context.md \
  --output .deepseek-forge/patch.diff

python3 plugins/deepseek-forge/skills/deepseek-forge/scripts/apply_patch_safe.py --patch .deepseek-forge/patch.diff --check
python3 plugins/deepseek-forge/skills/deepseek-forge/scripts/apply_patch_safe.py --patch .deepseek-forge/patch.diff --apply
bash plugins/deepseek-forge/skills/deepseek-forge/scripts/run_checks.sh
```

高级调试环境变量：

| 变量 | 用途 |
|---|---|
| `DEEPSEEK_TEMPLATE_PATH` | 覆盖 prompt 模板自动检测路径。 |
| `CHECK_COMMANDS` | 覆盖 `run_checks.sh` 的执行命令。 |

## MCP 工具

插件包含 `deepseek-forge-mcp` server，提供以下工具：

| 工具 | 用途 |
|---|---|
| `deepseek.plan` | 生成实现计划。 |
| `deepseek.implement` | 生成代码或文本 patch。`template=auto` 会为文档/文本任务选择 `implement_text_patch`。 |
| `deepseek.fix_tests` | 根据失败日志生成修复 patch。 |
| `deepseek.review_patch` | 审查代码或文本 patch。`template=auto` 会为文档/文本 patch 选择 `review_text_patch`。 |
| `deepseek.explain_patch` | 解释 patch。 |
| `deepseek.expand_plan` | 把任务展开成验收标准、计划和 todos。 |
| `deepseek.implement_todo` | 为单个 todo 生成代码或文本 patch，默认使用 `template=auto`。 |
| `deepseek.review_candidate_patch` | 审查候选代码或文本 patch，默认使用 `template=auto`。 |
| `deepseek.write_tests_for_todo` | 为 todo 生成测试 patch。 |
| `deepseek.fix_open_bugs` | 为 open bugs 生成修复 patch。 |
| `deepseek.final_acceptance_review` | 按验收标准做最终评估。 |
| `deepseek.forward_development_loop` | 启动本地 Codex-regulated 开发循环。可接收 Codex 编写的 acceptance/plan/todos，默认 dry-run preview，并返回 state/artifact 路径、`summary.next_action`、`resume_arguments` 和 `apply_arguments`；传回返回的 `artifact_dir` + `resume=true` 可继续同一个 run。 |
| `deepseek.health_check` | 执行本地插件可用性预检；不调用 DeepSeek API，也不会暴露密钥。 |
| `deepseek.loop_status` | 按 `artifact_dir` 或 `artifact_base` + `thread_id` + `run_id` 只读查询 loop `state.json`，不会运行 DeepSeek。 |
| `deepseek.record_review_bugs` | 把 Codex review findings 追加到 loop `state.json` 和 `bugs.md`，并返回可复用的 resume/apply 参数，方便 resume 后让 DeepSeek 生成修复 patch。 |

## 验证本仓库

```bash
python3 -m unittest discover -s tests -v
scripts/check-plugin-package.sh --clean
```

修改插件包文件后，重新安装本地插件：

```bash
scripts/reinstall-local-plugin.sh
```

如果只想做 smoke test、不影响真实 Codex 配置：

```bash
tmp_home="$(mktemp -d)"
CODEX_HOME="$tmp_home" scripts/reinstall-local-plugin.sh
rm -rf "$tmp_home"
```

当前本地结果：`551 tests, 0 failures`。

## License

本项目基于 MIT License 发布。完整协议文本见 [LICENSE](./LICENSE)。
