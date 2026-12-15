"""Bounded maintenance of locally derived vector state.

Vectors are never replicated: every node embeds its own rows. Two kinds of
work keep that state complete, and both are sized so a tick costs the same on
a large store as on an empty one:

* the *queue* — rows whose ``embed_backend`` is NULL (or, under a contextual
  generation, retrieval documents marked dirty). A partial index serves it, so
  an empty queue is free;
* the *recovery scan* — a resumable walk that finds tagged rows whose vector
  is gone and puts them back on the queue, and mirrors base-table BLOBs into
  vec0. It examines a fixed number of rows per tick, keeps its position in the
  node-local ``vector_maintenance_state`` table, and rests after each full
  pass.

Who drains the queue:

==============================================  ================================
mode                                            owner
==============================================  ================================
ingester running                                ``run_tick`` from the ingest loop
background daemons off / one-off reconcile      ``tk-vector-maintain --db PATH``
==============================================  ================================

Nothing here touches ``origin_node``/``hlc``/``sync_oplog``: every write to a
replicated table happens under ``applying_guard``.

This module imports nothing from the package at load time, so the offline
command can pin its environment before configuration is read.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

STATE_TABLE = "vector_maintenance_state"
# Pause between two full recovery scans. A lost vector is an anomaly (an
# interrupted write, a recreated vec0 table), not a steady stream.
RECOVERY_REST_S = 3600

# (table, key column, text column, vec0 table or None when the vector lives
# only in the base row)
_RECOVER_TABLES = (
    ("notes", "id", "content", "notes_vec"),
    ("dialog_messages", "uuid", "content", "dialog_vec"),
    ("concepts", "id", "description", None),
)

EXIT_OK = 0
EXIT_INCOMPLETE = 1
EXIT_USAGE = 2
EXIT_NO_MODEL = 3


@dataclass
class TickResult:
    embedded: int = 0   # vectors written for queued rows
    scanned: int = 0    # rows examined by the recovery scan
    requeued: int = 0   # tagged rows found without a vector
    mirrored: int = 0   # BLOBs accepted by vec0


@dataclass
class CompletionResult:
    embedded: int = 0
    requeued: int = 0
    mirrored: int = 0
    pending: int = 0         # rows still queued when no further progress was possible
    rejected_blobs: int = 0  # BLOB rows vec0 refuses; they stay searchable as BLOBs


# ── node-local progress ──────────────────────────────────────────────────────

def _load_state(conn: sqlite3.Connection, name: str) -> dict:
    try:
        row = conn.execute(
            f"SELECT value FROM {STATE_TABLE} WHERE name=?", (name,)
        ).fetchone()
    except sqlite3.OperationalError:
        return {}
    if row is None or not row[0]:
        return {}
    try:
        value = json.loads(row[0])
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _save_state(conn: sqlite3.Connection, name: str, value: dict) -> None:
    try:
        conn.execute(
            f"INSERT INTO {STATE_TABLE}(name,value,updated_at) VALUES(?,?,?) "
            "ON CONFLICT(name) DO UPDATE SET value=excluded.value, "
            "updated_at=excluded.updated_at",
            (name, json.dumps(value, sort_keys=True), int(time.time())),
        )
        conn.commit()
    except sqlite3.OperationalError:
        logger.debug("vector maintenance state not saved", exc_info=True)


# ── recovery scan ────────────────────────────────────────────────────────────

def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name=?", (name,)
    ).fetchone() is not None


def _lost_vector_sql(conn: sqlite3.Connection, table: str, text_col: str,
                     vec_table: str | None) -> str | None:
    """SQL condition "tagged, has text, holds no vector" for alias ``e``.

    Presence in vec0 is tested by key, without reading the vector. Returns
    None when this connection cannot tell (the store has a vec0 table it
    cannot read), in which case the table is skipped rather than re-embedded.
    """
    from .embeddings import _notes_mapped, _vec_readable

    base = (
        f"e.embed_backend IS NOT NULL AND e.embedding IS NULL "
        f"AND e.{text_col} IS NOT NULL"
    )
    if vec_table is None or not _table_exists(conn, vec_table):
        return base  # the base-row BLOB is the only vector store
    if not _vec_readable(conn, vec_table):
        return None
    if table == "notes":
        if _notes_mapped(conn):
            present = (
                "SELECT 1 FROM notes_vec_map m JOIN notes_vec v "
                "ON v.rowid=m.rowid WHERE m.gid=e.id"
            )
        else:
            present = "SELECT 1 FROM notes_vec v WHERE v.id=e.id"
    else:
        present = (
            "SELECT 1 FROM dialog_vec_map m JOIN dialog_vec v "
            "ON v.rowid=m.rowid WHERE m.uuid=e.uuid"
        )
    return f"{base} AND NOT EXISTS({present})"


def _recover_step(
    conn: sqlite3.Connection,
    budget: int,
    position: dict,
    *,
    raw: bool = False,
) -> tuple[int, int, dict, bool]:
    """Examine up to ``budget`` rows, requeueing tagged rows without a vector.

    ``position`` is ``{"table": index, "rowid": last examined}``. Returns
    ``(scanned, requeued, next_position, finished)``. The position advances by
    rows examined, so a slice with nothing to requeue still makes progress.

    Under a contextual generation note/dialog retrieval vectors live in
    generation storage and are tracked by dirty documents, so only tables
    without a retrieval document are walked — unless ``raw`` asks for the
    base-row vectors regardless (the re-id migration rebuilds them all).
    """
    from .embeddings import embedding_fingerprint
    from .memory_compat import active_generation
    from .retrieval_text import contextual
    from .sync.capture import applying_guard

    skip_documents = not raw and contextual(
        active_generation(conn, embedding_fingerprint(), ensure=False)
    )
    index = int(position.get("table", 0) or 0)
    rowid = int(position.get("rowid", 0) or 0)
    scanned = requeued = 0
    while budget > 0 and index < len(_RECOVER_TABLES):
        table, key, text_col, vec_table = _RECOVER_TABLES[index]
        lost = None
        if not (skip_documents and vec_table is not None):
            try:
                lost = _lost_vector_sql(conn, table, text_col, vec_table)
            except sqlite3.OperationalError:
                lost = None
        if lost is None:
            index, rowid = index + 1, 0
            continue
        try:
            rows = conn.execute(
                f"SELECT e.rowid AS rid, e.{key} AS k, ({lost}) AS lost "
                f"FROM {table} e WHERE e.rowid > ? ORDER BY e.rowid LIMIT ?",
                (rowid, budget),
            ).fetchall()
        except sqlite3.OperationalError:
            index, rowid = index + 1, 0
            continue
        scanned += len(rows)
        keys = [r[1] for r in rows if r[2]]
        if keys:
            with applying_guard(conn):
                for value in keys:
                    cur = conn.execute(
                        f"UPDATE {table} SET embed_backend=NULL WHERE {key}=? "
                        "AND embed_backend IS NOT NULL AND embedding IS NULL",
                        (value,),
                    )
                    requeued += cur.rowcount
            conn.commit()
        if len(rows) < budget:
            index, rowid = index + 1, 0
        else:
            rowid = int(rows[-1][0])
        budget -= len(rows)
    finished = index >= len(_RECOVER_TABLES)
    return scanned, requeued, {"table": index, "rowid": rowid}, finished


def _recover_tick(conn: sqlite3.Connection, budget: int,
                  now: float) -> tuple[int, int]:
    from .sync.capture import is_migrated

    # Before the re-id migration only notes are embedded in the background and
    # the legacy pass already looks for a missing effective vector itself.
    if budget <= 0 or not is_migrated(conn):
        return 0, 0
    state = _load_state(conn, "recover")
    if float(state.get("rest_until", 0) or 0) > now:
        return 0, 0
    scanned, requeued, position, finished = _recover_step(conn, budget, state)
    _save_state(
        conn, "recover",
        {"rest_until": int(now) + RECOVERY_REST_S} if finished else position,
    )
    return scanned, requeued


def _vec_move_tick(conn: sqlite3.Connection, batch: int) -> int:
    from .config import SEMANTIC_AVAILABLE
    from .db import vec_available
    from .ingest import _vec_move_pass

    if batch <= 0 or not SEMANTIC_AVAILABLE or not vec_available():
        return 0
    state = _load_state(conn, "vec_move")
    written, _scanned, position = _vec_move_pass(conn, batch, state)
    # Reaching the end of a table drops its key, so the next tick starts over.
    # An idle store (no BLOB rows) reads and writes nothing here.
    if position != state:
        _save_state(conn, "vec_move", position)
    return sum(written.values())


def run_tick(
    conn: sqlite3.Connection,
    *,
    embed_budget: int = 200,
    scan_budget: int = 2000,
    vec_batch: int = 500,
    now: float | None = None,
) -> TickResult:
    """One bounded maintenance pass. Each part has its own budget, so a busy
    queue cannot starve the recovery scan and vice versa."""
    from .ingest import _backfill_background_embeddings

    result = TickResult()
    moment = time.time() if now is None else now
    try:
        result.embedded = _backfill_background_embeddings(
            conn, max_rows=embed_budget
        )
    except sqlite3.Error:
        logger.debug("vector maintenance: queue pass failed", exc_info=True)
    try:
        result.scanned, result.requeued = _recover_tick(conn, scan_budget, moment)
    except sqlite3.Error:
        logger.debug("vector maintenance: recovery scan failed", exc_info=True)
    try:
        result.mirrored = _vec_move_tick(conn, vec_batch)
    except sqlite3.Error:
        logger.debug("vector maintenance: vec0 mirror failed", exc_info=True)
    return result


# ── run to the end ───────────────────────────────────────────────────────────

def pending_embeddings(conn: sqlite3.Connection, *, raw: bool = False) -> int:
    """Rows the queue owner for this store still has to embed."""
    from .embeddings import embedding_fingerprint, _note_embedding_parts
    from .ingest import _SYNC_EMBED_TABLES
    from .memory_compat import active_generation
    from .retrieval_text import contextual
    from .sync.capture import is_migrated

    def _count(sql: str) -> int:
        try:
            return int(conn.execute(sql).fetchone()[0])
        except sqlite3.OperationalError:
            return 0

    migrated = is_migrated(conn)
    is_contextual = not raw and contextual(
        active_generation(conn, embedding_fingerprint(), ensure=False)
    )
    total = 0
    if is_contextual:
        total += _count("SELECT COUNT(*) FROM retrieval_documents WHERE dirty=1")
    if migrated or raw:
        for table, text_col, _pk, vec_kind, _trunc in _SYNC_EMBED_TABLES:
            if is_contextual and vec_kind is not None:
                continue
            total += _count(
                f"SELECT COUNT(*) FROM {table} WHERE embed_backend IS NULL "
                f"AND {text_col} IS NOT NULL"
            )
    elif not is_contextual:
        join, effective = _note_embedding_parts(conn, "n")
        total += _count(
            f"SELECT COUNT(*) FROM notes n {join} WHERE {effective} IS NULL"
        )
    return total


def recover_all(conn: sqlite3.Connection, *, batch: int = 5000,
                raw: bool = False) -> int:
    """Walk every row once, ignoring the rest period. Returns rows requeued."""
    position: dict = {}
    requeued = 0
    while True:
        _scanned, found, position, finished = _recover_step(
            conn, batch, position, raw=raw
        )
        requeued += found
        if finished:
            return requeued


def drain_queue(conn: sqlite3.Connection, *, batch: int = 200,
                raw: bool = False) -> int:
    """Embed queued rows until the queue is empty or stops shrinking."""
    from .ingest import _backfill_background_embeddings, _backfill_sync_embeddings
    from .sync.capture import applying_guard

    embedded = 0
    remaining = pending_embeddings(conn, raw=raw)
    while remaining > 0:
        if raw:
            with applying_guard(conn):
                done = _backfill_sync_embeddings(conn, max_rows=batch)
        else:
            done = _backfill_background_embeddings(conn, max_rows=batch)
        embedded += done
        left = pending_embeddings(conn, raw=raw)
        if done <= 0 or left >= remaining:
            break  # the rows that are left cannot be embedded here
        remaining = left
    return embedded


def run_to_completion(conn: sqlite3.Connection, *,
                      raw: bool = False) -> CompletionResult:
    """Unbounded maintenance: requeue lost vectors, drain the queue, mirror
    BLOBs. Ends when each walk reached its end; ``pending`` reports rows that
    could not be embedded instead of looping on them."""
    from .ingest import _vec_move_all

    result = CompletionResult()
    result.requeued = recover_all(conn, raw=raw)
    result.embedded = drain_queue(conn, raw=raw)
    result.mirrored, result.rejected_blobs = _vec_move_all(conn)
    result.pending = pending_embeddings(conn, raw=raw)
    return result


# ── offline command ──────────────────────────────────────────────────────────

_OFFLINE_ENV = {
    # Never reach for the network: a missing model is a reported failure.
    "THREADKEEPER_EMBED_LOCAL_FILES_ONLY": "1",
    "HF_HUB_OFFLINE": "1",
    "TRANSFORMERS_OFFLINE": "1",
    # No daemon host, no background threads, encode with the local model.
    "THREADKEEPER_DISABLE_BG_DAEMONS": "1",
}


def _worker(db_path: Path, as_json: bool) -> int:
    from . import db as dbmod
    from .config import SEMANTIC_AVAILABLE, STORAGE_PROFILE
    from .storage import connect as open_storage_connection

    def _fail(code: int, message: str) -> int:
        if as_json:
            print(json.dumps({"ok": False, "error": message}))
        else:
            print(f"error: {message}", file=sys.stderr)
        return code

    if Path(dbmod.DB_PATH).resolve() != db_path.resolve():
        return _fail(EXIT_USAGE, "configuration did not select the requested database")
    try:
        probe = open_storage_connection(db_path, profile=STORAGE_PROFILE, create=False)
        try:
            version = int(probe.execute("PRAGMA user_version").fetchone()[0])
        finally:
            probe.close()
    except Exception as exc:  # wrong key, not a database, unreadable
        return _fail(EXIT_USAGE, f"cannot open {db_path}: {exc}")
    if version != dbmod.CURRENT_SCHEMA_VERSION:
        return _fail(
            EXIT_USAGE,
            f"schema version {version} is not the current "
            f"{dbmod.CURRENT_SCHEMA_VERSION}; start thread-keeper on this "
            "database once before maintaining it offline",
        )

    conn = dbmod.get_db()
    try:
        result = CompletionResult()
        result.requeued = recover_all(conn)
        if pending_embeddings(conn) > 0:
            if not SEMANTIC_AVAILABLE:
                return _fail(
                    EXIT_NO_MODEL,
                    "rows are queued but the embedding runtime is not installed",
                )
            try:
                from .embeddings import prefetch_embedding_model
                prefetch_embedding_model()
            except Exception as exc:
                return _fail(
                    EXIT_NO_MODEL,
                    "rows are queued but the embedding model is not in the "
                    f"local cache ({type(exc).__name__}); load it once while "
                    "online, then re-run",
                )
            result.embedded = drain_queue(conn)
        from .ingest import _vec_move_all
        result.mirrored, result.rejected_blobs = _vec_move_all(conn)
        result.pending = pending_embeddings(conn)
    finally:
        conn.close()

    report = {"ok": result.pending == 0, **asdict(result)}
    if as_json:
        print(json.dumps(report))
    else:
        print(
            f"requeued={result.requeued} embedded={result.embedded} "
            f"mirrored={result.mirrored} pending={result.pending} "
            f"rejected_blobs={result.rejected_blobs}"
        )
        if result.pending:
            print(
                f"incomplete: {result.pending} rows could not be embedded",
                file=sys.stderr,
            )
    return EXIT_OK if result.pending == 0 else EXIT_INCOMPLETE


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="tk-vector-maintain",
        description="Finish local vector maintenance on one database file, "
                    "offline: no network, no sync, no id or HLC changes. "
                    "Exit 0 when nothing is left queued, 1 when rows remain, "
                    "3 when the embedding model is not available locally.",
    )
    ap.add_argument("--db", required=True, help="path to an existing db.sqlite")
    ap.add_argument("--json", action="store_true", help="print a JSON report")
    ap.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    db_path = Path(args.db).expanduser()
    if not db_path.is_file():
        print(f"error: DB not found: {db_path}", file=sys.stderr)
        return EXIT_USAGE
    db_path = db_path.resolve()
    if args.worker:
        return _worker(db_path, args.json)
    # Configuration is read once per process, at import. Run the work in a
    # child whose environment pins the database and the offline switches, so
    # the result does not depend on what this process has already imported.
    env = dict(os.environ)
    env.update(_OFFLINE_ENV)
    env["THREADKEEPER_DB"] = str(db_path)
    cmd = [sys.executable, "-m", "threadkeeper.vector_maintenance",
           "--worker", "--db", str(db_path)]
    if args.json:
        cmd.append("--json")
    return subprocess.run(cmd, env=env, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
