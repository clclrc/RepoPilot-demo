from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import sys

from app.config import ConfigError, load_config
from app.llm.client import LLMClient
from app.workflow import RepoPilotWorkflow


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="RepoPilot CLI")
    parser.add_argument("--repo", required=True, help="Target repository path")
    parser.add_argument("--task", required=True, help="Repository task description")
    parser.add_argument("--command", help="Optional validation command override")
    parser.add_argument("--dry-run", action="store_true", help="Generate patch only without writing files")
    parser.add_argument("--verbose", action="store_true", help="Print plan and debug information")
    parser.add_argument("--smoke-test-llm", action="store_true", help="Run a minimal SiliconFlow connectivity test")
    parser.add_argument("--disable-memory", action="store_true", help="Disable RepoPilot memory lookups for this run")
    parser.add_argument(
        "--agent-mode",
        choices=["single", "multi_v1", "multi_v2_critic"],
        default="single",
        help="Execution mode. Default keeps the current single-agent path; multi_v1 enables scout + repair; multi_v2_critic adds a gated critic before first-patch generation.",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    try:
        config = load_config()
        llm_client = LLMClient(config)
        if args.smoke_test_llm:
            print(llm_client.smoke_test())
            return 0

        workflow = RepoPilotWorkflow(
            config,
            llm_client,
            use_memory=not args.disable_memory,
            agent_mode=args.agent_mode,
        )
        state = workflow.run(
            args.repo,
            args.task,
            explicit_command=args.command,
            dry_run=args.dry_run,
        )
        if args.verbose:
            debug_payload = {
                "memory_matches": state.memory_matches,
                "memory_decision": asdict(state.memory_decision) if state.memory_decision else None,
                "memory_layers_used": state.memory_layers_used,
                "memory_entries_used": state.memory_entries_used,
                "memory_influence_stages": state.memory_influence_stages,
                "memory_suppression_events": [asdict(item) for item in state.memory_suppression_events],
                "agent_mode": state.agent_mode,
                "scout_brief": asdict(state.scout_brief) if state.scout_brief else None,
                "critic_brief": asdict(state.critic_brief) if state.critic_brief else None,
                "context_map_used": state.context_map_used,
                "plan": asdict(state.plan) if state.plan else None,
                "selected_files": state.selected_files,
                "search_hits": {
                    query: [asdict(hit) for hit in hits]
                    for query, hits in state.search_hits.items()
                },
            }
            print(json.dumps(debug_payload, ensure_ascii=False, indent=2))
            print()
        print(state.final_summary)
        return 0
    except (ConfigError, FileNotFoundError, NotADirectoryError, json.JSONDecodeError) as exc:
        print(f"[RepoPilot Error] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
