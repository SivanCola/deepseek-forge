"""Tool: deepseek.implement_todo — Generate patch for a specific todo item."""

import re

from . import config


IMPLEMENT_TODO_SCHEMA = {
    "description": "Generate a code or text unified diff patch implementing a specific todo item using DeepSeek",
    "inputSchema": {
        "type": "object",
        "properties": {
            "todo_id": {
                "type": "string",
                "description": "The todo item id",
            },
            "todo_title": {
                "type": "string",
                "description": "The todo item title",
            },
            "todo_description": {
                "type": "string",
                "description": "The todo item description",
            },
            "todo_files": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Files to modify for this todo",
            },
            "acceptance": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Acceptance criteria",
            },
            "context": {
                "type": "string",
                "description": "Repository context",
            },
            "state_json": {
                "type": "string",
                "description": "Current state JSON (what has been completed so far)",
            },
            "output": {
                "type": "string",
                "description": "Path to write the patch file",
                "default": ".deepseek-forge/patch_todo.diff",
            },
            "template": {
                "type": "string",
                "description": "Template name: implement_todo, implement_text_patch, or auto.",
                "enum": ["implement_todo", "implement_text_patch", "auto"],
            },
        },
        "required": ["todo_id", "todo_title", "todo_description", "acceptance", "context"],
    },
}


def _is_text_todo(title: str, description: str, files: list[str]) -> bool:
    combined = f"{title}\n{description}\n" + "\n".join(files)
    combined = combined.lower()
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
    return any(re.search(pattern, combined) for pattern in patterns)


def _resolve_template(template_name: str, title: str, description: str, files: list[str]) -> str:
    if template_name != "auto":
        return template_name
    if _is_text_todo(title, description, files):
        return "implement_text_patch"
    return "implement_todo"


def handle_implement_todo(arguments: dict) -> dict:
    cfg = config.get_config()
    todo_id = arguments["todo_id"]
    todo_title = arguments["todo_title"]
    todo_description = arguments["todo_description"]
    todo_files = arguments.get("todo_files", [])
    acceptance = arguments["acceptance"]
    context = arguments["context"]
    state_json = arguments.get("state_json", "")
    output_path = arguments.get("output", ".deepseek-forge/patch_todo.diff")
    template_name = _resolve_template(
        arguments.get("template", "auto"),
        todo_title,
        todo_description,
        todo_files,
    )

    system_prompt = config.read_template(template_name)

    user_content = (
        f"# Acceptance Criteria\n\n" + "\n".join(f"- {a}" for a in acceptance) +
        f"\n\n# Todo Item\n\n"
        f"**ID:** {todo_id}\n"
        f"**Title:** {todo_title}\n"
        f"**Description:** {todo_description}\n"
        f"**Files:** {', '.join(todo_files)}\n"
        f"\n# Repository Context\n\n{context}"
    )
    if state_json:
        user_content += f"\n\n# Current State\n\n{state_json}"

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]

    request_body = config.build_request_body(
        cfg["model"], messages, cfg["reasoning_effort"]
    )
    raw_response = config.call_api(
        cfg["endpoint"], cfg["api_key"], request_body, cfg["timeout"]
    )
    diff_text = config.extract_diff(raw_response)

    output_path = config.validate_output_path(output_path)
    config.ensure_output_dir(output_path)
    with open(output_path, "w") as f:
        f.write(diff_text)

    lines = diff_text.count("\n") + 1
    return {
        "patch_path": output_path,
        "patch_size": len(diff_text),
        "lines": lines,
        "template": template_name,
    }
