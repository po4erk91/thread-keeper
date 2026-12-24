# Clients and privacy

Use the client that already has the project open. Ask it to save a decision
and its reason as a note. In another chat, open the same project and ask it to
search for the decision. A stored note works even in clients without transcript
import. Finding an old exchange verbatim requires an importer.

[Set up your clients](INSTALLATION.md) · [Check imports](DIAGNOSTICS.md#verifying-ingest-across-clis) · [Limit sharing](#memory-egress-cross-provider-privacy)

## Client support

These are the capabilities of the Thread Keeper adapters. A client may have
other features that this installer does not use.

| Adapter | Client | Imports chats | Can launch workers | Hook integration |
| --- | --- | --- | --- | --- |
| `claude-code` | Claude Code | Yes | Yes | Yes |
| `claude-desktop` | Claude Desktop | No | No | No |
| `codex` | Codex CLI and desktop | Yes | Yes | No |
| `antigravity` | Antigravity CLI | Yes | Yes | No |
| `copilot` | GitHub Copilot CLI | Yes | Yes | Yes |
| `vscode` | VS Code | No | No | No |
| `hermes` | Hermes agent | Yes | No | No |

Hook integration requires the hook scripts. Check the [installation notes](INSTALLATION.md#adapter-installation-and-coexistence)
before relying on a startup brief. VS Code registers the server in the editor's
user configuration. Extensions that keep separate MCP settings may need their
own registration.

## Multi-CLI integration

| CLI | MCP config | Instructions file | Hooks | Transcripts ingested |
|---|---|---|---|---|
| Claude Code | `~/.claude.json` `mcpServers` | `~/.claude/CLAUDE.md` | `~/.claude/settings.json` `hooks` | `~/.claude/projects/**/*.jsonl` |
| Claude Desktop | `~/Library/Application Support/Claude/claude_desktop_config.json` `mcpServers` (macOS); `%APPDATA%\Claude\…` (Win); `~/.config/Claude/…` (Linux) | none (GUI-only) | none | none — no transcript importer |
| Codex (CLI + desktop) | `~/.codex/config.toml` `[mcp_servers]` (shared between CLI and `Codex.app`) | `~/.codex/AGENTS.md` | none | `~/.codex/sessions/**/rollout-*.jsonl` |
| Antigravity CLI (`agy`) | `~/.gemini/config/mcp_config.json` `mcpServers` | `~/.gemini/config/AGENTS.md` | none | `~/.gemini/antigravity-cli/conversations/*.db` (sqlite/protobuf, read-only: user prompts and final answers) |
| Copilot | `~/.copilot/mcp-config.json` `mcpServers` | `~/.copilot/copilot-instructions.md` | `~/.copilot/hooks.json` | `~/.copilot/session-store.db` (sqlite) |
| VS Code | `~/Library/Application Support/Code/User/mcp.json` `servers` (macOS); `%APPDATA%\Code\User\mcp.json` (Win); `~/.config/Code/User/mcp.json` (Linux) | none (per-workspace only) | none | none — extensions own their history |
| Hermes agent | `$HERMES_HOME/config.yaml` (default `~/.hermes`) `mcp_servers`; setup prints the entry to add and does not edit the file | none | none | `state.db`, `kanban.db` (sqlite, read-only: see [Hermes sessions](#hermes-sessions)) |

Every CLI that produces parseable transcripts feeds the same
`dialog_messages` table with a `source` tag, so `dialog_search()` finds
matches regardless of where the conversation happened. Claude Desktop and
the VS Code adapter are the exceptions — MCP registration only; their chats
don't reach the table for now (Electron IndexedDB on the Claude Desktop side;
per-extension stores on the VS Code side). Antigravity keeps one SQLite file
per conversation with protobuf step payloads; thread-keeper opens it read-only
(never creating WAL sidecars next to it) and keeps only user prompts and final
model answers, skipping tool calls and thinking.

### Hermes sessions

Hermes keeps chats, scheduled jobs and background tasks in one database. Each
session has a source, and two settings decide what is imported:

- `THREADKEEPER_HERMES_DIALOG_SOURCES` (default `desktop,telegram,tui`):
  the whole conversation, meaning user prompts and final answers. Tool calls,
  tool output, reasoning, system notices, compaction summaries, rewound
  messages and the contents of attached files are left out.
- `THREADKEEPER_HERMES_SUMMARY_SOURCES` (default empty): only the outcome.
  For `kanban` that is the task title with the summary of its last completed
  run. For other sources, such as `cron` and `oneshot`, it is the title and
  final answer of a finished session. Outcomes shorter than
  `THREADKEEPER_HERMES_SUMMARY_MIN_CHARS` (default 200) are skipped.

A source in neither list is skipped. Sessions that Hermes delegates to a
sub-agent count as `subagent`, whichever client they started from. After you
change a setting, older sessions that now qualify are imported on the next
pass. Messages already imported stay; use `forget` to remove them.

Hermes conversations belong to no repository, so they are stored with `global`
scope: `dialog_search` finds them from every project and client.

The server supplies startup guidance during MCP initialization. On hosts that
support resources, attach `memory://brief` and `memory://context`. Otherwise the
assistant can call `brief()` and `context()`. Only a selection of relevant
context fits in the brief. Search for the rest.

New setup entries use the [core profile](CONFIGURATION.md#mcp-tool-profiles).
The examples below also cover optional tools from larger profiles. The
client decides whether to attach resources or show a dashboard.

## Python MCP SDK surface

thread-keeper requires MCP Python SDK 2.3 (`mcp>=2.3.0,<2.4`). Its
stable Skills and durable Tasks extensions use the MCP 2026-07-28 extension surface, while tools,
resources, prompts, annotations, structured content, elicitation, and stdio
continue to use the same `MCPServer` instance.

## MCP primitives (tools, resources, prompts, Apps, elicitation)

MCP has three server primitives. thread-keeper uses all three, mapped to the
read/act split, plus MCP elicitation for host-native confirmations:

| Primitive | Control | What thread-keeper exposes | When to use |
|---|---|---|---|
| **Tools** | model-controlled (may act) | the full surface — `brief`, `note`, `spawn`, `search`, `curator_review`, `wikilink_health`, … | the agent decides to call them |
| **Resources** | application-controlled, read-only | `memory://brief`, `memory://context`, `memory://dashboard`, `memory://agent-status` | the **host** attaches/pulls them automatically; capable hosts may subscribe |
| **Prompts** | user-controlled templates | `review_recent_threads`, `run_library_curation`, `audit_threadkeeper` | the user runs them (Claude Code: `/mcp__thread-keeper__<name>`) |
| **MCP App** | host-rendered, display-only | `open_dashboard` → `ui://thread-keeper/dashboard` | a host that advertises MCP Apps opens the sandboxed dashboard |

**Resources** back the genuinely read-only memory views with the same render
functions as the matching tools, so the content is identical — `memory://brief`
is `brief()`, `memory://context` is `context()`, and so on. The win is for
**hookless CLIs**: instead of depending on the agent *remembering* to call
`brief()` (agents focused on their task often skip it), a resource lets the host
surface memory as attachable / `@`-mentionable context through a mechanical
channel. The brief resource renders lean and agent-status uses a cached snapshot,
so an automatic host pull is **side-effect-free**.
Hosts using legacy resource subscriptions or modern `subscriptions/listen`
streams receive one content-free update per requested memory URI and committed
batch, including changes made by another process. Modern streams filter updates
independently; polling stops when no memory subscriptions remain.
Repeated legacy subscriptions on the same connection are idempotent;
unsubscribing or disconnecting stops that connection’s updates. Hosts that do
not subscribe can continue to pull snapshots. Brief subscribers are notified
when user-model claims are created or replaced, evidence is added, or claim
tiers change. Observation-buffer cleanup and learning-loop passes do not by
themselves refresh the brief.

`search` and `dialog_search` also return structured hits and `resource_link`
blocks. Read a hit's `resource_uri` with `resources/read` to inspect its evidence
without a broader search. Notes can also provide a `thread_uri` for a bounded
thread excerpt. Dialog links contain the matching message and up to two messages
on each side from the same source, session, and scope. Windows have fixed
membership; later messages do not expand an issued link.

These opaque `memory://evidence/...` links are private to the requesting caller
and project, expire after five minutes, and may be evicted sooner or lost on
server restart. Search again for a fresh link. Evidence reads return at most
32 KiB of JSON, mark shortened bodies with `truncated`, and recheck scope,
authority invalidation, erasure, and dialog retention on every read. Thread
excerpts include at most ten notes. Links are not listed in `resources/list`
and must not be cached. Hosts that ignore links and structured output keep the
same first text block and search behavior.

**Prompts** turn the curation / audit / review flows into discoverable,
parameterized commands; each just drives the existing tools.

**Portable dashboard App.** `open_dashboard` is a read-only progressive
enhancement over the existing status data. In an MCP Apps-capable host it opens
`ui://thread-keeper/dashboard` in a sandboxed iframe and shows autonomous
loops, running children, budget state, task history, recent failures, and
recent materializations. It never sends prompts, transcripts, task-log text,
credentials, child identifiers, or local paths to the iframe. Loading and the
App's Refresh button only open the existing database in SQLite read-only mode;
they never bootstrap a session, reconcile tasks, start daemons, refresh process
RSS, or write telemetry.

This is portable across macOS, Windows, and Linux because it uses the existing
stdio server registration in the table above — no native app installation is
needed. If the host does not advertise the `io.modelcontextprotocol/ui`
extension with `text/html;profile=mcp-app`, `open_dashboard` returns a short
text fallback; use `agent_status(json_output=True)` or `mp_dashboard()` as the
tested fallback. The macOS menu-bar app remains an optional native frontend
over the same status data, not a requirement for this dashboard.

**Elicitation** is a client feature, not a server primitive. When a host
advertises form-mode elicitation, high-stakes mutations can pause for a
structured user choice instead of relying on an ignorable text nudge. The first
flow using it is `dialectic_supersede`: supported hosts get a flat
confirm/reject form before a user-model claim is replaced; unsupported hosts keep
the previous immediate tool behavior.

Everything here is **additive and capability-gated**: a host that advertises the
`resources` / `prompts` capabilities sees those primitives; one that advertises
MCP Apps gets the dashboard iframe; and one that advertises `elicitation.form`
gets structured confirmations for covered high-stakes writes.
Clients without these capabilities can use the `brief()` and `context()`
tools. Where installed, the SessionStart hook also supplies a brief.

## MCP Skills extension

On MCP 2026-07-28 hosts, thread-keeper also advertises the stable
`io.modelcontextprotocol/skills` extension. `skills/list` pages the canonical
library deterministically, and `skills/get` returns the full manifest for one
skill. Each resource URI is origin-qualified, for example
`skill://thread-keeper/release-check/SKILL.md`, so hosts retain the server
identity alongside a possibly colliding skill name.

The manifest covers `SKILL.md` and every permitted file below `references/`,
`templates/`, `scripts/`, or `assets/`, with its byte length and a
`sha256:<hex>` digest. Files are individually available through ordinary
`resources/read`; traversal, undeclared files, and reads over 1 MiB are
rejected. Hosts should compare both size and digest before using a retrieved
file.

A host receives each skill by one path. Claude Code, Codex and Antigravity
list skills from their own skills folder, so a server they launch publishes no
skills over MCP; a second copy would show every skill twice in each session.
Every other host gets the canonical directory through the extension.

Discovery and `resources/read` are delivery only. Reading `SKILL.md` does not
activate it, approve its tools, record use telemetry, or approve supporting
files. Activation and any user approval remain responsibilities of the host's
skill-loading path.

## MCP Tasks for headless spawn

Clients using MCP 2026-07-28 that advertise the
`io.modelcontextprotocol/tasks` extension can call `spawn(..., visible=False)`
as a durable asynchronous operation. The response is an opaque public task
handle; poll it with `tasks/get` and request cooperative cancellation with
`tasks/cancel`. Handles are bound to the authenticated caller (or the local OS
user for stdio), survive a host reconnect, and never expose the short internal
spawn ID. The server suggests a five-second polling interval.

Only headless `spawn` is task-eligible: visible Terminal.app work has no stable
process-group handle. `tournament`, `tasks`, `task_logs`, and the legacy custom
spawn lifecycle stay unchanged. Completion results read at most 64,003 bytes
of captured output and return at most 16,000 output characters; a truncation
marker shows when earlier output was omitted. Results are cached on completion.
Clients that do not advertise the extension
receive the existing synchronous `spawn` response, including on older protocol
versions. `spawn` does not pause for approval, so it deliberately does not
implement `tasks/update` or task enumeration.

## Memory egress (cross-provider privacy)

Your database is local by default. When an assistant reads memory, its model
provider can receive that text. Switching clients can send information saved
with one provider to another. Treat optional [peer sync](sync.md) as a way
to connect one person's trusted machines. Use an encrypted private network
or TLS. Peers share a bearer token and can read replicated data.

`THREADKEEPER_MEMORY_EGRESS` scopes the egress of **personal-class** memory
(verbatim + dialectic user-model). `work`-class (threads/notes/tasks) and
`shared`-class (skills/lessons/concepts) memory always egress.

| Value | Personal-class memory egresses to… |
|---|---|
| `all` *(default)* | every vendor — current behavior, brief is byte-identical to pre-policy |
| `same-vendor` | Claude / Anthropic only; omitted for OpenAI / Google / Microsoft CLIs |
| `work-only` | no vendor — personal memory never leaves the machine |

Under a restricted policy, the gated `brief()` drops the `verbatim` and
`user_model (dialectic)` sections and leaves a one-line `egress policy=…:
personal memory … withheld from <vendor>` disclosure so the consuming agent
knows personal context exists but was intentionally not sent. The native vendor
is Anthropic because the brief format and personal memory are authored in Claude
sessions. The gate applies on every consumption path: the foreground brief and
any spawned child — `spawn()` tells the child which vendor will consume its
brief, so a child spawned to a third-party CLI cannot retrieve more than the
policy allows for that vendor. Set it in `~/.threadkeeper/.env` (a real env
override wins over `.env`):

```bash
THREADKEEPER_MEMORY_EGRESS=same-vendor
```

## Project memory boundaries

Memory is also isolated by repository. thread-keeper derives a path-free
`prj_…` namespace from the repository remote (or, when no remote exists, its
Git history), so ordinary moves and Git worktrees retain one identity without
storing a local path. New project memory is scoped to that namespace; portable
memory must be explicitly written as `global` or `shared`.

`brief()`, `search()`, `dialog_search()`, resources, and learning-loop inputs
read the current project plus explicit global/shared rows. Set
`cross_project=True` on `search` or `dialog_search` only for deliberate
cross-project recall. Those results show `scope=`/`project=` provenance and
write a `cross_project_recall` audit event. The `memory_scope_status()` tool
shows the current namespace and the migration accounting.

Existing databases keep their memory recallable: legacy rows without reliable
repository provenance become `global`, as all memory effectively was before
namespaces, while tasks whose working directory still resolves are scoped to
their project; new memory is scoped from then on. The migration report records
the counts. A database that was already at schema v5 before namespaces existed
gets the namespace columns and this one-time backfill on its next start. Rows
explicitly marked `unresolved` stay excluded from automatic recall. This
boundary controls *which local memory is recalled*; it is separate from
`THREADKEEPER_MEMORY_EGRESS`, which controls whether personal memory may be
sent to another model provider.

Ingest can tie only some transcripts to a repository, so most dialog is stored
`unresolved`. The extract, shadow and candidate-review loops therefore read
every scope of your own dialog, but only inside the server process itself;
spawned children keep the recall predicate and their namespace cap. What the
loops derive keeps the scope of the dialog it came from (an extract candidate
from an unresolved session stays unresolved, and so does a note or quote made
from it), or becomes a global skill or lesson. Recall isolation is unchanged.

[Back to Thread Keeper](../README.md#guides)
