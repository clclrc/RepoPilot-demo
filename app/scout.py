from __future__ import annotations

from app.llm.client import LLMClient
from app.memory import MemoryDecision, MemoryStore
from app.prompts.scout_prompt import SYSTEM_PROMPT, build_user_prompt
from app.state import ScoutBrief


class Scout:
    def __init__(self, llm_client: LLMClient, memory_store: MemoryStore | None = None):
        self._llm_client = llm_client
        self._memory_store = memory_store

    def explore(
        self,
        task: str,
        repo_path: str,
        repo_files: list[str],
        memory_decision: MemoryDecision | None = None,
    ) -> ScoutBrief:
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
                planner_hints=planner_payload.get("planner_hints"),
            ),
            max_tokens=900,
        )
        return ScoutBrief(
            goal=payload.get("goal", task),
            search_queries=self._dedupe(payload.get("search_queries", [])),
            candidate_paths=self._dedupe(payload.get("candidate_paths", [])),
            focus_hints=self._dedupe(payload.get("focus_hints", [])),
            risk_notes=self._dedupe(payload.get("risk_notes", [])),
        )

    @staticmethod
    def _dedupe(values: list[str]) -> list[str]:
        deduped: list[str] = []
        for value in values:
            if isinstance(value, str) and value not in deduped:
                deduped.append(value)
        return deduped
