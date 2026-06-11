from __future__ import annotations

from pathlib import Path

from app.patch_validation import PatchValidationPipeline
from app.state import PatchPlan, PatchReviewResult


class PatchReviewer:
    """Compatibility wrapper around PatchValidationPipeline."""

    def __init__(self):
        self._pipeline = PatchValidationPipeline()

    def review(
        self,
        patch_plan: PatchPlan,
        repo_path: Path,
        task: str,
        *,
        failure_context: str = "",
        active_clusters: list[str] | None = None,
    ) -> PatchReviewResult:
        result = self._pipeline.validate(
            patch_plan,
            repo_path,
            task,
            task_type="test_generation" if "test" in task.lower() else "",
            failure_context=failure_context,
            active_clusters=active_clusters,
        )
        return PatchReviewResult(accepted=result.accepted, findings=result.findings)

    @staticmethod
    def render_feedback(result: PatchReviewResult) -> str:
        if result.accepted:
            return ""
        lines = ["Patch reviewer rejected the previous patch. Rewrite the patch to satisfy these gates:"]
        for finding in result.findings:
            path = f" [{finding.path}]" if finding.path else ""
            lines.append(f"- {finding.rule_id}{path}: {finding.message}")
        lines.append("Do not re-submit the same rejected change.")
        return "\n".join(lines)
