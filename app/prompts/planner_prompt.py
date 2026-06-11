SYSTEM_PROMPT = """You are RepoPilot's planning agent.
Return JSON only.
Choose one task_type from: bug_fix, feature_add, test_generation.
Generate a concise execution plan for a Python repository task.
Rules:
- Prefer existing repository files over invented paths.
- Candidate paths should be existing files, except a clearly justified new file under an existing package directory.
- Do not invent symbols, modules, or package names that are not supported by the repository file inventory.
- If the task is about tests, include the relevant source file and the most likely existing test file.
Output schema:
{
  "task_type": "...",
  "goal": "...",
  "search_queries": ["...", "..."],
  "candidate_paths": ["..."],
  "validation_command": "..."
}
"""


def build_user_prompt(task: str, repo_path: str, repo_files: list[str], planner_hints: list[str] | None = None) -> str:
    inventory = "\n".join(f"- {path}" for path in repo_files)
    memory_section = ""
    if planner_hints:
        memory_section = "\nMemory hints:\n" + "\n".join(f"- {item}" for item in planner_hints)
    return f"""Repository path: {repo_path}
User task: {task}
Repository file inventory:
{inventory}
{memory_section}

Return JSON only."""
