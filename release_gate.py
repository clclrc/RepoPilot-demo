from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from summarize_eval import load_dataset, load_results, summarize_bucket

DEFAULT_COST_METRICS = ("avg_patch_attempts", "avg_elapsed_seconds")
SMALLER_IS_BETTER_METRICS = {
    "avg_retry_count",
    "avg_patch_attempts",
    "avg_patch_review_rejection_count",
    "avg_elapsed_seconds",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run a flip-aware release gate on paired RepoPilot eval reruns.")
    parser.add_argument(
        "--control-results",
        action="append",
        required=True,
        help="JSONL results file for the control configuration. Repeat once per paired round.",
    )
    parser.add_argument(
        "--candidate-results",
        action="append",
        required=True,
        help="JSONL results file for the candidate configuration. Repeat once per paired round.",
    )
    parser.add_argument(
        "--dataset",
        default="",
        help="Optional dataset JSON file used to enrich task titles and difficulty in the report.",
    )
    parser.add_argument(
        "--control-label",
        default="control",
        help="Display label for the control configuration.",
    )
    parser.add_argument(
        "--candidate-label",
        default="candidate",
        help="Display label for the candidate configuration.",
    )
    parser.add_argument(
        "--output-dir",
        default="",
        help="Optional directory where the JSON summary and markdown report will be written.",
    )
    parser.add_argument(
        "--min-pairs",
        type=int,
        default=3,
        help="Minimum number of paired reruns required before the gate can promote a candidate.",
    )
    parser.add_argument(
        "--max-pass-to-fail",
        type=int,
        default=0,
        help="Maximum allowed pass->fail flips across paired runs.",
    )
    parser.add_argument(
        "--min-cost-improvement-pct",
        type=float,
        default=5.0,
        help="Minimum relative improvement percentage required on a tracked cost metric.",
    )
    parser.add_argument(
        "--cost-metric",
        action="append",
        choices=sorted(SMALLER_IS_BETTER_METRICS),
        default=[],
        help=(
            "Cost metric used for promotion decisions. Defaults to avg_patch_attempts and "
            "avg_elapsed_seconds."
        ),
    )
    return parser


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def hash_task_ids(task_ids: list[str]) -> str:
    payload = "\n".join(task_ids).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def is_pass(row: dict[str, Any]) -> bool:
    return row.get("final_status") == "passed"


def classify_flip(control_row: dict[str, Any], candidate_row: dict[str, Any]) -> str:
    control_passed = is_pass(control_row)
    candidate_passed = is_pass(candidate_row)
    if control_passed and candidate_passed:
        return "same_pass"
    if (not control_passed) and (not candidate_passed):
        return "same_fail"
    if control_passed and (not candidate_passed):
        return "pass_to_fail"
    return "fail_to_pass"


def round_metric(value: float) -> float:
    return round(value, 3)


def relative_improvement_pct(control_value: float, candidate_value: float) -> float | None:
    if control_value == 0:
        if candidate_value == 0:
            return 0.0
        return None
    return round(((control_value - candidate_value) / control_value) * 100, 2)


def _index_rows(rows: list[dict[str, Any]], path: Path) -> dict[str, dict[str, Any]]:
    indexed: dict[str, dict[str, Any]] = {}
    for row in rows:
        task_id = str(row["task_id"])
        if task_id in indexed:
            raise ValueError(f"Duplicate task_id '{task_id}' found in {path}.")
        indexed[task_id] = row
    return indexed


def _enrich_task_entry(
    task_id: str,
    counts: Counter[str],
    dataset_tasks: dict[str, dict[str, Any]],
    pair_indices: list[int],
) -> dict[str, Any]:
    meta = dataset_tasks.get(task_id, {})
    return {
        "task_id": task_id,
        "title": meta.get("title", task_id),
        "task_type": meta.get("task_type"),
        "difficulty": meta.get("difficulty"),
        "counts": dict(sorted(counts.items())),
        "pair_indices": pair_indices,
    }


def compare_paired_runs(
    control_runs: list[tuple[Path, list[dict[str, Any]]]],
    candidate_runs: list[tuple[Path, list[dict[str, Any]]]],
    dataset_tasks: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if len(control_runs) != len(candidate_runs):
        raise ValueError("Control and candidate must provide the same number of paired result files.")

    dataset_tasks = dataset_tasks or {}
    overall_counts: Counter[str] = Counter()
    by_task_counts: dict[str, Counter[str]] = defaultdict(Counter)
    by_task_pairs: dict[str, list[int]] = defaultdict(list)
    task_manifest_hashes: set[str] = set()
    pair_summaries: list[dict[str, Any]] = []
    canonical_task_ids: list[str] | None = None

    for pair_index, ((control_path, control_rows), (candidate_path, candidate_rows)) in enumerate(
        zip(control_runs, candidate_runs, strict=True),
        start=1,
    ):
        control_index = _index_rows(control_rows, control_path)
        candidate_index = _index_rows(candidate_rows, candidate_path)
        control_task_ids = sorted(control_index)
        candidate_task_ids = sorted(candidate_index)
        if control_task_ids != candidate_task_ids:
            raise ValueError(
                f"Task manifest mismatch between {control_path} and {candidate_path}."
            )
        task_manifest_hashes.add(hash_task_ids(control_task_ids))
        if canonical_task_ids is None:
            canonical_task_ids = control_task_ids
        elif control_task_ids != canonical_task_ids:
            raise ValueError(
                "All paired runs must use the same task manifest."
            )

        pair_counts: Counter[str] = Counter()
        pair_task_flips: list[dict[str, Any]] = []
        for task_id in control_task_ids:
            control_row = control_index[task_id]
            candidate_row = candidate_index[task_id]
            flip = classify_flip(control_row, candidate_row)
            pair_counts[flip] += 1
            overall_counts[flip] += 1
            by_task_counts[task_id][flip] += 1
            if flip in {"pass_to_fail", "fail_to_pass"}:
                by_task_pairs[task_id].append(pair_index)
                pair_task_flips.append(
                    {
                        "task_id": task_id,
                        "title": dataset_tasks.get(task_id, {}).get("title", task_id),
                        "flip": flip,
                        "control_status": control_row.get("final_status"),
                        "candidate_status": candidate_row.get("final_status"),
                    }
                )

        pair_summaries.append(
            {
                "pair_index": pair_index,
                "control_file": str(control_path),
                "candidate_file": str(candidate_path),
                "flip_counts": dict(sorted(pair_counts.items())),
                "task_flips": pair_task_flips,
            }
        )

    task_entries = [
        _enrich_task_entry(task_id, counts, dataset_tasks, by_task_pairs.get(task_id, []))
        for task_id, counts in sorted(by_task_counts.items())
    ]
    flipped_tasks = [
        task
        for task in task_entries
        if task["counts"].get("pass_to_fail", 0) or task["counts"].get("fail_to_pass", 0)
    ]

    return {
        "paired_rounds": len(control_runs),
        "task_manifest_hash": task_manifest_hashes.pop() if task_manifest_hashes else "",
        "task_ids": canonical_task_ids or [],
        "overall_flip_counts": dict(sorted(overall_counts.items())),
        "by_pair": pair_summaries,
        "flipped_tasks": flipped_tasks,
    }


def summarize_side(runs: list[tuple[Path, list[dict[str, Any]]]]) -> dict[str, Any]:
    rows = [row for _, run_rows in runs for row in run_rows]
    summary = summarize_bucket(rows)
    summary["paired_rounds"] = len(runs)
    summary["agent_modes"] = sorted({str(row.get("agent_mode", "")) for row in rows if row.get("agent_mode")})
    summary["memory_modes"] = sorted({str(row.get("memory_mode", "")) for row in rows if row.get("memory_mode")})
    return summary


def build_metric_comparison(
    control_summary: dict[str, Any],
    candidate_summary: dict[str, Any],
) -> dict[str, Any]:
    comparisons: dict[str, Any] = {}
    metrics = [
        "pass_rate",
        "first_pass_rate",
        "avg_retry_count",
        "avg_patch_attempts",
        "patch_review_rejection_rate",
        "avg_patch_review_rejection_count",
        "patch_validation_rejection_rate",
        "avg_elapsed_seconds",
    ]
    for metric in metrics:
        control_value = float(control_summary.get(metric, 0.0) or 0.0)
        candidate_value = float(candidate_summary.get(metric, 0.0) or 0.0)
        entry = {
            "control": round_metric(control_value),
            "candidate": round_metric(candidate_value),
            "delta": round_metric(candidate_value - control_value),
        }
        if metric in SMALLER_IS_BETTER_METRICS:
            entry["improvement_pct"] = relative_improvement_pct(control_value, candidate_value)
        comparisons[metric] = entry
    return comparisons


def build_gate_decision(
    *,
    pairwise_summary: dict[str, Any],
    metric_comparison: dict[str, Any],
    tracked_cost_metrics: list[str],
    min_pairs: int,
    max_pass_to_fail: int,
    min_cost_improvement_pct: float,
) -> dict[str, Any]:
    flip_counts = pairwise_summary["overall_flip_counts"]
    pass_to_fail = int(flip_counts.get("pass_to_fail", 0))
    tracked_checks = []
    for metric in tracked_cost_metrics:
        comparison = metric_comparison[metric]
        improvement_pct = comparison.get("improvement_pct")
        tracked_checks.append(
            {
                "metric": metric,
                "control": comparison["control"],
                "candidate": comparison["candidate"],
                "improvement_pct": improvement_pct,
                "meets_threshold": improvement_pct is not None
                and improvement_pct >= min_cost_improvement_pct,
            }
        )

    cost_edge_metrics = [item["metric"] for item in tracked_checks if item["meets_threshold"]]
    reasons: list[str] = []
    status = "hold"
    if pass_to_fail > max_pass_to_fail:
        status = "reject"
        reasons.append(
            f"pass->fail flips {pass_to_fail} exceeded budget {max_pass_to_fail}"
        )
    elif pairwise_summary["paired_rounds"] < min_pairs:
        status = "hold"
        reasons.append(
            f"only {pairwise_summary['paired_rounds']} paired rerun(s); gate requires {min_pairs}"
        )
    elif cost_edge_metrics:
        status = "promote"
        reasons.append(
            "no pass->fail flips and candidate cleared the cost threshold on "
            + ", ".join(cost_edge_metrics)
        )
    else:
        status = "hold"
        reasons.append(
            "no tracked cost metric cleared the required relative improvement threshold"
        )

    return {
        "status": status,
        "reasons": reasons,
        "checks": {
            "paired_rounds": pairwise_summary["paired_rounds"],
            "min_pairs": min_pairs,
            "pass_to_fail": pass_to_fail,
            "max_pass_to_fail": max_pass_to_fail,
            "tracked_cost_metrics": tracked_checks,
            "min_cost_improvement_pct": min_cost_improvement_pct,
        },
    }


def build_release_gate_summary(
    *,
    control_label: str,
    candidate_label: str,
    control_runs: list[tuple[Path, list[dict[str, Any]]]],
    candidate_runs: list[tuple[Path, list[dict[str, Any]]]],
    dataset_tasks: dict[str, dict[str, Any]] | None = None,
    min_pairs: int = 3,
    max_pass_to_fail: int = 0,
    min_cost_improvement_pct: float = 5.0,
    cost_metrics: list[str] | None = None,
) -> dict[str, Any]:
    tracked_cost_metrics = list(cost_metrics or DEFAULT_COST_METRICS)
    pairwise_summary = compare_paired_runs(control_runs, candidate_runs, dataset_tasks=dataset_tasks)
    control_summary = summarize_side(control_runs)
    candidate_summary = summarize_side(candidate_runs)
    metric_comparison = build_metric_comparison(control_summary, candidate_summary)
    gate = build_gate_decision(
        pairwise_summary=pairwise_summary,
        metric_comparison=metric_comparison,
        tracked_cost_metrics=tracked_cost_metrics,
        min_pairs=min_pairs,
        max_pass_to_fail=max_pass_to_fail,
        min_cost_improvement_pct=min_cost_improvement_pct,
    )
    return {
        "generated_at": utc_now_iso(),
        "control_label": control_label,
        "candidate_label": candidate_label,
        "task_manifest": {
            "task_count": len(pairwise_summary["task_ids"]),
            "task_manifest_hash": pairwise_summary["task_manifest_hash"],
            "task_ids": pairwise_summary["task_ids"],
        },
        "control_runs": [
            {
                "path": str(path),
                "sha256": sha256_file(path),
                "row_count": len(rows),
            }
            for path, rows in control_runs
        ],
        "candidate_runs": [
            {
                "path": str(path),
                "sha256": sha256_file(path),
                "row_count": len(rows),
            }
            for path, rows in candidate_runs
        ],
        "control_summary": control_summary,
        "candidate_summary": candidate_summary,
        "metric_comparison": metric_comparison,
        "pairwise_summary": pairwise_summary,
        "gate": gate,
    }


def render_markdown_report(summary: dict[str, Any]) -> str:
    gate = summary["gate"]
    flip_counts = summary["pairwise_summary"]["overall_flip_counts"]
    lines = [
        "# RepoPilot Release Gate Report",
        "",
        "## Gate",
        "",
        f"- status: {gate['status']}",
        f"- reasons: {'; '.join(gate['reasons'])}",
        f"- paired_rounds: {gate['checks']['paired_rounds']}",
        f"- pass_to_fail: {gate['checks']['pass_to_fail']}",
        f"- fail_to_pass: {flip_counts.get('fail_to_pass', 0)}",
        f"- same_pass: {flip_counts.get('same_pass', 0)}",
        f"- same_fail: {flip_counts.get('same_fail', 0)}",
        "",
        "## Aggregate Comparison",
        "",
        f"- control: {summary['control_label']}",
        f"- candidate: {summary['candidate_label']}",
        f"- control pass_rate: {summary['control_summary']['pass_rate']}%",
        f"- candidate pass_rate: {summary['candidate_summary']['pass_rate']}%",
        f"- control first_pass_rate: {summary['control_summary']['first_pass_rate']}%",
        f"- candidate first_pass_rate: {summary['candidate_summary']['first_pass_rate']}%",
        f"- control avg_patch_attempts: {summary['control_summary'].get('avg_patch_attempts', 0.0)}",
        f"- candidate avg_patch_attempts: {summary['candidate_summary'].get('avg_patch_attempts', 0.0)}",
        f"- control avg_patch_review_rejection_count: {summary['control_summary'].get('avg_patch_review_rejection_count', 0.0)}",
        f"- candidate avg_patch_review_rejection_count: {summary['candidate_summary'].get('avg_patch_review_rejection_count', 0.0)}",
        f"- control avg_elapsed_seconds: {summary['control_summary']['avg_elapsed_seconds']}",
        f"- candidate avg_elapsed_seconds: {summary['candidate_summary']['avg_elapsed_seconds']}",
        "",
        "## Tracked Cost Metrics",
        "",
    ]
    for check in gate["checks"]["tracked_cost_metrics"]:
        lines.append(
            f"- {check['metric']}: control={check['control']} candidate={check['candidate']} "
            f"improvement_pct={check['improvement_pct']} meets_threshold={check['meets_threshold']}"
        )

    flipped_tasks = summary["pairwise_summary"]["flipped_tasks"]
    lines.extend(["", "## Flipped Tasks", ""])
    if not flipped_tasks:
        lines.append("- none")
    else:
        for task in flipped_tasks:
            lines.append(
                f"- {task['task_id']}: counts={task['counts']} pair_indices={task['pair_indices']}"
            )
    return "\n".join(lines) + "\n"


def maybe_load_dataset(dataset_arg: str) -> dict[str, dict[str, Any]]:
    if not dataset_arg:
        return {}
    return load_dataset(Path(dataset_arg).resolve())


def load_run_bundle(paths: list[str]) -> list[tuple[Path, list[dict[str, Any]]]]:
    bundle: list[tuple[Path, list[dict[str, Any]]]] = []
    for item in paths:
        path = Path(item).resolve()
        bundle.append((path, load_results(path)))
    return bundle


def write_outputs(output_dir: Path, summary: dict[str, Any]) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "release_gate_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (output_dir / "release_gate_report.md").write_text(
        render_markdown_report(summary),
        encoding="utf-8",
    )


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    control_runs = load_run_bundle(args.control_results)
    candidate_runs = load_run_bundle(args.candidate_results)
    dataset_tasks = maybe_load_dataset(args.dataset)
    summary = build_release_gate_summary(
        control_label=args.control_label,
        candidate_label=args.candidate_label,
        control_runs=control_runs,
        candidate_runs=candidate_runs,
        dataset_tasks=dataset_tasks,
        min_pairs=args.min_pairs,
        max_pass_to_fail=args.max_pass_to_fail,
        min_cost_improvement_pct=args.min_cost_improvement_pct,
        cost_metrics=args.cost_metric or list(DEFAULT_COST_METRICS),
    )

    if args.output_dir:
        write_outputs(Path(args.output_dir).resolve(), summary)

    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
