from __future__ import annotations


def _extract_bullet_section(task: str, header: str) -> list[str]:
    lines = task.splitlines()
    items: list[str] = []
    capture = False

    for raw_line in lines:
        line = raw_line.strip()
        if line == header:
            capture = True
            continue
        if capture and line.startswith("- "):
            item = line[2:].strip()
            if item and item not in items:
                items.append(item)
            continue
        if capture and line:
            break

    return items


def _task_semantic_text(task: str) -> str:
    skipped_headers = {
        "Relevant files:",
        "Validation command test files:",
        "Regression-related files:",
        "Likely missed on first pass:",
    }
    lines = task.splitlines()
    kept: list[str] = []
    active_skipped_header: str | None = None

    for raw_line in lines:
        line = raw_line.strip()
        if line in skipped_headers:
            active_skipped_header = line
            continue
        if active_skipped_header is not None:
            if line.startswith("- "):
                continue
            if line:
                active_skipped_header = None
            else:
                continue
        if line:
            kept.append(line.lower())
    return "\n".join(kept)


ORDER_DETAIL_SURFACE_TOKENS = (
    "order detail",
    "order-detail",
    "audit_event_count",
    "audit_event_types",
    "warehouse_region",
    "fulfillment_eta",
)
QUOTE_SURFACE_TOKENS = (
    "quote",
    "checkout",
    "shipping_fee",
    "customer_tier",
    "customer tier",
    "final_total",
)
NEGATIVE_QUOTE_CONTEXT_PHRASES = (
    "avoid quote",
    "avoid quote/checkout",
    "avoid checkout quote",
    "without quote",
    "without using quote",
    "without using checkout quote",
    "without using checkout quote patterns",
    "without leaking quote",
    "without quote transfer",
    "quote negative transfer",
    "quote pattern bleed-through",
    "keep quote-specific fields out",
    "avoid quote-specific",
    "avoid quote/checkout fields",
)
SUBMIT_ORDER_ROLLBACK_TARGET_TEST_FILES = (
    "tests/integration/test_submit_order_rollback_contract.py",
    "tests/services/test_submit_order_rollback_service.py",
)
ORDER_DETAIL_REGION_ETA_TARGET_TEST_FILES = (
    "tests/api/test_order_detail_region_eta_api.py",
    "tests/services/test_order_detail_region_eta_service.py",
)
ORDER_AUDIT_PROJECTION_TARGET_TEST_FILES = (
    "tests/api/test_order_audit_projection_api.py",
    "tests/services/test_order_audit_projection_service.py",
)
QUOTE_DEFAULT_BULK_TARGET_TEST_FILES = (
    "tests/api/test_quote_default_bulk_shipping_api.py",
    "tests/services/test_quote_default_bulk_shipping_service.py",
)
SUBMIT_ORDER_ROLLBACK_SIGNAL_TOKENS = (
    "rollback",
    "persistence",
    "set_fail_next_save",
)


def extract_relevant_files(task: str) -> list[str]:
    relevant_files = _extract_bullet_section(task, "Relevant files:")
    for item in _extract_bullet_section(task, "Validation command test files:"):
        if item not in relevant_files:
            relevant_files.append(item)
    for header in ("Regression-related files:", "Likely missed on first pass:"):
        for item in _extract_bullet_section(task, header):
            if item not in relevant_files:
                relevant_files.append(item)
    return relevant_files


def extract_acceptance_criteria(task: str) -> list[str]:
    return _extract_bullet_section(task, "Acceptance criteria:")


def extract_task_items(task: str, header: str) -> list[str]:
    return _extract_bullet_section(task, header)


def extract_task_flag(task: str, label: str) -> str:
    prefix = f"{label}:"
    for raw_line in task.splitlines():
        line = raw_line.strip()
        if line.startswith(prefix):
            return line[len(prefix) :].strip()
    return ""


def has_order_detail_surface(task: str) -> bool:
    task_lower = task.lower()
    return any(token in task_lower for token in ORDER_DETAIL_SURFACE_TOKENS)


def has_quote_surface(task: str) -> bool:
    semantic_text = _task_semantic_text(task)
    if not any(token in semantic_text for token in QUOTE_SURFACE_TOKENS):
        return False
    if has_order_detail_surface(semantic_text) and any(
        phrase in semantic_text for phrase in NEGATIVE_QUOTE_CONTEXT_PHRASES
    ):
        return False
    return True


def has_order_detail_region_eta_surface(task: str) -> bool:
    task_lower = task.lower()
    relevant_files = extract_relevant_files(task)
    if all(path in relevant_files for path in ORDER_DETAIL_REGION_ETA_TARGET_TEST_FILES):
        return True
    if "test_generation" not in task_lower:
        return False
    return has_order_detail_surface(task) and any(
        token in task_lower
        for token in (
            "warehouse_region",
            "fulfillment_eta_days",
            "region and eta",
            "region eta",
            "north region",
            "nonexistent fulfillment helper",
        )
    )


def has_order_audit_projection_surface(task: str) -> bool:
    task_lower = task.lower()
    relevant_files = extract_relevant_files(task)
    if all(path in relevant_files for path in ORDER_AUDIT_PROJECTION_TARGET_TEST_FILES):
        return True
    if not has_order_detail_surface(task):
        return False
    return any(
        token in task_lower
        for token in (
            "audit_event_count",
            "audit_event_types",
            "order audit",
            "audit projection",
            "projection contract",
        )
    )


def has_order_audit_projection_only_surface(task: str) -> bool:
    if not has_order_audit_projection_surface(task):
        return False
    task_lower = task.lower()
    return not any(
        token in task_lower
        for token in (
            "warehouse_region",
            "fulfillment_eta",
            "fulfillment eta",
            "region and eta",
            "region eta",
            "north region",
            "fallback eta",
        )
    )


def has_quote_default_bulk_surface(task: str) -> bool:
    task_lower = task.lower()
    relevant_files = extract_relevant_files(task)
    if all(path in relevant_files for path in QUOTE_DEFAULT_BULK_TARGET_TEST_FILES):
        return True
    if "test_generation" not in task_lower:
        return False
    return (
        "default mouse" in task_lower
        and "notebook silver" in task_lower
        and "quantity 3" in task_lower
        and "shipping_fee" in task_lower
    )


def has_submit_order_rollback_surface(task: str) -> bool:
    task_lower = task.lower()
    relevant_files = extract_relevant_files(task)
    if all(path in relevant_files for path in SUBMIT_ORDER_ROLLBACK_TARGET_TEST_FILES):
        return True
    has_submit_order_surface = "submit_order" in task_lower or "submit-order" in task_lower
    return has_submit_order_surface and any(token in task_lower for token in SUBMIT_ORDER_ROLLBACK_SIGNAL_TOKENS)
