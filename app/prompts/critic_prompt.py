from __future__ import annotations

import json

from app.state import Plan, ScoutBrief


SYSTEM_PROMPT = """You are RepoPilot's critic agent.
Return JSON only.
Your job is to review a draft execution plan before code generation and surface the highest-value first-patch constraints for high-risk test-generation tasks.
Rules:
- Prefer existing repository files over invented paths.
- Keep search queries narrow and implementation-oriented.
- Candidate paths should be existing files, except a clearly justified new test file under an existing tests package.
- Focus hints should be short execution constraints, not free-form essays.
- required_response_fields should list exact public response fields that must stay aligned across service, serializer, and schema when the task or nearby tests depend on them.
- forbidden_shortcuts should call out fake failure seams, tests-only patches when app code is still broken, manual reproduction of side effects owned by application entrypoints, or quote-specific drift leaking into non-quote tasks.
- validation_focus should name the file groups, assertion clusters, or public contracts that must pass together.
- For quote and checkout projection tasks, keep service + serializer + schema aligned.
- For order-detail projection tasks, preserve existing audit fields while adding the requested projection fields.
- For rollback tasks, use the existing failure seam and restore pre-call state instead of inventing new hooks.
Output schema:
{
  "goal": "...",
  "search_queries": ["...", "..."],
  "candidate_paths": ["..."],
  "focus_hints": ["...", "..."],
  "required_response_fields": ["...", "..."],
  "forbidden_shortcuts": ["...", "..."],
  "validation_focus": ["...", "..."]
}
"""


def build_user_prompt(
    task: str,
    repo_path: str,
    repo_files: list[str],
    plan: Plan,
    scout_brief: ScoutBrief | None = None,
    planner_hints: list[str] | None = None,
) -> str:
    inventory = "\n".join(f"- {path}" for path in repo_files)
    plan_payload = json.dumps(
        {
            "task_type": plan.task_type,
            "goal": plan.goal,
            "search_queries": plan.search_queries,
            "candidate_paths": plan.candidate_paths,
            "validation_command": plan.validation_command,
        },
        ensure_ascii=False,
        indent=2,
    )
    scout_section = ""
    if scout_brief is not None:
        scout_section = "\nScout brief:\n" + json.dumps(
            {
                "goal": scout_brief.goal,
                "search_queries": scout_brief.search_queries,
                "candidate_paths": scout_brief.candidate_paths,
                "focus_hints": scout_brief.focus_hints,
                "risk_notes": scout_brief.risk_notes,
            },
            ensure_ascii=False,
            indent=2,
        )
    memory_section = ""
    if planner_hints:
        memory_section = "\nKnown repo guidance:\n" + "\n".join(f"- {item}" for item in planner_hints)
    return f"""Repository path: {repo_path}
User task: {task}
Draft plan:
{plan_payload}
Repository file inventory:
{inventory}
{scout_section}
{memory_section}

Return JSON only."""
