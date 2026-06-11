from __future__ import annotations

from app.critic import Critic
from app.prompts.critic_prompt import build_user_prompt
from app.state import Plan, ScoutBrief


class FakeLLMClient:
    def chat_json(self, system_prompt: str, user_prompt: str, **_: object) -> dict:
        assert "Draft plan:" in user_prompt
        assert "Scout brief:" in user_prompt
        return {
            "goal": "Guard the quote projection contract",
            "search_queries": ["serialize_quote shipping_fee", "serialize_quote shipping_fee"],
            "candidate_paths": ["app/serializers/quote_serializer.py", "app/serializers/quote_serializer.py"],
            "focus_hints": ["Update serializer and schema together.", "Update serializer and schema together."],
            "required_response_fields": ["shipping_fee", "final_total", "shipping_fee"],
            "forbidden_shortcuts": ["Do not patch tests only.", "Do not patch tests only."],
            "validation_focus": ["Keep API and service quote assertions aligned."],
        }


def test_critic_dedupes_fields():
    critic = Critic(FakeLLMClient())

    brief = critic.review(
        "\n".join(
            [
                "Title: Add checkout tier quote tests",
                "Task type: test_generation",
                "Description: Validate quote subtotal, shipping_fee, and final_total for tiered checkout.",
            ]
        ),
        "/tmp/repo",
        ["app/serializers/quote_serializer.py", "app/schemas/checkout.py"],
        Plan(task_type="test_generation", goal="Create quote tests"),
        scout_brief=ScoutBrief(goal="Scout quote tests"),
    )

    assert brief.search_queries == ["serialize_quote shipping_fee"]
    assert brief.candidate_paths == ["app/serializers/quote_serializer.py"]
    assert brief.focus_hints == ["Update serializer and schema together."]
    assert brief.required_response_fields == ["shipping_fee", "final_total"]
    assert brief.forbidden_shortcuts == ["Do not patch tests only."]


def test_critic_prompt_includes_plan_and_scout_sections():
    prompt = build_user_prompt(
        "Title: Create quote tests\nTask type: test_generation",
        "/tmp/repo",
        ["app/services/checkout_service.py"],
        Plan(
            task_type="test_generation",
            goal="Create quote tests",
            search_queries=["checkout quote"],
            candidate_paths=["tests/api/test_checkout_tiers_api.py"],
            validation_command="pytest",
        ),
        scout_brief=ScoutBrief(
            goal="Scout quote tests",
            search_queries=["pricing_service shipping_fee"],
            candidate_paths=["app/services/pricing_service.py"],
        ),
    )

    assert "Draft plan:" in prompt
    assert "Scout brief:" in prompt
    assert "tests/api/test_checkout_tiers_api.py" in prompt
