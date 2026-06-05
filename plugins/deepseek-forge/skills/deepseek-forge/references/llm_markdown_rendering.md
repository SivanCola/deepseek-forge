# LLM Markdown Rendering Reference

Use this reference when a task touches chat message rendering, Markdown parsing,
inline code, fenced code, math, LaTeX, KaTeX, syntax highlighting, or streaming
message display.

LLM output is not ordinary author-written Markdown. It often mixes prose,
inline code, shell snippets, LaTeX, currency, URLs, escaped delimiters, and
renderer-specific edge cases in the same message. Treat rendering work as a
parser contract and regression-matrix task, not a styling-only task.

## Core Principles

1. Parse first, normalize second, render last.
2. Do not run broad raw-string rewrites across the whole message when an AST or
   token-level boundary is available.
3. Normalize only confirmed math source. Code spans, code fences, paths, shell
   commands, URLs, and prose must remain literal.
4. Preserve user-visible source access for rendered math through copy affordance
   or hover/source fallback.
5. Prefer renderer-compatible translation over asking models to stop producing
   valid LaTeX.

## Common Failure Pattern

Real LaTeX and KaTeX differ inside text-like commands such as `\text{...}`.
In LaTeX, `\text{baryon #}` is valid because `\text` switches to text mode. In
KaTeX, `\text` is closer to a font switch, so math-special characters can still
be rejected unless escaped.

Do not treat this as a model-output bug. It is a renderer compatibility gap.
Translate valid LaTeX into the subset accepted by the installed renderer.

## Recommended Pipeline

### Markdown Boundary Layer

- Use a Markdown AST/plugin boundary for `$...$`, `$$...$$`, `\(...\)`, and
  `\[...\]` detection when possible.
- Gate single-dollar inline math with a classifier. Avoid treating `$5`,
  `$10.50`, environment variables such as `$PATH`, shell prompts, or URLs as
  math.
- Keep streaming behavior explicit. If the UI renders raw text while streaming
  and Markdown only after completion, document that contract and avoid adding
  expensive per-token re-parsing.

### Code Boundary Layer

Inline code:

- Render real code as code. Examples include `npm install`, `git status`,
  `$PATH`, `/tmp/file`, `foo.bar()`, SQL fragments, JSON, Go/JS snippets, and
  command flags.
- Render math-like inline code as math only after a conservative classifier
  confirms LaTeX commands, math delimiters, or subscript/superscript formula
  shape.
- Handle model artifacts such as `` `\(x+1\)` `` and `` `\text{baryon #}` ``
  without breaking normal code display.

Fenced code:

- `math`, `latex`, `tex`, or `katex` language tags should render as display
  math.
- Known programming/config languages should stay in the code viewer.
- Untagged fences may render as display math only when they look like formulas.
- Skip or cap classification for very large blocks so rendering stays bounded.

### LaTeX Normalization Layer

Only apply these transforms to confirmed math source:

- Strip outer delimiters: `\(...\)`, `\[...\]`, `$...$`, and `$$...$$`.
- Escape bare KaTeX-problem characters inside text-like commands such as
  `\text{...}`, `\textrm{...}`, `\textsf{...}`, and `\textbf{...}`.
- Covered characters should include `#`, `%`, `&`, `_`, `$`, `^`, and `~`.
- Never double-escape an already escaped character.
- Keep braces balanced and avoid changing command names or code spans.
- Convert renderer-specific operator gaps only when confirmed, such as bare
  `|` to `\vert` in math mode if the local renderer requires it.

### Renderer Layer

- Render with non-throwing behavior such as `throwOnError: false` so one bad
  formula does not blank the message.
- Provide a fallback that shows the raw source if rendering still fails.
- Add hover/source/copy affordance for rendered math, because rendered output can
  hide the original model text.
- Keep inline math visually inline and display math visually stable; do not let
  fallback text resize surrounding controls unpredictably.

## Test Matrix

Add golden cases before broad UI polish:

- Delimiter stripping: `\(...\)`, `\[...\]`, `$...$`, `$$...$$`, passthrough.
- LaTeX normalization: bare and escaped `#`, `$`, `&`, `%`, `_`, `^`, `~` inside
  text commands; no double escaping; supported text command aliases.
- Inline math classifier: LaTeX commands, subscript/superscript formulas,
  wrapped math, and model artifacts.
- Inline code classifier: npm/git/docker commands, SQL, Go, JS, filenames,
  paths, `$PATH`, currency, URLs, and prose.
- Single-dollar gate: `$x$` and `$E=mc^2$` render; `$5`, `$10.50`, and URL text
  do not.
- Fenced code classifier: explicit math languages, multiline formulas,
  `\begin`/`\end`, known code languages, untagged prose, and size caps.
- Error handling: invalid math falls back without breaking the full message.
- Performance: large code fences and long messages do not trigger unbounded
  parsing or repeated renderer work.

For a frontend PR, verify at least the changed renderer tests, typecheck, and a
production build. If the repo has nearby UI regression tests, run those too.

## Dependency and Bundle Hygiene

Renderer rewrites often leave stale parser dependencies behind. After changing a
Markdown/math pipeline:

- Remove unused parser/renderer packages from the package manifest and lockfile.
- Check manual chunk or bundler config for stale package names.
- Keep test-only tools in dev dependencies and call local binaries instead of
  relying on `npx`.
- If production typecheck excludes tests, add a separate test typecheck config
  rather than weakening the production config.

## PR Delivery Notes

Before publishing a rendering PR:

- Rebase or cherry-pick onto the latest intended base in a clean worktree if the
  main worktree has unrelated changes.
- Preserve current base behavior discovered during the rebase, such as deferred
  rendering or memoization.
- Run the clean-worktree verification commands and include them in the PR body.
- Read the PR back after creation to confirm title, body, base, head, draft
  state, and commit SHA.
