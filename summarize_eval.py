from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Summarize RepoPilot evaluation results.")
    parser.add_argument(
        "--results",
        default="outputs/eval_results.jsonl",
        help="Path to the evaluation results JSONL file.",
    )
    parser.add_argument(
        "--dataset",
        default="benchmarks/demo_tasks.json",
        help="Path to the evaluation dataset JSON file.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Print the summary as JSON instead of plain text.",
    )
    return parser


def load_results(results_path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in results_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def load_dataset(dataset_path: Path) -> dict[str, Any]:
    payload = json.loads(dataset_path.read_text(encoding="utf-8"))
    return {task["id"]: task for task in payload["tasks"]}


def rate(part: int, whole: int) -> float:
    if whole == 0:
        return 0.0
    return round((part / whole) * 100, 2)


def summarize_bucket(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(rows)
    counts = Counter(row["final_status"] for row in rows)
    passed = counts.get("passed", 0)
    failed = counts.get("failed", 0)
    error = counts.get("error", 0)
    no_validation = counts.get("no_validation", 0)
    changed = sum(1 for row in rows if row.get("changed_files"))
    first_passed = sum(1 for row in rows if row.get("first_passed"))
    memory_hits = sum(1 for row in rows if row.get("memory_hit"))
    total_memory_matches = sum(int(row.get("memory_match_count", 0) or 0) for row in rows)
    memory_helped = sum(1 for row in rows if row.get("memory_helped"))
    memory_hurt = sum(1 for row in rows if row.get("memory_hurt"))
    direct_memory_used = sum(1 for row in rows if row.get("direct_memory_used"))
    memory_caused_helped = sum(1 for row in rows if row.get("memory_caused_helped"))
    memory_caused_hurt = sum(1 for row in rows if row.get("memory_caused_hurt"))
    context_map_used = sum(1 for row in rows if row.get("context_map_used"))
    total_retries = sum(int(row.get("retry_count", 0) or 0) for row in rows)
    patch_review_rejected = sum(1 for row in rows if row.get("patch_review_rejected"))
    total_patch_review_rejections = sum(
        int(row.get("patch_review_rejection_count", 0) or 0) for row in rows
    )
    patch_validation_rejected = sum(1 for row in rows if row.get("patch_validation_rejected"))
    total_patch_attempts = sum(int(row.get("patch_attempts", 0) or 0) for row in rows)
    total_duration = sum(float(row.get("elapsed_seconds", 0.0) or 0.0) for row in rows)
    return {
        "total": total,
        "passed": passed,
        "failed": failed,
        "error": error,
        "no_validation": no_validation,
        "pass_rate": rate(passed, total),
        "fail_rate": rate(failed, total),
        "change_rate": rate(changed, total),
        "first_pass_rate": rate(first_passed, total),
        "memory_hit_rate": rate(memory_hits, total),
        "avg_memory_match_count": round(total_memory_matches / total, 2) if total else 0.0,
        "direct_memory_used_rate": rate(direct_memory_used, total),
        "memory_helped_rate": rate(memory_helped, total),
        "memory_hurt_rate": rate(memory_hurt, total),
        "memory_caused_helped_rate": rate(memory_caused_helped, total),
        "memory_caused_hurt_rate": rate(memory_caused_hurt, total),
        "context_map_used_rate": rate(context_map_used, total),
        "avg_retry_count": round(total_retries / total, 2) if total else 0.0,
        "avg_patch_attempts": round(total_patch_attempts / total, 2) if total else 0.0,
        "patch_review_rejection_rate": rate(patch_review_rejected, total),
        "avg_patch_review_rejection_count": round(total_patch_review_rejections / total, 2)
        if total
        else 0.0,
        "patch_validation_rejection_rate": rate(patch_validation_rejected, total),
        "avg_elapsed_seconds": round(total_duration / total, 3) if total else 0.0,
    }


def build_summary(results: list[dict[str, Any]], dataset_tasks: dict[str, dict[str, Any]]) -> dict[str, Any]:
    enriched: list[dict[str, Any]] = []
    for row in results:
        task_meta = dataset_tasks.get(row["task_id"], {})
        merged = {
            **row,
            "difficulty": task_meta.get("difficulty", "unknown"),
            "tags": task_meta.get("tags", []),
            "expected_status_meta": task_meta.get("expected_status", "unknown"),
            "enabled": task_meta.get("enabled", False),
        }
        enriched.append(merged)

    by_task_type: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_difficulty: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_expected_status: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_failure_category: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for row in enriched:
        by_task_type[row["task_type"]].append(row)
        by_difficulty[row["difficulty"]].append(row)
        by_expected_status[row["expected_status_meta"]].append(row)
        by_failure_category[row.get("failure_category", "unknown")].append(row)

    return {
        "overall": summarize_bucket(enriched),
        "by_task_type": {key: summarize_bucket(rows) for key, rows in sorted(by_task_type.items())},
        "by_difficulty": {key: summarize_bucket(rows) for key, rows in sorted(by_difficulty.items())},
        "by_expected_status": {
            key: summarize_bucket(rows) for key, rows in sorted(by_expected_status.items())
        },
        "by_failure_category": {
            key: summarize_bucket(rows) for key, rows in sorted(by_failure_category.items())
        },
        "failed_tasks": [
            {
                "task_id": row["task_id"],
                "task_type": row["task_type"],
                "difficulty": row["difficulty"],
                "final_status": row["final_status"],
                "expected_status": row["expected_status_meta"],
                "recommended_command": row.get("recommended_command"),
                "failure_category": row.get("failure_category"),
                "retry_count": row.get("retry_count", 0),
            }
            for row in enriched
            if row["final_status"] != "passed"
        ],
    }


def print_text_summary(summary: dict[str, Any]) -> None:
    overall = summary["overall"]
    print("Overall")
    print(
        f"  total={overall['total']} passed={overall['passed']} failed={overall['failed']} "
        f"error={overall['error']} no_validation={overall['no_validation']}"
    )
    print(
        f"  pass_rate={overall['pass_rate']}% fail_rate={overall['fail_rate']}% "
        f"change_rate={overall['change_rate']}% first_pass_rate={overall['first_pass_rate']}% "
        f"memory_hit_rate={overall['memory_hit_rate']}% avg_memory_match_count={overall['avg_memory_match_count']} "
        f"memory_helped_rate={overall['memory_helped_rate']}% memory_hurt_rate={overall['memory_hurt_rate']}% "
        f"direct_memory_used_rate={overall.get('direct_memory_used_rate', 0.0)}% "
        f"memory_caused_helped_rate={overall.get('memory_caused_helped_rate', 0.0)}% "
        f"memory_caused_hurt_rate={overall.get('memory_caused_hurt_rate', 0.0)}% "
        f"context_map_used_rate={overall.get('context_map_used_rate', 0.0)}% "
        f"avg_retry_count={overall['avg_retry_count']} avg_patch_attempts={overall.get('avg_patch_attempts', 0.0)} "
        f"patch_review_rejection_rate={overall.get('patch_review_rejection_rate', 0.0)}% "
        f"avg_patch_review_rejection_count={overall.get('avg_patch_review_rejection_count', 0.0)} "
        f"patch_validation_rejection_rate={overall.get('patch_validation_rejection_rate', 0.0)}% "
        f"avg_elapsed_seconds={overall['avg_elapsed_seconds']}"
    )

    print("\nBy task_type")
    for key, bucket in summary["by_task_type"].items():
        print(
            f"  {key}: total={bucket['total']} passed={bucket['passed']} failed={bucket['failed']} "
            f"pass_rate={bucket['pass_rate']}%"
        )

    print("\nBy difficulty")
    for key, bucket in summary["by_difficulty"].items():
        print(
            f"  {key}: total={bucket['total']} passed={bucket['passed']} failed={bucket['failed']} "
            f"pass_rate={bucket['pass_rate']}%"
        )

    print("\nBy expected_status")
    for key, bucket in summary["by_expected_status"].items():
        print(
            f"  {key}: total={bucket['total']} passed={bucket['passed']} failed={bucket['failed']} "
            f"pass_rate={bucket['pass_rate']}%"
        )

    print("\nBy failure_category")
    for key, bucket in summary["by_failure_category"].items():
        print(
            f"  {key}: total={bucket['total']} passed={bucket['passed']} failed={bucket['failed']} "
            f"pass_rate={bucket['pass_rate']}%"
        )

    print("\nFailed tasks")
    for row in summary["failed_tasks"]:
        print(
            f"  {row['task_id']} [{row['task_type']}/{row['difficulty']}] "
            f"status={row['final_status']} expected={row['expected_status']}"
        )


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    results_path = Path(args.results).resolve()
    dataset_path = Path(args.dataset).resolve()

    results = load_results(results_path)
    dataset_tasks = load_dataset(dataset_path)
    summary = build_summary(results, dataset_tasks)

    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print_text_summary(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
