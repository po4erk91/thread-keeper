# Store, move and delete memory

Start with a [backup](#storage) before changing an existing database.
The default is local SQLite for one user. Restrict access to your data and backups.
Encryption and [peer sync](sync.md) are separate, optional choices.

[Encryption](#opt-in-encrypted-storage-experimental) · [Deletion](#selective-erasure) · [Retention](#retention) · [Search](#embeddings)

## Storage

`~/.threadkeeper/db.sqlite` (overridable via `THREADKEEPER_DB`). WAL lets many
readers proceed alongside a writer; SQLite still serializes writers. Optional
`notes_vec` / `dialog_vec` HNSW indexes through `sqlite-vec` provide sub-linear
semantic search, with Python-side cosine as the extension-free fallback.

The DB runtime separates three lifecycles. `bootstrap_db()` performs path
hardening, WAL/schema migration, and vec-table setup once per process.
`read_db()` opens a short-lived autocommit connection with
`PRAGMA query_only=ON`, so retrieval cannot accidentally migrate, heartbeat,
or write. `run_write()` opens a fresh connection, acquires `BEGIN IMMEDIATE`,
runs a DB-only callback, and closes it; only `SQLITE_BUSY`/`SQLITE_LOCKED` are
retried with bounded jitter, including a lock hit while the connection is being
set up. `get_db()` remains a compatibility API for older low-level call sites;
its callers own and close their connections on every return or error, rolling
back uncommitted changes on close. Lesson lookups and listings follow this rule
while preserving their read counts. Connections are tracked, and the daemon
host logs the call site of any that keeps a write transaction open for a minute
or more.

Schema migration uses SQLite `PRAGMA user_version`: a current database skips
legacy `ALTER TABLE` work, while an old or fresh v0 database migrates once
under a writer transaction and records the current version. Every startup
also replays the idempotent baseline `CREATE ... IF NOT EXISTS` schema, so a
table added after the last version bump still reaches existing databases. Duplicate-column
migrations are the only expected no-op; other DDL errors are logged and raised.

On POSIX systems, startup and `get_db()` harden the default local store
best-effort: `~/.threadkeeper` is `0700`, while `db.sqlite`, SQLite
`-wal`/`-shm` sidecars, `~/.threadkeeper/.env`, curator `REPORT-*.md`
files, and headless spawn logs are owner-only (`0600`).

Use `tk-backup` for disaster recovery. In the default SQLite profile it uses
`VACUUM INTO`; the encrypted profile uses SQLCipher's online backup API into a
new encrypted destination. Both paths include committed frames still living in
the live `-wal` sidecar without quiescing background writers:

```bash
tk-backup create ~/threadkeeper-backup.sqlite
THREADKEEPER_DB=/path/to/db.sqlite tk-backup create ./backup.sqlite
```

Restore is intentionally explicit because it replaces the store. Stop
thread-keeper servers and CLI sessions first, then swap in the verified
single-file backup; the command removes stale `db.sqlite-wal` and
`db.sqlite-shm` sidecars around the swap.

```bash
tk-backup restore ~/threadkeeper-backup.sqlite --yes
```

A raw `cp ~/.threadkeeper/db.sqlite backup.sqlite` is not a safe live backup in
WAL mode because recent committed transactions may exist only in
`db.sqlite-wal`. If you insist on raw filesystem copies, stop every writer
first and copy `db.sqlite`, `db.sqlite-wal`, and `db.sqlite-shm` together. To
wipe memory, also stop thread-keeper first, then remove the main DB and both
sidecars.

For a selective, human-inspectable migration or audit, use
`tk-semantic-bundle`. It writes a versioned `manifest.json` and canonical
`records.jsonl`; every record has a SHA-256 content hash, source namespace and
ID, provenance/authority metadata, temporal fields, and deletion or
invalidation state. It is not a disaster-recovery snapshot and does not
replace active-active sync:

| Need | Use |
| --- | --- |
| Recover an exact local store after loss | `tk-backup` |
| Keep live, compatible instances converged | instance sync |
| Move or inspect selected semantic memory | `tk-semantic-bundle` |

```bash
# Default: semantic threads, notes, concepts, distillations, lessons, skills,
# and graph links. Raw dialog, task logs, and personal memory stay out.
tk-semantic-bundle export ./memory.bundle --namespace laptop-2026

# Opt in to each sensitive class independently when it is needed.
tk-semantic-bundle export ./complete.bundle --namespace laptop-2026 \
  --include-personal-memory --include-dialog --include-task-logs

# Import is a dry run unless --apply is explicit.
tk-semantic-bundle import ./memory.bundle
tk-semantic-bundle import ./memory.bundle --apply
```

An import first validates the manifest schema and every hash, then reports
additions, conflicts, invalid records, and its namespace choice without
writing. Applied imports retain source IDs in the local
`semantic_bundle_import_records` namespace ledger; an identical re-import is
idempotent, while changed source content reports a deterministic conflict.
The format has a documented crosswalk to the evolving
[W3C AI Agent Memory Interoperability work](https://www.w3.org/groups/cg/ai-agent-memory-interop/)
and [IETF AIMEM bundle draft](https://www.ietf.org/archive/id/draft-vu-aimem-bundle-00.html),
but does not claim conformance to either draft. The crosswalk is deliberately
conceptual, not a wire-format mapping:

| ThreadKeeper bundle v1 | External direction | Deliberate difference |
| --- | --- | --- |
| versioned manifest + canonical JSONL | AIMEM envelope and versioning | Directory/JSONL rather than the draft's one JSON object |
| `source.namespace` + source-ID ledger | AIMEM producer namespace and replay identity | Local namespace strings are not AIMEM URNs |
| record and stream SHA-256 hashes | AIMEM checksum/content-hash concepts | No signature or authenticity claim |
| typed records and graph links | AIMEM chunks and edges | ThreadKeeper types and relations remain local |
| egress class, authority, valid time, tombstone | W3C work on memory metadata, sharing, and revocation | Local policy metadata; not an external profile |

The IETF document is an Internet-Draft and the W3C group is still developing
its protocol, so compatibility must be reviewed again before publishing an
external-profile claim.

## Opt-in encrypted storage (experimental)

The default `sqlite` profile is unchanged. For sensitive memory at rest, the
optional `sqlcipher` profile encrypts the main database, WAL/rollback-journal
pages, and profile-aware snapshots with SQLCipher. SQLCipher temporary
structures are kept in memory with cipher memory security enabled. Install it
explicitly and initialize a new store before starting any MCP server:

```bash
pip install 'threadkeeper[encrypted]'
tk-storage init --db ~/.threadkeeper/secure.sqlite
export THREADKEEPER_DB=~/.threadkeeper/secure.sqlite
export THREADKEEPER_STORAGE_PROFILE=sqlcipher
```

The profile name may live in normal configuration; the encryption key never
does. Thread-keeper generates a random key and retrieves it from the operating
system secret store through `keyring`. It never accepts a key in an environment
variable, config file, command argument, event, log, or telemetry. If the
secret store, SQLCipher backend, or key is unavailable, opening the encrypted
profile fails closed. A wrong key cannot initialize or replace an existing
database.

Use the normal backup command after enabling the profile; it recognizes the
profile and creates an encrypted destination with its own OS-secret-store key:

```bash
tk-backup create ~/threadkeeper-secure-backup.sqlite
tk-backup restore ~/threadkeeper-secure-backup.sqlite --yes
tk-storage integrity-check --db ~/.threadkeeper/secure.sqlite
tk-storage rekey --db ~/.threadkeeper/secure.sqlite
```

Stop all MCP servers, the daemon host, and CLI sessions before a restore or
rekey. If a machine loses power during rekey, normal opens intentionally stop;
run `tk-storage recover-rekey --db …` to have the OS secret store validate and
finish the pending rotation without printing either key. Back up the operating
system account and its secret store according to your platform's recovery
procedure. Thread-keeper deliberately has no key-export command: exporting a
raw database key into a shell history or ordinary file defeats this profile.

Move an existing store through a separately validated output path. The source
is never replaced, so it remains available until the new store has been
verified:

```bash
tk-storage migrate ~/.threadkeeper/db.sqlite ~/.threadkeeper/secure.sqlite \
  --from-profile sqlite --to-profile sqlcipher
tk-storage migrate ~/.threadkeeper/secure.sqlite ~/.threadkeeper/plain.sqlite \
  --from-profile sqlcipher --to-profile sqlite
```

Only switch `THREADKEEPER_DB` and `THREADKEEPER_STORAGE_PROFILE` after the
destination passes `tk-storage integrity-check` (for SQLCipher) or
`sqlite3 <path> 'PRAGMA integrity_check'` (for ordinary SQLite). The migration
checks integrity plus table/index/trigger coverage before the destination is
atomically published.

This is an at-rest database profile, not full-device encryption. It does not
encrypt task logs, curator reports/snapshots, exported briefs, source CLI
transcripts, skills, `node.id`, or sync traffic. Put the whole state directory
on full-disk encryption, use the existing owner-only permissions, set retention
for logs/reports, and use TLS/private networking for sync. The profile is
experimental: automated SQLCipher coverage currently runs on Linux; validate
the OS keyring integration on macOS or Windows before relying on it for a
recovery-sensitive deployment.

## Selective Erasure

For one regretted or sensitive conversation, use targeted erasure instead of
removing the whole database:

```bash
tk-forget <session-or-cid>          # dry-run
tk-backup create ~/threadkeeper-before-forget.sqlite
tk-forget <session-or-cid> --apply
```

The MCP equivalent is `forget(selector, dry_run=True)`, with `dry_run=False`
for the destructive call. `selector_type="auto"` treats thread IDs and dialog
UUIDs specially, otherwise it treats the selector as the conversation
`session_id`/cid used by `dialog_messages`. The deletion cascades through the
stores that can hold direct content or durable derivatives. `lessons.md` and
SKILL.md files are not rewritten automatically because they may contain
generalized guidance mixed with the cited source; the report lists matching
lessons/skills under `review_required` so a human or foreground agent can
decide whether to edit, keep, or remove them.

## Retention

Scheduled retention starts off. Before enabling
`THREADKEEPER_RETENTION_INTERVAL_S`, review the
[retention settings](CONFIGURATION.md#settings-reference). Completed tasks
have a 30-day window by default. Set `THREADKEEPER_TASK_RETENTION_DAYS=0`
to keep them indefinitely. The windows for dialogs, signals, events and
probe results start at zero. Dialog pruning
keeps `dialog_fts`, `dialog_vec`, and `dialog_vec_map` consistent with
`dialog_messages`.

`mp_dashboard()` reports DB file size, WAL/SHM sidecar size, and row counts for
the high-volume tables (`dialog_messages`, `dialog_fts`, `dialog_vec`,
`signals`, `events`, `tasks`, `probe_results`) so growth is visible before it
becomes a problem.

Terminal Curator passes own their frozen batch text, `REPORT-*`, `AUDIT-*`, and
destructive snapshot; Evolve handoffs own their `RESEARCH-*` digest. The
retention daemon keeps active/retryable work, recovery material, and endorsed
but unapplied current reports. Retired reports can expire under the same
age/count bounds as applied work. Retirement records outlive the report files
and newer passes. After both enabled workflow bounds expire, cleanup first
compacts batch/research bodies to a SHA-256 plus a 512-character summary and
removes only owned files. A later pass removes the compacted rows. File removal
is path-contained to the configured Curator or Evolve directory, rejects
symlinks, and is journaled so an interrupted delete retries safely. Use
`workflow_retention_preview()` for the dry-run counts/bytes and oldest terminal
pass; `mp_dashboard()` shows its latest outcome. A selective `forget()` that
matches a frozen workflow body compacts it immediately, including active work;
the normal report/lesson review guidance still applies to generalized content.

`db_compact()` is the opt-in disk-reclaim tool: `VACUUM` + a mandatory
`dialog_fts` rebuild (schema v2 keys the FTS index on `dialog_messages`
rowids, which `VACUUM` is permitted to renumber — the rebuild is what
keeps search correct). Run it once in a quiet window after upgrading to
the v2 schema to shrink the DB file by roughly the old FTS shadow copy
(~465 MB on a 2.7 GB DB); day-to-day it is never required.

With sqlite-vec available, embeddings use vec0 as their single local store;
the base-table BLOB is retained only as a fallback on hosts without the
extension. Existing dual-copy databases can be converted safely in two steps:

```text
db_deduplicate_embeddings(dry_run=True)   # coverage + reclaim estimate
db_deduplicate_embeddings(dry_run=False)  # clear only confirmed duplicates
db_compact()                              # shrink the SQLite file
```

Hooks and small runtime artifacts: `~/.threadkeeper/hooks/`.

Spawn task spool files live in `THREADKEEPER_TASK_LOG_DIR` (default
`~/.threadkeeper/tasks`). The directory is created owner-only (`0700`) inside
the hardened `~/.threadkeeper` perimeter by default; explicit overrides are
refused when the configured directory is a symlink or is not owned by the
current user. `spawn()` creates captured headless `.log`, stdin prompt spool,
and visible `.command` files with no-follow owner-only opens. Git-backed spawns
also create their isolated worktrees there. `task_logs()` accepts only a valid,
registered task ID and opens its captured log directly inside the configured
spool. It refuses symlinked path components and unsafe files without creating
or changing permissions on directories. It reads at most the last 256 KiB
of output and returns at most that many output characters, plus a truncation
marker when earlier bytes were omitted. The default is the last 80 lines;
`tail_lines=0` requests all available lines within the same byte bound.
Reads use the file size observed at the start; later appends appear on the next
read. `consolidate()` garbage-collects task
spool files once their task row is no longer retained.

Task worktrees use the same retention bounds. Before removing history,
`consolidate()` saves cleanup eligibility in a separate ownership record.
It uses `git worktree remove` and deletes only the recorded temporary branch,
after checking that its tip is retained elsewhere. Failed or interrupted cleanup
keeps that record; rerun the dry run after saving work on another branch,
publishing commits, or resolving the reported block. Apply cleanup only after
reviewing that report. A changed branch or checkout must be reviewed manually.
Older checkouts without ownership records are reported as `ownership_unknown`
and kept; their task rows also stay available for manual review. Verify their
Git status and saved commits before removing them
manually with Git; directory names alone never establish ownership.

---

## Embeddings

Short notes and dialog turns (up to 280 characters) have a separate,
deterministic `context-v1` search document. It adds a bounded thread or
conversation subject, kind or role, source, scope and date. Search results and
evidence links still show the original text. Longer entries get no prefix;
dialog embedding input keeps its existing 2,000-character bound.
Lexical search indexes the subject and original body. Bookkeeping fields stay
out of lexical matches, so a scope label cannot create an unrelated result.
Similarity checks used to merge duplicate notes keep their body-only vectors.

Existing stores keep their active index until `tk-migrate-embeddings --all`
builds and validates the contextual generation. The same atomic switch selects
both contextual FTS and vectors; `--rollback` restores the prior search contract.
New notes are searchable immediately on a contextual store. Ingest catches up
other writers in bounded batches. Source edits mark derived documents dirty,
stale vectors are excluded, and deleting a conversation subject refreshes its
remaining turns. Project and child access, invalidation and retention filters
run before ranking. Provider egress keeps the existing category policy: work
dialogs remain searchable, and personal memory stays gated. Context projections
never read the personal-memory stores. No model generates the added context.

Run `python -m pytest tests/test_contextual_retrieval_eval.py -s` for a fixed
synthetic comparison of body-only and contextual retrieval. Its JSON report
includes Recall@3, MRR, wrong-project hits, returned bytes, query latency and
index size. These small-corpus results describe the regression fixture, not
accuracy across a user's full memory store.

Semantic search runs `paraphrase-multilingual-MiniLM-L12-v2` (384-dim,
RU+EN+50 langs). The default backend is **fastembed / ONNX Runtime** — no
PyTorch. A model-loaded process sits at ~700 MB physical footprint
(~850 MB RSS), down from ~1.8 GB on the PyTorch backend.

The model artifact is loaded from an immutable, backend-specific Hugging Face
commit by default. The active model and revision are part of the stored
embedding-generation fingerprint shown by `mp_dashboard()`, so changing a
snapshot cannot silently mix vectors with an older space. Set
`THREADKEEPER_EMBED_LOCAL_FILES_ONLY=1` after priming the Hugging Face cache to
run semantic search without model-download network access.

A **sentence-transformers** (PyTorch) backend is kept as an opt-in fallback.
It is heavier (~1.8 GB RSS) and produces vectors that are *not numerically
identical* to the ONNX backend's, so switching backends warrants a recompute:

```bash
# Install the fallback runtime and switch to it:
pip install -e '.[semantic-st]'
export THREADKEEPER_EMBED_BACKEND=sentence-transformers

# After any backend switch, homogenize the stored corpus so queries and
# stored vectors live in the same space:
tk-migrate-embeddings --all          # stage both stores, validate, atomically activate
tk-migrate-embeddings --notes-only   # build part of a target; activation stays pending
tk-migrate-embeddings --status       # active/staging/coverage/validation report
tk-migrate-embeddings --rollback     # atomically return to the prior generation
```

The migration is batched, resumable, and idempotent. It stores target vectors
under a separate generation while the durable active-generation pointer keeps
the prior space queryable. An interrupted command resumes the staged target;
readers never see it until `--all` validates full note/dialog coverage and
switches the one pointer in a SQLite transaction. `--rollback` is the inverse
transaction and leaves the failed target available for inspection or a later
retry. Both backends emit 384-dim vectors, so the `vec0` schema is unchanged.

**Intentional model revision upgrade.** Set `THREADKEEPER_EMBED_REVISION` to
the immutable commit for the selected backend's Hugging Face artifact, restart
the host, then run `tk-migrate-embeddings --all`. A changed revision is a new
embedding generation. During staging, queries are encoded against the durable
old generation and keep their semantic recall; the new configuration is not
exposed until activation. The migration output and `mp_dashboard()` show
active, staging, coverage, validation, and activation state.

Stored rows carry an embedding-generation fingerprint, not just the backend:
backend, model ID, vector dimension, pooling contract, and compatible runtime
version. Newly derived lessons, skills, notes, and dialectic claims additionally
record writer provider/model/revision plus source event or thread references;
those records contain pointers and hashes, not another copy of transcript text.
The fixed anonymized upgrade corpus runs both old→new and new→old paths before
activation, with explicit recall, abstention, knowledge-update, and
derived-memory decision thresholds. Run `python -m threadkeeper.eval` to print
that release-gate report.

Retrieval is hybrid by default. FTS candidate generation always runs, even
when embeddings are installed or only part of the corpus has vectors. Dense
and lexical candidates are over-fetched and fused with reciprocal-rank fusion;
role filters are applied before dialog top-k selection. An over-specific FTS
AND query retries once as BM25-ranked OR, while raw dense evidence below the
calibrated cosine floor is discarded before fusion. Consequently a missing
host, empty vec index, partial re-embedding, or irrelevant nearest neighbour
degrades to lexical recall/abstention instead of returning noise.

**Swapping in a different-width model.** The `notes_vec` / `dialog_vec` tables
are created as `FLOAT[EMBED_DIM]`, default 384. If you point
`THREADKEEPER_EMBED_MODEL` at a model of a different dimension, also set
`THREADKEEPER_EMBED_DIM` to its width and recreate the `*_vec` tables —
otherwise every vec0 insert mismatches the schema and the fast KNN path goes
dead (the failed insert leaves the BLOB fallback intact). thread-keeper
logs a one-line warning naming both dimensions and this knob when it detects the
mismatch, rather than failing silently.

**Daemon-host + thin servers (on by default).** With
`THREADKEEPER_DAEMON_HOST` (`1` by default; `0` reverts to per-process daemon
threads), one headless
host process per machine (`python -m threadkeeper.host`) owns the warm
embedding model, the background loops, and a narrow embed-only unix socket
(`THREADKEEPER_HOST_SOCK`, default `<db dir>/host.sock`). Per-session servers
run thin instead — no ONNX, no daemon threads — and send any text needing a
vector to the host over that socket instead of loading a model locally; the
host's own background ingest daemon does the ongoing content-embedding work.
If the host is unreachable a query embedding returns nothing and the caller
falls back per `THREADKEEPER_THIN_EMBED_FALLBACK`: `fts` (default) runs
FTS-only search, `local` lazily loads the model in-process instead. The
host is elected via a flock and spawned detached by a thin server that finds
none, which it checks when it starts and again on its first write;
`memory_guard` supervises it — respawning it if its heartbeat goes
stale past `THREADKEEPER_HOST_HEARTBEAT_TTL_S` — instead of idle-retiring it
the way a thin server would be. A host that wedges while still alive (stale
heartbeat, lock still held) is recovered too: after
`THREADKEEPER_HOST_WEDGE_KILL_AFTER_S` (default 600 s) of silence the
supervisor verifies the pid recorded in `<db dir>/host.pid` still belongs to a
`threadkeeper.host` process, SIGTERMs it (SIGKILL after a grace period), and
spawns a fresh host. Silence is measured on the heartbeat of that pid's own
session, so a working host is never killed for a stale row of an older one. See `docs/ARCHITECTURE.md` for the full design.

[Back to Thread Keeper](../README.md#guides)
