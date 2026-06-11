# Architecture Notes

RepoPilot is structured as a compact coding-agent loop rather than a chat-only wrapper.

## Execution Loop

1. `Planner` classifies the task and proposes search queries, candidate files, and a validation command.
2. `Scout` and `Critic` are optional pre-patch helpers that add extra file hints or guardrails.
3. `ContextBuilder` assembles a narrow working set from repository search hits, inferred files, memory hints, and repair contracts.
4. `PatchGenerator` asks the model for structured file rewrites instead of free-form prose.
5. `PatchValidationPipeline` rejects high-risk patches before they touch the real repository copy.
6. `TestRunner` executes the task-specific validation command.
7. `FailureAnalyzer` and `RepoPilotWorkflow` decide whether to retry and what failure context to feed back.
8. `Summarizer` produces the final user-facing run summary.

## Public Demo Scope

- The bundled example repo is intentionally small and Python-only so the workflow is easy to inspect.
- The public benchmark bundle keeps compact summaries, not the original multi-GB raw artifacts.
- Harbor integration is preserved under `repopilot_harbor/`, but it is explicitly optional in this demo repo.
