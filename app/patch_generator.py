from __future__ import annotations

import json

from app.llm.client import LLMClient
from app.prompts.patch_prompt import SYSTEM_PROMPT, build_user_prompt
from app.state import PatchFile, PatchPlan, Plan

LINE_ARRAY_ONLY_SYSTEM_PROMPT = (
    SYSTEM_PROMPT
    + "\nAdditional hard rule:\n"
    + "- Every item in files must use new_content_lines and trailing_newline.\n"
    + "- Do not use new_content in this retry.\n"
    + "- Keep reason and summary short.\n"
)


class PatchGenerator:
    def __init__(self, llm_client: LLMClient):
        self._llm_client = llm_client

    def generate(
        self,
        task: str,
        plan: Plan,
        file_contexts: dict[str, object],
        failure_context: str = "",
    ) -> PatchPlan:
        context = self._render_context(file_contexts)
        user_prompt = build_user_prompt(
            task,
            plan.task_type,
            context,
            failure_context,
            extra_guidance=plan.patch_hints,
        )
        try:
            payload = self._llm_client.chat_json(
                SYSTEM_PROMPT,
                user_prompt,
                max_tokens=5000,
            )
        except json.JSONDecodeError:
            payload = self._llm_client.chat_json(
                LINE_ARRAY_ONLY_SYSTEM_PROMPT,
                user_prompt
                + "\n\nRetry format requirement:\n"
                + "Return smaller JSON only. Every files item must include path, reason, new_content_lines, and trailing_newline. "
                + "Omit unchanged files and do not include markdown fences or commentary.",
                max_tokens=7000,
            )
        files = [
            PatchFile(
                path=item["path"],
                reason=item.get("reason", ""),
                new_content=self._coerce_new_content(item),
            )
            for item in payload.get("files", [])
            if "path" in item and self._has_supported_content(item)
        ]
        return PatchPlan(
            files=files,
            reason=payload.get("reason", ""),
            summary=payload.get("summary", ""),
        )

    @staticmethod
    def _render_context(file_contexts: dict[str, object]) -> str:
        rendered: list[str] = []
        for rel_path, snippet in file_contexts.items():
            rendered.append(
                json.dumps(
                    {
                        "path": rel_path,
                        "start_line": getattr(snippet, "start_line", 1),
                        "end_line": getattr(snippet, "end_line", 1),
                        "content": getattr(snippet, "content", ""),
                    },
                    ensure_ascii=False,
                )
            )
        if not rendered:
            return "[]"
        return "\n".join(rendered)

    @staticmethod
    def _has_supported_content(item: object) -> bool:
        return isinstance(item, dict) and (
            "new_content" in item or "new_content_lines" in item
        )

    @staticmethod
    def _coerce_new_content(item: dict[str, object]) -> str:
        new_content = item.get("new_content")
        if isinstance(new_content, str):
            return new_content
        new_content_lines = item.get("new_content_lines")
        if isinstance(new_content_lines, list):
            lines = [line if isinstance(line, str) else str(line) for line in new_content_lines]
            content = "\n".join(lines)
            if item.get("trailing_newline", True):
                content += "\n"
            return content
        raise ValueError("Patch item must include new_content or new_content_lines")
