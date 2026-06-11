from app.task_parser import (
    has_order_detail_region_eta_surface,
    has_quote_default_bulk_surface,
    has_quote_surface,
    has_submit_order_rollback_surface,
)


SYSTEM_PROMPT = """You are RepoPilot's patch generator.
Return JSON only.
You receive repository context and must propose minimal file updates.
Rules:
- If repository context includes RepoPilot's generated repair contract pseudo-file, treat it as the highest-priority deterministic constraint for first-patch priorities, required target test files, approved helpers, valid failure seams, invalid failure seams, and forbidden test shapes.
- Preserve existing public names, imports, and file structure unless the task explicitly requires changing them.
- Do not invent new module names, exception classes, helper functions, or imports when existing ones already satisfy the task.
- When editing an existing file, keep unrelated definitions intact.
- Do not invent new seed values, item names, ids, prices, categories, or expected lists unless the task explicitly requires adding new fixtures or examples.
- For test_generation tasks, use the repository context only to choose realistic fixtures, names, ids, and API shapes. Do not treat a known bug or failing current output as the expected behavior when the task or acceptance criteria describe a different target behavior.
- For feature_add tasks, prefer changing application code over changing existing tests. Only edit tests when the task explicitly requires adding or updating tests, and preserve existing test intent and fixture values.
- For feature_add tasks, if the requested behavior is not yet exercised by the validation command, add the smallest realistic test coverage under the existing relevant test files so the requested behavior is actually validated.
- For bug_fix tasks, prefer changing application code over changing existing tests. Only edit tests when the task explicitly requires updating coverage or fixing a clearly broken assertion that conflicts with repository context.
- For feature_add tasks, if validation still fails in the same endpoint, service, schema, or formatter area, absorb those related regressions in the patch so the full validation command passes.
- For bug_fix tasks, if validation still fails in the same repository, service, router, schema, or formatter area, absorb those related regressions in the patch so the full validation command passes.
- If an adjacent regression appears during retry, do not abandon the requested feature or root bug fix. Keep the task goal and acceptance criteria satisfied while clearing the remaining validation failures.
- For transactional bug_fix or test_generation tasks, preserve state consistency across repositories. If persistence or update fails after inventory/state mutation, restore the mutated state and avoid partial side effects.
- For test_generation tasks, write tests for the target behavior described in the task. If validation fails because those tests expose an implementation bug, keep the tests aligned with the task and fix the application code on retry instead of weakening the assertions.
- For test_generation tasks with missing target files, create the requested tests under the listed paths before making unrelated test edits.
- For test_generation tasks, reuse existing tests/conftest.py fixtures, shared client helpers, and app entrypoints when they already exist. Do not create bypass tests with ad-hoc TestClient(router) or alternate app wiring if the repository already has a standard client/app fixture.
- For test_generation tasks, derive expected response shapes and scalar types from nearby existing tests and serializers before adding assertions. Do not turn existing string-formatted money fields into numeric expectations unless the task explicitly changes that public contract.
- If a new file is needed, place it under an existing package directory and keep imports compatible with the current repository.
Use this schema:
	{
	  "reason": "...",
	  "summary": "...",
	  "files": [
	    {
	      "path": "relative/path.py",
	      "reason": "...",
	      "new_content": "full new file content"
	    }
	  ]
	}
	Prefer this safer per-line form by default, especially for any non-trivial file:
	{
	  "path": "relative/path.py",
	  "reason": "...",
	  "new_content_lines": ["line 1", "line 2"],
	  "trailing_newline": true
	}
	Hard rules for JSON safety:
	- Prefer new_content_lines for every edited file unless the file is extremely short and has no escape-heavy content.
	- Use new_content_lines for regexes, JSON, strings with backslashes, code with many quotes, or any file longer than a few lines.
	- Do not wrap the JSON in markdown fences.
	- Return exactly one JSON object and nothing else.
	If no change is needed, return an empty files list.
	"""


def build_user_prompt(
    task: str,
    task_type: str,
    context: str,
    failure_context: str = "",
    extra_guidance: list[str] | None = None,
) -> str:
    task_lower = task.lower()
    quote_task_surface = has_quote_surface(task)
    failure_lower = failure_context.lower()
    quote_failure_evidence = any(
        signal in failure_lower
        for signal in (
            "shipping_fee",
            "final_total",
            "checkoutquoteresponse",
            "quote_serializer",
            "serialize_quote",
            "build_quote_summary",
            "unexpected keyword argument 'final_total'",
            "keyerror",
        )
    )
    quote_overreach_risk = "contract overreach" in task_lower or "wrong root cause" in task_lower
    task_guidance: list[str] = []
    if task_type == "bug_fix":
        task_guidance.append(
            "For bug_fix tasks, prioritize files that implement the named root cause from the task title and acceptance criteria before fixing adjacent validation noise."
        )
        if quote_overreach_risk and (quote_task_surface or "pricing" in task_lower):
            task_guidance.append(
                "This quote bug_fix warns against contract overreach. Fix the pricing/tier policy root cause first, but do not ignore existing quote response fields that validation already requires."
            )
            if quote_failure_evidence:
                task_guidance.append(
                    "If validation still fails on missing shipping_fee or other established quote response fields, make the smallest projection-preserving fix through checkout_service, serialize_quote, or CheckoutQuoteResponse. Do not redesign the quote contract or remove established assertions."
                )
                task_guidance.append(
                    "If you add a field in serialize_quote, also add the same field to app/schemas/checkout.py CheckoutQuoteResponse; FastAPI response models can drop fields that are not declared in the schema."
                )
        if "rollback" in task_lower or "persistence fails" in task_lower or "requires state rollback: true" in task_lower:
            task_guidance.append(
                "This task is explicitly about rollback. Update the checkout/order/inventory persistence flow first. "
                "Do not spend the full patch on quote serialization unless the rollback path is already correct."
            )
        if "fallback" in task_lower or "fulfillment" in task_lower or "eta" in task_lower:
            task_guidance.append(
                "This task is explicitly about fulfillment ETA fallback. Update the fallback policy and any order serialization that exposes the ETA value before touching other order-detail assertions."
            )
    if (
        quote_task_surface
        and quote_failure_evidence
        and not quote_overreach_risk
    ):
        task_guidance.append(
            "Quote-field tasks must keep schema, serializer, and service output consistent. If shipping_fee is missing from API/service responses, update the quote schema and serializer together with any service logic that feeds them."
        )
        task_guidance.append(
            "For missing quote response fields, do not submit a domain-helper-only patch. Update checkout_service output, serialize_quote, and CheckoutQuoteResponse schema together before changing app/domain/checkout_quote.py."
        )
        task_guidance.append(
            "When serialize_quote returns a new quote field, CheckoutQuoteResponse in app/schemas/checkout.py must declare that field too; otherwise API responses may still omit it."
        )
        task_guidance.append(
            "If quote construction uses app/domain/checkout_quote.py helpers, keep the helper signature and the checkout_service call site consistent in the same patch."
        )
        task_guidance.append(
            "Use minimal quote projection repair: keep checkout_service output, serialize_quote, and CheckoutQuoteResponse aligned for the requested fields. Do not change pricing constants or domain helper signatures unless validation explicitly names those layers."
        )
        task_guidance.append(
            "Before deciding tier-specific expected values, read the existing checkout API/service tests plus app/data/seed.py or catalog fixtures. Do not invent quote totals or discounts that drift from the repository's seeded product prices and current quote contract."
        )
        task_guidance.append(
            "Infer new tier values from seeded product prices and existing standard/gold quote expectations first. Do not simply mirror the current pricing_service percentage if it conflicts with the established quote contract in existing tests."
        )
        task_guidance.append(
            "Treat existing passing standard/gold quote assertions as anchors for shipping_fee presence and final_total semantics. Extend from them; do not rewrite them into a new inconsistent contract."
        )
    if task_type == "feature_add" and quote_task_surface and not quote_overreach_risk:
        task_guidance.append(
            "For quote feature_add tasks, update the existing checkout API/service tests when the requested field is not yet covered. Keep the new assertions in the same patch as the app repair so the feature is actually validated."
        )
        task_guidance.append(
            "Do not return a shipping_fee-only repair for a new quote-field task. Preserve existing shipping_fee/final_total behavior and add the requested field through checkout_service, serialize_quote, and CheckoutQuoteResponse together."
        )
        if "discount_amount" in task_lower or "discount breakdown" in task_lower:
            task_guidance.append(
                "For the discount_amount quote feature, extend both tests/api/test_checkout_api.py and tests/services/test_checkout_service.py in the same patch to assert discount_amount while preserving the existing shipping_fee assertions."
            )
            task_guidance.append(
                "For this task, shipping_fee is an established dependency, not the end goal. Make shipping_fee continue to pass, but do not stop until discount_amount is projected through API and service responses too."
            )
    if (
        ("pricing" in task_lower or "gold" in task_lower or "silver" in task_lower or "platinum" in task_lower)
        and quote_failure_evidence
        and not quote_overreach_risk
    ):
        task_guidance.append(
            "Tiered pricing tasks require pricing logic and quote serialization to stay aligned. Do not update tests or pricing constants alone while leaving serializer fields missing."
        )
    if task_type == "test_generation" and quote_task_surface and quote_failure_evidence:
        task_guidance.append(
            "For quote test-generation tasks, create or update the target tests, then repair application code so discount, shipping_fee, and final_total all pass together."
        )
        task_guidance.append(
            "If validation shows quote KeyError, missing response fields, or CheckoutQuoteResponse/schema mismatch after adding tests, the next patch must update application code, not only tests. Touch the service, serializer, schema, or quote helper needed to expose the missing contract."
        )
        task_guidance.append(
            "For missing quote response fields in API tests, check the projection path first: CheckoutQuoteResponse schema and serialize_quote. Do not patch only checkout_service when the API payload is missing a field that the serializer/schema can drop."
        )
        task_guidance.append(
            "If FastAPI/Pydantic reports string_type for quote money fields, preserve the public response contract by formatting subtotal, discount, shipping_fee, and final_total as strings. Do not change existing tests or schemas to accept floats."
        )
        task_guidance.append(
            "Do not treat current quote omissions or buggy totals as the spec. Use existing pricing rules and repository fixtures to infer the target contract, then make tests and implementation meet that target."
        )
        task_guidance.append(
            "If build_quote_summary already computes final_total, preserve that ownership unless you intentionally change the helper signature and all call sites together."
        )
        task_guidance.append(
            "When writing new tier assertions, compute final_total from seeded subtotal, the asserted discount, and shipping_fee. Do not invent a standalone final_total that is inconsistent with those three fields."
        )
        task_guidance.append(
            "Use the existing quote formula exactly: final_total = subtotal - discount + shipping_fee."
        )
    if task_type == "test_generation" and quote_task_surface and "tier" in task_lower and "checkout" in task_lower:
        task_guidance.append(
            "For checkout tier quote test-generation, create both target test files in the same JSON files list when they are named by the validation command: tests/api/test_checkout_tiers_api.py and tests/services/test_checkout_tier_service.py. Do not alternate between them or drop one while fixing the other."
        )
        task_guidance.append(
            "For checkout tier quote assertions, derive shipping_fee from app/services/pricing_service.py calculate_shipping_fee(quantity): quantity 1 or 2 uses 8.00, while quantities greater than 2 use 12.00 in the current repository. Do not assert 12.00 for quantity 1 or 2."
        )
        task_guidance.append(
            "For checkout tier quote discount assertions, use calculate_discount with the seeded product subtotal. For example, silver discount is 5% of subtotal rounded by the existing pricing_service; do not invent a nicer rounded value such as 15.00 when the current seeded subtotal and pricing rule calculate 14.99."
        )
        task_guidance.append(
            "If the generated tier tests expose missing shipping_fee in API or service responses, keep the tests and repair the quote projection path in app code: checkout_service, quote_serializer, and CheckoutQuoteResponse must agree on subtotal, discount, shipping_fee, and final_total."
        )
    if task_type == "test_generation" and (
        "audit_event_count" in task_lower or "audit_event_types" in task_lower
    ):
        task_guidance.append(
            "For order-audit projection test-generation tasks, if the task names both API and service target test files, create or update both of them in the same JSON files list. Do not alternate between them or return an app-only patch first."
        )
        task_guidance.append(
            "Do not invent audit helpers such as get_audit_events_for_order. Use app.services.audit_service.get_events or app.repositories.audit_repository.list_events when existing audit data is needed."
        )
        task_guidance.append(
            "Keep quote/checkout assertions out of order-audit tests. Use the existing order client and get_order_detail entrypoints, then repair the order-detail projection path in app code if those tests expose missing fields."
        )
    if task_type == "test_generation":
        task_guidance.append(
            "When API tests already use tests/conftest.py fixtures or app-level TestClient wiring, keep that testing entrypoint. Do not instantiate TestClient(router) or bypass the repository's shared app fixture."
        )
        task_guidance.append(
            "Before adding assertions, copy the existing response type conventions from adjacent tests. For money-like quote fields, keep the repository's existing string formatting unless the task explicitly asks for numeric values."
        )
        if has_quote_default_bulk_surface(task):
            task_guidance.append(
                "For quote default/bulk shipping test-generation, create or update both target files together in the same patch: tests/api/test_quote_default_bulk_shipping_api.py and tests/services/test_quote_default_bulk_shipping_service.py."
            )
            task_guidance.append(
                "Read tests/api/test_checkout_api.py, tests/services/test_checkout_service.py, app/services/pricing_service.py, and app/data/seed.py before writing the new assertions."
            )
            task_guidance.append(
                "Keep the two cases distinct: default mouse quantity 1 uses the default/standard tier with no customer_tier override, shipping_fee 8.00, and final_total 53.00."
            )
            task_guidance.append(
                "For notebook silver quantity 3, include customer_tier='silver' in both the API request payload and CheckoutQuoteRequest service payload before deriving discount or final_total."
            )
            task_guidance.append(
                "Use the seeded notebook subtotal 36.00 plus the existing silver discount rule 1.80 and bulk shipping_fee 12.00 to derive final_total 46.20. Do not mix a default request payload with silver-discount expectations."
            )
            task_guidance.append(
                "If shipping_fee or final_total is missing after adding these tests, repair the quote projection path in app code: checkout_service, quote_serializer, and CheckoutQuoteResponse must agree before you touch pricing constants."
            )
        if has_submit_order_rollback_surface(task):
            task_guidance.append(
                "For submit_order rollback test-generation, first read tests/integration/test_order_flow.py and mirror the shapes of test_submit_order_surfaces_persistence_failure and test_submit_order_does_not_append_order_on_persistence_failure before inventing a new rollback sequence."
            )
            task_guidance.append(
                "Create or update both submit_order rollback target files together in the same patch: tests/integration/test_submit_order_rollback_contract.py and tests/services/test_submit_order_rollback_service.py."
            )
            task_guidance.append(
                "Use the existing rollback recipe directly: capture pre-call inventory or order-list state, call set_fail_next_save(True), call submit_order(payload), expect ValueError, then assert the post-call state equals the pre-call state."
            )
            task_guidance.append(
                "Do not manually call reserve_inventory before submit_order, and do not call save_order directly to simulate rollback."
            )
            task_guidance.append(
                "For this task family's first patch, keep app/serializers/quote_serializer.py, app/schemas/checkout.py, and app/domain/checkout_quote.py frozen unless validation explicitly shows a real quote failure outside the rollback-only scope."
            )
        if has_order_detail_region_eta_surface(task):
            task_guidance.append(
                "For order-detail region/ETA contract test-generation, create or update both target files together in the same patch: tests/api/test_order_detail_region_eta_api.py and tests/services/test_order_detail_region_eta_service.py."
            )
            task_guidance.append(
                "Before editing app/serializers/order_serializer.py or app/schemas/order.py, read tests/api/test_orders_api.py and tests/services/test_order_service.py. Preserve their existing audit_event_count and audit_event_types expectations while adding warehouse_region and fulfillment_eta_days."
            )
            task_guidance.append(
                "Use the existing order detail entrypoints directly: client.get('/orders/{order_id}') and get_order_detail(order_id). Do not invent helper imports such as get_fulfillment_eta_days or alternate order-detail wrappers."
            )
            task_guidance.append(
                "If warehouse_region is missing, update serialize_order and OrderResponse together. If fulfillment_eta_days is still 5 for the north-region fallback, update app/policies/fulfillment_policy.py in the same patch."
            )
            task_guidance.append(
                "Read app/data/seed.py before adding assertions and reuse the seeded north-region order 1002 instead of inventing new order ids or fixtures."
            )
            task_guidance.append(
                "When touching order-detail serializer/schema for this task, preserve existing audit_event_count and audit_event_types fields; do not regress the broader order-detail contract while focusing on region/ETA."
            )
        if "cancel" in task_lower and "order" in task_lower:
            task_guidance.append(
                "For cancel-order test_generation tasks, add only the minimal requested cancel-order tests, then fix application code exposed by the validation command. Do not keep adding duplicate cancel tests when existing assertions already expose the bug."
            )
            task_guidance.append(
                "Before adding new cancel-order tests, inspect the existing validation-command tests. If tests/services/test_order_service.py or tests/integration/test_order_flow.py already expose app regressions, repair those app paths instead of adding more cancel tests."
            )
            task_guidance.append(
                "If tests/services/test_checkout_service.py is already in the validation path or repository context, read it with app/services/checkout_service.py before adding more cancel tests. When it already exposes submit_order rollback drift, fix that application path instead of generating another cancel-only test variant first."
            )
            task_guidance.append(
                "Do not import nonexistent audit helpers. Use app.services.audit_service.get_events or app.repositories.audit_repository.list_events if an audit-event assertion needs existing event data."
            )
            task_guidance.append(
                "Never call bare list_events in generated tests. Import get_events from app.services.audit_service or list_events from app.repositories.audit_repository explicitly in the same file."
            )
            task_guidance.append(
                "Prefer pre-call vs post-call audit event assertions over reset_audit_events scaffolding. For this cancel_order task family, do not add audit reset setup; neighboring repository tests do not use that pattern, and never call bare reset_audit_events."
            )
            task_guidance.append(
                "If validation includes checkout quote failures, fix the quote projection path in app code: serialize_quote and CheckoutQuoteResponse must expose shipping_fee while preserving existing string money formatting."
            )
            task_guidance.append(
                "If validation includes order detail projection failures, update get_order_detail, serialize_order, and OrderResponse together for audit_event_count, audit_event_types, warehouse_region, and fulfillment_eta_days."
            )
            task_guidance.append(
                "When cancel-order validation drifts into order-detail projection repair, freeze tests/integration/test_cancel_order_flow.py and tests/services/test_order_service.py for that repair. Fix the app projection path instead of rewriting the cancel-order target tests."
            )
            task_guidance.append(
                "When editing tests/integration/test_order_flow.py for cancel-order coverage, preserve the existing submit_order rollback imports and test bodies. Append focused cancel_order coverage instead of rewriting submit_order tests or dropping imports such as set_fail_next_save."
            )
            task_guidance.append(
                "If validation includes submit_order persistence failure, rollback reserved inventory when save_order or later persistence work fails. Do not weaken rollback assertions."
            )
            task_guidance.append(
                "For cancel_order, release reserved inventory, update order status to canceled, record an order_canceled audit event, and preserve state consistency if a later repository/audit step fails."
            )
            task_guidance.append(
                "Do not write rollback tests that call cancel_order successfully and then raise a synthetic exception after it returns. A successful cancel_order should keep the cancellation; rollback tests must use real repository/service failure hooks or be omitted."
            )
            task_guidance.append(
                "Do not invent repository failure hooks such as set_fail_next_release. If the repository does not already expose a failure hook for cancel_order internals, omit that rollback subcase and focus on success semantics plus existing submit_order rollback hooks."
            )
            task_guidance.append(
                "If repository context does not show a real cancel_order failure seam on update_order or release_inventory, do not add a cancel_order rollback/failure/preserve-state subcase in the first patch. Keep the first patch on cancel success semantics plus real app regressions already exposed by validation."
            )
            if (
                "tests/integration/test_order_flow.py" in task_lower
                and "tests/services/test_checkout_service.py" in task_lower
            ):
                task_guidance.append(
                    "When the validation path includes both tests/integration/test_order_flow.py and tests/services/test_checkout_service.py, treat that as an integration/app-first cancel_order task. Read those tests with app/services/checkout_service.py, app/repositories/inventory_repository.py, and app/repositories/order_repository.py before extending tests/services/test_order_service.py."
                )
                task_guidance.append(
                    "In that mixed-scope cancel_order case, keep tests/services/test_order_service.py frozen in the first patch unless its existing assertions already expose the only remaining bug. Do not start by adding a new preserve-state, restore-inventory, or extra audit variant there."
                )
    if "order detail" in task_lower or "audit_event_count" in task_lower or "fulfillment" in task_lower:
        task_guidance.append(
            "Order-detail response tasks must keep service, serializer, and schema aligned. If one response field is missing, update all layers needed to expose the field instead of patching only the service."
        )
        task_guidance.append(
            "If audit_event_count is missing, derive it from the existing audit service/repository data and expose it through get_order_detail, order serialization, and the OrderResponse schema in the same patch."
        )
        task_guidance.append(
            "Apply repair mode response_projection_order_detail: source the missing field, aggregate it in the service, project it in the serializer, expose it in the response schema/router, and avoid editing tests unless the task explicitly asks for it."
        )

    task_guidance_section = ""
    if task_guidance:
        task_guidance_section = "\nTask-specific guidance:\n" + "\n".join(f"- {item}" for item in task_guidance)

    critic_guidance_section = ""
    if extra_guidance:
        critic_guidance_section = "\nCritic guidance:\n" + "\n".join(f"- {item}" for item in extra_guidance)

    failure_section = ""
    if failure_context.strip():
        failure_section = f"""

Validation failure feedback:
{failure_context}
"""
    return f"""Task: {task}
Task type: {task_type}
You must work only from the repository context below.
Preserve existing symbols and conventions.
If the repository context includes __repopilot_repair_contract__.md, follow that repair contract before free-form patch planning.
For feature_add, ensure the requested capability works and the related validation command passes.
For feature_add, if the validation command exposes adjacent regressions in the same subsystem, fix them as part of delivering the feature.
For feature_add, if the current tests do not yet check the requested behavior, extend the existing relevant test files with minimal coverage instead of leaving the feature unverified.
For bug_fix, fix the requested root cause and any adjacent regression in the same validation scope instead of stopping after one failing assertion disappears.
For bug_fix and feature_add, keep the task acceptance criteria satisfied across retries even if the latest failure output only shows an adjacent regression.
For transactional tasks, keep repository state consistent when exceptions occur. Roll back inventory or other stateful changes when persistence fails later in the flow.
For test_generation, prefer keeping strong tests that reflect the task's target behavior instead of the current buggy implementation.
For test_generation, if the task names missing test files, create or extend those files first and then fix application code exposed by the new assertions.
{task_guidance_section}
{critic_guidance_section}

Repository context:
{context}
{failure_section}

Return JSON only."""
