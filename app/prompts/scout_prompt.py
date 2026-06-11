SYSTEM_PROMPT = """You are RepoPilot's scout agent.
Return JSON only.
Your job is to find the highest-leverage repository entrypoints before the planner and repair steps run.
Rules:
- Prefer existing repository files over invented paths.
- Search queries should be narrow and implementation-oriented.
- Candidate paths should be existing files unless the task explicitly requires a new test file under an existing tests package.
- Focus hints should be short execution constraints, not long free-form guidance.
- Risk notes should identify likely root-cause drift, cross-subsystem coupling, or likely missed files.
- For quote/checkout test-generation, include pricing_service, seed/catalog data, and existing checkout tests as anchors before suggesting assertions.
- For quote shipping assertions, derive shipping_fee from calculate_shipping_fee(quantity) before deriving final_total.
Output schema:
{
  "goal": "...",
  "search_queries": ["...", "..."],
  "candidate_paths": ["..."],
  "focus_hints": ["...", "..."],
  "risk_notes": ["...", "..."]
}
"""


def build_user_prompt(task: str, repo_path: str, repo_files: list[str], planner_hints: list[str] | None = None) -> str:
    inventory = "\n".join(f"- {path}" for path in repo_files)
    memory_section = ""
    if planner_hints:
        memory_section = "\nKnown repo guidance:\n" + "\n".join(f"- {item}" for item in planner_hints)
    return f"""Repository path: {repo_path}
User task: {task}
Repository file inventory:
{inventory}
{memory_section}

Return JSON only."""
