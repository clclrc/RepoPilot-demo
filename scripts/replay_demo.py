from __future__ import annotations

import argparse
import json
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DIR = REPO_ROOT / "docs" / "samples"
SAMPLE_INDEX = {
    "feature_add_quote_breakdown": SAMPLE_DIR / "feature_add_quote_breakdown.json",
    "bug_fix_inventory_rollback": SAMPLE_DIR / "bug_fix_inventory_rollback.json",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Replay a bundled RepoPilot demo sample without an API key.")
    parser.add_argument("--sample", default="feature_add_quote_breakdown", help="Sample name or JSON file path.")
    parser.add_argument("--list", action="store_true", help="List available built-in samples.")
    return parser


def resolve_sample(sample: str) -> Path:
    candidate = SAMPLE_INDEX.get(sample)
    if candidate is not None:
        return candidate
    return Path(sample).expanduser().resolve()


def render_sample(payload: dict[str, object]) -> str:
    lines = [
        "RepoPilot Demo Replay",
        f"Sample: {payload['sample_id']}",
        f"Task id: {payload.get('task_id', '')}",
        f"Title: {payload['title']}",
        f"Repo: {payload['repo']}",
        f"Demo repo: {payload.get('demo_repo', payload['repo'])}",
        f"Live target: {payload.get('live_target_repo', payload['repo'])}",
        f"Agent mode: {payload['agent_mode']}",
        f"Task type: {payload['task_type']}",
        f"Final status: {payload.get('final_status', 'passed')}",
        f"Retry count: {payload.get('retry_count', 0)}",
        "",
        "Source",
        str(payload.get("source", "Bundled public replay sample.")),
        "",
        "Task",
        str(payload["task"]),
        "",
        "Goal",
        str(payload["goal"]),
        "",
        "Selected files",
    ]
    for path in payload.get("selected_files", []):
        lines.append(f"- {path}")
    lines.extend(
        [
            "",
            "Patch summary",
            str(payload["patch_summary"]),
            "",
            "Files changed",
        ]
    )
    for path in payload.get("files_changed", []):
        lines.append(f"- {path}")
    validation = payload.get("validation", {})
    lines.extend(
        [
            "",
            "Validation",
            f"command: {validation.get('command', '')}",
            f"exit_code: {validation.get('exit_code', '')}",
            f"summary: {validation.get('summary', '')}",
            "",
            "Final summary",
            str(payload["final_summary"]),
        ]
    )
    return "\n".join(lines)


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if args.list:
        print("Available samples:")
        for sample_name in sorted(SAMPLE_INDEX):
            print(f"- {sample_name}")
        return 0

    sample_path = resolve_sample(args.sample)
    if not sample_path.exists():
        parser.error(f"Sample file does not exist: {sample_path}")

    payload = json.loads(sample_path.read_text(encoding="utf-8"))
    print(render_sample(payload))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
