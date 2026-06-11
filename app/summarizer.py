from __future__ import annotations

from app.state import TaskState


class Summarizer:
    def summarize(self, state: TaskState) -> str:
        lines = [
            f"Task: {state.task}",
            f"Task type: {state.task_type or 'unknown'}",
        ]
        if state.plan:
            lines.append(f"Goal: {state.plan.goal}")
        if state.patch_plan:
            lines.append(f"Patch summary: {state.patch_plan.summary or state.patch_plan.reason or 'No summary provided.'}")
            lines.append(
                "Files: "
                + (", ".join(item.path for item in state.patch_plan.files) if state.patch_plan.files else "No files proposed.")
            )
        if state.patch_result:
            lines.append(f"Patch apply: {state.patch_result.message}")
        if state.command_result:
            lines.append(
                f"Validation: exit_code={state.command_result.exit_code}, command={state.command_result.command}"
            )
        elif state.patch_result and state.patch_result.dry_run:
            lines.append("Validation: skipped in dry-run mode.")
        if state.failure_summary:
            lines.append(f"Failure summary: {state.failure_summary.summary}")
        return "\n".join(lines)

