"""Node-local journal of locally ingested dialog + learning-loop positions.

Once ``dialog_messages`` replicates, every node holds every node's dialog.
The learning loops (shadow review, extract, dialectic miner, dialectic
validator) must each run on ONE node per dialog row, or N machines spend N
times the model budget on the same window.

``origin_node`` cannot answer "which node ingested this row": the sync capture
trigger re-stamps it on every local UPDATE, so it names the last writer. The
dialog rowid cannot serve as a cursor either: it is implicit, so a deleted
row's rowid is reused, and VACUUM renumbers it.

This module keeps two node-local, never-replicated, never-pruned tables:

``dialog_local_ingest(seq, uuid)``
    One row per dialog message INSERTed on this node outside a sync apply
    (transcript ingest and bundle import). ``seq`` is AUTOINCREMENT: monotonic,
    never reused, untouched by VACUUM. Rows are kept after the dialog row is
    deleted, as lasting proof of local ingest.

``learning_positions(role, seq)``
    The journal position each dialog loop has consumed.

The guarantee is "a row that arrived only by sync is never processed on the
receiving node". It is NOT single ownership of a uuid: if a dialog row is
deleted and the same transcript is later ingested independently on another
node, both nodes journal it.

Installation (trigger, initial journal, initial positions, marker) is one
``BEGIN IMMEDIATE`` transaction, so the positions are fixed before the first
journaled ingest. Until the marker exists every loop and every dialog writer
stands down.
"""

from __future__ import annotations

import logging
import sqlite3
import time

logger = logging.getLogger(__name__)

JOURNAL = "dialog_local_ingest"
POSITIONS = "learning_positions"
BATCH_ITEMS = "dialectic_batch_items"
TRIGGER = "dialog_messages__local_ingest_ai"

ROLE_SHADOW = "shadow_review"
ROLE_EXTRACT = "extract"
ROLE_MINER = "dialectic_mine"
ROLES = (ROLE_SHADOW, ROLE_EXTRACT, ROLE_MINER)

# events.kind that held each role's rowid cursor before the journal existed.
_LEGACY_EVENT_KIND = {
    ROLE_SHADOW: "shadow_review_pass",
    ROLE_EXTRACT: "extract_pass",
    ROLE_MINER: "dialectic_mine_pass",
}

INSTALL_VERSION = "1"
_MARKER = "local_ingest_install"

# Kept here as well as in db.ADDITIVE_RUNTIME_SCHEMA: tk-sync-reset-node and
# tk-sync-migrate open the file directly, before any bootstrap of this build.
TABLES_SQL = (
    f"CREATE TABLE IF NOT EXISTS {JOURNAL} ("
    " seq INTEGER PRIMARY KEY AUTOINCREMENT,"
    " uuid TEXT NOT NULL UNIQUE)",
    f"CREATE TABLE IF NOT EXISTS {POSITIONS} ("
    " role TEXT PRIMARY KEY,"
    " seq INTEGER NOT NULL)",
    f"CREATE TABLE IF NOT EXISTS {BATCH_ITEMS} ("
    " task_id TEXT NOT NULL,"
    " dialog_uuid TEXT NOT NULL,"
    " PRIMARY KEY (task_id, dialog_uuid))",
)


class LocalIngestNotReady(RuntimeError):
    """The journal could not be installed yet (database busy).

    Nothing was written. The caller may retry the whole operation later."""


def _state_table() -> str:
    from .vector_maintenance import STATE_TABLE
    return STATE_TABLE


def _trigger_sql() -> str:
    from .sync.capture import _NOT_APPLYING
    return (
        f"CREATE TRIGGER IF NOT EXISTS {TRIGGER} "
        f"AFTER INSERT ON dialog_messages WHEN {_NOT_APPLYING} BEGIN "
        f"INSERT OR IGNORE INTO {JOURNAL}(uuid) VALUES (NEW.uuid); END"
    )


def ready(conn: sqlite3.Connection) -> bool:
    """True once the journal was installed on this database by this code."""
    try:
        row = conn.execute(
            f"SELECT value FROM {_state_table()} WHERE name=?", (_MARKER,)
        ).fetchone()
    except sqlite3.OperationalError:
        return False
    return row is not None and row[0] == INSTALL_VERSION


def enforced(conn: sqlite3.Connection) -> bool:
    """True when ownership of replicated rows must be checked.

    A database that never migrated to sync has no peers: everything in it is
    local, including observations whose dialog row is long gone."""
    from .sync.capture import is_migrated
    return is_migrated(conn)


def _mark_installed(conn: sqlite3.Connection) -> None:
    conn.execute(
        f"CREATE TABLE IF NOT EXISTS {_state_table()} ("
        " name TEXT PRIMARY KEY, value TEXT, updated_at INTEGER NOT NULL)"
    )
    conn.execute(
        f"INSERT INTO {_state_table()}(name,value,updated_at) VALUES(?,?,?) "
        "ON CONFLICT(name) DO UPDATE SET value=excluded.value, "
        "updated_at=excluded.updated_at",
        (_MARKER, INSTALL_VERSION, int(time.time())),
    )


def _legacy_cursor(conn: sqlite3.Connection, role: str) -> int:
    """The role's pre-journal cursor as a dialog rowid, 0 when it has none."""
    from .helpers import resolve_ingest_watermark
    try:
        row = conn.execute(
            "SELECT target FROM events WHERE kind=? ORDER BY id DESC LIMIT 1",
            (_LEGACY_EVENT_KIND[role],),
        ).fetchone()
    except sqlite3.OperationalError:
        return 0
    if not row or not row[0]:
        return 0
    try:
        return resolve_ingest_watermark(conn, int(row[0]))
    except (TypeError, ValueError):
        return 0


def _seq_at_or_below_rowid(conn: sqlite3.Connection, rowid: int) -> int:
    """Largest journal seq among surviving dialog rows with rowid <= `rowid`.

    The cursor's own row may be gone, so this takes the nearest survivor. It
    is a best-effort translation: a dialog rowid is not pinned, and a row that
    reused a freed rowid at or below the cursor counts as consumed."""
    if rowid <= 0:
        return 0
    row = conn.execute(
        f"SELECT COALESCE(MAX(j.seq), 0) FROM {JOURNAL} j "
        "JOIN dialog_messages d ON d.uuid = j.uuid WHERE d.rowid <= ?",
        (int(rowid),),
    ).fetchone()
    return int(row[0] or 0)


def _initial_position(conn: sqlite3.Connection, role: str, now: int) -> int:
    """Starting position for `role` on a database that never synced."""
    from .config import EXTRACT_WINDOW_MIN, SHADOW_REVIEW_WINDOW_S
    from .helpers import dialog_rowid_at_or_before

    cursor = _legacy_cursor(conn, role)
    if cursor <= 0:
        # No usable cursor. Shadow review and extract used to seed their
        # first pass from a lookback window instead of replaying the whole
        # history; the miner always started from the beginning.
        if role == ROLE_SHADOW:
            cursor = dialog_rowid_at_or_before(
                conn, now - max(1, int(SHADOW_REVIEW_WINDOW_S)))
        elif role == ROLE_EXTRACT:
            cursor = dialog_rowid_at_or_before(
                conn, now - max(1, int(EXTRACT_WINDOW_MIN)) * 60)
    return _seq_at_or_below_rowid(conn, cursor)


def _install(conn: sqlite3.Connection) -> None:
    """Body of the install transaction. The caller holds the write lock."""
    for ddl in TABLES_SQL:
        conn.execute(ddl)
    conn.execute(_trigger_sql())
    now = int(time.time())
    if enforced(conn):
        # Already syncing: no reliable way to tell which historical rows this
        # node ingested, so none are claimed. Everything ingested from here
        # on is journaled and sits above position 0.
        positions = {role: 0 for role in ROLES}
    else:
        conn.execute(
            f"INSERT OR IGNORE INTO {JOURNAL}(uuid) "
            "SELECT uuid FROM dialog_messages ORDER BY rowid"
        )
        positions = {role: _initial_position(conn, role, now) for role in ROLES}
    for role, seq in positions.items():
        conn.execute(
            f"INSERT OR IGNORE INTO {POSITIONS}(role, seq) VALUES (?, ?)",
            (role, int(seq)),
        )
    _mark_installed(conn)


def ensure(conn: sqlite3.Connection, wait_s: float = 0.0) -> bool:
    """Install the journal once. Returns True when it is ready.

    Returns False, having written nothing, when the caller already holds a
    transaction or the writer lock could not be taken within `wait_s` (on top
    of the connection's own busy timeout). Callers stand down and retry."""
    if ready(conn):
        return True
    if conn.in_transaction:
        return False
    deadline = time.monotonic() + max(0.0, float(wait_s))
    while True:
        try:
            conn.execute("BEGIN IMMEDIATE")
            break
        except sqlite3.OperationalError:
            if time.monotonic() >= deadline:
                logger.warning(
                    "local ingest journal install postponed: database is busy")
                return False
            time.sleep(0.05)
    try:
        if not ready(conn):  # another process may have finished meanwhile
            _install(conn)
        conn.commit()
        return True
    except sqlite3.Error:
        conn.rollback()
        logger.warning("local ingest journal install failed", exc_info=True)
        return False


def require(conn: sqlite3.Connection, wait_s: float = 0.0) -> None:
    """`ensure`, raising LocalIngestNotReady instead of returning False."""
    if not ensure(conn, wait_s=wait_s):
        raise LocalIngestNotReady(
            "local ingest journal is not installed yet (database busy); "
            "nothing was written, retry later"
        )


def reset(conn: sqlite3.Connection) -> None:
    """Disown everything, inside the caller's transaction (tk-sync-reset-node).

    A cloned database carries the source node's journal. After the identity
    reset this node has ingested nothing yet: empty the journal, rewind the
    positions and mark the install done so the next bootstrap does not claim
    the copied history. The trigger journals whatever is ingested next."""
    for ddl in TABLES_SQL:
        conn.execute(ddl)
    conn.execute(f"DELETE FROM {JOURNAL}")
    conn.execute(f"DELETE FROM {BATCH_ITEMS}")
    for role in ROLES:
        conn.execute(
            f"INSERT INTO {POSITIONS}(role, seq) VALUES (?, 0) "
            "ON CONFLICT(role) DO UPDATE SET seq=0",
            (role,),
        )
    conn.execute(_trigger_sql())
    _mark_installed(conn)


def position(conn: sqlite3.Connection, role: str) -> int:
    """Journal seq `role` has consumed (0 = nothing yet)."""
    try:
        row = conn.execute(
            f"SELECT seq FROM {POSITIONS} WHERE role=?", (role,)
        ).fetchone()
    except sqlite3.OperationalError:
        return 0
    return int(row[0]) if row and row[0] is not None else 0


def set_position(conn: sqlite3.Connection, role: str, seq: int) -> None:
    """Store `role`'s position. Does not commit: the caller owns the transaction."""
    conn.execute(
        f"INSERT INTO {POSITIONS}(role, seq) VALUES (?, ?) "
        "ON CONFLICT(role) DO UPDATE SET seq=excluded.seq",
        (role, int(seq)),
    )


def rowid_of(conn: sqlite3.Connection, seq: int) -> int:
    """dialog_messages rowid behind a journal seq, 0 when the row is gone.

    Only for the informational `events.target` of a pass event."""
    if seq <= 0:
        return 0
    try:
        row = conn.execute(
            f"SELECT d.rowid FROM {JOURNAL} j "
            "JOIN dialog_messages d ON d.uuid = j.uuid WHERE j.seq=?",
            (int(seq),),
        ).fetchone()
    except sqlite3.OperationalError:
        return 0
    return int(row[0]) if row else 0


def created_at_of(conn: sqlite3.Connection, seq: int) -> int | None:
    """created_at of the dialog row behind `seq`; None when the row is gone."""
    if seq <= 0:
        return None
    try:
        row = conn.execute(
            f"SELECT d.created_at FROM {JOURNAL} j "
            "JOIN dialog_messages d ON d.uuid = j.uuid WHERE j.seq=?",
            (int(seq),),
        ).fetchone()
    except sqlite3.OperationalError:
        return None
    return int(row[0]) if row and row[0] is not None else None


def owned_sql(column: str) -> str:
    """SQL predicate: the dialog uuid in `column` was ingested on this node."""
    return f"EXISTS (SELECT 1 FROM {JOURNAL} li WHERE li.uuid = {column})"
