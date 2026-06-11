# RepoPilot-demo

[中文说明](README.zh-CN.md)

RepoPilot-demo is a public, interview-ready version of RepoPilot: a coding agent that reads a repository, narrows context, proposes patches, validates them, and retries when the first attempt fails.

## Overview

This repository is a cleaned demo cut of a larger private research workspace. It keeps the parts that are useful for a hiring manager or interviewer:

- the core agent workflow
- a bundled Python target repository for repeatable tasks
- compact benchmark evidence
- a no-key replay path for fast demos
- a focused test suite for the public repo

## Problem

Large code models are good at generating code from a prompt, but real repository tasks are harder:

- the model needs repository context, not just a single file
- fixes must preserve existing contracts and tests
- failed patches need structured feedback and retry logic
- benchmark results are hard to trust without a repeatable evaluation loop

RepoPilot addresses that by turning repository work into an explicit workflow instead of a single chat completion.

## Workflow / Architecture

```mermaid
flowchart TD
    A["Task Prompt"] --> B["Planner"]
    B --> C["Scout / Critic (Optional)"]
    C --> D["Context Builder + Memory"]
    D --> E["Patch Generator"]
    E --> F["Patch Validation"]
    F -->|accepted| G["Patch Apply"]
    F -->|rejected| E
    G --> H["Test Runner"]
    H --> I["Failure Analyzer"]
    I -->|retry| D
    I -->|done| J["Summarizer"]
```

## Key Components

- `app/workflow.py`: orchestrates the full task loop, including retry behavior.
- `app/context_builder.py`: keeps repository context narrow and task-specific.
- `app/patch_validation.py`: rejects risky or contract-breaking patches before final validation.
- `memory/`: public memory rules and conventions that bias planning and context selection.
- `examples/demo_shop_repo/`: a solved, runnable demo repo for browsing the domain model and API surface.
- `benchmarks/targets/demo_shop_repo_base/`: the frozen benchmark target used by the public task manifest.
- `run_eval.py`: runs the public task manifest against the bundled demo repo.
- `release_gate.py`: compares paired reruns and decides whether a candidate change should be promoted.
- `repopilot_harbor/`: optional Harbor adapter preserved for benchmark integration work.

## Repository Layout

```text
RepoPilot-demo/
├── app/
├── memory/
├── examples/demo_shop_repo/
├── benchmarks/
│   └── targets/demo_shop_repo_base/
├── docs/
├── scripts/replay_demo.py
├── run_eval.py
├── release_gate.py
└── tests/
```

## How to Run

Install dependencies:

```bash
python -m pip install -r requirements.txt
```

Run the public test suite:

```bash
python -m pytest tests -q
python -m pytest examples/demo_shop_repo/tests -q
```

Replay a bundled sample without an API key:

```bash
python scripts/replay_demo.py --list
python scripts/replay_demo.py --sample feature_add_quote_breakdown
```

Run the live agent after adding your model config:

```bash
cp .env.example .env
python -m app.main \
  --repo examples/demo_shop_repo \
  --task "Expose shipping line in quote breakdown responses." \
  --verbose
```

Use a private env file without copying it into the repo:

```bash
REPOPILOT_ENV_FILE=/absolute/path/to/private.env \
python -m app.main \
  --repo examples/demo_shop_repo \
  --task "Rollback inventory when order persistence fails." \
  --verbose
```

Evaluate the public task set against the frozen benchmark target:

```bash
python run_eval.py \
  --dataset benchmarks/demo_tasks.json \
  --output outputs/demo_eval.jsonl
```

## Demo / Example

Replay command:

```bash
python scripts/replay_demo.py --sample feature_add_quote_breakdown
```

The bundled replay samples are distilled from successful live runs against `benchmarks/targets/demo_shop_repo_base`, then sanitized so they can be shown without keys or private logs.

Example output:

```text
RepoPilot Demo Replay
Sample: feature_add_quote_breakdown
Task id: feature_add_v3_01_quote_breakdown_exposes_shipping_line
Title: Expose shipping line in quote breakdown
Repo: examples/demo_shop_repo
Live target: benchmarks/targets/demo_shop_repo_base
Agent mode: single
Task type: feature_add

Task
Expose shipping line in quote breakdown responses.

Goal
Expose shipping_fee across checkout quote responses without breaking tiered pricing assertions.

Selected files
- app/services/checkout_service.py
- app/serializers/quote_serializer.py
- app/schemas/checkout.py
- tests/api/test_checkout_api.py
- tests/services/test_checkout_service.py
```

More sample payloads live under `docs/samples/`.

## Evaluation / Benchmark

| Evaluation | Result | Public evidence |
| --- | --- | --- |
| Bundled demo stability slice | `20 / 24`, `83.33%` | `benchmarks/demo_stability_summary.json` |
| CCBench x64 r4 | `116 / 187`, `62.03%` | `benchmarks/ccbench_r4_summary.json` |
| CCBench x64 r5 | `141 / 187`, `75.40%` | `benchmarks/ccbench_r5_summary.json` |
| LiveCodeBench release_v1 clean | `296 / 400`, `74.0%` | `benchmarks/livecodebench_release_v1_card.json` |

Important note:

- `examples/demo_shop_repo` is the solved browsing repo shipped for quick exploration, while `benchmarks/targets/demo_shop_repo_base` is the frozen target used for repeatable evaluation.
- The LiveCodeBench `74.0%` figure is a merged clean result from multiple rerun stages, so this repo ships a compact benchmark card instead of the original large artifact tree.
- The public stability slice is intentionally small. It demonstrates the evaluation loop without dragging in the private research workspace.

## Limitations

- Live agent runs still require a real model API key and an OpenAI-compatible endpoint.
- The bundled example repo is a curated Python target, not the full internal cross-language benchmark workspace.
- Harbor integration is preserved but optional; the default quickstart and default tests do not depend on Harbor being installed.
- Public benchmark evidence is compact by design. Raw multi-GB logs and hidden holdout sets remain private.
