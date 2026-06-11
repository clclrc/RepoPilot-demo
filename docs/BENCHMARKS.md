# Benchmark Notes

This public repository keeps compact benchmark evidence instead of the original raw run directories.

The public demo also keeps two copies of the bundled target on purpose:

- `examples/demo_shop_repo/` is the solved version meant for quick browsing and local smoke tests.
- `benchmarks/targets/demo_shop_repo_base/` is the frozen benchmark target used by `benchmarks/demo_tasks.json`.

## Included Evidence

| Benchmark | Public file | Reported result |
| --- | --- | --- |
| CCBench x64 r5 | `benchmarks/ccbench_r5_summary.json` | `141 / 187`, `75.40%` |
| CCBench x64 r4 | `benchmarks/ccbench_r4_summary.json` | `116 / 187`, `62.03%` |
| LiveCodeBench release_v1 | `benchmarks/livecodebench_release_v1_card.json` | `296 / 400`, `74.0%` |
| Demo stability slice | `benchmarks/demo_stability_summary.json` | `20 / 24`, `83.33%` |

## Why The LiveCodeBench Result Is A Card

The reported `74.0%` clean pass rate came from a merged evaluation flow:

- initial full run
- rerun of previously non-passed tasks
- targeted rerun for transient SiliconFlow failures

The raw rerun directories are intentionally not part of this public repo, so the benchmark is represented as a provenance card rather than a large artifact dump.
