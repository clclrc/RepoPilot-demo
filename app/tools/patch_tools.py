from __future__ import annotations

from pathlib import Path

from app.state import PatchApplyResult, PatchPlan


def apply_patch(patch_plan: PatchPlan, repo_path: str, dry_run: bool) -> PatchApplyResult:
    files = [item.path for item in patch_plan.files]
    if dry_run:
        return PatchApplyResult(
            applied=False,
            files=files,
            dry_run=True,
            message="Dry-run mode: patch was generated but not written to disk.",
        )

    root = Path(repo_path)
    for item in patch_plan.files:
        target = root / item.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(item.new_content, encoding="utf-8")

    return PatchApplyResult(
        applied=True,
        files=files,
        dry_run=False,
        message="Patch applied successfully.",
    )

