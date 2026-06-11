from __future__ import annotations

from pathlib import Path

from app.config import AppConfig
from app.memory import MemorySuppressionEvent
from app.state import (
    CommandResult,
    FailureSummary,
    PatchFile,
    PatchPlan,
    PatchReviewFinding,
    PatchValidationResult,
    Plan,
    ScoutBrief,
    TaskState,
)
from app.workflow import RepoPilotWorkflow


class FakeLLMClient:
    def __init__(self):
        self.calls = 0

    def chat_json(self, system_prompt: str, user_prompt: str, **_: object) -> dict:
        self.calls += 1
        if self.calls == 1:
            return {
                "task_type": "feature_add",
                "goal": "Add a health endpoint",
                "search_queries": ["FastAPI"],
                "candidate_paths": ["main.py"],
                "validation_command": "pytest",
            }
        return {
            "reason": "Add a placeholder update.",
            "summary": "Prepared one file update.",
            "files": [
                {
                    "path": "main.py",
                    "reason": "Add health endpoint placeholder.",
                    "new_content": "from fastapi import FastAPI\n\napp = FastAPI()\n",
                }
            ],
        }


def build_workflow() -> RepoPilotWorkflow:
    root = Path(__file__).resolve().parents[1]
    config = AppConfig(
        root_dir=root,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=20,
        command_timeout=5,
    )
    return RepoPilotWorkflow(config, FakeLLMClient())


def test_workflow_dry_run(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("from fastapi import FastAPI\n", encoding="utf-8")

    config = AppConfig(
        root_dir=tmp_path,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=5,
        command_timeout=5,
    )
    workflow = RepoPilotWorkflow(config, FakeLLMClient())
    state = workflow.run(str(repo), "Add health endpoint", dry_run=True)

    assert state.plan is not None
    assert state.patch_plan is not None
    assert state.patch_result is not None
    assert state.patch_result.dry_run is True
    assert state.command_result is None
    assert "Validation: skipped in dry-run mode." in state.final_summary


def test_workflow_detects_missing_required_test_files_before_staged_repair(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "tests" / "services").mkdir(parents=True)
    (repo / "tests" / "services" / "test_order_service.py").write_text(
        "def test_existing_order_service():\n    assert True\n",
        encoding="utf-8",
    )

    missing = RepoPilotWorkflow._missing_required_test_files(
        repo,
        "python -m pytest tests/integration/test_cancel_order_flow.py tests/services/test_order_service.py -q",
    )

    assert missing == ["tests/integration/test_cancel_order_flow.py"]


def test_workflow_retries_once_for_feature_add(tmp_path: Path):
    class RetryLLMClient:
        def __init__(self):
            self.calls = 0

        def chat_json(self, system_prompt: str, user_prompt: str, **_: object) -> dict:
            self.calls += 1
            if self.calls == 1:
                return {
                    "task_type": "feature_add",
                    "goal": "Add health endpoint",
                    "search_queries": [],
                    "candidate_paths": ["main.py"],
                    "validation_command": "pytest",
                }
            if self.calls == 2:
                return {
                    "reason": "First patch",
                    "summary": "First patch",
                    "files": [{"path": "main.py", "reason": "", "new_content": "broken"}],
                }
            return {
                "reason": "Retry patch",
                "summary": "Retry patch",
                "files": [{"path": "main.py", "reason": "", "new_content": "fixed"}],
            }

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("original", encoding="utf-8")

    config = AppConfig(
        root_dir=tmp_path,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=5,
        command_timeout=5,
    )
    workflow = RepoPilotWorkflow(config, RetryLLMClient())
    workflow._test_runner.run = lambda repo_path, plan, explicit_command: CommandResult(  # type: ignore[method-assign]
        command="pytest",
        cwd=str(repo_path),
        exit_code=1 if Path(repo_path / "main.py").read_text(encoding="utf-8") == "broken" else 0,
        stdout="",
        stderr="failed once",
        duration_seconds=0.1,
        timed_out=False,
    )

    state = workflow.run(str(repo), "Add health endpoint", dry_run=False)

    assert state.command_result is not None
    assert state.command_result.exit_code == 0
    assert state.patch_plan is not None
    assert state.patch_plan.summary == "Retry patch"


def test_workflow_rewrites_patch_rejected_by_reviewer(tmp_path: Path):
    class ReviewerRewriteLLMClient:
        def __init__(self):
            self.calls = 0

        def chat_json(self, system_prompt: str, user_prompt: str, **_: object) -> dict:
            self.calls += 1
            if self.calls == 1:
                return {
                    "task_type": "test_generation",
                    "goal": "Create cancel-order flow tests",
                    "search_queries": [],
                    "candidate_paths": ["tests/services/test_order_service.py"],
                    "validation_command": "pytest",
                }
            if self.calls == 2:
                return {
                    "reason": "Invalid test hook",
                    "summary": "Invents missing failure hook.",
                    "files": [
                        {
                            "path": "tests/services/test_order_service.py",
                            "reason": "",
                            "new_content": "def test_cancel(repo):\n    repo.set_fail_next_release(True)\n",
                        }
                    ],
                }
            assert "Patch validation rejected" in user_prompt
            return {
                "reason": "Safe test",
                "summary": "Uses existing behavior only.",
                "files": [
                    {
                        "path": "tests/services/test_order_service.py",
                        "reason": "",
                        "new_content": "def test_cancel():\n    assert True\n",
                    }
                ],
            }

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "tests" / "services").mkdir(parents=True)
    (repo / "tests" / "services" / "test_order_service.py").write_text("def test_old():\n    assert True\n", encoding="utf-8")

    config = AppConfig(
        root_dir=tmp_path,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=5,
        command_timeout=5,
    )
    llm_client = ReviewerRewriteLLMClient()
    workflow = RepoPilotWorkflow(config, llm_client)
    workflow._test_runner.run = lambda repo_path, plan, explicit_command: CommandResult(  # type: ignore[method-assign]
        command="pytest",
        cwd=str(repo_path),
        exit_code=0,
        stdout="",
        stderr="",
        duration_seconds=0.1,
        timed_out=False,
    )

    state = workflow.run(str(repo), "Create cancel-order flow tests", dry_run=False)

    assert llm_client.calls == 3
    assert state.patch_review_rejections
    assert "set_fail_next_release" not in (repo / "tests" / "services" / "test_order_service.py").read_text(
        encoding="utf-8"
    )
    assert state.patch_plan is not None
    assert state.patch_plan.summary == "Uses existing behavior only."


def test_workflow_uses_targeted_cancel_order_rewrite_for_deterministic_test_failures(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()

    workflow = build_workflow()

    validations = [
        PatchValidationResult(
            accepted=False,
            findings=[
                PatchReviewFinding(
                    rule_id="cancel_failure_test_without_failure_seam",
                    severity="error",
                    path="tests/services/test_order_service.py",
                    message="Invalid rollback seam.",
                )
            ],
            suggested_rewrite_feedback="Patch validation rejected the previous patch.",
        ),
        PatchValidationResult(
            accepted=False,
            findings=[
                PatchReviewFinding(
                    rule_id="cancel_failure_test_without_failure_seam",
                    severity="error",
                    path="tests/services/test_order_service.py",
                    message="Invalid rollback seam remains.",
                )
            ],
            suggested_rewrite_feedback="Patch validation rejected the previous patch again.",
        ),
        PatchValidationResult(accepted=True),
    ]

    class StubPatchValidator:
        def __init__(self):
            self.calls = 0

        def validate(self, *args, **kwargs):
            result = validations[min(self.calls, len(validations) - 1)]
            self.calls += 1
            return result

        @staticmethod
        def render_feedback(result):
            return result.suggested_rewrite_feedback

    class StubPatchGenerator:
        def __init__(self):
            self.calls = 0
            self.failure_contexts: list[str] = []

        def generate(self, task, plan, file_contexts, failure_context=""):
            self.calls += 1
            self.failure_contexts.append(failure_context)
            return PatchPlan(
                files=[
                    PatchFile(
                        path="app/services/order_service.py",
                        reason="rewrite",
                        new_content=f"# rewrite {self.calls}\n",
                    )
                ],
                reason="rewrite",
                summary=f"rewrite {self.calls}",
            )

    workflow._patch_validator = StubPatchValidator()  # type: ignore[assignment]
    workflow._patch_generator = StubPatchGenerator()  # type: ignore[assignment]

    state = TaskState(
        repo_path=repo,
        task="Title: Add cancel-order flow tests\nTask type: test_generation",
        task_type="test_generation",
        plan=Plan(task_type="test_generation", goal="cancel-order tests", validation_command="pytest"),
    )

    initial_patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/services/test_order_service.py",
                reason="bad test",
                new_content="def test_cancel_order_preserves_state_on_failure():\n    assert True\n",
            )
        ],
        reason="initial",
        summary="initial",
    )

    rewritten = workflow._validate_and_rewrite_patch(
        repo=repo,
        task=state.task,
        state=state,
        patch_plan=initial_patch,
        file_contexts={},
        failure_context="Failure context",
        active_clusters=[],
        validation_command="pytest",
        allowed_paths=None,
    )

    assert rewritten.summary == "rewrite 2"
    assert workflow._patch_generator.calls == 2  # type: ignore[attr-defined]
    assert len(state.patch_validation_results) == 3
    assert any("Targeted cancel-order rewrite guidance" in item for item in state.patch_review_rejections)


def test_cancel_order_targeted_rewrite_feedback_guides_service_and_integration_helpers():
    validation = type(
        "Validation",
        (),
        {
            "findings": [
                PatchReviewFinding(
                    rule_id="cancel_failure_test_without_failure_seam",
                    severity="error",
                    path="tests/services/test_order_service.py",
                    message="Invalid rollback seam.",
                ),
                PatchReviewFinding(
                    rule_id="test_undefined_names",
                    severity="error",
                    path="tests/integration/test_order_flow.py",
                    message="Undefined helper names.",
                ),
            ]
        },
    )()

    feedback = RepoPilotWorkflow._augment_cancel_order_rewrite_feedback(validation, allowed_paths=None)

    assert "Targeted cancel-order rewrite guidance" in feedback
    assert "tests/services/test_order_service.py, repository context already covers cancel success and inventory restoration" in feedback
    assert "import cancel_order from app.services.order_service" in feedback
    assert "do not invent get_order_by_id" in feedback.lower()


def test_workflow_uses_rollback_clean_context_rewrite_for_submit_order_failures(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()

    workflow = build_workflow()

    validations = [
        PatchValidationResult(
            accepted=False,
            findings=[
                PatchReviewFinding(
                    rule_id="submit_order_double_reserve_test",
                    severity="error",
                    path="tests/services/test_submit_order_rollback_service.py",
                    message="Manual reserve before submit_order.",
                )
            ],
            suggested_rewrite_feedback="Patch validation rejected the previous patch.",
        ),
        PatchValidationResult(
            accepted=False,
            findings=[
                PatchReviewFinding(
                    rule_id="tests_only_with_app_clusters",
                    severity="error",
                    path="tests/services/test_submit_order_rollback_service.py",
                    message="Patch only edits tests while rollback app-code clusters are active.",
                ),
                PatchReviewFinding(
                    rule_id="task_response_field_missing",
                    severity="error",
                    path="app/schemas/checkout.py",
                    message="shipping_fee is missing from schema.",
                ),
            ],
            suggested_rewrite_feedback="Patch validation rejected the previous patch again.",
        ),
        PatchValidationResult(accepted=True),
    ]

    class StubPatchValidator:
        def __init__(self):
            self.calls = 0

        def validate(self, *args, **kwargs):
            result = validations[min(self.calls, len(validations) - 1)]
            self.calls += 1
            return result

        @staticmethod
        def render_feedback(result):
            return result.suggested_rewrite_feedback

    class StubPatchGenerator:
        def __init__(self):
            self.calls = 0
            self.failure_contexts: list[str] = []

        def generate(self, task, plan, file_contexts, failure_context=""):
            self.calls += 1
            self.failure_contexts.append(failure_context)
            return PatchPlan(
                files=[
                    PatchFile(
                        path="app/services/checkout_service.py",
                        reason="rewrite",
                        new_content=f"# rewrite {self.calls}\n",
                    )
                ],
                reason="rewrite",
                summary=f"rewrite {self.calls}",
            )

    workflow._patch_validator = StubPatchValidator()  # type: ignore[assignment]
    workflow._patch_generator = StubPatchGenerator()  # type: ignore[assignment]

    state = TaskState(
        repo_path=repo,
        task="\n".join(
            [
                "Title: Create submit-order persistence rollback contract tests",
                "Task type: test_generation",
                "Description: Add integration and service tests that verify submit_order rolls back inventory reservation and does not append an order when order persistence fails.",
                "Relevant files:",
                "- tests/integration/test_submit_order_rollback_contract.py",
                "- tests/services/test_submit_order_rollback_service.py",
            ]
        ),
        task_type="test_generation",
        plan=Plan(task_type="test_generation", goal="submit-order rollback tests", validation_command="pytest"),
    )

    initial_patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/services/test_submit_order_rollback_service.py",
                reason="bad rollback test",
                new_content="def test_submit_order_rollback():\n    assert True\n",
            )
        ],
        reason="initial",
        summary="initial",
    )

    rewritten = workflow._validate_and_rewrite_patch(
        repo=repo,
        task=state.task,
        state=state,
        patch_plan=initial_patch,
        file_contexts={},
        failure_context="Failure context",
        active_clusters=["submit_order_rollback"],
        validation_command="pytest",
        allowed_paths=None,
    )

    assert rewritten.summary == "rewrite 2"
    assert workflow._patch_generator.calls == 2  # type: ignore[attr-defined]
    assert len(state.patch_validation_results) == 3
    assert any("Rollback clean-context reviewer" in item for item in state.patch_review_rejections)
    clean_context = workflow._patch_generator.failure_contexts[1]  # type: ignore[attr-defined]
    assert "Rollback clean-context reviewer" in clean_context
    assert "Patch validation rejected the previous patch." not in clean_context


def test_workflow_uses_submit_order_quote_isolation_rewrite(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()

    workflow = build_workflow()

    validations = [
        PatchValidationResult(
            accepted=False,
            findings=[
                PatchReviewFinding(
                    rule_id="submit_order_quote_path_touched",
                    severity="error",
                    path="app/serializers/quote_serializer.py",
                    message="Quote serializer should stay frozen.",
                )
            ],
            suggested_rewrite_feedback="Patch validation rejected the previous patch.",
        ),
        PatchValidationResult(
            accepted=False,
            findings=[
                PatchReviewFinding(
                    rule_id="submit_order_quote_path_touched",
                    severity="error",
                    path="app/serializers/quote_serializer.py",
                    message="Quote serializer should stay frozen.",
                )
            ],
            suggested_rewrite_feedback="Patch validation rejected the previous patch again.",
        ),
        PatchValidationResult(accepted=True),
    ]

    class StubPatchValidator:
        def __init__(self):
            self.calls = 0

        def validate(self, *args, **kwargs):
            result = validations[min(self.calls, len(validations) - 1)]
            self.calls += 1
            return result

        @staticmethod
        def render_feedback(result):
            return result.suggested_rewrite_feedback

    class StubPatchGenerator:
        def __init__(self):
            self.calls = 0
            self.failure_contexts: list[str] = []

        def generate(self, task, plan, file_contexts, failure_context=""):
            self.calls += 1
            self.failure_contexts.append(failure_context)
            return PatchPlan(
                files=[
                    PatchFile(
                        path="app/services/checkout_service.py",
                        reason="rewrite",
                        new_content=f"# rewrite {self.calls}\n",
                    )
                ],
                reason="rewrite",
                summary=f"rewrite {self.calls}",
            )

    workflow._patch_validator = StubPatchValidator()  # type: ignore[assignment]
    workflow._patch_generator = StubPatchGenerator()  # type: ignore[assignment]

    state = TaskState(
        repo_path=repo,
        task="\n".join(
            [
                "Title: Create submit-order persistence rollback contract tests",
                "Task type: test_generation",
                "Relevant files:",
                "- tests/integration/test_submit_order_rollback_contract.py",
                "- tests/services/test_submit_order_rollback_service.py",
            ]
        ),
        task_type="test_generation",
        plan=Plan(task_type="test_generation", goal="submit-order rollback tests", validation_command="pytest"),
    )

    initial_patch = PatchPlan(
        files=[
            PatchFile(
                path="app/serializers/quote_serializer.py",
                reason="bad quote edit",
                new_content="def serialize_quote(value):\n    return value\n",
            )
        ],
        reason="initial",
        summary="initial",
    )

    rewritten = workflow._validate_and_rewrite_patch(
        repo=repo,
        task=state.task,
        state=state,
        patch_plan=initial_patch,
        file_contexts={},
        failure_context="Failure context",
        active_clusters=["submit_order_rollback"],
        validation_command="pytest",
        allowed_paths=None,
    )

    assert rewritten.summary == "rewrite 2"
    assert workflow._patch_generator.calls == 2  # type: ignore[attr-defined]
    assert any("Submit-order quote isolation rewrite" in item for item in state.patch_review_rejections)
    isolation_context = workflow._patch_generator.failure_contexts[1]  # type: ignore[attr-defined]
    assert "Submit-order quote isolation rewrite" in isolation_context


def test_workflow_multi_v1_runs_scout_as_advisory_by_default(tmp_path: Path):
    class MultiAgentLLMClient:
        def __init__(self):
            self.calls = 0
            self.user_prompts: list[str] = []

        def chat_json(self, system_prompt: str, user_prompt: str, **_: object) -> dict:
            self.calls += 1
            self.user_prompts.append(user_prompt)
            if self.calls == 1:
                return {
                    "goal": "Scout the cancel-order flow",
                    "search_queries": ["cancel_order", "audit_event_count"],
                    "candidate_paths": ["app/services/order_service.py"],
                    "focus_hints": ["Inspect the existing order service entrypoint first."],
                    "risk_notes": ["Do not drift into quote-only fixes if cancel-order is still failing."],
                }
            if self.calls == 2:
                assert "Inspect the existing order service entrypoint first." not in user_prompt
                return {
                    "task_type": "test_generation",
                    "goal": "Create cancel-order flow tests",
                    "search_queries": ["tests/integration/test_cancel_order_flow.py"],
                    "candidate_paths": ["tests/integration/test_cancel_order_flow.py"],
                    "validation_command": "pytest",
                }
            return {
                "reason": "Write one target test file.",
                "summary": "Prepared one test update.",
                "files": [
                    {
                        "path": "tests/integration/test_cancel_order_flow.py",
                        "reason": "",
                        "new_content": "def test_cancel_order_flow():\n    assert True\n",
                    }
                ],
            }

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app" / "services").mkdir(parents=True)
    (repo / "app" / "services" / "order_service.py").write_text("def cancel_order():\n    return True\n", encoding="utf-8")
    (repo / "tests" / "integration").mkdir(parents=True)
    (repo / "tests" / "integration" / "test_cancel_order_flow.py").write_text("", encoding="utf-8")

    config = AppConfig(
        root_dir=tmp_path,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=5,
        command_timeout=5,
    )
    workflow = RepoPilotWorkflow(config, MultiAgentLLMClient(), use_memory=False, agent_mode="multi_v1")
    state = workflow.run(
        str(repo),
        "\n".join(
            [
                "Title: Create cancel-order tests",
                "Task type: test_generation",
                "Description: Add cancel-order coverage.",
                "Cross subsystems: checkout, orders",
                "Relevant files:",
                "- app/services/order_service.py",
                "- tests/integration/test_cancel_order_flow.py",
            ]
        ),
        dry_run=True,
    )

    assert state.agent_mode == "multi_v1"
    assert state.scout_brief is not None
    assert state.scout_promoted is False
    assert state.scout_brief.candidate_paths == ["app/services/order_service.py"]
    assert state.plan is not None
    assert "cancel_order" not in state.plan.search_queries
    assert state.plan.candidate_paths == [
        "tests/integration/test_cancel_order_flow.py",
        "app/services/order_service.py",
    ]
    assert "Validation: skipped in dry-run mode." in state.final_summary


def test_multi_v1_does_not_trigger_on_fulfillment_alone():
    workflow = build_workflow()
    workflow._agent_mode = "multi_v1"  # type: ignore[attr-defined]
    task = "\n".join(
        [
            "Title: Fix fulfillment fallback",
            "Task type: bug_fix",
            "Description: Fix fulfillment fallback for unsupported regions.",
        ]
    )

    assert workflow._should_use_multi_agent_v1(task) is False


def test_multi_v1_does_not_trigger_on_cross_subsystem_feature_add():
    workflow = build_workflow()
    workflow._agent_mode = "multi_v1"  # type: ignore[attr-defined]
    task = "\n".join(
        [
            "Title: Add order detail audit count",
            "Task type: feature_add",
            "Description: Add audit count to the order detail projection.",
            "Cross subsystems: orders, serialization, audit",
        ]
    )

    assert workflow._should_use_multi_agent_v1(task) is False


def test_multi_v1_triggers_on_test_generation():
    workflow = build_workflow()
    workflow._agent_mode = "multi_v1"  # type: ignore[attr-defined]
    task = "\n".join(
        [
            "Title: Create cancel-order tests",
            "Task type: test_generation",
            "Description: Add cancel-order coverage.",
        ]
    )

    assert workflow._should_use_multi_agent_v1(task) is True


def test_multi_v2_critic_triggers_on_projection_test_generation_family():
    workflow = build_workflow()
    workflow._agent_mode = "multi_v2_critic"  # type: ignore[attr-defined]
    task = "\n".join(
        [
            "Title: Add quote default and bulk shipping contract tests",
            "Task type: test_generation",
            "Description: Validate checkout quote default quantity and bulk shipping_fee.",
            "Relevant files:",
            "- tests/api/test_quote_default_bulk_shipping_api.py",
            "- tests/services/test_quote_default_bulk_shipping_service.py",
        ]
    )

    assert workflow._critic_family_for_task(task, "test_generation") == "projection"
    assert workflow._should_use_multi_agent_v2_critic(task, "test_generation") is True


def test_multi_v2_critic_keeps_order_audit_projection_off_live_critic():
    workflow = build_workflow()
    workflow._agent_mode = "multi_v2_critic"  # type: ignore[attr-defined]
    task = "\n".join(
        [
            "Title: Create order audit projection contract tests",
            "Task type: test_generation",
            "Description: Add API and service tests that verify order detail exposes audit_event_count and audit_event_types without using checkout quote patterns.",
        ]
    )

    assert workflow._critic_family_for_task(task, "test_generation") is None
    assert workflow._should_use_multi_agent_v2_critic(task, "test_generation") is False


def test_multi_v2_critic_does_not_trigger_on_bug_fix_plan():
    workflow = build_workflow()
    workflow._agent_mode = "multi_v2_critic"  # type: ignore[attr-defined]
    task = "\n".join(
        [
            "Title: Fix quote serializer bug",
            "Task type: bug_fix",
            "Description: Preserve existing quote projection fields.",
        ]
    )

    assert workflow._should_use_multi_agent_v2_critic(task, "bug_fix") is False


def test_multi_v2_critic_routes_checkout_tier_family_to_shape_guard_only():
    workflow = build_workflow()
    workflow._agent_mode = "multi_v2_critic"  # type: ignore[attr-defined]
    task = "\n".join(
        [
            "Title: Add checkout tier quote tests",
            "Task type: test_generation",
            "Description: Validate checkout quote discount behavior for silver and gold tiers while reusing the shared app fixture.",
        ]
    )

    assert workflow._critic_family_for_task(task, "test_generation") == "shape_guard"
    assert workflow._should_use_multi_agent_v2_critic(task, "test_generation") is False


def test_multi_v2_critic_routes_cancel_order_family_to_retry_only_guard():
    workflow = build_workflow()
    workflow._agent_mode = "multi_v2_critic"  # type: ignore[attr-defined]
    task = "\n".join(
        [
            "Title: Create cancel-order rollback tests",
            "Task type: test_generation",
            "Description: Add cancel-order flow coverage that preserves state on failures.",
        ]
    )

    assert workflow._critic_family_for_task(task, "test_generation") == "rollback_retry_only"
    assert workflow._should_use_multi_agent_v2_critic(task, "test_generation") is False


def test_scout_promotion_keeps_quote_default_bulk_shipping_family():
    task = "\n".join(
        [
            "Title: Add quote default and bulk shipping contract tests",
            "Task type: test_generation",
            "Description: Validate checkout quote default quantity and bulk shipping_fee.",
            "Risk points:",
            "- copied tier values",
            "- final_total discount arithmetic drift",
            "Requires state rollback: False",
        ]
    )

    assert RepoPilotWorkflow._should_promote_scout_to_planner(task) is True


def test_scout_promotion_blocks_checkout_tier_discount_family():
    task = "\n".join(
        [
            "Title: Add checkout tier quote tests",
            "Task type: test_generation",
            "Description: Validate checkout quote discount behavior for silver and gold tiers.",
        ]
    )

    assert RepoPilotWorkflow._should_promote_scout_to_planner(task) is False


def test_scout_promotion_blocks_order_detail_family():
    task = "\n".join(
        [
            "Title: Add order-detail region ETA contract tests",
            "Task type: test_generation",
            "Description: Validate order detail region and fulfillment ETA projection.",
        ]
    )

    assert RepoPilotWorkflow._should_promote_scout_to_planner(task) is False


def test_test_generation_candidate_paths_prioritize_test_entrypoints():
    task = "\n".join(
        [
            "Title: Add order detail tests",
            "Task type: test_generation",
            "Regression-related files:",
            "- app/services/order_service.py",
            "- tests/api/test_orders_api.py",
            "Relevant files:",
            "- app/serializers/order_serializer.py",
            "- tests/services/test_order_service.py",
        ]
    )
    repo_files = [
        "tests/conftest.py",
        "tests/api/test_orders_api.py",
        "tests/services/test_order_service.py",
        "app/services/order_service.py",
        "app/serializers/order_serializer.py",
    ]

    prioritized = RepoPilotWorkflow._prioritize_test_generation_candidate_paths(
        task,
        ["app/services/order_service.py", "app/serializers/order_serializer.py"],
        repo_files,
    )

    assert prioritized[:3] == [
        "tests/api/test_orders_api.py",
        "tests/services/test_order_service.py",
        "tests/conftest.py",
    ]
    assert prioritized[3:] == [
        "app/services/order_service.py",
        "app/serializers/order_serializer.py",
    ]


def test_workflow_promotes_scout_for_quote_default_bulk_shipping(tmp_path: Path):
    class QuoteShippingLLMClient:
        def __init__(self):
            self.calls = 0
            self.user_prompts: list[str] = []

        def chat_json(self, system_prompt: str, user_prompt: str, **_: object) -> dict:
            self.calls += 1
            self.user_prompts.append(user_prompt)
            if self.calls == 1:
                return {
                    "goal": "Scout quote shipping tests",
                    "search_queries": ["calculate_shipping_fee quantity"],
                    "candidate_paths": ["app/services/pricing_service.py"],
                    "focus_hints": ["Assert shipping_fee from calculate_shipping_fee(quantity) before final_total."],
                    "risk_notes": ["Serializer may omit shipping_fee."],
                }
            if self.calls == 2:
                assert "Assert shipping_fee from calculate_shipping_fee(quantity) before final_total." in user_prompt
                return {
                    "task_type": "test_generation",
                    "goal": "Create quote shipping tests",
                    "search_queries": ["tests/api/test_quote_default_bulk_shipping_api.py"],
                    "candidate_paths": ["tests/api/test_quote_default_bulk_shipping_api.py"],
                    "validation_command": "pytest",
                }
            return {
                "reason": "Write target tests.",
                "summary": "Prepared quote shipping tests.",
                "files": [
                    {
                        "path": "tests/api/test_quote_default_bulk_shipping_api.py",
                        "reason": "",
                        "new_content": "def test_quote_shipping():\n    assert True\n",
                    }
                ],
            }

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app" / "services").mkdir(parents=True)
    (repo / "app" / "services" / "pricing_service.py").write_text(
        "def calculate_shipping_fee(quantity):\n    return 12\n",
        encoding="utf-8",
    )
    (repo / "tests" / "api").mkdir(parents=True)
    (repo / "tests" / "api" / "test_quote_default_bulk_shipping_api.py").write_text("", encoding="utf-8")

    config = AppConfig(
        root_dir=tmp_path,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=5,
        command_timeout=5,
    )
    workflow = RepoPilotWorkflow(config, QuoteShippingLLMClient(), use_memory=False, agent_mode="multi_v1")
    state = workflow.run(
        str(repo),
        "\n".join(
            [
                "Title: Add quote default and bulk shipping tests",
                "Task type: test_generation",
                "Description: Validate checkout quote default quantity and bulk shipping_fee.",
            ]
        ),
        dry_run=True,
    )

    assert state.scout_brief is not None
    assert state.scout_promoted is True
    assert state.scout_promoted_candidate_paths == ["app/services/pricing_service.py"]
    assert "calculate_shipping_fee quantity" in state.plan.search_queries


def test_scout_filter_drops_quote_hints_for_non_quote_tasks():
    scout_brief = ScoutBrief(
        goal="Scout order detail",
        search_queries=["pricing_service shipping_fee", "order detail audit"],
        candidate_paths=["app/services/order_service.py", "app/services/pricing_service.py"],
        focus_hints=["Validate checkout final_total first", "Update order serializer"],
        risk_notes=["Avoid quote contract drift", "Keep schema synchronized"],
    )

    filtered = RepoPilotWorkflow._filter_scout_brief_for_task(
        "Title: Expose audit_event_count\nTask type: feature_add",
        scout_brief,
    )

    assert filtered.search_queries == ["order detail audit"]
    assert filtered.focus_hints == ["Update order serializer"]
    assert filtered.risk_notes == ["Keep schema synchronized"]
    assert filtered.candidate_paths == ["app/services/order_service.py", "app/services/pricing_service.py"]


def test_scout_filter_keeps_quote_hints_for_quote_tasks():
    scout_brief = ScoutBrief(
        goal="Scout quote tests",
        search_queries=["pricing_service shipping_fee"],
        candidate_paths=["app/services/pricing_service.py"],
        focus_hints=["Validate checkout final_total first"],
        risk_notes=["Avoid quote contract drift"],
    )

    filtered = RepoPilotWorkflow._filter_scout_brief_for_task(
        "Title: Create quote contract tests\nTask type: test_generation",
        scout_brief,
    )

    assert filtered == scout_brief


def test_workflow_multi_v2_critic_injects_first_patch_guidance(tmp_path: Path):
    class CriticLLMClient:
        def __init__(self):
            self.calls = 0

        def chat_json(self, system_prompt: str, user_prompt: str, **_: object) -> dict:
            self.calls += 1
            if self.calls == 1:
                return {
                    "goal": "Scout quote default and bulk shipping tests",
                    "search_queries": ["pricing_service shipping_fee"],
                    "candidate_paths": ["app/services/pricing_service.py"],
                    "focus_hints": ["Read pricing_service before writing shipping assertions."],
                    "risk_notes": ["Do not drift into order-detail projection fixes."],
                }
            if self.calls == 2:
                return {
                    "task_type": "test_generation",
                    "goal": "Create quote default and bulk shipping tests",
                    "search_queries": ["tests/api/test_quote_default_bulk_shipping_api.py"],
                    "candidate_paths": ["tests/api/test_quote_default_bulk_shipping_api.py"],
                    "validation_command": "pytest",
                }
            if self.calls == 3:
                assert "Draft plan:" in user_prompt
                return {
                    "goal": "Guard quote contract drift",
                    "search_queries": ["serialize_quote shipping_fee"],
                    "candidate_paths": ["app/serializers/quote_serializer.py", "app/schemas/checkout.py"],
                    "focus_hints": ["Update service, serializer, and schema together."],
                    "required_response_fields": ["shipping_fee", "final_total"],
                    "forbidden_shortcuts": ["Do not patch tests only."],
                    "validation_focus": ["Keep API and service tier quote assertions aligned."],
                }
            assert "Critic guidance:" in user_prompt
            assert "Update service, serializer, and schema together." in user_prompt
            assert "Keep these response fields aligned across service, serializer, and schema: shipping_fee, final_total" in user_prompt
            return {
                "reason": "Write target tests.",
                "summary": "Prepared guided quote shipping tests.",
                "files": [
                    {
                        "path": "tests/api/test_quote_default_bulk_shipping_api.py",
                        "reason": "",
                        "new_content": "def test_quote_default_shipping():\n    assert True\n",
                    },
                    {
                        "path": "tests/services/test_quote_default_bulk_shipping_service.py",
                        "reason": "",
                        "new_content": "def test_quote_bulk_shipping_service():\n    assert True\n",
                    }
                ],
            }

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app" / "services").mkdir(parents=True)
    (repo / "app" / "services" / "pricing_service.py").write_text(
        "def calculate_shipping_fee(quantity):\n    return 8\n",
        encoding="utf-8",
    )
    (repo / "app" / "serializers").mkdir(parents=True)
    (repo / "app" / "serializers" / "quote_serializer.py").write_text(
        "def serialize_quote(value):\n    return value\n",
        encoding="utf-8",
    )
    (repo / "app" / "schemas").mkdir(parents=True)
    (repo / "app" / "schemas" / "checkout.py").write_text(
        "class CheckoutQuoteResponse:\n    pass\n",
        encoding="utf-8",
    )
    (repo / "tests" / "api").mkdir(parents=True)
    (repo / "tests" / "api" / "test_quote_default_bulk_shipping_api.py").write_text("", encoding="utf-8")
    (repo / "tests" / "services").mkdir(parents=True)
    (repo / "tests" / "services" / "test_quote_default_bulk_shipping_service.py").write_text(
        "",
        encoding="utf-8",
    )

    config = AppConfig(
        root_dir=tmp_path,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=5,
        command_timeout=5,
    )
    workflow = RepoPilotWorkflow(config, CriticLLMClient(), use_memory=False, agent_mode="multi_v2_critic")
    state = workflow.run(
        str(repo),
        "\n".join(
            [
                "Title: Add quote default and bulk shipping contract tests",
                "Task type: test_generation",
                "Description: Validate checkout quote default quantity and bulk shipping_fee.",
                "Relevant files:",
                "- tests/api/test_quote_default_bulk_shipping_api.py",
                "- tests/services/test_quote_default_bulk_shipping_service.py",
                "- app/serializers/quote_serializer.py",
                "- app/schemas/checkout.py",
            ]
        ),
        dry_run=True,
    )

    assert state.agent_mode == "multi_v2_critic"
    assert state.critic_brief is not None
    assert state.plan is not None
    assert "serialize_quote shipping_fee" in state.plan.search_queries
    assert "app/serializers/quote_serializer.py" in state.plan.candidate_paths
    assert any("shipping_fee, final_total" in item for item in state.plan.patch_hints)
    assert "Validation: skipped in dry-run mode." in state.final_summary


def test_workflow_can_retry_multiple_times_for_feature_add(tmp_path: Path):
    class MultiRetryLLMClient:
        def __init__(self):
            self.calls = 0

        def chat_json(self, system_prompt: str, user_prompt: str, **_: object) -> dict:
            self.calls += 1
            if self.calls == 1:
                return {
                    "task_type": "feature_add",
                    "goal": "Add health endpoint",
                    "search_queries": [],
                    "candidate_paths": ["main.py"],
                    "validation_command": "pytest",
                }
            if self.calls == 2:
                return {
                    "reason": "First patch",
                    "summary": "First patch",
                    "files": [{"path": "main.py", "reason": "", "new_content": "broken_once"}],
                }
            if self.calls == 3:
                return {
                    "reason": "Second patch",
                    "summary": "Second patch",
                    "files": [{"path": "main.py", "reason": "", "new_content": "broken_twice"}],
                }
            return {
                "reason": "Final patch",
                "summary": "Final patch",
                "files": [{"path": "main.py", "reason": "", "new_content": "fixed"}],
            }

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("original", encoding="utf-8")

    config = AppConfig(
        root_dir=tmp_path,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=5,
        command_timeout=5,
    )
    workflow = RepoPilotWorkflow(config, MultiRetryLLMClient())
    workflow._test_runner.run = lambda repo_path, plan, explicit_command: CommandResult(  # type: ignore[method-assign]
        command="pytest",
        cwd=str(repo_path),
        exit_code=0 if Path(repo_path / "main.py").read_text(encoding="utf-8") == "fixed" else 1,
        stdout="tests/test_health.py:3: AssertionError" if Path(repo_path / "main.py").read_text(encoding="utf-8") != "fixed" else "",
        stderr="app/main.py:1: NameError" if Path(repo_path / "main.py").read_text(encoding="utf-8") != "fixed" else "",
        duration_seconds=0.1,
        timed_out=False,
    )

    state = workflow.run(str(repo), "Add health endpoint", dry_run=False)

    assert state.command_result is not None
    assert state.command_result.exit_code == 0
    assert state.patch_plan is not None
    assert state.patch_plan.summary == "Final patch"


def test_workflow_retries_for_bug_fix(tmp_path: Path):
    class BugFixRetryLLMClient:
        def __init__(self):
            self.calls = 0

        def chat_json(self, system_prompt: str, user_prompt: str, **_: object) -> dict:
            self.calls += 1
            if self.calls == 1:
                return {
                    "task_type": "bug_fix",
                    "goal": "Fix repository error",
                    "search_queries": [],
                    "candidate_paths": ["main.py"],
                    "validation_command": "pytest",
                }
            if self.calls == 2:
                return {
                    "reason": "First patch",
                    "summary": "First patch",
                    "files": [{"path": "main.py", "reason": "", "new_content": "broken"}],
                }
            return {
                "reason": "Retry patch",
                "summary": "Retry patch",
                "files": [{"path": "main.py", "reason": "", "new_content": "fixed"}],
            }

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.py").write_text("original", encoding="utf-8")

    config = AppConfig(
        root_dir=tmp_path,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=5,
        command_timeout=5,
    )
    workflow = RepoPilotWorkflow(config, BugFixRetryLLMClient())
    workflow._test_runner.run = lambda repo_path, plan, explicit_command: CommandResult(  # type: ignore[method-assign]
        command="pytest",
        cwd=str(repo_path),
        exit_code=1 if Path(repo_path / "main.py").read_text(encoding="utf-8") == "broken" else 0,
        stdout="app/repositories/item_repository.py:23: IndexError",
        stderr="",
        duration_seconds=0.1,
        timed_out=False,
    )

    state = workflow.run(str(repo), "Fix missing item bug", dry_run=False)

    assert state.command_result is not None
    assert state.command_result.exit_code == 0
    assert state.patch_plan is not None
    assert state.patch_plan.summary == "Retry patch"


def test_retry_context_uses_relevant_and_failure_files(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "app" / "services").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "app" / "services" / "item_service.py").write_text("service = True\n", encoding="utf-8")
    (repo / "tests" / "test_item_service.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")

    config = AppConfig(
        root_dir=tmp_path,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=5,
        command_timeout=5,
    )
    workflow = RepoPilotWorkflow(config, FakeLLMClient())
    state = type(
        "State",
        (),
        {
            "selected_files": [],
            "task": "\n".join(
                [
                    "Title: Add create_item service tests",
                    "Relevant files:",
                    "- tests/test_item_service.py",
                ]
            ),
            "command_result": CommandResult(
                command="pytest",
                cwd=str(repo),
                exit_code=1,
                stdout="FAILED tests/test_item_service.py::test_create_item_defaults_stock_to_zero\napp/services/item_service.py:12: AssertionError\n",
                stderr="",
                duration_seconds=0.1,
                timed_out=False,
            ),
        },
    )()

    contexts = workflow._refresh_retry_contexts(repo, state)  # type: ignore[arg-type]

    assert "tests/test_item_service.py" in contexts
    assert "app/services/item_service.py" in contexts


def test_retry_context_infers_semantic_failure_files(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "app" / "services").mkdir(parents=True)
    (repo / "app" / "utils").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "app" / "services" / "item_service.py").write_text("service = True\n", encoding="utf-8")
    (repo / "app" / "utils" / "formatters.py").write_text("def format_price(v): return str(v)\n", encoding="utf-8")
    (repo / "tests" / "test_item_service.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")

    config = AppConfig(
        root_dir=tmp_path,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=10,
        command_timeout=5,
    )
    workflow = RepoPilotWorkflow(config, FakeLLMClient())
    state = type(
        "State",
        (),
        {
            "selected_files": ["tests/test_item_service.py"],
            "task": "Title: Add create_item service tests",
            "command_result": CommandResult(
                command="pytest",
                cwd=str(repo),
                exit_code=1,
                stdout="assert item[\"price\"] == '15.00'\nE AssertionError: assert '15' == '15.00'\n",
                stderr="",
                duration_seconds=0.1,
                timed_out=False,
            ),
        },
    )()

    contexts = workflow._refresh_retry_contexts(repo, state)  # type: ignore[arg-type]

    assert "app/utils/formatters.py" in contexts


def test_submit_order_rollback_retry_context_warns_against_double_reserve(tmp_path: Path):
    workflow = build_workflow()
    state = TaskState(
        repo_path=tmp_path,
        task="\n".join(
            [
                "Title: Create submit-order persistence rollback contract tests",
                "Task type: test_generation",
                "Description: Add tests that verify submit_order rolls back inventory reservation when persistence fails.",
                "Requires state rollback: True",
            ]
        ),
        task_type="test_generation",
        failure_summary=FailureSummary(should_retry=True, summary="inventory availability was not restored"),
        command_result=CommandResult(
            command="pytest",
            cwd=str(tmp_path),
            exit_code=1,
            stdout="\n".join(
                [
                    "reserve_inventory(\"kb-01\", 2)",
                    "submit_order(payload)",
                    "inventory_after = get_inventory_by_sku(\"kb-01\")",
                    "assert inventory_after[\"available\"] == initial_inventory[\"available\"]",
                    "E assert 6 == 8",
                ]
            ),
            stderr="",
            duration_seconds=0.1,
            timed_out=False,
        ),
    )

    context = workflow._build_failure_context(state)

    assert "checkout_service.submit_order, inventory_repository, and order_repository" in context
    assert "Do not manually call reserve_inventory before submit_order" in context
    assert "pre-reserving inventory double-reserves" in context


def test_retry_context_infers_v2_repository_files(tmp_path: Path):
    repo = tmp_path / "repo"
    (repo / "app" / "repositories").mkdir(parents=True)
    (repo / "app" / "api" / "routers").mkdir(parents=True)
    (repo / "tests" / "api").mkdir(parents=True)
    (repo / "tests" / "repositories").mkdir(parents=True)
    (repo / "app" / "repositories" / "item_repository.py").write_text("repo = True\n", encoding="utf-8")
    (repo / "app" / "api" / "routers" / "items.py").write_text("router = True\n", encoding="utf-8")
    (repo / "tests" / "api" / "test_items_api.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    (repo / "tests" / "repositories" / "test_item_repository.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")

    config = AppConfig(
        root_dir=tmp_path,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=10,
        command_timeout=5,
    )
    workflow = RepoPilotWorkflow(config, FakeLLMClient())
    state = type(
        "State",
        (),
        {
            "selected_files": [],
            "task": "Title: Normalize missing-item handling",
            "command_result": CommandResult(
                command="pytest",
                cwd=str(repo),
                exit_code=1,
                stdout="tests/api/test_items_api.py:10: IndexError\napp/repositories/item_repository.py:23: IndexError\n",
                stderr="",
                duration_seconds=0.1,
                timed_out=False,
            ),
        },
    )()

    contexts = workflow._refresh_retry_contexts(repo, state)  # type: ignore[arg-type]

    assert "app/repositories/item_repository.py" in contexts
    assert "app/api/routers/items.py" in contexts


def test_failure_context_keeps_acceptance_criteria_for_bug_fix():
    state = type(
        "State",
        (),
        {
            "task": "\n".join(
                [
                    "Title: Normalize missing-item handling",
                    "Acceptance criteria:",
                    "- Repository missing-item behavior is normalized to a clear ValueError.",
                    "- Service and API layers preserve the normalized not-found behavior.",
                ]
            ),
            "task_type": "bug_fix",
            "failure_summary": type("FailureSummary", (), {"summary": "1 failed"})(),
            "command_result": CommandResult(
                command="pytest",
                cwd="/tmp/repo",
                exit_code=1,
                stdout="assert item[\"price\"] == '12.00'\n",
                stderr="",
                duration_seconds=0.1,
                timed_out=False,
            ),
        },
    )()

    failure_context = build_workflow()._build_failure_context(state)  # type: ignore[arg-type]

    assert "Stable Contract:" in failure_context
    assert "Verified Current Facts:" in failure_context
    assert "Raw Validation Output:" in failure_context
    assert "Task acceptance criteria:" in failure_context
    assert "Repository missing-item behavior is normalized to a clear ValueError." in failure_context
    assert "Do not abandon the requested root bug fix" in failure_context


def test_failure_context_mentions_transactional_rollback_for_v3_bug_fix():
    state = type(
        "State",
        (),
        {
            "task": "\n".join(
                [
                    "Title: Rollback inventory when order persistence fails",
                    "Acceptance criteria:",
                    "- Failed order persistence does not leave inventory reserved.",
                    "Validation scope: integration",
                    "Cross subsystems: orders, inventory, checkout",
                    "Requires state rollback: True",
                ]
            ),
            "task_type": "bug_fix",
            "failure_summary": type("FailureSummary", (), {"summary": "2 failed"})(),
            "command_result": CommandResult(
                command="pytest",
                cwd="/tmp/repo",
                exit_code=1,
                stdout="tests/integration/test_order_flow.py:22: AssertionError\n",
                stderr="ValueError: Order persistence failed.",
                duration_seconds=0.1,
                timed_out=False,
            ),
        },
    )()

    failure_context = build_workflow()._build_failure_context(state)  # type: ignore[arg-type]

    assert "Validation scope: integration" in failure_context
    assert "Cross subsystems: orders, inventory, checkout" in failure_context
    assert "This bug_fix is transactional." in failure_context
    assert "Root-cause priority: rollback bug." in failure_context


def test_retry_context_infers_v3_semantic_failure_files(tmp_path: Path):
    repo = tmp_path / "repo"
    for rel_path in [
        "app/services/checkout_service.py",
        "app/services/pricing_service.py",
        "app/services/order_service.py",
        "app/services/audit_service.py",
        "app/repositories/catalog_repository.py",
        "app/repositories/inventory_repository.py",
        "app/repositories/order_repository.py",
        "app/domain/checkout_quote.py",
        "app/serializers/quote_serializer.py",
        "app/serializers/order_serializer.py",
        "app/policies/fulfillment_policy.py",
        "tests/api/test_checkout_tiers_api.py",
        "tests/services/test_checkout_tier_service.py",
        "tests/api/test_orders_api.py",
        "tests/services/test_order_service.py",
        "tests/integration/test_order_flow.py",
        "tests/integration/test_cancel_order_flow.py",
    ]:
        file_path = repo / rel_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text("x = 1\n", encoding="utf-8")

    config = AppConfig(
        root_dir=tmp_path,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=30,
        command_timeout=5,
    )
    workflow = RepoPilotWorkflow(config, FakeLLMClient())
    state = type(
        "State",
        (),
        {
            "selected_files": [],
            "task": "Title: Create cancel-order flow tests",
            "command_result": CommandResult(
                command="pytest",
                cwd=str(repo),
                exit_code=1,
                stdout=(
                    "KeyError: 'audit_event_count'\n"
                    "assert payload[\"fulfillment_eta_days\"] == 4\n"
                    "ValueError: Unknown sku: A123\n"
                    "ValueError: Order persistence failed.\n"
                    "TypeError: build_quote_summary() got an unexpected keyword argument 'final_total'\n"
                ),
                stderr="",
                duration_seconds=0.1,
                timed_out=False,
            ),
        },
    )()

    contexts = workflow._refresh_retry_contexts(repo, state)  # type: ignore[arg-type]

    assert "app/services/audit_service.py" in contexts
    assert "app/domain/checkout_quote.py" in contexts
    assert "app/policies/fulfillment_policy.py" in contexts
    assert "app/repositories/catalog_repository.py" in contexts
    assert "app/repositories/inventory_repository.py" in contexts
    assert "app/services/pricing_service.py" in contexts


def test_repair_stage_filters_contexts_to_allowed_files(tmp_path: Path):
    repo = tmp_path / "repo"
    for rel_path in [
        "app/services/checkout_service.py",
        "app/serializers/quote_serializer.py",
        "app/schemas/checkout.py",
        "tests/services/test_order_service.py",
    ]:
        file_path = repo / rel_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text("x = 1\n", encoding="utf-8")

    workflow = build_workflow()
    stage = workflow._cluster_staged_repair.STAGES["quote_projection"]
    filtered = workflow._filter_contexts_for_repair_stage(
        repo,
        {"tests/services/test_order_service.py": object()},
        stage,
    )

    assert "tests/services/test_order_service.py" not in filtered
    assert "app/services/checkout_service.py" in filtered
    assert "app/serializers/quote_serializer.py" in filtered
    assert "app/schemas/checkout.py" in filtered


def test_workflow_selects_next_uncompleted_repair_stage_for_cancel_order():
    workflow = build_workflow()
    state = type(
        "State",
        (),
        {
            "task": "Title: Add cancel-order flow tests",
            "task_type": "test_generation",
        },
    )()

    stage = workflow._select_repair_stage(  # type: ignore[arg-type]
        state,
        ["quote_projection", "submit_order_rollback", "order_detail_projection"],
        {"quote_projection"},
    )

    assert stage is not None
    assert stage.stage_id == "submit_order_rollback"
    assert workflow._has_pending_repair_stage(  # type: ignore[arg-type]
        state,
        ["quote_projection", "submit_order_rollback", "order_detail_projection"],
        {"quote_projection", "submit_order_rollback"},
    )


def test_workflow_selects_submit_order_app_first_stage_before_quote_projection():
    workflow = build_workflow()
    state = type(
        "State",
        (),
        {
            "task": "\n".join(
                [
                    "Title: Create submit-order persistence rollback contract tests",
                    "Task type: test_generation",
                    "Relevant files:",
                    "- tests/integration/test_submit_order_rollback_contract.py",
                    "- tests/services/test_submit_order_rollback_service.py",
                ]
            ),
            "task_type": "test_generation",
        },
    )()

    stage = workflow._select_repair_stage(  # type: ignore[arg-type]
        state,
        ["quote_projection", "submit_order_rollback"],
        set(),
    )

    assert stage is not None
    assert stage.stage_id == "submit_order_rollback"
    assert not workflow._has_pending_repair_stage(  # type: ignore[arg-type]
        state,
        ["quote_projection", "submit_order_rollback"],
        {"submit_order_rollback"},
    )


def test_workflow_submit_order_app_first_stage_uses_task_validation_command_and_filters_quote_cluster():
    workflow = build_workflow()
    state = type(
        "State",
        (),
        {
            "task": "\n".join(
                [
                    "Title: Create submit-order persistence rollback contract tests",
                    "Task type: test_generation",
                    "Relevant files:",
                    "- tests/integration/test_submit_order_rollback_contract.py",
                    "- tests/services/test_submit_order_rollback_service.py",
                ]
            ),
            "task_type": "test_generation",
        },
    )()

    stage = workflow._cluster_staged_repair.STAGES["submit_order_rollback"]

    validation_command = workflow._validation_command_for_repair_stage(  # type: ignore[attr-defined]
        state,
        stage,
        "python -m pytest tests/integration/test_submit_order_rollback_contract.py tests/services/test_submit_order_rollback_service.py -q",
    )
    active_clusters = workflow._active_clusters_for_repair_stage(  # type: ignore[attr-defined]
        state,
        stage,
        ["quote_projection", "submit_order_rollback"],
    )

    assert (
        validation_command
        == "python -m pytest tests/integration/test_submit_order_rollback_contract.py tests/services/test_submit_order_rollback_service.py -q"
    )
    assert active_clusters == ["submit_order_rollback"]


def test_workflow_submit_order_app_first_stage_strips_quote_noise_from_failure_context():
    workflow = build_workflow()
    state = type(
        "State",
        (),
        {
            "task": "\n".join(
                [
                    "Title: Create submit-order persistence rollback contract tests",
                    "Task type: test_generation",
                    "Relevant files:",
                    "- tests/integration/test_submit_order_rollback_contract.py",
                    "- tests/services/test_submit_order_rollback_service.py",
                ]
            ),
            "task_type": "test_generation",
        },
    )()

    stage = workflow._cluster_staged_repair.STAGES["submit_order_rollback"]
    sanitized = workflow._sanitize_failure_context_for_repair_stage(  # type: ignore[attr-defined]
        state,
        "\n".join(
            [
                "Failure clusters and repair suggestions:",
                "- quote_projection: Quote response projection",
                "  Files: app/serializers/quote_serializer.py, app/schemas/checkout.py",
                "- submit_order_rollback: Submit-order rollback",
                "Runtime evidence:",
                "- shipping_fee is missing from CheckoutQuoteResponse",
                "Retry goal: make the entire validation command pass.",
            ]
        ),
        stage,
    )

    assert "quote_projection" not in sanitized
    assert "shipping_fee" not in sanitized
    assert "submit_order_rollback" in sanitized
    assert "Retry goal" in sanitized


def test_workflow_cancel_order_submit_stage_strips_quote_and_order_detail_noise():
    workflow = build_workflow()
    state = type(
        "State",
        (),
        {
            "task": "\n".join(
                [
                    "Title: Add cancel-order flow tests that preserve rollback guarantees",
                    "Task type: test_generation",
                    "Description: Create missing tests for cancel-order behavior using existing integration and service entrypoints.",
                ]
            ),
            "task_type": "test_generation",
        },
    )()

    stage = workflow._cluster_staged_repair.STAGES["submit_order_rollback"]
    sanitized = workflow._sanitize_failure_context_for_repair_stage(  # type: ignore[attr-defined]
        state,
        "\n".join(
            [
                "Failure clusters and repair suggestions:",
                "- quote_projection: Quote response projection",
                "  Files: app/serializers/quote_serializer.py, app/schemas/checkout.py",
                "- submit_order_rollback: Submit-order rollback",
                "- order_detail_projection: warehouse_region is missing from OrderResponse",
                "Runtime evidence:",
                "- shipping_fee is missing from CheckoutQuoteResponse",
                "- audit_event_count is still missing",
                "Retry goal: make the entire validation command pass.",
            ]
        ),
        stage,
    )

    assert "quote_projection" not in sanitized
    assert "shipping_fee" not in sanitized
    assert "warehouse_region" not in sanitized
    assert "audit_event_count" not in sanitized
    assert "submit_order_rollback" in sanitized
    assert "Retry goal" in sanitized


def test_workflow_cancel_order_order_detail_stage_strips_quote_and_rollback_noise():
    workflow = build_workflow()
    state = type(
        "State",
        (),
        {
            "task": "\n".join(
                [
                    "Title: Add cancel-order flow tests that preserve rollback guarantees",
                    "Task type: test_generation",
                    "Description: Create missing tests for cancel-order behavior using existing integration and service entrypoints.",
                ]
            ),
            "task_type": "test_generation",
        },
    )()

    stage = workflow._cluster_staged_repair.STAGES["order_detail_projection"]
    sanitized = workflow._sanitize_failure_context_for_repair_stage(  # type: ignore[attr-defined]
        state,
        "\n".join(
            [
                "Failure clusters and repair suggestions:",
                "- quote_projection: Quote response projection",
                "- submit_order_rollback: Submit-order rollback",
                "- order_detail_projection: warehouse_region is missing from OrderResponse",
                "- tests/integration/test_cancel_order_flow.py imports get_inventory and released_quantity assertions",
                "Runtime evidence:",
                "- shipping_fee is missing from CheckoutQuoteResponse",
                "- submit_order still leaves inventory reserved after save_order fails",
                "- audit_event_count is still missing",
                "Retry goal: make the entire validation command pass.",
            ]
        ),
        stage,
    )

    assert "quote_projection" not in sanitized
    assert "shipping_fee" not in sanitized
    assert "submit_order still leaves inventory reserved" not in sanitized
    assert "tests/integration/test_cancel_order_flow.py" not in sanitized
    assert "get_inventory" not in sanitized
    assert "order_detail_projection" in sanitized
    assert "audit_event_count" in sanitized
    assert "Retry goal" in sanitized


def test_failure_context_mentions_quote_binding_for_test_generation():
    state = type(
        "State",
        (),
        {
            "task": "\n".join(
                [
                    "Title: Create tiered quote contract tests",
                    "Description: Create tests for customer_tier quote behavior and shipping_fee.",
                    "Acceptance criteria:",
                    "- Generated tests cover discount, shipping_fee, and final_total together.",
                    "Requires state rollback: False",
                ]
            ),
            "task_type": "test_generation",
            "failure_summary": type("FailureSummary", (), {"summary": "2 failed"})(),
            "command_result": CommandResult(
                command="pytest",
                cwd="/tmp/repo",
                exit_code=1,
                stdout="KeyError: 'shipping_fee'\n",
                stderr="",
                duration_seconds=0.1,
                timed_out=False,
            ),
        },
    )()

    failure_context = build_workflow()._build_failure_context(state)  # type: ignore[arg-type]

    assert "Quote test-generation priority" in failure_context
    assert "build_quote_summary" in failure_context


def test_failure_context_mentions_quote_contract_repair_mode():
    state = type(
        "State",
        (),
        {
            "task": "\n".join(
                [
                    "Title: Create tiered quote contract tests",
                    "Description: Add quote tests for customer_tier pricing and shipping_fee behavior.",
                    "Acceptance criteria:",
                    "- Generated tests assert discount, shipping_fee, and final_total together.",
                ]
            ),
            "task_type": "test_generation",
            "failure_summary": type("FailureSummary", (), {"summary": "1 failed"})(),
            "command_result": CommandResult(
                command="pytest",
                cwd="/tmp/repo",
                exit_code=1,
                stdout=(
                    "KeyError: 'shipping_fee'\n"
                    "TypeError: build_quote_summary() got an unexpected keyword argument 'final_total'\n"
                ),
                stderr="",
                duration_seconds=0.1,
                timed_out=False,
            ),
        },
    )()

    failure_context = build_workflow()._build_failure_context(state)  # type: ignore[arg-type]

    assert "Repair mode: quote_contract_repair." in failure_context
    assert "serialize_quote" in failure_context
    assert "CheckoutQuoteResponse" in failure_context
    assert "pricing_service, checkout_service, quote_serializer, and CheckoutQuoteResponse agree" in failure_context
    assert "tests/conftest.py" in failure_context
    assert "app/data/seed.py" in failure_context
    assert "helper owns final_total" in failure_context
    assert "existing standard/gold quote expectations" in failure_context
    assert "derive final_total from the same quote formula" in failure_context
    assert "final_total = subtotal - discount + shipping_fee" in failure_context
    assert "Treat existing passing standard/gold quote assertions as anchors" in failure_context
    assert "Arithmetic sanity check" in failure_context


def test_failure_context_suppresses_quote_contract_repair_mode_when_memory_suppressed():
    state = type(
        "State",
        (),
        {
            "task": "\n".join(
                [
                    "Title: Create tiered quote contract tests",
                    "Description: Add quote tests for customer_tier pricing and shipping_fee behavior.",
                ]
            ),
            "task_type": "test_generation",
            "failure_summary": type("FailureSummary", (), {"summary": "1 failed"})(),
            "memory_decision": None,
            "patch_result": None,
            "memory_layers_used": [],
            "memory_suppression_events": [
                MemorySuppressionEvent(
                    entry_id="memory_quote_contract_repair",
                    layer="repo_patterns",
                    reason="suppressed for test_generation",
                )
            ],
            "command_result": CommandResult(
                command="pytest",
                cwd="/tmp/repo",
                exit_code=1,
                stdout="KeyError: 'shipping_fee'\n",
                stderr="",
                duration_seconds=0.1,
                timed_out=False,
            ),
        },
    )()

    failure_context = build_workflow()._build_failure_context(state)  # type: ignore[arg-type]

    assert "Suppression mode: quote_contract_repair memory is disabled" in failure_context
    assert "Repair mode: quote_contract_repair." not in failure_context


def test_quote_projection_clean_context_rewrite_triggers_for_feature_add_schema_feedback():
    validation = type(
        "Validation",
        (),
        {
            "findings": [
                PatchReviewFinding(
                    rule_id="task_response_field_missing",
                    severity="error",
                    path="app/schemas/checkout.py",
                    message="discount_amount is missing from schema.",
                ),
                PatchReviewFinding(
                    rule_id="task_response_field_missing",
                    severity="error",
                    path="app/serializers/quote_serializer.py",
                    message="shipping_fee is missing from serializer.",
                ),
            ]
        },
    )()

    should_rewrite = RepoPilotWorkflow._should_try_quote_projection_clean_context_rewrite(
        "\n".join(
            [
                "Title: Expose discount_amount in quote breakdown",
                "Task type: feature_add",
                "Description: Extend POST /checkout/quote so the response includes discount_amount alongside subtotal, shipping_fee, and final_total.",
            ]
        ),
        "feature_add",
        validation,
    )

    feedback = RepoPilotWorkflow._build_quote_projection_clean_context_feedback(
        "Expose discount_amount in quote breakdown",
        validation,
    )

    assert should_rewrite is True
    assert "Quote projection clean-context reviewer" in feedback
    assert "tests/api/test_checkout_api.py" in feedback
    assert "shipping_fee and discount_amount" in feedback
    assert "shipping_fee-only repair" in feedback


def test_quote_projection_clean_context_rewrite_does_not_trigger_for_non_quote_paths():
    validation = type(
        "Validation",
        (),
        {
            "findings": [
                PatchReviewFinding(
                    rule_id="task_response_field_missing",
                    severity="error",
                    path="app/schemas/order.py",
                    message="warehouse_region is missing from schema.",
                )
            ]
        },
    )()

    should_rewrite = RepoPilotWorkflow._should_try_quote_projection_clean_context_rewrite(
        "Expose discount_amount in quote breakdown",
        "feature_add",
        validation,
    )

    assert should_rewrite is False


def test_order_audit_clean_context_rewrite_triggers_for_order_audit_noise():
    validation = type(
        "Validation",
        (),
        {
            "findings": [
                PatchReviewFinding(
                    rule_id="task_response_field_missing",
                    severity="error",
                    path="app/schemas/order.py",
                    message="warehouse_region is missing from schema.",
                )
            ]
        },
    )()

    task = "\n".join(
        [
            "Title: Create order audit projection contract tests",
            "Task type: test_generation",
            "Description: Add API and service tests that verify order detail exposes audit_event_count and audit_event_types from existing audit events without using checkout quote patterns.",
        ]
    )
    should_rewrite = RepoPilotWorkflow._should_try_order_audit_projection_clean_context_rewrite(
        task,
        "test_generation",
        validation,
    )
    feedback = RepoPilotWorkflow._build_order_audit_projection_clean_context_feedback(validation)
    sanitized = RepoPilotWorkflow._sanitize_order_audit_failure_context(
        "\n".join(
            [
                "Failure clusters and repair suggestions:",
                "- cancel_order_flow: Repair cancel_order lifecycle.",
                "- warehouse_region is missing from OrderResponse.",
                "- audit_event_count is still missing.",
                "Retry goal: make the validation command pass.",
            ]
        )
    )

    assert should_rewrite is True
    assert "Order-audit clean-context reviewer" in feedback
    assert "Ignore warehouse_region and fulfillment_eta_days noise" in feedback
    assert "cancel_order" not in sanitized
    assert "warehouse_region" not in sanitized
    assert "audit_event_count" in sanitized


def test_cancel_order_clean_context_rewrite_triggers_for_mixed_cancel_and_order_detail_noise():
    validation = type(
        "Validation",
        (),
        {
            "findings": [
                PatchReviewFinding(
                    rule_id="cancel_failure_test_without_failure_seam",
                    severity="error",
                    path="tests/services/test_order_service.py",
                    message="Generated cancel_order failure-path subcase is invalid.",
                ),
                PatchReviewFinding(
                    rule_id="missing_order_detail_projection_chain",
                    severity="error",
                    path="app/schemas/order.py, app/serializers/order_serializer.py",
                    message="warehouse_region is missing from order detail responses.",
                ),
            ]
        },
    )()

    task = "\n".join(
        [
            "Title: Add cancel-order flow tests that preserve rollback guarantees",
            "Task type: test_generation",
            "Description: Create missing tests for cancel-order behavior using existing integration and service entrypoints.",
        ]
    )
    should_rewrite = RepoPilotWorkflow._should_try_cancel_order_clean_context_rewrite(
        task,
        "test_generation",
        validation,
    )
    feedback = RepoPilotWorkflow._build_cancel_order_clean_context_feedback(validation)

    assert should_rewrite is True
    assert "Cancel-order clean-context reviewer" in feedback
    assert "Delete the invalid cancel_order failure-path subcase entirely" in feedback
    assert "repair the order-detail projection chain" in feedback
    assert "Freeze tests/integration/test_cancel_order_flow.py" in feedback


def test_cancel_order_clean_context_feedback_guides_stable_service_and_integration_shapes():
    validation = type(
        "Validation",
        (),
        {
            "findings": [
                PatchReviewFinding(
                    rule_id="test_undefined_names",
                    severity="error",
                    path="tests/services/test_order_service.py",
                    message="Undefined audit helper.",
                ),
                PatchReviewFinding(
                    rule_id="test_imports_missing_symbol",
                    severity="error",
                    path="tests/integration/test_order_flow.py",
                    message="Undefined integration helper.",
                ),
            ]
        },
    )()

    feedback = RepoPilotWorkflow._build_cancel_order_clean_context_feedback(
        validation,
        validation_command=(
            "python -m pytest tests/integration/test_order_flow.py "
            "tests/services/test_order_service.py -q"
        ),
    )

    assert "test_cancel_order_records_audit_event" in feedback
    assert "assert status from the cancel_order return payload" in feedback
    assert "Do not invent get_order_by_id" in feedback


def test_cancel_order_clean_context_feedback_stays_scoped_to_cancel_order_flow_files():
    validation = type(
        "Validation",
        (),
        {
            "findings": [
                PatchReviewFinding(
                    rule_id="test_undefined_names",
                    severity="error",
                    path="tests/integration/test_cancel_order_flow.py",
                    message="Undefined order detail helper.",
                ),
                PatchReviewFinding(
                    rule_id="test_undefined_names",
                    severity="error",
                    path="tests/services/test_order_service.py",
                    message="Undefined audit helper.",
                ),
            ]
        },
    )()

    feedback = RepoPilotWorkflow._build_cancel_order_clean_context_feedback(
        validation,
        validation_command=(
            "python -m pytest tests/integration/test_cancel_order_flow.py "
            "tests/services/test_order_service.py -q"
        ),
    )

    assert "tests/integration/test_cancel_order_flow.py" in feedback
    assert "tests/integration/test_order_flow.py" not in feedback
    assert "tests/services/test_checkout_service.py is failing on submit_order rollback" not in feedback


def test_workflow_uses_cancel_order_clean_context_rewrite_for_repeated_failure_seam_noise(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()

    workflow = build_workflow()

    validations = [
        PatchValidationResult(
            accepted=False,
            findings=[
                PatchReviewFinding(
                    rule_id="cancel_failure_test_without_failure_seam",
                    severity="error",
                    path="tests/services/test_order_service.py",
                    message="Invalid cancel_order failure seam.",
                )
            ],
            suggested_rewrite_feedback="Patch validation rejected the previous patch.",
        ),
        PatchValidationResult(
            accepted=False,
            findings=[
                PatchReviewFinding(
                    rule_id="cancel_failure_test_without_failure_seam",
                    severity="error",
                    path="tests/services/test_order_service.py",
                    message="Invalid cancel_order failure seam remains.",
                )
            ],
            suggested_rewrite_feedback="Patch validation rejected the previous patch again.",
        ),
        PatchValidationResult(
            accepted=False,
            findings=[
                PatchReviewFinding(
                    rule_id="cancel_failure_test_without_failure_seam",
                    severity="error",
                    path="tests/services/test_order_service.py",
                    message="Invalid cancel_order failure seam still remains.",
                )
            ],
            suggested_rewrite_feedback="Patch validation rejected the previous patch a third time.",
        ),
        PatchValidationResult(accepted=True),
    ]

    class StubPatchValidator:
        def __init__(self):
            self.calls = 0

        def validate(self, *args, **kwargs):
            result = validations[min(self.calls, len(validations) - 1)]
            self.calls += 1
            return result

        @staticmethod
        def render_feedback(result):
            return result.suggested_rewrite_feedback

    class StubPatchGenerator:
        def __init__(self):
            self.calls = 0
            self.failure_contexts: list[str] = []

        def generate(self, task, plan, file_contexts, failure_context=""):
            self.calls += 1
            self.failure_contexts.append(failure_context)
            return PatchPlan(
                files=[
                    PatchFile(
                        path="app/services/order_service.py",
                        reason="rewrite",
                        new_content=f"# rewrite {self.calls}\n",
                    )
                ],
                reason="rewrite",
                summary=f"rewrite {self.calls}",
            )

    workflow._patch_validator = StubPatchValidator()  # type: ignore[assignment]
    workflow._patch_generator = StubPatchGenerator()  # type: ignore[assignment]

    state = TaskState(
        repo_path=repo,
        task="\n".join(
            [
                "Title: Add cancel-order flow tests that preserve rollback guarantees",
                "Task type: test_generation",
                "Description: Create missing tests for cancel-order behavior using existing integration and service entrypoints.",
            ]
        ),
        task_type="test_generation",
        plan=Plan(task_type="test_generation", goal="cancel-order tests", validation_command="pytest"),
    )

    initial_patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/services/test_order_service.py",
                reason="bad mixed-scope test",
                new_content="def test_cancel_order_restores_inventory_count():\n    assert True\n",
            )
        ],
        reason="initial",
        summary="initial",
    )

    rewritten = workflow._validate_and_rewrite_patch(
        repo=repo,
        task=state.task,
        state=state,
        patch_plan=initial_patch,
        file_contexts={},
        failure_context="Failure context",
        active_clusters=[],
        validation_command="pytest",
        allowed_paths=None,
    )

    assert rewritten.summary == "rewrite 3"
    clean_context = workflow._patch_generator.failure_contexts[2]  # type: ignore[attr-defined]
    assert "Cancel-order clean-context reviewer" in clean_context
    assert "Delete the invalid cancel_order failure-path subcase entirely" in clean_context


def test_workflow_uses_order_audit_clean_context_rewrite_for_projection_noise(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()

    workflow = build_workflow()

    validations = [
        PatchValidationResult(
            accepted=False,
            findings=[
                PatchReviewFinding(
                    rule_id="cancel_failure_test_without_failure_seam",
                    severity="error",
                    path="tests/services/test_order_audit_projection_service.py",
                    message="Generated cancel_order rollback subcase is not valid for this task.",
                )
            ],
            suggested_rewrite_feedback="Patch validation rejected the previous patch.",
        ),
        PatchValidationResult(
            accepted=False,
            findings=[
                PatchReviewFinding(
                    rule_id="task_response_field_missing",
                    severity="error",
                    path="app/schemas/order.py",
                    message="Task or validation output requires response field warehouse_region, but it is missing from schema.",
                )
            ],
            suggested_rewrite_feedback="Patch validation rejected the previous patch again.",
        ),
        PatchValidationResult(accepted=True),
    ]

    class StubPatchValidator:
        def __init__(self):
            self.calls = 0

        def validate(self, *args, **kwargs):
            result = validations[min(self.calls, len(validations) - 1)]
            self.calls += 1
            return result

        @staticmethod
        def render_feedback(result):
            return result.suggested_rewrite_feedback

    class StubPatchGenerator:
        def __init__(self):
            self.calls = 0
            self.failure_contexts: list[str] = []

        def generate(self, task, plan, file_contexts, failure_context=""):
            self.calls += 1
            self.failure_contexts.append(failure_context)
            return PatchPlan(
                files=[
                    PatchFile(
                        path="app/services/order_service.py",
                        reason="rewrite",
                        new_content=f"# rewrite {self.calls}\n",
                    )
                ],
                reason="rewrite",
                summary=f"rewrite {self.calls}",
            )

    workflow._patch_validator = StubPatchValidator()  # type: ignore[assignment]
    workflow._patch_generator = StubPatchGenerator()  # type: ignore[assignment]

    state = TaskState(
        repo_path=repo,
        task="\n".join(
            [
                "Title: Create order audit projection contract tests",
                "Task type: test_generation",
                "Description: Add API and service tests that verify order detail exposes audit_event_count and audit_event_types from existing audit events without using checkout quote patterns.",
                "Relevant files:",
                "- tests/api/test_order_audit_projection_api.py",
                "- tests/services/test_order_audit_projection_service.py",
            ]
        ),
        task_type="test_generation",
        plan=Plan(task_type="test_generation", goal="order audit tests", validation_command="pytest"),
    )

    initial_patch = PatchPlan(
        files=[
            PatchFile(
                path="tests/services/test_order_audit_projection_service.py",
                reason="bad mixed-scope test",
                new_content="def test_cancel_order_restores_inventory_count():\n    assert True\n",
            )
        ],
        reason="initial",
        summary="initial",
    )

    rewritten = workflow._validate_and_rewrite_patch(
        repo=repo,
        task=state.task,
        state=state,
        patch_plan=initial_patch,
        file_contexts={},
        failure_context="\n".join(
            [
                "Failure clusters and repair suggestions:",
                "- cancel_order_flow: Repair cancel_order lifecycle.",
                "- warehouse_region is missing from OrderResponse.",
                "- audit_event_count is still missing.",
                "Retry goal: make the validation command pass.",
            ]
        ),
        active_clusters=[],
        validation_command=(
            "python -m pytest tests/api/test_order_audit_projection_api.py "
            "tests/services/test_order_audit_projection_service.py -q"
        ),
        allowed_paths=None,
    )

    assert rewritten.summary == "rewrite 2"
    assert workflow._patch_generator.calls == 2  # type: ignore[attr-defined]
    clean_context = workflow._patch_generator.failure_contexts[1]  # type: ignore[attr-defined]
    assert "Order-audit clean-context reviewer" in clean_context
    assert "cancel_order" not in clean_context
    assert "- warehouse_region is missing from OrderResponse." not in clean_context
    assert "Ignore warehouse_region and fulfillment_eta_days noise" in clean_context
    assert "audit_event_count" in clean_context


def test_retry_context_infers_quote_contract_files(tmp_path: Path):
    repo = tmp_path / "repo"
    for rel_path in [
        "app/main.py",
        "app/api/routers/checkout.py",
        "app/domain/checkout_quote.py",
        "app/services/checkout_service.py",
        "app/services/pricing_service.py",
        "app/serializers/quote_serializer.py",
        "app/schemas/checkout.py",
        "app/data/seed.py",
        "tests/conftest.py",
        "tests/api/test_checkout_api.py",
        "tests/services/test_checkout_service.py",
        "tests/api/test_checkout_tiers_api.py",
        "tests/services/test_checkout_tier_service.py",
    ]:
        file_path = repo / rel_path
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text("x = 1\n", encoding="utf-8")

    config = AppConfig(
        root_dir=tmp_path,
        siliconflow_api_key="test",
        siliconflow_base_url="https://example.com/v1",
        siliconflow_model="mock-model",
        max_file_lines=50,
        max_search_hits=20,
        command_timeout=5,
    )
    workflow = RepoPilotWorkflow(config, FakeLLMClient())
    state = type(
        "State",
        (),
        {
            "selected_files": [],
            "task": "Title: Create tiered quote contract tests",
            "command_result": CommandResult(
                command="pytest",
                cwd=str(repo),
                exit_code=1,
                stdout="TypeError: build_quote_summary() got an unexpected keyword argument 'final_total'\n",
                stderr="KeyError: 'shipping_fee'\n",
                duration_seconds=0.1,
                timed_out=False,
            ),
        },
    )()

    contexts = workflow._refresh_retry_contexts(repo, state)  # type: ignore[arg-type]

    assert "app/api/routers/checkout.py" in contexts
    assert "app/main.py" in contexts
    assert "app/domain/checkout_quote.py" in contexts
    assert "app/services/checkout_service.py" in contexts
    assert "app/services/pricing_service.py" in contexts
    assert "app/serializers/quote_serializer.py" in contexts
    assert "app/schemas/checkout.py" in contexts
    assert "app/data/seed.py" in contexts
    assert "tests/conftest.py" in contexts
    assert "tests/api/test_checkout_api.py" in contexts
    assert "tests/services/test_checkout_service.py" in contexts


def test_failure_context_mentions_order_detail_projection_fix_for_fallback_bug():
    state = type(
        "State",
        (),
        {
            "task": "\n".join(
                [
                    "Title: Fix fulfillment ETA region fallback",
                    "Description: Fix fulfillment ETA calculation for order detail responses.",
                    "Acceptance criteria:",
                    "- Unsupported warehouse regions use the agreed fallback ETA.",
                ]
            ),
            "task_type": "bug_fix",
            "failure_summary": type("FailureSummary", (), {"summary": "1 failed"})(),
            "command_result": CommandResult(
                command="pytest",
                cwd="/tmp/repo",
                exit_code=1,
                stdout="KeyError: 'audit_event_count'\n",
                stderr="",
                duration_seconds=0.1,
                timed_out=False,
            ),
        },
    )()

    failure_context = build_workflow()._build_failure_context(state)  # type: ignore[arg-type]

    assert "Root-cause priority: fulfillment ETA fallback." in failure_context
    assert "If audit_event_count is still missing" in failure_context
    assert "Repair mode: response_projection_order_detail." in failure_context


def test_failure_context_mentions_failure_clusters_for_cancel_order():
    state = type(
        "State",
        (),
        {
            "task": "Title: Add cancel-order flow tests that preserve rollback guarantees",
            "task_type": "test_generation",
            "failure_summary": type("FailureSummary", (), {"summary": "13 failed"})(),
            "memory_decision": None,
            "patch_result": None,
            "memory_layers_used": [],
            "memory_suppression_events": [],
            "command_result": CommandResult(
                command="pytest",
                cwd="/tmp/repo",
                exit_code=1,
                stdout="\n".join(
                    [
                        "KeyError: 'shipping_fee'",
                        "test_submit_order_surfaces_persistence_failure",
                        "KeyError: 'audit_event_count'",
                        "test_cancel_order_preserves_state_on_failure",
                    ]
                ),
                stderr="",
                duration_seconds=0.1,
                timed_out=False,
            ),
        },
    )()

    failure_context = build_workflow()._build_failure_context(state)  # type: ignore[arg-type]

    assert "Failure clusters and repair suggestions" in failure_context
    assert "quote_projection" in failure_context
    assert "submit_order_rollback" in failure_context
    assert "order_detail_projection" in failure_context
    assert "cancel_order_flow" in failure_context
    assert "preserve the existing submit_order rollback imports and test bodies" in failure_context


def test_failure_context_distills_repeated_validation_failures_into_typed_experience():
    state = type(
        "State",
        (),
        {
            "task": "Title: Add cancel-order flow tests that preserve rollback guarantees",
            "task_type": "test_generation",
            "failure_summary": type("FailureSummary", (), {"summary": "3 failed"})(),
            "memory_decision": None,
            "patch_result": None,
            "memory_layers_used": [],
            "memory_suppression_events": [],
            "patch_validation_results": [
                PatchValidationResult(
                    accepted=False,
                    findings=[
                        PatchReviewFinding(
                            rule_id="cancel_failure_test_without_failure_seam",
                            severity="error",
                            path="tests/services/test_order_service.py",
                            message="Test uses no real seam.",
                        ),
                        PatchReviewFinding(
                            rule_id="test_undefined_names",
                            severity="error",
                            path="tests/services/test_order_service.py",
                            message="Test test_cancel uses undefined names: list_events.",
                        ),
                    ],
                ),
                PatchValidationResult(
                    accepted=False,
                    findings=[
                        PatchReviewFinding(
                            rule_id="cancel_order_wrong_failure_seam",
                            severity="error",
                            path="tests/services/test_order_service.py",
                            message="set_fail_next_save is not a cancel seam.",
                        ),
                    ],
                ),
            ],
            "command_result": CommandResult(
                command="pytest",
                cwd="/tmp/repo",
                exit_code=1,
                stdout="test_cancel_order_preserves_state_on_failure",
                stderr="",
                duration_seconds=0.1,
                timed_out=False,
            ),
        },
    )()

    failure_context = build_workflow()._build_failure_context(state)  # type: ignore[arg-type]

    assert "Typed experience digest:" in failure_context
    assert "[cancel_order_no_failure_seam]" in failure_context
    assert "[audit_helper_must_be_explicit]" in failure_context


def test_failure_context_includes_runtime_evidence_for_cancel_order_helper_confusion():
    root = Path(__file__).resolve().parents[1]
    repo = root / "examples" / "demo_shop_repo"
    state = type(
        "State",
        (),
        {
            "repo_path": repo,
            "task": "Title: Add cancel-order flow tests that preserve rollback guarantees",
            "task_type": "test_generation",
            "failure_summary": type("FailureSummary", (), {"summary": "2 failed"})(),
            "memory_decision": None,
            "patch_result": None,
            "memory_layers_used": [],
            "memory_suppression_events": [],
            "patch_validation_results": [],
            "command_result": CommandResult(
                command="pytest",
                cwd=str(repo),
                exit_code=1,
                stdout="Test uses undefined names: list_events\nset_fail_next_save",
                stderr="",
                duration_seconds=0.1,
                timed_out=False,
            ),
        },
    )()

    failure_context = build_workflow()._build_failure_context(state)  # type: ignore[arg-type]

    assert "Runtime evidence:" in failure_context
    assert "audit_service exports:" in failure_context
    assert "audit_repository exports:" in failure_context
    assert "available failure seams:" in failure_context


def test_failure_context_includes_order_audit_runtime_evidence_without_quote_guidance():
    root = Path(__file__).resolve().parents[1]
    repo = root / "examples" / "demo_shop_repo"
    state = type(
        "State",
        (),
        {
            "repo_path": repo,
            "task": "\n".join(
                [
                    "Title: Create order audit projection contract tests",
                    "Task type: test_generation",
                    "Description: Add API and service tests that verify order detail exposes audit_event_count and audit_event_types from existing audit events without using checkout quote patterns.",
                    "Acceptance criteria:",
                    "- Tests avoid quote/checkout fields and pricing assertions.",
                ]
            ),
            "task_type": "test_generation",
            "failure_summary": type("FailureSummary", (), {"summary": "2 failed"})(),
            "memory_decision": None,
            "patch_result": None,
            "memory_layers_used": [],
            "memory_suppression_events": [],
            "patch_validation_results": [
                PatchValidationResult(
                    accepted=False,
                    findings=[
                        PatchReviewFinding(
                            rule_id="local_imports_missing_symbol",
                            severity="error",
                            path="app/services/order_service.py",
                            message=(
                                "Patch imports get_audit_events_for_order from app.services.audit_service, "
                                "but that symbol does not exist."
                            ),
                        ),
                    ],
                )
            ],
            "command_result": CommandResult(
                command="pytest",
                cwd=str(repo),
                exit_code=1,
                stdout="KeyError: 'audit_event_count'\nKeyError: 'audit_event_types'\n",
                stderr="",
                duration_seconds=0.1,
                timed_out=False,
            ),
        },
    )()

    failure_context = build_workflow()._build_failure_context(state)  # type: ignore[arg-type]

    assert "Runtime evidence:" in failure_context
    assert "audit_service exports:" in failure_context
    assert "OrderResponse fields:" in failure_context
    assert "serialize_order keys:" in failure_context
    assert "quote formula exactly" not in failure_context


def test_active_clusters_preflight_cancel_order_uses_observed_stages_only():
    state = type(
        "State",
        (),
        {
            "task": "Title: Add cancel-order flow tests that preserve rollback guarantees",
            "task_type": "test_generation",
            "command_result": CommandResult(
                command="pytest",
                cwd="/tmp/repo",
                exit_code=1,
                stdout="test_cancel_order_records_audit_event failed",
                stderr="",
                duration_seconds=0.1,
                timed_out=False,
            ),
        },
    )()

    clusters = build_workflow()._active_cluster_ids(state)  # type: ignore[arg-type]

    assert clusters == ["cancel_order_flow"]


def test_cancel_order_stage_success_does_not_exhaust_attempt_budget(tmp_path: Path):
    repo = tmp_path / "repo"
    for rel_path in [
        "app/serializers/quote_serializer.py",
        "app/services/checkout_service.py",
        "app/services/order_service.py",
        "tests/integration/test_order_flow.py",
        "tests/services/test_order_service.py",
    ]:
        path = repo / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# original\n", encoding="utf-8")

    class FakePlanner:
        def build_plan(self, *_):
            return Plan(
                task_type="test_generation",
                goal="cancel-order tests",
                validation_command="python -m pytest tests/integration/test_order_flow.py tests/services/test_order_service.py -q",
            )

    class FakeContextBuilder:
        def collect(self, *_):
            return {}, {}, []

    class FakePatchGenerator:
        def __init__(self):
            self.calls = 0

        def generate(self, *_, **__):
            self.calls += 1
            paths = [
                "",
                "app/serializers/quote_serializer.py",
                "app/services/checkout_service.py",
                "app/services/order_service.py",
                "app/services/order_service.py",
                "app/services/order_service.py",
            ]
            path = paths[min(self.calls - 1, len(paths) - 1)]
            if not path:
                return PatchPlan(files=[], reason="initial", summary="initial")
            return PatchPlan(
                files=[
                    PatchFile(
                        path=path,
                        reason="stage patch",
                        new_content=f"# patch {self.calls}\n",
                    )
                ],
                reason="stage patch",
                summary="stage patch",
            )

    class FakeTestRunner:
        def __init__(self):
            self.outputs = [
                "KeyError: 'shipping_fee'\ntest_submit_order_surfaces_persistence_failure\naudit_event_count\ncancel_order",
                "",
                "",
                "audit_event_count",
                "",
                "",
                "",
            ]
            self.codes = [1, 0, 0, 1, 0, 0, 0]
            self.calls = 0

        def run(self, repo_path, plan, explicit_command=None):
            index = self.calls
            self.calls += 1
            return CommandResult(
                command=explicit_command or plan.validation_command,
                cwd=str(repo_path),
                exit_code=self.codes[index],
                stdout=self.outputs[index],
                stderr="",
                duration_seconds=0.1,
                timed_out=False,
            )

    workflow = build_workflow()
    workflow._planner = FakePlanner()  # type: ignore[assignment]
    workflow._context_builder = FakeContextBuilder()  # type: ignore[assignment]
    workflow._patch_generator = FakePatchGenerator()  # type: ignore[assignment]
    workflow._test_runner = FakeTestRunner()  # type: ignore[assignment]
    workflow._validate_and_rewrite_patch = lambda **kwargs: kwargs["patch_plan"]  # type: ignore[method-assign]

    state = workflow.run(
        str(repo),
        "\n".join(
            [
                "Title: Add cancel-order flow tests",
                "Task type: test_generation",
                "Description: Create missing cancel-order tests.",
            ]
        ),
    )

    assert state.command_result is not None
    assert state.command_result.exit_code == 0
    assert len(state.validation_history) == 6
