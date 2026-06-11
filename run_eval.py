from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import AppConfig, ConfigError, load_config
from app.llm.client import LLMClient
from app.workflow import RepoPilotWorkflow


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run RepoPilot evaluation tasks.")
    parser.add_argument(
        "--dataset",
        default="benchmarks/demo_tasks.json",
        help="Path to the evaluation dataset JSON file.",
    )
    parser.add_argument(
        "--output",
        default="outputs/eval_results.jsonl",
        help="Path to the JSONL file where evaluation results will be written.",
    )
    parser.add_argument(
        "--task-id",
        action="append",
        default=[],
        help="Optional task id filter. Can be provided multiple times.",
    )
    parser.add_argument(
        "--model",
        default="",
        help="Optional SiliconFlow model override for this evaluation run.",
    )
    parser.add_argument(
        "--disable-memory",
        action="store_true",
        help="Disable RepoPilot memory lookups for this evaluation run.",
    )
    parser.add_argument(
        "--memory-mode",
        choices=["off", "router", "conventions", "oracle", "oracle_compact", "random"],
        default="router",
        help=(
            "Memory evaluation mode. 'router' uses normal RepoPilot routing; 'off' disables memory; "
            "'conventions' keeps only repo conventions; 'oracle' uses task oracle_memory_ids; "
            "'oracle_compact' compresses oracle entries into stage-limited summaries; "
            "'random' injects random memory entries as a negative-control baseline."
        ),
    )
    parser.add_argument(
        "--random-memory-count",
        type=int,
        default=2,
        help="Number of memory entries to inject in random memory mode.",
    )
    parser.add_argument(
        "--random-seed",
        type=int,
        default=0,
        help="Seed used by random memory mode.",
    )
    parser.add_argument(
        "--jobs",
        type=int,
        default=1,
        help="Number of evaluation tasks to run concurrently. Defaults to 1.",
    )
    parser.add_argument(
        "--agent-mode",
        choices=["single", "multi_v1", "multi_v2_critic"],
        default="single",
        help="Execution mode used by RepoPilotWorkflow during evaluation.",
    )
    return parser


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_dataset(dataset_path: Path) -> dict[str, Any]:
    return json.loads(dataset_path.read_text(encoding="utf-8"))


def iter_enabled_tasks(dataset: dict[str, Any], task_filters: set[str]) -> list[dict[str, Any]]:
    tasks = [task for task in dataset["tasks"] if task.get("enabled", False)]
    if task_filters:
        tasks = [task for task in tasks if task["id"] in task_filters]
    return tasks


def copy_repo_to_temp(source_repo: Path) -> str:
    temp_root = Path(tempfile.mkdtemp(prefix="repopilot_eval_"))
    temp_repo = temp_root / source_repo.name
    shutil.copytree(
        source_repo,
        temp_repo,
        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", ".mypy_cache", ".DS_Store"),
    )
    return str(temp_repo)


def resolve_source_repo(dataset_path: Path, dataset: dict[str, Any], config: AppConfig) -> Path:
    repo_value = Path(dataset["repo_path"])
    candidates = [
        (config.root_dir / repo_value).resolve(),
        (dataset_path.parent / repo_value).resolve(),
        (dataset_path.parent.parent / repo_value).resolve(),
    ]
    for candidate in candidates:
        if candidate.exists() and candidate.is_dir():
            return candidate
    raise FileNotFoundError(
        f"Could not resolve repo_path '{dataset['repo_path']}' from dataset {dataset_path}."
    )


def determine_final_status(record: dict[str, Any]) -> str:
    if record.get("error"):
        return "error"
    command_result = record.get("recommended_command_result")
    if command_result is None:
        return "no_validation"
    return "passed" if command_result.get("exit_code") == 0 else "failed"


def classify_failure(record: dict[str, Any]) -> str:
    if record.get("error"):
        return "workflow_error"
    command_result = record.get("recommended_command_result")
    if command_result is None:
        return "no_validation"
    if command_result.get("timed_out"):
        return "timeout"
    if command_result.get("exit_code") == 0:
        return "none"
    output = "\n".join(
        [
            command_result.get("stdout", "") or "",
            command_result.get("stderr", "") or "",
        ]
    ).lower()
    if "assertionerror" in output or "assert " in output:
        return "assertion_failure"
    if "traceback" in output or "error:" in output or "exception" in output:
        return "runtime_error"
    return "validation_failure"


def build_result_record(
    *,
    task: dict[str, Any],
    repo_copy_path: str,
    started_at: str,
    ended_at: str,
    workflow_state: Any | None = None,
    error: str | None = None,
    elapsed_seconds: float | None = None,
    task_index: int | None = None,
) -> dict[str, Any]:
    modified_files: list[str] = []
    patch_applied = False
    summary = ""
    command_result = None
    initial_command_result = None
    patch_attempts = 0
    retry_count = 0
    validation_exit_codes: list[int] = []
    patch_review_rejections: list[str] = []
    patch_validation_results: list[dict[str, Any]] = []
    selected_files: list[str] = []
    scout_brief = None
    critic_brief = None
    agent_mode = "single"

    if workflow_state is not None:
        summary = workflow_state.final_summary
        agent_mode = getattr(workflow_state, "agent_mode", "single")
        scout_brief = getattr(workflow_state, "scout_brief", None)
        critic_brief = getattr(workflow_state, "critic_brief", None)
        if workflow_state.patch_result is not None:
            modified_files = list(workflow_state.patch_result.files)
            patch_applied = workflow_state.patch_result.applied
        if workflow_state.command_result is not None:
            command_result = asdict(workflow_state.command_result)
        if workflow_state.initial_command_result is not None:
            initial_command_result = asdict(workflow_state.initial_command_result)
        patch_attempts = getattr(workflow_state, "patch_attempts", 0)
        retry_count = getattr(workflow_state, "retry_count", 0)
        patch_review_rejections = list(getattr(workflow_state, "patch_review_rejections", []))
        patch_validation_results = [
            asdict(item) for item in getattr(workflow_state, "patch_validation_results", [])
        ]
        validation_exit_codes = [
            item.exit_code for item in getattr(workflow_state, "validation_history", [])
        ]
        selected_files = list(getattr(workflow_state, "selected_files", []))
    memory_decision = getattr(workflow_state, "memory_decision", None) if workflow_state is not None else None
    risk_by_entry = getattr(memory_decision, "risk_by_entry", {}) if memory_decision is not None else {}
    activation_stage_by_entry = (
        getattr(memory_decision, "activation_stage_by_entry", {}) if memory_decision is not None else {}
    )
    allowed_entries = list(getattr(memory_decision, "allowed_entries", [])) if memory_decision is not None else []
    suppressed_entries = list(getattr(memory_decision, "suppressed_entries", [])) if memory_decision is not None else []
    memory_entries_used = (
        list(getattr(workflow_state, "memory_entries_used", [])) if workflow_state is not None else []
    )
    memory_influence_stages = (
        list(getattr(workflow_state, "memory_influence_stages", [])) if workflow_state is not None else []
    )
    direct_memory_used = bool(memory_entries_used or memory_influence_stages)
    used_memory_entries = set(memory_entries_used)
    memory_matches = list(getattr(workflow_state, "memory_matches", [])) if workflow_state is not None else []
    gold_context_files = [str(item) for item in task.get("gold_context_files", [])]
    selected_file_set = set(selected_files)
    gold_file_set = set(gold_context_files)
    modified_file_set = set(modified_files)
    gold_overlap = selected_file_set.intersection(gold_file_set)
    modified_selected_overlap = modified_file_set.intersection(selected_file_set)
    modified_gold_overlap = modified_file_set.intersection(gold_file_set)

    record = {
        "task_index": task_index,
        "task_id": task["id"],
        "task_type": task["task_type"],
        "title": task["title"],
        "memory_mode": task.get("_memory_mode", "router"),
        "agent_mode": agent_mode,
        "started_at": started_at,
        "ended_at": ended_at,
        "repo_copy_path": repo_copy_path,
        "model_output_summary": summary,
        "selected_context_files": selected_files,
        "gold_context_files": gold_context_files,
        "gold_context_recall": round((len(gold_overlap) / len(gold_file_set)) * 100, 2) if gold_file_set else None,
        "gold_context_precision": round((len(gold_overlap) / len(selected_file_set)) * 100, 2) if selected_file_set else None,
        "context_utilization_rate": round((len(modified_selected_overlap) / len(selected_file_set)) * 100, 2) if selected_file_set else None,
        "changed_file_context_coverage": round((len(modified_selected_overlap) / len(modified_file_set)) * 100, 2) if modified_file_set else None,
        "gold_modified_file_rate": round((len(modified_gold_overlap) / len(modified_file_set)) * 100, 2) if modified_file_set else None,
        "memory_should_help": task.get("memory_should_help", task.get("memory_expected")),
        "oracle_memory_ids": [str(item) for item in task.get("oracle_memory_ids", [])],
        "memory_matches": memory_matches,
        "memory_hit": bool(memory_matches),
        "memory_match_count": len(memory_matches),
        "direct_memory_used": direct_memory_used,
        "memory_hit_only": bool(memory_matches) and not direct_memory_used,
        "memory_entries_used": memory_entries_used,
        "memory_influence_stages": memory_influence_stages,
        "scout_used": scout_brief is not None,
        "scout_candidate_paths": list(getattr(scout_brief, "candidate_paths", [])) if scout_brief is not None else [],
        "scout_focus_hints": list(getattr(scout_brief, "focus_hints", [])) if scout_brief is not None else [],
        "scout_risk_notes": list(getattr(scout_brief, "risk_notes", [])) if scout_brief is not None else [],
        "scout_promoted": bool(getattr(workflow_state, "scout_promoted", False)) if workflow_state is not None else False,
        "scout_promoted_search_queries": list(getattr(workflow_state, "scout_promoted_search_queries", []))
        if workflow_state is not None
        else [],
        "scout_promoted_candidate_paths": list(getattr(workflow_state, "scout_promoted_candidate_paths", []))
        if workflow_state is not None
        else [],
        "scout_promoted_hints": list(getattr(workflow_state, "scout_promoted_hints", []))
        if workflow_state is not None
        else [],
        "critic_used": critic_brief is not None,
        "critic_candidate_paths": list(getattr(critic_brief, "candidate_paths", [])) if critic_brief is not None else [],
        "critic_focus_hints": list(getattr(critic_brief, "focus_hints", [])) if critic_brief is not None else [],
        "critic_required_response_fields": list(getattr(critic_brief, "required_response_fields", []))
        if critic_brief is not None
        else [],
        "critic_forbidden_shortcuts": list(getattr(critic_brief, "forbidden_shortcuts", []))
        if critic_brief is not None
        else [],
        "critic_validation_focus": list(getattr(critic_brief, "validation_focus", []))
        if critic_brief is not None
        else [],
        "critic_patch_hints": list(getattr(getattr(workflow_state, "plan", None), "patch_hints", []))
        if workflow_state is not None and getattr(workflow_state, "plan", None) is not None
        else [],
        "context_map_used": bool(getattr(workflow_state, "context_map_used", False)) if workflow_state is not None else False,
        "memory_candidate_entries": list(getattr(memory_decision, "candidate_entries", [])) if memory_decision is not None else [],
        "memory_allowed_entries": allowed_entries,
        "memory_score_by_entry": dict(getattr(memory_decision, "score_by_entry", {})) if memory_decision is not None else {},
        "memory_evidence_by_entry": dict(getattr(memory_decision, "evidence_by_entry", {})) if memory_decision is not None else {},
        "memory_risk_by_entry": dict(risk_by_entry),
        "memory_activation_stage_by_entry": dict(activation_stage_by_entry),
        "memory_layer_hits": list(
            getattr(getattr(workflow_state, "memory_decision", None), "layer_hits", {}).keys()
        )
        if workflow_state is not None and getattr(workflow_state, "memory_decision", None) is not None
        else [],
        "memory_layers_used": list(getattr(workflow_state, "memory_layers_used", [])) if workflow_state is not None else [],
        "memory_patterns_used": list(
            getattr(getattr(workflow_state, "memory_decision", None), "matched_pattern_ids", [])
        )
        if workflow_state is not None and getattr(workflow_state, "memory_decision", None) is not None
        else [],
        "memory_suppressed": bool(getattr(workflow_state, "memory_suppression_events", [])) if workflow_state is not None else False,
        "memory_suppressed_entries": suppressed_entries,
        "memory_suppression_reason": "; ".join(
            item.reason for item in getattr(workflow_state, "memory_suppression_events", [])
        )
        if workflow_state is not None
        else "",
        "high_risk_memory_used": any(risk_by_entry.get(entry_id) == "high" for entry_id in used_memory_entries),
        "evidence_gated_memory_used": any(
            getattr(memory_decision, "evidence_by_entry", {}).get(entry_id)
            for entry_id in used_memory_entries
        )
        if memory_decision is not None
        else False,
        "suppressed_high_risk_memory": any(risk_by_entry.get(entry_id) == "high" for entry_id in suppressed_entries),
        "negative_transfer_candidate": False,
        "memory_helped": False,
        "memory_hurt": False,
        "memory_caused_helped": False,
        "memory_caused_hurt": False,
        "modified_files": modified_files,
        "changed_files": bool(modified_files),
        "patch_applied": patch_applied,
        "patch_attempts": patch_attempts,
        "retry_count": retry_count,
        "patch_review_rejected": bool(patch_review_rejections),
        "patch_review_rejection_count": len(patch_review_rejections),
        "patch_review_rejections": patch_review_rejections,
        "patch_validation_rejected": any(not item.get("accepted", True) for item in patch_validation_results),
        "patch_validation_findings": [
            finding
            for item in patch_validation_results
            for finding in item.get("findings", [])
        ],
        "patch_risk_score": max([int(item.get("risk_score", 0) or 0) for item in patch_validation_results] or [0]),
        "patch_validation_results": patch_validation_results,
        "first_passed": bool(initial_command_result and initial_command_result.get("exit_code") == 0),
        "initial_command_result": initial_command_result,
        "validation_exit_codes": validation_exit_codes,
        "elapsed_seconds": elapsed_seconds,
        "recommended_command": task.get("recommended_command"),
        "recommended_command_result": command_result,
        "expected_status": task.get("expected_status"),
        "error": error,
    }
    record["final_status"] = determine_final_status(record)
    record["failure_category"] = classify_failure(record)
    return record


def build_task_prompt(task: dict[str, Any]) -> str:
    lines = [
        f"Title: {task['title']}",
        f"Task type: {task['task_type']}",
        f"Description: {task['description']}",
    ]
    acceptance = task.get("acceptance_criteria", [])
    if acceptance:
        lines.append("Acceptance criteria:")
        lines.extend(f"- {item}" for item in acceptance)
    notes = task.get("notes")
    if notes:
        lines.append(f"Notes: {notes}")
    validation_scope = task.get("validation_scope")
    if validation_scope:
        lines.append(f"Validation scope: {validation_scope}")
    cross_subsystems = task.get("cross_subsystems", [])
    if cross_subsystems:
        lines.append("Cross subsystems: " + ", ".join(str(item) for item in cross_subsystems))
    risk_points = task.get("risk_points", [])
    if risk_points:
        lines.append("Risk points:")
        lines.extend(f"- {item}" for item in risk_points)
    regression_related_files = task.get("regression_related_files", [])
    if regression_related_files:
        lines.append("Regression-related files:")
        lines.extend(f"- {item}" for item in regression_related_files)
    likely_missed = task.get("likely_missed_on_first_pass", [])
    if likely_missed:
        lines.append("Likely missed on first pass:")
        lines.extend(f"- {item}" for item in likely_missed)
    lines.append(f"Transactional: {bool(task.get('transactional', False))}")
    lines.append(f"Requires state rollback: {bool(task.get('requires_state_rollback', False))}")
    target_files = task.get("target_files", [])
    if target_files:
        lines.append("Relevant files:")
        lines.extend(f"- {item}" for item in target_files)
    validation_command = str(task.get("recommended_command", "") or "")
    validation_test_files = _extract_test_paths_from_command(validation_command)
    extra_validation_test_files = [
        path for path in validation_test_files if path not in target_files
    ]
    if extra_validation_test_files:
        lines.append("Validation command test files:")
        lines.extend(f"- {item}" for item in extra_validation_test_files)
    return "\n".join(lines)


def _extract_test_paths_from_command(validation_command: str) -> list[str]:
    paths: list[str] = []
    for token in re.split(r"\s+", validation_command):
        clean = token.strip().strip("'\"")
        if "::" in clean:
            clean = clean.split("::", 1)[0]
        clean = clean.lstrip("./")
        if clean.startswith("tests/") and clean.endswith(".py") and clean not in paths:
            paths.append(clean)
    return paths


def run_single_task(
    workflow: RepoPilotWorkflow,
    source_repo: Path,
    task: dict[str, Any],
    task_index: int | None = None,
    random_seed: int = 0,
) -> dict[str, Any]:
    repo_copy_path = copy_repo_to_temp(source_repo)
    started_at = utc_now_iso()
    started = time.time()
    try:
        state = workflow.run(
            repo_copy_path,
            build_task_prompt(task),
            explicit_command=task.get("recommended_command"),
            dry_run=False,
            oracle_memory_ids=[str(item) for item in task.get("oracle_memory_ids", [])],
            random_memory_seed=_stable_task_seed(task, random_seed),
        )
        ended_at = utc_now_iso()
        return build_result_record(
            task=task,
            repo_copy_path=repo_copy_path,
            started_at=started_at,
            ended_at=ended_at,
            workflow_state=state,
            elapsed_seconds=time.time() - started,
            task_index=task_index,
        )
    except Exception as exc:  # noqa: BLE001
        ended_at = utc_now_iso()
        return build_result_record(
            task=task,
            repo_copy_path=repo_copy_path,
            started_at=started_at,
            ended_at=ended_at,
            error=str(exc),
            elapsed_seconds=time.time() - started,
            task_index=task_index,
        )


def run_single_task_isolated(
    config: AppConfig,
    source_repo: Path,
    task: dict[str, Any],
    *,
    memory_mode: str,
    agent_mode: str = "single",
    random_memory_count: int,
    random_seed: int,
    task_index: int,
) -> dict[str, Any]:
    llm_client = LLMClient(config)
    workflow = RepoPilotWorkflow(
        config,
        llm_client,
        use_memory=memory_mode != "off",
        memory_mode=memory_mode,
        random_memory_count=random_memory_count,
        agent_mode=agent_mode,
    )
    return run_single_task(
        workflow,
        source_repo,
        _tag_task_memory_mode(task, memory_mode),
        task_index=task_index,
        random_seed=random_seed,
    )


def run_tasks(
    *,
    config: AppConfig,
    source_repo: Path,
    tasks: list[dict[str, Any]],
    output_path: Path,
    memory_mode: str,
    agent_mode: str = "single",
    jobs: int,
    random_memory_count: int = 2,
    random_seed: int = 0,
) -> list[dict[str, Any]]:
    if jobs < 1:
        raise ValueError("--jobs must be >= 1.")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    total = len(tasks)
    rows: list[dict[str, Any]] = []

    with output_path.open("w", encoding="utf-8") as fh:
        if jobs == 1:
            llm_client = LLMClient(config)
            workflow = RepoPilotWorkflow(
                config,
                llm_client,
                use_memory=memory_mode != "off",
                memory_mode=memory_mode,
                random_memory_count=random_memory_count,
                agent_mode=agent_mode,
            )
            for task_index, task in enumerate(tasks):
                print(f"[run_eval] started {task['id']} ({task_index + 1}/{total})")
                result = run_single_task(
                    workflow,
                    source_repo,
                    _tag_task_memory_mode(task, memory_mode),
                    task_index=task_index,
                    random_seed=random_seed,
                )
                rows.append(result)
                fh.write(json.dumps(result, ensure_ascii=False) + "\n")
                fh.flush()
                print(
                    f"[run_eval] finished {task['id']} -> {result['final_status']} "
                    f"({len(rows)}/{total})"
                )
            return rows

        with ThreadPoolExecutor(max_workers=jobs) as executor:
            future_to_task: dict[Any, tuple[int, dict[str, Any]]] = {}
            for task_index, task in enumerate(tasks):
                print(f"[run_eval] started {task['id']} ({task_index + 1}/{total})")
                submit_kwargs = {
                    "memory_mode": memory_mode,
                    "random_memory_count": random_memory_count,
                    "random_seed": random_seed,
                    "task_index": task_index,
                }
                if agent_mode != "single":
                    submit_kwargs["agent_mode"] = agent_mode
                future = executor.submit(
                    run_single_task_isolated,
                    config,
                    source_repo,
                    _tag_task_memory_mode(task, memory_mode),
                    **submit_kwargs,
                )
                future_to_task[future] = (task_index, task)

            for future in as_completed(future_to_task):
                task_index, task = future_to_task[future]
                try:
                    result = future.result()
                except Exception as exc:  # noqa: BLE001
                    ended_at = utc_now_iso()
                    result = build_result_record(
                        task=task,
                        repo_copy_path="",
                        started_at=ended_at,
                        ended_at=ended_at,
                        error=str(exc),
                        elapsed_seconds=0.0,
                        task_index=task_index,
                    )
                rows.append(result)
                fh.write(json.dumps(result, ensure_ascii=False) + "\n")
                fh.flush()
                print(
                    f"[run_eval] finished {task['id']} -> {result['final_status']} "
                    f"({len(rows)}/{total})"
                )
    return rows


def _tag_task_memory_mode(task: dict[str, Any], memory_mode: str) -> dict[str, Any]:
    tagged = dict(task)
    tagged["_memory_mode"] = memory_mode
    return tagged


def _stable_task_seed(task: dict[str, Any], seed: int) -> int:
    digest = hashlib.sha256(f"{seed}:{task.get('id', '')}".encode("utf-8")).hexdigest()
    return int(digest[:12], 16)


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    try:
        config: AppConfig = load_config()
    except ConfigError as exc:
        print(f"[run_eval] configuration error: {exc}")
        return 1
    if args.model:
        config = replace(config, siliconflow_model=args.model)
    memory_mode = "off" if args.disable_memory else args.memory_mode

    dataset_path = Path(args.dataset).resolve()
    dataset = load_dataset(dataset_path)
    task_filters = set(args.task_id)
    tasks = iter_enabled_tasks(dataset, task_filters)

    if not tasks:
        print("[run_eval] no enabled tasks matched the given filter.")
        return 1

    source_repo = resolve_source_repo(dataset_path, dataset, config)
    output_path = Path(args.output).resolve()

    try:
        run_tasks(
            config=config,
            source_repo=source_repo,
            tasks=tasks,
            output_path=output_path,
            memory_mode=memory_mode,
            agent_mode=args.agent_mode,
            jobs=args.jobs,
            random_memory_count=args.random_memory_count,
            random_seed=args.random_seed,
        )
    except ValueError as exc:
        print(f"[run_eval] argument error: {exc}")
        return 1

    print(f"[run_eval] wrote {len(tasks)} result records to {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
