"""Tool: deepseek.review_candidate_patch — Review a candidate implementation patch."""

import re

from . import config


REVIEW_CANDIDATE_SCHEMA = {
    "description": "Review a candidate code or text patch against a todo item and acceptance criteria",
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
            "acceptance": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Acceptance criteria",
            },
            "patch": {
                "type": "string",
                "description": "The candidate unified diff patch to review",
            },
            "context": {
                "type": "string",
                "description": "Optional repository context",
            },
            "template": {
                "type": "string",
                "description": "Template name: review_candidate_patch, review_text_patch, or auto.",
                "enum": ["review_candidate_patch", "review_text_patch", "auto"],
            },
        },
        "required": ["todo_id", "todo_title", "todo_description", "acceptance", "patch"],
    },
}


def _is_text_patch(title: str, description: str, patch: str, context: str = "") -> bool:
    combined = f"{title}\n{description}\n{patch}\n{context}".lower()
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


def _resolve_template(template_name: str, title: str, description: str,
                      patch: str, context: str = "") -> str:
    if template_name != "auto":
        return template_name
    if _is_text_patch(title, description, patch, context):
        return "review_text_patch"
    return "review_candidate_patch"


def handle_review_candidate_patch(arguments: dict) -> dict:
    cfg = config.get_config()
    todo_id = arguments["todo_id"]
    todo_title = arguments["todo_title"]
    todo_description = arguments["todo_description"]
    acceptance = arguments["acceptance"]
    patch = arguments["patch"]
    context = arguments.get("context", "")
    template_name = _resolve_template(
        arguments.get("template", "auto"),
        todo_title,
        todo_description,
        patch,
        context,
    )

    system_prompt = config.read_template(template_name)

    user_content = (
        f"# Todo Item\n\n"
        f"**ID:** {todo_id}\n**Title:** {todo_title}\n**Description:** {todo_description}\n"
        f"\n# Acceptance Criteria\n\n" + "\n".join(f"- {a}" for a in acceptance) +
        f"\n\n# Candidate Patch\n\n{patch}"
    )
    if context:
        user_content += f"\n\n# Repository Context\n\n{context}"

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
    result = config.extract_json(raw_response)
    result.setdefault("template", template_name)
    return result
