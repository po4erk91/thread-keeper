"""One-off repair of search indexes left stale by the old merge path.

Until this version a received row was written with ``INSERT OR REPLACE``. With
``recursive_triggers`` off, the implicit delete of the replaced row fires no
delete trigger, so the external-content FTS indexes kept the terms of the old
text, and the retrieval projection of a conversation whose subject message was
replaced kept the old subject. The merge path now updates rows in place, which
keeps the indexes right from here on — but only if they are right to begin
with: an in-place update of a row whose old terms were never indexed makes
FTS5 fail the statement.

``ensure`` therefore verifies the indexes once per store and rebuilds only
what is inconsistent, inside one ``BEGIN IMMEDIATE`` transaction: the marker
is re-read under the writer lock and written together with the verified
repair, so concurrent processes do the work once and a failed repair leaves no
marker. Until the marker exists, ``apply_changes`` refuses to merge.

Checking reads every indexed document under the writer lock (tens of seconds
on a store with a few hundred thousand messages), so it is not part of
process start-up: the merge path runs it before its first merge, from the
reconcile loop or from a thread the sync listener starts.

The marker is tied to ``REPAIR_VERSION``, not the package version: checking
means reading every indexed document. After running an older release against
the store, delete the marker so the next start verifies again::

    DELETE FROM vector_maintenance_state WHERE name='search_index_repair';
"""
from __future__ import annotations

import logging
import sqlite3
import time

logger = logging.getLogger(__name__)

REPAIR_VERSION = "1"
_MARKER = "search_index_repair"
# External-content FTS indexes fed by triggers on replicated tables.
_SOURCE_FTS = ("notes_fts", "dialog_fts")


def _state_table() -> str:
    from ..vector_maintenance import STATE_TABLE
    return STATE_TABLE


def verified(conn: sqlite3.Connection) -> bool:
    """True once the indexes of this store were verified by this code."""
    try:
        row = conn.execute(
            f"SELECT value FROM {_state_table()} WHERE name=?", (_MARKER,)
        ).fetchone()
    except sqlite3.OperationalError:
        return False
    return row is not None and row[0] == REPAIR_VERSION


def _consistent(conn: sqlite3.Connection, fts: str) -> bool:
    """Compare an external-content FTS index with its content table."""
    try:
        conn.execute(
            f"INSERT INTO {fts}({fts}, rank) VALUES('integrity-check', 1)"
        )
        return True
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).lower():
            return True  # nothing to repair on this store
        raise
    except sqlite3.DatabaseError:
        return False  # SQLITE_CORRUPT_VTAB: index and content disagree


def _repair_fts(conn: sqlite3.Connection, fts: str) -> bool:
    """Rebuild ``fts`` if needed. Returns True when a rebuild was done."""
    if _consistent(conn, fts):
        return False
    conn.execute(f"INSERT INTO {fts}({fts}) VALUES('rebuild')")
    if not _consistent(conn, fts):
        raise sqlite3.DatabaseError(f"{fts} is inconsistent after a rebuild")
    return True


def _refresh_documents(conn: sqlite3.Connection) -> None:
    """Bring the retrieval documents that exist back in line with their source.

    Drops documents whose source row is gone and re-derives those whose text
    no longer matches. A document whose text changes is marked dirty by its
    own trigger, so vector maintenance recomputes its vector. Documents are
    not created here: a store upgraded from an older release has them only for
    rows written since, and building the rest is not a repair.
    """
    for kind in ("note", "dialog"):
        source = f"{kind}_retrieval_sources"
        conn.execute(
            "DELETE FROM retrieval_documents WHERE memory_kind=? AND memory_id "
            f"NOT IN (SELECT memory_id FROM {source})", (kind,),
        )
        conn.execute(
            "UPDATE retrieval_documents SET "
            f"content=(SELECT v.lexical_content FROM {source} v "
            "WHERE v.memory_id=retrieval_documents.memory_id), "
            f"embedding_text=(SELECT v.content FROM {source} v "
            "WHERE v.memory_id=retrieval_documents.memory_id) "
            "WHERE memory_kind=? AND embedding_text<>"
            f"(SELECT v.content FROM {source} v "
            "WHERE v.memory_id=retrieval_documents.memory_id)", (kind,),
        )


def _repair(conn: sqlite3.Connection) -> list[str]:
    rebuilt = [fts for fts in _SOURCE_FTS if _repair_fts(conn, fts)]
    try:
        _refresh_documents(conn)
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc).lower():
            raise
    else:
        if _repair_fts(conn, "retrieval_fts"):
            rebuilt.append("retrieval_fts")
    return rebuilt


def ensure(conn: sqlite3.Connection) -> bool:
    """Verify (and if needed repair) the search indexes exactly once.

    Returns True when the store is verified. Returns False — leaving no marker
    and no partial repair — when the writer lock could not be taken within the
    connection's busy timeout or the repair failed; the next start, or the
    next merge attempt, tries again.
    """
    from .capture import is_migrated

    if not is_migrated(conn):
        return True  # only the merge path damages these indexes
    if verified(conn):
        return True
    if conn.in_transaction:
        return False  # the caller's transaction is not ours to end
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError:
        logger.warning("search index check postponed: database is busy")
        return False
    try:
        if not verified(conn):  # another process may have finished meanwhile
            rebuilt = _repair(conn)
            conn.execute(
                f"INSERT INTO {_state_table()}(name,value,updated_at) "
                "VALUES(?,?,?) ON CONFLICT(name) DO UPDATE SET "
                "value=excluded.value, updated_at=excluded.updated_at",
                (_MARKER, REPAIR_VERSION, int(time.time())),
            )
            if rebuilt:
                logger.warning("rebuilt stale search indexes: %s", ", ".join(rebuilt))
        conn.commit()
        return True
    except sqlite3.Error:
        conn.rollback()
        logger.warning(
            "search index repair failed; sync merges stay disabled until it "
            "succeeds", exc_info=True,
        )
        return False
