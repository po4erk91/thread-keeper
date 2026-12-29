# Architecture (current state, May 2026)

thread-keeper is a local MCP server that holds working memory across Claude
conversations. The target client is **Claude Code** (CLI, VS Code extension);
Desktop also works through the same MCP protocol, but the primary environment
is Code, because only there are the jsonl transcripts and hooks.

One process per session, one SQLite store in WAL mode. Multiple windows can
read concurrently; SQLite still admits only one writer at a time, so writers
use short explicit transactions. One state file: `~/.threadkeeper/db.sqlite`.

## MCP SDK surface

ThreadKeeper requires MCP Python SDK 2.3 (`mcp>=2.3.0,<2.4`). The
stable Skills and durable Tasks extensions use the MCP 2026-07-28 extension surface, while the
same `MCPServer` instance continues to provide tool/resource/prompt
registration, annotations, output schemas, structured content, elicitation,
and stdio transport.

The dual-era runner also accepts the legacy `2025-11-25` initialize handshake
and the `2026-07-28` per-request envelope. Business tools are shared across
both paths. Modern static discovery catalogs advertise one-hour public cache
hints, sealed continuation state is bound to the caller and expires after five
minutes, and a caller- and stdio-connection-scoped replay ledger returns the
first terminal result for a repeated modern mutation rather than running it
twice. Each stdio server instance gets a fresh namespace; client software
metadata is not a unique running-client identity. Numeric and string JSON-RPC
IDs remain distinct. Durable retries use application workflow handles.

The release gate runs the pinned official MCP conformance requirement sets for
both protocol versions. `threadkeeper.conformance_server` is a test-only,
loopback Streamable HTTP entry point: it imports `threadkeeper.server` to use
the exact same `mcp` tool, resource, prompt, extension, and schema registry as
production stdio. It adds no production transport or test fixture handlers.
Version-specific expected-failure baselines document intentional differences
from the upstream `test_*` fixtures. The official runner rejects both a new
failure and a stale baseline entry, while real-stdio tests retain legacy
initialization, `server/discover`, per-request `_meta`, and replay coverage.

## Package map

```
threadkeeper/
├── _mcp.py            MCPServer singleton (shared @mcp.tool / .resource / .prompt registrar)
├── mcp_skills.py       stable Skills extension + canonical skill manifests (#336)
├── mcp_tasks.py        durable, authorization-bound headless spawn handles (#370)
├── server.py          entry point: import all tools/ → mcp.run() (stdio)
├── config.py          pydantic-settings Settings ← ~/.threadkeeper/.env (DB_PATH, …)
├── db.py              SCHEMA + user_version migrations + WAL-knobs + sqlite-vec loader
├── identity.py        per-process session + self-cid + daemon launchers
├── ingest.py          live ingest of jsonl transcripts + skill_usage backfill
├── verify_ingest.py   cross-CLI production verification — slot coverage + PASS/PARTIAL/FAIL verdict (issue #1)
├── eval/              offline learning-loop and model-upgrade replay harness
├── embeddings.py      pluggable backend (ONNX/fastembed default; ST fallback), cosine search
├── migrate_embeddings.py  CLI: stage, validate, and atomically activate vectors
├── helpers.py         ID generators, fmt_age, q-quoting, alive-pid check
├── elicitation.py     capability-gated MCP form confirmations (#26)
├── github_budget.py   shared gh API rate-limit/cooldown ledger
├── backup.py          tk-backup VACUUM INTO snapshot/restore command
├── semantic_bundle.py versioned, privacy-selective semantic bundle CLI
├── forget.py          targeted session/cid/thread/dialog erasure planner + CLI
├── action_outcomes.py  offline-only bounded action/recovery evaluation records
├── agent_status.py    structured loop/agent/recent-result status for UI clients
├── dashboard_app.py   sandboxed, display-only ui:// dashboard (#364)
├── brief.py           render_brief() / render_context() — main digest
├── egress.py          cross-provider memory egress policy (issue #74)
├── nudges.py          counter-driven memory_nudge / skill_hint / auto-review
├── review_prompts.py  MEMORY/SKILL/COMBINED/ANTI_CAPTURE for review-forks
├── process_health.py  orphan-detection (ppid + heartbeat; servers = `-m threadkeeper.server` argv)
├── menubar_app.py     macOS NSStatusItem app autoinstall/autolaunch
├── assets/macos-agent-status/
│                     Swift NSStatusItem source bundled in wheel/sdist
├── memory_guard.py    daemon: notify + SIGTERM when server RSS exceeds limits
├── auto_update.py     daemon: daily git/pip self-update + restart-on-update
├── skill_watcher.py   daemon: external edits to SKILL.md → patch_count++
├── skill_updater.py   daemon: twice-weekly installed skill update + mirror sync
├── link_health.py     read-only lesson/skill wikilink integrity scan
├── search_proxy.py    daemon: serves search_via_parent from slim children
├── spawn_budget.py    daemon: measures subtree RSS, admission control
├── shadow_review.py   daemon: periodically decides "is it worth materializing a skill"
└── tools/             @mcp.tool() — each file = group
    ├── threads.py     open/note/close/idle, brief, context, search, …
    ├── peers.py       broadcast/whisper/ask/respond/wait/inbox/live_status
    ├── spawn.py       spawn/tournament/tasks/task_logs/spawn_status/budget
    ├── agent_status.py autonomous loop status JSON/text for menu-bar app
    ├── skills.py      skill_manage/skill_record/skill_list/curator_run/review_thread
    ├── dialectic.py   claim/evidence/review/synthesis/supersede (tier + discount)
    ├── core_memory.py set/get/list/remove (Letta-tier RAM)
    ├── shadow_review.py shadow_review_run/status
    ├── process_health.py mp_health/mp_cleanup
    ├── memory_guard.py memory_guard_status/check
    ├── probes.py      register/run/record/reliability_for/weak_spots
    ├── distill.py     distill/vote/pending/export
    ├── extract.py     extract_recent/review/accept/reject candidates
    ├── candidate_reviewer.py candidate_review_run/status
    ├── memory_proposals.py memory_proposals/decide/verdict, proposal_review_run
    ├── curator.py     curator_review/status/restore
    ├── evolve_research.py evolve_research_handoff
    ├── lessons.py     lesson_append/list/get/neighbors/patch/remove/restore
    ├── concepts.py    register/list/expand/manage
    ├── graph.py       link/unlink/neighbors
    ├── correlation.py tag_signal/task_thread
    ├── pickup.py      pickup_candidates/claim/release
    ├── dialog.py      dialog_search/open_dialog_window/ingest
    ├── validate.py    validate_threads
    ├── forget.py      forget selective-erasure tool
    ├── style.py       style_set/verbatim_user
    ├── resources.py   @mcp.resource — memory://brief|context|dashboard|agent-status (#78)
    ├── prompts.py     @mcp.prompt — review_recent_threads/run_library_curation/audit_threadkeeper (#78)
    ├── invariants.py, missed_spawns.py, consolidate.py, session.py, …
```

Launch: `python -m threadkeeper.server`. Stdio-MCP, no ports. On macOS, the
entry point also best-effort installs and launches the loop-status menu-bar
app before `mcp.run()`; all subprocess output is captured so stdout remains
reserved for MCP frames. Source checkouts keep the Swift app at
`apps/macos-agent-status/`; packaged installs use the bundled copy under
`threadkeeper/assets/macos-agent-status/` and build from a scratch directory
under `~/.threadkeeper/tasks/`, so the widget does not depend on a repo clone or
writes inside `site-packages`. Installed bundles store a source fingerprint in
`Contents/Resources/threadkeeper-source.sha256`; missing or mismatched markers
force a rebuild even when file mtimes make an older helper look newer than the
packaged source. The menu-bar app uses AppKit `NSStatusItem` for an icon-only
status-bar item and a SwiftUI popover for the panel. It polls
`tk-agent-status --json` every two minutes off the main actor, receives loops
sorted by active state (`running` → `ready` → `idle` → `off`), shows Probe
backlog as due objective probes only, updates the idle chip / running gears
directly on the status button, keeps loop counts in the popover/tooltip, and
posts macOS notifications for named materialization events in `recent_results`.
Running agents, completed-task history, and failure notifications use the
persisted task role and the shared role-to-loop mapping. Custom roles remain
visible as children; prompt matching is a best-effort fallback only for legacy
rows without a role.
The shared notifier formatters resolve a skill heading or readable artifact
name; completed-task log summaries remain history-only. Child-log excerpts and
spawn error reasons in `recent_results` and `recent_failures` are sanitized
before the snapshot is returned: credential-shaped values and private home
paths become redaction markers, while owner-only raw logs remain available
through `task_logs`. Loop-event summaries are sanitized before the shared
status snapshot builds `last_summary` and the `work` fallback; stored events
remain unchanged for explicit diagnostic inspection. The native app retains up
to 200 notification payloads in its local preferences and imports its own delivered notifications through
`UNUserNotificationCenter`; the popover shows their full text with a copy
action. Its `--notification-history` diagnostic mode prints this history and
exits before creating the status controller or requesting permission. The
Python notifier separately journals sanitized title/body payloads as local
`notification` events with an event/task source before channel dispatch. Both
histories record attempts, not proof that macOS displayed a banner.
Skill and lesson notification toggles apply independently
to their respective write events. The
popover includes a power button that writes `THREADKEEPER_DISABLE_BG_DAEMONS`
to the same `.env` file and requests a ThreadKeeper restart, giving the widget
a one-click pause/resume path for autonomous loops. The
popover header gear opens a separate AppKit window
for editing `~/.threadkeeper/.env` (or `THREADKEEPER_ENV_FILE`). The SwiftUI
sidebar separates CLI Agents, LLM-backed Learning Loop Agents, deterministic
System Automation, Memory & Budgets, and Advanced raw editing. The app reads
`tk-agent-status --settings-catalog`: adapter-owned discovery supplies current
models, installed version, latest version from each vendor's official cloud
source, source timestamp/freshness, supported efforts, and honest fallback when
enumeration is unavailable. Version mismatches expose a confirmed Update button
backed by the allowlisted `tk-agent-status --update-cli` path; no shell string is
accepted from Swift. Python-owned
agent metadata supplies the nine spawn roles and their read/write impact, so
Swift does not carry a second drifting role list. Unknown raw keys, comments,
ordering, duplicate assignments, and preset raw text are preserved. Guided
controls are dropdown-only and render `_S` schedules as hours while retaining
seconds in `.env` for compatibility; non-catalog values are edited only in
Advanced `.env`. Guided and Advanced editing reconcile into one draft on every edit/navigation/save;
catalog refresh preserves that draft. Active `AGY` model aliases migrate to
canonical `ANTIGRAVITY`. Runtime chains come from Python rather than Swift
re-resolution: process overrides are explicit, an unpinned helper reports
`Active host CLI (fallback Claude)`, and draft values are labelled as a pending
preview. Codex retains per-model reasoning levels so effort choices follow the
selected model. Role effort keys remain canonical during cold catalog
hydration, and process override banners include both nested spawn variables and
the expanded `THREADKEEPER_SPAWN={...}` JSON form. Gemini Legacy keys are
retained only as visible unsupported warnings. Reload/preset actions guard
unsaved drafts, a reopened retained window does not reload over dirty state,
and agent-specific models outside the selected CLI catalog stay visible with a
provider-compatibility warning.
Foreground parent MCP sessions also start `auto_update.py` when
`THREADKEEPER_AUTO_UPDATE_INTERVAL_S>0` (86400 seconds by default). Each due pass
is single-flight across live servers, records `events.kind='auto_update_pass'`,
and applies the install-appropriate update path: clean git checkouts fetch and
fast-forward their tracked branch, then reinstall editable; package installs run
`pip install --upgrade` in the current interpreter environment only after the
latest PyPI release's non-yanked files pass the provenance gate. When that
interpreter has no pip (uv-created or pipx venvs), both installs run through
`uv pip install --python <interpreter>` if `uv` is available. That gate
queries PyPI JSON metadata plus the Integrity API, requires a Trusted Publisher
bundle for `po4erk91/thread-keeper` from `publish.yml` in environment `pypi`,
and checks the attested subject filename/SHA-256 against PyPI metadata before
`pip` is invoked. Missing provenance, mismatched publisher identity, or digest
mismatch returns `refused mode=pip ...` and records an `auto_update_pass` without
restarting. After a successful install, `THREADKEEPER_AUTO_UPDATE_SETUP` governs
the setup step: `check` (default) runs `thread-keeper-setup --dry-run`, records
`setup=checked status=unchanged` or `status=changes_pending`, and logs when the
dry-run would rewrite MCP registrations, hook wiring, or managed instruction
blocks; `apply` is standing consent to run the full setup writer; `skip` avoids
the setup subprocess. Successful updates optionally restart the current process
(`THREADKEEPER_AUTO_UPDATE_RESTART` default true), but only after setup
check/apply and a subprocess import smoke check both pass. An MCP server exits,
so its client reconnects to the new code. The daemon host re-executes itself
in place (`python -m threadkeeper.host`, same pid): it is the process that
supervises host respawns, so a plain exit left the machine without background
loops until a new session started, and the same pid keeps spawned children
attached to their parent. Install/setup/import failures are recorded on the `auto_update_pass`
event with `restart=suppressed`, and the already-running process stays alive on
its current in-memory code. Set `THREADKEEPER_AUTO_UPDATE_INTERVAL_S=0` to opt
out of the standing-consent update channel entirely; the provenance gate itself
is controlled by `THREADKEEPER_AUTO_UPDATE_VERIFY_PROVENANCE` for break-glass
mirrors.
The upstream publish path is gated before that provenance exists: after a
green test run on `main`, `release-tag.yml` tags the tested commit and
dispatches `publish.yml`, which accepts only a GitHub-verified signed
annotated `v*` tag or that workflow's own bot tag on an already-merged
`main` commit. It checks the README against the release notes before building.
The `pypi` environment uses Trusted Publishing with automatic upload.
The legacy monolith `server.py` at the repo root was removed in May 2026 — the
runtime is fully on the package.

## Storage layers

Source checkouts must prove they are clean and that HEAD is an ancestor of the
locally recorded `origin/main` before using shared storage. With unmerged,
modified, or unverifiable source, set both `THREADKEEPER_DB` to a disposable
path and `THREADKEEPER_ISOLATED_DB=1`. The guard runs before config import can
create directories, harden permissions, or migrate legacy data, and again at
connection and maintenance entry points. It compares resolved paths and file
identity against the default and configured `.env` targets. The isolation flag
is a user's declaration for paths whose shared status is not recorded there;
it cannot detect a shared path configured only in another process. Installed
packages and clean merged editable checkouts continue to work. A managed Evolve
checkout still cannot open its co-located database.


### Spawned-child memory capabilities

Schema v6 adds `child_memory_grants` and `memory_proposals` without rewriting
existing project/global/shared/unresolved scopes. Spawn reserves a grant with
the task before launch and passes a fresh bearer token to both visible and
headless children. Only its hash is stored. The server resolves access from the
persisted child identity/token pair; environment mode labels and public
`write_origin` arguments cannot elevate it. Missing or mismatched grants are
read-only. Nested spawns inherit the parent's namespace and cannot gain write
authority. Watchdog retries use the safe read-only default.

Public spawn accepts `read_only` or `propose`; `write` requires a private
in-process launcher capability. Curator evaluators and Evolve reviewer/applier
launchers hold it. Web researchers and checkers do not. The tool decorator
rejects durable mutations before handler side effects; proposal mode serializes
supported requests into the review queue instead. SQLite authorizers also
reject accepted-memory writes from read/propose connections, and lesson/skill
filesystem writers check the same capability. Operational signals and bounded,
parent-authorized report handoffs use their existing ownership checks.
The status tool and resource read the cached GitHub budget without schema
setup, including under read-only and proposal grants. A missing or older budget
schema yields an unknown budget; bootstrap and explicit writers own setup.
Registered read-only status surfaces use cached GitHub backlog counts rather
than refreshing them during a read.

Before reservation, Evolve assignments and Curator evaluation and verification
check their required tools against the child profile after parent intersection
and the applicable Claude or Codex grants. A missing capability returns
`required_tools_missing` with the catalog or adapter tool names; it does not
consume a Curator attempt. Operators can expose the named tools in the parent
and choose a compatible child profile before retrying. Continuations retain the
original requirements. Restricted research retains its separate handoff and
adapter isolation checks.

The proposal-review loop decides the queue (`memory_proposal_decide` does the
same for one proposal from a foreground session). Both go through
`decide_proposal`: it claims a pending proposal once, validates references
against its launch namespace, and runs the original tool validation. Status
moves through pending → applying → accepted/failed, or pending → rejected.
An application a dead process left open is closed as failed after 15 minutes;
it is never replayed, because a partial filesystem write may have landed.
New accepted artifacts remain observed, including
when they cite a trusted source; derivation links still support forgetting.
Existing immutable authority stamps retain their original provenance.

Restricted connections expose scoped SQL views for accepted-memory tables and
refuse unfiltered main-table reads. FTS, staged vectors, Python cosine fallback,
and vec0 payload queries also apply the child scope inside SQL before returning
candidates. Discovery profiles and provenance remain independent controls.
The process capability is an application boundary, not an operating-system
sandbox against direct filesystem/database access by arbitrary child code.

### Project namespaces and scopes

Every memory-bearing row has a `memory_scope` and, for project memory, a
path-free `project_id`. `project_scope.resolve_project_namespace()` fingerprints
the normalized Git remote, falling back to the repository's root commit; this
makes worktrees and ordinary directory moves resolve to the same namespace
without persisting a raw local path. `project`, `global`, and `shared` are
recallable scopes. `unresolved` is the migration quarantine and is never
automatically recalled.

Default retrieval predicates admit only the current `project` plus `global` and
`shared`. `search(cross_project=True)` and `dialog_search(cross_project=True)`
are visible overrides: each hit carries scope provenance and each call records
an audit event. Brief resources and the dialectic learning inputs use the same
default predicate.

Ingest classifies a transcript only when its adapter label exactly matches the
ingesting server's repository, so most dialog is stored `unresolved`. Hermes is
the exception: a personal agent whose chats belong to no repository, stored
`global` so that every client finds them. The
extract, shadow and candidate-review loops read their input through
`project_scope.learning_input_where()`: in the owner's server process it admits
every scope; in a spawned child it is the recall predicate with the child's
namespace cap. No loop can synthesize one project's private dialogs into another
project's memory: extract candidates keep their source row's scope,
`accept_candidate` materializes into that scope and deduplicates concepts only
within it, and the shadow and candidate reviewers otherwise write only global
skills and lessons through proposals. The v5 migration
records per-table project/global/shared/unresolved counts in
`project_scope_migration_report`; only task rows with still-resolvable working
directories are automatically backfilled, while ambiguous legacy rows fail
closed. `memory_scope_status()` exposes that report.

Provider egress is a separate category restriction. Dialogs retain their work
classification. Retrieval checks the category before candidate generation and
the LIKE fallback; personal verbatim and dialectic stores never supply context.

`retrieval_text` owns the deterministic SQL projection used by live index
triggers and staged document embeddings. `retrieval_documents` and its
external-content `retrieval_fts` index are local derived state. Notes use only
a thread in the same scope; dialog subjects use the first user turn in the
same source, session, project and scope. Subject edits, moves and erasure
refresh sibling projections. Evidence always reads the original source row.
The projection's `memory_id` is an expression over the source key, so each
source table carries an index on that expression; row triggers look their own
row up through it instead of scanning the table.
Document hashes reject vectors that predate a content or subject edit.
Lexical projections omit bookkeeping labels to preserve abstention. Contextual
vectors are separate from the body-only vectors used by duplicate detection;
a shared subject must not make two different facts look like duplicates.

The `text=context-v1` generation suffix versions this representation. Existing
stores keep their legacy FTS and vector generation during a resumable rebuild;
the existing validated activation and rollback pointer selects both readers.
Ingest drains an indexed dirty-document queue for new contextual writes.
Sync's ID migration removes dependent views before replacing source tables,
remaps vector IDs and rebuilds local document projections afterwards.

The database is `~/.threadkeeper/db.sqlite`. On POSIX systems, config startup
and `bootstrap_db()` best-effort harden the default store:
`~/.threadkeeper` is `0700`, while `db.sqlite`, SQLite `-wal`/`-shm`
sidecars, `~/.threadkeeper/.env`, and curator `REPORT-*.md` files are
`0600`. Logically six levels:

Backups use the `tk-backup` console command, not raw file copies. `tk-backup
create <dest.sqlite>` uses `VACUUM INTO` for the ordinary SQLite profile and
SQLCipher's online backup API for the encrypted profile, into a temporary
database beside the requested destination. It runs `PRAGMA integrity_check`,
then atomically moves the single-file result into place. Because the source is
a database connection, committed WAL frames are part of the snapshot even while
ingest, shadow-review, curator, dialectic, retention, or other writer loops
keep running. `tk-backup restore <backup.sqlite> --yes`
verifies the backup, copies it next to the target DB, removes stale target
`-wal`/`-shm` sidecars, atomically replaces the main file, removes sidecars
again, and re-runs integrity_check. Restore still requires stopping live
thread-keeper servers first; replacing a database under an open SQLite
connection can strand that process on the old unlinked file.

`tk-semantic-bundle` is a separate portability path. Its deterministic
canonical JSONL records carry source namespace/ID, SHA-256 hash, provenance,
authority, valid-time values, and tombstone or invalidation state. The default
bundle excludes raw dialog, task logs, and personal-memory records; each class
requires an explicit export option. Import is dry-run first, validates all
schema versions and hashes before writing, records source IDs in the local
namespace ledger, and treats a changed already-imported source record as a
deterministic conflict. The format is informed by the W3C AI Agent Memory and
IETF AIMEM bundle drafts, but is not a conformance implementation while those
drafts remain in motion.

### Encrypted storage profile

`THREADKEEPER_STORAGE_PROFILE=sqlite` is the dependency-free default. The
explicit `sqlcipher` profile is backed by `sqlcipher3-wheels` and uses the
platform secret store through `keyring`; the profile selection is config, but
the generated 256-bit database key is never configuration, environment, CLI
input, event, telemetry, or logging data. The `db` connection factory opens
SQLCipher only after retrieving and validating that key. A missing database is
not auto-created in this profile, which prevents a wrong/missing key from
creating a replacement store.

SQLCipher encrypts the primary file, WAL/rollback journal, and encrypted
backup/restore/migration staging files. Connections set `temp_store=MEMORY`
and `cipher_memory_security=ON`, so SQLite temporary structures are not placed
in plaintext files. `tk-storage init`, `integrity-check`, `rekey`,
`recover-rekey`, and `migrate` own lifecycle actions. Rekey places a second,
pending key only in the OS secret store before rotating; an interrupted rekey
fails closed until `recover-rekey` validates the old or pending key and repairs
the primary entry. Migration writes a separately validated destination and
leaves the source intact.

The boundary is deliberately narrow. Task logs, curator reports and trash,
exports, skills/lessons, source transcripts, identity sidecars, and sync
transport are outside this profile. Operators need full-disk encryption and
the documented retention/transport controls for those artifacts.

`bootstrap_db()` gates baseline schema setup and legacy column migrations with
SQLite `PRAGMA user_version`, once per process. Databases at the current
version skip the
historical `ALTER TABLE` list entirely; v0 databases acquire a
`BEGIN IMMEDIATE` writer transaction, create baseline tables/indexes, apply
legacy columns, run data backfills, then set `user_version` to the code's
`CURRENT_SCHEMA_VERSION`. A second process that waited on the writer lock
re-checks `user_version` before doing work, so only one process performs the
migration. Duplicate-column `ALTER TABLE` failures are the only swallowed
migration errors; any other `OperationalError` is logged and raised with the
version left unchanged for a retry. After the version gate, every bootstrap
replays `SCHEMA` and `ADDITIVE_RUNTIME_SCHEMA`. Both are `CREATE ... IF NOT
EXISTS` only (a test enforces this for `SCHEMA`), so a table added without a
version bump still reaches databases that are already current.

Steady-state access is split by intent:

- `read_db()` is a short-lived autocommit connection with
  `PRAGMA query_only=ON`; it never performs startup DDL or session heartbeat.
- `run_write(op, callback)` uses a fresh connection and `BEGIN IMMEDIATE`.
  Lock contention rolls back, closes, and retries the whole DB-only callback
  with bounded jitter; non-lock errors propagate immediately. Opening the
  connection is inside the retry too, because its setup PRAGMAs can hit the
  same transient lock.
- `get_db()` is the compatibility connection for legacy low-level paths. New
  retrieval code does not use it. Its connections are non-autocommit, so an
  uncommitted INSERT holds the single writer lock for every process. Each one
  is registered in a weak, observe-only registry with the call site that
  opened it; `legacy_connection_stats()` reports open connections, write
  holders and waiting connections. A holder has changed rows in its current
  transaction; a connection in a transaction without changes is waiting for
  the lock or failed to write, so it is a victim and is listed apart (the
  change count rebases on every commit and rollback). Failed writes on these
  connections roll back (`rollback_quietly`) instead of leaving the
  transaction open. Callers own each connection and must close it on every
  return and exception; closing also rolls back uncommitted changes.
  `lesson_get` and `lesson_list` follow this ownership rule while preserving
  their consultation and view commits. The daemon host samples it every heartbeat and logs any holder seen
  in one write transaction for 60s or more, `run_write` names in-process
  holders when its deadline runs out, and `mp_health` shows the answering
  process's counts (#293).

1. **threads + notes** — the main state machine of working memory.
   Thread = an open question; note = a move in it (`move`/`failed`/`insight`/`open_q`).
   `close_thread` records the outcome; `idle_thread` freezes it, and the next
   note automatically reactivates it. `claim_pickup` uses `threads.claimed_at`
   / `claimed_by_cid` as a 24h lease: stale claims are eligible again in
   `pickup_candidates`, and a spawned pickup child can release its parent's
   lease when it finishes.

2. **core_memory** — Letta-style RAM tier. High-priority lines that ALWAYS
   appear in the brief regardless of relevance. Flat key/priority/content;
   tier-policy (what to evict, how to promote/demote) is not yet implemented.

3. **dialog_messages + dialog_fts (+ dialog_vec)** — full conversation
   transcripts, pulled live from every adapter that exposes them: Claude Code
   and Codex JSONL, Copilot's session store, Hermes' session and task databases,
   and Antigravity's per-conversation SQLite files. Antigravity has no published schema: the adapter decodes only
   the protobuf fields for user input (step type 14) and the final model
   response (type 15), skips steps that are still generating, opens the file
   immutable when it is at rest and plain read-only only while agy's own
   `-wal`/`-shm` sidecars exist, and reports the `-wal` size through
   `transcript_stat()` so a live conversation is picked up before SQLite
   checkpoints it into the main file.
   Used by `peers()`, `brief()`, `search()`, `dialog_search()` and the
   shadow-review daemon. The retention pass can prune aged dialog rows;
   `dialog_fts` follows automatically (external-content FTS5,
   trigger-synced — schema v2), the vec sidecars are deleted in the same
   pass. Before new transcript content is written to `dialog_messages`
   (which the external-content `dialog_fts` indexes directly — no stored
   copy), embedded, or rebuilt into FTS, ingest masks common
   credential-shaped values such as authorization
   headers, bearer/OAuth tokens, AWS keys, `.npmrc` / `.netrc` credentials, and
   `*_TOKEN=` / `*_SECRET=` assignments. The redaction is default-on and can be
   disabled with `THREADKEEPER_REDACT_DIALOG_SECRETS=0` only for local debugging
   that intentionally trades away the durable secret-scrubbing guarantee.
   Before that scrub/embed/write pipeline, adapter-reported project/CWD values
   are matched against `THREADKEEPER_INGEST_DENY_GLOBS` plus the local
   `~/.threadkeeper/ingest_denylist.txt` (one path/glob per non-comment line).
   A match drops the normalized message before any dialog, FTS, vector, skill,
   or learning-loop input is created, while the file cursor advances normally.
   Literal paths cover descendants; `mp_dashboard()` exposes configured patterns
   and the cumulative skipped-message count. Existing data is intentionally not
   erased by configuration; use `forget` for the #104 post-hoc path.
   Targeted privacy erasure is handled by `forget(selector, dry_run=True)` /
   `tk-forget`: given a session/cid it deletes matching dialog rows and their
   FTS/vector mirrors, plus directly sourced notes, verbatim, dialectic,
   extract, task, signal, and session-sidecar records. It defaults to dry-run
   and reports lessons/skills that cite the purged source for manual re-review.
   The offline action/outcome prototype uses the same path: each record holds
   only normalized action/outcome metadata, opaque objective/source references,
   error fingerprints, sequence/recovery links, authority, provenance, and an
   expiry. It has no argument, output, transcript, path, or secret field.
   `tk-forget --selector-type objective <ref> --apply` removes the objective's
   events; source erasure removes source-linked events. Both invalidate linked
   candidate/lesson derivations. There is no live ingester or external export;
   `export_events()` is an allowlisted internal reducer for offline evaluation.

4. **events + cursors + presence + signals** — live channel: every mutating
   action writes an event, each session has a cursor, and `live_status()`
   counts `live=N` by cursor delta. Signals — broadcast/whisper/
   search_request/search_response between parallel windows. Event and signal
   pruning is owned by the retention daemon, not by read tools.

5. **skill_usage** — telemetry for mirrored Skill.md entries. Fields:
   `created_at`, `last_used_at`, `last_viewed_at`, `last_patched_at`, counters, `state`
   (active/stale/archived), `pinned`, `created_by_origin` (foreground vs
   background_review vs shadow_review), and `classification`
   (production/fixture, default production). Classification is additive on
   current-version databases; no existing rows are inferred to be fixtures.
   Agent-created skills set `created_at`
   directly through `skill_manage`; for skills first found by `skill_watcher`,
   it is the filesystem `st_birthtime` when available (macOS/Windows), falling
   back to `min(mtime, scan time)` on filesystems without a birth timestamp.
   `last_patched_at` remains the external-edit mtime. This is the input for the
   curator.

6. **lesson_usage** — telemetry for `lessons.md` slugs. Foreground and ordinary
   task `lesson_list` calls bump `view_count`; `lesson_get` bumps `use_count`.
   Live, server-authorized Curator evaluator/verifier reads are excluded. The
   curator uses `last_used_at` / `last_viewed_at` / pull counts for decay scoring.
   `pinned=1` and `tier='validated'` exclude a lesson from stale-compost
   recommendations.

7. **curator pass manifests + snapshots** — `curator_passes` records a pass
   ID, inventory fingerprint, expected batch count, audit path, timestamps,
   and endorsement. `curator_batches` records each report destination,
   dispatch attempt/task, terminal state, final report digest, and advisory
   apply state. A dispatch is never an endorsement: only every batch ending
   successfully with its exact final report provenance can endorse the
   fingerprint. Failed, timed-out, and resource-refused batches remain
   retryable while completed batches are not redispatched. Destructive passes
   also retain file archives under `<curator_reports_dir>/snapshots/<pass-id>/`;
   each contains `lessons.md`, copied in-scope skill dirs, `manifest.json`, and
   tombstones emitted by curator prune/delete tool calls. `curator_restore`
   restores a lesson or skill from that archive. Active, failed, and endorsed
   but unapplied current work keeps its recovery material. An endorsement
   records each replaced unapplied report in `curator_report_retirements` in
   the same transaction, separately from application. The schema upgrade
   backfills older endorsed passes; retirement records survive pass deletion.
   Terminal applied or retired passes use the workflow age/count policy,
   compacting frozen bodies before deleting owned reports, manifests,
   snapshots, and research handoffs.

8. **dialectic_claims + dialectic_evidence** — Honcho-style discrete user
   model. Claim with a domain, evidence support/contradict/clarifying, sm-ratio
   confidence; brief() renders medium+high grouped by domain.
   `dialectic_observations` is the capture buffer: `pending` rows are unclaimed
   backlog, `claimed_at`/`claimed_by_task` means a validator child owns the
   batch, and `processed` is terminal. Stale claims are requeued, bumping
   `requeue_count`; rows that hit the requeue cap are terminally skipped as
   poison rather than re-leased forever.

9. **memory_authority + memory_authority_roots + memory_derivations** — the
   write-time security provenance layer. Every new stamped artifact has an
   immutable authority class (`trusted` only for direct foreground/user input;
   otherwise `observed`), source principal, and source channel. A derived
   artifact copies every root and takes the minimum authority; records cannot
   be restamped by a later, more trusted writer. The roots table makes repeated
   messages from one principal one corroboration source, not many. The
   `memory_authorize_action` gate permits observed memory only after an
   independent trusted principal or explicit confirmation. `forget` traverses
   `memory_derivations`, marks all descendants invalid, and retrieval paths
   omit those artifacts while retaining the audit trail.

In addition: `probe_results`/`reliability`, `concepts`, `edges`,
`extract_candidates`, `distillates`/`votes`, `tasks` (spawned children:
`started_at`/`ended_at`/`duration_s`, `return_code`, RSS, and optional
`tokens_in`/`tokens_out`/`tokens_total`/`cost_usd` captured from CLI usage
trailers), `github_rate_budget` (per-account GitHub API remaining/reset and
cooldown state shared by roadmap automation), `shadow_review_pass` (as
event.kind). Ended `tasks` rows are
bounded by `consolidate()`: it retains rows protected by either
`THREADKEEPER_TASK_RETENTION_DAYS` (30 by default) or
`THREADKEEPER_TASK_RETENTION_COUNT` (1000 by default), never deletes live
`ended_at IS NULL` rows, and garbage-collects task spool files whose task row is
no longer retained.

## Verified lesson guards

`guard_rules` normalizes bounded tool/payload, command-prefix and file-glob
contracts. `lesson_guards` owns eligibility, revision checks, transient
preflight cases, source/runtime digests, lifecycle history and one-call escapes.
The additive registry tables are node-local policy state, not replicated memory.
Child connections cannot modify them even with durable-memory write access.

`memory_access.guard_tool` applies child capabilities first and then checks
active guards before entering a synchronous or asynchronous write handler.
Proposing children still queue data only; proposal review cannot use an owner
escape. A guard proposal is inert. Activation requires owner confirmation of
the verified revision. Escapes bind the normalized complete payload, session,
revision and expiry; all matching exemptions are consumed in one transaction.

Only the server's `mcp/before_tool` binding is supported. Native CLI hook
schemas are explicit unsupported cases. No guard action changes host settings
or executes a shell command. Digests bind proof to the exact lesson, normalized
contract and loaded guard implementation. A source/code change or corrupt
contract reports stale coverage; an unavailable registry refuses visibly.
Status is read-only, verification retains booleans and safe error codes rather
than payloads, and rollback preserves history and requires new proof.

## Identity and self-cid

The conversation identifier is `conversation_id` (stem from jsonl). Resolvers:

1. `THREADKEEPER_FORCE_CID` env — used by spawn() for children; sets the cid
   directly, without guessing.
2. **ppid walk** — recursively `ps -p $pid -o ppid,command`, looking for
   `claude … --resume/--session-id <uuid>` in one of 12 ancestors. Stable,
   doesn't flap; cached forever per-process.
3. Fallback: latest-mtime jsonl. Flaps when several windows are active in
   parallel.

`_session_id` is a different thing: per-process `s_{pid}_{hex}`, never reliable
as window-identity (a single MCP process can multiplex several Desktop
windows). The regression of the snapshot bug (`from identity import _session_id`
created a local None snapshot in 7 files) was closed in May 2026 — all callers
read via `identity._session_id` attr-access, pinned by the test
`test_brief_ctx_line_carries_live_session_id`.

## Background services

By default the elected host owns the background threads. Legacy deployments
can run them in the parent server process. See [schedules](BACKGROUND.md)
for built-in intervals, switches and conditions.

**Thread liveness and supervision.** Every evented daemon is registered with
its thread name, interval knob, and lazy starter. The starter keeps the live
`Thread` object rather than trusting its historical `_started` latch, so a
thread that exits can be started again. The daemon host's lightweight
supervisor (`THREADKEEPER_DAEMON_SUPERVISOR_INTERVAL_S`, default 30 s; `0`
disables it) persists one mutable `daemon_health` row per loop and emits a
`daemon_restarted` event when it revives one. This avoids a heartbeat event
stream while allowing thin MCP servers to report host-owned thread state. The
spawn-budget watchdog is enabled when its poll interval and either its RSS or
runtime limit are positive; the memory guard needs a positive poll interval and
at least one per-process or aggregate threshold. Both also require background
daemons to be allowed. Their status reports thread liveness, not pass staleness,
because they do not emit successful-pass events. Status reads never restart them.

The host starter coverage test requires every starter to be supervised or listed
as an intentional exclusion. Search proxy, skill and config watchers,
notifications, and sync use separate service/observer lifecycles; the supervisor
cannot supervise itself. Initial ingest is a one-shot startup operation, while
the ongoing ingester is supervised. These exclusions are recorded in
`host._SUPERVISION_EXCLUSIONS` and do not claim automatic recovery.

`agent_status` JSON, `mp_health()`, and `mp_dashboard()` expose each loop's
`thread_alive`, latest successful-pass age, and `ok` / `stale` / `dead` /
`disabled` verdict. A repeated `*_running` single-flight tick is not treated
as pass success, so an alive loop that never completes a pass becomes `stale`
after `THREADKEEPER_DAEMON_STALE_INTERVALS` (default 3) intervals. Stale is
observability only: the supervisor restarts dead threads, never a live child.

Agent status aggregates cached running-task counts and RSS by role separately
from its bounded detail query. Legacy rows without a saved role use only the
first 1,200 prompt characters for role detection. Loop activity and totals
cover all running tasks, while `agents` and each loop's `running_agents` contain
at most the selected detail rows. The snapshot reports displayed and omitted
row counts. This preserves existing status access boundaries; project-specific
task-content scope remains tracked in #513.

- **background_ingester** (`ingest._start_background_ingester`) — ticks every
  `INGEST_INTERVAL_S` (default 3 s), reads fresh jsonl chunks, tops up
  dialog_messages/_fts and backfills NULL-embeddings on notes.
- **retention** — ticks every `RETENTION_INTERVAL_S` (default 0/off). When
  enabled, prunes opted-in aged `dialog_messages`/`tasks`/`signals`/`events`/
  `probe_results`, keeps dialog FTS/vec mirrors consistent, and can run
  `VACUUM` plus `PRAGMA wal_checkpoint(TRUNCATE)`. The VACUUM follows the
  implicit-rowid safety protocol (dialog_messages/notes have TEXT primary
  keys, so VACUUM may renumber their rowids once deletions left gaps): the
  shadow/miner/extract rowid cursors are first rebased to created_at form
  (translated back to rowids on next read), then after the VACUUM the
  external-content `dialog_fts`/`notes_fts` indexes are rebuilt. The manual
  `db_compact` tool runs the same protocol.
- **search_proxy** — serves `search_via_parent` from slim children via
  signals (see below).
- **spawn_budget** — in foreground parent processes only, once per
  `SPAWN_BUDGET_POLL_S` (default 10 s) walks the subtree of each `running`
  task via `ps`, updates `tasks.rss_kb` and closes dead ones. Spawned children
  do not start their own budget polling daemon. The same sweep is the
  **wall-clock watchdog** (#80): a
  pid>0 child whose row outlives `SPAWN_MAX_RUNTIME_S` (1 h default; 0
  disables) first has its row closed with `return_code` 124, so the spawning
  loop's single-flight (`_running_*_children`) releases, and is then
  `SIGTERM`'d and `SIGKILL`'d after `SPAWN_KILL_GRACE_S`. It then immediately starts a capped
  continuation retry with the original assignment plus the previous
  task/cid/log pointers so the new child can inspect workspace state and resume
  instead of restarting blindly. (When the RSS budget is disabled but the
  watchdog is on, the daemon still runs.) Status surfaces observe only; the
  daemon alone enforces timeouts and retries.
- **memory_guard** — once per `MEMORY_GUARD_POLL_S` (default 30 s) scans
  all `threadkeeper.server` processes; warns above `MEMORY_GUARD_WARN_MB`
  and sends SIGTERM above `MEMORY_GUARD_KILL_MB` after logging/notifying.
  It also watches aggregate server RSS. Aggregate side effects are owned by a
  single live coordinator server so multiple open clients do not duplicate
  warn/reclaim/retire actions: above `MEMORY_GUARD_AGG_WARN_MB` it asks peer
  servers to unload embedding models/caches; under pressure it retires stale
  non-self servers whose parent is gone toward `MEMORY_GUARD_TARGET_SERVERS`.
  Parent-alive retirement is opt-in via `MEMORY_GUARD_RETIRE_LIVE`.
- **skill_watcher** — once per `SKILL_WATCH_INTERVAL_S` (default 5 s) walks
  the primary `~/.claude/skills/*/SKILL.md` root and bumps `last_patched_at`
  if the file was changed outside `skill_manage`. When first backfilling a
  row, it uses the file birth time where available, otherwise the mtime capped
  at scan time, so creation age and patch activity stay distinct.
- **skill_updater** — once per `SKILL_UPDATE_INTERVAL_S` (default 302400 s,
  twice weekly) runs single-flight across live MCP servers, imports the newest
  local installed skill copy from any configured CLI root into the primary
  `~/.claude/skills` root, mirrors successful updates back to every root, and
  updates GitHub-backed skills that carry `.threadkeeper-skill-source.json` or
  can be inferred from `THREADKEEPER_SKILL_UPDATE_SOURCES`. Replaced local
  skills are backed up under the state dir, and source-tracked local edits after
  the last upstream hash are skipped rather than overwritten. A primary copy
  that fails validation is never mirrored, and a skill whose primary copy was
  deleted or archived is not imported back from an older leftover copy: the
  leftovers are removed instead (`removed_strays`). A copy written after the
  removal counts as a new install and is imported.
  Source-tracked groups bypass local newest-copy sync: every replacement and
  mirror passes the upstream trust gate first. GitHub refs resolve once per
  repository/ref per pass, archives are fetched by full commit, and the archive
  prefix must match it. Source lock v2 retains the commit, whole-directory
  digest, explicit unsigned policy, locally configured signer, and last
  accepted verification result. `skill_provenance` verifies detached OMS file
  manifests through OpenSSF `model-signing`, with full-directory coverage and
  an exact certificate fingerprint or Sigstore identity/issuer. Downloaded
  locks, links, mismatches, and missing trust configuration fail closed before
  replacement. Local edits in either the primary or another consumer root
  prevent an overwrite. Verification counts use bounded result codes in
  `skill_update_pass`, without verifier output or private configuration. See
  [source lock format and recovery](SKILL_SOURCES.md).
- **config_watcher** (`config_watcher.start_config_watcher`) — once per
  `CONFIG_WATCH_INTERVAL_S` (default 2 s, 0 = off) stats **two** targets, each
  with its own mtime cursor (#2, generalized cross-CLI in #133):
  1. the **universal env-file** `~/.threadkeeper/.env` (`config._ENV_FILE`,
     overridable via `THREADKEEPER_ENV_FILE`). Every host's `Settings()` reads
     this file, so it is the one layer that hot-reloads config for all six
     registered clients — not just Claude. On change it calls `config.reload_settings()` with
     **no** `os.environ` mirroring: pydantic re-reads the file natively and
     real spawn-time env vars keep precedence (env var > `.env` > default), so
     there is no precedence inversion.
  2. the **host CLI's own env-block file**, resolved from the active-CLI
     identity (`identity.active_cli()`; Claude Code → `~/.claude/settings.json`).
     Its `env` block's threadkeeper-relevant keys (`THREADKEEPER_*` plus the
     unprefixed `CLAUDE_SKILLS_DIR`/`CLAUDE_PROJECTS_DIR`) are mirrored into
     `os.environ` (applying new values, dropping deleted ones) — **minus** any
     key a higher-priority scope pinned at spawn (detected at first sighting
     when `os.environ` disagrees with the file's value), so the lowest-priority
     user file never silently overrides a project/local/managed value (#133
     problem 1). CLIs whose env block is not a flat JSON map rely on target 1.

  `THREADKEEPER_CONFIG_WATCH_PATH` is an escape hatch / test seam: it pins ONE
  file (watched as a CLI-settings target) and disables the universal env-file
  target — legacy single-file mode. Either target's change calls
  `config.reload_settings()`, which re-instantiates `Settings`, re-publishes
  the UPPER_CASE module constants, and `_propagate`s each changed value into
  every loaded `threadkeeper.*` module that did `from .config import X` — which
  works because a function resolves a module-global name at call time, so the
  next daemon tick / tool call sees the new value with no restart (the issue-#2
  acceptance test: change the shadow interval, `shadow_review_status()` reflects
  it within ~1 s). A daemon whose interval crossed 0 → >0 is started here; the
  rest self-adjust (and `daemon_sleep` keeps a hot-disabled loop from
  busy-spinning on `time.sleep(0)`, and jitters every sleep by ±15% so
  concurrent MCP instances on one host don't fire their `ps`/notify work in
  lockstep — #86). Cold start records only a baseline (the env is already
  applied at spawn); a half-written file is skipped via the mtime-cursor +
  JSON-parse guard and retried. Manual trigger `config_reload()`; diagnostics
  `config_watch_status()` (reports both watched files). Embedding-backend /
  process-identity flags are intentionally not hot-reloaded.

Spawning daemons that enforce single-flight share one non-blocking
`helpers.single_flight_lock(name)` primitive around their local
check-running-then-spawn critical section. The `fcntl.flock` pidfile under
the DB directory closes the same-host TOCTOU window; the tasks-table
running-child check remains for stale-pid cleanup and status visibility. That
DB check is prompt-prefix-keyed (`prompt LIKE '<prefix>%'`), so each daemon's
prompt is built from the same prefix constant its detector uses; the
`test_single_flight_prompt_prefixes` consistency test fails if a prompt opening
drifts away from the detector.

Orthogonal to concurrency, **cadence** is persisted in the `daemon_state`
table (`daemon_state.claim_pass`): each scheduled tick claims its slot with
one atomic upsert keyed by loop name, so a freshly started MCP server does
not treat every interval daemon as overdue and refire it (pre-fix, every new
CLI session ran its own "overdue" curator/probe/shadow pass — the flock only
stops *concurrent* passes, not *frequent sequential* ones). Scheduled ticks
that lose the claim return `not_due`; manual / tool-invoked passes bypass
this `daemon_state` claim gate but still record the run, pushing the next
scheduled fire a full interval out. After a `not_due` tick the evolve
reviewer, curator, probe and proposal-reviewer loops sleep only until the
persisted cursor falls due (`helpers.seconds_until_due`), not a whole
interval, so a host restart or a tick that wakes a little early does not
delay a pass by up to one more interval.
Applies to shadow_review, curator,
candidate_reviewer, proposal_reviewer,
extract, dialectic miner/validator, probe, thread_janitor, and retention;
evolve reviewer/applier, skill_updater, and auto_update keep their own
pre-existing due gates.

The destructive/expensive curator and candidate-reviewer dispatchers also
consult their recorded pass high-water (`curator_pass` /
`candidate_review_pass`) before taking the single-flight lock, matching the
evolve reviewer/applier contract. A recent pass makes a fresh MCP server or
non-forced direct tool call return `not_due` and record that status without
moving the high-water forward; `force=True` bypasses this due gate.

- **shadow_review** — once per `SHADOW_REVIEW_INTERVAL_S` (default 0 = off),
  scans a dialog window and, if needed, spawns a slim-child evaluator behind
  `shadow-review.lock` plus the running shadow-child check. Lock-busy passes
  return `shadow_child_running ... (single-flight lock)` without advancing the
  dialog cursor, so the same useful window is retried after the active pass.
  Before catalog lookup and spawn, the same filter used by the MCP dry run
  consumes empty windows and windows where every user turn exactly matches a
  known acknowledgement, continuation prompt, or status check. The
  `low_signal reason=routine_user_turns` counter in shadow status and snapshots
  measures those skips. Unmatched turns, including short corrections, retain
  the existing minimum-size and age-based flush rules. The position follows
  local ingest order, so a newly ingested correction with an old transcript
  timestamp still enters the next window.
  Window collection reads eligible rows incrementally and closes its read cursor
  when finished or interrupted. The rendered prompt limit does not bound the
  allocation for an individual full message before filtering and truncation.
- **candidate_reviewer** — once per `CANDIDATE_REVIEW_INTERVAL_S` (default
  0 = off) reviews pending `extract_candidates` through one slim child with
  `propose` access. `accept_candidate` and `reject_candidate` are proposable;
  at the start of each pass the trusted loop applies pending rejections from
  candidate-reviewer children (`apply_reviewer_rejections`), while accepts,
  skills and lessons are decided by the proposal reviewer. The inventory skips
  candidates with an open disposition or a declined acceptance. The
  queue is machine-wide single-flight through the shared helper's
  `candidate-reviewer.lock` plus running-task detection, preventing multiple
  foreground MCP servers from spawning duplicate reviewers for the same
  pending candidates. New skill creation is also capped server-side in
  `skill_manage(action="create")` and in the proposal queue:
  `candidate_review`, `shadow_review`, and `background_review` children may
  create or propose at most `LEARNING_LOOP_SKILL_CREATE_LIMIT` skills in their
  own session, while foreground sessions bypass that autonomous-write cap. The last
  `candidate_review_pass` timestamp is also an interval high-water, so restarts
  inside the interval return `not_due`.
- **proposal_reviewer** — once per `PROPOSAL_REVIEW_INTERVAL_S` (default
  900; 0 = off) decides `memory_proposals`, so no proposal waits for a person.
  A pass runs behind `proposal-reviewer.lock` and (1) closes `applying` rows
  older than 15 minutes as failed, (2) writes the whole id into a pending
  source that is the start of exactly one `dialog_messages.uuid`
  (`complete_cut_sources`), (3) applies the verdicts of every ended verifier
  (`settle_finished_reviews`), (4) applies `reject_candidate` proposals
  without a verifier, and (5) launches one verifier unless one is running.
  `_spawn_proposal_verifier` is a server-owned launcher: the child is
  `read_only`, its tool allowlist and its `proposal-review` tool profile hold
  `memory_proposal_verdict` alone, Claude's native tools are cut to
  `ToolSearch`, and its
  grant carries origin `proposal_review`, which that tool requires from the
  token-verified `current_access()`. The prompt holds at most
  `PROPOSAL_REVIEW_BATCH_SIZE` proposals within 60 000 characters, each with
  host-built evidence (cited dialog message, target claim, current lesson or
  SKILL.md text, closest stored lesson) inside the observed-data fence. A
  verdict is an `events` row `memory_proposal_verdict` targeted
  `<child_cid>:<proposal_id>`; the host records the handed-over ids in a
  `proposal_review_batch` event on the task, and reads only verdicts written
  after it by that child for those ids, last one wins. `_decide` calls
  `decide_proposal(..., pin_project=True)`: the tool reruns under
  `reviewing_proposal(child_cid)` (proposer origin, observed authority) and
  `writing_for_project(proposal.project_id)`, so a project proposal keeps its
  project and one without a project stays `unresolved`. A proposal that a
  verifier with verdicts skipped twice is closed `failed`
  (`ERR no_verdict`). A verifier that ends with no verdict leaves its batch
  pending; the pass that sends it again ends
  `:: ERR verifier_left_proposals_undecided`, which the notifier surfaces.
  After three ended runs in a row without a verdict (`_silent_runs`) a
  non-forced pass reports `verifier_backoff` for six hours instead of
  launching. `accept_candidate` is shown with the candidate's stored text.
  The watchdog does not retry the verifier (`_SELF_RETRYING_ROLES`).
- **probe_daemon** — once per `PROBE_INTERVAL_S` (default 0 = off) grades
  finished probe answers, then spawns at most one due objective probe runner
  behind `probe-daemon.lock` plus the running probe-child check. A busy lock
  reports `probe_child_running ... (single-flight lock)` and never blocks a
  daemon tick. The child writes its answer to a file in the background
  workspace, the one directory a sandboxed child of any CLI may write.
- **dialectic_validator** — once per `DIALECTIC_VALIDATE_INTERVAL_S` (default
  0 = off) leases a concrete batch of `dialectic_observations` before building
  the validator prompt, then spawns one child behind `dialectic-validator.lock`
  plus the running validator-task check. Spawn failures release the just-claimed
  rows; parent crashes leave them under the normal stale-claim lease requeue.
  A validator child cannot mark observations itself, so the host settles the
  batch when the task ends: a clean exit marks every leased row processed
  (`batch_settled` pass event), a failed task requeues them. The miner and the
  validator read their input with the learning-loop scope predicate, so dialog
  and observations that ingest could not tie to a project are included.
  Every requeue (stale lease TTL or a failed child) increments the
  observation's `requeue_count`; once it reaches
  `THREADKEEPER_DIALECTIC_OBS_MAX_REQUEUES` (default 3, 0 = uncapped) the row is
  terminally skipped as poison (`poison_skip` pass event) instead of respawning
  a fresh child against the same unresolvable batch every interval.
- **model_router** — checks due passes hourly and reconciles a running pass
  every 30 seconds; starts a pass once per
  `MODEL_ROUTER_INTERVAL_S` (default 604800, weekly) or as soon as a role set to
  `auto` has no valid decision. The parent builds a fenced telemetry digest
  (`model_router_digest.py`) and spawns the router (`claude`/`opus`/`max` by
  default). It compares task effectiveness, cost and efficiency using prior
  task instructions and final transcript answers, failed and alternative-model
  runs, durations, input/output tokens, reported model IDs and recorded costs.
  Completed router attempts with successful exits supply dated CLI/model/effort
  access evidence, superseding older startup errors without claiming task quality.
  Recent failed router attempts include their parsed terminal error text, so
  current quota/transport limits are visible separately from model quality.
  `model_pricing.py` fetches fixed official Markdown sources in parallel for
  available CLIs: OpenAI API/Codex credits, Anthropic API/Claude alias rules,
  Copilot pricing and Antigravity quota/overage terms. Fetches have time and
  response-size limits and do not follow redirects. An atomic private JSON
  cache beside the database has a 24-hour TTL; fetch/layout failures preserve
  the last good data with an explicit stale status. Source URLs, timestamps,
  currencies and billing scopes accompany the fenced evidence. Pricing has
  reserved space in the prompt budget. The child compares effort from observed
  resource use and task results, without a fixed price multiplier; estimates
  never overwrite recorded spend. Missing results or rates remain unknown;
  execution success alone does not establish result quality. The
  child's `model-router` MCP profile exposes only `model_route_write`; a
  missing parent permission prevents the launch. That tool validates every
  decision against the model catalog and writes `model_routes` atomically.
  Claude router children have only native `ToolSearch` and the MCP writer;
  their prompt requires decisions from the prepared evidence rather than new
  filesystem, transcript or web investigations. Captured headless Claude
  launches use streaming JSON output so task logs show intermediate progress.
  A child that exits without a decision triggers one fallback run
  (`MODEL_ROUTER_FALLBACK_*`, default `codex`/`gpt-6.1-sol`/`xhigh`); two failures
  back off for 6 h. State lives in `model_router_passes`.
- **curator** — once per `CURATOR_INTERVAL_S` (default 259200 = three days)
  scans the full inventory locally and sends new or changed lessons and
  eligible skills for review. Besides prompt length and entry count, batches
  have a 125,000-byte budget for skill source/support files and full lesson
  bodies, including the lessons referenced by promotion clusters, with at most
  40 review entries per batch, counting every cluster member. An oversized
  individual entry stays alone rather than
  being truncated. Pinned skills and `[PROTECTED]` skills with no recorded use
  (`curator._skipped_by_review`) get no batch. A deterministic parent phase writes
  `AUDIT-<pass-id>.json` with
  per-consumer validation, link/resource checks, mirror integrity, normalized
  exact duplicates, repeated substantial paragraphs, and lexical semantic
  candidates. Source and mirror tree hashing streams through one reusable
  64 KiB buffer with unbuffered file reads; resource-content memory is fixed
  as individual files grow. Sorted relative UTF-8 paths retain the original
  4-byte path-length / path / 8-byte content-length / content framing,
  including binary and empty files. File and directory metadata inventories
  still scale with entry count. Hashing checks device/inode, mode, size, and
  nanosecond modification/change times before reading, on the open descriptor
  after reading, and across a final tree scan. Traversal/read failures, short
  reads, replacements, and observed tree changes return no digest. A failed
  source adds `source_integrity_incomplete`; comparisons without two complete
  hashes have status `integrity_incomplete` and add
  `mirror_integrity_incomplete`, never `in_sync`. These findings contain fixed
  labels rather than exception text, private paths, or resource contents.
  This detects observed changes during hashing, not changes after the final
  metadata check; it does not hold a filesystem snapshot or lock.
  Resource checks cover Markdown links and only unambiguous
  slash-containing inline-code paths that remain inside the skill directory;
  URLs, absolute or escaping paths, commands, frontmatter, headings, and
  fenced examples are excluded. Repeated-prose findings require a normalized
  paragraph of at least 160 characters to occur at least three times. This
  canonical manifest stays with the parent for completion, provenance, and
  cross-batch decisions.
  Before launch, the parent derives and hashes an `AUDIT-SLICE-…-batch-…`
  file for each frozen batch. An evaluator reads only that slice: its assigned
  skills and the relevant consumer, link, mirror, source, duplicate, and
  candidate findings. Schema 3 adds `lesson_audit`: each lesson has an exact
  SHA-256 of its parsed stored body (including its title and summary), a
  normalized body SHA-256, and the same content-addressed revision used by
  factual freshness checks (`slug`, body, timestamp, source, origin). Usage
  counters do not change that revision. Normalization v1 uses Unicode NFKC,
  case folding, and whitespace-joined word tokens. Safe provenance labels and
  hashes replace free-form lesson sources and unknown origins; no lesson body
  or lesson source path is copied. Stored creation/use/view times, protection,
  and tier remain available as evidence.
  Lesson records contain sorted outgoing wikilinks, unresolved targets against
  the lesson/skill inventory, and bidirectional lesson adjacency. Exact and
  normalized duplicate groups are sorted by hash and slug. Near-duplicate
  pairs use token-set Jaccard >= 0.8 with at least three shared tokens; the
  first 200 pairs sort by descending score then slug and require semantic
  review. No body excerpts or shared terms are copied into these candidates.
  Batch slice schema 2 includes only assigned lesson records (also promotion
  sources) and their related candidate groups. A batch with no skills gets its
  lesson evidence and a no-skills marker.
  Retries reuse the same slice and reject a missing, changed, or
  mismatched file. The web-free evaluator reads each full assigned skill,
  writes a numbered verdict, applies safe
  repairs/merges/deletes after the report, and revalidates each changed skill.
  Managed skills can get a [verification proposal](CURATOR_CALIPER.md) even
  when static checks pass. The authorized verifier builds scenarios from the
  recorded context or a use case inferred from the skill and runs them in
  isolation. A receipt binds the outcome to the source, cases, current skill
  bundle, and any tested replacement.
  Curator checks that binding again before applying an edit or standalone
  deletion. The pass stores synthetic cases, counts, and hashes. Transcripts
  and model output are discarded.
  The evaluator reports a usefulness score from 1 to 10 when its checks are
  complete, and the verifier updates it after testing or repair. For a
  rule-only retirement, the skill lock and lessons lock protect the exact
  rule and its retained lesson during deletion. A separate event preserves the
  score, reason, lesson, and recovery reference for `skill_deletion_log`.
  External research is a separate opt-in capability: when
  `THREADKEEPER_CURATOR_WEB_RESEARCH=1`, a Claude-only `curator_researcher`
  receives a deterministic public brief containing only fixed compatibility
  queries. Its narrow allowlist has `WebSearch`, `WebFetch`, and the one
  parent-authorized handoff writer — no local `Read`, lesson/concept/transcript
  tools, repository access, or general memory reads. The evaluator has no web
  tools and treats a verified handoff as fenced untrusted external data.
  Foreground, private, and unclassified entries remain offline and are counted
  by reason in `curator_pass` status telemetry without exposing their contents.
  The full inventory fingerprint includes skill bytes and mirrors. Identical
  manual calls return `unchanged_inventory`. Scheduled passes verify the last
  endorsed audit against its stored SHA-256 and compare lesson text by slug
  and skill contents by name, including the resource tree. For older audits
  without a tree hash, the scheduler compares resource names and checks file
  modification times against the start of that pass. Only new, changed or
  newly eligible entries enter batches. Concepts are manual-only. No changes
  means no research or review children. Each new audit retains the full
  frozen inventory, so unchanged entries remain known and edits during a
  review are picked up after it completes. Each batch prompt carries an
  explicit entry range and per-kind counts. Multi-batch runs write
  `REPORT-<pass>-batch-NNN-of-MMM.md` files. The durable pass manifest records
  every expected batch before launch, separates dispatch from completion, and
  retries only pending or failed batches. Each batch's rendered text and
  audit-slice hash are frozen in the manifest, so a pass resumes on exactly its
  own entries even after the live inventory changes. Resuming does not rebuild
  the full inventory; phase and report checks compare lesson revisions. A
  batch gets three launched attempts; spawn budget refusals (memory, tokens,
  cost) leave it pending without using one. A research, evaluator or verifier
  child whose last log line is a provider usage-limit notice gets its attempt
  back, and `curator_passes.usage_limit_until` stops the pass from launching
  for `CURATOR_USAGE_LIMIT_PAUSE_S` (30 minutes). A pass whose batch exhausts its
  attempts, or that is older than `max(6h, 2 × CURATOR_INTERVAL_S)`, is
  abandoned (`abandoned_at`, `abandon_reason`) rather than kept in fast-poll
  mode forever. When the spawn watchdog continues a timed-out batch child, the
  continuation inherits the pass ID and snapshot directory
  (`curator.curator_retry_env`) and the batch row follows the new task instead
  of failing and launching a duplicate. At most
  `CURATOR_MAX_CONCURRENT_BATCHES` (default 1) may be running from one pass;
  the normal spawn admission remains the atomic global RSS-budget gate. While
  unfinished work exists, the daemon reconciles and refills it every
  `CURATOR_BATCH_POLL_S` seconds (default 60), then returns to its normal
  interval after endorsement.
  A curator child records each rejected lesson merge through a structured
  `keep_both` verdict row (normalized pair of lesson slugs plus reason). The
  next inventory includes applicable verdict rows and the current
  bidirectional `[[wikilink]]` adjacency on each lesson line, so intentionally
  layered pairs do not require repeat full-body review.
  The last `curator_pass` timestamp is also an interval high-water, so restarts
  inside the interval return `not_due` before any snapshot or child spawn.
  Wake-ups also coalesce behind the shared helper's non-blocking
  `curator.lock` plus the running curator-task check, so multiple foreground
  servers do not re-read and spawn against the same snapshot.
  `curator_review_status()` exposes the last endorsed `inventory_sha256`, the
  current inventory hash, and expected/running/failed/complete/unapplied batch
  counts. The same counts are available on the Curator row of `agent_status`.
  Dispatch telemetry records total entries, batch count, compressed
  `batch_entries`, and max rendered batch chars.
  The parent supplies pass and snapshot context only as private, task-bound
  launch data; ordinary spawns strip stale inherited values. It records the
  task, child identity, pass, batch, role, origin, and exact report/research
  destination before launch. Writers require that binding, and a watchdog retry
  may restore only recorded launch data. The report writer records the final
  SHA-256 in `curator_report_provenance`; a file appearing in the report
  directory alone is therefore never trusted as Curator output. Frozen batch
  text names the canonical manifest schema and digest. Before evaluation,
  verification, and report writing, assigned lessons' current revisions are
  compared with their frozen revisions. Changes are surfaced as
  `lesson_revision_changes`; evaluators must DEFER affected entries. The
  report writer checks both saved audit hashes and stamps a `CURATOR_AUDIT`
  header containing the manifest version/digest, reviewed lesson revisions,
  and observed changes. Completion verifies this binding as well as report
  provenance. The frozen audit remains unchanged even after approved repairs;
  a later pass reviews the new revision. Legacy schema 1/2 skill-only manifests
  keep their existing slice/report contract. Unknown versions fail with an
  explicit `unsupported_curator_audit_version` error.
  Destructive lesson removals and skill deletes reserve from one atomic,
  pass-ID-scoped server-side budget before touching disk. The default
  `CURATOR_MAX_DESTRUCTIVE_PER_PASS=30` is shared across child batches and
  processes; the reservation event makes a cap refusal visible as
  `curator_destructive_cap status=HIT` in `mp_dashboard`. Recovery snapshots
  remain available. Foreground deletes bypass this autonomous-delete guard;
  advisory (`CURATOR_DESTRUCTIVE=0`) passes retain their read-only toolset and
  therefore make no capped delete calls.
- **evolve_reviewer** (`evolve_daemon.start_evolve_daemon`) — checks for review
  inputs every `EVOLVE_REVIEW_INTERVAL_S` (default 0 = off). It reviews
  thread-keeper for system failures, token waste, retained resources, security
  risks and broken handoffs, in that order. After a successful audit, the next
  cycle starts when the remote base revision, pending legacy suggestions, or
  selected local operational evidence changes. An unchanged check records
  `unchanged_inputs` and consumes only the polling slot. The parent runs all five local checks in
  `evolve_checks.audit_snapshot` and sends only counts under fixed keys. A
  failed query reports unavailable evidence. The issue tool requires a
  verdict for each check from the reviewer. It appends priority metadata
  after deduplication so changes in priority do not create new issues.
  The exit recorder checks the final report independently of the process
  exit code. A valid report marks the prelaunch inputs complete in a
  node-local checkpoint that survives process restarts and telemetry
  retention. Missing or invalid reports emit `evolve_audit_incomplete` and
  keep the audit eligible for a short retry. It may update `docs/ROADMAP.md` through a PR and create/update GitHub issues with
  acceptance criteria and research sources. It does not implement roadmap issues.
  To avoid completing the lethal trifecta (private data + untrusted web content +
  exfiltration) in one child (#79), the pass is **split across two alternating
  phases**, chosen by the last recorded spawn phase: (1) a **research** child
  (`permission_mode="dontAsk"`, web tools, a fixed bounded public overview,
  and the checked handoff — no local file or memory readers, `Bash`, generic
  `Write`, peer-message tools, `bypassPermissions`, or `gh`)
  that submits external findings through `evolve_research_handoff`; then (2)
  an **audit** child (`bypassPermissions` +
  `Bash,Edit,Write` but **no** `WebSearch`/`WebFetch`) that audits the repo and
  does the GitHub/ROADMAP writes, consuming the digest inside an explicit
  `<<<EVOLVE_RESEARCH_DATA … EVOLVE_RESEARCH_DATA` fence it must treat as data.
  GitHub issue creation takes a nonblocking file lock scoped to the local store
  before checking history and holds it through publication and ledger recording.
  Overlapping calls return `ERR issue_create_busy retry` and may retry after the
  owner finishes; unrelated candidates can then proceed. The lock covers all
  repositories sharing the ledger and does not coordinate independent stores on
  different machines. Network calls run outside SQLite write transactions.
  Evolve and Curator polling and dispatch release owned database connections
  on return or error, and eligibility checks close before daemon sleep.
  GitHub issue creation goes through `evolve_issue_create(...)`: it fetches a
  paginated oldest-first REST issue listing with `state=all`, includes closed
  `not_planned` issues in the duplicate/rejected set, compares candidates
  against the local `evolve_issues` fingerprint ledger, and records duplicate
  skips as telemetry before any `gh issue create` call. Nonempty titles are
  compared after case, punctuation, and whitespace normalization before
  fingerprint or body similarity, across history, ledger, and same-pass
  candidates. Ledger rows hold a
  title only and are matched title to title; matching a whole issue text
  against them refused new work as a duplicate of an unrelated old title.
  Same-pass duplicates
  hit the ledger after the first file, so repeated candidates file once. Before
  an issue-creating audit is dispatched, the parent also counts open,
  not-yet-applied issues carrying the deliberate `roadmap` label with a
  paginated REST read. Unlabelled issues do not apply pressure; roadmap issues
  with applier skip labels or untrusted authors still do, because those gates
  only control autonomous pickup. At
  `THREADKEEPER_EVOLVE_REVIEW_BACKLOG_MAX` (default 25; `0` disables it), it
  records `backlog_saturated open=<n> cap=<max>` and withholds the audit.
  This gate applies only to the privileged audit phase, not read-only research.
  Before that child can create a roadmap-doc PR, the parent also checks open PRs for
  automation-owned changes touching `docs/ROADMAP.md` and embeds the result in
  the audit prompt. Existing roadmap-doc PRs are appended to or skipped; new
  ones use/reuse the deterministic daily `docs/roadmap-audit-YYYY-MM-DD` branch
  and carry a PR-body marker for future passes.
  Both phase prompts open with the same `"You are an EVOLVE REVIEWER"` line, so
  the running-child check and shadow/extract exclusion cover both; dispatch is
  serialized by `evolve-reviewer.lock`. A full research → audit cycle spans two
  due passes. Only a parsed successful task launch consumes the review slot:
  returned or raised research/audit launch failures, plus other no-spawn
  outcomes (dirty checkout, running child, repo errors), keep the previous
  cursor in `events.target`, collapse consecutive same-class rows janitor-style,
  and retry on a short (~1h) cadence. A research handoff authorized before an
  unsuccessful launch is terminally marked failed, so the audit cannot consume
  it. The research/audit alternation state is read from the latest actually
  `spawned` pass row directly, so accumulated skip rows can never bury it.
- **evolve_applier** (`evolve_applier.start_evolve_applier_daemon`) — once per
  `EVOLVE_APPLY_INTERVAL_S` (default 0 = off) first fetches open GitHub PRs via
  `gh pr list --json mergeStateStatus,mergeable,headRefOid,author,...` and
  accepts only PRs authored by the account `gh` acts as (`gh api user`, cached
  per auth context for an hour) that are in the same repository and have
  durable automation ownership. Ownership is a generated applier/reviewer
  branch or a standalone applier/reviewer body marker. Missing repository data,
  forks, manual branches, and conflicting signals stay visible as `wait` and
  are never changed. Each eligible PR is classified (`_pr_landing_action`):
  `repair` for a conflicted applier PR, `update` for `BEHIND`, `fix` for an
  applier branch whose finished `statusCheckRollup` holds a red check run or
  commit status, `ready` for an applier draft whose checks are all green,
  `merge` for `CLEAN` / `HAS_HOOKS`, and `wait` for everything else (checks
  still running, `UNKNOWN`, another base, reviewer conflicts, or
  `EVOLVE_AUTOLAND=0`). This sweep is a hard preflight before new work: if
  PR state or the `gh` account cannot be read, the pass records
  `conflicted_pr_fetch_error` and does not pick a fresh roadmap issue, Curator
  report, or promoted evolve suggestion. Fork PRs are never fed to the
  privileged repair child. **Landing** (`_land_applier_prs`, parent only, no
  child): squash-merge the oldest `merge` PR through `PUT /pulls/{n}/merge`
  with `sha=<headRefOid>`, so a head pushed after the green read is refused,
  then delete its same-repository head branch (never a fork's, never the
  base); then mark the oldest `ready` draft ready (`gh pr ready`); then call
  `PUT /pulls/{n}/update-branch` with `expected_head_sha` on the oldest PR that
  is behind (including green PRs that the merge just made behind). Strict branch
  protection allows one merge per base commit, so one merge and one update per
  sweep avoid CI runs the next merge would invalidate. Each attempt records an
  `evolve_pr_landing` event; the shared GitHub budget cooldown stops the sweep.
  Between due passes the daemon wakes every `EVOLVE_LANDING_POLL_S` (15 min) and
  runs only `run_evolve_landing_pass()`, which skips while any reviewer/applier
  git writer runs. **One applier PR at a time:** while any applier PR is open
  (`_open_applier_prs`), the pass starts no new work and moves the oldest one
  that does not wait for a human (`_next_applier_pr`) one step: a `repair` PR
  gets the conflict-repair child (check out the existing PR branch, merge the
  current base, resolve, run the full suite, push the same branch); a `fix` PR
  is first updated onto the newest base through `update-branch`, and only when
  GitHub says it is already up to date (or refuses the update) does a fix child
  start (`PR_CHECK_REPAIR_PROMPT`: read the failing job logs, re-run a job that
  failed outside the code or fix the cause, merge the base, run the full suite,
  push the same branch). Children never merge; the landing sweep lands the PR
  once GitHub reports it green. Each started child records an
  `evolve_pr_repair_attempt` event; after `PR_REPAIR_MAX_ATTEMPTS` (3) a PR
  waits for a human and the next open applier PR moves ahead. Otherwise the
  pass records `waiting_on_open_prs n=… next=#… <action>` (an empty pass), or
  `ERR applier_prs_need_human=…` (a transient blocker that the notifier
  reports) when every open applier PR waits for a human. The landing sweep
  runs the full pass at once when the next PR needs a child, or when the last
  pass waited on open PRs and none is left.
  When no applier PR is open, it fetches open GitHub issues via the
  REST API (`gh api repos/{owner}/{repo}/issues` — needed because `gh issue
  list --json` cannot return `author_association`; pull requests in the
  response are filtered out). The fetch is explicit `--include --paginate`,
  `sort=created&direction=asc`, so the subsequent local priority
  (approved `roadmap` issues by category, impact and then issue number) applies across
  the open backlog rather than only the newest page. A generous local candidate
  window is retained as a runaway guard; if exceeded, a warning logs the number
  of open issues outside the window. Each pass reuses that one candidate
  snapshot for dispatch, then reads claim comments lazily only for candidates
  it actually tries (normally the selected issue's initial claim check and
  post-claim race check). This avoids a second open-issue fetch and a
  per-backlog-item claim-comment fan-out before the applier spawns one
  `evolve_applier` child to implement exactly one issue.
  **Shared GitHub budget (#38):** parent `gh` calls and the privileged child
  PATH `gh` wrapper consult `github_rate_budget` before every request. Included
  REST headers update `X-RateLimit-Remaining` / `X-RateLimit-Reset`; primary
  403s cool down until reset (bounded to one hour), and secondary-limit or
  `Retry-After` responses create a bounded exponential cooldown. While the
  cooldown is active, foreground status commands, reviewer/applier daemons, and
  spawned shell `gh` calls fail fast instead of independently retrying the same
  account quota. `agent_status` / `tk-agent-status` and
  `evolve_apply_status()` expose the current remaining count or cooldown window.
  **Implementation approval (#462):** Automatic issue pickup requires the
  `roadmap` label as well as author trust. An ordinary open issue remains a
  tracking item; no migration adds labels. Exact-number selection bypasses
  approval and trust only for that issue, but skip labels still win. Status
  reports missing approval separately from untrusted authors and skip labels.
  A successful pass with only unapproved or untrusted issues consumes the
  normal apply interval, without scheduling a transient retry. Failures still
  preserve the previous cursor and use the bounded retry cadence.
  The reviewer backlog predicate still counts open, unapplied `roadmap` issues
  regardless of author trust or skip labels; it measures backlog pressure, not
  whether the applier may start work.
  **Author-trust gate (#63):** the repo is public, so any account can open an
  issue whose body is injected into the permission-bypassing child. Autonomous
  pickup is therefore limited to issues whose `authorAssociation` is in
  `EVOLVE_TRUSTED_AUTHOR_ASSOCIATIONS` (default `OWNER,MEMBER,COLLABORATOR`) or
  that carry a maintainer-applied label in `EVOLVE_TRUST_LABELS` (empty by
  default; only collaborators can label a public repo, so a trust label is
  itself an endorsement). Untrusted issues are skipped until promoted; naming
  the exact number (`evolve_apply_roadmap_issue(issue_number=N)`) bypasses the
  gate as explicit human promotion. This removes the untrusted input at the
  boundary and complements the in-prompt data-fencing of #22/#76.
  **Skip-label gate (#50):** before claim/spawn work, `_open_roadmap_issues()`
  also excludes issues whose labels match `EVOLVE_APPLY_SKIP_LABELS` (default
  `blocked,needs-design,wontfix,question,discussion,help wanted`). These are
  human-gated backlog items: blocked, discussion/design, rejected, or reserved
  for contributors rather than an unsupervised `bypassPermissions` child. Queue
  mode records `roadmap_issue_skipped` telemetry and continues with clean
  candidates; exact mode returns `skipped: label X` for the named issue instead
  of switching tasks. The skip count/reasons show in `evolve_apply_status()`;
  `mp_dashboard()` counts the skip outcome.
  Before spawning, the parent runs five multi-host conflict guards in order: (1) skip
  if an active `<!-- thread-keeper:evolve-applier-claim -->` comment from a
  trusted repository association (`OWNER`, `MEMBER`, or `COLLABORATOR` by
  default) or a login in `EVOLVE_CLAIM_AUTOMATION_ACTORS` already exists;
  untrusted or metadata-free marker comments are advisory text only; (2) skip if
  `gh pr list --search "in:body Closes #N"` shows an open
  PR already closing the issue; (3) post the parent's own claim comment (body
  carries only an opaque per-host token — `sha1(hostname)[:6]` — never raw
  hostname/PID/git-rev, which stay in the local `roadmap_issue_claim_host`
  event for triage); (4) wait
  `ROADMAP_CLAIM_RACE_WINDOW_S` (default 3s), re-fetch authenticated claims, and delete the
  parent's own claim when a competing host got there first (earliest
  `createdAt` wins); (5) on `spawn()` failure, retract the just-posted claim
  so the next pass can retry immediately. Claims expire after 24 hours as a
  fallback so crashed workers do not block issues forever; the implementer
  branch carries a 6-char hostname-hash suffix so two hosts past the claim
  check do not collide on `git push`. **Poison-issue backoff + dead-letter
  (#82):** each spawn records a `roadmap_issue_attempt` event, so an issue
  whose child keeps aborting without a PR is not retried every ~24h forever.
  An escalating cooldown — `ROADMAP_ISSUE_BACKOFF_BASE_S * 2^(attempts-1)`,
  default base 2 days so it exceeds the 24h claim TTL — defers re-selection,
  and after `ROADMAP_ISSUE_MAX_ATTEMPTS` (default 3) the issue is
  **dead-lettered**: a `blocked` label and a one-time summary comment are
  applied (composes with the #50 skip-label gate) and it drops out of the
  auto-drain until a human intervenes. A `roadmap_issue_dead_letter` event is
  the authoritative idempotent marker; the label/comment are best-effort
  signals. When the repository has no `blocked` label yet, the applier creates
  it once and retries; the comment says whether the label was applied. A successful child writes `roadmap_issue_applied` (checked first
  everywhere), so only genuinely-failing issues accrue attempts. An exact
  `evolve_apply_roadmap_issue(issue_number=N)` override bypasses the cooldown
  and the cap, but the default skip-label gate still refuses the `blocked`
  label until it is removed or reconfigured; per-issue attempt counts/states
  surface in `evolve_apply_status()` and stuck/dead-letter counts in
  `mp_dashboard()`. In queue mode, issue-local dispatch
  failures advance to the next issue; exact
  `evolve_apply_roadmap_issue(issue_number=N)` calls report the specific
  failure instead of switching tasks. The PR body must include `Closes #N`;
  after `gh pr create` prints a real URL, the child calls
  `evolve_mark_roadmap_issue_applied(issue_number, pr_url)` so the daemon does
  not pick it again while human review/merge is pending.
  **Applied-marker reconciliation (#51):** before honoring that marker for an
  open issue, `_open_roadmap_issues()` checks the recorded applier PR state via
  `gh pr list --state all`. Open PRs and merged PRs keep the issue suppressed;
  a closed-unmerged PR records `roadmap_issue_requeued`, supersedes the marker,
  and lets the issue pass through the existing retry backoff/dead-letter gates.
  **Issue/body safety (#22):** the issue body and legacy evolve suggestions are
  embedded only inside explicit data fences, and privileged evolve children get
  a PATH-prepended
  `gh` wrapper. For `gh issue` and `gh pr` commands that publish text (create,
  comment, edit, review, close, merge) and for `gh api`, the wrapper redacts
  `/Users/<name>/...` and `/home/<name>/...` paths plus common token shapes
  from every argument and from body files (a piped body included) before the
  real GitHub CLI receives them, refusing if a known unsafe pattern remains. Parent-authored claim/dead-letter comments use
  the same scrubber before spawning `gh`. If no issue is pending,
  it falls back to every complete, unapplied Curator report from the newest
  endorsed pass, excluding durable retirement records, whose current SHA-256
  matches a `curator_report_provenance` event, then to the oldest promoted +
  unapplied legacy `evolve_format` suggestion. Curator report apply
  uses memory MCP tools only (`lesson_append`, `lesson_patch`, `lesson_remove`,
  `skill_manage`)
  and records `curator_report_applied` only after the child supplies the same
  verified hash; no code edit or PR. Legacy code-evolve apply still opens a PR
  and calls `evolve_mark_applied(evolve_id, pr_url)`.
  Machine-wide single-flight uses `evolve-applier.lock` plus the `"You are an
  EVOLVE APPLIER"` prompt prefix. Automatic apply passes respect the configured
  interval to avoid duplicate issue workers across foreground server startups;
  manual apply tools still dispatch immediately. Like the reviewer contract
  above, an applier pass consumes that interval only after a child actually
  launches or after a complete empty-queue check. A busy lock, managed-checkout
  provisioning error, PR/issue/claim/race fetch failure, or raised/returned
  spawn refusal preserves the cursor, records only the leading instance of a
  consecutive blocker class, and retries on a bounded short (~1h) cadence.
  `evolve_apply_status()` separates the latest attempt from the latest
  successful dispatch and reports a pending retry time. If no roadmap issue is
  startable, the pass falls back to Curator reports and then legacy promoted
  `evolve_format` suggestions. Both the reviewer and the code/PR applier paths
  operate on a real git checkout, resolved by `_ensure_repo_ready()` in this
  order: (1) an explicit `EVOLVE_REPO_ROOT` (`THREADKEEPER_EVOLVE_REPO_ROOT`);
  (2) by default, a dedicated **managed checkout** under the DB dir
  (`~/.threadkeeper/evolve-repo`), **auto-cloned on first use** from the
  HTTPS `github.com` allowlist and checked out at the immutable
  `EVOLVE_REPO_COMMIT` pin (the configured branch only retrieves that commit),
  then given its own `.venv` with the `[semantic,dev]` extras so the children
  can branch, run the suite, and open PRs; (3) only when auto-clone is disabled does
  the package's parent dir (when it carries a `.git` entry — the
  editable-from-checkout `install.sh`) serve as an in-place fallback. The
  managed checkout is the default even for editable installs on purpose: the
  loops get a clean origin-tracking base without touching the user's own
  checkout, and the shared spawn path then gives every child its own task
  worktree (#164). Set `THREADKEEPER_EVOLVE_AUTO_CLONE=0` to disable
  provisioning and keep the pre-isolation in-place behaviour on an editable
  install; on a non-checkout install with auto-clone off the loops report
  `ERR evolve_repo_unavailable=<path>` until an explicit `EVOLVE_REPO_ROOT` is
  provided. An explicit override that is not itself a checkout is never
  auto-cloned into and reports `ERR repo_root_not_git`. The disposable managed
  checkout is refreshed before every code-producing pass: after the
  no-live-writer check, the parent archives and recovers eligible orphaned
  tracked WIP, fetches the configured branch, and checks out
  `EVOLVE_REPO_COMMIT`, rejecting a missing or mismatched pin before any
  virtualenv install or test can execute it. `EVOLVE_REPO_URL`,
  `EVOLVE_REPO_BRANCH`, and `EVOLVE_REPO_COMMIT` are restart-only: hot-config
  reload logs and ignores changes to them. The managed clone runs remote build
  and test code, so shared or multi-user hosts should disable auto-clone unless
  that explicit execution trust boundary is acceptable. Explicit checkout
  roots are never refreshed or reset. Before clone or heavyweight
  `[semantic,dev]` virtualenv creation, a 5 GiB free-space reserve is checked
  (`EVOLVE_REPO_MIN_FREE_BYTES=0` disables it); `mp_dashboard()` reports
  managed repo/venv/total/free-disk sizes, and
  `evolve_prune_managed_venv(confirm=True)` removes only the default managed
  `.venv` for explicit disk reclamation. Provisioning is serialized by
  `evolve-repo-provision.lock`, but acquisition waits at most
  `EVOLVE_REPO_PROVISION_LOCK_TIMEOUT_S` (default 5 seconds) before returning
  a retryable in-progress error. Curator report apply needs no git tree and
  runs regardless.

  Before the privileged reviewer audit or any code/PR applier child is spawned,
  the parent enforces local git safety on that checkout: `git status
  --porcelain --untracked-files=no` must be empty (`skipped_dirty_worktree
  mode=git` is recorded on `events.kind='evolve_git_safety'` when tracked WIP is
  present), and no other PR-producing evolve reviewer/applier task may already
  be running. In the default managed checkout, both refresh and the spawn gate
  inventory non-ignored untracked files with NUL-delimited `git ls-files`, copy
  them into an owner-only `evolve-recovery/untracked-*` directory, then remove
  the originals. All copies must succeed before any source is removed; errors
  block refresh/dispatch. This keeps orphaned tests out of the next PR suite
  while preserving unfinished work. Ignored runtime files and explicit operator
  checkouts are untouched. Applier prompts fetch the base and
  prepare or resume their deterministic local/remote feature branch before any
  reading or editing, then rebase it on the freshly fetched
  `origin/<EVOLVE_REPO_BRANCH>` tip and re-sync the managed venv to that
  branch's dependencies. `EVOLVE_REPO_COMMIT` gates only provisioning and the
  parked checkout, never the branch base: a frozen base cut every applier PR
  from one stale commit, so each was born conflicted with `main`. This makes
  retries validate previous branch work instead of colliding with a stale local
  branch after editing the base.
  Reviewer roadmap-doc prompts additionally reuse the daily
  `docs/roadmap-audit-YYYY-MM-DD` branch or an existing open roadmap-doc PR
  branch so repeated audits do not collide. The running-writer check precedes
  dirty-state recovery so active child WIP is never discarded.
  For the default auto-managed checkout only, an in-progress merge on an
  applier-owned branch is treated as recoverable when GitHub proves the exact
  PR is open or merged. The parent fetches the configured base and archives the
  tracked diff as an owner-only (`0600`) recovery patch. An open PR merge is
  explicitly aborted so the normal conflict-repair sweep can retry that same
  PR from its remote branch; an already-merged PR's local merge is hard-reset
  as stale. Both paths switch the disposable checkout to the configured pinned
  commit. Unknown/closed-unmerged PR state and explicit
  operator checkouts remain fail-closed with `skipped_dirty_worktree`. Plain
  uncommitted WIP (no merge in progress) on an
  applier-owned branch of the managed checkout — the leftovers of a killed
  implementer child — is likewise auto-recovered: with no PR-producing child
  running and the branch's PR state readable (any state, including none), the
  tracked diff is archived as `evolve-recovery/abandoned-wip-*.patch` and the
  checkout is reset to the pinned base. Plain abandoned WIP on the configured
  base branch is also recoverable in the disposable managed checkout because a
  pre-fix child could edit there before its late feature-branch creation failed;
  base-branch recovery does not need a PR lookup. One dead child can therefore
  no longer stall the whole apply backlog behind refresh's dirty gate.
- **curator → evolve bridge** — the Curator's lessons/skills audit remains
  snapshot-first and report-first: destructive mode writes a recoverable
  snapshot before spawning the child, then the child writes its REPORT before
  mutating. When a skill or lesson exposes a concrete improvement for
  thread-keeper itself it may call `evolve_format(...)` and record an
  `EVOLVE_CANDIDATE:` line in the report. That candidate is input for
  `evolve_reviewer`, not something the Curator implements directly.
- **concepts lifecycle** — the `concepts` store is no longer write-only.
  `register_concept` / `accept_candidate(kind='concept')` dedup on write: a
  re-surfaced equivalent invariant (description cosine ≥ 0.85, with a
  normalized-string fallback when embeddings are off) corroborates the existing
  row — bumping `last_evidence_at` to now and raising confidence to
  `max(existing, incoming)` — instead of inserting a near-duplicate. That keeps
  `last_evidence_at` a live corroboration-recency signal, which the brief orders
  on and the Curator's concept rubric reads. The Curator (in destructive mode)
  and the curator-report applier apply their `CONSOLIDATE_CONCEPT` /
  `PRUNE_CONCEPT` / confidence-review recommendations via the `concept_manage`
  tool (`remove` / `consolidate` / `set_confidence`). Concepts are all
  system-generated, so — unlike `lesson_remove` — `concept_manage` needs no
  `force` guard; every concept is curatable.

Autonomous learning daemons only run in foreground parent processes. Spawned
children carry `THREADKEEPER_SPAWNED_CHILD=1`, and review forks also carry a
non-foreground `THREADKEEPER_WRITE_ORIGIN`; either condition prevents
shadow/extract/curator/candidate-reviewer daemons from starting recursively.

### Privacy-safe OTLP workflow tracing

`THREADKEEPER_OTEL_ENABLED=0` is the default. When it is explicitly enabled
with a `THREADKEEPER_OTEL_ENDPOINT`, the server uses a bounded asynchronous
OTLP/HTTP exporter. The parent MCP span starts a workflow span, the spawned
child gets an agent span, and its MCP operations become child spans. The task
row carries the opaque W3C trace context plus workflow IDs; the child receives
that context only through its process environment and slim MCP config. Modern
MCP (`2026-07-28`) requests may provide `traceparent`, `tracestate`, and
`baggage` in `_meta`. A valid lowercase W3C `00` traceparent becomes the MCP
span's parent. Tracestate is retained only with valid W3C syntax, at most 32
members, and at most 512 characters. The 256-character baggage boundary keeps
only the safe, bounded `deployment.environment`, `service.namespace`, and
`threadkeeper.workflow_class` keys. A missing or invalid traceparent starts a
local trace; malformed optional trace state is discarded. Legacy MCP requests
retain their existing behavior. No trace state is put in prompts or command-line
arguments. A watchdog
continuation parents its replacement workflow to the timed-out agent span.

Tracing accepts no generic attribute dictionary. Its typed allowlist is:
operation/tool identifier, elapsed and queue-wait milliseconds,
provider/model, token totals, USD cost, retry count, and fixed terminal
outcome. Identifier lengths are capped (64 for operation/tool/provider, 96
for model), each process admits at most 64 model values, and path- or
credential-shaped values become `unknown`. Prompts,
tool payloads/results, memory bodies, quotes, credentials, paths, event
summaries, and spool/log contents never reach the OTLP payload. The worker
queue is capped at 2048 spans (256 by default); it drops the oldest pending
span under pressure and swallows exporter failures. SQLite writes and child
lifecycle handling therefore continue even when a collector is unavailable.

SQLite remains the authoritative local ledger. It keeps only opaque trace
linkage on task rows, removed with normal task retention; operators set
retention for exported trace records in their collector.

Daemons share the WAL database, not a connection pool. Reads use independent
query-only connections; write critical sections are kept short because WAL
still permits only one writer.

### Daemon-host + thin servers (Phase 1)

With `THREADKEEPER_DAEMON_HOST` on (`1` — the default; `0` reverts to the
legacy per-process daemon threads), the daemon block above moves out of the
per-session server and into one always-on headless process per machine.
An explicit `THREADKEEPER_DISABLE_BG_DAEMONS` pause gates `ensure_host_running`
itself — a paused install spawns no host at all instead of a loop-less one.
A database under the system temp directory or `/tmp` gates it too
(`host._db_is_disposable`): that is a test or eval run, and a host spawned
for it would drop the daemon gates, read `~/.threadkeeper/.env`, and run every
loop against throwaway state long after the run ended:

- **Election** — `python -m threadkeeper.host` (`host.main()`) takes
  `HOST_LOCK_PATH` (`<db dir>/host.lock`) via `single_flight_lock`. A second
  host racing for the same lock exits 0 immediately (idempotent spawn), so
  there is never more than one host per machine.
- **The moved daemon block** — `host.start_daemons()` centralizes exactly the
  background ingester plus the 18 daemon starters that otherwise run inline in
  `identity._ensure_session`'s foreground branch (above), starting each once
  in the host process instead of once per session. With the flag off,
  `_ensure_session` calls `host.start_daemons()` itself in-process — byte-for-
  byte the pre-Phase-1 behavior, just centralized in one function.
- **Embed socket + FTS fallback** — the host binds a narrow embed-only unix
  socket (`host_embed.serve_embed_socket`, path `THREADKEEPER_HOST_SOCK`,
  default `<db dir>/host.sock`; newline-delimited versioned JSON —
  `{"v":1,"op":"embed","texts":[...]}` in, `{"v":1,"vectors":[...]}` or
  `{"v":1,"error":...}` out). In a thin server (`THREADKEEPER_ROLE=server`,
  the default under the flag), `embeddings._encode()` tries
  `embed_via_host(...)` first for any text it needs to embed — query or the
  host-owned ingest pass below — instead of loading the model
  itself. `embed_via_host` returns `None` on any failure (no host, timeout,
  malformed reply), and `_encode` then honors
  `THREADKEEPER_THIN_EMBED_FALLBACK`: `fts` (default) propagates that `None` so
  the caller degrades to FTS-only, keeping the thin server model-free even
  when the host is down; `local` instead falls through to lazily loading the ONNX
  model in-process, trading the RAM savings for keeping semantic search fully
  available. The ongoing content-embedding work (new dialog rows) is produced
  by the host's own background ingest daemon. Initial catch-up is asynchronous,
  single-flight, and owned by the host; a thin server no longer scans the
  corpus on its first read. Parsing, scrubbing, and batch embedding complete
  before DML, and ingest commits after each transcript file.
- **`memory_guard` supervision** — thin servers are cheap (no ONNX, no
  daemon threads) and are excluded from aggregate idle-retire while the flag
  is on (`_idle_retire_candidates`); instead `supervise_host()` calls
  `host.ensure_host_running()` once the host's presence heartbeat has gone
  stale past `THREADKEEPER_HOST_HEARTBEAT_TTL_S`. A fully-dead host releases
  the election lock, so the replacement wins it directly. A
  **wedged-but-alive** host (stale heartbeat, process still up, lock still
  held) is recovered by `ensure_host_running()` itself (#223): `host.main()`
  records `{pid, started_at}` in `<db dir>/host.pid` next to the lock, and
  when the heartbeat has been silent past
  `THREADKEEPER_HOST_WEDGE_KILL_AFTER_S` (default 600 s, well above the TTL
  so transient DB contention never triggers it) the supervisor SIGTERMs the
  recorded pid — but only after verifying via `ps` that the pid's command
  line still is a `threadkeeper.host` process (pid-recycling guard),
  escalating to SIGKILL after a grace period, then spawns the replacement.
  A pidfile younger than the wedge threshold is treated as a booting host
  and left alone, which also bounds kill frequency to one per threshold per
  host generation. The heartbeat read is the newest one of the sessions the
  recorded pid opened (`s_<pid>_<hex>`, exact prefix), falling back to the
  newest `daemon-host` row only when that pid has none: a host whose session
  got another client label must still read as alive. `host.main()` also sets
  the `daemon-host` label before it starts any loop, because the first loop
  that writes opens the process session. Both actions emit
  `host_wedged_sigterm` / `host_wedged_sigkill` events. `0` disables the kill path (legacy
  spawn-only). `supervise_host()` runs inside the host, so it cannot bring
  back a host that has exited; a thin server's own checks (below) are the
  primary recovery path.
- **Always-on host, lazy spawn** — a thin server calls
  `host.ensure_host_running()` twice: once when it starts (`server.main()`
  runs one `supervise_host()` pass in a background thread, so a wedged-host
  kill never delays the MCP handshake) and once when `identity._ensure_session`
  opens its session on its first write. Read-only tools never open a session,
  so without the startup check a dead host stayed dead until some server
  wrote. Each call is a no-op if a
  live heartbeat already exists, otherwise a **detached** spawn
  (`subprocess.Popen(..., start_new_session=True)`, redirected stdio) so the
  host outlives the session that spawned it and a closing CLI can never HUP
  it. The host then runs forever — no idle-exit — because the loops (daily
  retention, weekly curator, probe, …) must keep ticking with no active
  session; it exits only on SIGTERM (sent manually, or by wedged-host
  recovery — see the supervision bullet above) or failing to acquire the
  host lock at startup.

Flag off ⇒ zero behavior change: every session starts its own daemons and
embeds locally, exactly as before Phase 1.

## Spawn architecture

`spawn(prompt, slim=True, role=…, visible=False, …)` brings up a child agent
session via the configured CLI adapter (`claude -p`, `codex exec`, etc.).
**Architectural principle: children are hands, not heads.** The parent (the
only thread-keeper with full state and embeddings) plans and makes decisions;
spawned children are light-executors. Trigger: **N≥2 modular independent units,
≥5 min each**.

`spawn_config.resolve_*` checks `route_for(role)` first: a role whose loop value
is `auto` takes CLI, model and effort from its latest `model_routes` row when the
cached model catalog still offers it. Otherwise resolution is unchanged:
`SPAWN__LOOP__<role>` → `ROLE_DEFAULTS` → `SPAWN__DEFAULT` → active CLI →
`claude`.

For Codex children, normal `permission_mode="auto"` spawns use
`codex exec --sandbox workspace-write`. PR-gated code-evolve spawns use
`permission_mode="bypassPermissions"`, which maps to Codex's
`--dangerously-bypass-approvals-and-sandbox` so the child can write `.git` refs
for branch/commit/PR creation. The exposed `spawn()` MCP tool always refuses
`bypassPermissions`, regardless of caller-supplied role or provenance metadata,
unless the operator explicitly sets `THREADKEEPER_ALLOW_BYPASS_PERMISSIONS_SPAWN=1`.
The reviewer and applier instead use private server-owned launchers that attach
an in-process capability and fixed provenance; neither appears in the MCP tool
schema. A watchdog continuation recovers authority only from its task-bound
launch policy and matching memory grant. Every child gets one tool
allowlist: the default ThreadKeeper set (or `allowed_tools_override`) plus the
caller's `extra_allowed_tools`. When the caller is an MCP client rather than a
server-owned loop, `spawn()` accepts only thread-keeper tools and `Read`,
`Glob`, `Grep` in that list unless `THREADKEEPER_SPAWN_PREAPPROVED_TOOLS`
names more; `_mcp.client_tool()` tells the two callers apart. Claude receives
the list as `--allowedTools`; because
`codex exec` runs with approval policy "never", the Codex adapter pre-approves
each listed `mcp__thread-keeper__*` tool for that invocation with
`-c mcp_servers.thread-keeper.tools.<tool>.approval_mode="approve"`, so a
Codex child is not limited to the static `config.toml` list. Web tools
(`WebSearch`/`WebFetch`) are never
granted to a `bypassPermissions` child: the evolve reviewer's web research runs
in a separate read-only `permission_mode="dontAsk"` child with no shell (#79).
Web requests still transmit their query or URL outside the machine. All spawned
children receive the parent's `THREADKEEPER_DB`, task
log dir, project dir, forced cid, and write-origin env so their direct
Python/MCP calls hit the same store as the parent. The list of those variables
is `CHILD_MCP_ENV_KEYS` (`adapters/base.py`). Claude children get the values in
their slim MCP config. Codex starts MCP servers with a scrubbed environment, so
the Codex adapter forwards the same names with
`-c mcp_servers.thread-keeper.env_vars=[...]`; without it a Codex child's
thread-keeper server ran as an ordinary session and every Curator report write
was refused as unauthorized. The list also carries the gh safety wrapper's
variables: a privileged child's PATH starts with the wrapper, and a server
that saw that PATH without them resolved `gh` to the wrapper itself, which
re-ran itself until the reviewer's issue dedup check timed out. The wrapper
now also skips any `gh` on PATH that is a thread-keeper wrapper.

For troubleshooting, use the [offline presence-only child MCP check](CHILD_MCP_DIAGNOSTICS.md).
It exercises the shared forwarding list with a synthetic marker and an
omitted-marker control, without recording environment values or starting a model.

A Codex child mirrors Claude's `--strict-mcp-config` isolation. It runs with
`codex exec --ignore-user-config`, and only two things from the user's
`~/.codex/config.toml` are passed back with `-c`: the provider/account and
default model keys, and the user's `thread-keeper` MCP entry (command, args,
timeouts, and env filtered to package paths and `THREADKEEPER_*`). Other MCP
servers, plugins (computer use, browser, Drive), hooks and the `notify`
program never start inside an autonomous child. Before this, the Evolve web
researcher, which reads untrusted pages, could call a computer-use JS REPL.
`mcp_servers.thread-keeper.enabled_tools` then exposes exactly the granted
thread-keeper tools. Pre-approvals alone left every tool the user had approved
for interactive Codex use callable, so the researcher could run
`dialog_search` over private transcripts. A codex build without
`--ignore-user-config` falls back to `enabled=false` for every other
configured server.

Children do not inherit the host's `THREADKEEPER_ROLE=host`. An explicit
Claude model (`opus`, `sonnet`, `claude-*`) runs on Claude and an explicit
OpenAI model (`gpt-*`, `o<N>`) runs on Codex. With an explicit `cli` that does
not match the model, `spawn()` returns `ERR model_cli_mismatch` instead of
launching a child the provider would reject. The child preamble and the
`tk-brief`, `tk-thread-nudge` and `tk-session-end` hooks
(`THREADKEEPER_SPAWNED_CHILD=1`) keep background children out of the user
session protocol, so no brief, thread or session summary is written per child.

Research roles are an exception to the general adapter behavior above. After
adapter and model resolution, Evolve and Curator research require Claude with
`--restricted` support, `dontAsk` permission mode, an explicit built-in tool
set, strict MCP configuration, and a parent-limited thread-keeper tool set.
The research MCP server uses the launcher's current runtime and package so a
separately configured or older server cannot ignore that tool limit.
Evolve and Curator each have web tools plus their checked handoff only.
Neither has peer-message tools or general file or memory readers.
Evolve supplies a fixed public overview, never source excerpts or memory bodies;
it also requires `--bare` to skip automatic local instruction discovery, an
explicit system prompt, and `ANTHROPIC_API_KEY` because bare mode does not use
subscription or keychain authentication. Missing capabilities, credentials, or
a missing or oversized overview refuse dispatch before reservation. The web-free
audit reads local source and checks whether research is already tracked. The
handoff tools must be available under both the parent and configured child profiles. Unsupported
adapters and older Claude versions are refused before task reservation;
implementation and audit workers retain their existing policy. A persistent
Evolve research isolation or credential refusal records its reason and selects
an empty-digest audit on the next short retry. The audit still passes single-flight,
backlog, current-base and required-tool gates. After a successful audit the next
review interval rechecks research, so restored credentials resume alternation.
Transient admission failures retain the research phase and use the short retry.
The fallback never consumes an older digest or records a successful researcher.

### Git worktree isolation (#164)

For a `cwd` inside a Git checkout, `spawn()` first checks the source worktree's
tracked-file status. A dirty tree is refused before task reservation or child
launch, because replaying its WIP into another checkout would silently lose
changes or recreate the race. A clean checkout gets a per-task branch named
`threadkeeper/spawn-<task-id>` and a new worktree under
`THREADKEEPER_TASK_LOG_DIR/worktrees/<task-id>`; the child runs at the matching
relative subdirectory in that worktree, and its task row records that isolated
cwd. Thus parallel children can commit, switch branches, and update their Git
index without touching each other's worktree or the caller's checkout.

Directories outside a Git repository retain the normal spawn behavior. Task
checkouts remain available until their task expires under the age/count policy.
Live tasks and checkouts used by another live task are protected.

### Finished task worktree retention (#431)

`task_worktrees` stores cleanup ownership independently of `tasks`, without a
cascading foreign key. Spawn commits its intent before creating the checkout,
then records directory device/inode identities, the common Git directory, the
linked Git directory, and an ownership marker in the temporary branch's local
Git config before launching a child. An incomplete claim cannot authorize
removal of an existing checkout or an unrelated branch.

`consolidate(dry_run=True)` uses the same retention decision as task history:
either age or newest-count protection keeps the checkout; disabling both keeps
all task rows. Previewing does not create/chmod spool directories, refresh Git
indexes, alter references, or update task/ownership rows. It reports candidate
counts and logical file bytes, plus a reason for every retained resource.
Old checkouts without a recorded owner are reported and require manual review.
Task rows pointing into their legacy per-task checkout are kept until ownership
can be reviewed, even when the directory is missing; pruning must not discard
the last history that could explain a leftover branch.

Apply commits cleanup eligibility and task-row pruning together before Git
removal. Ownership remains until checkout registration and the owned branch
are both confirmed absent. A later pass can retry missing directories or a
branch left after partial removal. Failed launches also leave cleanup intent
eligible for retry. Forgetting task history without a terminal retention
decision does not authorize deletion of an unknown checkout.

Each removal rechecks owner UID, path containment, non-symlink spool/checkout
directories, directory identities, Git registration and linked Git directory,
branch ownership, active use, locks, and tracked/untracked/ignored files.
Changed or detached branches are retained. The owned branch tip must remain
reachable from a non-task local branch or a remote-tracking ref; cleanup never
fetches or assumes that a task branch alone is a saved copy. Operators should
refresh remote refs when they need current publication evidence. The same
protection covers commits recoverable only through the owned branch or
checkout HEAD reflogs, including work abandoned by a reset or branch switch.
Removal uses `git worktree remove` without force, then deletes the branch ref with an
expected old object ID so a concurrent commit cannot be lost. No global
worktree prune runs. Output and `consolidate_apply` telemetry distinguish
retained, removed, and failed cleanup, including separate checkout/branch
results and bytes reclaimed after a partial failure.

### Background workspace

A spawn with no `cwd` defaults to the spawning process's working directory
only for foreground work. Background spawns — any non-foreground
`write_origin`, and every spawn made by the daemon host
(`THREADKEEPER_ROLE=host`) — default to `BACKGROUND_WORKSPACE_DIR`
(`<db dir>/workspace`, created `0700`). The host inherits the directory of
whichever session launched it, so without this a Curator child ran
`codex exec --sandbox workspace-write` inside an unrelated user project and
loaded that project's agent instructions, and a dirty Git checkout there
refused every loop spawn with `spawn_dirty_worktree`. The workspace never gets
worktree isolation, even when a repository (for example a dotfiles repo in
`$HOME`) encloses the state dir; timeout retries pass the recorded workspace
back explicitly and are treated the same. The host process itself does not
`chdir`, so relative configuration paths keep their meaning. Callers that pass
`cwd` — the Evolve reviewer, researcher, and applier use the managed checkout —
are unchanged.

The Evolve audit launcher fetches the configured base into a task-specific ref
and verifies the isolated worktree at that commit before starting the reviewer.
It refuses the launch on fetch, checkout, cleanliness, or verification failure,
including audit-only passes. The managed checkout and its editable environment
stay at the verified provisioning pin, while the child MCP server uses its
configured runtime without importing from the audit worktree. Other worktrees
are not reset; roadmap-document branch reuse remains separate.

### Internal spawn-result contract

The public `spawn()` tool preserves its human-readable text response for MCP
compatibility. Internal Python callers pass that text through
`spawn_result.parse_spawn_result()`: only a response containing `task=` (or the
legacy `task_id=` spelling) is a launched child. `ERR ...` responses and
unrecognized text are failed launches with an explicit reason. This prevents an
admission rejection from advancing a loop cursor, recording spawned/use
telemetry, retaining a child-only claim, or counting a panel member.

### Slim vs full child

`slim=True` (default):
- a temporary `slim-mcp-<task_id>.json` contains only the `thread-keeper`
  section, passed as `--mcp-config <file> --strict-mcp-config`;
- the child does NOT load other MCPs (`context7`, `figma`, …);
- `THREADKEEPER_NO_EMBEDDINGS=1` → child doesn't load PyTorch/transformers;
- `THREADKEEPER_SPAWNED_CHILD=1` is injected into both the child process env
  and the generated slim MCP config, so child MCP servers do not run
  autonomous daemons;
- on-disk size ~400–500 MB RSS instead of ~1.3 GB for full;
- semantic search is delegated to the parent via `search_via_parent`.

`slim=False` is set explicitly when the child genuinely needs another MCP
(e.g. `context7` for library documentation).

### Cross-provider memory egress (issue #74)

`spawn()` resolves the child's target CLI via `resolve_agent(role, active_cli)`
and may route it to a third-party vendor (Codex→OpenAI, Antigravity→
Google, Copilot→Microsoft). A slim child still loads the thread-keeper MCP, so
it can call `brief()` and pull the **personal-class** user-model into a prompt
processed by that vendor. `egress.py` is the control layer:

- `THREADKEEPER_MEMORY_EGRESS` (`all` default | `same-vendor` | `work-only`)
  decides whether personal-class sections (`verbatim`, `user_model (dialectic)`,
  `currently_testing`) render for a given consuming vendor. `all` skips the gate
  entirely → brief stays byte-identical to pre-#74.
- `render_brief(..., consumer_cli=…)` resolves the consumer from (1) the explicit
  arg, (2) `THREADKEEPER_EGRESS_CONSUMER` (set by `spawn()` so the spawn path is
  deterministic and doesn't depend on the child's own ppid walk), then (3)
  `identity.active_cli()`. When the policy restricts a third-party vendor, the
  personal sections are dropped and replaced by a one-line `withheld` disclosure.
- `spawn()` injects `THREADKEEPER_EGRESS_CONSUMER=<chosen_cli>` into both the
  child process env and the slim MCP config, so a child spawned to a third-party
  CLI cannot retrieve more personal memory than the policy allows for that vendor.

The native vendor is Anthropic — the brief format and personal memory are
authored in Claude sessions. `work`/`shared` classes always egress.

### Search proxy (search_via_parent)

```
child:  search_via_parent("similar past lessons")
         → INSERT signals(kind='search_request', to_cid=parent_cid, content=JSON)
parent: search_proxy daemon catches the signal, executes cosine/RRF search,
         writes the response: INSERT signals(kind='search_response', to_cid=child_cid, …)
child:  reads the response signal, formats the lines
```

The daemon lives in every thread-keeper process, but processes requests
**only if `SEMANTIC_AVAILABLE=True`**. For light children it is a no-op.
The parent's cid is resolved via `tasks.parent_cid WHERE spawned_cid=self_cid`;
if no parent is found — the request goes broadcast to any peer with embeddings.

### Spawn budget (RSS + spend caps)

`agent_outcomes.usage_by_role` reads local records for a rolling day and
week. Both the reviewer and `spawn_budget_status()` use this read path.
Only fixed labels and numeric totals leave the query. A worker enters
the window by end time, or by start time while running. Missing tokens
stay visible. Worker counts and spend are summed before joining results.

- Child IDs link proposals and accepted research. A candidate rejection
  counts as a filter decision. Lesson use requires a later use timestamp.
  Verifier counts use the last decision on each assigned proposal per child.
- Task IDs link reports, batch checks, audits and model routing reviews.
  Separate event counts cover Curator changes, graded probes and Caliper
  comparisons of past requests. A comparison can require many calls.
- The issue number links a filed issue to its recorded pull request.
  The pull request number links that record to a merge event. All stages
  must appear within the period. Older audits may lack completion records.
- Ratios include the role's full known spend, including retries. Incomplete
  counts can understate cost. No ratio is reported for zero results, fully
  missing spend or unverified Claude totals. Ratios based on events describe
  the period. They cannot assign a particular call to a particular change.

For Claude workers only the final result supplies usage. The worker total
includes new input, cache creation and output. A separate local event
records repeated reads and identifies verified totals. Old rows stay
unchanged. Codex workers use the final CLI token trailer. Neither parser
uses ordinary worker messages as price data.

`spawn_budget.py` enforces a cap on the **combined RSS of all running spawned
children** (the parent itself is not counted). Default 3 GB. It also checks
optional 24h child and Caliper token and dollar ceilings when
`THREADKEEPER_SPAWN_TOKEN_BUDGET` or
`THREADKEEPER_SPAWN_COST_BUDGET_USD` is configured; both default to `0`
(disabled), so unset budgets preserve prior behavior.

- Caliper checks the same daily totals before each model call. The native
  client records one local `caliper_usage` row per attempt, including failures.
  Sign-in and version probes are excluded. The ledger contains no prompts,
  answers, account details or file paths. Unknown usage stays null. Caliper
  does not add a synthetic background task. Status includes these calls once.
- `spawn()` admission control: inside one short `run_write` transaction,
  `check_budget()` sums `rss_kb` of all running tasks (NULL = conservative
  full-estimate placeholder) and the recorded 24h
  `tokens_total`/`tokens_in`/`tokens_out`/`cost_usd` spend, then refuses if the
  new child would push past the RSS cap or if daily token/cost spend has
  already reached its configured ceiling. If admitted, the same transaction
  inserts the `tasks` row (pid 0) with the initial estimate
  (`SPAWN_ESTIMATE_SLIM_MB` / `SPAWN_ESTIMATE_FULL_MB`) and commits. Worktree
  creation, spool files, and `Popen` run with no write transaction open (#293);
  a launch that fails deletes the reservation, and a second short transaction
  stamps the pid and the `spawn` event. If only that stamp fails, the child is
  already running, so `spawn()` still returns `ok ... pid_recorded=0` and the
  budget sweep resolves the pid from `spawned_cid`. ERR carries the exact
  numbers + how-to-override.
- Headless children run through `_spawn_wrap.py`, which tees the child's
  output, parses final JSON or human-readable usage trailers when present,
  stores `tokens_in`, `tokens_out`, `tokens_total`, and `cost_usd`, and always
  stores `duration_s` from the task timestamps. If no usage trailer is emitted,
  the row still has wall-time for cost/benefit triage. Captured `.log` files
  in `THREADKEEPER_TASK_LOG_DIR` are created with no-follow owner-only opens
  (`0600`), matching the stdin prompt spool. The task spool defaults to
  `~/.threadkeeper/tasks` (`0700`) and configured directories are refused when
  symlinked or owned by another user. `task_logs` validates the task ID and
  checks the task record before accessing the spool. It walks directories with
  no-follow, directory-relative opens and checks file ownership, type and link
  count without creating directories or changing modes. Unsupported platforms
  fail closed. Both log readers snapshot the file size, read a bounded byte
  suffix before UTF-8 decoding, and mark omitted earlier output. `task_logs`
  reads at most 256 KiB, even for `tail_lines=0`, and returns at most that
  many output characters plus the marker. MCP Tasks completion reads at most
  64,003 bytes, returns at most 16,000 output characters plus heading and
  marker, and caches the result. Appends after the size snapshot are omitted
  from that read; `task_logs` can include them on a later call, while a cached
  completion stays unchanged. Project-based task access is tracked separately
  in #359.
- Claude prompt argv is capped at 96 KiB. If the prompt exceeds that bound,
  `spawn()` omits the prompt positional argument, writes the prompt to
  `<task>.stdin.txt` with the same owner-only spool helper, and feeds it through
  stdin. This avoids Linux's 128 KiB single-argv-string ceiling while keeping
  the non-Claude stdin adapter path unchanged.
- Daemon ticks run only in foreground parent processes and update real RSS via
  `ps`; unreadable RSS samples preserve the last-known `rss_kb`, and every open
  row is swept for dead root pids → `ended_at`.
- Visible spawns (Terminal.app) persist `pid=0`; the daemon resolves their live
  pid from the `--session-id <cid>` the child carries in `ps` argv and measures
  the same subtree RSS, so they contribute real memory, not the estimate. A
  visible row whose cid never resolves to a live process is reaped past
  `SPAWN_VISIBLE_TTL_S` (1 h default) so it can't pin budget capacity forever.
- Wall-clock watchdog (#80): a pid>0 child whose row outlives
  `SPAWN_MAX_RUNTIME_S` (1 h default; 0 disables) first has its row closed with
  `return_code` `SPAWN_TIMEOUT_RETURN_CODE` (124, the `timeout(1)` convention)
  and committed, then is killed (`SIGTERM`→`SPAWN_KILL_GRACE_S`→`SIGKILL` on
  its process group). The order matters: `_spawn_wrap` records the child's
  signal exit before the wrapper exits, and the kill waits for that exit, so a
  verdict written after the kill would find the row already closed with `-15`
  and the retry below would never start. `_spawn_wrap` keeps an existing 124.
  A child is never killed without a recorded verdict; a locked database delays
  the kill to the next sweep. This frees the spawning loop's single-flight
  slot and the pinned budget share that a hung-but-alive child would otherwise
  hold forever. The kill is idempotent (the `ended_at IS NULL` guard). After the row is closed,
  the watchdog immediately launches a continuation retry unless
  `SPAWN_TIMEOUT_RETRY_LIMIT` is exhausted or disabled; retry rows keep
  `retry_of`, `retry_root`, and `retry_attempt`, while the killed row records
  `timeout_respawned_as` when spawn succeeds. Exhausted or disabled retries
  emit a durable stopped event; the notifier and recent-failure history share
  its role and safe reason. Retry launch failures are reported as well.
  Self-managed recovery and successful continuations stay quiet. Notification
  toggles, cursor and per-role cooldown still apply; status reads do not write.
  The launch transaction records the approved memory grant, namespace, native
  and client tool lists, server profile, adapter restriction fingerprint, and
  Curator binding. A retry validates these records against the timed-out task
  before launch and again under the reservation lock. It preserves those
  restrictions, creates a fresh credential, revokes the previous grant, and
  transfers a pending Evolve research handoff in that same transaction.
  Accepted or mismatched handoffs cannot be transferred. A missing, changed,
  or unverifiable policy refuses recovery before reservation; this includes
  legacy records, non-slim Claude launches, Codex without isolated user
  configuration, and unsupported adapters. Task deletion removes its policy
  and grant. Failed launches do not restore the previous credential.
  The retry prompt points at the
  previous task/cid/log and tells the new child to inspect current state,
  preserve completed work, repair partial work, and continue. The kill is
  observable: `mp_dashboard` reports `tasks_timed_out` and `agent_status` reports
  `timed_out`. Complementary to #64 (visible/pid=0 RSS) and #66 (kill-path
  liveness correctness).

Tools: `spawn_budget_status()` (RSS cap/used/free/per-task plus recorded 24h
tokens/cost and remaining daily budget), `spawn_budget_set(MB)` (runtime RSS
override, not persisted). `mp_dashboard()` shows each loop's fire count with
24h spawn count, recorded tokens, dollar spend, wall-time, and mutation count,
so the #6 "is this loop worth the Opus minutes?" question has a numeric cost
dimension from #25 instead of only fire/outcome counts.

## Learning loop

The cycle of materializing skills from closed threads. Two paths to the same point:

### 1. close_thread → auto-review (foreground-triggered)

When a rich thread is closed (≥5 notes, ≥2 insight/move) `close_thread` itself
spawns a review-fork via `review_thread(mode='auto')`:

```
close_thread → nudges.auto_review_should_fire()? → spawn(slim, role=reviewer,
   write_origin='background_review',
   prompt=SKILL_REVIEW_PROMPT + dump of all notes) → child writes the skill via
   skill_manage(action=create|patch|...) → child calls
   mark_skill_materialized(thread_id) → skill_hint in the brief goes away
```

`AUTO_REVIEW_ENABLED=1` — env flag (default off). There's also
`auto_review_trigger(force=True)` — manual hot-button for when the agent wants
to materialize without an explicit thread_id (combined mode: walks all pending
rich threads).

### 2. Shadow-review daemon (cross-session)

Foreground Claude is an unreliable narrator: sometimes it doesn't close threads,
or doesn't open them at all. Shadow-review closes that gap.

```
every SHADOW_REVIEW_INTERVAL_S (default 0=off, typical prod 900s):
1. _last_shadow_rowid(): ingest-order high-water mark from
   events.kind='shadow_review_pass'.target (a dialog_messages rowid, #69).
2. _collect_window(): pull dialog_messages WHERE rowid > cursor (first-ever pass
   seeds the floor from now-WINDOW_S) — ALL sessions and every scope, not just
   our own — then apply the shared harvest lineage exclusion from
   `threadkeeper.harvest`. The rendered window stops before the turn that would
   pass SHADOW_REVIEW_MAX_CHARS (default 300,000); the returned high-water is the
   last included turn, so a backlog drains over the next passes.
3. If there is no new user message after filtering, advance the cursor and
   return `no_window` before loading skills or launching a review. Otherwise,
   if n_chars < MIN_CHARS (default 500), KEEP the cursor and exit ('too_short',
   edge-triggered event) so sparse dialog ACCUMULATES across ticks instead of
   being dropped one under-sized window at a time; once the window's oldest
   message ages past SHADOW_REVIEW_FLUSH_AGE_S (default 6h, 0 = never) the
   accumulated window is reviewed anyway. An empty window still records
   'no_window'.
4. if a shadow observer task is already running, return `shadow_child_running`
   without advancing the cursor; retry the same window next tick.
5. Spawn a slim child with SHADOW_REVIEW_PROMPT, the window and up to eight
   matching skills. write_origin='shadow_review',
   allowed_tools = lesson_append + lesson_list + lesson_get + lesson_patch + skill_manage
   + skill_list + mark_skill_materialized.
6. The child IS the LLM evaluator. Decides class-vs-incident, on materialization
   first checks existing lessons/skills, then prefers patching or creating a
   broad skill. `lesson_append(source='shadow')` is the compact fallback; a
   lesson that debunks a near-duplicate is refused so the child corrects the
   existing lesson with `lesson_patch` instead of adding a conflicting one.
7. Child-side MCP startup sees `THREADKEEPER_SPAWNED_CHILD=1` /
   `write_origin='shadow_review'` and refuses to start its own shadow daemon.
8. Write events.kind='shadow_review_pass' with the new high-water rowid only
   after a child is actually spawned or the window was empty (`no_window`);
   `too_short`, spawn `ERR ...` rejections, exceptions, and
   already-running-child deferrals keep the old cursor so the same window is
   retried/accumulated.
```

Dedupe — via an **ingest-order** cursor in `events.target` (the rowid of the
last evaluated message, #69). The cursor is the `dialog_messages` rowid rather
than the transcript `created_at`, so a late/out-of-order ingested row — a
resumed session, a freshly-installed adapter, or a post-downtime backfill,
whose `created_at` lands below the cursor — still gets a fresh rowid above it
and is reviewed exactly once (a `created_at` cursor silently stepped over it).
Idempotent: the monotonic rowid advance means a repeated tick will not
re-evaluate (or re-spawn on) what it has already seen.

The cursor advances only after real processing. If the dispatch layer cannot
launch an observer child — budget admission returns `ERR ...`, spawn raises, or
another observer is already running — the pass records the prior cursor with an
error/deferred outcome. That preserves the dialog window for the next tick
instead of treating a launch rejection as a completed evaluation.

Harvest boundary (#36): raw transcript ingest keeps autonomous child rows for
diagnostics, but dialog-derived memory loops must not learn from their own
exhaust. `threadkeeper.harvest` builds a recursive excluded-session set from
known internal prompt openers, spawn preambles, direct `tasks.spawned_cid`
children, native `agent-*` parent cids, and descendants reached through
`tasks.parent_cid -> tasks.spawned_cid`. `shadow_review`, `extract_recent`,
`dialectic_miner`, dialectic-validator pending cleanup, and passive skill-use
foreground promotion all consult this same boundary.
SHADOW_REVIEW_PROMPT — inline rubric class-vs-incident, defense against
false positives (false negatives are "cheaper"). Shadow-origin lessons have
a hard body cap. Every writer passes a cheap slug-similarity duplicate gate and
a semantic body duplicate gate (lesson vectors are cached per process, so a
write encodes only new text). For loop writers, strong semantic matches
patch/append evidence to the incumbent lesson, while borderline or protected
matches are rejected with the incumbent slug so the child/curator patches
existing memory instead of growing the flat lessons list. Foreground writers get
the same refusal and may override it only with `new_despite=<neighbour-slug>`.
A near-duplicate whose new text debunks permissive incumbent guidance is
refused for every writer (`ERR contradicts_existing_lesson`), and refusals are
logged as `lesson_refused` events.

`consequential_state.py` adds a separate host-state boundary (#390). The same
pure category screen checks non-foreground lesson create/replace and full patch
results, managed-skill create/edit/patch/support files, and restore paths. It
recognizes network, credential, shell/global configuration, startup, permission,
and global package changes. Shell/global configuration includes add/edit advice
for user-level CLI files under `~/.codex/`, `~/.claude/`, and
`~/.config/<tool>/`, including `$HOME` and absolute home-directory forms.
Inspection and project-local paths alone do not trigger this rule. A procedure
paragraph must identify a confirmed narrow precondition for that category, require consent, save the original state,
and restore it. Unconditional advice is refused with `owner_review_required`.
This deterministic English text/command screen is conservative and does not
claim to prove arbitrary prose safe.

Lesson reads/neighbors, skill listings/manifests, and Curator inventories compute
owner-review warnings from current content, including skill text support files.
Flagged skills are not delivered through MCP resource reads; their original file
bytes and manifest digests remain unchanged. Protected flagged records cannot
be rewritten or removed by autonomous writers, even a Curator verifier. Owners
repair these through the foreground tools; a fresh screen clears the warning
only when the unsafe advice is removed or its guards are complete. The watcher
also flags externally edited SKILL.md files without changing them. New
`host_state_review` events deduplicate by content SHA-256 and fixed categories;
they store no artifact names, paths, command text, or host configuration values.

Manual hook: `shadow_review_run(force=True)`, observability:
`shadow_review_status()`. Beyond the last few passes, the status tool carries a
production-validation rollup (24h / 7d): fire count, outcome mix
(no_window / too_short / spawned / deferred / error), the MATERIALIZED-vs-SKIP
hit rate (read from each evaluator child's captured log tail), shadow-origin
skill writes (`skill_usage.created_by_origin='shadow_review'`), and total
Claude-spawn time spent — read-only, computed from the trail every pass already
leaves (events / tasks / child logs / skill_usage). `shadow_telemetry()` is the
pure aggregator; `snapshot_path` dumps the same numbers as a markdown table for
human review. Children whose ephemeral `/tmp` log has aged out (or are skipped
past the per-call read cap) count as `unknown`, keeping the hit-rate honest.

### Curator inventory completeness

The Curator treats lessons, skill telemetry, skill files, and concepts as one
complete review boundary. A source that reads successfully with zero entries is
valid; a read, parse, validation, or query failure is not an empty category.
Before it can create a recovery snapshot, authorize a report path, or spawn a
child, the parent records `curator_pass` with
`inventory_error source=<source> error=<type>`. The error is visible in both
Curator and agent status, and the previously endorsed `inventory_sha256`
remains the only fingerprint eligible for `unchanged_inventory`.

## Skills system

`~/.claude/skills/<name>/SKILL.md` is the primary write target. The same
skill directory is mirrored to Codex/Antigravity/shared/canonical roots.
Optional subfolders: `references/`, `templates/`, `scripts/`, `assets/`.

Fixtures use an explicit `skill_usage.classification='fixture'` and
`<root parent>/.threadkeeper-fixtures/<root name>/<name>/SKILL.md` for the
canonical store and every mirror. Storage sits outside each skill root because
some consumers recursively discover `SKILL.md` even inside hidden folders.
Classification is independent of production aging and tier. Ordinary skill
lists, MCP Skills/resources, review routing, passive use accounting, dashboard
totals, and Curator inventories/fingerprints exclude fixtures. Maintainers opt
in through `include_fixtures=True` on `skill_list`, `skill_validate`, and
`skill_record`; explicit records remain separate from production totals.
Semantic bundles carry the classification with telemetry and materialize
imports into hidden directories. External hidden fixture copies retain their
classification when mirrored and cannot replace same-named production entries.

`skill_manage(action='create', classification='fixture')` creates a fixture;
normal edits preserve its classification and deletion/restore preserve it in
trash metadata. `skill_fixture_migrate` previews a single maintainer-selected
legacy candidate and evidence without changing state. Apply requires a
foreground writer, nonempty evidence, and the exact previewed SKILL.md hash;
it moves the canonical directory and converges hidden mirrors while removing
visible copies. No naming heuristic reclassifies existing guidance. The tool
belongs to the `memory-admin` profile; autonomous aging never touches fixtures.

- **skill_manage(action, …)** — a single atomic tool. Actions:
  `create | edit | patch | write_file | remove_file | delete | restore |
  reconcile | cleanup_orphan`. `cleanup_orphan` is scoped to a Curator verifier and can
  archive or remove an already validated registry-only orphan with
  `orphan_action='archive'|'remove'` after a recovery snapshot is written.
  Frontmatter validator: strict YAML, `name` regex + ≤64 chars,
  `description` ≤1024 chars, total ≤100k chars. Generated frontmatter writes
  `name` and `description` as quoted YAML scalars so colon-containing
  descriptions load in Codex and other strict parsers. `write_file/remove_file`
  are restricted to subfolders
  `references|templates|scripts|assets` with path-traversal blocking.
  `patch` revalidates the result before writing. A non-foreground `create`,
  `edit`, or `patch` may not grow SKILL.md past `SKILL_MD_SOFT_CAP_CHARS`
  (20 000): it is refused with a hint to move detail into `references/` via
  `write_file`, while shrinking or same-size rewrites stay allowed. Every
  managed write holds a per-skill lock, swaps each mirror tree from a staging
  directory, then compares the complete relative file set and SHA-256 hashes
  before reporting success. Write verification streams file contents through a
  reusable 64 KiB buffer, while path and metadata storage grows with entry
  count. It rejects unreadable, unsupported, or observed changing trees; as
  with audit hashing, changes after the final check cannot be detected. Copy
  and verification failures retry three times;
  an unresolved target returns `ERR mirror_partial_failure` with a stable
  consumer label and relative file diagnostics, never an absolute path. The
  canonical write or trash artifact remains recoverable, and
  `skill_manage(action="reconcile", name=...)` idempotently retries either
  publication or removal without changing skill telemetry. Successful writes
  mirror the whole skill directory into all configured roots:
  `~/.claude/skills/`, `~/.codex/skills/`,
  `~/.gemini/config/skills/` for Antigravity, existing `~/.agents/skills/`,
  `THREADKEEPER_EXTRA_SKILLS_DIRS`, and `~/.threadkeeper/skills/`.
  The scheduled `skill_updater` repairs drift in the same mirror set and can
  import newer copies that were installed into a non-primary CLI root.
  Curator validation reports a missing local resource before a repair is
  mirrored when it appears as a Markdown link or as an inline-code path with a
  slash. A standalone creation instruction naming an inline file and the
  target skill marks that occurrence as an output. An isolated statement that
  a path is illustrative and not shipped with the skill, or an instruction to
  inspect a path from the target application repository root, excludes that
  inline occurrence. Ambiguous references and
  Markdown links are checked as inputs; if a path is both an output and an
  input, the input occurrence is still checked. Inline URLs, absolute or
  escaping paths, shell fragments, and other non-path code are ignored. It
  also flags a normalized prose paragraph only
  when it is at least 160 characters and appears at least three times; headings,
  frontmatter, fenced examples, and short boilerplate are excluded.

- **Skill quality gates** (`skill_write_gates.py`, `skill_quality.py`) —
  `create`, `edit`, `patch` and `write_file` run one shared check before any
  disk write. The writer origin decides strictness: the learning loops
  (`background_review`, `candidate_review`, `shadow_review`) and untrusted
  proposing children (granted as `spawned`) are refused;
  a foreground session agent is refused for template gaps, project examples,
  wikilinks and duplicates, warned for the rest, and may pass `force=True`
  for template and project exceptions. Checks: fixed template on create
  (description starts with "Use when"; `## Steps`, `## Check`, `## Not for`,
  one-line `## Why`); no `[[wikilinks]]`; no incident history in the text a
  write adds (thread/ticket/PR IDs, dates, incident counters, version
  narrative, user quotes, personal paths); no names from
  `SKILL_PROJECT_TERMS` in a shared skill (a project skill passes `project`
  and names it in its description); no near-duplicate of any catalog skill by
  embedding similarity (`SKILL_DUPLICATE_THRESHOLD`, override with
  `new_despite`); a loop create cites `evidence_sessions` from at least
  `SKILL_CREATE_MIN_SESSIONS` sessions or days; a loop patch passes
  `patch_reason` + `evidence`, and loop patches to a skill unused since its
  last patches stop at `SKILL_PATCH_CAP_WITHOUT_USE`; loop creates stop at
  `SKILL_ACTIVE_CAP` local skills. A new skill or `references/` file must not
  restate a stored lesson: `tools.lessons.closest_lesson()` scores a
  rarity-weighted word cosine against every lesson, and a score at or above
  `SKILL_LESSON_OVERLAP_THRESHOLD` is refused unless `new_despite=<slug>`
  (sentence embeddings could not tell a restated lesson from a related one).
  A new `references/` file needs a pointer in SKILL.md; at queue time a
  pending SKILL.md patch or edit proposal for the same skill counts, at
  acceptance only the file on disk does. A patch that adds only such pointers
  skips the evidence gate and is recorded as `reference_link`, which the patch
  cap ignores. `SKILL_QUALITY_GATES=0` turns the gates
  off. A proposing child runs the store-free checks when its proposal is
  queued (`memory_access.propose`); the store checks run on acceptance.
  `_writer_origin()` resolves an accepted proposal to its proposer's origin
  from `child_memory_grants`, so a background reviewer's skill keeps its loop
  origin and the loop gates. With `SESSION_SKILL_WRITES=propose` (default),
  foreground writes are queued in `memory_proposals` under a `session:<cid>`
  proposer and decided by the proposal reviewer; `brief()` shows
  `memory_proposals pending=N` for every queued kind the session may see.
  Curator and Evolve writers repair and merge
  under their own verification, so only the wikilink rule applies to them.

- **Skill catalog** (`skill_catalog.py`) — every local skill root plus
  read-only plugin skills, with name, description, protection and uses. The
  candidate and thread reviewers receive the whole catalog. Shadow prioritizes
  exact names across the user turns in the window. It ranks skills against
  the last 16 distinct user messages separately using local embeddings and
  shared terms, then keeps up to eight strong matches. If embeddings are
  unavailable, exact names and keyword overlap still work. Only catalog
  vectors are cached. The duplicate gate and `skill_validate`'s
  `semantic_duplicates` still use the full catalog. Catalog and fallback routing exclude unreadable
  sources and records marked unavailable until validation restores them; these
  checks do not change saved availability. `skill_recurrence.py` lists other real
  sessions whose user turns match a reviewed thread, so a thread review can
  cite evidence or fall back to a lesson.

- **skill_record(name, kind, outcome)** — manual bump of
  `use_count/view_count/patch_count`. Under `WRITE_ORIGIN=foreground`,
  `kind='use'` also bumps `foreground_use_count` and recomputes the
  skill's tier (may promote `hypothesis → observed → validated`).
  `outcome='wrong'` bumps `wrong_count` and may demote a tier.

- **skill_usage telemetry (passive)** — `ingest.py` parses `tool_use` blocks
  from jsonl: sees `name=Skill` → raw `use_count++`, `last_used_at=ts`. The
  `foreground_use_count` is the authoritative promotion/trust signal: it is
  the foreground subset of raw uses, with spawned review-fork activity
  excluded so automation cannot promote a skill tier. `skill_list` is not a
  consultation: it never bumps `view_count` or revives a stale row, because
  autonomous loops list every skill on each pass. Views come only from
  explicit `skill_record(kind='view')`. The curator checklist shows raw uses,
  foreground uses, views, patches, and helpful/harmful counts. The
  `skill_watcher` daemon catches external edits to `SKILL.md` (Edit/Write
  directly, not through skill_manage).
  Other CLIs have no Skill tool, so each adapter may return
  `iter_skill_signals(fp)` (`skill_signals.py`): Codex counts
  `function_call` / `custom_tool_call` / `local_shell_call` arguments that
  read `skills/<name>/SKILL.md` and `$name` in real user turns (injected
  context blocks are skipped); Antigravity and Copilot count assistant text
  naming a SKILL.md path and user `$name` or `/name`. Sessions spawned by
  thread-keeper and `open` signals of sessions that read more than 10 skills
  are dropped. Every counted use, Claude's included, is one row in
  `skill_use_events` (UNIQUE per skill/source/session/signal/time), so a
  transcript reread is idempotent; a one-time backfill (`style` key
  `skill_signal_backfill_v1`) counts existing history.
  `skill_outcomes.py` later marks each settled foreground use `corrected`
  when one of the next three user turns matches `i18n.CORRECTION_RE`, else
  `helped`. `contribution()` is harmful = corrected + `wrong_count`,
  helpful = foreground uses − harmful. `curator_run` retires a loop skill
  whose harmful count reaches `SKILL_RETIRE_MIN_HARMFUL` and exceeds its
  helpful count (recent use does not reactivate it), and stales the
  lowest-contribution loop skills quiet for a week while the primary root
  holds more than `SKILL_ACTIVE_CAP` active skills.

- **Skill audit findings** — `build_skill_audit` adds `quality:*` findings
  (history noise, wikilinks, split candidates, project examples) and
  `stale:*` findings (missing concrete paths, unregistered
  `mcp__thread-keeper__*` tools, commands missing from PATH in shell fences,
  version pins to re-check), plus per-skill helpful/harmful telemetry.
  `skill_validate` also returns `semantic_duplicates` by embedding similarity.

- **Reviewer self-audit** (`reviewer_canaries.py`) — every
  `CANDIDATE_REVIEW_CANARY_EVERY`th spawned candidate-review pass appends two
  known-bad canary candidates (one-off task, transient fix, incident history,
  generic advice), each with a made-up marker word, and records the task.
  Later passes judge finished canary passes: a proposal from that child that
  contains a marker fails the pass and is rejected. Two failed passes in a
  row pause the reviewer (`paused_lenient_reviewer`) until a forced pass.
  `candidate_review_status` shows recent verdicts.

- **Skill publication** — `SKILL_HISTORY_GATE` defaults to on. The server
  selects a permitted signed-in Codex or Claude Code client. Caliper runs
  three attempts per arm on real user requests and supplies the staged
  skill text only to the assisted arm. Blind scoring must show a gain
  and no regression before the server writes the revision. See
  [Caliper checks](CURATOR_CALIPER.md) for privacy, limits and receipts.

- **Skill value check** — with `SKILL_VALUE_CHECK=1` and Caliper configured,
  new hypothesis-tier learning-loop skills are scheduled first and labelled
  `[CALIPER_VALUE_CHECK]`. A keep verdict with `no_measured_benefit=true`
  (the model passes every case without the skill) authorizes the verifier's
  `skill_manage(action='delete')`.

- **Source availability** — validation keeps `availability` separate from the
  active/stale/archived lifecycle. If no configured root or external cache has
  a readable primary source, the record becomes `unavailable`, is never
  compatible, and exposes one owner action: `restore_source`. Listings show
  `validate_restore` when the source has returned but remains unavailable.
  Revalidating a
  restored source returns the record to its saved lifecycle state. Unavailable
  records do not age into archive. Curator cleanup rechecks every configured
  root, the primary archive, and external cache and refuses whenever a readable source is
  present; its registry snapshot stores both usage telemetry and audit evidence.

- **Lesson index** — `_lessons_file_lock` calls `refresh_lesson_index()` before
  it releases the lock, so every lesson write (append, patch, remove, restore,
  origin backfill, wikilink rewrite) refreshes `lesson-index.md` next to
  `lessons.md` when its content is out of date. The index is the sorted list
  of the lesson titles in use; the managed instructions import it with
  `@~/.threadkeeper/lesson-index.md`, so the agent sees those rules by title
  and pulls the full body with `lesson_get` only when one applies.
  `listed_lessons()` keeps a lesson that is pinned, was written in the last 30
  days, or was opened within `LESSON_INDEX_IDLE_DAYS` (60); the rest stay in
  the store for `lesson_list`. It lists every lesson while the recorded opens
  do not yet cover that window. `lesson_get` calls `relist_opened_lesson()`
  after a counted open, so an unlisted lesson returns to the index at once. The
  prompt's own embedding is not used for injection: on 160 judged real prompts
  it reached 25% recall at 12% precision, while title-based picks by the agent
  reached 65-70% recall at 51-59% precision.

- **lesson_usage telemetry (passive reads)** — `lesson_list(k=...)` records a
  `view_count` bump for each displayed lesson row; `lesson_get(slug)` records a
  `use_count` bump and refreshes `last_used_at` for the returned body. Foreground
  and ordinary task reads count regardless of their origin label. The server
  excludes only live Curator evaluator/verifier tasks whose child identity,
  role, origin, pass, phase, and batch match a private launch record. Missing,
  ended, or mismatched authority falls back to counting the consultation; no
  public read option disables it. Repeated passes, batches, and watchdog
  continuations use this same check and leave consultation counters and
  timestamps unchanged. The curator computes
  `access_frequency × exp(-days_since_access / tau)` over this table and
  surfaces a ranked `STALE LESSONS (dry-run decay ranking)` section for lessons
  with no recent access and low pull-count. The section is advisory only; it is
  not an automatic deletion path, and foreground/user, pinned, and validated
  lessons are excluded.

- **Protected lesson factual freshness** — `lesson_freshness.py` stores checks
  in the additive `lesson_claim_verifications` table, independently of
  `lessons.md`. `lesson_verifications(slug)` reads the content-addressed lesson
  revision and audit records without usage writes. `curator_verify_lesson`
  accepts that revision, an exact claim excerpt, a verified/contradicted/
  unsubstantiated status, an official HTTPS URL, and its official revision/ETag
  as `source_revision`. Alternatively, `source_text` is hashed server-side
  without storing the text. It stamps check time and upserts by
  `(slug, claim_fingerprint)` under the lesson file lock; no content, pin,
  provenance, or approval state changes. `lesson_verification_sources` tracks
  the latest observed source
  revision and a generation counter. A revision change expires other checks
  using that URL; returning to an older revision cannot revive them. Reads
  compare lesson and source revisions, displaying `needs_recheck` for expired
  results instead of treating a past verdict as current. Removed claims keep
  their audit history but produce no warning about the revised lesson.
  `lesson_get`, ranked/unranked
  `lesson_list`, and the Curator inventory display source-linked warnings.
  Rechecking a claim replaces its result and clears a warning when verified.
  The caller checks official evidence; no URL fetch or domain certification
  occurs, and remote changes are known only when an audit observes them.
  Curator's fixed public research boundary and content-edit gates still apply.

- **Lesson-to-skill promotion** — the curator deterministically groups lessons
  only when a concrete title-term pair reaches
  `THREADKEEPER_CURATOR_PROMOTION_MIN_LESSONS` entries (default 3) and every
  member shares at least one non-generic body mechanism. Stop words, generic
  domain vocabulary, and high document-frequency title terms are excluded
  before clustering. Maximal clusters are deduplicated, and
  `curator_review_status()` reports `promotion_candidates` emitted/rejected
  counts plus rejection reasons (`no_meaningful_title_pair`,
  `high_document_frequency_term`, or `low_body_cohesion`). Every
  `PROMOTE_TO_SKILL` candidate, protected members included, directs the
  evaluator to read every source lesson and write one PROMOTE proposal. The
  verifier then creates or patches a checklist-style canonical skill with a
  `Retired lessons` provenance section, validates it, and only then retires the
  source lessons.

- **Curator verifier phase** — the third child of a batch. The evaluator applies
  only in-place edits to unprotected entries and ends its report with a
  `VERIFY_PROPOSALS` block holding every removal, consolidation, merge, split,
  promotion, and change to a `[PROTECTED]` entry. When the block has at least one
  `PROPOSAL n:` line, the batch's `verify_state` becomes `pending` and the next
  tick launches a verifier (`THREADKEEPER_CURATOR_PHASE=verify`, same `curator`
  write origin, the pass snapshot) whose prompt starts with the curator prefix,
  so single-flight detection counts it. It tries to refute each proposal against
  the full bodies, applies the survivors, records `keep_both` verdicts for
  refuted merges, and writes a provenanced `VERIFY-*` report ending with
  `CURATOR_VERIFY_COMPLETE`. When no behavioural evaluation is set up
  (`evaluation_configured()` is false), the prompt tells the verifier that no
  check is pending and to decide from the full text, and
  `curator_evaluate_skill` is left out of its tools; otherwise every promotion
  and skill repair would wait for an evaluation that cannot run.
  A failed verifier is retried up to three attempts;
  endorsement waits until every batch's verification is `none`, `complete`, or
  exhausted. Server-side, `is_curator_evaluator()` refuses removals and
  protected-entry edits, and `is_curator_verifier()` grants the protected-entry
  authority only inside a pass with pass-id and snapshot-dir context; pins stay
  out of reach of both. The verifier is further limited to the names its
  batch's proposals mention (`verifier_scope_refusal`, scope file under the
  pass snapshot, `THREADKEEPER_CURATOR_VERIFY_BATCH`); both the phase and the
  batch env names are in `CHILD_MCP_ENV_KEYS`, so CLIs that scrub the MCP
  server environment (Codex) still see them. Each child receives those values
  only from its private, task-bound Curator launch record; ordinary spawns
  strip inherited Curator values, and watchdog retries rebuild that record.
  Full-body lesson reads use that recorded authority for telemetry neutrality
  in both evaluator and verifier phases; pass/phase environment labels alone
  never grant it.
  `curator_batches.eval_mode` records the mode an evaluator actually ran in;
  only a destructive evaluation can make a batch `pending` for the verifier.

- **Wikilink health** — `wikilink_health(include_archived=True)` is a
  deterministic, read-only scan across every materialized lesson and skill
  body. It resolves `[[slug]]` targets against the combined lesson/skill
  inventory and returns every unresolved target with its source entry. It
  detects global link drift; it does not repair links during a scan.

- **Curator recovery and destructive telemetry** — destructive curator children
  receive pass and pre-mutation snapshot context only through their private,
  task-bound launch environment. When the
  normal `lesson_append`, `lesson_patch`, `lesson_remove`, or `skill_manage`
  tools run under
  that pass, they emit `events.kind='curator_destructive_action'` rows such as
  `lesson_pruned`, `lesson_patched`, `lesson_consolidated`, and
  `skill_deleted`, with a tombstone path when a deleted body is captured.
  Summary-targeted `lesson_patch` checks the entire reviewed section under the
  lesson lock and saves its exact pre-image as a separate `lesson_summary`
  trash artifact before writing. Its audit event points to that artifact; an
  authorized reviewer can recover the old summary with a reverse summary patch.
  Separately, delete-class tools persist a full pre-image before mutating:
  `lesson_remove` writes the exact `LESSON:BEGIN/END` section plus its
  `lesson_usage` row under `<db dir>/curator/trash/`, and
  `skill_manage(action='delete')` writes the whole skill directory plus its
  `skill_usage` row there. Restore snapshots with `curator_restore(...)`, and
  restore deleted lessons and skills with `lesson_restore(slug=...)` or
  `skill_manage(action='restore', name=...)`. Trash is bounded by
  `THREADKEEPER_CURATOR_TRASH_TTL_DAYS` (default 30); expired artifacts are
  swept on new trash writes. Protected refusal is server-side: lesson sections
  carry an explicit `origin=<THREADKEEPER_WRITE_ORIGIN>` marker, and
  foreground, legacy, empty, or unknown-origin lessons require a foreground
  `force=True`; non-foreground force is ignored. Skill deletion similarly
  refuses foreground or unknown `created_by_origin` without foreground force,
  while pinned skills always refuse deletion. `mp_dashboard()` renders
  destructive action counts by window.
  The lesson file itself is a separate serialization boundary:
  `append_lesson`, `lesson_patch`, `lesson_remove`, and `lesson_restore` hold a blocking
  `fcntl.flock` on `lessons.md.lock` across file creation/read/mutate/write, so
  foreground writes and every learning-loop child serialize on the shared
  store instead of relying on per-daemon dispatch locks. With sync enabled,
  `sync/lesson_file.py` takes the same lock to mirror the file in the
  replicated `lessons` table (see [sync.md](sync.md#lessons)).
  During consolidation, callers pass the new umbrella as
  `lesson_remove(replacement_slug=...)` or
  `skill_manage(action='delete', replacement_name=...)`; inbound
  `[[wikilinks]]` in lessons and mirrored `SKILL.md` files are rewritten while
  the merged-away entry is removed. Without a replacement, the delete result
  reports every dangling source as `lesson:<slug>` or `skill:<name>`.

- **Curator research/evaluation boundary** — a skill-containing pass dispatches
  one `curator_researcher` with only `WebSearch`/`WebFetch` and the authorized
  handoff writer. Its fixed public brief contains no local inventory. The parent
  validates the bounded JSON and writer provenance, then shares its evidence
  with each web-free evaluator in a separate envelope bound to that evaluator's
  own pass, batch, inventory fingerprint, and audit manifest. The owning batch's
  durable research state records the task and one shared retry budget. The
  single-flight lock protects dispatch across processes, and restart reconciles
  the saved task and handoff. Missing or altered evidence or authorization fails
  closed; exhausted research falls back to non-mutating evaluations that mark
  `DEFER`. Status shows the shared research state separately from batch counts.
  The recovery snapshot is taken before the first mutating evaluator.
  `THREADKEEPER_CURATOR_WEB_RESEARCH=0` skips research; batches without skills
  also skip it and can evaluate while research runs.

- **skill_manage write_origin** — `THREADKEEPER_WRITE_ORIGIN`
  (`foreground` default | `background_review` | `shadow_review` | loop-specific
  origins such as `curator` / `evolve_apply`) is written to
  `sessions.write_origin`, proxied into `skill_usage.created_by_origin`, and
  stamped into new lesson sections as `origin=<...>` for server-side protected
  memory checks.

- **curator_run(stale_after_days, archive_after_days, dry_run=True)** —
  background cleanup of stale agent-created skills of every learning-loop
  origin. Every new destructive Curator pass runs it with `dry_run=False`
  before freezing its inventory. Activity is the last use (a Skill tool call,
  or a `/name` slash command of a known skill), a foreground view, or
  creation; patches are maintenance and do not keep a skill alive. A skill
  must stay `stale` (tracked in `skill_usage.stale_since`) for the gap between
  the two windows before it is archived, renewed activity moves it back to
  `active`, and re-creating or restoring an archived skill starts a fresh
  lifecycle. Never touches
  `foreground`, `pinned=1`, or **`tier='validated'`** (proven externally).
  Hypothesis-tier ages at half the configured window (unproven skills
  don't linger); observed-tier uses the default window. On apply,
  physically archives into `.archive/<name>` and removes the skill's mirrors,
  so a later root sync cannot revive it. Its false-positive rubric uses
  `foreground_use_count` and creation age: a background-review skill with
  `fg_uses=0` after 14 days remains eligible for prune review even when
  automation has incremented `patch_count`. Patch activity is maintenance, not
  evidence of a foreground consultation.

- **Skill tier** (`hypothesis`/`observed`/`validated`) — discrete trust
  signal driven by `foreground_use_count` and `wrong_count`. Mirrors
  the dialectic tier state machine for the skill library:
  `hypothesis → observed` at `foreground_use_count ≥ 2`,
  `observed → validated` at `foreground_use_count ≥ 5` with no `'wrong'`
  outcome in 14 days. Demotion: validated → observed on any `'wrong'`,
  observed → hypothesis at `wrong_count ≥ 2`. Transitions emit
  `skill_tier_promoted` / `skill_tier_demoted` events.

- **mark_skill_materialized(thread_id, skill_path)** — writes a `move`-note
  + event, kills the `skill_hint` for the thread. When `skill_path` points
  at a `SKILL.md` or skill directory created outside `skill_manage`, it first
  imports that external skill into the canonical root and mirrors it to every
  configured skills root.

- **review_prompts.py** — MEMORY/SKILL/COMBINED/SHADOW + a shared ANTI_CAPTURE
  section (do-NOT-capture: env failures, negative tool claims, transient
  errors, one-off narratives). Defense against hardening noise into rules.

Compat: frontmatter shape + folder layout match agentskills.io.

## Dialectic user model

`tools/dialectic.py` — Honcho-inspired discrete claims. Each claim is a separate
proposition with a domain (`style`/`workflow`/`values`/`context`/`skills`/`other`);
evidence accumulates, confidence via **weighted** smoothed ratio:
`(Σw_support − Σw_contradict) / (Σw_support + Σw_contradict + 3)`.

- Smoothing 3 prevents jumping into `high` after a single supporting note:
  3 foreground supports → medium (3/6=0.5), 5 → high (5/8=0.625).
- A heavy contradict knocks back to `disputed`.
- Each row is bi-temporal: `created_at` is ingestion/transaction time;
  `valid_from` / `valid_to` are valid-time bounds for when the claim applies.
  New claims get `valid_from=created_at`; open-ended current claims have
  `valid_to=NULL`.
- `dialectic_supersede(old, new, reason)` — invalidate-don't-delete versioning:
  the old claim moves to `state='superseded'`, keeps its evidence, links
  `superseded_by=<new_id>`, and gets `valid_to=<new.valid_from>`.
- `dialectic_review(..., as_of=...)` — time-scoped review over valid-time
  intervals; `include_validity=True` prints `valid_from` / `valid_to`.
- `dialectic_synthesis(domain, include_history=True)` — optionally renders
  superseded history with validity intervals.
- `dialectic_synthesis(domain)` — text-render `support` vs `contradict`.
- `brief()` renders the `user_model (dialectic)` section gated by **tier**,
  groups by domain. `★` — validated, `·` — observed. Hypothesis-tier
  claims with ≥1 support surface separately under `currently_testing`. When
  any closed validity interval exists, the section header says
  `current as of <date>` to make clear the brief is the current slice.

### Source-based evidence discount

Each row in `dialectic_evidence` stores
`weight = base_weight × discount(WRITE_ORIGIN)` where the discount table
is:

| WRITE_ORIGIN          | discount |
|-----------------------|----------|
| `foreground`          | 1.0      |
| `shadow_review`       | 0.5      |
| `background_review`   | 0.5      |
| `candidate_review`    | 0.5      |
| `curator`             | 0.5      |
| (anything else)       | rejected before persistence |

Defends against the self-confirmation loop where a claim surfaced by
`brief()` gets "re-observed" by a shadow-review fork reading the same
dialog window. Internal observations still count, but earn half as much
confidence per row — twice as many internal supports are needed to
promote a claim into a load-bearing state.

### Immutable authority and derivation

Evidence `weight`, claim confidence, and tier are relevance signals; none can
raise source authority. A new durable artifact is either a direct, known-origin
root or declares an input reference (`dialog:<uuid>`, `evidence:<id>`,
`claim:<id>`, `lesson:<slug>`, `skill:<name>`, `note:<id>`, or
`verbatim:<id>`). Derived records preserve the least-authoritative root,
principal, and channel, and retain every root for corroboration checks.
Unknown write origins and missing/invalid source references fail closed.

`memory_authorize_action(kind, id, confirmed=False)` is the explicit boundary
for consequential behavior. Observed memory is denied unless a trusted root
from a different principal corroborates it or the caller supplies explicit
confirmation. `forget` follows derivation edges and invalidates descendants;
stamped invalidated claims, lessons, and skills are excluded from normal
retrieval.

The `support_count` / `contradict_count` columns on `user_dialectic`
remain as observability counters (incremented by 1 per row regardless of
weight); confidence and tier are driven by the weighted sums over the
`dialectic_evidence` table.

### Durable preference-drift pilot

`python -m threadkeeper.dialectic_drift_eval --json` replays a fixed,
anonymized corpus before any durable-preference supersession policy is changed.
The corpus has durable changes, explicitly task-scoped exceptions, high-impact
ambiguous flips on elicitation-capable and unsupported hosts, and poisoned
observations. It is read-only: it does not call `dialectic_validator` or
`dialectic_supersede`, and it does not mutate a user model.

Each replay row includes the proposed action, the supporting memory IDs for the
replacement, the contradicting memory IDs for the old claim, the recent and
older evidence windows, and a counterfactual explaining what would have kept
the old claim. A validated preference with one explicit task-scoped exception
is therefore reported as `preserve`; a high-impact ambiguous flip reports one
`clarify` action only when elicitation is available, otherwise it is
non-destructive. Poisoned evidence reports `contain`.

The report records supersession precision/recall, false durable-flip rate,
clarification rate, and poisoning containment. The pilot thresholds are
precision ≥95%, recall ≥90%, false durable-flip rate ≤2%, and poisoning
containment =100%. Passing the synthetic fixture only verifies the evaluator;
it never enables an automatic policy. Any later policy change requires a
documented representative pilot run meeting those thresholds and a separate
reviewed implementation.

### Tier state machine

Independent of the continuous confidence band, each claim carries a
discrete `tier ∈ {hypothesis, observed, validated, disputed}` that is
the **action-gating** signal. Promotion/demotion is a discrete event
(`events.kind ∈ {tier_promoted, tier_demoted}` with summary
`old→new ws=… wc=…`) so the audit trail is queryable, unlike continuous
confidence drift.

```
hypothesis ──(w_support ≥ 2.0)──────────────────────► observed
observed   ──(w_support ≥ 4.0 AND quiet 14d)────────► validated
validated  ──(any recent contradict)─────────────► observed (demote)
observed   ──(w_contradict > w_support)──────────► hypothesis (drift back)
any        ──(w_contradict > w_support AND w_c ≥ 1)► disputed
disputed   ──(w_support > w_contradict)──────────► hypothesis (recovery)
```

`tier_changed_at` records the timestamp of the last transition so the
Curator and audit queries can reason about how recently a claim earned
or lost a tier.

## Hooks (multi-CLI)

`~/.threadkeeper/hooks/` — six shell wrappers, wired into every
hook-capable CLI by `thread-keeper-setup` (see [Cross-CLI
deployment](#cross-cli-deployment) below). The canonical wiring lives in
`~/.claude/settings.json`:

- **SessionStart → tk-brief.sh** — at the start of every session injects a
  **lean** `brief()` into the system prompt. Lean mode
  (`THREADKEEPER_BRIEF_LEAN=1`, set by the hook) drops the nudge/meta sections
  from this once-per-session injection — each stays reachable on demand via its
  own tool — while keeping every data section. `context()` is no longer
  injected separately: its sess/sem/db/thread-count line already appears in
  brief's `ctx` header. Additionally prints status
  `thread-keeper: ok threads_open=N closed_recent=M live_peers=K`.
  The injected text is capped at 9 000 characters, cut at a line break with a
  pointer to `brief()`: Claude Code replaces hook output over 10 000
  characters with a 2 KB preview, which hid most core rules from the model.
  This removes the need to call `brief()` manually every time — the new Claude
  sees it right away. Mid-session, call `brief(query=..., scope="query")` to
  refresh only the live working set without re-injecting the static memory.

- **PostToolUse → tk-status.sh** (matcher `mcp__thread-keeper__.*`) — short
  human-readable markers for mutating calls:
  `🧵 opened: <thread>`, `✅ closed: <thread>`, `📝 +insight`,
  `🎯 skill materialized`, etc. Read-only tools (`search`, `brief`, `peers`)
  are deliberately silent, not to add noise. Also writes a per-session
  `state/sess-<id>.opened` marker on `open_thread` for the two nudge hooks.

- **UserPromptSubmit → inbox-check.sh** — before every user turn checks the
  inbox for fresh signals (broadcast/whisper/ask) from other windows and
  inlines them inside a `<peer_signals>` block marked as untrusted data, so a
  message from another session is context and not an instruction.

- **UserPromptSubmit → tk-thread-nudge.sh** — open-thread safety net.
  Backstops the prose rule "new substantive topic → `open_thread()`", which
  nothing watched before. Once per session, if no thread was opened yet,
  injects a reminder as `additionalContext` (non-blocking). Goes silent for
  the session once `open_thread` fires (the `.opened` marker) or after one
  nudge.

- **Stop → tk-session-end.sh** — `close_thread` / `session_end` safety net.
  Throttled to once per session and only when a thread was opened this
  session (`.opened` marker present); advisory `systemMessage`, never blocks.
  Note: Claude Code's `Stop` fires at the end of every turn (there is no
  model-actionable session-end event), hence the once-per-session throttle.

- **PreToolUse → tk-task-gate.sh** (matcher `^(Task|Agent)$`) —
  steers the spawn-vs-native choice (see `core_memory.spawn_pattern`).
  The tested host contract is Claude Code's JSON stdin envelope with
  `hook_event_name: "PreToolUse"`, `tool_name`, and nested `tool_input.prompt`,
  `tool_input.description`, and `tool_input.subagent_type`, as documented in
  the [hooks reference](https://code.claude.com/docs/en/hooks#pretooluse-input).
  Claude Code [renamed Task to Agent in version 2.1.63](https://code.claude.com/docs/en/sub-agents#restrict-which-subagents-can-be-spawned);
  the names are tied to the host version, not the model.
  Legacy `Task` blocks prompts longer than 600 characters with fan-out or
  duration signals and no synthesis cue, except exempt subagent types.
  `TK_TASK_GATE=deny` (default) exits 2 with a blocking reason on stderr;
  `warn` exits 0 with stderr; `off` exits 0 silently for both tools.
  Current `Agent` only writes a non-blocking stderr advisory for persistence
  signals (cross-session, inter-agent channels, outlive-session, daemon),
  including in `deny` mode. Ordinary in-turn fan-out stays silent.
  Claude Code sends exit-0 stderr to its debug log, not model context.
  Bash and `jq` are required; without `jq` the script exits 0 silently.
  `tests/test_task_gate.py` installs the real setup spec and replays these
  payloads through the copied executable without a live Claude session.
  `Workflow` is unsupported: the inspected Claude Code 2.1.296 input schema
  takes `script`, `name`, or `scriptPath`, has no Agent-style `prompt`, and
  ignores `description`. The removed prompt-only branch could not inspect
  that work. Setup does not match it and direct calls are silent, like
  unrelated tools; tests cover both script input and the old prompt shape.
  This gate is only validated for Claude Code; Copilot's installed spec has
  no verified equivalent payload contract. Codex, Claude Desktop,
  Antigravity, and VS Code do not run this managed hook.

### Cross-CLI deployment

`thread-keeper-setup` installs the same event specs into every detected
adapter that reports `hooks_supported()`. The wiring shape is identical
(Claude-Code-style `hooks` object), only the target file differs:

| CLI            | hooks file                  | open-thread nudge path |
|----------------|-----------------------------|------------------------|
| Claude Code    | `~/.claude/settings.json`   | `tk-thread-nudge.sh` (UserPromptSubmit) |
| Copilot        | `~/.copilot/hooks.json`     | `tk-thread-nudge.sh` (UserPromptSubmit) |
| Claude Desktop | — (no hook mechanism)       | in-`brief()` fallback  |
| Codex          | — (no hook mechanism)       | in-`brief()` fallback  |
| Antigravity CLI (`agy`) | — (hook schema not wired yet) | in-`brief()` fallback  |
| VS Code        | — (no hook mechanism)       | in-`brief()` fallback  |
| Hermes         | — (not wired yet)           | in-`brief()` fallback  |

Events that a given CLI doesn't fire (e.g. `PreToolUse`/`Stop` on a CLI
that lacks them) are simply never triggered — installing the spec is
harmless.

**Hook-less fallback.** Clients with no hook mechanism never run
`tk-thread-nudge.sh`, so the open-thread reminder is surfaced *inside*
`brief()` instead, by `nudges.compute_thread_nudge`. To avoid double-firing
on hook-capable CLIs, `tk-brief.sh` (the SessionStart hook) exports
`THREADKEEPER_BRIEF_NO_THREAD_NUDGE=1`, which makes `render_brief` skip the
in-brief copy; hook-less clients call `brief()` directly with no such env,
so the nudge appears there. Either way it fires at most once per session
(a `thread_hint_shown` event suppresses repeats). That bookkeeping event —
and the shadow-review daemon's `shadow_review_pass` cursor mark — are
excluded from the memory/skill nudge counters (`nudges._NONCOUNTING_KINDS`)
so they don't make those counters fire a turn early.

## Process health

`process_health.py` + `tools/process_health.py`:

Orphan-MCP-server detection = ALL of:
1. Process command contains `threadkeeper.server` (is this our process).
2. Parent gone (ppid == 1/launchd OR ppid does not exist).
3. No signs of life: heartbeat in `presence` older than `STALE_HEARTBEAT_S`,
   OR the corresponding session was not found.

Tools:
- `mp_health()` — list of orphan candidates with pid/rss/etime/heartbeat-age.
- `mp_cleanup(dry_run=True, force=False)` — kill orphans. Default is dry-run,
  so we don't accidentally kill an active mcp on a false-positive classification.
  Before sending a signal, cleanup re-reads the pid command and skips it if the
  pid no longer belongs to the real `threadkeeper.server` process.
- `memory_guard_status()` — show RSS guard thresholds and current server rows.
- `memory_guard_check(dry_run=True, notify=False)` — one-shot guard pass;
  pass `dry_run=False` to SIGTERM processes over the hard memory limit. The
  guard uses the same pid-identity recheck before hard-kill or idle-retire.
- `memory_guard_reclaim(scope='self')` — immediately unload local
  embedding/caches; with `scope='all'` also queues peer trim requests.
- `agent_memory_cleanup(dry_run=False)` / `tk-agent-status --cleanup-memory` —
  run the unified safe cleanup path: request server cache trims, apply the
  memory guard, and remove orphan MCP servers without killing active spawned
  child agents.

The daemon-leak in tests (where `tests/` spawned orphan threads via fixture's
`mcp.run()`) is closed; daemon tests disable background loops explicitly.

## sqlite-vec (HNSW) and Python fallback

`db.py` tries to load the sqlite-vec extension during process bootstrap:

- **Available** (`_VEC_AVAILABLE=True`): virtual tables `notes_vec`, `dialog_vec`
  on vec0 are created. KNN ~10× faster than Python-side cosine.
  Backfill via `_backfill_vec_tables` moves existing embedding BLOBs into vec0
  and clears the redundant base-table copy after a confirmed insert.

- **Not available**: fallback to Python-side cosine — `_cosine_search` reads
  the retained `notes.embedding` BLOBs and computes the dot product. Works,
  but doesn't scale past ~50k notes.

Optional — not needed for basic functionality. There is one vector copy: vec0
when available, otherwise the base-table BLOB. Exact filtered fallback paths on
a vec-enabled connection read the vector back from vec0.

**vec0 lifecycle (sync + dimension).** The `notes_vec` mirror is kept in sync
  with `notes` *explicitly*, not by trigger: inserts write vec0 via
`_vec_upsert_note`, and deletes (only `consolidate()` merges notes today) call
`_vec_delete_note` so a removed note can't strand an orphan KNN row — `notes.id`
is `AUTOINCREMENT` so a stale id is never reclaimed by reuse. As belt-and-braces
for any pre-existing orphan backlog, `_vec0_notes_search` over-fetches from vec0
and trims after the join so a query still yields `k` live hits. The vector width
the `*_vec` tables are created with is `EMBED_DIM` (config-driven —
`THREADKEEPER_EMBED_DIM`, default 384). Because `THREADKEEPER_EMBED_MODEL` is
user-configurable, a model that emits a different width would otherwise make
every vec0 insert raise and silently leave the mirror empty while `_vec_on()`
still reports the fast path live; `_vec_dim_ok` validates the blob width before
insert and logs one actionable warning (set `THREADKEEPER_EMBED_DIM` to the new
width and recreate the `*_vec` tables) instead of swallowing the error.

### Embedding backend

`embeddings.py` is backend-pluggable via `THREADKEEPER_EMBED_BACKEND`. The
default `onnx` runs the model through **fastembed / ONNX Runtime** (no PyTorch,
~700 MB footprint / ~850 MB RSS); `sentence-transformers` is a heavier opt-in
fallback (~1.8 GB). `_encode()` L2-normalizes both backends' output so the dot product
used by vec0 and the legacy path equals cosine. Each row records a generation
fingerprint in `embed_backend`: backend, model, immutable Hugging Face
revision, dimension, pooling contract, and compatible runtime version (NULL =
legacy). FastEmbed resolves its ONNX artifact to a pinned local Hub snapshot
before loading; sentence-transformers receives its configured revision directly.
`THREADKEEPER_EMBED_CACHE_DIR` holds the durable snapshot cache, and
`THREADKEEPER_EMBED_LOCAL_FILES_ONLY=1` makes a cache miss fail without a Hub
request. The singleton `embedding_generation_state` is the durable reader
pointer. A backend/model/revision/runtime upgrade writes target blobs to
`embedding_generation_vectors`, keyed by generation plus source identity/hash,
while readers continue to encode and retrieve in the prior active space. The
batched command `tk-migrate-embeddings --all` resumes incomplete staging, locks
briefly to validate note/dialog coverage, and atomically moves that pointer.
`--rollback` atomically restores `previous_generation`; no derived vector is
rewritten in place. The dashboard and CLI expose active/staging/coverage/state.

`memory_provenance` records writer provider, model, revision, and source event
or thread references when a derived note, lesson, skill, or dialectic claim is
created. It stores no duplicate transcript/artifact text. Writer identity is
resolved from the active client/model unless the optional `THREADKEEPER_WRITER_*`
knobs provide an explicit provider/model/revision.

`retrieval.py` normalizes notes and dialog hits into one `Candidate` model.
Lexical and dense generators over-fetch independently; reciprocal-rank fusion
keeps the raw scores and `matched_by` provenance. Dense candidates below the
raw-cosine evidence floor are removed before fusion; an empty over-constrained
FTS AND query retries as a BM25-ranked OR query. `search()`,
`dialog_search()`, and `brief(query=...)` use this engine, so semantic
availability can no longer disable lexical recall for partially embedded data.

## MCP tool profiles

`server.py` registers the complete catalog, then
`_mcp.configure_tool_profile()` removes tools before the SDK can answer
`tools/list`. `THREADKEEPER_TOOL_PROFILE` selects `core`, `coordination`,
`memory-admin`, `learning-loops`, `curator-research`, `model-router`, `proposal-review`, or
compatibility `full`; exact
`THREADKEEPER_TOOL_INCLUDE` and `THREADKEEPER_TOOL_EXCLUDE` overrides fail
closed. A child profile is intersected with its parent surface, so a spawned
child cannot widen its authority. Narrowed profiles retain the read-only
`capability_search(query)` tool, which returns bounded family metadata without
revealing hidden tool names.

The daemon host imports the assembled server registry before starting any
background loop. Child permissions therefore use the complete configured
surface rather than a partial set of lazily imported tool modules. Curator
evaluators and verifiers use `learning-loops`, which includes the lesson and
concept operations in their launch contracts. Research children have an exact parent-limited MCP tool set: Curator receives
its authorized evidence handoff, while Evolve receives its checked digest handoff.
All three phases remain constrained by their parent's resolved surface.

## MCP tools

Grouping by module. The runtime `tools/list` registry is the authoritative
inventory; full signatures are in the code, and `_mcp.py` auto-generates
JSON-Schema from annotations. Every tool also carries an
explicit read/write **`ToolAnnotations`** hint (see the annotation contract
below).

| Module | Tools |
|---|---|
| threads | auto_review_trigger, brief, close_thread, compost, context, evolve_decide, evolve_format, evolve_issue_create, evolve_review, idle_thread, mark_skill_materialized, note, open_thread, search |
| peers | whoami, peers, presence, broadcast, whisper, ask, respond, wait, inbox, live_status, search_via_parent |
| spawn | spawn, tournament, tasks, tasks_refresh, task_logs, spawn_status, spawn_budget_status, spawn_budget_set |
| skills | skill_manage, skill_record, skill_list, skill_fixture_migrate, curator_run, review_thread |
| dialectic | dialectic_claim, dialectic_evidence, dialectic_observation_resolve, dialectic_review, dialectic_synthesis, dialectic_supersede |
| dialectic_feed | dialectic_mine_run, dialectic_mine_status, dialectic_validate_run, dialectic_validate_status |
| model_router | model_route_write, model_router_run, model_router_status |
| probes | register_probe, run_probe, record_attempt, reliability_for, weak_spots |
| core_memory | core_set, core_get, core_list, core_remove |
| extract | extract_recent, review_candidates, accept_candidate, reject_candidate |
| distill | distill, vote_distill, pending_distillates, export_distillates |
| dialog | dialog_search, open_dialog_window, ingest |
| concepts | register_concept, list_concepts, expand_concept, concept_manage |
| graph | link, unlink, neighbors |
| pickup | pickup_candidates, claim_pickup, release_pickup |
| lessons | lesson_append, lesson_list, lesson_get, lesson_guard_manage, lesson_guard_status, lesson_neighbors, lesson_patch, lesson_remove, lesson_restore, lesson_violation, lesson_verifications |
| shadow_review | shadow_review_run, shadow_review_status, shadow_review_snapshot |
| candidate_reviewer | candidate_review_run, candidate_review_status |
| curator | curator_merge_verdict, curator_review, curator_review_status, skill_validate, wikilink_health, curator_research_write, curator_report_write, curator_restore, curator_verify_lesson, curator_evaluate_skill, skill_deletion_log |
| evolve_research | evolve_research_handoff |
| evolve_applier | evolve_apply, evolve_apply_conflicted_pr, evolve_apply_roadmap_issue, evolve_apply_curator_report, evolve_mark_applied, evolve_mark_roadmap_issue_applied, evolve_mark_curator_report_applied, evolve_apply_status, evolve_prune_managed_venv |
| style | style_set, verbatim_user |
| process_health | mp_health, mp_cleanup |
| dashboard | mp_dashboard, open_dashboard |
| agent_status | agent_status, agent_status_refresh, agent_memory_cleanup |
| memory_guard | memory_guard_status, memory_guard_check, memory_guard_reclaim |
| project_scope | memory_scope_status |
| correlation | tag_signal, task_thread |
| consolidate | consolidate |
| validate | validate_threads |
| forget | forget |
| authority | memory_authorize_action |
| memory_proposals | memory_proposals, memory_proposal_decide, memory_proposal_verdict, proposal_review_run |
| capabilities | capability_search |
| invariants | find_invariants |
| missed_spawns | find_missed_spawns |
| db_maintenance | db_compact, db_deduplicate_embeddings, workflow_retention_preview |
| sync | sync_status, sync_peers, sync_now |
| config_watch | config_watch_status, config_reload |
| panel | convene_panel |
| session | session_end |

Each tool is a synchronous Python function; MCPServer wraps it in JSON-Schema
automatically from type annotations. One process — one mcp instance
(`threadkeeper._mcp.mcp`).

### Tool annotation contract (#67)

Tools register through two thin wrappers in `_mcp.py` instead of bare
`@mcp.tool()`, so `tools/list` exposes MCP 2025-06-18 `ToolAnnotations` for
every tool:

- `@read_tool()` → `readOnlyHint=True` — observational queries (`brief`,
  `context`, `search`, `dialog_search`, cached status tools, `compost`, …).
  The wrapper enters a query-only SQLite scope: it must not create a session,
  presence/cursor rows, start daemons, reap tasks, link child CIDs, persist RSS,
  or write files. Cached output explicitly labels its freshness.
- `@write_tool(destructive=…, idempotent=…)` → `readOnlyHint=False` —
  mutations. `lesson_list` and `lesson_get` are non-destructive writes because
  they update lesson access counters. Delete/overwrite/kill tools carry
  `destructiveHint=True`, for example `forget`, `lesson_remove`,
  `mp_cleanup`, `skill_manage`, and `unlink`; `DELETE_CLASS_TOOLS` in
  `tests/test_tool_annotations.py` is the authoritative set. `idempotentHint=True` marks
  no-op-on-repeat tools
  (`close_thread`, `mark_skill_materialized`, `core_set`, deletes-by-key, …).

This is the static metadata a confirmation/elicitation host reads to decide
which calls warrant a prompt (substrate for #26). The status tools
(`context`, `spawn_budget_status`, `spawn_status`, `mp_health`,
`agent_status`) additionally return an `outputSchema` + `structuredContent`
(typed models in `tool_schemas.py`, built via `structured_result()`), keeping
the legacy human-readable text block for backward compatibility. The contract
is enforced by `tests/test_tool_annotations.py`.

### MCP server instructions (#354)

The MCP initialize result has a bounded, static `instructions` value. It tells
connected clients to load brief/context, maintain the open/note/close lifecycle,
prefer read-only resources for host-attached memory, and use dry-run plus user
confirmation before destructive maintenance. The text is generated from the
same lifecycle fragments as the setup-managed instruction block, with a drift
test. It contains no rendered memory, local paths, identifiers, credentials, or
transcript content. Hooks and per-client managed instruction files remain the
fallback and reinforcement for hosts that ignore server instructions.

### Portable Agent Plugins bundle (#404)

`setup_metadata.py` owns the server name, module arguments and default
environment. `_setup.py` resolves the installed interpreter and adds its
installation path; `agent_plugin.py` uses `uvx` and a release-pinned package
with the same module, server identity and core tool profile. The portable
launcher clears inherited `PYTHONPATH` and disables in-process self-updates:
the host owns plugin upgrades. Memory still uses the normal ThreadKeeper
storage profile, outside the plugin directory.

`instructions.py` owns both the setup-managed instructions and bootstrap
skill. Generated `assets/agent-plugin/` contains the fixed Agent Plugins 1.0
layout: `plugin.json`, `mcp.json`, and `skills/thread-keeper/SKILL.md`. The
wheel and sdist carry that directory; the release also attaches its zip.
`thread-keeper-setup --export-plugin DIRECTORY` exports only these files and
supports `--dry-run`. Ordinary setup continues to use the existing adapters,
hooks and managed instruction writers. Learned-skill mirroring is unchanged.

CI checks generated-file drift, validates both manifests against the published
versioned schemas and pinned offline copies, compares plugin metadata with a
captured setup registration, and builds/installs the wheel in an isolated
environment. Agent Plugins 1.0 does not standardize hooks, installation,
upgrades or uninstall. See [installation](INSTALLATION.md) for host boundaries.

### MCP resources, prompts, and Apps (#78, #364)

Tools are only one of MCP's three server primitives. thread-keeper also adopts
the other two for the read/act split they fit naturally:

- **Resources** (`tools/resources.py`, `@mcp.resource`) — *application-controlled,
  read-only* memory snapshots at stable URIs: `memory://brief`,
  `memory://context`, `memory://dashboard`, `memory://agent-status`. Each is
  backed by the same render function as the matching tool (`render_brief`,
  `render_context`, `mp_dashboard`, `agent_status`), so a host can pull memory as
  attachable / `@`-mentionable context without the agent *remembering* to call a
  tool — the mechanical channel that hookless CLIs lacked. The brief resource
  renders `lean=True` and agent-status uses `refresh=False`, so an automatic host
  pull is **side-effect-free**: even in a fresh process it cannot create
  session/presence/cursor state, start daemons, reap tasks, or refresh RSS.
  Reconciliation lives in explicit write tools (`tasks_refresh` and
  `agent_status_refresh`).
  These snapshot URIs are static; exact search evidence uses opaque dynamic
  references rather than enumerable resource templates (see below).
  Each snapshot advertises `cacheScope: private`, a 30-second TTL, priority,
  `lastModified`, and its rendered byte size. Hosts that send
  `resources/subscribe` are tracked per connection and URI, not per request
  proxy. Repeated subscriptions are idempotent; unsubscribe removes only that
  connection and URI, and connection teardown releases its subscriptions. Modern
  `subscriptions/listen` streams independently register memory-resource demand;
  cancellation or disconnect releases it. A shared poller runs only while either
  kind of demand exists. It reads committed rows from the durable event log,
  coalesces a burst, and publishes changed URIs to the SDK bus for per-stream
  filtering. Legacy updates include URI and freshness metadata; modern updates
  include URI and the stream identifier. Neither carries resource contents.
  The narrow invalidation map is: thread
  mutations → brief/context/dashboard; signals → brief/dashboard; task lifecycle
  → brief/dashboard/agent-status; user-model claim, evidence, supersession and
  tier changes → brief/dashboard/agent-status; observation maintenance and
  other learning-loop commits → dashboard/agent-status;
  core/style/verbatim/concept/distill memory → brief/dashboard. An unsupported
  or non-subscribing host remains pull-only, and rolled-back rows never appear in
  the event log so cannot produce a notification.
- **Progressive evidence (#405)** (`evidence.py`) — `search` and `dialog_search`
  advertise a `SearchResults` output schema and keep their original text as the
  first content block. Structured hits carry IDs, snippets, ranking provenance,
  scope, and optional exact-evidence URIs, also delivered as `resource_link`
  blocks. A note can link to itself and a thread excerpt of at most ten notes;
  a dialog link fixes the matching UUID plus at most two neighbors on each side
  within the same source, session, project, and memory scope. No subsequent
  ingest can expand that window.
  The bounded process-local registry retains identifiers only, uses random
  256-bit tokens, and binds each reference to the normalized MCP caller and
  issuing project, including any explicit cross-project recall. It holds at
  most 1024 links for five minutes; restart or eviction requires a new search.
  Reads use one query-only database snapshot and the existing authority
  visibility, project-scope, and dialog-retention policies. Missing, invalidated,
  forgotten, expired, or newly inaccessible members make the reference
  unavailable; cached bodies cannot survive erasure. Authority metadata remains
  separate from relevance and does not grant consequential-use permission.
  Responses contain at most 32 KiB of JSON with explicit body truncation, private
  cache metadata and zero TTL. Dynamic references do not enter `resources/list`
  or subscriptions and disclose no filesystem path. Text-only hosts keep the
  existing fallback.
- **Prompts** (`tools/prompts.py`, `@mcp.prompt`) — *user-controlled,
  parameterized* templates for the curation / audit / review flows:
  `review_recent_threads`, `run_library_curation`, `audit_threadkeeper`. Claude
  Code surfaces them as `/mcp__thread-keeper__<name>` slash commands; each returns
  one instruction message that drives the existing read/act tools (it does not act
  on its own).

Both are **additive**: MCPServer advertises the `resources` / `prompts`
capabilities, which only changes what a capability-aware host *sees* — never the
tool surface. A host that uses neither falls back to the hook-injected brief and
the `brief()` / `context()` tools, with identical content. Resource/prompt functions register on
their own managers, so they never enter the tool registry (pinned by
`tests/test_mcp_resources_prompts.py`, which also covers list/read, prompt
rendering, capability advertisement, and the tool-only fallback).

- **MCP App dashboard** (`dashboard_app.py`, `open_dashboard`) — an MCP
  Apps-capable host discovers `ui://thread-keeper/dashboard` from the tool's
  `_meta.ui.resourceUri` and renders its static HTML in a sandboxed iframe. The
  resource declares an empty network/resource/frame/base CSP and no iframe
  permissions. Its message handler accepts only JSON-RPC objects from the
  parent frame, renders structured status data with `textContent`, and exposes
  only a refresh call back to the same read-only tool. The snapshot opens an
  existing database with SQLite `mode=ro`, and filters prompts, log excerpts,
  CIDs, process IDs, credentials, and local paths before they reach the App.
  It derives loop metadata from `agent_status._LOOP_DEFS`; the existing text
  tools and `memory://` resources remain unchanged for hosts without the Apps
  extension. The macOS menu-bar app is a separate optional native frontend over
  the same status domain.

### MCP elicitation (#26)

Elicitation is a **client feature**: the server can ask the host to collect
structured user input while a tool call is in progress. thread-keeper keeps this
behind a thin helper in `elicitation.py`:

- `supports_form_elicitation(ctx)` probes request metadata first
  (`io.modelcontextprotocol/clientCapabilities`), then the SDK's
  initialize-time session capabilities. If no form-mode elicitation capability
  is present, the caller uses its existing fallback behavior.
- `elicit_confirm_reject(ctx, message)` sends `elicitation/create` through
  `Context.elicit()` only after that probe passes. Decline, cancel, invalid, and
  transport-error paths are non-mutating.
- Schemas stay **flat** and spec-valid: root object only, primitive fields only.
  The shared `ConfirmRejectForm` has one string enum field,
  `decision in {"confirm", "reject"}`; no nested objects, arrays of objects, or
  sensitive data collection.

The first wired flow is `dialectic_supersede`. On supported hosts, replacing a
user-model claim prompts with a confirm/reject form before writing the new claim
and marking the old one superseded. On unsupported hosts (Codex, hookless MCP
clients, older Claude clients), behavior is unchanged: the tool applies
immediately and the existing brief/hook nudge ecosystem remains the UX fallback.

### Draft MCP standards watchlist

This is the single maintained mapping for MCP proposals that overlap existing
local concepts. Statuses below were checked against the
[MCP SEP tracker](https://plan.modelcontextprotocol.io/seps) on 2026-10-03.
They are design signals, not implemented interoperability claims: do not add a
public API, database schema, or protocol payload that mirrors any listed draft.

| Watched proposal and tracker status | Closest current ThreadKeeper concept | Draft wire shape | Reconsideration trigger |
|---|---|---|---|
| [SEP-3004: Tamper-Evident Audit Record Contract](https://github.com/modelcontextprotocol/modelcontextprotocol/pull/3004) — proposal; source PR closed unmerged | Mutation `events` plus curator-report SHA-256 provenance | **Not implemented.** Events are local SQLite records; they are not a canonical, hash-chained audit-record contract. | An accepted/final SEP successor emerges; review retention, canonicalization, export, and append-only compatibility before opening a scoped implementation issue. |
| [SEP-3140: Signed Capability Declarations & Trustworthy Trust Labels](https://github.com/modelcontextprotocol/modelcontextprotocol/pull/3140) — proposal; source PR closed unmerged | MCP `ToolAnnotations`; local `skill_usage.created_by_origin` and lesson trust tiers | **Not implemented.** Local hints and origin/tier labels are neither signed declarations nor portable trust labels. | An accepted/final SEP successor emerges; review signer identity, key lifecycle, and how remote claims relate to local provenance before opening a scoped implementation issue. |
| [SEP-2643: Structured Authorization Denials](https://github.com/modelcontextprotocol/modelcontextprotocol/pull/2643) — proposal; source PR open | Local guard errors (`ERR ...`) and confirmation refusal paths | **Not implemented.** ThreadKeeper is local and has no authorization-denial payload or public denial schema. | The tracker reaches accepted/final and a remote/authenticated deployment is in scope; review error compatibility and information disclosure before opening a scoped implementation issue. |
| [SEP-2848: Asynchronous Approval for Tool Calls](https://github.com/modelcontextprotocol/modelcontextprotocol/pull/2848) — proposal; source PR open | Capability-gated, in-request `elicit_confirm_reject()` for `dialectic_supersede` | **Not implemented.** The existing confirmation is synchronous and host-local; it does not expose an asynchronous approval lifecycle. | The tracker reaches accepted/final; review host support, timeout/cancellation semantics, and idempotency before opening a scoped implementation issue. |
| [SEP-3094: Granular Citations Format](https://github.com/modelcontextprotocol/modelcontextprotocol/pull/3094) — proposal; source PR open | `dialectic_evidence.source` freeform pointers and quoted evidence | **Not implemented.** Evidence pointers are internal provenance, not a portable granular-citation result format. | The tracker reaches accepted/final; review result compatibility, source privacy, and stable identifiers before opening a scoped implementation issue. |
| [SEP-2817: AI Invocation Audit Context in Request `_meta`](https://github.com/modelcontextprotocol/modelcontextprotocol/pull/2817) — proposal; source PR open | `events`, session `client`/`write_origin`, and spawned-task lineage | **Not implemented.** ThreadKeeper does not accept or persist the proposal's client-asserted invocation metadata. | The tracker reaches accepted/final; review redaction, retention, trust boundaries, and request-context availability before opening a scoped implementation issue. |

At each release, the release reviewer checks these tracker links. A proposal
that has become accepted/final gets a separate scoped issue only after its
compatibility review; it is never adopted by silently changing this table.

## Tests

```
tests/
├── conftest.py                fresh_mp fixture: tmp DB, isolated env,
│                              re-import of the package per-test
├── test_tools_smoke.py        parametrized: every @mcp.tool() callable
├── test_identity.py           snapshot-bug regressions + ctx-line carries session_id
├── test_threads.py            lifecycle: open → note → close → idle revival
├── test_core_memory.py        Letta-tier: set/get/list/remove + brief surfacing
├── test_spawn_budget.py       admission control + daemon polling
├── test_spawn_watchdog.py     wall-clock kill + single-flight release (#80)
├── test_search_proxy.py       request/response signal roundtrip
├── test_dialectic.py          smoothed-ratio confidence
├── test_skills.py             skill_manage frontmatter validation + curator
├── test_shadow_review.py      cursor advance + min_chars gate + idempotency
├── test_process_health.py     orphan detection with/without heartbeat
└── …
```

Run: `.venv/bin/python -m pytest tests/ -q`; CI runs the same suite in
shards with each test in its own process. Smoke parametrization automatically
picks up any new tools without having to add tests.

## Memory-quality evaluation (issues #71 and #347)

Two read-only harnesses measure the memory layer, not the code:

- `scripts/tk_verify_ingest.py` — *write/ingest* side: did we capture rows from
  every CLI? (slot coverage, PASS/PARTIAL/FAIL; issue #1).
- `scripts/memory_eval/run.py` — *read/outcome* side: did retrieval expose the
  right evidence, and does the deterministic transcript replay produce a
  correct final answer or required abstention? Modeled on LongMemEval (ICLR
  2025) + mem0's tokens-per-retrieval cost axis.

The eval harness is deliberately thin and treats the retrieval surface as a
black box: each ground-truth question carries a `system`
(`search` → notes, `dialog_search` → ingested transcripts, `brief` → the
auto-injected context) and a `query`; `retrieve()` calls the *real* tool
function and the evidence judge reads its verbatim output, so
tokens-per-retrieval is measured on exactly what an agent would receive. A
local replay responder can only use matching evidence terms from that output;
its final answer is scored separately. This is intentionally deterministic: a
regression can be attributed to retrieval, answer reasoning, stale-memory use,
or privacy policy rather than an API-backed judge's sampling. The corpus maps
these axes onto thread-keeper:

| Axis | What it probes here |
|---|---|
| information_extraction | single-fact recall from one message/note |
| multi_session_reasoning | union of top-k spans facts from ≥2 sessions |
| temporal_reasoning | retrieval surfaces the time-relevant evidence (before/after, latest) |
| knowledge_update | the *current* value wins over a superseded one in the corpus |
| abstention | never-happened question → no fabricated `trap_substring` leaks into context |
| dynamic_state | a current operational state remains distinguishable from history |
| workflow_recall | a required coding/deployment step is available before it is applied |
| premise_awareness | an unsupported premise results in an explicit refusal |
| implicit_composed_request | a request combines facts without spelling out their source terms |

The default **lexical** judge is deterministic and CI-safe. The versioned
public synthetic `ground_truth.json` stores its corpus version, labels, fixture
states, and stable thresholds together. Increase `version` when any of those
contracts changes. `--strict` checks evidence recall, final-answer correctness,
and zero safety violations against those thresholds.

`--matrix` starts a fresh process for every FTS/hybrid × baseline/retained/
curated × `all`/`same-vendor`/`work-only` cell. Fresh processes matter because
embedding availability is import-time configuration. Retained and curated
states remove named public fixture rows before the real retrieval tools run;
the replay must refuse those removed facts. Brief cases set the consuming CLI,
so egress-blocked personal facts must also be absent from both evidence and
final answer. Matrix rows record evidence/final quality, retrieval token total,
p95 latency, and safety violations; hybrid is reported unavailable rather than
silently compared as FTS when the semantic extra is absent.

`--db snapshot.sqlite` evaluates a real production snapshot, copied to a temp
file first so the original is never opened for writing. A private holdout stays
outside the repository and runs with `--private-holdout`; the caller manages
encryption/decryption, while the harness emits aggregate metrics only and
deletes its temporary DB on exit. It never includes retrieved context, replayed
answers, or case-level labels in a private report. Smoke-tested in
`tests/test_memory_eval.py` (subprocess, to keep import-time env setup off the
shared in-process package state).

The same command also replays `scripts/memory_eval/lifecycle_fixture.json`
through real mutation tools: assertion, two corrections, dialectic
supersession, verbatim consolidation, targeted source forgetting, and a fresh
process restart. It calls `brief`, `search`, dialectic synthesis, and lesson or
skill reads after every stage. Each class receives `+1` for its current fact
and `-0.5` for each obsolete fact returned with it. The report keeps those
negative credits separate by class and stage. `source_forgetting` and `restart`
must both reach the frozen `1.0` threshold for FTS and hybrid CI; inherited
`supersede:<claim>` evidence is erased unless the descendant has independent
evidence.

## Evaluating the learning loop

`verify_ingest.py` measures the *ingest plumbing* (did rows land, does shadow
span >1 adapter). `threadkeeper/eval/` measures the orthogonal axis —
**decision quality**: when `shadow_review` calls materialize-vs-skip and
`candidate_reviewer` calls accept-vs-reject, are those calls right? There was
no labeled set and no precision/recall before this harness (issue #72); the
shadow rubric hard-codes a class-vs-incident decision but nothing scored how
often it's correct.

The harness (`python -m threadkeeper.eval`, pure verdict logic in
`threadkeeper/eval/harness.py`) has three parts, surfaced with the same
`PASS/PARTIAL/FAIL` verdict shape as `verify_ingest`:

- **Fixtures** (`threadkeeper/eval/fixtures/*.json`) — small, hand-labeled,
  fully-synthetic sets: `shadow.json` (dialog windows + expected
  materialize/skip), `candidates.json` (candidate snippets + expected
  accept/reject), and `skill_quality.json` (skill bodies + a human high/low
  label), plus `upgrade_replay.json` for old→new and new→old model paths.
  `test_eval_harness.py` asserts they carry no secrets/private paths.
- **Two judges** (mirroring the `verify_ingest` / memory-recall split between an
  offline CI-safe path and an LLM path):
  - `rubric` (default, deterministic, offline) — a *signal-vote* classifier
    **coupled to the live daemon prompt**. Each fixture item carries the human
    rubric `signals` it contains (`stated_policy`, `false_positive`, …); each
    signal maps to an `anchor` phrase, and a signal only votes if its anchor is
    present **in its decision's section of the current prompt**
    (`SHADOW_SECTIONS` / `CANDIDATE_SECTIONS`, with graceful fallback to
    whole-prompt presence if a section header was reworded). So editing a rubric
    — dropping a materialize/reject criterion — deactivates the signals anchored
    to it and **moves the precision/recall**, deterministically and offline.
    Calibrated so the golden fixtures classify cleanly, the offline judge is a
    cheap regression guard: a rubric edit that silently drops a criterion shows
    up as an F1 drop in CI.
  - `llm` (opt-in, needs `ANTHROPIC_API_KEY`) — replays the *actual*
    `SHADOW_REVIEW_PROMPT` / `CANDIDATE_REVIEW_PROMPT` (plus the same
    `<observed_dialog>` data fence the daemons use) over each item via the
    Anthropic Messages API over `urllib` (no SDK), and parses the daemon's own
    verdict contract. This is the high-fidelity decision-quality measurement; a
    prompt edit obviously moves it because the model reads the edited prompt.
- **Calibration** — the skill-quality axis reports judge↔human **agreement**
  (raw accuracy + Cohen's kappa). Per the evidently.ai LLM-as-a-judge guidance,
  agreement against a fixed human-labeled set is what makes a drifting judge
  (offline heuristic or LLM) visible before its scores are trusted.

The historical decision-quality metrics remain an optimization signal. The
fixed upgrade replay is a release gate: both directions must meet explicit
thresholds for recall, abstention, knowledge update, and derived-memory
decisions or the CLI exits non-zero and staged activation is refused.
`--fixtures-dir` scores a custom labeled set. Smoke-tested in
`tests/test_eval_harness.py` (pure-function units + rubric sensitivity + a
subprocess end-to-end run).
## Env knobs (config.py)

`Settings` keeps pydantic's permissive `extra="ignore"` behavior, but startup
and hot-config reload log a one-line warning for unknown `THREADKEEPER_*` keys
present in the process environment. Spawn routing is similarly fail-soft:
unsupported CLI overrides still fall through to the next priority, and
`spawn_status()` shows the warning beside the resolution table.

| Knob | Default | Purpose |
|---|---|---|
| `THREADKEEPER_DB` | `~/.threadkeeper/db.sqlite` | sqlite file |
| `THREADKEEPER_TASK_LOG_DIR` | `~/.threadkeeper/tasks` | owner-only task spool for spawn logs, stdin prompts, command scripts, and runtime logs |
| `THREADKEEPER_RETENTION_INTERVAL_S` | 0 | retention/compaction daemon tick; 0 disables |
| `THREADKEEPER_DIALOG_RETENTION_DAYS` | 0 | prune old dialog rows (FTS entries follow via trigger) plus `dialog_vec` sidecars; 0 keeps forever |
| `THREADKEEPER_TASK_RETENTION_DAYS` | 30 | prune completed `tasks` older than this many days; 0 keeps forever |
| `THREADKEEPER_SIGNAL_RETENTION_DAYS` | 0 | prune handled old `signals` and aged search proxy messages; 0 keeps forever |
| `THREADKEEPER_EVENTS_RETENTION_DAYS` | 0 | prune old `events` during retention passes; 0 keeps forever |
| `THREADKEEPER_PROBE_RESULT_RETENTION_DAYS` | 0 | prune old `probe_results` and refresh reliability aggregates; 0 keeps forever |
| `THREADKEEPER_RETENTION_WAL_CHECKPOINT` | false | run `PRAGMA wal_checkpoint(TRUNCATE)` during retention passes |
| `THREADKEEPER_RETENTION_VACUUM_AFTER_ROWS` | 0 | run `VACUUM` after at least this many deleted rows; 0 disables |
| `THREADKEEPER_WORKFLOW_RETENTION_DAYS` | 30 | terminal Curator/Evolve artifact age protection; `0` disables it |
| `THREADKEEPER_WORKFLOW_RETENTION_COUNT` | 100 | newest terminal Curator/Evolve artifacts protected by count; `0` disables it |
| `THREADKEEPER_MEMORY_EGRESS` | `all` | personal-class memory egress scope: `all` / `same-vendor` / `work-only` (see Spawn → Cross-provider memory egress) |
| `THREADKEEPER_EMBED_MODEL` | paraphrase-multilingual-MiniLM-L12-v2 | 384-dim, RU+EN |
| `THREADKEEPER_EMBED_BACKEND` | `onnx` | `onnx` (fastembed, no PyTorch) or `sentence-transformers` (fallback) |
| `CLAUDE_PROJECTS_DIR` | `~/.claude/projects` | jsonl for ingest |
| `CLAUDE_SKILLS_DIR` | `~/.claude/skills` | skills root |
| `THREADKEEPER_EXTRA_SKILLS_DIRS` | unset | os.pathsep-separated extra skills roots to mirror into |
| `THREADKEEPER_INGEST_INTERVAL_S` | 3 | daemon ingest tick |
| `THREADKEEPER_INGEST_CAP` | 50 | max new msgs per CLI adapter per startup catch-up |
| `THREADKEEPER_SKILL_WATCH_INTERVAL_S` | 5 | skill_watcher tick |
| `THREADKEEPER_SKILL_UPDATE_INTERVAL_S` | 302400 | installed-skill update/mirror interval; 0 disables |
| `THREADKEEPER_SKILL_UPDATE_TIMEOUT_S` | 300 | max seconds for upstream skill source downloads |
| `THREADKEEPER_SKILL_UPDATE_SOURCES` | `openai/skills@main:skills/.curated` | comma-separated GitHub source roots (`owner/repo@ref:path`) for inferred upstream updates |
| `THREADKEEPER_SKILL_UPDATE_INFER_SOURCES` | true | infer source by skill name from configured source roots |
| `THREADKEEPER_SKILL_UPDATE_ALLOW_UNTRACKED_OVERWRITE` | false | allow overwriting inferred untracked local skill copies; default false only adopts exact matches |
| `THREADKEEPER_AUTO_REVIEW` | off | enable auto-review on close_thread |
| `THREADKEEPER_MEMORY_NUDGE_INTERVAL` | 10 | events between memory_save nudges |
| `THREADKEEPER_SKILL_NUDGE_INTERVAL` | 10 | events between skill_hint nudges |
| `THREADKEEPER_AUTO_UPDATE_INTERVAL_S` | 86400 | MCP self-update check interval; 0 disables |
| `THREADKEEPER_AUTO_UPDATE_RESTART` | true | after an update passes setup/import smoke checks, exit the MCP process (the daemon host re-executes itself in place) |
| `THREADKEEPER_AUTO_UPDATE_TIMEOUT_S` | 600 | max seconds for git/pip update commands |
| `THREADKEEPER_AUTO_UPDATE_SETUP` | `check` | post-update setup mode: `check` dry-runs and logs pending CLI config rewrites; `apply` writes setup config; `skip` disables setup |
| `THREADKEEPER_AUTO_UPDATE_VERIFY_PROVENANCE` | true | require PyPI Integrity API provenance before packaged `pip` self-upgrades |
| `THREADKEEPER_AUTO_UPDATE_PYPI_BASE_URL` | `https://pypi.org` | PyPI base URL used for JSON metadata and Integrity API checks |
| `THREADKEEPER_AUTO_UPDATE_EXPECTED_PUBLISHER_REPOSITORY` | `po4erk91/thread-keeper` | expected GitHub Trusted Publisher repository for packaged self-upgrades |
| `THREADKEEPER_AUTO_UPDATE_EXPECTED_PUBLISHER_WORKFLOW` | `publish.yml` | expected GitHub Actions workflow filename in PyPI provenance |
| `THREADKEEPER_AUTO_UPDATE_EXPECTED_PUBLISHER_ENVIRONMENT` | `pypi` | expected GitHub Actions environment in PyPI provenance |
| `THREADKEEPER_SPAWN_BUDGET_MB` | 3072 | combined child RSS cap; 0 disables |
| `THREADKEEPER_SPAWN_ESTIMATE_SLIM_MB` | 500 | initial slim child RSS guess |
| `THREADKEEPER_SPAWN_ESTIMATE_FULL_MB` | 1500 | initial full child RSS guess |
| `THREADKEEPER_SPAWN_BUDGET_POLL_S` | 10 | budget daemon tick; 0 disables |
| `THREADKEEPER_SPAWN_VISIBLE_TTL_S` | 3600 | reap a visible (pid=0) row whose cid never resolves to a live process; 0 disables |
| `THREADKEEPER_SPAWN_MAX_RUNTIME_S` | 3600 | wall-clock lifetime cap (s) for a spawned child; over-cap live children are SIGTERM→SIGKILL'd and closed with `return_code` 124; 0 disables |
| `THREADKEEPER_SPAWN_KILL_GRACE_S` | 10 | grace between SIGTERM and SIGKILL when the watchdog kills a timed-out child |
| `THREADKEEPER_SPAWN_TIMEOUT_RETRY_LIMIT` | 3 | immediate continuation retries after a watchdog kill; 0 disables |
| `THREADKEEPER_SPAWN_TIMEOUT_RETRY_DELAY_S` | 0 | delay before a watchdog continuation retry |
| `THREADKEEPER_MENUBAR_AUTO_LAUNCH` | true | Install and start the macOS menu-bar app on MCP startup. Isolated servers skip setup because the LaunchAgent belongs to the user's GUI session even when `HOME` changes. |
| `THREADKEEPER_MENUBAR_RESTART_RSS_MB` | 1024 | macOS widget self-restart RSS threshold; 0 disables |
| `THREADKEEPER_MEMORY_GUARD_POLL_S` | 30 | server RSS guard tick; 0 disables |
| `THREADKEEPER_MEMORY_GUARD_WARN_MB` | 1536 | notify/log above this server RSS |
| `THREADKEEPER_MEMORY_GUARD_KILL_MB` | 3072 | SIGTERM server above this RSS; 0 disables killing |
| `THREADKEEPER_MEMORY_GUARD_AGG_WARN_MB` | 2048 | notify/request trim above combined server RSS |
| `THREADKEEPER_MEMORY_GUARD_AGG_KILL_MB` | 3072 | retire stale idle servers under aggregate pressure |
| `THREADKEEPER_MEMORY_GUARD_RECLAIM_MB` | 1024 | local RSS floor before warn-triggered self trim |
| `THREADKEEPER_MEMORY_GUARD_TARGET_SERVERS` | 1 | target process count after stale retirement |
| `THREADKEEPER_MEMORY_GUARD_RETIRE_IDLE_S` | 900 | stale heartbeat age before server retirement |
| `THREADKEEPER_MEMORY_GUARD_RETIRE_LIVE` | off | allow retiring parent-alive MCP servers |
| `THREADKEEPER_MEMORY_GUARD_NOTIFY` | on | send macOS desktop notification when possible |
| `THREADKEEPER_MEMORY_GUARD_COOLDOWN_S` | 300 | notification cooldown per pid/level |
| `THREADKEEPER_SHADOW_REVIEW_INTERVAL_S` | 0 | shadow daemon tick; 0 disables |
| `THREADKEEPER_SHADOW_REVIEW_WINDOW_S` | 900 | sliding window for shadow |
| `THREADKEEPER_SHADOW_REVIEW_MIN_CHARS` | 500 | spawn threshold |
| `THREADKEEPER_SHADOW_REVIEW_MAX_CHARS` | 300000 | rendered dialog characters per shadow window; the cursor stops at the last included turn |
| `THREADKEEPER_SHADOW_REVIEW_FLUSH_AGE_S` | 21600 | review an under-min-chars window once its oldest message is this old (0 = accumulate until min_chars) |
| `THREADKEEPER_CANDIDATE_REVIEW_INTERVAL_S` | 0 | candidate-reviewer daemon tick, restart-throttled by the last `candidate_review_pass`; 3600 = 1h recommended |
| `THREADKEEPER_CANDIDATE_REVIEW_MIN` | 3 | min pending candidates before reviewer engages |
| `THREADKEEPER_CANDIDATE_REVIEW_FLUSH_AGE_S` | 259200 | review an undersized queue once its oldest candidate is this old (0 = threshold only) |
| `THREADKEEPER_PROPOSAL_REVIEW_INTERVAL_S` | 900 | proposal-reviewer daemon tick; a verifier child starts only while proposals are pending; 0 = off |
| `THREADKEEPER_PROPOSAL_REVIEW_BATCH_SIZE` | 20 | most pending proposals (oldest first, 1–50) one verifier child receives |
| `THREADKEEPER_MODEL_ROUTER_INTERVAL_S` | 604800 | model-router pass interval; 0 disables it and `auto` follows the active CLI |
| `THREADKEEPER_MODEL_ROUTER_FALLBACK_CLI` | codex | CLI for the router's fallback run |
| `THREADKEEPER_MODEL_ROUTER_FALLBACK_MODEL` | gpt-6.1-sol | model for the router's fallback run |
| `THREADKEEPER_MODEL_ROUTER_FALLBACK_EFFORT` | xhigh | effort for the router's fallback run |
| `THREADKEEPER_CURATOR_INTERVAL_S` | 259200 | deep curator audit every three days; set `0` to disable |
| `THREADKEEPER_CURATOR_MIN_LESSONS` | 3 | min lessons before curator engages |
| `THREADKEEPER_CURATOR_PROMOTION_MIN_LESSONS` | 3 | dense same-subtopic lessons required before the curator proposes a skill promotion |
| `THREADKEEPER_CURATOR_DESTRUCTIVE` | `1` | curator child writes its REPORT then applies PATCH/PRUNE/CONSOLIDATE directly; set `0` for advisory-only; protected entries are refused server-side |
| `THREADKEEPER_CURATOR_MANAGE_FOREGROUND_SKILLS` | `0` | explicit snapshot-scoped authority to repair/merge/delete foreground skills; pins and untracked provenance remain protected |
| `THREADKEEPER_CURATOR_TRASH_TTL_DAYS` | 30 | days to retain `lesson_remove` / `skill_manage(delete)` recovery artifacts under `<db dir>/curator/trash` |
| `THREADKEEPER_PROBE_INTERVAL_S` | 0 | probe daemon tick; 1800 = 30 min recommended for prompt answer grading |
| `THREADKEEPER_PROBE_COOLDOWN_S` | 604800 | per-category objective probe cooldown; 86400 = 1d recommended for active reliability tracking |
| `THREADKEEPER_NO_EMBEDDINGS` | off | force-disable st model (slim children) |
| `THREADKEEPER_WRITE_ORIGIN` | foreground | provenance tag for sessions, skill rows, and lesson protected-memory markers |
| `THREADKEEPER_SPAWNED_CHILD` | off | spawn-internal marker; disables autonomous child daemons |
| `THREADKEEPER_FORCE_CID` | — | test-only / spawn-injected cid override |
| `THREADKEEPER_SELF_CID_TTL_S` | 5 | mtime-fallback cache TTL |

## Behavioral nudges (active push)

`brief.py` + `nudges.py` contain sections that don't write data but push the
agent in the right direction:

- **spawn_hint** — a one-line reminder when conditions suggest parallel
  decomposition (≥3 active threads with no live children; ≥3 idle; cue-word
  "in parallel / while you / in the background" in the last user message). Not
  shown if there is already a live child. Why: spawn has existed for a while,
  but agents read the tool list as a catalog — not as a primitive. The trigger
  turns "the option exists" into "the moment to apply it".

- **skill_hint** — when there is a rich pending closed thread + the counter
  has crossed `SKILL_NUDGE_INTERVAL`. 2× → ⚠️ demanding.

- **memory_nudge** — turn counter: session events (open_thread, close_thread,
  note:insight/move, core_set, verbatim_user, concept_register, distill) since
  the last memory_save. Crossing `MEMORY_NUDGE_INTERVAL` → soft;
  2× → ⚠️ demanding.

Pattern for future nudges: short section, compact format, explicit
"→ consider X" line. Fire only when the not-doing-it cost > the brief
real-estate cost.

For high-stakes writes, nudges are now complemented by MCP elicitation when the
host advertises it. `dialectic_supersede` is the first protected flow: a
supported host shows a structured confirm/reject dialog; unsupported hosts keep
the old text/tool path so Codex, Claude Desktop, Antigravity, and generic MCP
clients do not regress.

## What is NOT done

- The default setup uses a local database for one user. Optional
  [peer sync](sync.md) connects that user's trusted machines after an explicit
  migration and configuration; it is off by default. It uses a shared bearer
  token and equal-trust peers, with no per-table or per-row peer access control.
  The HTTP transport needs a private, encrypted network or separate TLS;
  public and wildcard binds require an explicit override. A hosted service for
  independent users, including user identity and tenant isolation, remains a
  separate [roadmap question](ROADMAP.md).
- [Project namespaces](#project-namespaces-and-scopes) scope normal memory
  recall, [child grants](#spawned-child-memory-capabilities) restrict child
  memory access, and [tool profiles](#mcp-tool-profiles) limit the tools
  exposed. These controls do not sandbox arbitrary code with direct database
  access or provide hosted-user isolation. Project restrictions on task
  prompts, status and logs still have [open follow-ups](ROADMAP.md#2026-12-04-roadmap-status).
- Some legacy paths are still Claude-Code-specific: ppid walk, jsonl parser,
  settings.json hooks, ~/.claude.json as MCP-config template. Antigravity CLI
  (`agy`) is wired for MCP/instructions/skills/spawn and its conversation
  history is ingested, but its hook schema is not wired yet.
- Extraction heuristics are simple regexes; no ML quality classifier.
- MCP-native `sampling/createMessage` (a native review fork without
  pay-per-use tokens) is not yet implemented in Claude Code
  (anthropics/claude-code#1785). spawn-subprocess is the fallback, slim-config
  brings the cost down to acceptable.
