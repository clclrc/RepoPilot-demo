# Demo Shop Repo Base

This repository is the frozen benchmark target bundled with RepoPilot-demo.

It is designed to stress:

- lower first-pass success
- longer cross-subsystem chains
- transaction rollback
- serializer / projection drift
- audit side effects

The repository theme is:

- catalog
- checkout quote
- inventory reservation
- order submission
- order lifecycle
- fulfillment ETA
- audit events

The public benchmark batch is intentionally aimed at:

- quote calculation paths that end in serializers
- order detail projections that depend on audit state
- order submission paths that cross checkout, inventory, and orders
- cancellation paths that affect both state and audit trails

The public task manifest lives in `../../demo_tasks.json`.
