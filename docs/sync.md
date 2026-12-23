# Cross-machine sync (active-active P2P)

Thread-keeper stores memory in one local SQLite file. This feature keeps that
memory synchronized across a user's machines (e.g. an always-on desktop + a
laptop), **active-active**: every machine writes autonomously — including
offline, with several agents at once — and the end state on every node is the
**union** of all write-sets, with concurrent edits resolved deterministically.

Topology is a **decentralized P2P mesh, no hub**: each instance holds a peer
list and reconciles with those peers. Peer lists may be partial/asymmetric —
because replication is transitive (below), any *connected* graph converges.
Adding a machine = add its address on some node; remove one and the rest keep
working.

> **Turning it on?** See the step-by-step operator runbook (update, migrate,
> configure peers, verify) plus the real-world rollout gotchas in
> [sync-deployment.md](sync-deployment.md).

> Postgres / a central server were rejected: TK is one process per machine, so
> there is no local write concurrency to solve, and a central server breaks the
> offline case (a laptop off-network would have no memory at all).

## Model

Each replicated row carries three sync columns (added additively, safe on any
DB): `origin_node` (who first wrote it), `hlc` (a Hybrid Logical Clock
timestamp), and `deleted` (tombstone). Rows are globally identified by a TEXT
id (the primary key).

- **HLC** (`phys_ms:counter:node_id`, zero-padded → lexically sortable) gives a
  total order that stays causally correct even when machines' wall clocks drift.
- **Version vector** = the highest HLC each node has seen *per origin*.
- **Anti-entropy**: peers exchange version vectors; each sends the other every
  row/tombstone whose HLC exceeds what the peer knows for that origin. Merge is
  **last-writer-wins by HLC**; deletes propagate as tombstones so a peer that
  still holds a row cannot resurrect it.
- **Transitive relay**: a row carries its *origin's* HLC, not the sender's — so
  B forwards A's rows to C with no direct A–C link. A connected graph converges.

Derived indexes (FTS5, sqlite-vec) are **never shipped** — each node rebuilds
them locally from the base rows after a merge. Embedding BLOBs are omitted from
the wire and recomputed locally (every node has the model).

### Table classes

- **Replicated** (memory): threads, notes, verbatim, dialog_messages,
  core_memory, concepts, distill, distill_votes, user_dialectic,
  dialectic_evidence, dialectic_observations, edges, skill_usage, reliability,
  probes, probe_results, evolve, style, lessons (the mirror of `lessons.md`,
  see [Lessons](#lessons)).
- **Node-local** (never synced): sessions, presence, cursors, ingest_state,
  resource_controls, events, signals, tasks, extract_candidates, daemon_state.
  Keeping `events` local means its autoincrement id (the live-channel cursor)
  never collides across machines; `daemon_state` is per-machine background
  cadence (single-flight claim timestamps) — meaningless to replicate.
  `lesson_usage` (opens, pin, tier), lesson guards and lesson verifications
  are local too, and so are skills: `SKILL.md` directories do not sync.
- **Derived** (rebuilt locally): notes_fts, dialog_fts, notes_vec, dialog_vec,
  and the *_vec_map sidecars.

## Global ids

Replicated ids must be globally unique without coordination. Generated ids use
a **ULID** (`helpers.gen_global_id`, 48-bit ms + 80 random bits, time-sortable);
tables rebuilt from INTEGER PKs get a random-hex `DEFAULT` so inserts that omit
an id still get a global one. `dialog_messages.uuid` and natural keys
(`core_memory.key`, `style.key`, `skill_usage.name`, `reliability.category`)
are already global and merge by key.

## Capture

On a migrated DB, per-table triggers stamp `origin_node`/`hlc` on local writes
and append to `sync_oplog`. The HLC is advanced in pure SQL off the
`sync_state` singleton. During a merge the triggers are suppressed by
`applying_guard`, which creates a **connection-local `TEMP` table**
(`_tk_sync_applying`) that the triggers probe via `pragma_table_list` — so
applying a peer's rows does not get re-captured as a local write (preserving the
relayed row's origin/hlc and keeping reconcile idempotent), while a concurrent
local write on *another* connection is still captured normally. Suppression is
deliberately not a shared `sync_state` flag: a shared row would leak through an
inner commit and silently drop unrelated concurrent writes.

The receive path also absorbs the highest HLC it applies into the local clock
(`identity.hlc_absorb`, inside the same guarded transaction) so a subsequent
local edit is stamped from a clock that dominates everything just received —
otherwise a local edit after a clock-ahead remote row would lose under LWW.

### Merging a changeset

`apply_changes` merges one changeset as a single write transaction, opened with
`BEGIN IMMEDIATE` **before** the first last-writer-wins read. The comparison
"is the incoming row newer than mine" and the write that acts on it therefore
see the same state, and a local edit cannot land between them. Either the whole
changeset is merged — rows, tombstones and the absorbed HLC — or none of it.

- An existing row is **updated in place**, a new one inserted, a deleted one
  deleted. Rows are never replaced wholesale: SQLite fires no delete trigger for
  the row an `INSERT OR REPLACE` displaces (`recursive_triggers` is off), which
  left the old text in the full-text indexes. In-place updates keep the row's
  `rowid` and let the FTS and retrieval triggers see every change.
- The local vector follows the text. A merge that leaves `content` (or a
  concept's `description`) unchanged keeps the vector; a merge that changes it
  clears `embed_backend` and removes the vec0 row in the same transaction, so
  the vector of the old text is out of search until vector maintenance
  recomputes it. Contextual vectors follow the retrieval document: when a
  thread's question or a conversation's first message changes, the documents
  that quote it change and are queued again even though their own row did not.
- A delete that was already recorded is not recorded again, so a push repeated
  after a lost reply does not grow the oplog.
- When the writer lock cannot be taken within the connection's busy timeout,
  nothing is applied. `/sync/push` answers `503` with `Retry-After`; the client
  treats it like an unreachable peer and tries again on its next tick.

### Cost of a reconcile

Each side reads what the other lacks through an index on
`(origin_node, hlc)`: per origin, the rows newer than the peer's version-vector
entry. The cost follows what has to be sent, not the size of the store. The
changes and the version vector sent with them are read in **one snapshot**, so
the vector never claims an HLC whose earlier rows are missing from the changes;
the read transaction ends before any network I/O.

When the peer already has everything, a reconcile is one `/sync/pull` request,
no push, and no write on either side. Measured on a pair of stores with 231k
messages: 0.34 s, 5 MB of extra memory.

A **first** reconcile of a large store is a different matter. Everything the
peer lacks travels in one request and is merged in one transaction. Measured
on the same pair (226k rows in one direction): 165 s, about 1.8 GB of memory
in each process, and the receiving database write-locked for the length of the
merge — a host running against it missed its 2-second heartbeat deadline
throughout. Do the first reconcile with thread-keeper stopped on both
machines, as the [deployment runbook](sync-deployment.md) describes, and raise
`THREADKEEPER_SYNC_TIMEOUT_S` for that run. Transfer in bounded batches is not
implemented.

A reconcile that fails is logged as a warning the first time it fails in a
given way, at most every 15 minutes while it keeps failing, and once more when
it works again.

### One-off search index check

Stores written by releases before this merge path may hold full-text indexes
that disagree with their tables, and an in-place update of such a row would
fail. Before the first merge after upgrading — from the reconcile loop, or
from a thread the listener starts — a migrated store is checked once under the
writer lock: `notes_fts` and `dialog_fts` are compared with their
tables (FTS5 `integrity-check`) and rebuilt only if they differ, the retrieval
documents that exist are re-derived from their source rows (none are created),
and `retrieval_fts` is checked the same way. No HLC changes. The result is recorded in
`vector_maintenance_state` (`search_index_repair`) in the same transaction, so
concurrent processes do the work once and a failed check leaves no record.

Until that record exists the node keeps working locally but **merges nothing**:
an incoming push gets `503`, an outgoing reconcile is skipped, and the check is
retried on the next merge attempt.

The check reads every indexed document while holding the writer lock: about
half a minute on a store with 230k messages, once. Other writers wait or time
out for that long, so expect one burst of write-deadline warnings from a
running host the first time.

## Lessons

`~/.threadkeeper/lessons.md` stays the file that hooks, CLIs and the lesson
tools read and write. On a migrated database its sections are mirrored in the
replicated `lessons` table, one row per slug holding the exact
`LESSON:BEGIN … LESSON:END` text, and `sync/lesson_file.py` keeps the two equal.
Without sync the table stays empty and nothing touches the file.

**Reconciling file and table.** It runs before and after each exchange, on
the listener for each request, and every 30 seconds on a listener. It holds
the lessons file lock. `lesson_file_state` records, per slug, which text and
which row version the file held when both sides last agreed:

| Moved since then | Result |
|---|---|
| only the file | a local edit: written to the table with a new HLC |
| only the row | a peer's change: rendered into the file |
| both | the later one wins, the other text goes to the trash |

It does not matter who changed the file: a lesson tool, an editor or a script
is captured the same way, and a rendered peer change is never captured as a
local write. After a crash the next run finishes the work. When nothing moved,
a run is one `stat` and two small queries; the file is not opened.

- The HLC of a local change carries the file's modification time, not the time
  it was noticed. Several edits between two runs share the last time.
- The file is replaced atomically, in one order on every node, so files are
  byte-identical except for text outside the lesson markers. That text belongs
  to the node: a heading above the first lesson stays there, anything else is
  kept after the last lesson and **does not sync**. A lesson written by hand
  without markers is such text; add it with `lesson_append`.
- If the file changes while it is being rendered, the render is dropped and
  tried again.
- Removing a lesson's section from the file deletes the lesson everywhere. A
  file that is missing, empty, or lost more than 20 lessons (or 10 %, if that
  is more) at once counts as damaged: nothing is deleted and the lessons are
  written back. Use `lesson_remove` for a large clean-up, in smaller steps.
- Copying an old `lessons.md` over the current one is an edit like any other:
  its texts become the newest ones on all nodes.

**Recovery.** A text that a merge replaces or deletes is saved on that node
under `<db dir>/curator/trash/` for `THREADKEEPER_CURATOR_TRASH_TTL_DAYS`
(30) days. `lesson_restore(slug)` brings back a lesson deleted by a peer. The
loser of a conflict is in `…-lesson_replaced-<slug>/section.md`.

**First upgrade.** Files that already differ become the union of all lessons.
For one slug with different texts the later edit wins, no matter which node
upgraded last. Its time is the section's `ts` or, if later, the last write
recorded in that node's `events` (a patch does not change `ts`). With equal
times and no such record the longer text wins, because patches mostly add. A
lesson that one node deleted before the upgrade cannot be told apart from one
the other node added, so it **comes back**; remove it again afterwards.

**What the receiver does with a lesson.** It appears in the file and in the
lesson index. The scheduled Curator skips it: the node that wrote the current
text reviews it, so a node whose Curator is off has nobody reviewing its
lessons. A Curator run you start by hand reviews everything. A pin or a
`validated` tier protects a lesson only from the Curator of the node where it
was set. A guard whose lesson was edited on a peer becomes stale until it is
verified again.

**Peers without this feature.** Releases up to 0.36.1 skip tables they do not
know. Their version vector would still claim them as received, so lessons
have vector entries of their own (`lessons|<origin>`), and lesson rows are
sent only to a peer whose vector has the `lessons|` key. Everything else
keeps syncing with an older peer. It gets the lessons after its own upgrade,
but does not relay them before that.

## Transport

Each instance runs a client daemon (`sync/daemon.py`) and an HTTP server
(`sync/server.py`), symmetric:

```
POST /sync/pull  {vv}       -> {vv, changes}   rows the caller is missing
POST /sync/push  {changes}  -> {applied}        merge the caller's changes
```

Bearer-token auth (`THREADKEEPER_SYNC_TOKEN`), compared in constant time.
A connection that stays silent for 30 seconds in the middle of a request is
dropped, and a request with an unusable `Content-Length`, a body that is not
a JSON object, or a malformed change gets a `400` answer.
Transport is plain HTTP intended to run over an already-encrypted private
network (for example, WireGuard/OpenVPN/Tailscale); TLS can be fronted or added later
without protocol changes. NAT'd peers need a relay/rendezvous (future).
Self-healing: an unreachable peer just retries next tick.

## Trust model

**Every peer is equal-trust.** There are no per-table or per-row ACLs: any peer
that holds the shared token can write **any** replicated row (LWW by HLC means a
peer can also overwrite or tombstone rows another node authored). The mesh
assumes all machines belong to the same user. Guard the token accordingly and
use an encrypted private network or separate TLS. It does not provide hosted
user identity or tenant isolation. The local [project scopes, child memory
grants, and tool profiles](ARCHITECTURE.md#what-is-not-done) do not impose
per-peer access restrictions on replicated rows.

A pushed or pulled row may name only columns its table has. A changeset with
any other column name is refused as a whole (`400 bad_changes` on
`/sync/push`) and nothing from it is stored, so a peer cannot reach tables
outside the replicated set through a crafted row.

Because the DB replicates full private transcripts (`dialog_messages`), the
server **refuses to bind a wildcard or public address by default** — `0.0.0.0`,
`::`, a public IP, or an unresolvable hostname are rejected; only loopback and
private/link-local addresses are allowed. Bind an explicit private/VPN address
(e.g. your LAN or `10.8.0.x` VPN IP), or set
`THREADKEEPER_SYNC_ALLOW_PUBLIC_BIND=1` to override — only behind your own
network controls.

## Configuration (all OFF by default)

| env | meaning |
|---|---|
| `THREADKEEPER_SYNC_INTERVAL_S` | client reconcile tick; 0 = daemon off |
| `THREADKEEPER_SYNC_TIMEOUT_S` | seconds the client waits for one peer request (default 30) |
| `THREADKEEPER_SYNC_PEERS` | CSV of peer base URLs (`http://host:port`) |
| `THREADKEEPER_SYNC_LISTEN` | local `host:port` to serve; empty = no server |
| `THREADKEEPER_SYNC_TOKEN` | shared bearer token for peer auth |
| `THREADKEEPER_SYNC_ALLOW_PUBLIC_BIND` | allow binding a wildcard/public listen address (default off) |

Tools: `sync_status`, `sync_peers`, `sync_now`.

## Migration (opt-in, one-time, destructive)

The feature is dormant until `sync_state.sync_schema_version >=
SYNC_SCHEMA_VERSION`. (The gate deliberately lives in `sync_state`, not
`PRAGMA user_version` — the core DB owns `user_version` as its own
schema-migration counter.) The additive schema (sync columns + tables) rides the
core schema versioning and is applied automatically and safely. The **re-id**
(INTEGER PKs → global TEXT ids, references rewritten in lockstep, derived indexes
rebuilt) is a separate opt-in script and is **never auto-run**:

```
tk-sync-migrate            # dry-run: shows the plan, writes nothing
tk-sync-migrate --apply    # snapshots db.sqlite, then migrates; sets the sync gate
```

`--apply` first writes a **consistent single-file snapshot** (`VACUUM INTO`,
which reads through a live connection so WAL-resident committed pages are
captured — a plain file copy could miss them), then migrates in a transaction,
and is idempotent. Installing the feature without migrating leaves an existing
user completely unaffected (sync stays off).

### Operator order for `--apply`

`--apply` migrates the configured database only: a `--db` path that is not the
configured one is refused before the backup and before any write (point
`THREADKEEPER_DB` at it instead). Its first write, in its own transaction,
installs the local-ingest journal while the database is still single-node, so
the whole history is journaled and each loop keeps its unprocessed tail.

1. Before the backup is taken: stop the exchange, the hosts, ingest and every
   other process that writes to the database.
2. Run `tk-sync-migrate --apply`.
3. Resume only after checking `sync_state.sync_schema_version`, the capture
   triggers (`<table>__sync_ai/au/ad`) and the journal trigger
   (`dialog_messages__local_ingest_ai`).
4. If it fails after its first commit, do not run `--apply` again on the
   half-migrated database: restore the backup, check it, then retry.

## Cloning a DB / replica identity

The `node_id` lives inside the DB (`sync_state`), so **copying a migrated
`db.sqlite` — or the whole `~/.threadkeeper` state directory — onto a second
active machine duplicates the sync identity.** Because the version vector is
`MAX(hlc)` per `origin_node`, two independent HLC streams under the same origin
are indistinguishable: once a peer sees the higher stream it assumes every lower
timestamp for that origin is already known, and a valid change from the other
machine can be dropped **forever** (data loss, not an LWW collision on one row).

The distinction that matters:

- **Restoring a backup as a replacement** for the same writer (old machine gone)
  may keep the identity — there is still only one live writer for it.
- **Creating a second, simultaneously-writable replica** from a DB/state-dir
  copy **must reset the clone's identity before it accepts any local write or
  sync**:

```
tk-sync-reset-node            # dry-run: prints old/new node id + HLC high-water
tk-sync-reset-node --apply    # assigns a fresh node_id on THIS (clone) DB
```

`--apply` runs in one exclusive transaction: it preserves the DB's existing HLC
high-water mark (so a post-reset local write still dominates anything already
observed, including a future-skewed remote HLC), changes only
`sync_state.node_id`, clears seen-cursor state (`sync_peer_vv`), and atomically
replaces the `node.id` mirror. Historical rows keep their `origin_node` — that
history is already present in the copied DB. An identity file/DB mismatch check
is defense-in-depth but cannot detect a full state-dir copy, so this explicit
reset is the required path.

A clone needs nothing extra for lessons. Its record of the file belongs to the
old identity, so the first run treats the clone's `lessons.md` as in a first
upgrade: lessons only in the file are added, none is deleted.

The reset also empties the clone's local-ingest journal and zeroes its
learning-loop positions (see below): the copied dialog was ingested by the
source machine, so the clone's loops start from its own first ingest.

## Learning loops and replicated dialog

`dialog_messages` replicates; the marks that say "this row was reviewed" do
not. Left alone, every node's shadow reviewer, extract daemon and dialectic
miner would process the same synced rows (N machines ≈ N× LLM spend on one
window). They do not, because each loop reads only dialog **this node ingested
itself**.

`origin_node` cannot tell that: the capture trigger rewrites it on every local
`UPDATE`, so it names the last writer. Instead each database keeps a
node-local, never-replicated, never-pruned journal:

| Table | Holds |
| --- | --- |
| `dialog_local_ingest(seq, uuid)` | one row per dialog message inserted on this node outside a sync apply; `seq` is monotonic and survives `VACUUM` and row deletion |
| `learning_positions(role, seq)` | how far `shadow_review`, `extract` and `dialectic_mine` have read |
| `dialectic_batch_items(task_id, dialog_uuid)` | the exact rows a validator child was shown |

An `AFTER INSERT` trigger on `dialog_messages` fills the journal unless the
insert is a sync apply. Journal rows are never deleted, so the proof of local
ingest outlives the dialog row. The three loops read
`dialog_local_ingest JOIN dialog_messages WHERE seq > position`: a peer's rows
are not scanned and do not use up a pass's row limit. The `*_pass` events are
still written for status and telemetry, but they are no longer cursors, and
`events.target` is informational.

What this guarantees: **a row that reached a node only through sync is never
processed there.** It does not make one node the single owner of a `uuid`: if
a dialog is deleted and the same transcript is then ingested independently on
another node, both consider it theirs.

Consequences to plan for:

- A node whose loops are switched off has nobody reviewing its dialog. Peers
  do not pick it up.
- The journal is installed once, in one transaction, by the first start of a
  version that has it. On a database that never synced, every existing row is
  journaled (all of it is local) and each loop continues after its old cursor;
  a row that reused a freed rowid at or below that cursor counts as read. On a
  database that **already syncs** there is no reliable way to tell which
  historical rows were ingested here, so the journal starts empty and the
  positions at zero: dialog ingested before the upgrade and not yet reviewed,
  and the backlog of pending dialectic observations, are not processed
  automatically. Everything ingested afterwards is.
- Until the journal is installed (a busy database can postpone it), ingest and
  bundle import write nothing and the loops stand down; all of them retry.

### Dialectic validator

Observations and their leases replicate, `tasks` do not. On a synced database
the validator therefore works only on observations whose `dialog_uuid` is in
the local journal, on every read and every write:

| Observation | Handled by this node |
| --- | --- |
| dialog in the journal, dialog row present | fully |
| dialog in the journal, dialog row deleted | never batched; closed by the 30-day stale rule |
| dialog not in the journal | never changed, whatever its lease or age |

A batch is leased under a task id chosen up front, and its composition is
stored with the lease. When the task ends, rows it was shown are settled by
its exit code; rows that carry the lease but were not shown go back to the
queue. A database that never synced treats every observation as its own.

### Upgrading a syncing pair

`dialectic_observations.requeue_count` is a replicated column, added at start
by any version that has this change. A peer that lacks it rejects a whole
batch that carries an observation, whether or not the validator runs anywhere.

1. Stop the exchange (`THREADKEEPER_SYNC_INTERVAL_S=0`, or stop the hosts)
   before upgrading the first node.
2. Upgrade and start every node once.
3. Check the column exists on each database
   (`PRAGMA table_info(dialectic_observations)`), then resume the exchange.

Rolling back:

- Rolling back **the program only** keeps the upgraded schema, which older
  versions accept. Their cursors in `events` are stale, though: keep all four
  loops off (`THREADKEEPER_SHADOW_REVIEW_INTERVAL_S`,
  `THREADKEEPER_EXTRACT_INTERVAL_S`, `THREADKEEPER_DIALECTIC_MINE_INTERVAL_S`,
  `THREADKEEPER_DIALECTIC_VALIDATE_INTERVAL_S` = 0) and run no manual passes
  until the fixed version is back.
- Restoring **a database backup** taken before the upgrade brings back a
  database without the column: keep the exchange stopped until that node has
  started on the new version again.

Turning the validator on is a separate decision: it spends model time on the
node's own pending observations.

## Status / follow-ups

- Counter columns (`skill_usage.*_count`) merge by LWW for now (an increment on
  the losing side is dropped); a per-node partial-count CRDT summed at read
  (G-Counter style) fits the schema as a follow-up.
- Synced rows arrive without embeddings (never shipped) and are queued for a
  local vector: the queue is the rows whose `embed_backend` is NULL, served by a
  partial index, so an empty queue costs nothing on a store of any size.
  `/sync/push` embeds only a bounded slice per request so it can't blow the
  client timeout on a large initial corpus; vector maintenance drains the
  remainder in bounded ticks under `applying_guard`. All migrated-DB embedding
  backfills are derived-only: they preserve the row's `origin_node`/HLC and
  never append to the sync oplog. NULL embeddings are a valid eventual state
  until then.
- Who drains that queue depends on what runs on the node:

  | Node | Owner |
  |---|---|
  | ingester running | the ingest tick (`vector_maintenance.run_tick`): a bounded queue slice, a bounded step of the recovery scan for tagged rows whose vector is gone, and a bounded slice of BLOB→vec0 mirroring. Under a contextual generation note/dialog vectors come from dirty retrieval documents and concepts from the queue. |
  | ingester off, periodic reconcile on | the reconcile tick runs the same bounded step after every exchange, whatever its outcome — peer unreachable, push refused, nothing to merge. A node that only listens has no such tick: its queue is worked down by a slice per received push, or by `tk-vector-maintain` |
  | background daemons off, or a one-off manual reconcile | `tk-vector-maintain --db PATH`: offline, runs to the end, exits `0` when nothing is left queued, `1` when rows remain, `3` when the embedding model is not in the local cache. It opens only the named file, never uses the network, and changes no ids or HLCs. |

  A vector is stored only while the row still holds the text it was computed
  from; a row edited during inference stays queued.
- TLS termination in-process, mDNS/reachability-triggered sync, and a relay for
  NAT'd peers are follow-ups; the current MVP relies on a private network.
