# RepoPilot-demo

[English README](README.md)

`RepoPilot-demo` 是 `RepoPilot` 的公开展示版。它聚焦“面向真实代码仓库任务的 Coding Agent”这条主线，保留了最适合面试展示的核心工作流、可复现 demo 目标仓、轻量 benchmark 证据，以及一个无需密钥即可演示的回放入口。

## 项目概览

这个仓库不是研究工作区的原样公开，而是一次面向 GitHub 展示和面试交流的 demo 化整理。公开版本重点保留了以下内容：

- 核心 agent 工作流
- 一个可重复运行的 Python demo 目标仓
- 轻量但可核验的 benchmark 结果
- 无需 API key 的 replay 演示入口
- 面向公开仓库的聚焦测试集

## 问题背景

大模型生成代码并不等于能稳定完成真实仓库任务。真正的仓库级开发任务通常有这些难点：

- 模型需要读懂仓库上下文，而不只是改一个文件
- 修复必须遵守已有接口、测试和约束
- 第一次补丁失败后，需要有结构化重试和修复机制
- benchmark 结果必须能追溯到明确的任务集和验证流程

RepoPilot 的目标，就是把“仓库任务执行”从单轮代码生成，变成一条显式、可验证、可重试的工作流。

## 工作流 / 架构

```mermaid
flowchart TD
    A["任务输入"] --> B["Planner"]
    B --> C["Scout / Critic（可选）"]
    C --> D["Context Builder + Memory"]
    D --> E["Patch Generator"]
    E --> F["Patch Validation"]
    F -->|通过| G["Patch Apply"]
    F -->|拒绝| E
    G --> H["Test Runner"]
    H --> I["Failure Analyzer"]
    I -->|重试| D
    I -->|完成| J["Summarizer"]
```

这条链路对应的是一个真实仓库任务的执行闭环：

- 先理解任务与风险点
- 再压缩上下文，避免无关文件污染
- 生成补丁前后都做约束校验
- 用测试和命令验证结果
- 若失败，则依据失败信息进行修复性重试

## 核心组件

- `app/workflow.py`：负责串联完整任务执行流程，包括重试逻辑。
- `app/context_builder.py`：按任务类型裁剪上下文，减少无关信息干扰。
- `app/patch_validation.py`：在最终验证前拦截高风险或破坏契约的补丁。
- `memory/`：公开版保留的记忆规则、仓库约定与失败经验。
- `examples/demo_shop_repo/`：已修复、可浏览、可本地运行的示例仓库。
- `benchmarks/targets/demo_shop_repo_base/`：冻结的 benchmark 目标仓，用于可重复评测。
- `run_eval.py`：运行公开任务清单并输出评测结果。
- `release_gate.py`：比较多次 rerun 结果，判断候选版本是否达到放行条件。
- `repopilot_harbor/`：保留下来的 Harbor 适配层，作为可选集成能力。

## 仓库结构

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

## 如何运行

安装依赖：

```bash
python -m pip install -r requirements.txt
```

运行公开测试：

```bash
python -m pytest tests -q
python -m pytest examples/demo_shop_repo/tests -q
```

无需 API key 的回放演示：

```bash
python scripts/replay_demo.py --list
python scripts/replay_demo.py --sample feature_add_quote_breakdown
```

填写模型配置后运行 live agent：

```bash
cp .env.example .env
python -m app.main \
  --repo examples/demo_shop_repo \
  --task "Expose shipping line in quote breakdown responses." \
  --verbose
```

如果你不希望把私有密钥文件放进仓库根目录，也可以显式指定 env 文件：

```bash
REPOPILOT_ENV_FILE=/absolute/path/to/private.env \
python -m app.main \
  --repo examples/demo_shop_repo \
  --task "Rollback inventory when order persistence fails." \
  --verbose
```

针对冻结 benchmark 目标仓运行公开任务集：

```bash
python run_eval.py \
  --dataset benchmarks/demo_tasks.json \
  --output outputs/demo_eval.jsonl
```

## Demo / 示例

回放命令：

```bash
python scripts/replay_demo.py --sample feature_add_quote_breakdown
```

仓库中自带的回放样例，来自真实 live run 的成功结果，再经过脱敏整理，因此既能展示完整链路，又不会泄露私有日志或密钥信息。

示例输出：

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
Extend POST /checkout/quote so the response includes shipping_fee for both default and tiered quote flows.

Goal
Expose shipping_fee across checkout quote responses without breaking tiered pricing assertions.

Selected files
- app/api/routers/checkout.py
- app/services/checkout_service.py
- app/serializers/quote_serializer.py
- app/schemas/checkout.py
- tests/api/test_checkout_api.py
- tests/services/test_checkout_service.py
```

更多公开样例见 `docs/samples/`。

## 评测 / Benchmark

| 评测项 | 结果 | 公开证据 |
| --- | --- | --- |
| Bundled demo stability slice | `20 / 24`，`83.33%` | `benchmarks/demo_stability_summary.json` |
| CCBench x64 r4 | `116 / 187`，`62.03%` | `benchmarks/ccbench_r4_summary.json` |
| CCBench x64 r5 | `141 / 187`，`75.40%` | `benchmarks/ccbench_r5_summary.json` |
| LiveCodeBench release_v1 clean | `296 / 400`，`74.0%` | `benchmarks/livecodebench_release_v1_card.json` |

需要特别说明的是：

- `examples/demo_shop_repo` 是已修复的展示仓，适合快速浏览和本地 smoke test。
- `benchmarks/targets/demo_shop_repo_base` 是冻结的评测目标仓，适合做可重复 benchmark。
- LiveCodeBench 的 `74.0%` 来自多轮 rerun 合并后的 clean 口径，因此公开仓只保留 benchmark card，而不是整套原始大体积产物。
- 公开版 stability slice 故意保持轻量，只展示“有评测闭环”这件事，不把私有研究工作区整体带进来。

## 局限性

- live agent 运行仍然需要真实模型 API key 和 OpenAI-compatible endpoint。
- 当前 bundled example repo 是经过整理的 Python demo 目标仓，不是内部完整的多语言 benchmark 工作区。
- Harbor 集成被保留为可选能力，但默认 quickstart 和默认测试并不依赖 Harbor。
- 公开 benchmark 证据是压缩后的展示版本，原始多 GB 运行产物、隐藏 holdout 和内部实验材料没有公开。
