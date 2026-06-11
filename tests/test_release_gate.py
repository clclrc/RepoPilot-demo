from __future__ import annotations

import json
from pathlib import Path

from release_gate import build_parser, build_release_gate_summary


def _write_rows(path: Path, rows: list[dict]) -> Path:
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )
    return path


def _read_rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_build_parser_accepts_release_gate_flags():
    parser = build_parser()
    args = parser.parse_args(
        [
            "--control-results",
            "control_round_01.jsonl",
            "--candidate-results",
            "candidate_round_01.jsonl",
            "--min-pairs",
            "2",
            "--cost-metric",
            "avg_patch_attempts",
        ]
    )

    assert args.min_pairs == 2
    assert args.cost_metric == ["avg_patch_attempts"]


def test_release_gate_promotes_candidate_with_zero_regressions_and_cost_edge(tmp_path: Path):
    control_round_01 = _write_rows(
        tmp_path / "control_round_01.jsonl",
        [
            {
                "task_id": "task_a",
                "final_status": "passed",
                "first_passed": True,
                "retry_count": 0,
                "patch_attempts": 3,
                "patch_review_rejected": True,
                "patch_review_rejection_count": 1,
                "patch_validation_rejected": False,
                "elapsed_seconds": 100.0,
            },
            {
                "task_id": "task_b",
                "final_status": "passed",
                "first_passed": False,
                "retry_count": 2,
                "patch_attempts": 4,
                "patch_review_rejected": True,
                "patch_review_rejection_count": 2,
                "patch_validation_rejected": False,
                "elapsed_seconds": 120.0,
            },
        ],
    )
    control_round_02 = _write_rows(
        tmp_path / "control_round_02.jsonl",
        [
            {
                "task_id": "task_a",
                "final_status": "passed",
                "first_passed": False,
                "retry_count": 1,
                "patch_attempts": 3,
                "patch_review_rejected": False,
                "patch_review_rejection_count": 0,
                "patch_validation_rejected": False,
                "elapsed_seconds": 90.0,
            },
            {
                "task_id": "task_b",
                "final_status": "passed",
                "first_passed": False,
                "retry_count": 1,
                "patch_attempts": 5,
                "patch_review_rejected": True,
                "patch_review_rejection_count": 1,
                "patch_validation_rejected": False,
                "elapsed_seconds": 110.0,
            },
        ],
    )
    candidate_round_01 = _write_rows(
        tmp_path / "candidate_round_01.jsonl",
        [
            {
                "task_id": "task_a",
                "final_status": "passed",
                "first_passed": True,
                "retry_count": 0,
                "patch_attempts": 2,
                "patch_review_rejected": False,
                "patch_review_rejection_count": 0,
                "patch_validation_rejected": False,
                "elapsed_seconds": 70.0,
            },
            {
                "task_id": "task_b",
                "final_status": "passed",
                "first_passed": True,
                "retry_count": 0,
                "patch_attempts": 3,
                "patch_review_rejected": False,
                "patch_review_rejection_count": 0,
                "patch_validation_rejected": False,
                "elapsed_seconds": 95.0,
            },
        ],
    )
    candidate_round_02 = _write_rows(
        tmp_path / "candidate_round_02.jsonl",
        [
            {
                "task_id": "task_a",
                "final_status": "passed",
                "first_passed": True,
                "retry_count": 0,
                "patch_attempts": 2,
                "patch_review_rejected": False,
                "patch_review_rejection_count": 0,
                "patch_validation_rejected": False,
                "elapsed_seconds": 75.0,
            },
            {
                "task_id": "task_b",
                "final_status": "passed",
                "first_passed": False,
                "retry_count": 1,
                "patch_attempts": 3,
                "patch_review_rejected": False,
                "patch_review_rejection_count": 0,
                "patch_validation_rejected": False,
                "elapsed_seconds": 85.0,
            },
        ],
    )

    summary = build_release_gate_summary(
        control_label="single",
        candidate_label="multi_v1",
        control_runs=[
            (control_round_01, _read_rows(control_round_01)),
            (control_round_02, _read_rows(control_round_02)),
        ],
        candidate_runs=[
            (candidate_round_01, _read_rows(candidate_round_01)),
            (candidate_round_02, _read_rows(candidate_round_02)),
        ],
        min_pairs=2,
    )

    assert summary["gate"]["status"] == "promote"
    assert summary["pairwise_summary"]["overall_flip_counts"]["same_pass"] == 4
    assert summary["pairwise_summary"]["overall_flip_counts"].get("pass_to_fail", 0) == 0
    assert summary["metric_comparison"]["avg_patch_attempts"]["improvement_pct"] == 33.33


def test_release_gate_rejects_candidate_on_pass_to_fail_flip(tmp_path: Path):
    control_path = _write_rows(
        tmp_path / "control.jsonl",
        [
            {
                "task_id": "task_a",
                "final_status": "passed",
                "patch_attempts": 2,
                "elapsed_seconds": 50.0,
            }
        ],
    )
    candidate_path = _write_rows(
        tmp_path / "candidate.jsonl",
        [
            {
                "task_id": "task_a",
                "final_status": "failed",
                "patch_attempts": 1,
                "elapsed_seconds": 30.0,
            }
        ],
    )

    summary = build_release_gate_summary(
        control_label="single",
        candidate_label="multi_v1",
        control_runs=[(control_path, _read_rows(control_path))],
        candidate_runs=[(candidate_path, _read_rows(candidate_path))],
        min_pairs=1,
    )

    assert summary["gate"]["status"] == "reject"
    assert summary["pairwise_summary"]["overall_flip_counts"]["pass_to_fail"] == 1


def test_release_gate_holds_when_pairs_are_insufficient(tmp_path: Path):
    control_path = _write_rows(
        tmp_path / "control.jsonl",
        [
            {
                "task_id": "task_a",
                "final_status": "passed",
                "patch_attempts": 4,
                "elapsed_seconds": 100.0,
            }
        ],
    )
    candidate_path = _write_rows(
        tmp_path / "candidate.jsonl",
        [
            {
                "task_id": "task_a",
                "final_status": "passed",
                "patch_attempts": 2,
                "elapsed_seconds": 80.0,
            }
        ],
    )

    summary = build_release_gate_summary(
        control_label="single",
        candidate_label="multi_v1",
        control_runs=[(control_path, _read_rows(control_path))],
        candidate_runs=[(candidate_path, _read_rows(candidate_path))],
        min_pairs=2,
    )

    assert summary["gate"]["status"] == "hold"
    assert "requires 2" in summary["gate"]["reasons"][0]
