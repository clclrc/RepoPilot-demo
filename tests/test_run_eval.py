from __future__ import annotations

import json

from app.state import CommandResult, PatchReviewFinding, PatchValidationResult
import run_eval
from run_eval import build_result_record, build_task_prompt, classify_failure, determine_final_status
from run_eval import build_parser


def test_determine_final_status_passed():
    record = {
        "error": None,
        "recommended_command_result": {"exit_code": 0},
    }
    assert determine_final_status(record) == "passed"


def test_determine_final_status_error():
    record = {
        "error": "boom",
        "recommended_command_result": None,
    }
    assert determine_final_status(record) == "error"


def test_build_result_record_marks_changed_files():
    class State:
        final_summary = "summary"
        agent_mode = "single"
        scout_brief = None
        patch_attempts = 2
        retry_count = 1
        patch_review_rejections = ["Patch reviewer rejected previous patch."]
        patch_validation_results = [
            PatchValidationResult(
                accepted=False,
                risk_score=100,
                findings=[
                    PatchReviewFinding(
                        rule_id="schema_fields_removed",
                        severity="error",
                        message="missing field",
                        path="app/schemas/checkout.py",
                    )
                ],
                blocked_reason="missing field",
            )
        ]
        memory_layers_used = ["planner", "context_builder"]
        memory_suppression_events = []
        patch_result = type(
            "PatchResult",
            (),
            {"files": ["app/main.py"], "applied": True},
        )()
        initial_command_result = CommandResult(
            command="pytest -q",
            cwd="/tmp/repo",
            exit_code=1,
            stdout="AssertionError",
            stderr="",
            duration_seconds=0.1,
            timed_out=False,
        )
        command_result = CommandResult(
            command="pytest -q",
            cwd="/tmp/repo",
            exit_code=0,
            stdout="",
            stderr="",
            duration_seconds=0.1,
            timed_out=False,
        )
        validation_history = [initial_command_result, command_result]

    task = {
        "id": "task_1",
        "task_type": "bug_fix",
        "title": "Sample task",
        "recommended_command": "pytest -q",
        "expected_status": "failing",
    }
    record = build_result_record(
        task=task,
        repo_copy_path="/tmp/repo_copy",
        started_at="2026-01-01T00:00:00+00:00",
        ended_at="2026-01-01T00:00:10+00:00",
        workflow_state=State(),
        elapsed_seconds=10.0,
    )

    assert record["changed_files"] is True
    assert record["patch_applied"] is True
    assert record["final_status"] == "passed"
    assert record["first_passed"] is False
    assert record["patch_attempts"] == 2
    assert record["retry_count"] == 1
    assert record["patch_review_rejected"] is True
    assert record["patch_review_rejection_count"] == 1
    assert record["patch_validation_rejected"] is True
    assert record["patch_risk_score"] == 100
    assert record["patch_validation_findings"][0]["rule_id"] == "schema_fields_removed"
    assert record["validation_exit_codes"] == [1, 0]
    assert record["failure_category"] == "none"
    assert record["memory_hit"] is False
    assert record["memory_match_count"] == 0
    assert record["memory_layer_hits"] == []
    assert record["memory_layers_used"] == ["planner", "context_builder"]
    assert record["direct_memory_used"] is False
    assert record["memory_hit_only"] is False
    assert record["memory_helped"] is False
    assert record["memory_hurt"] is False


def test_build_result_record_marks_direct_memory_used():
    class Decision:
        candidate_entries = ["memory_convention_failure_seams"]
        allowed_entries = ["memory_convention_failure_seams"]
        score_by_entry = {"memory_convention_failure_seams": 5}
        evidence_by_entry = {"memory_convention_failure_seams": []}
        risk_by_entry = {"memory_convention_failure_seams": "low"}
        activation_stage_by_entry = {"memory_convention_failure_seams": "planner"}
        suppressed_entries = []
        layer_hits = {"repo_conventions": ["memory_convention_failure_seams"]}
        matched_pattern_ids = []

    class State:
        final_summary = "summary"
        agent_mode = "multi_v1"
        patch_attempts = 1
        retry_count = 0
        patch_review_rejections = []
        patch_validation_results = []
        scout_brief = type(
            "ScoutBrief",
            (),
            {
                "candidate_paths": ["app/main.py"],
                "focus_hints": ["Follow the existing shared app entrypoint."],
                "risk_notes": ["Do not create bypass TestClient(router)."],
            },
        )()
        memory_decision = Decision()
        memory_matches = ["memory_convention_failure_seams"]
        memory_layers_used = ["planner"]
        memory_entries_used = ["memory_convention_failure_seams"]
        memory_influence_stages = ["planner"]
        memory_suppression_events = []
        context_map_used = True
        patch_result = None
        initial_command_result = None
        command_result = None
        validation_history = []

    task = {
        "id": "task_1",
        "task_type": "test_generation",
        "title": "Sample task",
    }

    record = build_result_record(
        task=task,
        repo_copy_path="/tmp/repo_copy",
        started_at="2026-01-01T00:00:00+00:00",
        ended_at="2026-01-01T00:00:10+00:00",
        workflow_state=State(),
        elapsed_seconds=10.0,
    )

    assert record["memory_hit"] is True
    assert record["agent_mode"] == "multi_v1"
    assert record["direct_memory_used"] is True
    assert record["scout_used"] is True
    assert record["scout_candidate_paths"] == ["app/main.py"]
    assert record["memory_hit_only"] is False
    assert record["memory_entries_used"] == ["memory_convention_failure_seams"]
    assert record["memory_influence_stages"] == ["planner"]
    assert record["context_map_used"] is True


def test_build_result_record_includes_critic_metadata():
    class State:
        final_summary = "summary"
        agent_mode = "multi_v2_critic"
        patch_attempts = 1
        retry_count = 0
        patch_review_rejections = []
        patch_validation_results = []
        scout_brief = None
        critic_brief = type(
            "CriticBrief",
            (),
            {
                "candidate_paths": ["app/serializers/quote_serializer.py"],
                "focus_hints": ["Update serializer and schema together."],
                "required_response_fields": ["shipping_fee", "final_total"],
                "forbidden_shortcuts": ["Do not patch tests only."],
                "validation_focus": ["Keep API and service quote assertions aligned."],
            },
        )()
        plan = type(
            "Plan",
            (),
            {"patch_hints": ["Keep these response fields aligned across service, serializer, and schema: shipping_fee, final_total"]},
        )()
        memory_layers_used = []
        memory_suppression_events = []
        patch_result = None
        initial_command_result = None
        command_result = None
        validation_history = []

    record = build_result_record(
        task={"id": "task_critic", "task_type": "test_generation", "title": "Critic task"},
        repo_copy_path="/tmp/repo_copy",
        started_at="2026-01-01T00:00:00+00:00",
        ended_at="2026-01-01T00:00:10+00:00",
        workflow_state=State(),
        elapsed_seconds=10.0,
    )

    assert record["critic_used"] is True
    assert record["critic_candidate_paths"] == ["app/serializers/quote_serializer.py"]
    assert record["critic_required_response_fields"] == ["shipping_fee", "final_total"]
    assert record["critic_patch_hints"]


def test_classify_failure_prefers_timeout():
    record = {
        "error": None,
        "recommended_command_result": {
            "exit_code": 124,
            "timed_out": True,
            "stdout": "",
            "stderr": "Command timed out.",
        },
    }
    assert classify_failure(record) == "timeout"


def test_build_task_prompt_includes_acceptance_and_files():
    task = {
        "title": "Add health endpoint",
        "task_type": "feature_add",
        "description": "Add GET /health.",
        "acceptance_criteria": ["Return HTTP 200", "Return JSON status ok"],
        "notes": "Use existing FastAPI app.",
        "validation_scope": "mixed",
        "cross_subsystems": ["api", "health"],
        "risk_points": ["missing route"],
        "regression_related_files": ["tests/test_health.py"],
        "likely_missed_on_first_pass": ["app/routers/health.py"],
        "transactional": False,
        "requires_state_rollback": False,
        "target_files": ["app/main.py", "app/routers/health.py"],
    }
    prompt = build_task_prompt(task)

    assert "Acceptance criteria:" in prompt
    assert "- Return HTTP 200" in prompt
    assert "Validation scope: mixed" in prompt
    assert "Cross subsystems: api, health" in prompt
    assert "Risk points:" in prompt
    assert "Regression-related files:" in prompt
    assert "Likely missed on first pass:" in prompt
    assert "Transactional: False" in prompt
    assert "Relevant files:" in prompt
    assert "- app/main.py" in prompt


def test_build_task_prompt_adds_validation_command_test_files_not_in_target_files():
    task = {
        "title": "Add cancel-order flow tests",
        "task_type": "test_generation",
        "description": "Add tests for cancel-order behavior.",
        "recommended_command": "python -m pytest tests/integration/test_order_flow.py tests/services/test_checkout_service.py tests/services/test_order_service.py -q",
        "target_files": [
            "tests/integration/test_order_flow.py",
            "app/services/order_service.py",
        ],
    }

    prompt = build_task_prompt(task)

    assert "Validation command test files:" in prompt
    assert "- tests/services/test_checkout_service.py" in prompt
    assert "- tests/services/test_order_service.py" in prompt
    assert prompt.count("tests/integration/test_order_flow.py") == 1


def test_build_parser_accepts_model_override():
    parser = build_parser()
    args = parser.parse_args(["--model", "Qwen/test-model"])

    assert args.model == "Qwen/test-model"


def test_build_parser_accepts_disable_memory():
    parser = build_parser()
    args = parser.parse_args(["--disable-memory"])

    assert args.disable_memory is True


def test_build_parser_accepts_memory_mode():
    parser = build_parser()
    args = parser.parse_args(["--memory-mode", "oracle_compact", "--random-memory-count", "3"])

    assert args.memory_mode == "oracle_compact"
    assert args.random_memory_count == 3


def test_build_parser_accepts_jobs():
    parser = build_parser()
    args = parser.parse_args(["--jobs", "2"])

    assert args.jobs == 2


def test_build_parser_accepts_agent_mode():
    parser = build_parser()
    args = parser.parse_args(["--agent-mode", "multi_v2_critic"])

    assert args.agent_mode == "multi_v2_critic"


def test_run_tasks_parallel_writes_jsonl_with_task_index(monkeypatch, tmp_path):
    tasks = [
        {"id": "task_a", "task_type": "bug_fix", "title": "Task A"},
        {"id": "task_b", "task_type": "feature_add", "title": "Task B"},
    ]
    output_path = tmp_path / "results.jsonl"

    def fake_run_single_task_isolated(
        config,
        source_repo,
        task,
        *,
        memory_mode,
        random_memory_count,
        random_seed,
        task_index,
    ):
        return {
            "task_index": task_index,
            "task_id": task["id"],
            "memory_mode": memory_mode,
            "repo_copy_path": str(tmp_path / f"repo_{task_index}"),
            "final_status": "passed",
        }

    monkeypatch.setattr(run_eval, "run_single_task_isolated", fake_run_single_task_isolated)

    rows = run_eval.run_tasks(
        config=None,
        source_repo=tmp_path,
        tasks=tasks,
        output_path=output_path,
        memory_mode="oracle",
        jobs=2,
    )

    written = [json.loads(line) for line in output_path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 2
    assert len(written) == 2
    assert {row["task_index"] for row in written} == {0, 1}
    assert {row["memory_mode"] for row in written} == {"oracle"}
    assert len({row["repo_copy_path"] for row in written}) == 2


def test_build_result_record_adds_gold_context_metrics():
    class State:
        final_summary = "summary"
        patch_attempts = 1
        retry_count = 0
        patch_review_rejections = []
        patch_validation_results = []
        memory_layers_used = []
        memory_suppression_events = []
        selected_files = ["app/a.py", "app/b.py", "tests/test_a.py"]
        patch_result = type(
            "PatchResult",
            (),
            {"files": ["app/a.py"], "applied": True},
        )()
        initial_command_result = None
        command_result = None
        validation_history = []

    task = {
        "id": "task_1",
        "task_type": "feature_add",
        "title": "Sample task",
        "_memory_mode": "oracle",
        "gold_context_files": ["app/a.py", "app/c.py"],
        "oracle_memory_ids": ["memory_quote_contract_repair"],
        "memory_should_help": "helpful",
    }

    record = build_result_record(
        task=task,
        repo_copy_path="/tmp/repo_copy",
        started_at="2026-01-01T00:00:00+00:00",
        ended_at="2026-01-01T00:00:10+00:00",
        workflow_state=State(),
        elapsed_seconds=10.0,
    )

    assert record["memory_mode"] == "oracle"
    assert record["gold_context_recall"] == 50.0
    assert record["gold_context_precision"] == 33.33
    assert record["context_utilization_rate"] == 33.33
    assert record["changed_file_context_coverage"] == 100.0
    assert record["gold_modified_file_rate"] == 100.0
    assert record["oracle_memory_ids"] == ["memory_quote_contract_repair"]
