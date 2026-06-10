# Core Principles (context/core_principles.md)

## North star
Build a **governed autonomy engine**: bounded intelligence, deterministic execution, auditability, replayability.

## Core rules
- **Batch-first** job execution with explicit start/stop boundaries.
- **Schema-first** for every input/output; reject or fail-closed on invalid data.
- **Fail-closed** defaults (e.g., `BLOCK`).
- **Separation of concerns**:
  - Intelligence (agent output) is **advisory**.
  - Control (runner, safety, allowlist) is **deterministic**.
  - Action (execution sinks) is **gated** and never driven by free-text.
- **One truth source for a run**:
  - save immutable input snapshot
  - compute deterministic hash
  - derive output from saved snapshot
- **Audit as system-of-record**: append-only events + artifacts.
- **Kill switch overrides everything**.

## “One decision → many sinks”
A single validated decision artifact can feed:
- iMessage/SMS alerts
- dashboards
- (future) execution adapters (TradeStation) with additional deterministic gating

## What we explicitly avoid early
- Streaming/event mesh (Kafka) until needed
- Live data dependencies before governance is proven
- Self-directed “autonomous” loops without bounded job lifecycles
