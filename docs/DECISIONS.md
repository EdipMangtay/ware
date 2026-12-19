# WareTwin Autonomous Implementation Decisions

This log records autonomous engineering decisions made when requirements or environment details had ambiguities or required judgment calls, consistent with `docs/PROJECT_BRIEF.md` and the existing codebase.

| Date | Task | Decision | Reason |
|---|---|---|---|
| 2026-12-19 | Setup | Kept `frontend/package.json` without `overrides.rollup` wasm override. | `npm install && npm run build` succeeded cleanly on this Windows machine with exit code 0 (Smart App Control did not block the native Rollup binary). |
| 2026-12-19 | Setup | Used `cmd /c` for `npm` commands when invoking from the PowerShell shell tool. | Windows PowerShell execution policy blocks `npm.ps1`, whereas `cmd /c` invokes `npm.cmd` cleanly and matches the CMD-compatible instruction. |
| 2026-12-19 | Task 2 | Used `max_open_orders=500` in the common-random-numbers test comparing B1 and B2 over 1800 s, while keeping default `max_open_orders=18`. | With the legacy cap of 18, arrivals pause whenever open orders reach 18, coupling arrival timestamps to policy completion speed; raising `max_open_orders` in the CRN test isolates pure `order_rng` stream identity while default 18 preserves the Task 1 regression anchor. |
| 2026-12-19 | Task 2 | Made new `ConfigUpdate` fields (`auto_orders`, `initial_orders`, `max_open_orders`) optional (preserving active runtime config when omitted) and validated `max_open_orders` in `[1, 500]`. | Keeps existing UI and test payloads that omit these fields fully backward-compatible while enforcing the documented bounds when provided. |
