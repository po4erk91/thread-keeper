# Delegate work to other agents

Use `broadcast` for the whole team of connected sessions or `whisper` for one.
Check `inbox` for replies. Use `ask` and `respond` when you need an answer
before proceeding. Choose the [coordination profile](CONFIGURATION.md#mcp-tool-profiles)
for `spawn` and status tools. Check [limits and schedules](BACKGROUND.md) before
starting expensive tasks.

## What a worker can change

Public children have explicit durable-memory access. `spawn(...,
memory_access="read_only")` is the default; `memory_access="propose"` queues
supported memory-writing calls as pending proposals. Nobody approves them by
hand: the [proposal reviewer](LEARNING.md#proposal-reviewer) has an independent verifier
accept or reject each one and applies the verdict. New generated artifacts
keep **observed** authority.
Only private Curator and Evolve launchers can grant direct `write` access.
Curator researchers, probe runners, model routers, and general helpers remain
read-only; learning reviewers submit proposals. Coordination and authorized
research/report handoffs remain available.
Read-only and proposal workers can read cached operational status through
`agent_status()` and `memory://agent-status`. If the GitHub budget cache is
unavailable, status reports it as unknown without creating or changing tables.
Read-only status calls use cached GitHub backlog counts; explicit refreshes can
update those counts.

These are three separate controls: tool profiles decide which tools a child
can discover; provenance labels describe where content came from; a persisted,
task-bound memory capability decides whether it can write accepted memory.
Changing `write_origin`, a role, or the advertised tool profile grants no memory
authority. An omitted or forged child grant fails closed. Ordinary child reads
are capped to the launch project's namespace plus global/shared memory, even
with `cross_project=True`; a child outside a resolved project sees only
global/shared memory. Existing memory keeps its current scope. This boundary protects server
tools and storage helpers; it does not sandbox arbitrary code running under
the same operating-system account with direct access to database files.

## How workers start

A headless `spawn` uses the resolved CLI for the role. For example, a Claude
worker runs through `claude -p`. A slim worker limits loaded tools and can
delegate search to its parent.

Spawn also marks children with `THREADKEEPER_SPAWNED_CHILD=1`, so
autonomous learning daemons cannot recursively start inside review forks.
Codex children get the same isolation: `codex exec --ignore-user-config`
with only the user's provider settings and thread-keeper entry carried over,
and `enabled_tools` limited to the child's granted thread-keeper tools. Other
MCP servers, plugins and hooks from `~/.codex/config.toml` never start inside
a background child.

The spawn watchdog measures combined child RSS every 10 s;
spawned children do not start their own `ps` polling loop, failed `ps` RSS
samples keep the last-known value, and the liveness sweep covers every open
task row so dead children stop counting against the cap. Admission control
refuses a new spawn that would exceed `THREADKEEPER_SPAWN_BUDGET_MB`
(3 GB default). Slim children that need semantic search delegate to the parent
via `search_via_parent` — no per-child copy of the embedding model. Admission
uses a short SQLite `BEGIN IMMEDIATE` reservation: `spawn()` re-checks the
budget and commits the child task row with its RSS estimate before `Popen`, so
two concurrent spawns cannot both squeeze through the cap, and no write lock is
held while the child launches.

When `cwd` is inside a Git checkout, `spawn()` also requires the source
checkout's tracked files to be clean, then starts the child from a unique
branch/worktree under `THREADKEEPER_TASK_LOG_DIR/worktrees/`. Parallel children
therefore never share a mutable checkout or Git index. Non-Git directories keep
their existing behavior; a dirty Git checkout is refused before a child starts.

Learning-loop children that name no `cwd` (Curator, shadow review, candidate
and dialectic review, probes, panels, the archivist) start in the owner-only
`<db dir>/workspace` directory instead of the spawning process's working
directory. The daemon host keeps the directory of whichever session started it,
so these children used to run inside an unrelated user project, and a dirty Git
checkout there refused every loop spawn. Foreground spawns keep the caller's
directory, and callers that pass `cwd` (the Evolve reviewer and applier) are
unchanged.

The spawn wrapper also records each completed child's `duration_s`,
`tokens_in`, `tokens_out`, `tokens_total`, and `cost_usd` when the underlying
CLI emits a recognizable usage trailer. Optional daily ceilings
`THREADKEEPER_SPAWN_TOKEN_BUDGET` and
`THREADKEEPER_SPAWN_COST_BUDGET_USD` admission-deny new children once the
recorded 24h spend reaches the configured limit; both default to `0`
(disabled), so existing installs behave the same until a budget is set.
Caliper calls use the same rolling limits. Each model call checks the
current spend before it starts. A call in progress can cross a limit.
`spawn_budget_status()` shows recorded Caliper tokens, calls with missing
counts and the combined total. The local ledger keeps only the time, client,
success flag and reported usage. Missing prices and counts are unknown.
Claude calls made by Caliper include reported cache reads and writes.
For background workers, Codex uses the CLI token total. Claude uses the
final result's new input, cache writes and output. Repeated cache reads
appear separately. Older Claude worker counts without a final usage record
are marked unverified. These figures do not predict subscription limits.

Claude children keep their positional prompt argv under a conservative
96 KiB byte ceiling; larger prompts are written to
`THREADKEEPER_TASK_LOG_DIR/<task>.stdin.txt` with owner-only permissions and
fed on stdin, so Linux's per-argument `MAX_ARG_STRLEN` limit cannot turn a large
curator/reviewer prompt into an opaque `E2BIG` spawn failure.

Visible (`visible=True`, Terminal.app) children persist `pid=0`, so the
daemon resolves their live pid from the `--session-id` it carries in `ps`
argv and measures the real RSS tree — they count their true memory, not
the static estimate. A visible row whose session-id never resolves to a
live process is reaped once it outlives `THREADKEEPER_SPAWN_VISIBLE_TTL_S`
(1 h default; 0 disables), so an unresolvable row can't pin budget
capacity forever.

The same daemon is also a **wall-clock watchdog**: a child that hangs while
still alive — a wedged `WebFetch`/`gh`/`git`, an agent loop that never
converges, a prompt that never arrives — would otherwise stall its loop's
single-flight slot and burn tokens forever. Any child whose row outlives
`THREADKEEPER_SPAWN_MAX_RUNTIME_S` (1 h default; 0 disables) first has its row
closed with the timeout `return_code` 124, so the loop's single-flight
releases and the child's own exit recorder cannot replace the verdict with
the signal code. Then the child is `SIGTERM`'d, and `SIGKILL`'d after
`THREADKEEPER_SPAWN_KILL_GRACE_S` (10 s). If the database is locked and the
verdict cannot be written, the kill waits for the next sweep. The watchdog then immediately starts a capped continuation retry:
the new child receives the original assignment plus the previous task/cid/log
and is instructed to inspect current workspace state, preserve completed work,
repair partial work, and continue rather than restart blindly.
Each new launch records its approved memory access, namespace and tool
restrictions with the task. A continuation uses that verified policy and a
fresh credential; pending research handoffs move to the replacement, and the
old credential can no longer write. Missing or inconsistent records, changed
server restrictions, and launch types whose restrictions cannot be verified
stop recovery before a replacement is reserved. This includes older tasks
without a policy record, non-slim Claude launches, Codex launches without
isolated user configuration, and other adapters. Curator retries also retain
their original pass, batch, phase, snapshot and report destination.
`THREADKEEPER_SPAWN_TIMEOUT_RETRY_LIMIT` (default 3; 0 disables) bounds the
retry chain, with `THREADKEEPER_SPAWN_TIMEOUT_RETRY_DELAY_S` available for a
non-zero delay. When retries are exhausted or disabled, the stopped task
appears in recent failures and is eligible for a failure notice. A successful
continuation and a role whose own loop manages recovery remain quiet.
Timed-out children are surfaced as `tasks_timed_out` in
`mp_dashboard` and `timed_out` in `agent_status`. `agent_status` and
`tk-agent-status` are observation-only and never terminate or respawn a
child; timeout enforcement and the continuation retry live solely in the
spawn-budget daemon.

[Back to Thread Keeper](../README.md#guides)
