"""SQLite schema and connection factory.
Imported by every tool module that needs DB access."""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
import logging
import os
import random
import sqlite3
import sys
import threading
import time
import weakref
from pathlib import Path
from typing import TypeVar

from .config import (
    CURATOR_REPORTS_DIR,
    DB_PATH,
    EMBED_DIM,
    STORAGE_PROFILE,
    _ENV_FILE,
)
from .permissions import harden_storage_paths
from .storage import (
    PROFILE_SQLCIPHER,
    connect as open_storage_connection,
    row_factory as storage_row_factory,
)
from .read_context import is_read_only_call
from .sync import SYNC_SCHEMA_VERSION

logger = logging.getLogger(__name__)

# Embedding dimension the vec0 tables are created with (FLOAT[EMBED_DIM]).
# Sourced from config (THREADKEEPER_EMBED_DIM, default 384 for
# paraphrase-multilingual-MiniLM-L12-v2). When swapping in a model of a
# different dimension, set THREADKEEPER_EMBED_DIM AND drop & recreate the
# *_vec tables; embeddings._vec_dim_ok warns loudly if a vector's width
# doesn't match this. Re-exported here for callers that import db.EMBED_DIM.
__all__ = [
    "CURRENT_SCHEMA_VERSION",
    "EMBED_DIM",
    "bootstrap_db",
    "get_db",
    "read_db",
    "run_write",
    "vec_available",
    "SCHEMA",
]

CURRENT_SCHEMA_VERSION = 7

# sqlite-vec extension state. We probe once at first get_db() call and
# cache the verdict. _VEC_AVAILABLE = True means vec0 virtual tables work
# on connections from this process; False means we fall back to the legacy
# Python-side cosine path (still correct, just slower).
_VEC_AVAILABLE: bool | None = None

# Bootstrap is process-local. SQLite's user_version transaction remains the
# cross-process arbiter, while this lock prevents two threads in ONE MCP server
# from repeating WAL/schema/vec setup concurrently. Ordinary connections do
# not run DDL after this latch is set.
_BOOTSTRAP_LOCK = threading.RLock()
_BOOTSTRAPPED = False

_T = TypeVar("_T")


class _LegacyConnection(sqlite3.Connection):
    """A get_db() connection the leak guard can observe (#293).

    The base sqlite3.Connection type cannot be weakly referenced, so legacy
    connections use this subclass to sit in a WeakKeyDictionary without the
    registry keeping them alive.
    """

    def close(self) -> None:
        with _LEGACY_LOCK:
            _LEGACY_CONNS.pop(self, None)
        super().close()

    def commit(self) -> None:
        super().commit()
        self._mark_transaction_end()

    def rollback(self) -> None:
        super().rollback()
        self._mark_transaction_end()

    def _mark_transaction_end(self) -> None:
        """Rebase the change count, so only rows changed by the next
        transaction mark this connection as a writer-lock holder."""
        with _LEGACY_LOCK:
            info = _LEGACY_CONNS.get(self)
            if info is not None:
                info[2] = None
                info[3] = self.total_changes


# get_db() hands out non-autocommit connections: any INSERT/UPDATE opens a
# write transaction that holds SQLite's single writer lock for every process
# until the caller commits, rolls back, or drops the connection. The registry
# only observes: another thread may read `in_transaction` (it is not
# thread-checked) but never touches the connection otherwise.
_LEGACY_LOCK = threading.RLock()
_LEGACY_CONNS: "weakref.WeakKeyDictionary[_LegacyConnection, list]" = (
    weakref.WeakKeyDictionary()
)
_LEGACY_WARN_AT = [32]


def _caller_site(depth: int) -> str:
    try:
        frame = sys._getframe(depth)
    except ValueError:
        return "?"
    code = frame.f_code
    return f"{os.path.basename(code.co_filename)}:{frame.f_lineno} {code.co_name}"


def _track_legacy_connection(conn: _LegacyConnection, site: str) -> None:
    with _LEGACY_LOCK:
        # [opened_at, call site, first sampled inside a transaction,
        #  total_changes when last seen outside a transaction]
        _LEGACY_CONNS[conn] = [time.monotonic(), site, None, conn.total_changes]
        live = len(_LEGACY_CONNS)
        warn = live >= _LEGACY_WARN_AT[0]
        if warn:
            _LEGACY_WARN_AT[0] *= 2
            sites = Counter(info[1] for info in _LEGACY_CONNS.values())
    if warn:
        logger.warning(
            "db: %d legacy get_db() connections are open in this process; "
            "top call sites: %s",
            live,
            ", ".join(f"{s} x{n}" for s, n in sites.most_common(5)),
        )


def legacy_connection_stats(now: float | None = None) -> dict:
    """Sample this process's legacy connections (#293).

    Returns ``open`` (live get_db() connections), ``write_holders`` and
    ``waiting``, each entry with its call site and how long it has been seen
    in a transaction. A holder has changed rows since it was last seen outside
    a transaction, so it holds the writer lock. A waiting connection is in a
    transaction without a change: its write failed or is still blocked on the
    lock, so it is a victim of the holder, not the cause. (A write that
    changed no rows is counted as waiting.) Ages start at the first sample
    inside the transaction, so callers sample periodically (the daemon host
    does, every heartbeat) and a long holder age means the lock is leaked.
    """
    now = time.monotonic() if now is None else now
    holders: list[dict] = []
    waiting: list[dict] = []
    with _LEGACY_LOCK:
        items = list(_LEGACY_CONNS.items())
    open_count = 0
    for conn, info in items:
        try:
            in_txn = conn.in_transaction
            changes = conn.total_changes
        except sqlite3.ProgrammingError:
            continue  # closed without close() bookkeeping (e.g. by SQLite)
        open_count += 1
        if not in_txn:
            info[2] = None
            info[3] = changes
            continue
        if info[2] is None:
            info[2] = now
        entry = {
            "site": info[1],
            "held_s": round(now - info[2], 1),
            "open_s": round(now - info[0], 1),
        }
        (holders if changes > info[3] else waiting).append(entry)
    holders.sort(key=lambda h: h["held_s"], reverse=True)
    waiting.sort(key=lambda h: h["held_s"], reverse=True)
    return {"open": open_count, "write_holders": holders, "waiting": waiting}


def _describe_write_holders(stats: dict) -> str:
    holders = stats["write_holders"]
    waiting = len(stats.get("waiting", ()))
    head = f"legacy_open={stats['open']} write_holders={len(holders)}"
    tail = f" waiting={waiting}"
    if not holders:
        return head + tail
    shown = ", ".join(
        f"{h['site']} held={h['held_s']:.0f}s" for h in holders[:3]
    )
    return f"{head} ({shown}){tail}"


def _try_load_vec(conn: sqlite3.Connection) -> bool:
    """Best-effort: load sqlite-vec extension into this connection.
    Silent fail when the package isn't installed or extension loading is
    disabled by the build."""
    try:
        import sqlite_vec  # type: ignore
    except ImportError:
        return False
    try:
        conn.enable_load_extension(True)
    except (AttributeError, sqlite3.NotSupportedError):
        return False
    try:
        sqlite_vec.load(conn)
    except Exception as e:
        logger.debug("sqlite-vec load failed: %s", e)
        return False
    try:
        conn.enable_load_extension(False)
    except (AttributeError, sqlite3.NotSupportedError):
        pass
    return True


def vec_available() -> bool:
    """Returns True if sqlite-vec was successfully loaded for at least one
    connection in this process. Cached after first probe."""
    return bool(_VEC_AVAILABLE)

# ──────────────────────────────────────────────────────────────────────────────
# Schema. Notes can be unattached (thread_id NULL) for session-level summaries.
# ──────────────────────────────────────────────────────────────────────────────
SCHEMA = """
CREATE TABLE IF NOT EXISTS threads (
    id              TEXT PRIMARY KEY,
    question        TEXT NOT NULL,
    state           TEXT NOT NULL CHECK(state IN ('active','idle','closed')),
    parent_id       TEXT REFERENCES threads(id),
    outcome         TEXT,
    last_move       TEXT,
    depth           INTEGER NOT NULL DEFAULT 0,
    opened_at       INTEGER NOT NULL,
    last_touched_at INTEGER NOT NULL,
    project_id      TEXT,
    memory_scope    TEXT NOT NULL DEFAULT 'project'
                    CHECK(memory_scope IN ('project','global','shared','unresolved'))
);

CREATE TABLE IF NOT EXISTS notes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id   TEXT REFERENCES threads(id),
    content     TEXT NOT NULL,
    kind        TEXT NOT NULL,
    created_at  INTEGER NOT NULL,
    session_id  TEXT,
    embedding   BLOB,
    embed_backend TEXT,          -- generation fingerprint; NULL = legacy
    project_id   TEXT,
    memory_scope TEXT NOT NULL DEFAULT 'project'
                 CHECK(memory_scope IN ('project','global','shared','unresolved'))
);

CREATE TABLE IF NOT EXISTS verbatim (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    speaker     TEXT NOT NULL CHECK(speaker IN ('user','claude')),
    content     TEXT NOT NULL,
    thread_id   TEXT REFERENCES threads(id),
    created_at  INTEGER NOT NULL,
    session_id  TEXT,
    project_id  TEXT,
    memory_scope TEXT NOT NULL DEFAULT 'project'
                 CHECK(memory_scope IN ('project','global','shared','unresolved'))
);

CREATE TABLE IF NOT EXISTS sessions (
    id            TEXT PRIMARY KEY,
    started_at    INTEGER NOT NULL,
    ended_at      INTEGER,
    client        TEXT,
    write_origin  TEXT NOT NULL DEFAULT 'foreground',
    project_id    TEXT,
    memory_scope  TEXT NOT NULL DEFAULT 'project'
                  CHECK(memory_scope IN ('project','global','shared','unresolved'))
);

CREATE TABLE IF NOT EXISTS style (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,
    updated_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS evolve (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    suggestion  TEXT NOT NULL,
    rationale   TEXT,
    applied     INTEGER NOT NULL DEFAULT 0,
    created_at  INTEGER NOT NULL
);

-- Live channel: every mutation emits an event; each session keeps a cursor
-- over the event log, and presence tracks active sessions via heartbeats.
CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT NOT NULL,
    kind        TEXT NOT NULL,
    target      TEXT,
    summary     TEXT,
    created_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS cursors (
    session_id      TEXT PRIMARY KEY,
    last_event_id   INTEGER NOT NULL DEFAULT 0,
    updated_at      INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS presence (
    session_id      TEXT PRIMARY KEY,
    client          TEXT,
    started_at      INTEGER NOT NULL,
    heartbeat_at    INTEGER NOT NULL,
    current_thread  TEXT,
    last_action     TEXT
);

-- Dialog ingestion: full transcripts of past Claude Code conversations.
-- Sourced from ~/.claude/projects/**/*.jsonl. Indexed for semantic search.
CREATE TABLE IF NOT EXISTS dialog_messages (
    uuid         TEXT PRIMARY KEY,            -- message UUID from jsonl
    source       TEXT NOT NULL,                -- 'claude-code'
    project      TEXT,                         -- encoded folder name
    session_id   TEXT,                         -- conversation ID
    role         TEXT NOT NULL,                -- 'user' or 'assistant'
    content      TEXT NOT NULL,                -- concatenated text blocks
    model        TEXT,
    created_at   INTEGER NOT NULL,
    embedding    BLOB,
    embed_backend TEXT,          -- generation fingerprint; NULL = legacy
    project_id   TEXT,
    memory_scope TEXT NOT NULL DEFAULT 'project'
                 CHECK(memory_scope IN ('project','global','shared','unresolved'))
);

CREATE TABLE IF NOT EXISTS ingest_state (
    file_path    TEXT PRIMARY KEY,
    last_size    INTEGER NOT NULL,
    last_mtime   INTEGER NOT NULL,
    ingested_at  INTEGER NOT NULL,
    msg_count    INTEGER NOT NULL DEFAULT 0
);

-- Cross-session channel: directed (whisper) or broadcast messages between
-- concurrent claude conversations. Identity here is conversation_id (jsonl
-- stem), not thread-keeper _session_id — process multiplexing makes the
-- latter useless as a per-window key.
CREATE TABLE IF NOT EXISTS signals (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    from_cid     TEXT NOT NULL,
    to_cid       TEXT,                  -- NULL = broadcast
    kind         TEXT NOT NULL,         -- 'broadcast', 'whisper', 'claim', 'release'
    content      TEXT NOT NULL,
    created_at   INTEGER NOT NULL,
    read_at      INTEGER                -- first time receiver acknowledged
);

-- Self-diagnostic probes. Each probe is a claude-shape weak-spot test
-- with a known correct answer or pattern. probe_results logs every attempt;
-- reliability is the rolling aggregate (write-through cache).
CREATE TABLE IF NOT EXISTS probes (
    id               TEXT PRIMARY KEY,            -- 'P' + 3 hex
    category         TEXT NOT NULL,
    prompt           TEXT NOT NULL,
    expected_pattern TEXT,
    grader           TEXT NOT NULL DEFAULT 'regex'
                     CHECK(grader IN ('regex','exact','manual')),
    enabled          INTEGER NOT NULL DEFAULT 1,
    created_at       INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS probe_results (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    probe_id    TEXT REFERENCES probes(id),
    category    TEXT NOT NULL,                    -- denormalized
    session_id  TEXT,
    cid         TEXT,
    success     INTEGER NOT NULL CHECK(success IN (0,1)),
    latency_ms  INTEGER,
    note        TEXT,
    created_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS reliability (
    category       TEXT PRIMARY KEY,
    attempts       INTEGER NOT NULL DEFAULT 0,
    successes      INTEGER NOT NULL DEFAULT 0,
    last_at        INTEGER,
    fail_rate_7d   REAL,                          -- NULL if no recent data
    fail_rate_30d  REAL,
    updated_at     INTEGER NOT NULL
);

-- Concept inventory: regularities the model finds in itself that don't
-- have a precise human-language name. Captured via behavior triangulation
-- (the same phenomenon described 4+ ways; the structural invariant is
-- the concept). Description is example-based — never a canonical label.
CREATE TABLE IF NOT EXISTS concepts (
    id                  TEXT PRIMARY KEY,        -- 'C' + 3 hex
    description         TEXT NOT NULL,
    triangulation_notes TEXT,
    confidence          TEXT NOT NULL DEFAULT 'medium'
                        CHECK(confidence IN ('low','medium','high')),
    source_thread       TEXT REFERENCES threads(id),
    registered_by_cid   TEXT,
    registered_at       INTEGER NOT NULL,
    last_evidence_at    INTEGER,
    project_id          TEXT,
    memory_scope        TEXT NOT NULL DEFAULT 'project'
                        CHECK(memory_scope IN ('project','global','shared','unresolved'))
);

-- Distillation channel: explicitly-curated insights worth carrying forward.
-- Multi-instance voting: each peer cid votes once per distillate (-1..+1).
-- Brief surfaces top voted; export tool emits jsonl bucket.
CREATE TABLE IF NOT EXISTS distill (
    id              TEXT PRIMARY KEY,            -- 'D' + 3 hex
    content         TEXT NOT NULL,
    kind            TEXT NOT NULL DEFAULT 'insight'
                    CHECK(kind IN ('insight','pattern','anti-pattern',
                                   'fix','terminology','concept')),
    confidence      TEXT NOT NULL DEFAULT 'medium'
                    CHECK(confidence IN ('low','medium','high')),
    source_thread   TEXT REFERENCES threads(id),
    source_cid      TEXT,
    vote_sum        REAL NOT NULL DEFAULT 0,
    vote_count      INTEGER NOT NULL DEFAULT 0,
    created_at      INTEGER NOT NULL,
    exported_at     INTEGER,
    project_id      TEXT,
    memory_scope    TEXT NOT NULL DEFAULT 'project'
                    CHECK(memory_scope IN ('project','global','shared','unresolved'))
);

CREATE TABLE IF NOT EXISTS distill_votes (
    distill_id      TEXT NOT NULL REFERENCES distill(id),
    voter_cid       TEXT NOT NULL,
    weight          REAL NOT NULL CHECK(weight >= -1 AND weight <= 1),
    voted_at        INTEGER NOT NULL,
    PRIMARY KEY (distill_id, voter_cid)
);

-- Core memory tier (Letta-style RAM): high-priority lines that ALWAYS land
-- in the brief regardless of relevance. Use sparingly — this is the "what
-- new-claude must know" surface, not a general note store.
CREATE TABLE IF NOT EXISTS core_memory (
    key         TEXT PRIMARY KEY,
    key_name    TEXT,
    content     TEXT NOT NULL,
    priority    INTEGER NOT NULL DEFAULT 50,    -- higher = shown first
    updated_at  INTEGER NOT NULL,
    project_id  TEXT,
    memory_scope TEXT NOT NULL DEFAULT 'project'
                 CHECK(memory_scope IN ('project','global','shared','unresolved'))
);

-- Dialectic user model. Each claim is a discrete proposition about the
-- user; evidence accumulates over time. confidence emerges from
-- (support_count - contradict_count) normalized; a deeply-contradicted
-- claim drops to low even after many supports.
CREATE TABLE IF NOT EXISTS user_dialectic (
    id                TEXT PRIMARY KEY,           -- 'UC' + 3 hex
    claim             TEXT NOT NULL,
    domain            TEXT,                       -- 'style','workflow','values','context','skills','other'
    support_count     INTEGER NOT NULL DEFAULT 0,
    contradict_count  INTEGER NOT NULL DEFAULT 0,
    confidence        TEXT NOT NULL DEFAULT 'low'
                      CHECK(confidence IN ('low','medium','high','disputed')),
    state             TEXT NOT NULL DEFAULT 'active'
                      CHECK(state IN ('active','retired','superseded')),
    superseded_by     TEXT REFERENCES user_dialectic(id),
    created_by_cid    TEXT,
    created_at        INTEGER NOT NULL,
    valid_from        INTEGER,
    valid_to          INTEGER,
    last_evidence_at  INTEGER,
    project_id        TEXT,
    memory_scope      TEXT NOT NULL DEFAULT 'project'
                      CHECK(memory_scope IN ('project','global','shared','unresolved'))
);

CREATE TABLE IF NOT EXISTS dialectic_evidence (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    claim_id       TEXT NOT NULL REFERENCES user_dialectic(id),
    kind           TEXT NOT NULL CHECK(kind IN ('support','contradict')),
    source         TEXT,                          -- 'thread:T_xxx','verbatim:N','manual','dialog:UUID'
    quote          TEXT,                          -- short evidence snippet
    weight         REAL NOT NULL DEFAULT 1.0
                   CHECK(weight >= 0 AND weight <= 1),
    created_by_cid TEXT,
    created_at     INTEGER NOT NULL,
    project_id     TEXT,
    memory_scope   TEXT NOT NULL DEFAULT 'project'
                   CHECK(memory_scope IN ('project','global','shared','unresolved'))
);

CREATE TABLE IF NOT EXISTS child_memory_grants (
    child_cid TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    token_hash TEXT NOT NULL,
    access TEXT NOT NULL CHECK(access IN ('read_only','propose','write')),
    namespace TEXT NOT NULL,
    origin TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS child_launch_policies (
    task_id TEXT PRIMARY KEY,
    child_cid TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS memory_proposals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    child_cid TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    arguments TEXT NOT NULL,
    project_id TEXT,
    memory_scope TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending','applying','accepted','rejected','failed')),
    created_at INTEGER NOT NULL,
    decided_at INTEGER,
    result TEXT NOT NULL DEFAULT ''
);

-- Immutable write-time authority.  It is separate from evidence weight,
-- confidence and tier so a later trusted writer cannot upgrade old input.
CREATE TABLE IF NOT EXISTS memory_authority (
    artifact_kind TEXT NOT NULL,
    artifact_id TEXT NOT NULL,
    authority_class TEXT NOT NULL CHECK(authority_class IN ('observed','trusted')),
    source_principal TEXT NOT NULL,
    source_channel TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    invalidated_at INTEGER,
    invalidation_reason TEXT,
    PRIMARY KEY (artifact_kind, artifact_id)
);
CREATE TABLE IF NOT EXISTS memory_authority_roots (
    artifact_kind TEXT NOT NULL,
    artifact_id TEXT NOT NULL,
    principal TEXT NOT NULL,
    channel TEXT NOT NULL,
    authority_class TEXT NOT NULL CHECK(authority_class IN ('observed','trusted')),
    created_at INTEGER NOT NULL,
    PRIMARY KEY (artifact_kind, artifact_id, principal, channel, authority_class)
);
CREATE TABLE IF NOT EXISTS memory_derivations (
    parent_kind TEXT NOT NULL,
    parent_id TEXT NOT NULL,
    child_kind TEXT NOT NULL,
    child_id TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (parent_kind, parent_id, child_kind, child_id)
);
CREATE TRIGGER IF NOT EXISTS memory_authority_immutable
BEFORE UPDATE OF artifact_kind, artifact_id, authority_class, source_principal, source_channel
ON memory_authority BEGIN
    SELECT RAISE(ABORT, 'memory authority is immutable');
END;
CREATE TRIGGER IF NOT EXISTS memory_authority_root_immutable
BEFORE UPDATE ON memory_authority_roots BEGIN
    SELECT RAISE(ABORT, 'memory authority root is immutable');
END;

-- Knowledge graph: typed edges between any pair of entities. Lets us run
-- traversal queries ("what concepts refine this thread", "what threads
-- contradict each other"). Nodes addressed by (kind, id) so we don't need
-- a separate node table — entities live in their own tables.
CREATE TABLE IF NOT EXISTS edges (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    from_kind       TEXT NOT NULL,   -- 'thread','note','concept','distill','task','signal'
    from_id         TEXT NOT NULL,
    to_kind         TEXT NOT NULL,
    to_id           TEXT NOT NULL,
    relation        TEXT NOT NULL,   -- 'refines','contradicts','exemplifies','depends_on','mentions','elaborates'
    weight          REAL NOT NULL DEFAULT 1.0,
    created_by_cid  TEXT,
    created_at      INTEGER NOT NULL,
    project_id      TEXT,
    memory_scope    TEXT NOT NULL DEFAULT 'project'
                    CHECK(memory_scope IN ('project','global','shared','unresolved'))
);

-- Skill usage telemetry. One row per skill that the curator can manage.
-- created_by_origin distinguishes agent-created ('background_review') from
-- user-authored ('foreground') — curator only ever auto-archives the former.
-- state moves active → stale → archived based on activity timestamps.
-- pinned=1 opts out of all auto-transitions (orthogonal to state).
CREATE TABLE IF NOT EXISTS skill_usage (
    name              TEXT PRIMARY KEY,
    created_at        INTEGER NOT NULL,
    created_by_cid    TEXT,
    created_by_origin TEXT NOT NULL DEFAULT 'foreground',
    last_used_at      INTEGER,
    last_viewed_at    INTEGER,
    last_patched_at   INTEGER,
    use_count         INTEGER NOT NULL DEFAULT 0,
    view_count        INTEGER NOT NULL DEFAULT 0,
    patch_count       INTEGER NOT NULL DEFAULT 0,
    pinned            INTEGER NOT NULL DEFAULT 0,
    state             TEXT NOT NULL DEFAULT 'active'
                      CHECK(state IN ('active','stale','archived')),
    classification    TEXT NOT NULL DEFAULT 'production'
                      CHECK(classification IN ('production','fixture')),
    -- Source availability is independent of the aging lifecycle. A source
    -- that disappears must not look compatible merely because its last valid
    -- lifecycle state was active or stale.
    availability      TEXT NOT NULL DEFAULT 'available'
                      CHECK(availability IN ('available','unavailable')),
    unavailable_since INTEGER,
    unavailable_prior_state TEXT,
    project_id        TEXT,
    memory_scope      TEXT NOT NULL DEFAULT 'project'
                      CHECK(memory_scope IN ('project','global','shared','unresolved'))
);

-- One row per observed skill use, from every CLI. The UNIQUE key makes a
-- transcript re-read idempotent, so counters move only on a new row. The
-- outcome is filled later: 'corrected' when the user corrected the result
-- soon after the skill ran, 'helped' when the session went on without one.
CREATE TABLE IF NOT EXISTS skill_use_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_name  TEXT NOT NULL,
    source      TEXT NOT NULL,
    session_id  TEXT NOT NULL DEFAULT '',
    signal      TEXT NOT NULL,
    created_at  INTEGER NOT NULL,
    foreground  INTEGER NOT NULL DEFAULT 1,
    outcome     TEXT CHECK(outcome IN ('helped','corrected')),
    outcome_at  INTEGER,
    UNIQUE(skill_name, source, session_id, signal, created_at)
);
CREATE INDEX IF NOT EXISTS idx_skill_use_events_skill
    ON skill_use_events(skill_name, created_at);
CREATE INDEX IF NOT EXISTS idx_skill_use_events_pending
    ON skill_use_events(outcome, created_at);

-- Lesson usage telemetry. One row per lessons.md slug so the curator can
-- distinguish frequently-pulled lessons from never-consulted entries.
-- pinned=1 and tier='validated' opt out of decay/compost recommendations.
CREATE TABLE IF NOT EXISTS lesson_usage (
    slug           TEXT PRIMARY KEY,
    created_at     INTEGER NOT NULL,
    source         TEXT,
    last_used_at   INTEGER,
    last_viewed_at INTEGER,
    use_count      INTEGER NOT NULL DEFAULT 0,
    view_count     INTEGER NOT NULL DEFAULT 0,
    pinned         INTEGER NOT NULL DEFAULT 0,
    tier           TEXT NOT NULL DEFAULT 'hypothesis'
                   CHECK(tier IN ('hypothesis','observed','validated'))
);

-- Curator decisions to retain deliberately adjacent lesson pairs.  The pair
-- is normalized alphabetically by the writer so it has one durable identity
-- regardless of which lesson the curator considered first.
CREATE TABLE IF NOT EXISTS curator_merge_verdicts (
    left_slug   TEXT NOT NULL,
    right_slug  TEXT NOT NULL,
    decision    TEXT NOT NULL CHECK(decision = 'keep_both'),
    reason      TEXT NOT NULL,
    recorded_at INTEGER NOT NULL,
    updated_at  INTEGER NOT NULL,
    PRIMARY KEY (left_slug, right_slug),
    CHECK(left_slug < right_slug)
);

-- Auto-extraction queue: heuristic candidates for note/concept/distill that
-- a session can review in batch and accept/reject — saves manual scanning.
CREATE TABLE IF NOT EXISTS extract_candidates (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    kind         TEXT NOT NULL,     -- 'note','concept','distill','verbatim'
    source_uuid  TEXT,              -- dialog_messages.uuid if from ingest
    source_cid   TEXT,              -- conversation cid
    content      TEXT NOT NULL,
    rationale    TEXT,              -- which heuristic fired
    status       TEXT NOT NULL DEFAULT 'pending'
                 CHECK(status IN ('pending','accepted','rejected')),
    created_at   INTEGER NOT NULL,
    decided_at   INTEGER,
    project_id   TEXT,
    memory_scope TEXT NOT NULL DEFAULT 'project'
                 CHECK(memory_scope IN ('project','global','shared','unresolved'))
);

-- Dialectic capture buffer. dialectic_miner mechanically stores every user
-- reply + its preceding-assistant context here (status='pending'); the
-- dialectic_validator child consumes pending rows, turns them into claims via
-- the dialectic_* tools, then resolves each to 'processed'.
CREATE TABLE IF NOT EXISTS dialectic_observations (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    dialog_uuid  TEXT UNIQUE,          -- dialog_messages.uuid; dedup key
    user_quote   TEXT NOT NULL,
    context      TEXT,                 -- preceding assistant turn (truncated)
    source_cid   TEXT,
    status       TEXT NOT NULL DEFAULT 'pending'
                 CHECK(status IN ('pending','processed')),
    created_at   INTEGER NOT NULL,
    processed_at INTEGER,
    claimed_at   INTEGER,
    claimed_by_task TEXT,
    requeue_count INTEGER NOT NULL DEFAULT 0, -- claim released by a child that
                                              -- exited without resolving
    project_id    TEXT,
    memory_scope  TEXT NOT NULL DEFAULT 'project'
                  CHECK(memory_scope IN ('project','global','shared','unresolved'))
);

-- Reciprocal-rank-fusion-friendly FTS over dialog content. External-content
-- FTS5 (schema v2): the index reads text straight from dialog_messages by
-- rowid — no stored duplicate (v1's content-storing mirror duplicated
-- ~465MB). Result→message mapping is dialog_fts.rowid ==
-- dialog_messages.rowid (implicit rowid; PK is TEXT uuid). That rowid is
-- not guaranteed stable across VACUUM (SQLite may renumber implicit
-- rowids) — any VACUUM must be followed by an FTS rebuild
-- (db_compact() does both; see also _rebuild_dialog_fts_if_needed).
CREATE VIRTUAL TABLE IF NOT EXISTS dialog_fts USING fts5(
    content,
    content='dialog_messages',
    content_rowid='rowid'
);

-- External-content FTS5 does not auto-sync; these triggers own the index.
-- No code path writes dialog_fts rows manually anymore (ingest/retention
-- included) — only FTS5 special commands ('rebuild', 'delete-all') and
-- these triggers may touch it.
CREATE TRIGGER IF NOT EXISTS dialog_fts_ai AFTER INSERT ON dialog_messages BEGIN
    INSERT INTO dialog_fts(rowid, content) VALUES (new.rowid, new.content);
END;
CREATE TRIGGER IF NOT EXISTS dialog_fts_ad AFTER DELETE ON dialog_messages BEGIN
    INSERT INTO dialog_fts(dialog_fts, rowid, content)
    VALUES('delete', old.rowid, old.content);
END;
CREATE TRIGGER IF NOT EXISTS dialog_fts_au AFTER UPDATE OF content ON dialog_messages BEGIN
    INSERT INTO dialog_fts(dialog_fts, rowid, content)
    VALUES('delete', old.rowid, old.content);
    INSERT INTO dialog_fts(rowid, content) VALUES (new.rowid, new.content);
END;

-- Spawned background sessions. Tracks `claude -p` subprocesses started by an
-- active conversation. spawned_cid is filled lazily once the child's jsonl
-- appears in CLAUDE_PROJECTS_DIR.
-- Local usage only. No prompts, responses, paths, account or session identifiers.
CREATE TABLE IF NOT EXISTS caliper_usage (
    recorded_at INTEGER NOT NULL,
    cli TEXT NOT NULL CHECK(cli IN ('codex', 'claude')),
    tokens_total INTEGER CHECK(tokens_total >= 0),
    cost_usd REAL CHECK(cost_usd >= 0),
    succeeded INTEGER NOT NULL CHECK(succeeded IN (0,1))
);
CREATE INDEX IF NOT EXISTS idx_caliper_usage_time ON caliper_usage(recorded_at);

CREATE TABLE IF NOT EXISTS tasks (
    id            TEXT PRIMARY KEY,
    pid           INTEGER NOT NULL,
    parent_cid    TEXT,
    spawned_cid   TEXT,
    cwd           TEXT NOT NULL,
    prompt        TEXT NOT NULL,
    started_at    INTEGER NOT NULL,
    ended_at      INTEGER,
    return_code   INTEGER,
    tokens_in     INTEGER,
    tokens_out    INTEGER,
    tokens_total  INTEGER,
    cost_usd      REAL,
    duration_s    INTEGER,
    role          TEXT,
    write_origin  TEXT,
    permission_mode TEXT,
    extra_allowed_tools TEXT,
    capture_output INTEGER,
    visible       INTEGER,
    slim          INTEGER,
    model         TEXT,
    effort        TEXT,
    append_system TEXT,
    chosen_cli    TEXT,
    retry_of      TEXT,
    retry_root    TEXT,
    retry_attempt INTEGER NOT NULL DEFAULT 0,
    timeout_respawned_as TEXT,
    project_id    TEXT,
    memory_scope  TEXT NOT NULL DEFAULT 'project'
                  CHECK(memory_scope IN ('project','global','shared','unresolved')),
    traceparent TEXT,
    trace_tracestate TEXT,
    trace_baggage TEXT,
    trace_workflow_span_id TEXT,
    trace_parent_span_id TEXT,
    trace_started_ns INTEGER,
    trace_queue_wait_ms INTEGER,
    trace_exported_at INTEGER
);

CREATE TRIGGER IF NOT EXISTS task_launch_authority_cleanup
AFTER DELETE ON tasks BEGIN
    DELETE FROM child_launch_policies WHERE task_id=OLD.id;
    DELETE FROM child_memory_grants WHERE task_id=OLD.id;
END;

-- Independent of tasks: history pruning must not erase cleanup ownership.
CREATE TABLE IF NOT EXISTS task_worktrees (
    task_id TEXT PRIMARY KEY,
    repo TEXT NOT NULL,
    repo_dev INTEGER NOT NULL,
    repo_ino INTEGER NOT NULL,
    path TEXT NOT NULL UNIQUE,
    branch TEXT NOT NULL,
    path_dev INTEGER,
    path_ino INTEGER,
    git_dir TEXT,
    eligible INTEGER NOT NULL DEFAULT 0
);

-- Curator passes are durable work manifests. The event log remains useful
-- human telemetry, but it cannot distinguish dispatch from a child that
-- later failed or timed out. A fingerprint is endorsed only after every
-- expected batch has a completed, provenanced report.
CREATE TABLE IF NOT EXISTS curator_passes (
    pass_id               TEXT PRIMARY KEY,
    inventory_fingerprint TEXT NOT NULL,
    expected_batches      INTEGER NOT NULL CHECK(expected_batches > 0),
    mode                  TEXT NOT NULL CHECK(mode IN ('advisory','destructive')),
    audit_manifest_path   TEXT NOT NULL,
    audit_manifest_sha256 TEXT NOT NULL DEFAULT '',
    snapshot_path         TEXT,
    created_at            INTEGER NOT NULL,
    updated_at            INTEGER NOT NULL,
    completed_at          INTEGER,
    endorsed_at           INTEGER,
    -- A pass that outlived its window or exhausted a batch's attempts is
    -- abandoned rather than resumed forever; the next due tick starts fresh.
    abandoned_at          INTEGER,
    abandon_reason        TEXT,
    -- A child exited on a provider usage limit: launch nothing before this.
    usage_limit_until     INTEGER
);

CREATE TABLE IF NOT EXISTS curator_batches (
    pass_id               TEXT NOT NULL REFERENCES curator_passes(pass_id),
    batch_index           INTEGER NOT NULL CHECK(batch_index > 0),
    report_name           TEXT NOT NULL,
    -- The rendered batch is frozen with the pass, so retries and later ticks
    -- review exactly the entries the pass was created for even after the
    -- live inventory (and therefore every batch boundary) has moved on.
    batch_text            TEXT NOT NULL DEFAULT '',
    -- Each evaluator reads only its deterministic subset of the canonical
    -- audit. Both the path and digest are frozen before dispatch.
    audit_slice_path      TEXT NOT NULL DEFAULT '',
    audit_slice_sha256    TEXT NOT NULL DEFAULT '',
    audit_slice_skill_names TEXT NOT NULL DEFAULT '[]',
    -- Phase one (#289): a read-only web research child writes a
    -- destination-scoped handoff before the web-free evaluator may run.
    research_state        TEXT NOT NULL DEFAULT 'pending'
                          CHECK(research_state IN
                                ('pending','running','failed','complete')),
    research_task_id      TEXT,
    research_attempts     INTEGER NOT NULL DEFAULT 0,
    research_failure      TEXT,
    state                 TEXT NOT NULL DEFAULT 'pending'
                          CHECK(state IN ('pending','running','failed','complete')),
    task_id               TEXT,
    dispatch_count        INTEGER NOT NULL DEFAULT 0,
    dispatched_at         INTEGER,
    completed_at          INTEGER,
    failed_at             INTEGER,
    failure_reason        TEXT,
    provenance_sha256     TEXT,
    report_written_at     INTEGER,
    apply_state           TEXT NOT NULL DEFAULT 'unapplied'
                          CHECK(apply_state IN ('unapplied','applied')),
    applied_at            INTEGER,
    PRIMARY KEY (pass_id, batch_index),
    UNIQUE (pass_id, report_name)
);

-- Kept independently of pass retention so deleted newer passes cannot make
-- older report files eligible again. These rows contain no frozen memory.
CREATE TABLE IF NOT EXISTS curator_report_retirements (
    pass_id TEXT NOT NULL,
    report_name TEXT NOT NULL,
    superseded_by TEXT NOT NULL,
    retired_at INTEGER NOT NULL,
    PRIMARY KEY (pass_id, report_name)
);

-- Durable audit trail for the one-way legacy namespace migration. A row per
-- table makes it explicit which legacy records remain quarantined.
CREATE TABLE IF NOT EXISTS project_scope_migration_report (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    migrated_at     INTEGER NOT NULL,
    table_name      TEXT NOT NULL,
    project_rows    INTEGER NOT NULL DEFAULT 0,
    global_rows     INTEGER NOT NULL DEFAULT 0,
    shared_rows     INTEGER NOT NULL DEFAULT 0,
    unresolved_rows INTEGER NOT NULL DEFAULT 0
);

-- Public MCP Tasks-extension handles for eligible spawned work. The opaque
-- task_id is deliberately separate from tasks.id: internal task IDs remain
-- short display identifiers and must never become cross-client handles.
CREATE TABLE IF NOT EXISTS mcp_task_handles (
    task_id                TEXT PRIMARY KEY,
    internal_task_id       TEXT NOT NULL UNIQUE,
    owner_key              TEXT NOT NULL,
    status                 TEXT NOT NULL CHECK(status IN
                           ('working','completed','cancelled','failed')),
    status_message         TEXT,
    created_at             INTEGER NOT NULL,
    last_updated_at        INTEGER NOT NULL,
    cancel_requested_at    INTEGER,
    cancel_accepted_at     INTEGER,
    result_json            TEXT
);

-- Cross-process resource-control requests. The memory guard uses this as a
-- small mailbox so one MCP server can ask peer servers to unload models/caches
-- without sharing process memory.
CREATE TABLE IF NOT EXISTS resource_controls (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    action        TEXT NOT NULL CHECK(action IN ('trim')),
    target_pid    INTEGER NOT NULL,
    reason        TEXT,
    created_at    INTEGER NOT NULL,
    expires_at    INTEGER NOT NULL,
    handled_at    INTEGER,
    result        TEXT
);

-- Cross-process daemon cadence: persisted last-run per interval loop, so a
-- freshly started server doesn't consider every daemon overdue and refire it.
-- Claimed atomically by daemon_state.claim_pass(); single-flight locks handle
-- concurrency, this table handles frequency.
CREATE TABLE IF NOT EXISTS daemon_state (
    name        TEXT PRIMARY KEY,
    last_run_at INTEGER NOT NULL
);

-- Current in-process daemon-thread observations, written by the daemon host.
-- One row per daemon avoids turning the events log into a 30-second heartbeat
-- stream while allowing thin MCP servers to report host-owned thread state.
CREATE TABLE IF NOT EXISTS daemon_health (
    name              TEXT PRIMARY KEY,
    thread_alive      INTEGER NOT NULL,
    thread_started_at INTEGER,
    observed_at       INTEGER NOT NULL
);

-- Shared GitHub API rate-limit/cooldown ledger. Roadmap automation uses this
-- across foreground status processes, reviewer/applier daemons, and spawned
-- gh-wrapper children so one account-level throttle stops all workers.
CREATE TABLE IF NOT EXISTS github_rate_budget (
    account          TEXT PRIMARY KEY,
    remaining        INTEGER,
    reset_at         INTEGER,
    cooldown_until   INTEGER NOT NULL DEFAULT 0,
    backoff_attempts INTEGER NOT NULL DEFAULT 0,
    last_status      INTEGER,
    last_reason      TEXT,
    updated_at       INTEGER NOT NULL
);

-- Evolve reviewer issue ledger. The reviewer-created issue path records every
-- filed issue's stable fingerprint so later passes can skip it even when the
-- GitHub issue has since been closed or rejected.
CREATE TABLE IF NOT EXISTS evolve_issues (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    issue_number  INTEGER,
    issue_url     TEXT,
    title         TEXT NOT NULL,
    fingerprint   TEXT NOT NULL,
    content_hash  TEXT NOT NULL,
    state         TEXT,
    source        TEXT NOT NULL DEFAULT 'reviewer',
    created_at    INTEGER NOT NULL
);

-- Parent-authorized handoffs from an unprivileged Evolve web-research child.
-- The child never chooses a path: it can only submit content for the exact
-- pass row created before it was spawned.  The audit phase accepts only a
-- completed row whose final on-disk SHA-256 still matches this record.
CREATE TABLE IF NOT EXISTS evolve_research_handoffs (
    pass_id        TEXT PRIMARY KEY,
    target_path    TEXT NOT NULL UNIQUE,
    owner_cid      TEXT NOT NULL,
    authorized_at  INTEGER NOT NULL,
    expires_at     INTEGER NOT NULL,
    status         TEXT NOT NULL CHECK(status IN (
        'pending', 'writing', 'accepted', 'failed', 'tampered', 'expired'
    )),
    content_sha256 TEXT,
    content_chars  INTEGER,
    completed_at   INTEGER,
    failure        TEXT
);

CREATE INDEX IF NOT EXISTS idx_notes_thread   ON notes(thread_id);
CREATE INDEX IF NOT EXISTS idx_notes_created  ON notes(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_threads_state  ON threads(state);
CREATE INDEX IF NOT EXISTS idx_threads_touch  ON threads(last_touched_at DESC);
CREATE INDEX IF NOT EXISTS idx_events_created ON events(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_events_session ON events(session_id);
CREATE INDEX IF NOT EXISTS idx_events_target_created_kind ON events(target, created_at, kind);
CREATE INDEX IF NOT EXISTS idx_presence_hb    ON presence(heartbeat_at DESC);
CREATE INDEX IF NOT EXISTS idx_dialog_session ON dialog_messages(session_id);
CREATE INDEX IF NOT EXISTS idx_dialog_created ON dialog_messages(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_dialog_role    ON dialog_messages(role);
CREATE INDEX IF NOT EXISTS idx_signals_to     ON signals(to_cid);
CREATE INDEX IF NOT EXISTS idx_signals_from   ON signals(from_cid);
CREATE INDEX IF NOT EXISTS idx_signals_created ON signals(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_signals_unread ON signals(read_at) WHERE read_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_tasks_started  ON tasks(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_tasks_parent   ON tasks(parent_cid);
CREATE INDEX IF NOT EXISTS idx_tasks_spawned  ON tasks(spawned_cid);
CREATE INDEX IF NOT EXISTS idx_tasks_running  ON tasks(ended_at) WHERE ended_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_mcp_task_handles_owner ON mcp_task_handles(owner_key);
CREATE INDEX IF NOT EXISTS idx_resource_controls_pending
    ON resource_controls(target_pid, action, handled_at, expires_at);
CREATE INDEX IF NOT EXISTS idx_github_rate_budget_cooldown
    ON github_rate_budget(cooldown_until);
CREATE UNIQUE INDEX IF NOT EXISTS idx_evolve_issues_fingerprint
    ON evolve_issues(fingerprint);
CREATE INDEX IF NOT EXISTS idx_evolve_issues_hash
    ON evolve_issues(content_hash);
CREATE INDEX IF NOT EXISTS idx_evolve_research_handoffs_ready
    ON evolve_research_handoffs(status, completed_at DESC);
CREATE INDEX IF NOT EXISTS idx_evolve_issues_number
    ON evolve_issues(issue_number);
CREATE INDEX IF NOT EXISTS idx_probes_category    ON probes(category);
CREATE INDEX IF NOT EXISTS idx_probes_enabled     ON probes(enabled) WHERE enabled=1;
CREATE INDEX IF NOT EXISTS idx_probe_results_cat  ON probe_results(category, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_probe_results_at   ON probe_results(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_concepts_confidence ON concepts(confidence);
CREATE INDEX IF NOT EXISTS idx_concepts_thread     ON concepts(source_thread);
CREATE INDEX IF NOT EXISTS idx_distill_kind        ON distill(kind);
CREATE INDEX IF NOT EXISTS idx_distill_vote        ON distill(vote_sum DESC);
CREATE INDEX IF NOT EXISTS idx_distill_pending     ON distill(exported_at) WHERE exported_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_core_priority       ON core_memory(priority DESC);
CREATE INDEX IF NOT EXISTS idx_dialectic_confidence ON user_dialectic(confidence);
CREATE INDEX IF NOT EXISTS idx_dialectic_state      ON user_dialectic(state);
CREATE INDEX IF NOT EXISTS idx_dialectic_domain     ON user_dialectic(domain);
CREATE INDEX IF NOT EXISTS idx_evidence_claim       ON dialectic_evidence(claim_id);
CREATE INDEX IF NOT EXISTS idx_evidence_created     ON dialectic_evidence(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_edges_from          ON edges(from_kind, from_id);
CREATE INDEX IF NOT EXISTS idx_edges_to            ON edges(to_kind, to_id);
CREATE INDEX IF NOT EXISTS idx_edges_relation      ON edges(relation);
CREATE INDEX IF NOT EXISTS idx_extract_status      ON extract_candidates(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_dialectic_obs_status ON dialectic_observations(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_memory_derivations_parent ON memory_derivations(parent_kind, parent_id);
CREATE INDEX IF NOT EXISTS idx_memory_authority_visible ON memory_authority(artifact_kind, invalidated_at);
CREATE INDEX IF NOT EXISTS idx_skill_usage_state   ON skill_usage(state);
CREATE INDEX IF NOT EXISTS idx_skill_usage_origin  ON skill_usage(created_by_origin);
CREATE INDEX IF NOT EXISTS idx_lesson_usage_tier   ON lesson_usage(tier);
CREATE INDEX IF NOT EXISTS idx_lesson_usage_access ON lesson_usage(last_used_at, last_viewed_at);
CREATE INDEX IF NOT EXISTS idx_curator_merge_verdicts_updated
    ON curator_merge_verdicts(updated_at DESC);

-- A vector-space switch is a data migration, not a configuration flip.  The
-- singleton keeps the one generation readers may query while a second one is
-- built in the side table below.  It deliberately has no foreign keys: note
-- ids can become TEXT during the optional sync migration and dialog ids are
-- already TEXT.
CREATE TABLE IF NOT EXISTS embedding_generation_state (
    id                 INTEGER PRIMARY KEY CHECK(id = 1),
    active_generation  TEXT,
    staging_generation TEXT,
    previous_generation TEXT,
    state              TEXT NOT NULL DEFAULT 'ready'
                       CHECK(state IN ('ready','staging','validated')),
    started_at         INTEGER,
    validated_at       INTEGER,
    activated_at       INTEGER
);

-- Staged vectors are keyed by generation and source identity, never by a
-- mutable base-table embedding slot. source_hash lets a resumed migration
-- detect a source edit without retaining another copy of private text.
CREATE TABLE IF NOT EXISTS embedding_generation_vectors (
    generation   TEXT NOT NULL,
    memory_kind  TEXT NOT NULL CHECK(memory_kind IN ('note','dialog')),
    memory_id    TEXT NOT NULL,
    source_hash  TEXT NOT NULL,
    embedding    BLOB NOT NULL,
    created_at   INTEGER NOT NULL,
    PRIMARY KEY(generation, memory_kind, memory_id)
);
CREATE INDEX IF NOT EXISTS idx_embedding_generation_vectors_lookup
    ON embedding_generation_vectors(generation, memory_kind, memory_id);

-- Provenance is a pointer-only audit record. It records the writer identity
-- and source event/thread references without duplicating transcript text.
CREATE TABLE IF NOT EXISTS memory_provenance (
    memory_kind         TEXT NOT NULL,
    memory_id           TEXT NOT NULL,
    writer_provider     TEXT NOT NULL,
    writer_model        TEXT NOT NULL,
    writer_revision     TEXT NOT NULL,
    source_event_kind   TEXT,
    source_event_id     TEXT,
    source_thread_id    TEXT,
    recorded_at         INTEGER NOT NULL,
    PRIMARY KEY(memory_kind, memory_id)
);

-- Durable operator audit of the fixed-corpus upgrade gate. Details are
-- metrics only; fixtures remain bundled and anonymized rather than copied
-- into the user's memory store.
CREATE TABLE IF NOT EXISTS memory_upgrade_replays (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    direction           TEXT NOT NULL,
    writer_generation   TEXT NOT NULL,
    embedding_generation TEXT NOT NULL,
    passed              INTEGER NOT NULL CHECK(passed IN (0,1)),
    report_json         TEXT NOT NULL,
    created_at          INTEGER NOT NULL
);

-- ── Cross-machine sync bookkeeping (see threadkeeper/sync/) ──────────────
-- Node identity + Hybrid Logical Clock singleton.
CREATE TABLE IF NOT EXISTS sync_state (
    id           INTEGER PRIMARY KEY CHECK (id = 1),
    node_id      TEXT NOT NULL,
    hlc_phys_ms  INTEGER NOT NULL DEFAULT 0,
    hlc_counter  INTEGER NOT NULL DEFAULT 0,
    -- Gate for the opt-in re-id migration. 0 = not migrated; the sync feature
    -- (capture triggers, TEXT-PK vec keying) stays dormant until sync/migrate.py
    -- sets this to SYNC_SCHEMA_VERSION. Deliberately NOT PRAGMA user_version,
    -- which main owns as its schema-migration counter (CURRENT_SCHEMA_VERSION).
    sync_schema_version INTEGER NOT NULL DEFAULT 0
);
-- Change-capture index: one row per mutation of a replicated row (op='put'|'del').
CREATE TABLE IF NOT EXISTS sync_oplog (
    seq          INTEGER PRIMARY KEY AUTOINCREMENT,
    tbl          TEXT NOT NULL,
    gid          TEXT NOT NULL,
    op           TEXT NOT NULL,
    hlc          TEXT NOT NULL,
    origin_node  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sync_oplog_hlc ON sync_oplog(hlc);
-- Per-row tombstone lookups of the merge path ("was this id deleted later?",
-- "is this delete already recorded?"). Without it each received row scans the
-- whole log, which grows with every write.
CREATE INDEX IF NOT EXISTS idx_sync_oplog_gid ON sync_oplog(tbl, gid, op, hlc);
-- Version vector: highest HLC this node has durably applied per origin node.
CREATE TABLE IF NOT EXISTS sync_peer_vv (
    origin_node  TEXT PRIMARY KEY,
    max_hlc      TEXT NOT NULL
);

-- Replicated mirror of lessons.md, one exact LESSON:BEGIN/END section per row,
-- and this node's record of what the file last held. Empty while sync is not
-- enabled. Written only by threadkeeper/sync/lesson_file.py.
CREATE TABLE IF NOT EXISTS lessons (
    slug         TEXT PRIMARY KEY,
    section      TEXT NOT NULL,
    added_at     INTEGER NOT NULL DEFAULT 0,  -- file order, same on all nodes
    hlc          TEXT,
    origin_node  TEXT,
    deleted      INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS lesson_file_state (
    slug  TEXT PRIMARY KEY,
    hlc   TEXT NOT NULL,   -- row version the file holds; '' = an older text
    sha   TEXT NOT NULL    -- SHA-256 of the section in the file
);
CREATE TABLE IF NOT EXISTS lesson_file_meta (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    path        TEXT NOT NULL,
    node_id     TEXT NOT NULL,
    file_token  TEXT NOT NULL,   -- mtime:size:inode at the last agreement
    high_water  TEXT NOT NULL    -- newest HLC this node gave a lesson
);

-- External-content FTS keyed on the integer notes.rowid (not notes.id): the
-- re-id migration turns notes.id into a TEXT ULID, but an FTS5 content_rowid
-- must stay integer. Pre-migration notes.id == rowid, so this is equivalent
-- there; keeping the baseline on rowid means a self-heal/recreate on a migrated
-- DB reproduces the correct layout. All notes_fts consumers join on n.rowid.
CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(
    content, content='notes', content_rowid='rowid'
);
CREATE TRIGGER IF NOT EXISTS notes_fts_ai AFTER INSERT ON notes BEGIN
    INSERT INTO notes_fts(rowid, content) VALUES (new.rowid, new.content);
END;
CREATE TRIGGER IF NOT EXISTS notes_fts_ad AFTER DELETE ON notes BEGIN
    INSERT INTO notes_fts(notes_fts, rowid, content) VALUES('delete', old.rowid, old.content);
END;
-- OF content: fire only on a real content edit, not the frequent hlc/origin
-- capture-stamp UPDATEs (which never touch content). Mirrors dialog_fts_au.
CREATE TRIGGER IF NOT EXISTS notes_fts_au AFTER UPDATE OF content ON notes BEGIN
    INSERT INTO notes_fts(notes_fts, rowid, content) VALUES('delete', old.rowid, old.content);
    INSERT INTO notes_fts(rowid, content) VALUES (new.rowid, new.content);
END;
"""

# Optional additive tables that are safe for older builds to ignore.
#
# These are materialized during bootstrap even when user_version is already
# current.  That lets a feature branch add isolated telemetry without claiming
# an incompatible global schema version and breaking still-running clients.
# Keep this block strictly backward-compatible: CREATE ... IF NOT EXISTS only.
ADDITIVE_RUNTIME_SCHEMA = """
-- Latest evolve audit attempt, independent of event and task retention.
CREATE TABLE IF NOT EXISTS evolve_audit_checkpoint (
    id            INTEGER PRIMARY KEY CHECK(id=1),
    task_id       TEXT NOT NULL,
    fingerprint   TEXT NOT NULL,
    evidence_id   INTEGER NOT NULL,
    used_research INTEGER NOT NULL CHECK(used_research IN (0,1)),
    complete      INTEGER NOT NULL CHECK(complete IN (0,1))
);
-- Node-local journal of dialog rows ingested on this node, the learning-loop
-- positions over it, and the exact composition of a dispatched validator
-- batch. Never replicated, never pruned. See threadkeeper/local_ingest.py.
CREATE TABLE IF NOT EXISTS dialog_local_ingest (
    seq   INTEGER PRIMARY KEY AUTOINCREMENT,
    uuid  TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS learning_positions (
    role  TEXT PRIMARY KEY,
    seq   INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS dialectic_batch_items (
    task_id      TEXT NOT NULL,
    dialog_uuid  TEXT NOT NULL,
    PRIMARY KEY (task_id, dialog_uuid)
);
-- Node-local progress of bounded vector maintenance (recovery-scan position,
-- vec0 mirror position). Never replicated. See threadkeeper/vector_maintenance.py.
CREATE TABLE IF NOT EXISTS vector_maintenance_state (
    name        TEXT PRIMARY KEY,
    value       TEXT,
    updated_at  INTEGER NOT NULL
);
-- Factual freshness is metadata; no lesson content is rewritten by an audit.
CREATE TABLE IF NOT EXISTS lesson_verification_sources (
    source_url TEXT PRIMARY KEY,
    revision TEXT NOT NULL,
    generation INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS lesson_claim_verifications (
    slug TEXT NOT NULL,
    lesson_revision TEXT NOT NULL,
    claim_fingerprint TEXT NOT NULL,
    claim TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('verified','contradicted','unsubstantiated')),
    source_url TEXT NOT NULL,
    source_revision TEXT NOT NULL,
    source_generation INTEGER NOT NULL,
    checked_at INTEGER NOT NULL,
    PRIMARY KEY (slug, claim_fingerprint)
);
-- Lesson body vectors for the write-time duplicate gate and lesson_list(query).
-- Keyed by body hash and embedding fingerprint, so a body is encoded once per
-- install and a model change simply misses the cache.
CREATE TABLE IF NOT EXISTS lesson_vectors (
    text_sha256 TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    vector      BLOB NOT NULL,
    created_at  INTEGER NOT NULL,
    PRIMARY KEY (text_sha256, fingerprint)
);

-- Offline-only operational recovery evaluation. The table has no raw tool
-- arguments, output, transcript text, paths, or secret-bearing payload slot:
-- every value is a bounded identifier validated by action_outcomes.py.
CREATE TABLE IF NOT EXISTS action_outcome_events (
    id                TEXT PRIMARY KEY,
    objective_ref     TEXT NOT NULL,
    action_name       TEXT NOT NULL,
    outcome           TEXT NOT NULL CHECK(outcome IN ('success','failure','cancelled','skipped')),
    error_fingerprint TEXT,
    recovered_from    TEXT REFERENCES action_outcome_events(id),
    sequence          INTEGER NOT NULL CHECK(sequence > 0),
    source_kind       TEXT NOT NULL,
    source_id         TEXT NOT NULL,
    authority_class   TEXT NOT NULL CHECK(authority_class IN ('observed','trusted')),
    provenance_version INTEGER NOT NULL DEFAULT 1 CHECK(provenance_version = 1),
    created_at        INTEGER NOT NULL,
    expires_at        INTEGER NOT NULL,
    UNIQUE(objective_ref, sequence),
    CHECK((outcome = 'failure' AND error_fingerprint IS NOT NULL)
       OR (outcome != 'failure' AND error_fingerprint IS NULL)),
    CHECK((recovered_from IS NULL) OR outcome = 'success')
);
CREATE INDEX IF NOT EXISTS idx_action_outcome_source
    ON action_outcome_events(source_kind, source_id);
CREATE INDEX IF NOT EXISTS idx_action_outcome_expiry
    ON action_outcome_events(expires_at);
CREATE TABLE IF NOT EXISTS action_outcome_candidates (
    candidate_id INTEGER PRIMARY KEY REFERENCES extract_candidates(id),
    event_id     TEXT NOT NULL UNIQUE REFERENCES action_outcome_events(id),
    created_at   INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS daemon_health (
    name              TEXT PRIMARY KEY,
    thread_alive      INTEGER NOT NULL,
    thread_started_at INTEGER,
    observed_at       INTEGER NOT NULL
);

-- The 2026 MCP protocol is stateless. Keep the first terminal response for a
-- caller's JSON-RPC request id so a reconnect/re-entry cannot re-run a write.
-- A claimed row deliberately has no expiry: after a process dies in the small
-- interval after a business write, rejecting the ambiguous replay is safer
-- than risking a duplicate mutation.
CREATE TABLE IF NOT EXISTS mcp_replay_ledger (
    caller_id       TEXT NOT NULL,
    request_id      TEXT NOT NULL,
    tool_name       TEXT NOT NULL,
    arguments_hash  TEXT NOT NULL,
    response_json   TEXT,
    created_at      INTEGER NOT NULL,
    completed_at    INTEGER,
    PRIMARY KEY (caller_id, request_id)
);
CREATE TABLE IF NOT EXISTS curator_merge_verdicts (
    left_slug   TEXT NOT NULL,
    right_slug  TEXT NOT NULL,
    decision    TEXT NOT NULL CHECK(decision = 'keep_both'),
    reason      TEXT NOT NULL,
    recorded_at INTEGER NOT NULL,
    updated_at  INTEGER NOT NULL,
    PRIMARY KEY (left_slug, right_slug),
    CHECK(left_slug < right_slug)
);
CREATE INDEX IF NOT EXISTS idx_curator_merge_verdicts_updated
    ON curator_merge_verdicts(updated_at DESC);

-- Retention state is intentionally separate from the active Curator and
-- Evolve manifests.  Those manifests remain the source of truth while work
-- is live; these small rows only record that a terminal artifact has been
-- compacted and can be removed on a later pass.
CREATE TABLE IF NOT EXISTS workflow_retention_passes (
    pass_id      TEXT PRIMARY KEY,
    compacted_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS workflow_artifact_deletions (
    path        TEXT PRIMARY KEY,
    root_path   TEXT NOT NULL,
    state       TEXT NOT NULL CHECK(state IN ('pending','failed','deleted')),
    bytes       INTEGER NOT NULL DEFAULT 0,
    error       TEXT,
    created_at  INTEGER NOT NULL,
    updated_at  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS workflow_retention_state (
    name         TEXT PRIMARY KEY,
    last_at      INTEGER NOT NULL,
    last_outcome TEXT NOT NULL
);

-- Model router: one row per routing decision. The latest row per role is the
-- current route; older rows are the history the next pass reads. Local only:
-- catalogs differ per machine, so these tables are not synced.
CREATE TABLE IF NOT EXISTS model_routes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    role        TEXT NOT NULL,
    cli         TEXT NOT NULL,
    model       TEXT NOT NULL,
    effort      TEXT NOT NULL DEFAULT '',
    reason      TEXT NOT NULL,
    pass_id     TEXT NOT NULL,
    decided_at  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_model_routes_role
    ON model_routes(role, decided_at DESC);
CREATE TABLE IF NOT EXISTS model_router_passes (
    pass_id     TEXT PRIMARY KEY,
    roles_json  TEXT NOT NULL,
    attempt     TEXT NOT NULL CHECK(attempt IN ('primary','fallback')),
    task_id     TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'running'
                CHECK(status IN ('running','complete','failed')),
    started_at  INTEGER NOT NULL,
    ended_at    INTEGER
);

-- Source identity ledger for the portable semantic bundle importer.  The
-- imported artifact stays in its native table while this local-only mapping
-- retains its source namespace/id and makes replay detection deterministic.
CREATE TABLE IF NOT EXISTS semantic_bundle_import_records (
    source_namespace TEXT NOT NULL,
    record_type      TEXT NOT NULL,
    source_id        TEXT NOT NULL,
    content_sha256   TEXT NOT NULL,
    local_kind       TEXT NOT NULL,
    local_id         TEXT NOT NULL,
    imported_at      INTEGER NOT NULL,
    PRIMARY KEY (source_namespace, record_type, source_id)
);
"""

# These columns are independently additive: current databases deliberately do
# not bump PRAGMA user_version for safe telemetry-only extensions.
ADDITIVE_RUNTIME_COLUMN_MIGRATIONS = (
    "ALTER TABLE skill_usage ADD COLUMN classification "
    "TEXT NOT NULL DEFAULT 'production' CHECK(classification IN ('production','fixture'))",
    "ALTER TABLE tasks ADD COLUMN traceparent TEXT",
    "ALTER TABLE tasks ADD COLUMN trace_tracestate TEXT",
    "ALTER TABLE tasks ADD COLUMN trace_baggage TEXT",
    "ALTER TABLE tasks ADD COLUMN trace_workflow_span_id TEXT",
    "ALTER TABLE tasks ADD COLUMN trace_parent_span_id TEXT",
    "ALTER TABLE tasks ADD COLUMN trace_started_ns INTEGER",
    # Source availability is separate from the active/stale/archive lifecycle,
    # so an old registry row can be made visibly unavailable without a table
    # rebuild or an irreversible lifecycle transition.
    "ALTER TABLE skill_usage ADD COLUMN availability "
    "TEXT NOT NULL DEFAULT 'available' CHECK(availability IN ('available','unavailable'))",
    "ALTER TABLE skill_usage ADD COLUMN unavailable_since INTEGER",
    "ALTER TABLE skill_usage ADD COLUMN unavailable_prior_state TEXT",
    "ALTER TABLE tasks ADD COLUMN trace_queue_wait_ms INTEGER",
    "ALTER TABLE tasks ADD COLUMN trace_exported_at INTEGER",
    # Replicated column: it must exist on every node before the first exchange,
    # whether or not the validator ever runs there. A peer that lacks it
    # rejects the whole sync batch carrying an observation.
    "ALTER TABLE dialectic_observations ADD COLUMN requeue_count "
    "INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE curator_batches ADD COLUMN workflow_batch_sha256 TEXT",
    "ALTER TABLE curator_batches ADD COLUMN workflow_batch_summary TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE curator_batches ADD COLUMN workflow_compacted_at INTEGER",
    # Phase three: an independent verifier tries to refute the evaluator's
    # destructive proposals and applies the survivors. 'none' means the
    # evaluator proposed nothing (or has not finished).
    "ALTER TABLE curator_batches ADD COLUMN verify_state TEXT NOT NULL DEFAULT 'none'",
    "ALTER TABLE curator_batches ADD COLUMN verify_task_id TEXT",
    "ALTER TABLE curator_batches ADD COLUMN verify_attempts INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE curator_batches ADD COLUMN verify_failure TEXT",
    # The mode the batch's evaluator actually ran in: a research failure
    # downgrades one batch of a destructive pass to advisory, and its
    # proposals must then never reach the verifier.
    "ALTER TABLE curator_batches ADD COLUMN eval_mode TEXT",
    "ALTER TABLE curator_passes ADD COLUMN audit_manifest_sha256 TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE curator_passes ADD COLUMN usage_limit_until INTEGER",
    "ALTER TABLE curator_batches ADD COLUMN audit_slice_path TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE curator_batches ADD COLUMN audit_slice_sha256 TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE curator_batches ADD COLUMN audit_slice_skill_names TEXT NOT NULL DEFAULT '[]'",
    # When curator_run moved a skill to 'stale'; archiving needs a dwell time
    # in that state, so a long-idle skill is never archived on its first run.
    "ALTER TABLE skill_usage ADD COLUMN stale_since INTEGER",
    "ALTER TABLE evolve_research_handoffs ADD COLUMN retention_at INTEGER",
    "ALTER TABLE evolve_research_handoffs ADD COLUMN retention_body TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE evolve_research_handoffs ADD COLUMN retention_summary TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE evolve_research_handoffs ADD COLUMN retention_compacted_at INTEGER",
    "ALTER TABLE evolve_research_handoffs ADD COLUMN retention_path_deleted INTEGER NOT NULL DEFAULT 0",
)

# Historical column migrations layered on top of the baseline SCHEMA.
# Some columns are already present in new-table definitions; duplicate column
# errors are the only expected no-op.
LEGACY_COLUMN_MIGRATIONS = (
    # Project namespace v5. Existing rows are deliberately unresolved until
    # their provenance is known; never silently promote legacy memory global.
    "ALTER TABLE threads ADD COLUMN project_id TEXT",
    "ALTER TABLE threads ADD COLUMN memory_scope TEXT NOT NULL DEFAULT 'unresolved'",
    "ALTER TABLE notes ADD COLUMN project_id TEXT",
    "ALTER TABLE notes ADD COLUMN memory_scope TEXT NOT NULL DEFAULT 'unresolved'",
    "ALTER TABLE verbatim ADD COLUMN project_id TEXT",
    "ALTER TABLE verbatim ADD COLUMN memory_scope TEXT NOT NULL DEFAULT 'unresolved'",
    "ALTER TABLE sessions ADD COLUMN project_id TEXT",
    "ALTER TABLE sessions ADD COLUMN memory_scope TEXT NOT NULL DEFAULT 'unresolved'",
    "ALTER TABLE dialog_messages ADD COLUMN project_id TEXT",
    "ALTER TABLE dialog_messages ADD COLUMN memory_scope TEXT NOT NULL DEFAULT 'unresolved'",
    "ALTER TABLE core_memory ADD COLUMN key_name TEXT",
    "ALTER TABLE core_memory ADD COLUMN project_id TEXT",
    "ALTER TABLE core_memory ADD COLUMN memory_scope TEXT NOT NULL DEFAULT 'unresolved'",
    "ALTER TABLE tasks ADD COLUMN project_id TEXT",
    "ALTER TABLE tasks ADD COLUMN memory_scope TEXT NOT NULL DEFAULT 'unresolved'",
    "ALTER TABLE concepts ADD COLUMN project_id TEXT",
    "ALTER TABLE concepts ADD COLUMN memory_scope TEXT NOT NULL DEFAULT 'unresolved'",
    "ALTER TABLE distill ADD COLUMN project_id TEXT",
    "ALTER TABLE distill ADD COLUMN memory_scope TEXT NOT NULL DEFAULT 'unresolved'",
    "ALTER TABLE user_dialectic ADD COLUMN project_id TEXT",
    "ALTER TABLE user_dialectic ADD COLUMN memory_scope TEXT NOT NULL DEFAULT 'unresolved'",
    "ALTER TABLE dialectic_evidence ADD COLUMN project_id TEXT",
    "ALTER TABLE dialectic_evidence ADD COLUMN memory_scope TEXT NOT NULL DEFAULT 'unresolved'",
    "ALTER TABLE dialectic_observations ADD COLUMN project_id TEXT",
    "ALTER TABLE dialectic_observations ADD COLUMN memory_scope TEXT NOT NULL DEFAULT 'unresolved'",
    "ALTER TABLE extract_candidates ADD COLUMN project_id TEXT",
    "ALTER TABLE extract_candidates ADD COLUMN memory_scope TEXT NOT NULL DEFAULT 'unresolved'",
    "ALTER TABLE edges ADD COLUMN project_id TEXT",
    "ALTER TABLE edges ADD COLUMN memory_scope TEXT NOT NULL DEFAULT 'unresolved'",
    "ALTER TABLE skill_usage ADD COLUMN project_id TEXT",
    "ALTER TABLE skill_usage ADD COLUMN memory_scope TEXT NOT NULL DEFAULT 'unresolved'",
    "ALTER TABLE threads ADD COLUMN claimed_at INTEGER",
    "ALTER TABLE threads ADD COLUMN claimed_by_cid TEXT",
    "ALTER TABLE signals ADD COLUMN task_id TEXT",
    "ALTER TABLE sessions ADD COLUMN write_origin "
    "TEXT NOT NULL DEFAULT 'foreground'",
    "ALTER TABLE tasks ADD COLUMN rss_kb INTEGER",
    "ALTER TABLE tasks ADD COLUMN rss_updated_at INTEGER",
    "ALTER TABLE tasks ADD COLUMN tokens_in INTEGER",
    "ALTER TABLE tasks ADD COLUMN tokens_out INTEGER",
    "ALTER TABLE tasks ADD COLUMN tokens_total INTEGER",
    "ALTER TABLE tasks ADD COLUMN cost_usd REAL",
    "ALTER TABLE tasks ADD COLUMN duration_s INTEGER",
    "ALTER TABLE tasks ADD COLUMN role TEXT",
    "ALTER TABLE tasks ADD COLUMN write_origin TEXT",
    "ALTER TABLE tasks ADD COLUMN permission_mode TEXT",
    "ALTER TABLE tasks ADD COLUMN extra_allowed_tools TEXT",
    "ALTER TABLE tasks ADD COLUMN capture_output INTEGER",
    "ALTER TABLE tasks ADD COLUMN visible INTEGER",
    "ALTER TABLE tasks ADD COLUMN slim INTEGER",
    "ALTER TABLE tasks ADD COLUMN model TEXT",
    "ALTER TABLE tasks ADD COLUMN effort TEXT",
    "ALTER TABLE tasks ADD COLUMN append_system TEXT",
    "ALTER TABLE tasks ADD COLUMN chosen_cli TEXT",
    "ALTER TABLE tasks ADD COLUMN retry_of TEXT",
    "ALTER TABLE tasks ADD COLUMN retry_root TEXT",
    "ALTER TABLE tasks ADD COLUMN retry_attempt INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE tasks ADD COLUMN timeout_respawned_as TEXT",
    # Tier promotion machinery: discrete state machine over claims and skills.
    "ALTER TABLE user_dialectic ADD COLUMN tier "
    "TEXT NOT NULL DEFAULT 'hypothesis'",
    "ALTER TABLE user_dialectic ADD COLUMN tier_changed_at INTEGER",
    "ALTER TABLE user_dialectic ADD COLUMN valid_from INTEGER",
    "ALTER TABLE user_dialectic ADD COLUMN valid_to INTEGER",
    "ALTER TABLE skill_usage ADD COLUMN tier "
    "TEXT NOT NULL DEFAULT 'hypothesis'",
    "ALTER TABLE skill_usage ADD COLUMN tier_changed_at INTEGER",
    # Weighted use counter on skills: foreground use counts separately from
    # system-authored review-fork activity.
    "ALTER TABLE skill_usage ADD COLUMN foreground_use_count "
    "INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE skill_usage ADD COLUMN wrong_count "
    "INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE skill_usage ADD COLUMN last_wrong_at INTEGER",
    # Embedding backend tag. NULL = legacy sentence-transformers vectors.
    "ALTER TABLE notes ADD COLUMN embed_backend TEXT",
    "ALTER TABLE dialog_messages ADD COLUMN embed_backend TEXT",
    # Dialectic validator lease columns.
    "ALTER TABLE dialectic_observations ADD COLUMN claimed_at INTEGER",
    "ALTER TABLE dialectic_observations ADD COLUMN claimed_by_task TEXT",
    # Evolve triage state.
    "ALTER TABLE evolve ADD COLUMN status TEXT NOT NULL DEFAULT 'pending'",
    "ALTER TABLE evolve ADD COLUMN reviewed_at INTEGER",
    "ALTER TABLE evolve ADD COLUMN review_reason TEXT",
    # Concept dedup-on-write embedding columns.
    "ALTER TABLE concepts ADD COLUMN embedding BLOB",
    "ALTER TABLE concepts ADD COLUMN embed_backend TEXT",
)

POST_SCHEMA_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_threads_scope ON threads(memory_scope, project_id)",
    "CREATE INDEX IF NOT EXISTS idx_notes_scope ON notes(memory_scope, project_id)",
    "CREATE INDEX IF NOT EXISTS idx_dialog_scope ON dialog_messages(memory_scope, project_id)",
    "CREATE INDEX IF NOT EXISTS idx_core_scope ON core_memory(memory_scope, project_id)",
    "CREATE INDEX IF NOT EXISTS idx_dialectic_tier "
    "ON user_dialectic(tier)",
    "CREATE INDEX IF NOT EXISTS idx_dialectic_validity "
    "ON user_dialectic(valid_from, valid_to)",
    "CREATE INDEX IF NOT EXISTS idx_dialectic_obs_claimed "
    "ON dialectic_observations(status, claimed_at)",
    "CREATE INDEX IF NOT EXISTS idx_skill_usage_tier "
    "ON skill_usage(tier)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_retry_root "
    "ON tasks(retry_root)",
    "CREATE INDEX IF NOT EXISTS idx_tasks_retry_of "
    "ON tasks(retry_of)",
)

# Partial indexes behind the vector-maintenance queue. They hold only the rows
# that still need work — no local vector tag yet, or a base-table BLOB not yet
# mirrored into vec0 — so finding "nothing to do" never scans a table. Created
# after the column migrations: older stores gain embed_backend/embedding late.
VECTOR_MAINTENANCE_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_notes_embed_pending "
    "ON notes(id) WHERE embed_backend IS NULL",
    "CREATE INDEX IF NOT EXISTS idx_dialog_embed_pending "
    "ON dialog_messages(uuid) WHERE embed_backend IS NULL",
    "CREATE INDEX IF NOT EXISTS idx_concepts_embed_pending "
    "ON concepts(id) WHERE embed_backend IS NULL",
    "CREATE INDEX IF NOT EXISTS idx_notes_embedding_blob "
    "ON notes(id) WHERE embedding IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_dialog_embedding_blob "
    "ON dialog_messages(uuid) WHERE embedding IS NOT NULL",
)

# Memory tables replicated by cross-machine sync (threadkeeper/sync/). Each gets
# additive hlc/origin_node/deleted columns (see _run_schema_migrations). Node-
# local tables (sessions, presence, cursors, ingest_state, resource_controls,
# events, signals, tasks, extract_candidates, daemon_state) and derived indexes
# (*_fts, *_vec) are deliberately excluded — they never sync. See docs/sync.md.
_SYNC_REPLICATED_TABLES = (
    "threads", "notes", "verbatim", "dialog_messages", "core_memory",
    "concepts", "distill", "distill_votes", "user_dialectic",
    "dialectic_evidence", "dialectic_observations", "edges", "skill_usage",
    "reliability", "probes", "probe_results", "evolve", "style", "lessons",
)

# Additive sync columns stamped onto every replicated table: hlc/origin_node
# carry a row's global write timestamp + author for last-writer-wins merges;
# `deleted` is a tombstone (a delete propagates as deleted=1, not a hard DELETE,
# once sync is live). Harmless pre-migration. The destructive INTEGER->TEXT PK
# re-id is a separate opt-in step (threadkeeper/sync/migrate.py).
_SYNC_COLUMN_DEFS = (
    "ADD COLUMN hlc TEXT",
    "ADD COLUMN origin_node TEXT",
    "ADD COLUMN deleted INTEGER NOT NULL DEFAULT 0",
)


def _iter_sql_statements(script: str) -> Iterator[str]:
    """Yield complete SQLite statements without breaking trigger bodies."""
    buf: list[str] = []
    for line in script.splitlines():
        if not line.strip() and not buf:
            continue
        buf.append(line)
        statement = "\n".join(buf).strip()
        if sqlite3.complete_statement(statement):
            yield statement
            buf.clear()
    if any(line.strip() for line in buf):
        raise ValueError("incomplete schema SQL statement")


def _user_version(conn: sqlite3.Connection) -> int:
    row = conn.execute("PRAGMA user_version").fetchone()
    return int(row[0])


def _set_user_version(conn: sqlite3.Connection, version: int) -> None:
    conn.execute(f"PRAGMA user_version = {int(version)}")


def _is_duplicate_column_error(exc: BaseException) -> bool:
    return "duplicate column name" in str(exc).lower()


def _apply_column_migration(conn: sqlite3.Connection, ddl: str) -> None:
    try:
        conn.execute(ddl)
    except Exception as exc:
        if _is_duplicate_column_error(exc):
            return
        logger.warning("SQLite schema migration DDL failed: %s", ddl)
        raise


def _backfill_schema_data(conn: sqlite3.Connection) -> None:
    conn.execute(
        "UPDATE user_dialectic SET valid_from=created_at "
        "WHERE valid_from IS NULL"
    )
    conn.execute(
        "UPDATE user_dialectic "
        "SET valid_to=("
        "  SELECT COALESCE(new.valid_from, new.created_at) "
        "  FROM user_dialectic AS new "
        "  WHERE new.id=user_dialectic.superseded_by"
        ") "
        "WHERE state='superseded' "
        "  AND superseded_by IS NOT NULL "
        "  AND valid_to IS NULL "
        "  AND EXISTS ("
        "    SELECT 1 FROM user_dialectic AS new "
        "    WHERE new.id=user_dialectic.superseded_by"
        "  )"
    )


_PROJECT_SCOPED_TABLES = (
    "threads", "notes", "verbatim", "sessions", "dialog_messages",
    "core_memory", "tasks", "concepts", "distill", "user_dialectic",
    "dialectic_evidence", "dialectic_observations", "extract_candidates",
    "edges", "skill_usage",
)


def _backfill_project_scopes(conn: sqlite3.Connection) -> None:
    """Classify legacy memory and record an auditable migration report.

    Old rows do not carry trustworthy repository provenance.  Tasks are the
    exception: their persisted working directory can still be resolved while
    it exists, so they are scoped to their project. Every other legacy row
    becomes global: before namespaces existed all memory was recalled in
    every project, and quarantining it would silently drop the user's rules,
    threads and history from every brief. New memory is scoped from now on.
    """
    from .project_scope import resolve_project_namespace

    conn.execute("UPDATE core_memory SET key_name=key WHERE key_name IS NULL")
    # Legacy adapter labels can encode an absolute local path. Preserve only
    # the semantic subagent sentinel needed by internal-loop filters.
    conn.execute(
        "UPDATE dialog_messages SET project=NULL "
        "WHERE project IS NOT NULL AND project != 'subagents'"
    )
    task_rows = conn.execute(
        "SELECT id, cwd FROM tasks WHERE memory_scope='unresolved'"
    ).fetchall()
    for row in task_rows:
        namespace = resolve_project_namespace(row["cwd"])
        if namespace.project_id:
            conn.execute(
                "UPDATE tasks SET project_id=?, memory_scope='project' WHERE id=?",
                (namespace.project_id, row["id"]),
            )
    for table in _PROJECT_SCOPED_TABLES:
        conn.execute(
            f"UPDATE {table} SET memory_scope='global' "
            "WHERE memory_scope='unresolved'"
        )
    now = int(time.time())
    for table in _PROJECT_SCOPED_TABLES:
        counts = dict(conn.execute(
            f"SELECT memory_scope, COUNT(*) AS n FROM {table} GROUP BY memory_scope"
        ).fetchall())
        conn.execute(
            "INSERT INTO project_scope_migration_report "
            "(migrated_at, table_name, project_rows, global_rows, shared_rows, unresolved_rows) "
            "VALUES (?,?,?,?,?,?)",
            (now, table, int(counts.get("project", 0)), int(counts.get("global", 0)),
             int(counts.get("shared", 0)), int(counts.get("unresolved", 0))),
        )


def _backfill_project_scopes_locally(conn: sqlite3.Connection) -> None:
    """Run the scope backfill without turning it into sync writes.

    On a store that already replicates, a bulk UPDATE fires the capture
    triggers: every touched row is re-stamped with this node's id and a fresh
    HLC, as if the user had just edited it. The next reconcile then ships the
    whole table and last-writer-wins lets the migration overwrite real edits
    made elsewhere. Each node runs the same migration on its own rows, so the
    result needs no replication.
    """
    from .sync.capture import applying_guard

    with applying_guard(conn):
        _backfill_project_scopes(conn)


def _backfill_schema_data_locally(conn: sqlite3.Connection) -> None:
    """`_backfill_schema_data` under the same rule: a schema migration is not
    a user edit and must not re-stamp replicated rows."""
    from .sync.capture import applying_guard

    with applying_guard(conn):
        _backfill_schema_data(conn)


def project_scope_migration_report(conn: sqlite3.Connection) -> list[dict[str, int | str]]:
    """Return the most recent per-table v5 migration accounting."""
    rows = conn.execute(
        "SELECT table_name, project_rows, global_rows, shared_rows, unresolved_rows "
        "FROM project_scope_migration_report WHERE migrated_at=("
        "SELECT MAX(migrated_at) FROM project_scope_migration_report) ORDER BY table_name"
    ).fetchall()
    return [dict(row) for row in rows]


def _drop_legacy_dialog_fts(conn: sqlite3.Connection) -> None:
    """v1→v2: dialog_fts was a content-storing FTS5 mirror (uuid UNINDEXED,
    content) whose shadow table duplicated ~465MB of dialog_messages.content.
    Shape-driven, not version-driven: drop whatever dialog_fts exists unless
    it is already external-content. DROP TABLE on an FTS5 table removes all
    its shadow tables (_content/_data/_idx/_docsize/_config); the SCHEMA pass
    then recreates the v2 table and _rebuild_dialog_fts_if_needed refills it."""
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='dialog_fts'"
    ).fetchone()
    if row is None:
        return
    if "content='dialog_messages'" in (row[0] or ""):
        return
    conn.execute("DROP TABLE dialog_fts")


def _scrub_legacy_dialog_rows(conn: sqlite3.Connection) -> None:
    """One-time v2 hygiene: rows ingested before secret redaction shipped
    still hold raw credentials in dialog_messages.content. v1 scrubbed only
    the FTS *copy*; with external-content FTS the index reads dialog_messages
    directly, so the source rows themselves must be scrubbed or legacy
    secrets become MATCH-able. Rewrites only rows whose scrubbed text
    differs. No-op when THREADKEEPER_REDACT_DIALOG_SECRETS is off. Must run
    BEFORE the dialog_fts triggers exist (no index side effects)."""
    from .config import REDACT_DIALOG_SECRETS

    if not REDACT_DIALOG_SECRETS:
        return
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='dialog_messages'"
    ).fetchone() is None:
        return
    from .ingest import _scrub_dialog_secrets  # lazy: avoids db↔ingest cycle

    dirty: list[tuple[str, str]] = []
    cur = conn.execute("SELECT uuid, content FROM dialog_messages")
    while True:
        rows = cur.fetchmany(1000)
        if not rows:
            break
        for row in rows:
            uuid_, content = row[0], row[1] or ""
            scrubbed = _scrub_dialog_secrets(content)
            if scrubbed != content:
                dirty.append((scrubbed, uuid_))
    if dirty:
        conn.executemany(
            "UPDATE dialog_messages SET content=? WHERE uuid=?", dirty
        )
        logger.info("schema v2: scrubbed %d legacy dialog rows", len(dirty))


def _rebuild_dialog_fts_if_needed(conn: sqlite3.Connection) -> None:
    """Populate the external-content index when it is empty while
    dialog_messages has rows — i.e. right after the v1→v2 drop. No-op on
    fresh DBs and on re-runs (index already populated). FTS5 'rebuild'
    re-reads every dialog_messages row (one-time; ~285K rows on the live DB).

    Counts against dialog_fts_docsize, not dialog_fts itself: an
    unconstrained `SELECT COUNT(*) FROM dialog_fts` on an external-content
    table is satisfied by scanning dialog_messages' rowids directly (FTS5
    doesn't need its own index for that), so it reads as "populated" even
    when the search index is completely empty. docsize has exactly one row
    per rowid actually indexed, so it's the real signal."""
    msg = conn.execute("SELECT COUNT(*) FROM dialog_messages").fetchone()[0]
    if not msg:
        return
    fts = conn.execute("SELECT COUNT(*) FROM dialog_fts_docsize").fetchone()[0]
    if fts:
        return
    conn.execute("INSERT INTO dialog_fts(dialog_fts) VALUES('rebuild')")


def _run_schema_migrations(conn: sqlite3.Connection, from_version: int) -> None:
    if from_version not in (0, 1, 2, 3, 4, 5, 6):
        raise RuntimeError(
            f"unsupported SQLite schema version {from_version}; "
            f"expected 0..{CURRENT_SCHEMA_VERSION}"
        )

    # v2 (external-content dialog_fts): drop the old content-storing table
    # and scrub legacy raw-secret rows BEFORE the SCHEMA pass creates the
    # new table + its triggers, so the scrub UPDATEs fire no FTS triggers.
    # Only the v0/v1→v2 transition needs this; a v2 DB is already external
    # content (both helpers are self-guarding no-ops, but skip the scrub scan).
    if from_version < 2:
        _drop_legacy_dialog_fts(conn)
        _scrub_legacy_dialog_rows(conn)

    # v4: embedding-only updates must not delete/reinsert every FTS term.
    # DROP first because the baseline uses CREATE TRIGGER IF NOT EXISTS and
    # therefore cannot replace the older catch-all AFTER UPDATE trigger.
    if from_version < 4:
        conn.execute("DROP TRIGGER IF EXISTS dialog_fts_au")

    for statement in _iter_sql_statements(SCHEMA):
        conn.execute(statement)
    for ddl in LEGACY_COLUMN_MIGRATIONS:
        _apply_column_migration(conn, ddl)
    # v3 (cross-machine sync): additive hlc/origin_node/deleted tombstone
    # columns on every replicated table. Harmless while sync is dormant; the
    # destructive INTEGER->TEXT PK re-id remains opt-in (sync/migrate.py).
    for tbl in _SYNC_REPLICATED_TABLES:
        for coldef in _SYNC_COLUMN_DEFS:
            _apply_column_migration(conn, f"ALTER TABLE {tbl} {coldef}")
    _backfill_schema_data_locally(conn)
    if from_version < 7:
        from .curator_retirement import retire_older_reports

        retire_older_reports(conn)
    if from_version < 5:
        _backfill_project_scopes_locally(conn)
    elif from_version == 5:
        _ensure_project_namespaces(conn)
    for idx in POST_SCHEMA_INDEXES:
        conn.execute(idx)
    if from_version < 2:
        _rebuild_dialog_fts_if_needed(conn)
    _set_user_version(conn, CURRENT_SCHEMA_VERSION)


def _ensure_sync_exchange_indexes(conn: sqlite3.Connection) -> None:
    """Indexes that let a reconcile read only what the peer lacks.

    "Rows of origin O newer than HLC h" is a range on (origin_node, hlc). The
    indexes are partial, so a store that does not replicate — every
    origin_node is NULL — carries empty indexes. Created here rather than in
    SCHEMA because the columns are added by a column migration.
    """
    for table in _SYNC_REPLICATED_TABLES:
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{table}_origin_hlc "
            f"ON {table}(origin_node, hlc) WHERE origin_node IS NOT NULL"
        )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_sync_oplog_origin "
        "ON sync_oplog(op, origin_node, hlc)"
    )


def _ensure_additive_runtime_schema(conn: sqlite3.Connection) -> None:
    """Materialize backward-compatible tables without a version migration.

    SCHEMA is replayed too: it is CREATE ... IF NOT EXISTS only, and a table
    added to it without a version bump must still reach current-version DBs.
    """
    for script in (SCHEMA, ADDITIVE_RUNTIME_SCHEMA):
        for statement in _iter_sql_statements(script):
            conn.execute(statement)
    for ddl in ADDITIVE_RUNTIME_COLUMN_MIGRATIONS:
        _apply_column_migration(conn, ddl)
    _ensure_project_namespaces(conn)
    for idx in VECTOR_MAINTENANCE_INDEXES:
        conn.execute(idx)
    _ensure_sync_exchange_indexes(conn)
    from .retrieval_text import schema as retrieval_schema
    for statement in _iter_sql_statements(retrieval_schema()):
        conn.execute(statement)
    from .lesson_guards import SCHEMA as guard_schema
    for statement in _iter_sql_statements(guard_schema):
        conn.execute(statement)


def _ensure_project_namespaces(conn: sqlite3.Connection) -> None:
    """Bring a v5 database that predates project namespaces up to them.

    Namespaces were added under the existing schema version 5, so a database
    that was already at v5 skipped their migration and lacked the columns
    every scoped query needs. Add them idempotently and backfill scopes once:
    the migration report is empty exactly when the backfill never ran.
    """
    for ddl in LEGACY_COLUMN_MIGRATIONS:
        _apply_column_migration(conn, ddl)
    if conn.execute(
        "SELECT 1 FROM project_scope_migration_report LIMIT 1"
    ).fetchone():
        return
    _backfill_project_scopes_locally(conn)
    for idx in POST_SCHEMA_INDEXES:
        conn.execute(idx)


def _guard_managed_checkout_live_db() -> None:
    """Keep unmerged evolve-checkout code away from its co-located live DB."""
    package_root = Path(__file__).resolve().parent.parent
    managed_checkout = (DB_PATH.parent / "evolve-repo").resolve()
    if package_root == managed_checkout:
        raise RuntimeError(
            "managed evolve checkout cannot open the live ThreadKeeper DB; "
            "set THREADKEEPER_DB to an isolated task database and "
            "THREADKEEPER_ISOLATED_DB=1, or use the "
            "configured ThreadKeeper MCP server"
        )


def _ensure_schema(conn: sqlite3.Connection, wait_s: float = 600.0) -> None:
    """Bring the DB to CURRENT_SCHEMA_VERSION, exactly once across processes.

    Heavy migrations (the v1→v2 dialog_fts rebuild reads ~1GB of content)
    hold the write lock for minutes; concurrent get_db() callers poll
    user_version and wait up to wait_s for the migrating process to finish
    instead of dying on the 10s busy timeout."""
    deadline = time.monotonic() + wait_s
    while True:
        version = _user_version(conn)
        if version == CURRENT_SCHEMA_VERSION:
            return
        if version > CURRENT_SCHEMA_VERSION:
            raise RuntimeError(
                f"database schema version {version} is newer than this "
                f"thread-keeper build supports ({CURRENT_SCHEMA_VERSION})"
            )
        try:
            conn.execute("BEGIN IMMEDIATE")
        except Exception as exc:
            if not _is_lock_error(exc) or time.monotonic() >= deadline:
                if _is_lock_error(exc):
                    logger.warning(
                        "timed out after %.0fs waiting for a concurrent schema "
                        "migration to finish",
                        wait_s,
                    )
                raise
            time.sleep(0.5)  # another process is likely migrating; re-poll
            continue
        break

    try:
        # Re-check after taking the writer lock. A concurrent process may have
        # completed the migration while this connection waited.
        version = _user_version(conn)
        if version < CURRENT_SCHEMA_VERSION:
            _run_schema_migrations(conn, version)
        elif version > CURRENT_SCHEMA_VERSION:
            raise RuntimeError(
                f"database schema version {version} is newer than this "
                f"thread-keeper build supports ({CURRENT_SCHEMA_VERSION})"
            )
        conn.commit()
    except Exception:
        logger.warning(
            "SQLite schema migration failed; user_version remains below %s",
            CURRENT_SCHEMA_VERSION,
            exc_info=True,
        )
        conn.rollback()
        raise


def _execute_startup_pragma(
    conn: sqlite3.Connection,
    sql: str,
    *,
    wait_s: float = 10.0,
) -> None:
    """Run startup PRAGMAs with the same lock patience as the connection.

    `PRAGMA journal_mode=WAL` can briefly need the writer lock before
    `_ensure_schema()` gets to its explicit migration wait loop. Retry locked
    errors here so concurrent first-start processes serialize instead of one
    failing before schema setup begins.
    """
    deadline = time.monotonic() + wait_s
    while True:
        try:
            conn.execute(sql)
            return
        except Exception as exc:
            if "locked" not in str(exc).lower() or time.monotonic() >= deadline:
                raise
            time.sleep(0.1)


def _open_connection(*, autocommit: bool = False,
                     busy_timeout_ms: int = 10_000,
                     factory: type[sqlite3.Connection] = sqlite3.Connection,
                     ) -> tuple[sqlite3.Connection, bool]:
    """Open and configure one connection without schema/DDL side effects.

    Setup statements can still hit a lock (SQLite may need the WAL index
    while another process checkpoints), so a failed setup closes the
    connection and raises; ``run_write`` retries that like any lock error.
    """
    global _VEC_AVAILABLE
    kwargs = {
        "timeout": max(0.001, busy_timeout_ms / 1000.0),
        "factory": factory,
    }
    if autocommit:
        kwargs["isolation_level"] = None
    if STORAGE_PROFILE == PROFILE_SQLCIPHER:
        conn = open_storage_connection(
            DB_PATH,
            profile=STORAGE_PROFILE,
            # SQLCipher stores must be explicitly initialized through tk-storage;
            # opening a missing/wrong-key file may never create a replacement.
            create=False,
            timeout=kwargs["timeout"],
            autocommit=autocommit,
        )
    else:
        conn = sqlite3.connect(str(DB_PATH), **kwargs)
    try:
        conn.execute(f"PRAGMA busy_timeout={max(0, int(busy_timeout_ms))}")
        # synchronous is per-connection. Unlike journal_mode, setting it does
        # not rewrite the database header or compete for the writer slot.
        conn.execute("PRAGMA synchronous=NORMAL")
        vec_loaded = _try_load_vec(conn)
    except BaseException:
        conn.close()
        raise
    if _VEC_AVAILABLE is None:
        _VEC_AVAILABLE = vec_loaded
    conn.row_factory = storage_row_factory(STORAGE_PROFILE)
    return conn, vec_loaded


def _sync_migrated(conn: sqlite3.Connection) -> bool:
    """True once the opt-in re-id migration (threadkeeper/sync/migrate.py) has run.

    Gated on sync_state.sync_schema_version — deliberately NOT PRAGMA
    user_version, which main owns as its schema-migration counter
    (CURRENT_SCHEMA_VERSION). An absent table/row means not migrated.
    """
    from .sync import SYNC_SCHEMA_VERSION

    try:
        row = conn.execute(
            "SELECT sync_schema_version FROM sync_state WHERE id = 1"
        ).fetchone()
    except sqlite3.OperationalError:
        return False
    return bool(row) and int(row[0] or 0) >= SYNC_SCHEMA_VERSION


def _ensure_vec_tables(conn: sqlite3.Connection, *, vec_loaded: bool) -> None:
    """Create sqlite-vec mirrors during bootstrap, never on read calls."""
    if not vec_loaded:
        return
    migrated = _sync_migrated(conn)
    try:
        if migrated:
            # Post-migration notes.id is a global TEXT id, so notes_vec is keyed
            # by a sidecar rowid map (mirrors dialog_vec/dialog_vec_map). Self-heal
            # a legacy id-keyed notes_vec left by a pre-migration bootstrap: drop
            # it once so it is recreated with the rowid schema (the backfill
            # repopulates it via notes_vec_map).
            _nv = conn.execute("PRAGMA table_info(notes_vec)").fetchall()
            if _nv and any(c[1] == "id" for c in _nv):
                conn.execute("DROP TABLE notes_vec")
            conn.execute(
                f"CREATE VIRTUAL TABLE IF NOT EXISTS notes_vec USING vec0("
                f"  rowid INTEGER PRIMARY KEY,"
                f"  embedding FLOAT[{EMBED_DIM}]"
                f")"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS notes_vec_map ("
                "  rowid INTEGER PRIMARY KEY AUTOINCREMENT,"
                "  gid   TEXT NOT NULL UNIQUE"
                ")"
            )
        else:
            conn.execute(
                f"CREATE VIRTUAL TABLE IF NOT EXISTS notes_vec USING vec0("
                f"  id INTEGER PRIMARY KEY,"
                f"  embedding FLOAT[{EMBED_DIM}]"
                f")"
            )
        conn.execute(
            f"CREATE VIRTUAL TABLE IF NOT EXISTS dialog_vec USING vec0("
            f"  rowid INTEGER PRIMARY KEY,"
            f"  embedding FLOAT[{EMBED_DIM}]"
            f")"
        )
        # Sidecar to map dialog_vec.rowid → dialog_messages.uuid since vec0
        # primary keys must be integers but dialog_messages keys on TEXT uuid.
        conn.execute(
            "CREATE TABLE IF NOT EXISTS dialog_vec_map ("
            "  rowid INTEGER PRIMARY KEY AUTOINCREMENT,"
            "  uuid  TEXT NOT NULL UNIQUE"
            ")"
        )
    except sqlite3.OperationalError as exc:
        logger.debug("vec0 table creation skipped: %s", exc)


def _ensure_sync_capture(conn: sqlite3.Connection) -> None:
    """Install capture triggers once, only on a migrated DB.

    Off the per-connection hot path — runs during bootstrap after the vec
    mirrors. A sentinel trigger-existence check keeps re-bootstraps cheap.
    Dormant until threadkeeper/sync/migrate.py sets the gate.
    """
    if not _sync_migrated(conn):
        return
    from .sync import capture, identity as sync_identity

    try:
        sync_identity.get_node_id(conn)
        if not conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='trigger' "
            "AND name='notes__sync_ai'"
        ).fetchone():
            capture.install_triggers(conn)
    except sqlite3.OperationalError:
        pass


def bootstrap_db(force: bool = False) -> None:
    """Perform process startup setup exactly once.

    Cross-process schema serialization still lives in ``_ensure_schema``.
    This process-local latch only keeps ordinary tool connections from
    repeating journal-mode negotiation and DDL on every call.

    ``force=True`` re-runs setup even if already latched. Needed when the DB
    materially changes underneath a live process: the opt-in sync re-id
    migration flips the sync gate, so bootstrap must re-run to rebuild the
    migrated notes_vec keying and install capture triggers; tests also use it
    when repointing ``DB_PATH`` to a fresh file mid-process.
    """
    global _BOOTSTRAPPED
    _guard_managed_checkout_live_db()
    from .source_guard import guard_shared_database
    guard_shared_database(DB_PATH, __file__, _ENV_FILE)
    if _BOOTSTRAPPED and not force:
        return
    with _BOOTSTRAP_LOCK:
        if _BOOTSTRAPPED and not force:
            return
        harden_storage_paths(
            DB_PATH,
            env_file=_ENV_FILE,
            curator_reports_dir=CURATOR_REPORTS_DIR,
            create_db=STORAGE_PROFILE != PROFILE_SQLCIPHER,
        )
        conn: sqlite3.Connection | None = None
        try:
            conn, vec_loaded = _open_connection()
            # WAL negotiation can need the writer lock, so it belongs only in
            # bootstrap and retains the bounded startup retry.
            _execute_startup_pragma(conn, "PRAGMA journal_mode=WAL")
            _ensure_schema(conn)
            _ensure_additive_runtime_schema(conn)
            # Seed the single durable embedding-generation pointer while this
            # bootstrap connection already owns the writer slot. Read-only
            # retrieval/dashboard connections must never need to initialize it
            # themselves (and therefore never contend with a staged migration).
            from .embeddings import embedding_fingerprint
            from .memory_compat import generation_state
            generation_state(conn, embedding_fingerprint())
            _ensure_vec_tables(conn, vec_loaded=vec_loaded)
            _ensure_sync_capture(conn)
            conn.commit()
            # Fix the local-ingest journal and the learning-loop positions
            # before any ingest of this process can write a dialog row. A busy
            # database postpones it: the writers and loops re-try and stand
            # down until it is installed.
            from . import local_ingest
            local_ingest.ensure(conn)
            _BOOTSTRAPPED = True
        finally:
            if conn is not None:
                conn.close()
        harden_storage_paths(
            DB_PATH,
            env_file=_ENV_FILE,
            curator_reports_dir=CURATOR_REPORTS_DIR,
        )


def get_db() -> sqlite3.Connection:
    """Legacy read/write connection factory.

    New read paths should use :func:`read_db`; new atomic mutations should use
    :func:`run_write`. This compatibility surface remains while existing tools
    are migrated, but no longer performs DDL after process bootstrap.
    """
    bootstrap_db()
    query_only = is_read_only_call()
    conn, _ = _open_connection(
        autocommit=query_only,
        factory=_LegacyConnection,
    )
    from .memory_access import protect_connection
    protect_connection(conn)
    if query_only:
        conn.execute("PRAGMA query_only=ON")
    _track_legacy_connection(conn, _caller_site(2))
    return conn


def rollback_quietly(conn: sqlite3.Connection) -> None:
    """Roll back after a failed write. Python's sqlite3 opened a transaction
    before the DML, and a failed DML or commit leaves it (with its read
    snapshot) open until the connection closes."""
    try:
        conn.rollback()
    except sqlite3.Error:
        pass


@contextmanager
def read_db() -> Iterator[sqlite3.Connection]:
    """Yield a short-lived autocommit connection that SQLite enforces read-only."""
    bootstrap_db()
    conn, _ = _open_connection(autocommit=True)
    try:
        from .memory_access import protect_connection
        protect_connection(conn)
        conn.execute("PRAGMA query_only=ON")
        yield conn
    finally:
        conn.close()


@contextmanager
def proposal_db() -> Iterator[sqlite3.Connection]:
    """A narrow storage path for appending untrusted proposal payloads."""
    bootstrap_db()
    conn, _ = _open_connection()
    from .memory_access import resolve_access
    try:
        if resolve_access(conn).access != "propose":
            raise PermissionError("memory_access_denied")
        conn.set_authorizer(lambda action, table, column, database, source:
            sqlite3.SQLITE_DENY
            if action in (sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE)
            or (action == sqlite3.SQLITE_INSERT and table != "memory_proposals")
            else sqlite3.SQLITE_OK)
        yield conn
    finally:
        conn.close()


def _is_lock_error(exc: BaseException) -> bool:
    code = getattr(exc, "sqlite_errorcode", None)
    if isinstance(code, int):
        # Extended SQLite result codes retain the primary code in the low byte.
        primary = code & 0xFF
        if primary in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            return True
    msg = str(exc).lower()
    return "database is locked" in msg or "database table is locked" in msg


def run_write(op: str, fn: Callable[[sqlite3.Connection], _T], *,
              deadline_s: float = 10.0) -> _T:
    """Run one DB-only callback in a short retriable write transaction.

    The callback may be invoked more than once, so it must not perform network,
    filesystem, subprocess, model inference, or other external side effects.
    Every retry uses a fresh connection and begins with ``BEGIN IMMEDIATE``;
    unknown errors surface immediately.
    """
    bootstrap_db()
    deadline = time.monotonic() + max(0.0, float(deadline_s))
    attempt = 0
    while True:
        attempt += 1
        remaining = max(0.0, deadline - time.monotonic())
        # Keep each SQLite busy wait short enough that the outer transaction
        # boundary can roll back and retry with jitter instead of one 10s stall.
        busy_ms = max(1, min(250, int(remaining * 1000) or 1))
        conn: sqlite3.Connection | None = None
        try:
            # Opening is inside the retry: connection setup can hit the same
            # transient lock as BEGIN IMMEDIATE.
            conn, _ = _open_connection(autocommit=True, busy_timeout_ms=busy_ms)
            from .memory_access import protect_connection
            protect_connection(conn)
            conn.execute("BEGIN IMMEDIATE")
            result = fn(conn)
            conn.commit()
            return result
        except sqlite3.OperationalError as exc:
            if conn is not None:
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
            if not _is_lock_error(exc) or time.monotonic() >= deadline:
                if _is_lock_error(exc):
                    # Name any in-process holder: a leaked legacy write
                    # transaction here is what wedges the host (#293).
                    logger.warning(
                        "SQLite write deadline exhausted op=%s attempts=%d %s",
                        op,
                        attempt,
                        _describe_write_holders(legacy_connection_stats()),
                    )
                raise
        except Exception:
            if conn is not None:
                try:
                    conn.rollback()
                except sqlite3.Error:
                    pass
            raise
        finally:
            if conn is not None:
                conn.close()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            # The next attempt is allowed to raise SQLite's original lock error;
            # this branch is normally reached only after a very short deadline.
            continue
        base = min(0.25, 0.01 * (2 ** min(attempt - 1, 5)))
        time.sleep(min(remaining, base * random.uniform(0.75, 1.25)))
