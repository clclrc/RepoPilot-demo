from __future__ import annotations

from app.llm.client import LLMClient
from app.memory import MemoryDecision, MemoryStore
from app.prompts.critic_prompt import SYSTEM_PROMPT, build_user_prompt
from app.state import CriticBrief, Plan, ScoutBrief


class Critic:
    def __init__(self, llm_client: LLMClient, memory_store: MemoryStore | None = None):
        self._llm_client = llm_client
        self._memory_store = memory_store

    def review(
        self,
        task: str,
        repo_path: str,
        repo_files: list[str],
        plan: Plan,
        scout_brief: ScoutBrief | None = None,
        memory_decision: MemoryDecision | None = None,
    ) -> CriticBrief:
        planner_payload = (
            self._memory_store.build_planner_payload(memory_decision)
            if self._memory_store is not None and memory_decision is not None
            else {"planner_hints": []}
        )
        payload = self._llm_client.chat_json(
            SYSTEM_PROMPT,
            build_user_prompt(
                task,
                repo_path,
                repo_files,
                plan,
                scout_brief=scout_brief,
                planner_hints=planner_payload.get("planner_hints"),
            ),
            max_tokens=1000,
        )
        return CriticBrief(
            goal=payload.get("goal", plan.goal or task),
            search_queries=self._dedupe(payload.get("search_queries", [])),
            candidate_paths=self._dedupe(payload.get("candidate_paths", [])),
            focus_hints=self._dedupe(payload.get("focus_hints", [])),
            required_response_fields=self._dedupe(payload.get("required_response_fields", [])),
            forbidden_shortcuts=self._dedupe(payload.get("forbidden_shortcuts", [])),
            validation_focus=self._dedupe(payload.get("validation_focus", [])),
        )

    @staticmethod
    def _dedupe(values: list[str]) -> list[str]:
        deduped: list[str] = []
        for value in values:
            if isinstance(value, str) and value not in deduped:
                deduped.append(value)
        return deduped
