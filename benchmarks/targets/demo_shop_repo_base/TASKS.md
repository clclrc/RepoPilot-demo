# Benchmark Task Set

## Feature Add

1. Expose a shipping line in quote breakdown responses.
2. Add `audit_event_count` to order detail responses.

## Bug Fix

3. Roll back inventory when order persistence fails.
4. Fix fulfillment ETA region fallback.

## Test Generation

5. Create cancel-order flow tests for lifecycle, inventory, and audit.
6. Create tiered quote contract tests across service and API layers.
