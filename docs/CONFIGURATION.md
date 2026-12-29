# Configuration

Put settings in `~/.threadkeeper/.env`. Start with [background controls](BACKGROUND.md)
to pause automation or limit spending. The table covers common settings.
For all accepted fields, see [Settings](../threadkeeper/config.py).

[Tool profiles](#mcp-tool-profiles) · [Settings reference](#settings-reference) · [Agent selection](#per-loop-agent-dispatch) · [Auto](#model-router-auto-roles)

If a child cannot see its MCP identity, use the
[safe child MCP forwarding check](CHILD_MCP_DIAGNOSTICS.md). It compares a
synthetic marker with an absent control and reports only presence and a result
code, without a model request or a complete environment capture.

## MCP tool profiles

The server can advertise a role-sized MCP tool surface instead of its full
catalog. Set `THREADKEEPER_TOOL_PROFILE` before server startup, then restart
the host after changing it:

| Profile | Intended surface |
| --- | --- |
| `core` | daily session memory: `brief`, `context`, threads, notes, search, and peer coordination |
| `coordination` | `core` plus child spawning, task status, pickup, and delegated search |
| `memory-admin` | `core` plus durable memory, concepts, lessons, graph links, and explicit erasure |
| `learning-loops` | `core` plus extraction, validation, skills, Curator, probes, and dialectic workflows |
| `curator-research` | only the pass-authorized research handoff writer |
| `model-router` | only the pass-authorized `model_route_write` tool |
| `proposal-review` | Only the verifier verdict for an assigned memory proposal |
| `full` | every registered tool; the compatibility default when no profile is configured |

New `thread-keeper-setup` registrations use `core`. Existing server entries
without the setting retain `full` until you opt in. Add exact, comma-separated
tool names with `THREADKEEPER_TOOL_INCLUDE`, or remove names with
`THREADKEEPER_TOOL_EXCLUDE`; unknown names and contradictory overrides stop the
server rather than exposing an unintended surface.

Spawned children default to `core`; archival, Curator, candidate-review,
shadow-review, probe-runner, and dialectic-validator roles use
`learning-loops`, model-router children use `model-router`, and Evolve audit
and implementation roles request `full`. A router refuses to spawn if its
parent cannot expose the route-write tool. Research workers receive only their
checked handoff tools, subject to the parent surface;
Curator evaluators and verifiers use `learning-loops`.
The background host loads the complete configured tool catalog before starting
any loop, so its children inherit the same resolved surface as MCP-launched
children. The server receives the
parent’s resolved allowlist and intersects it with the child profile, so a
child cannot regain a tool its parent did not expose.
`THREADKEEPER_CHILD_TOOL_PROFILE` explicitly selects a different child profile,
still under that parent constraint. Evolve and Curator check their assignment's
required tools before reserving a worker. A `required_tools_missing` error names
the missing catalog or adapter grants; expose those tools in the parent and
select a child profile that includes them, then retry. Curator does not count
this refusal as a worker attempt. Research keeps its separate restricted
handoff check and never gains privileged write access.

Profiles based on `core` include read-only `capability_search(query)`. It returns
at most six matching capability *families* with a summary and the profile that
would expose them. It does not list hidden concrete tools or enable any action;
use it as the fallback on hosts that lack native deferred tool discovery.

## Settings reference

| Knob | Default | Purpose |
|---|---|---|
| `THREADKEEPER_TOOL_PROFILE` | `full` | MCP registry profile: `core`, `coordination`, `memory-admin`, `learning-loops`, `curator-research`, `model-router`, `proposal-review`, or `full`; read at server start |
| `THREADKEEPER_TOOL_INCLUDE` | "" | exact comma-separated tool names to add to the selected profile; unknown names fail closed |
| `THREADKEEPER_TOOL_EXCLUDE` | "" | exact comma-separated tool names to remove from the selected profile; unknown or overlapping names fail closed |
| `THREADKEEPER_CHILD_TOOL_PROFILE` | role default | spawned-child profile override; always intersected with the parent’s resolved tool surface |
| `THREADKEEPER_DB` | `~/.threadkeeper/db.sqlite` | SQLite file |
| `THREADKEEPER_ISOLATED_DB` | unset | Mark a non-shared database as disposable and skip macOS menu-bar setup (`1` or `true`) |
| `THREADKEEPER_TASK_LOG_DIR` | `~/.threadkeeper/tasks` | owner-only task spool for spawn logs, stdin prompts, command scripts, and small runtime logs |
| `THREADKEEPER_THREAD_JANITOR_INTERVAL_S` | 0 (off) | Check for stale threads (seconds) |
| `THREADKEEPER_DISABLE_BG_DAEMONS` | false | Pause autonomous background work without changing individual schedules |
| `THREADKEEPER_RETENTION_INTERVAL_S` | 0 (off) | SQLite retention/compaction daemon tick; 0 disables the daemon |
| `THREADKEEPER_DIALOG_RETENTION_DAYS` | 0 | prune aged `dialog_messages` (their FTS entries follow via trigger) plus `dialog_vec` sidecars; 0 keeps forever |
| `THREADKEEPER_TASK_RETENTION_DAYS` | 30 | prune completed `tasks` rows older than this many days; 0 keeps forever |
| `THREADKEEPER_SIGNAL_RETENTION_DAYS` | 0 | prune handled old `signals` plus aged `search_request`/`search_response`; 0 keeps forever |
| `THREADKEEPER_EVENTS_RETENTION_DAYS` | 0 | prune old `events` on the retention pass; 0 keeps forever |
| `THREADKEEPER_PROBE_RESULT_RETENTION_DAYS` | 0 | prune old `probe_results` and refresh reliability aggregates; 0 keeps forever |
| `THREADKEEPER_RETENTION_WAL_CHECKPOINT` | false | run `PRAGMA wal_checkpoint(TRUNCATE)` during retention passes |
| `THREADKEEPER_RETENTION_VACUUM_AFTER_ROWS` | 0 | run `VACUUM` after a pass deletes at least this many rows; 0 disables VACUUM |
| `THREADKEEPER_WORKFLOW_RETENTION_DAYS` | 30 | age protection for terminal Curator passes and consumed Evolve research handoffs; `0` disables the age bound |
| `THREADKEEPER_WORKFLOW_RETENTION_COUNT` | 100 | newest terminal Curator passes and research handoffs protected by count; `0` disables the count bound |
| `THREADKEEPER_MEMORY_EGRESS` | `all` | cross-provider scope for personal-class memory (verbatim quotes + dialectic user-model) in `brief()`. `all` = current behavior, egress to whichever vendor backs the consuming CLI. `same-vendor` = personal renders only for Claude/Anthropic, omitted for OpenAI/Google/Microsoft CLIs. `work-only` = personal never rendered, any vendor. See [Memory egress](CLIENTS.md#memory-egress-cross-provider-privacy) |
| `THREADKEEPER_OTEL_ENABLED` | false | enable privacy-safe OTLP tracing only when an endpoint is also configured |
| `THREADKEEPER_OTEL_ENDPOINT` | "" | OTLP/HTTP collector trace endpoint, normally `https://collector.example/v1/traces` |
| `THREADKEEPER_OTEL_EXPORT_TIMEOUT_S` | 2 | collector request timeout; export happens outside the local workflow |
| `THREADKEEPER_OTEL_EXPORT_QUEUE_SIZE` | 256 | bounded per-process span queue (1–2048); oldest queued spans are dropped under pressure |
| `THREADKEEPER_AUTO_REVIEW` | "" (off) | auto-review on `close_thread` |
| `THREADKEEPER_AUTO_UPDATE_INTERVAL_S` | 86400 | MCP self-update check interval; 0 disables |
| `THREADKEEPER_AUTO_UPDATE_RESTART` | "1" | after an update passes setup/import smoke checks, exit the MCP process so its client restarts it on new code; the daemon host re-executes itself in place |
| `THREADKEEPER_AUTO_UPDATE_TIMEOUT_S` | 600 | max seconds for git/pip update commands |
| `THREADKEEPER_AUTO_UPDATE_SETUP` | `check` | post-update setup mode: `check` runs `thread-keeper-setup --dry-run` and logs pending CLI config rewrites without applying them; `apply` gives standing consent to rewrite MCP/hooks/instruction config after updates; `skip` disables the setup step |
| `THREADKEEPER_AUTO_UPDATE_VERIFY_PROVENANCE` | true | require PyPI Integrity API provenance before packaged `pip` self-upgrades |
| `THREADKEEPER_AUTO_UPDATE_PYPI_BASE_URL` | `https://pypi.org` | PyPI base URL used for JSON metadata and Integrity API checks |
| `THREADKEEPER_AUTO_UPDATE_EXPECTED_PUBLISHER_REPOSITORY` | `po4erk91/thread-keeper` | expected GitHub Trusted Publisher repository for packaged self-upgrades |
| `THREADKEEPER_AUTO_UPDATE_EXPECTED_PUBLISHER_WORKFLOW` | `publish.yml` | expected GitHub Actions workflow filename in PyPI provenance |
| `THREADKEEPER_AUTO_UPDATE_EXPECTED_PUBLISHER_ENVIRONMENT` | `pypi` | expected GitHub Actions environment in PyPI provenance |
| `THREADKEEPER_SKILL_UPDATE_INTERVAL_S` | 302400 | installed-skill update/mirror interval; 0 disables |
| `THREADKEEPER_SKILL_UPDATE_TIMEOUT_S` | 300 | max seconds for upstream skill source downloads |
| `THREADKEEPER_SKILL_UPDATE_SOURCES` | `openai/skills@main:skills/.curated` | comma-separated GitHub source roots (`owner/repo@ref:path`) used to infer upstream skill updates |
| `THREADKEEPER_SKILL_UPDATE_INFER_SOURCES` | true | infer upstream source by skill name from configured source roots |
| `THREADKEEPER_SKILL_UPDATE_ALLOW_UNTRACKED_OVERWRITE` | false | allow overwriting inferred untracked local skill copies; default false only adopts exact matches |
| `THREADKEEPER_CONFIG_WATCH_INTERVAL_S` | 2 | hot-config reload: poll the universal `~/.threadkeeper/.env` (every host) + the host CLI's env-block file and re-apply changed env knobs in-process (no CLI restart); 0 disables |
| `THREADKEEPER_CONFIG_WATCH_PATH` | "" | escape hatch: pin ONE settings file to watch (single-file mode); when unset, hybrid mode watches `.env` + the CLI file resolved via host identity |
| `THREADKEEPER_DAEMON_SUPERVISOR_INTERVAL_S` | 30 | daemon-host watchdog cadence; it records thread liveness and restarts enabled learning loops, the spawn watchdog and the memory guard if their threads exit. Set `0` to disable restart supervision while retaining status reporting |
| `THREADKEEPER_DAEMON_STALE_INTERVALS` | 3 | number of configured loop intervals without a completed pass before a live daemon is reported as `stale`; this never kills a running child |
| `THREADKEEPER_SHADOW_REVIEW_INTERVAL_S` | 0 (off) | shadow daemon tick (s). Empty windows and windows containing only known routine user replies advance the ingest cursor without model use |
| `THREADKEEPER_SHADOW_REVIEW_WINDOW_S` | 900 | sliding window for shadow scan (s) |
| `THREADKEEPER_SHADOW_REVIEW_MAX_CHARS` | 300000 | rendered dialog characters one shadow window may carry; a backlog stops there and the next pass continues from the last included turn |
| `THREADKEEPER_EXTRACT_INTERVAL_S` | 0 (off) | extract daemon tick (s); 600 = 10 min recommended; if this exceeds the base window, the daemon extends from the previous successful `extract_pass` cursor so ticks do not leave gaps |
| `THREADKEEPER_EXTRACT_WINDOW_MIN` | 30 | base sliding dialog window per manual extract pass (min); the daemon's first-ever pass also seeds its rowid cursor from this lookback |
| `THREADKEEPER_CANDIDATE_REVIEW_INTERVAL_S` | 0 (off) | candidate-reviewer daemon tick (s), restart-throttled by the last `candidate_review_pass`; 3600 = 1h recommended |
| `THREADKEEPER_CANDIDATE_REVIEW_MIN` | 3 | min pending candidates before reviewer engages |
| `THREADKEEPER_CANDIDATE_REVIEW_FLUSH_AGE_S` | 259200 | age-flush: an undersized pending queue is still reviewed once its oldest candidate is this old (0 = threshold only) |
| `THREADKEEPER_LESSON_VIOLATION_THRESHOLD` | 3 | violations of one lesson inside the window that make it memory-insufficient (recommend a hook) |
| `THREADKEEPER_LESSON_VIOLATION_WINDOW_DAYS` | 90 | window for counting `lesson_violation` records |
| `THREADKEEPER_LESSON_INDEX_IDLE_DAYS` | 60 | the lesson index lists a lesson only while it is new, pinned or was opened within this many days; 0 lists every lesson |
| `THREADKEEPER_CANDIDATE_REVIEW_BATCH_SIZE` | 40 | most pending candidates (oldest first) one reviewer child receives; the rest stay pending for the next pass |
| `THREADKEEPER_PROPOSAL_REVIEW_INTERVAL_S` | 900 | proposal-reviewer daemon tick (s): a verifier child decides queued memory proposals and the server applies its verdicts; a child starts only while proposals are pending. 0 = off (proposals then wait for `memory_proposal_decide`) |
| `THREADKEEPER_PROPOSAL_REVIEW_BATCH_SIZE` | 20 | most pending proposals (oldest first, 1–50) one verifier child receives; the rest are sent on the next pass |
| `THREADKEEPER_LEARNING_LOOP_SKILL_CREATE_LIMIT` | 2 | max new skills one autonomous learning-loop child (`candidate_review`, `shadow_review`, or `background_review`) may create or propose in its session; foreground creation is unaffected |
| `THREADKEEPER_SKILL_QUALITY_GATES` | 1 (on) | write-time skill quality gates (template, history noise, wikilinks, duplicates by meaning, repetition, patch evidence); see [Skill quality gates](LEARNING.md#skill-quality-gates). `0` restores the old unchecked writes |
| `THREADKEEPER_SESSION_SKILL_WRITES` | `propose` | `propose` queues a session agent's skill writes for the proposal reviewer, like background writes; `direct` applies them at once after the same gates |
| `THREADKEEPER_SKILL_DUPLICATE_THRESHOLD` | 0.62 | embedding similarity (name + description) at which a new skill is refused as a duplicate of an installed one; real near-duplicates scored 0.55–0.78 |
| `THREADKEEPER_SKILL_LESSON_OVERLAP_THRESHOLD` | 0.22 | rarity-weighted word similarity at which a new skill or `references/` file is refused as a restatement of a stored lesson (`0` = off); restated lessons scored 0.24–0.30, unrelated new skills 0.16–0.18 |
| `THREADKEEPER_SKILL_PROJECT_TERMS` | "" | comma-separated project names; a shared skill may not mention them, a project skill passes `project=<name>` and names it in its description |
| `THREADKEEPER_SKILL_CREATE_MIN_SESSIONS` | 2 | distinct sessions (or days) a learning-loop create must cite in `evidence_sessions` |
| `THREADKEEPER_SKILL_PATCH_CAP_WITHOUT_USE` | 2 | learning-loop patches allowed to a skill nobody has used since its last patch (`0` = no cap) |
| `THREADKEEPER_SKILL_ACTIVE_CAP` | 100 | active skills in the primary skills root (plugin skills do not count); above it loop writers cannot create and the aging pass stales the lowest-contribution quiet loop skills (`0` = no cap) |
| `THREADKEEPER_SKILL_RETIRE_MIN_HARMFUL` | 3 | corrections plus `wrong` reports after which a used skill retires when they outnumber its clean uses |
| `THREADKEEPER_SKILL_VALUE_CHECK` | 0 (off) | with Caliper configured, Curator checks each new learning-loop skill with and without it first, and removes one that makes no measurable difference. Costs one Caliper comparison per new skill |
| `THREADKEEPER_CANDIDATE_REVIEW_CANARY_EVERY` | 5 | every Nth candidate-review pass carries known-bad canary candidates; a reviewer that proposes them twice in a row is paused (`0` = off) |
| `THREADKEEPER_CURATOR_INTERVAL_S` | 259200 | deep curator audit every three days; set `0` to disable |
| `THREADKEEPER_CURATOR_MANAGE_FOREGROUND_SKILLS` | 0 | let the Curator evaluator make in-place repairs to foreground skills; the verifier changes foreground skills its proposals name regardless, and pinned skills stay protected |
| `THREADKEEPER_CURATOR_MIN_LESSONS` | 3 | min lessons before curator engages |
| `THREADKEEPER_CURATOR_WEB_RESEARCH` | `0` (off) | explicit consent for the isolated Curator web researcher; it receives only fixed public compatibility queries, and decisions that need facts the handoff lacks are marked `DEFER` for a later pass |
| `THREADKEEPER_CURATOR_DESTRUCTIVE` | `1` (on) | curator child writes its REPORT then applies its own PATCH/PRUNE/CONSOLIDATE directly (incl. `lesson_remove` for prune/consolidate); set `0` for advisory REPORT-only. `[PROTECTED]` entries are refused server-side |
| `THREADKEEPER_SKILL_HISTORY_GATE` | 1 (on) | Require better answers on real past tasks before publishing a skill. Uses your existing CLI login and model quota. |
| `THREADKEEPER_CURATOR_CALIPER_DIR` | unset | Override the private receipt location (normally `<db dir>/caliper`) and enable extra Curator benchmarks. |
| `THREADKEEPER_CURATOR_CALIPER_MODEL` | unset | Optional exact model ID. A `claude-` prefix selects Claude Code. Other IDs select Codex. The default uses the available client’s model. |
| `THREADKEEPER_CURATOR_MAX_DESTRUCTIVE_PER_PASS` | 30 | shared server-side ceiling for one destructive Curator pass across `lesson_remove` and `skill_manage(action='delete')`; `0` disables autonomous deletes and foreground deletes bypass it |
| `THREADKEEPER_CURATOR_SNAPSHOT_RETENTION` | 10 | number of destructive curator pre-mutation snapshots to retain under `<reports_dir>/snapshots`; current pass is always retained |
| `THREADKEEPER_CURATOR_TRASH_TTL_DAYS` | 30 | days to retain recovery artifacts under `<db dir>/curator/trash` for `lesson_remove` and `skill_manage(action='delete')`; expired artifacts are swept on new trash writes |
| `THREADKEEPER_PROBE_INTERVAL_S` | 0 (off) | probe daemon tick (s); 1800 = 30 min recommended so finished probe answers are graded promptly |
| `THREADKEEPER_PROBE_COOLDOWN_S` | 604800 | per-category probe cooldown; 86400 = 1d recommended for active reliability tracking |
| `THREADKEEPER_SPAWN_BUDGET_POLL_S` | 10 | Check child memory and time limits (seconds) |
| `THREADKEEPER_SPAWN_BUDGET_MB` | 3072 | combined child RSS cap (MB); 0 disables |
| `THREADKEEPER_SPAWN_PREAPPROVED_TOOLS` | "" (none) | comma-separated tool names (for example `Bash,Edit`), or `*`, that an MCP client may pre-approve for a child through `spawn()` in addition to thread-keeper tools and `Read`, `Glob`, `Grep`; read from the server's environment |
| `THREADKEEPER_ALLOW_BYPASS_PERMISSIONS_SPAWN` | "" (off) | explicit operator override that lets public `spawn()` calls request `permission_mode="bypassPermissions"`; otherwise only private server-owned Evolve launchers can use it |
| `THREADKEEPER_SPAWN_TOKEN_BUDGET` | 0 | recorded 24h child and Caliper token ceiling; 0 disables |
| `THREADKEEPER_SPAWN_COST_BUDGET_USD` | 0 | recorded 24h child and Caliper dollar ceiling; 0 disables |
| `THREADKEEPER_SPAWN_MAX_RUNTIME_S` | 3600 | wall-clock lifetime cap (s) for a spawned child; over-cap live children are SIGTERM→SIGKILL'd and closed with `return_code` 124; 0 disables |
| `THREADKEEPER_SPAWN_KILL_GRACE_S` | 10 | grace between SIGTERM and SIGKILL when the watchdog kills a timed-out child |
| `THREADKEEPER_SPAWN_TIMEOUT_RETRY_LIMIT` | 3 | immediate continuation retries after a watchdog kill; 0 disables |
| `THREADKEEPER_SPAWN_TIMEOUT_RETRY_DELAY_S` | 0 | delay before a watchdog continuation retry |
| `THREADKEEPER_MENUBAR_AUTO_LAUNCH` | true | macOS: auto install/launch status menu-bar app on MCP startup |
| `THREADKEEPER_MENUBAR_RESTART_RSS_MB` | 1024 | macOS widget self-restart RSS threshold; 0 disables |
| `THREADKEEPER_MEMORY_GUARD_POLL_S` | 30 | server RSS guard tick (s); 0 disables |
| `THREADKEEPER_MEMORY_GUARD_WARN_MB` | 1536 | notify/log when a server crosses this RSS |
| `THREADKEEPER_MEMORY_GUARD_KILL_MB` | 3072 | SIGTERM server above this RSS; 0 disables killing |
| `THREADKEEPER_MEMORY_GUARD_AGG_WARN_MB` | 2048 | notify/request trim when all server RSS crosses this |
| `THREADKEEPER_MEMORY_GUARD_AGG_KILL_MB` | 3072 | under aggregate pressure, retire stale idle servers |
| `THREADKEEPER_MEMORY_GUARD_RECLAIM_MB` | 1024 | local RSS floor before warn-triggered self trim |
| `THREADKEEPER_MEMORY_GUARD_EMBED_HOT_S` | 300 | don't unload an embedding model used within this window (an active ingester reloads it seconds later, making the trim net-negative); ineffective reclaims also back off exponentially (30m→4h); 0 disables the hot guard |
| `THREADKEEPER_MEMORY_GUARD_TARGET_SERVERS` | 1 | aggregate-pressure target after retiring stale idle servers |
| `THREADKEEPER_MEMORY_GUARD_RETIRE_IDLE_S` | 900 | heartbeat age before a non-self server is retireable |
| `THREADKEEPER_MEMORY_GUARD_RETIRE_LIVE` | "" (off) | allow retiring parent-alive MCP servers; off protects live clients |
| `THREADKEEPER_MEMORY_GUARD_NOTIFY` | "1" | send macOS desktop notification when possible |
| `THREADKEEPER_INGEST_INTERVAL_S` | 3 | transcript ingest tick (s) |
| `THREADKEEPER_INGEST_DENY_GLOBS` | "" | comma/newline-separated project/CWD paths or shell globs to exclude before transcript content is persisted; literal paths also exclude descendants. `~/.threadkeeper/ingest_denylist.txt` adds one pattern per non-comment line; use `THREADKEEPER_INGEST_DENYLIST_FILE` to relocate it. Active patterns and the cumulative skipped count appear in `mp_dashboard()` |
| `THREADKEEPER_REDACT_DIALOG_SECRETS` | true | scrub common credential-shaped values before transcript text is persisted to `dialog_messages` / `dialog_fts`; set `0` only for rare local debugging where raw transcript fidelity is more important than durable secret protection; the v2 schema migration also scrubs legacy pre-redaction rows in place |
| `THREADKEEPER_HERMES_DIALOG_SOURCES` | `desktop,telegram,tui` | Hermes session sources imported as whole conversations: user prompts and final answers. `none` clears the list. See [Hermes sessions](CLIENTS.md#hermes-sessions) |
| `THREADKEEPER_HERMES_SUMMARY_SOURCES` | "" | Hermes session sources from which only the outcome is imported, for example `kanban,cron,oneshot`. A source in both lists is imported whole |
| `THREADKEEPER_HERMES_SUMMARY_MIN_CHARS` | 200 | skip Hermes outcomes shorter than this many characters |
| `THREADKEEPER_NO_EMBEDDINGS` | "" | force-disable the embedding model (FTS5 + delegate only) |
| `THREADKEEPER_EMBED_BACKEND` | `onnx` | embedding runtime: `onnx` (fastembed, no PyTorch) or `sentence-transformers` (legacy fallback) |
| `THREADKEEPER_EMBED_MODEL` | `paraphrase-multilingual-MiniLM-L12-v2` | 384-dim cross-lingual embedding model |
| `THREADKEEPER_EMBED_REVISION` | backend-specific immutable commit | Hugging Face snapshot pin; set an intentional replacement commit only together with a re-embedding plan |
| `THREADKEEPER_WRITER_PROVIDER` | active client | optional provider identity recorded for newly derived lessons, skills, notes, and claims |
| `THREADKEEPER_WRITER_MODEL` | resolved model / `unknown` | optional writer-model identity recorded with derived-memory provenance |
| `THREADKEEPER_WRITER_REVISION` | `unknown` | optional immutable writer-model revision recorded with derived-memory provenance |
| `THREADKEEPER_EMBED_CACHE_DIR` | `~/.cache/huggingface/hub` | durable Hugging Face snapshot cache |
| `THREADKEEPER_EMBED_LOCAL_FILES_ONLY` | false | require the pinned snapshot in the local Hugging Face cache (offline / air-gapped mode) |
| `THREADKEEPER_SPAWNED_CHILD` | "" | spawn-internal marker; disables autonomous daemons in children |
| `THREADKEEPER_SKILL_NUDGE_INTERVAL` | 10 | events between `skill_hint` nudges |
| `THREADKEEPER_DIALECTIC_MINE_INTERVAL_S` | 0 (off) | dialectic_miner daemon tick (s); 0 disables mechanical observation capture |
| `THREADKEEPER_DIALECTIC_VALIDATE_INTERVAL_S` | 0 (off) | dialectic_validator daemon tick (s); 0 disables LLM-driven claim synthesis |
| `THREADKEEPER_MODEL_ROUTER_INTERVAL_S` | 604800 (weekly) | model-router pass interval (s); 0 disables it and `auto` uses normal defaults |
| `THREADKEEPER_MODEL_ROUTER_FALLBACK_CLI` | codex | CLI for the router's fallback run |
| `THREADKEEPER_MODEL_ROUTER_FALLBACK_MODEL` | gpt-6.1-sol | model for the router's fallback run |
| `THREADKEEPER_MODEL_ROUTER_FALLBACK_EFFORT` | xhigh | effort for the router's fallback run |
| `THREADKEEPER_DIALECTIC_VALIDATE_MIN` | 5 | min buffered observations before validator engages |
| `THREADKEEPER_DIALECTIC_VALIDATE_FLUSH_AGE_S` | 259200 | age-flush: an undersized observation buffer is still validated once its oldest eligible row is this old (0 = threshold only) |
| `THREADKEEPER_DIALECTIC_VALIDATE_BATCH_SIZE` | 50 | max observations sent to one validator child; prevents oversized prompts and drains large queues incrementally |
| `THREADKEEPER_EVOLVE_REVIEW_INTERVAL_S` | 0 (off) | evolve-reviewer polling interval (s). A new cycle requires changed inputs after the previous completed audit. A cycle uses two due passes, read-only web research and then a privileged web-free audit. An incomplete audit retries on the shorter of this interval and one hour |
| `THREADKEEPER_EVOLVE_REVIEW_BACKLOG_MAX` | 25 | max open, not-yet-applied `roadmap`-label issues before the issue-creating audit is skipped and records `backlog_saturated`; skip-labelled and untrusted-author roadmap issues still count; `0` disables the cap |
| `THREADKEEPER_EVOLVE_APPLY_INTERVAL_S` | 0 (off) | evolve-applier daemon tick (s); implements one trusted `roadmap`-labelled GitHub issue at a time, then falls back to Curator reports and promoted legacy evolve suggestions. Empty checks are throttled between intervals; actionable work and manual apply tools still dispatch |
| `THREADKEEPER_EVOLVE_AUTOLAND` | true | land open non-draft PRs authored by the account `gh` acts as: squash-merge one once GitHub reports it up to date with required checks green, and update one that fell behind the base. Applier PRs also get a green draft marked ready, and red checks retried on the newest base before a fix child starts. Other accounts' PRs are never touched. `0`/`false` leaves every merge to a human |
| `THREADKEEPER_EVOLVE_REPO_ROOT` | (auto) | absolute path to the thread-keeper git checkout the evolve reviewer/applier branch, test, and open PRs against. When empty, the repo is resolved automatically: the package's parent dir for an editable `install.sh`, else a managed checkout under the DB dir that is auto-cloned on first use. Set this to pin an explicit checkout |
| `THREADKEEPER_EVOLVE_AUTO_CLONE` | true | auto-provision a managed checkout that runs remote `pip install -e` and tests; set `0`/`false` on shared or multi-user hosts unless that remote-code-execution boundary is explicitly accepted |
| `THREADKEEPER_EVOLVE_REPO_URL` | upstream repo | HTTPS `github.com` source for the managed clone; restart-only, and other hosts/schemes are refused |
| `THREADKEEPER_EVOLVE_REPO_BRANCH` | `main` | branch used only to retrieve the pinned commit; restart-only |
| `THREADKEEPER_EVOLVE_REPO_COMMIT` | `3580726833b6a3d7ed872aa2bc5512552ca94532` | required immutable 40-character commit SHA checked before any managed virtualenv install or test; restart-only |
| `THREADKEEPER_EVOLVE_REPO_MIN_FREE_BYTES` | 5368709120 (5 GiB) | minimum free space required before a managed clone or managed `.venv` is created; `0` disables the preflight |
| `THREADKEEPER_EVOLVE_REPO_PROVISION_LOCK_TIMEOUT_S` | 5 | maximum seconds to wait for another clone/venv provisioning operation before returning `ERR evolve_repo_provisioning_in_progress retry_later=1`; `0` is immediate |
| `THREADKEEPER_EVOLVE_APPLY_SKIP_LABELS` | `blocked,needs-design,wontfix,question,discussion,help wanted` | comma-separated labels that exclude GitHub issues from autonomous Evolve applier pickup. Exact-number apply returns `skipped: label X`; set to `off` to clear |
| `THREADKEEPER_EVOLVE_TRUSTED_AUTHOR_ASSOCIATIONS` | `OWNER,MEMBER,COLLABORATOR` | comma-separated GitHub author associations eligible for **autonomous** issue pickup on this public repo; issues from other authors are skipped unless promoted (trust label or exact-number invocation) |
| `THREADKEEPER_EVOLVE_CLAIM_AUTOMATION_ACTORS` | (empty) | comma-separated GitHub logins allowed to own visible Evolve claim comments without a trusted repository association; all other marker comments are advisory text only |
| `THREADKEEPER_EVOLVE_TRUST_LABELS` | (empty) | comma-separated labels that promote an untrusted author for the autonomous queue; the issue also needs `roadmap` approval; on a public repo only collaborators can apply labels, so a trust label is a maintainer endorsement |
| `THREADKEEPER_ROADMAP_ISSUE_MAX_ATTEMPTS` | 3 | poison-issue dead-letter cap: after this many implementer spawns for a roadmap issue with no resulting PR, the issue gets a `blocked` label + one summary comment and is excluded from the auto-drain until a human intervenes. A manual `evolve_apply_roadmap_issue(issue_number=N)` bypasses the cap, but the default skip-label gate still refuses the `blocked` label until it is removed or reconfigured |
| `THREADKEEPER_ROADMAP_ISSUE_BACKOFF_BASE_S` | 172800 (2d) | base failure-backoff window for a roadmap issue; doubles per attempt (`base * 2^(attempts-1)`, capped at 30d). Defers re-selection of a repeatedly-aborting issue beyond the fixed 24h claim TTL |
| `THREADKEEPER_DIALECTIC_MAX_NEW_CLAIMS` | 3 | max new dialectic claims the validator may create per pass |
| `THREADKEEPER_DIALECTIC_OBS_MAX_REQUEUES` | 3 | requeues (validator child exited without resolving) before an observation is terminally skipped as poison; 0 = uncapped |
| `THREADKEEPER_DAEMON_HOST` | `1` (on) | One headless host (`python -m threadkeeper.host`) owns the background loops + the warm embedding model + the embed socket, and per-session servers go thin (no daemons, no ONNX). `0` reverts to the legacy mode where every foreground MCP server runs its own daemon threads. No host is spawned for a `THREADKEEPER_DB` under the system temp directory or `/tmp` (test and eval runs). See [Embeddings](STORAGE.md#embeddings) |
| `THREADKEEPER_ROLE` | `server` | process role: `server` (default; per-session MCP server) or `host`. Set to `host` only by `python -m threadkeeper.host` — do not set this by hand |
| `THREADKEEPER_HOST_SOCK` | (auto) | embed-only unix socket the thin servers dial and the host binds; empty resolves to `<db dir>/host.sock` |
| `THREADKEEPER_HOST_HEARTBEAT_TTL_S` | 120 | host liveness window (s): how stale the host's presence heartbeat may get before `memory_guard`/a thin server treats it as dead and spawns a replacement |
| `THREADKEEPER_HOST_WEDGE_KILL_AFTER_S` | 600 | wedged-host recovery (s): heartbeat silence beyond this gets the still-alive lock-holding host SIGTERMed (SIGKILL after a grace period) before the respawn — only after its pid, recorded in `<db dir>/host.pid`, is verified by command line to still be a `threadkeeper.host` process. `0` disables the kill path |
| `THREADKEEPER_THIN_EMBED_FALLBACK` | `fts` | how a thin server embeds a query when the host is unreachable: `fts` (default) falls back to FTS-only search; `local` lazily loads the ONNX model in-process instead |

Persist them in `~/.threadkeeper/.env` (copy from `.env.example`) — one file,
read via pydantic-settings; real environment variables still override it in a
session's own server. The shared daemon host is the exception: it serves every
client, so a `THREADKEEPER_*` knob that this file sets always wins there over
the env block of whichever client started the host, and the host does not
watch any client's env-block file. Set loop cadence here, not in one client's
config. On
macOS, the menu-bar app's gear button can edit the same file visually, save up
to three local presets, and request a ThreadKeeper restart after saving.
At startup and hot-reload, unknown `THREADKEEPER_*` keys present in the process
environment are logged as warnings so mistyped host env-block overrides do not
fail silently.

## Applying changes

The configuration watcher normally checks the shared file every two seconds.
It also watches the Claude Code environment block on supported hosts. A
running job can finish its current pass. Schedules are picked up on the next
check. Restart the client for changes to startup-only settings, including
tool profiles, the embedding backend and managed repository sources.

## Per-loop agent dispatch

Most roles inherit the active CLI if you do not set a default. The model
router has its own default. Use `spawn_status()` to check the resolved CLI,
model and effort. The host can differ from the client that opened a chat.

Override per role in `~/.threadkeeper/.env` (there is no longer a `spawn.toml` —
all config lives in the one `.env`). Spawn routing uses nested `__` keys; dict
keys are lowercased:

```bash
# default agent for roles with no explicit pin ("" / unset = use the active CLI)
THREADKEEPER_SPAWN__DEFAULT=claude
# per-role CLI:  THREADKEEPER_SPAWN__LOOP__<ROLE>=<cli>
# supported CLI keys: claude, codex, antigravity (agy executable), copilot
THREADKEEPER_SPAWN__LOOP__SHADOW_OBSERVER=claude
THREADKEEPER_SPAWN__LOOP__CURATOR=codex
THREADKEEPER_SPAWN__LOOP__CANDIDATE_REVIEWER=auto  # Let the router decide
# model pin per CLI or per role:  THREADKEEPER_SPAWN__MODEL__<KEY>=<model>
THREADKEEPER_SPAWN__MODEL__CLAUDE=opus
THREADKEEPER_SPAWN__MODEL__CODEX=gpt-5.5
THREADKEEPER_SPAWN__MODEL__ANTIGRAVITY="Gemini 3.1 Pro (High)"
THREADKEEPER_SPAWN__MODEL__DIALECTIC_VALIDATOR=opus
# effort pin per CLI or per role (role override → CLI default → native default)
THREADKEEPER_SPAWN__EFFORT__CLAUDE=high
THREADKEEPER_SPAWN__EFFORT__CODEX=xhigh
THREADKEEPER_SPAWN__EFFORT__CURATOR=xhigh
```

An active route for a role set to `auto` takes priority. Otherwise Thread
Keeper checks the role's CLI, its built-in default if unset, the general
spawn default and then the active CLI. The last fallback is Claude.
Force host detection with
`THREADKEEPER_ACTIVE_CLI=claude` (or `codex`, `antigravity`/`agy`,
`copilot`). `agy` is normalized to `antigravity`. See [the example file](../.env.example)
for more settings. `spawn_status()` includes warnings when a configured
spawn CLI is unsupported or a model key does not match a supported CLI/startup
role, while keeping the same fallback resolution.

## Model router (`auto` roles)

Set a role's CLI to `auto` to let the weekly **model router** choose its CLI,
model and effort:

```bash
THREADKEEPER_SPAWN__LOOP__SHADOW_OBSERVER=auto
```

The router compares models and effort for each role using the results of its
previous tasks: task effectiveness, cost, and efficiency. Its last-30-day
digest includes task instructions and final answers from saved transcripts,
with structured CLI results or log summaries as a fallback. Samples cover
different model/effort combinations and include failed executions. Time,
tokens, recorded USD costs and missing-cost coverage accompany the results;
subscription token use is a quota proxy, not an invented dollar price.

Before each decision pass, the parent fetches official OpenAI API and Codex
credit rates, Anthropic API rates and Claude alias rules, GitHub Copilot rates,
and Antigravity quota/overage rules for available CLIs. Rate cards are cached
for 24 hours in `model_pricing.json` beside the database, with source URLs and
fetch times. Network or document-layout failures retain the last good card
as **stale**; absent rates remain unknown. Published API USD rates, Codex
credits, GitHub AI credits and subscription quotas keep their own billing
scope. The router uses observed input/output tokens, duration and results to
compare effort; effort has no fixed invented price multiplier. Estimates
state missing cache/reasoning or alias details and never replace recorded spend.
Completed router executions also supply dated CLI/model/effort access evidence,
so an older startup rejection is not treated as unresolved after a later success.
Access evidence does not establish quality on other roles' tasks.
Recent failed router attempts also carry their parsed error text, including
temporary quota limits, separately from evidence of task quality.

Every pass reassesses alternatives, even when the current model runs without
errors. Exit code zero does not prove task success, and missing results leave
quality unknown. Each decision explains the task-specific tradeoff and its
uncertainty. Until it has decided, normal defaults apply. While a role is routed, its `SPAWN__MODEL__<ROLE>` and
`SPAWN__EFFORT__<ROLE>` pins are ignored and `spawn_status()` warns about them.

The router runs on `claude` / `opus` / `max` (override with the usual
`SPAWN__LOOP|MODEL|EFFORT__MODEL_ROUTER` keys). If that run fails, the same pass
uses the configured [fallback CLI, model and effort](#settings-reference).
A pass that fails twice retries after six hours.
Due-pass checks run hourly; unfinished passes reconcile every 30 seconds so
a finished or failed child does not wait an hour for its next state transition.
It decides from the prepared evidence and prices, rather than starting new
research. Claude router children expose only native `ToolSearch` plus the MCP
route writer. Captured headless Claude launches stream intermediate events
to the task log so an active analysis is distinguishable from a stalled run.
If the CLI rejects a model shown in the shared model cache, check
`codex --version` and update the CLI before changing model pins. The desktop
app and the CLI on `PATH` can use different releases. Verify access with a
short call through the CLI that thread-keeper actually launches.
`model_router_status()` shows current decisions and `model_router_run()` runs a
pass now. Set `THREADKEEPER_MODEL_ROUTER_INTERVAL_S=0` to disable the router.

Adapters without headless support (Claude Desktop, VS Code) can't be
spawn targets — `spawn_status()` reports them as "no adapter" and any
override pointing at them falls back to the next priority level.

[Back to Thread Keeper](../README.md#guides)
