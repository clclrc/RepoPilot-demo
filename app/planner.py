from __future__ import annotations

from app.llm.client import LLMClient
from app.memory import MemoryDecision, MemoryStore
from app.prompts.planner_prompt import SYSTEM_PROMPT, build_user_prompt
from app.state import Plan


class Planner:
    SUPPORTED_TASK_TYPES = {"bug_fix", "feature_add", "test_generation"}
    DEFAULT_MAX_TOKENS = 1600

    def __init__(self, llm_client: LLMClient, memory_store: MemoryStore | None = None):
        self._llm_client = llm_client
        self._memory_store = memory_store

    def build_plan(
        self,
        task: str,
        repo_path: str,
        repo_files: list[str],
        memory_decision: MemoryDecision | None = None,
        extra_hints: list[str] | None = None,
        extra_search_queries: list[str] | None = None,
        extra_candidate_paths: list[str] | None = None,
    ) -> Plan:
        planner_payload = (
            self._memory_store.build_planner_payload(memory_decision)
            if self._memory_store is not None and memory_decision is not None
            else {"planner_hints": [], "suggested_search_queries": []}
        )
        planner_hints = self._dedupe(list(planner_payload.get("planner_hints", [])) + list(extra_hints or []))
        payload = self._llm_client.chat_json(
            SYSTEM_PROMPT,
            build_user_prompt(
                task,
                repo_path,
                repo_files,
                planner_hints=planner_hints,
            ),
            max_tokens=self.DEFAULT_MAX_TOKENS,
        )
        task_type = payload.get("task_type", "feature_add")
        if task_type not in self.SUPPORTED_TASK_TYPES:
            task_type = "feature_add"
        memory_candidate_paths = memory_decision.suggested_files if memory_decision is not None else []
        memory_search_queries = planner_payload.get("suggested_search_queries", []) if memory_decision is not None else []
        candidate_paths = self._normalize_candidate_paths(
            list(extra_candidate_paths or []) + list(payload.get("candidate_paths", [])) + list(memory_candidate_paths),
            repo_files,
        )
        return Plan(
            task_type=task_type,
            goal=payload.get("goal", task),
            search_queries=self._dedupe(
                list(extra_search_queries or []) + list(payload.get("search_queries", [])) + list(memory_search_queries)
            ),
            candidate_paths=candidate_paths,
            validation_command=payload.get("validation_command", ""),
        )

    @staticmethod
    def _normalize_candidate_paths(candidate_paths: list[str], repo_files: list[str]) -> list[str]:
        repo_file_set = set(repo_files)
        normalized: list[str] = []
        for path in candidate_paths:
            if not isinstance(path, str):
                continue
            clean = path.strip().lstrip("./")
            if not clean:
                continue
            if clean in repo_file_set:
                normalized.append(clean)
                continue
            parent = clean.rsplit("/", 1)[0] if "/" in clean else ""
            if clean.endswith(".py") and any(file_path.startswith(parent + "/") for file_path in repo_files):
                normalized.append(clean)
        deduped: list[str] = []
        for path in normalized:
            if path not in deduped:
                deduped.append(path)
        return deduped

    @staticmethod
    def _dedupe(values: list[str]) -> list[str]:
        deduped: list[str] = []
        for value in values:
            if isinstance(value, str) and value not in deduped:
                deduped.append(value)
        return deduped
