# Diagnostics and maintenance

Start with `tk-agent-status` or `tk-agent-status --json` for a read-only
snapshot. For model calls, compare [agent outcomes](EVOLVE.md) with the
configured [budgets](BACKGROUND.md). Check [backups](STORAGE.md) before
running maintenance that changes data.

[Ingest checks](#verifying-ingest-across-clis) · [Maintenance](#hygiene-tools) · [Telemetry](#telemetry)

## Verifying ingest across CLIs

```bash
python scripts/tk_verify_ingest.py            # both checks below
python scripts/tk_verify_ingest.py --contract # parse/ingest contract only
python scripts/tk_verify_ingest.py --live      # production verdict only
python scripts/tk_verify_ingest.py --live --json   # machine-readable
```

Two read-only checks:

- **Contract test** (`--contract`) — walks every installed CLI adapter,
  parses recent transcripts into an isolated tempdir DB, reports
  per-source message counts and flags any adapter that parsed messages
  but silently failed to persist them. Answers *"does the pipeline
  work?"*
- **Production verification** (`--live`) — reads the **live**
  `dialog_messages` table read-only and scores the three acceptance
  criteria from [roadmap issue #1](https://github.com/po4erk91/thread-keeper/issues/1):
  (1) every targeted CLI *slot* has production rows, (2) shadow-review
  sees more than one adapter in the same recent window, (3) the learning
  loop has fired on non-Claude sessions. Emits a `PASS` / `PARTIAL` /
  `FAIL` verdict. The required client slots are `claude-code`,
  `codex` and `copilot`. Antigravity can supply evidence of cross-client
  activity and learning. It is an optional source.

`--strict` makes the process exit non-zero unless the live verdict is
`PASS`. A machine without all three clients can report `PARTIAL` and exit
successfully by default. The reusable verdict logic lives in `threadkeeper/verify_ingest.py`.

## Hygiene tools

Three tools keep the memory tidy. `consolidate()` and `forget()` default to
`dry_run=True`; run them with `dry_run=False` to apply:

- **`consolidate()`** — dedup near-identical notes (intra-thread cosine
  ≥ 0.95), deduplicate verbatim quotes, demote untouched-active threads
  to `idle` after 30 days, release orphaned thread claims, prune ended
  `tasks` rows outside the configured retention window, and remove orphaned
  task spool files (`.log`, `.stdin.txt`, `.command`) from
  `TASK_LOG_DIR`. Live tasks (`ended_at IS NULL`) are never pruned.
  `THREADKEEPER_TASK_RETENTION_DAYS` defaults to `30` and
  `THREADKEEPER_TASK_RETENTION_COUNT` defaults to `1000`; a row is kept if it
  is protected by either bound. Set either knob to `0` to disable that bound.
  With both bounds disabled, finished task rows and their checkouts are kept.
  Expired tasks also release their owned Git worktrees and temporary branches
  when the checkout is clean and its commits remain reachable from another
  local branch or a remote-tracking branch. Other temporary task branches do
  not count as a safe copy. Dry run reports checkout counts, bytes, and reasons
  for keeping work. Cleanup preserves live tasks, changed or untracked files
  (including ignored files), unpublished work, locked checkouts, changed
  ownership, and branches checked out elsewhere. It never forces Git removal.
  Commits saved only in the task's branch or checkout history are also kept,
  including commits left behind by a reset or branch switch.
  Ownership records survive task-history pruning, so a later cleanup can retry.
- **`forget(selector, selector_type="auto", dry_run=True)`** — targeted
  privacy erasure for one session/cid/thread/dialog UUID. Dry-run reports the
  rows that would be removed from `dialog_messages`, FTS/vector sidecars,
  notes, verbatim, dialectic observations/evidence/claims, extract candidates,
  task rows, task spool files, signals, and session sidecars. Applying deletes
  those rows and leaves `dialog_fts`, `dialog_vec`, `dialog_vec_map`,
  `notes_fts`, and `notes_vec` without orphaned rows. Lessons and skills that
  cite the purged source are listed for manual re-review instead of being
  silently kept or automatically edited. The same operation is available as
  `tk-forget`; it is also dry-run by default and uses `--apply` to delete.
- **`validate_threads()`** — heuristic triage of active threads with
  four categories (first match wins per thread):
  - `no_notes_old` — active with zero notes ≥ 7 days → close as abandoned.
  - `shipped` — last note matches a shipped-marker regex (EN+RU:
    shipped/fixed/works/passed/done/merged/закрыто/готово/сделано/…)
    and has settled ≥ 3 days → close with the last move as outcome.
  - `dropped_open_q` — last note is an `open_q` left unfollowed
    ≥ 14 days → close as dropped.
  - `stale_idle` — any active not touched in ≥ 30 days → demote to
    `idle` (not closed — revives on next `note()`).

  Idle threads are never touched. Tunable via `no_notes_days`,
  `shipped_settle_days`, `drop_open_q_days`, `stale_days`, and
  `shipped_markers` (comma-separated extra tokens).

---

## Telemetry

### Privacy-safe OTLP traces

OTLP export is **off by default**. To opt in, set both
`THREADKEEPER_OTEL_ENABLED=1` and `THREADKEEPER_OTEL_ENDPOINT` to an
OTLP/HTTP `/v1/traces` endpoint. ThreadKeeper sends OTLP JSON asynchronously;
collector failure, timeout, or a full queue never delays a local MCP call,
spawn, watchdog action, or SQLite write.

One spawned workflow is linked as `MCP spawn → workflow → agent → child MCP
operation`. The W3C trace context is saved with the task and passed only in the
private child environment (and its slim MCP config), never in a prompt or CLI
argument. A watchdog continuation uses the prior agent span as its parent, so
retries remain in the same trace.

For MCP `2026-07-28`, a host can add W3C `traceparent`, `tracestate`, and
`baggage` values to the request `_meta`. A valid `traceparent` becomes the
parent of the MCP operation, so the host and child work appear in one trace.
Older MCP clients keep the existing local behavior. A missing or malformed
host traceparent starts a local trace and does not fail the tool call.

ThreadKeeper accepts only the exact lowercase W3C `00` traceparent form. It
keeps valid tracestate only when it has at most 32 entries and 512 characters,
with W3C key and value characters. Baggage is more restrictive: it is capped
at 256 characters and only forwards `deployment.environment`,
`service.namespace`, and `threadkeeper.workflow_class` values made of up to 64
safe identifier characters. All other baggage is dropped. These three values
stay in private task tracing fields and child environment variables; they never appear
in prompts, command arguments, memory, tool results, or exported span
attributes.

The exporter has a fixed allowlist: operation/tool identifier, latency and
queue wait, provider/model identifiers, input/output/total tokens, USD cost,
retry count, and terminal outcome. Operation names are fixed; tool/provider
identifiers are limited to 64 safe characters, model identifiers to 96, and a
process exports at most 64 distinct model values (later values become
`unknown`).
Everything else is excluded by construction: prompts, MCP arguments/results,
memory bodies, user quotes, credentials, paths, task logs, and SQLite event
summaries are never span attributes.

The local SQLite event ledger remains the source of truth. It retains only the
opaque trace linkage beside a task row, so its existing task-retention policy
also removes that linkage. Configure collector retention at the collector; no
trace payload is persisted locally. If traces do not arrive, first verify the
endpoint includes `/v1/traces`; then inspect collector connectivity. A full
queue intentionally drops its oldest pending spans rather than growing memory
or blocking the workflow.

- **`mp_dashboard(window_days=7)`** — one-call rollup of the whole
  system, read-only. Three sections: **stores** (threads by state,
  notes/dialog/distill/concepts counts, skills + claims by tier,
  extract-candidate and evolve queues, probe/task counts), **loops**
  (how many times each autonomous daemon fired in the window vs 30 days,
  plus last-fire age and 24h spend/tokens/mutation counts — the loop list is
  derived from the same source as `agent_status`, so it covers *every* daemon
  including the paid-spawn `dialectic_validate` / `evolve_apply` and the
  `thread_janitor`), and
  **outcomes** (what those loops actually produced — skills materialized,
  tier promotions, candidate accept-vs-reject rate, plus knowledge-store
  mutation counts: `lesson_append` (including patches) / `lesson_remove`,
  `curator_report_applied`, `roadmap_issue_applied`,
  `roadmap_issue_skipped`, `evolve_applied`, `dialectic_claim` /
  `dialectic_supersede`). A `curator_net_change
  added/removed/patched/net` line makes a loop silently shrinking the
  lessons store visible at a glance, and `curator_destructive_actions`
  breaks destructive curator passes down into snapshot, lesson prune,
  lesson patch/consolidate, and skill delete/patch counts for the window.
  Surfaces the gaps the point-tools can't: a loop firing constantly while
  its outcomes stay flat, or a queue backing up. Complements the per-loop
  `*_status` tools
  (`mp_health`, `spawn_budget_status`, `shadow_review_status`).
- **`db_compact()`** — one-shot maintenance: `VACUUM` the SQLite file and
  rebuild `dialog_fts` (mandatory after VACUUM — rowid renumbering).
  Single-flight; fails soft with a retry hint when the DB is busy.
- **`db_deduplicate_embeddings(dry_run=True)`** — report or remove redundant
  base-table embedding BLOBs only when a matching sqlite-vec row is confirmed.
  Rows without vec coverage keep their fallback copy; run `db_compact()` after
  applying to return the freed pages to the filesystem.
- **`shadow_review_status(snapshot_path="")`** — config, recent passes, and a
  per-loop **production-validation rollup** for the 24h and 7d windows: how
  often the daemon fired, the outcome mix (`no_window` / `too_short` /
  `spawned` / `deferred` / `error`), the **MATERIALIZED-vs-SKIP hit rate** of
  the evaluator children it spawned, the durable skill writes attributable to
  `write_origin='shadow_review'`, and the **total Claude-spawn time** spent —
  so you can tell whether the loop earns its Opus minutes or just emits SKIPs.
  Pass `snapshot_path` to also dump a markdown report for human review. The
  verdict is read from each child's captured log tail; logs aged out of the
  ephemeral task-log dir (or skipped past the read cap) are counted as
  `unknown` so the hit-rate denominator stays honest.
- **`agent_status(json_output=False, refresh=True)`** — autonomous learning
  loop status, shaped for UI clients. Shows every loop's enabled/running/ready
  state, last pass, backlog, and active spawned-child RSS; running child agents
  are included as detail rows in the JSON. Worker totals and loop activity cover
  all cached running tasks, even when the default 50-row detail list is shorter.
  `displayed_agent_count` and `omitted_agent_count` show how many rows are
  visible or left out; each loop's `running_agents` contains only displayed rows.
  The JSON also includes
  `github_budget` (GitHub remaining/reset or active cooldown for roadmap
  automation) and `recent_results` for useful completed loop tasks, which the
  macOS menu-bar app uses for notifications. The `tk-agent-status` console
  command and macOS menu-bar app use the same underlying snapshot.

[Back to Thread Keeper](../README.md#guides)
