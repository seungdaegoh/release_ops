---
name: supervise
description: Plan, run, inspect, and recover work using the configured Ops Core and extensions.
---

# Supervise

This is the only user-facing Ops Core skill. Understand the user's request and current plan/work state, then apply the matching procedure from `skills/internal/`. Do not ask the user to invoke internal skills or accounting commands.

Before an AI call, apply the configured budget gate through the Core integration. Let registered lifecycle hooks and UsageSource collectors capture usage automatically; never ask the user to type token totals during ordinary work. Keep plan, work, and attempt history linked by stable IDs.

For a completed run, update the extension's active work state, show the completed status first, then show the report. If the required cycle or collector is unavailable, report that limitation and continue only with the Core-only behavior the user requested.
