"""Anti-entropy replication protocol (version-vector + LWW).

Two nodes reconcile by exchanging a *version vector* — the highest HLC each
has seen per origin node — and then sending each other every replicated row
(and tombstone) the peer is missing. Because a row carries its ORIGIN's hlc
(not the sender's), relaying is transitive: B forwards A's rows to C without a
direct A–C link. Merges are last-writer-wins by HLC; deletes propagate as
tombstones so a peer that still holds a row cannot resurrect it.

Derived indexes (FTS5, vec) are never shipped — they are rebuilt locally from
the base rows after a merge. Embedding BLOBs are omitted from the wire payload
and recomputed locally too (every node has the model), keeping changesets small
and JSON-serializable.

`version_vector`, `collect_changes`, and `apply_changes` are the primitives the
HTTP transport (sync/server.py, sync/daemon.py) calls; `sync_pair` runs a full
bidirectional reconcile between two local connections (used by tests and the
loopback path).
"""
from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import contextmanager

from .capture import _PK, _COMPOSITE, applying_guard
from ..config import STORAGE_PROFILE
from ..storage import row_factory as storage_row_factory

# Columns never shipped: recomputed locally from content on each node.
logger = logging.getLogger(__name__)

_PAYLOAD_EXCLUDE = {"embedding", "embed_backend"}
# Cap on rows re-embedded synchronously in rebuild_derived (the /sync/push
# request path). A large initial corpus would otherwise blow the client's ~30s
# timeout and retry into the same expensive path. Missing local vectors are a
# valid eventual state; the background ingester finishes them in bounded ticks.
_SYNC_EMBED_PUSH_BUDGET = 200
_ALL_TABLES = list(_PK) + list(_COMPOSITE)
# Table names spliced into SQL come from here, never from a changeset: the
# name a peer sends only selects an entry.
_TABLE_NAME = {name: name for name in _ALL_TABLES}
# Tables that joined the protocol after its first release. A version vector
# entry means "I hold everything of this origin up to h"; a peer that skips a
# table it does not know would still claim that and never be sent those rows,
# not even after its upgrade. These tables therefore have vector entries of
# their own, keyed "<table>|<origin>". The bare "<table>|" key says "I know
# this table"; nothing of it is sent to a peer without that key.
_LATER_TABLES = ("lessons",)
_FIRST_TABLES = tuple(t for t in _ALL_TABLES if t not in _LATER_TABLES)
_FIRST_DELETES = "op='del' AND tbl NOT IN (%s)" % ",".join(
    f"'{t}'" for t in _LATER_TABLES)


def _later_deletes(table: str) -> str:
    # `+op` leaves the (tbl, gid, …) index as the only usable one: the (op, …)
    # index would walk the deletes of every other table.
    return f"tbl='{table}' AND +op='del'"


# Replicated tables whose embedding is derived from a text column — used to
# preserve an existing local embedding across an upsert when the source text is
# unchanged (the wire payload never carries the embedding itself).
_EMBED_TEXT_COL = {
    "notes": "content", "dialog_messages": "content", "concepts": "description",
}


class UnknownColumnError(ValueError):
    """A peer changeset names a column its target table does not have."""


def _table_columns(conn: sqlite3.Connection, table: str) -> frozenset[str]:
    rows = conn.execute(
        "SELECT name FROM pragma_table_info(?)", (table,)
    ).fetchall()
    return frozenset(r[0] for r in rows)


def _require_known_columns(row: dict, table: str, known: frozenset[str]) -> None:
    """Column names are spliced into SQL, so only the table's own may pass."""
    unknown = sorted(str(name) for name in row if name not in known)
    if unknown:
        raise UnknownColumnError(f"{table}: unknown column {unknown[0][:64]!r}")


def _pk_where(table: str):
    """(where_sql, key_extractor(rowdict)) for a table's primary key."""
    if table in _COMPOSITE:
        a, b = _COMPOSITE[table]
        return f"{a}=? AND {b}=?", (lambda r: (r[a], r[b]))
    col = _PK[table]
    return f"{col}=?", (lambda r: (r[col],))


@contextmanager
def _read_snapshot(conn: sqlite3.Connection):
    """Make every read inside see one committed state of the database.

    A reconcile reads many tables. Without a shared snapshot a peer could be
    told "origin O is known up to h2" (read from a table visited late) while a
    row of O stamped h1 < h2 landed in a table visited early, after its read.
    The peer would then hold h2 for O and never ask for h1 again.

    The transaction is read-only and ends before the caller does any network
    I/O, so it never holds back a checkpoint for the length of a request.
    """
    if conn.in_transaction:
        yield  # the caller's transaction already is the snapshot
        return
    conn.execute("BEGIN")
    try:
        yield
    finally:
        conn.rollback()


def _origins(conn: sqlite3.Connection, table: str, where: str = "") -> list[str]:
    """Distinct origin nodes of ``table``, one index seek per origin."""
    extra = f"{where} AND " if where else ""
    out: list[str] = []
    row = conn.execute(
        f"SELECT MIN(origin_node) FROM {table} "
        f"WHERE {extra}origin_node IS NOT NULL"
    ).fetchone()
    while row is not None and row[0] is not None:
        out.append(row[0])
        row = conn.execute(
            f"SELECT MIN(origin_node) FROM {table} WHERE {extra}origin_node > ?",
            (row[0],),
        ).fetchone()
    return out


def _version_vector(conn: sqlite3.Connection) -> dict:
    vv: dict[str, str] = {}

    def _see(origin, hlc) -> None:
        if hlc and (origin not in vv or hlc > vv[origin]):
            vv[origin] = hlc

    for t in _FIRST_TABLES:
        try:
            for origin in _origins(conn, t):
                _see(origin, conn.execute(
                    f"SELECT MAX(hlc) FROM {t} WHERE origin_node=?", (origin,)
                ).fetchone()[0])
        except sqlite3.OperationalError:
            continue
    for origin in _origins(conn, "sync_oplog", _FIRST_DELETES):
        _see(origin, conn.execute(
            f"SELECT MAX(hlc) FROM sync_oplog WHERE {_FIRST_DELETES} "
            "AND origin_node=?", (origin,),
        ).fetchone()[0])
    for t in _LATER_TABLES:
        try:
            newest = conn.execute(
                f"SELECT origin_node, MAX(hlc) FROM {t} "
                "WHERE origin_node IS NOT NULL GROUP BY origin_node").fetchall()
        except sqlite3.OperationalError:
            continue
        vv[f"{t}|"] = ""
        newest += conn.execute(
            f"SELECT origin_node, MAX(hlc) FROM sync_oplog "
            f"WHERE {_later_deletes(t)} GROUP BY origin_node").fetchall()
        for origin, hlc in newest:
            _see(f"{t}|{origin}", hlc)
    return vv


def version_vector(conn: sqlite3.Connection) -> dict:
    """Highest hlc seen per origin node, across all replicated rows + delete
    tombstones. Missing origin => '' (peer sends everything for it)."""
    with _read_snapshot(conn):
        return _version_vector(conn)


def _row_payload(table: str, row: sqlite3.Row) -> dict:
    return {k: row[k] for k in row.keys() if k not in _PAYLOAD_EXCLUDE}


def _known(peer_vv, origin) -> str:
    """What the peer holds for ``origin``; '' when it has never seen it, so
    everything of that origin is sent. Anything but a string is ignored."""
    bound = peer_vv.get(origin, "") if isinstance(peer_vv, dict) else ""
    return bound if isinstance(bound, str) else ""


def _collect(conn: sqlite3.Connection, peer_vv) -> list[dict]:
    conn.row_factory = storage_row_factory(STORAGE_PROFILE)
    out: list[dict] = []
    later = [t for t in _LATER_TABLES
             if isinstance(peer_vv, dict) and f"{t}|" in peer_vv]
    for t in [*_FIRST_TABLES, *later]:
        scope = f"{t}|" if t in _LATER_TABLES else ""
        try:
            origins = _origins(conn, t)
        except sqlite3.OperationalError:
            continue
        for origin in origins:
            # Strictly newer than what the peer knows; `hlc > ''` also leaves
            # out rows that carry no HLC yet.
            for r in conn.execute(
                f"SELECT * FROM {t} WHERE origin_node=? AND hlc>? ORDER BY hlc",
                (origin, _known(peer_vv, scope + origin)),
            ):
                out.append({"tbl": t, "op": "put", "hlc": r["hlc"],
                            "origin": origin, "row": _row_payload(t, r)})
    for scope, deletes in [("", _FIRST_DELETES),
                           *((f"{t}|", _later_deletes(t)) for t in later)]:
        for origin in _origins(conn, "sync_oplog", deletes):
            for r in conn.execute(
                "SELECT tbl,gid,hlc FROM sync_oplog "
                f"WHERE {deletes} AND origin_node=? AND hlc>? ORDER BY hlc",
                (origin, _known(peer_vv, scope + origin)),
            ):
                out.append({"tbl": r["tbl"], "op": "del", "hlc": r["hlc"],
                            "origin": origin, "gid": r["gid"]})
    return out


def collect_changes(conn: sqlite3.Connection, peer_vv: dict) -> list[dict]:
    """Every row/tombstone whose hlc exceeds what the peer knows for its
    origin. Read from the indexes in one snapshot: the cost follows what has
    to be sent, not the size of the store."""
    with _read_snapshot(conn):
        return _collect(conn, peer_vv)


def exchange_snapshot(conn: sqlite3.Connection, peer_vv: dict) -> tuple[dict, list[dict]]:
    """(version vector, changes for the peer) read from the same snapshot, so
    the vector never claims an HLC whose earlier rows are not in the changes."""
    with _read_snapshot(conn):
        return _version_vector(conn), _collect(conn, peer_vv)


class SyncBusyError(RuntimeError):
    """The merge could not start now; nothing was applied. Retry later."""


def _local_row(conn, table, key_where, key_vals) -> tuple[bool, str | None]:
    """(exists, hlc) of the local copy. A row can exist without an hlc."""
    row = conn.execute(
        f"SELECT hlc FROM {table} WHERE {key_where}", key_vals
    ).fetchone()
    return (False, None) if row is None else (True, row[0])


def _has_newer_tombstone(conn, table, gid, hlc) -> bool:
    row = conn.execute(
        "SELECT MAX(hlc) FROM sync_oplog WHERE tbl=? AND gid=? AND op='del'",
        (table, gid),
    ).fetchone()
    return bool(row and row[0] and row[0] >= hlc)


def _record_tombstone(conn, table, gid, hlc, origin) -> None:
    """Persist a received delete for relay + the resurrection guard, once.

    A push whose reply was lost is sent again; the delete it carries is the
    same (tbl, gid, hlc, origin) and must not grow the oplog on every retry.
    """
    conn.execute(
        "INSERT INTO sync_oplog(tbl,gid,op,hlc,origin_node) "
        "SELECT ?,?,'del',?,? WHERE NOT EXISTS ("
        "SELECT 1 FROM sync_oplog WHERE tbl=? AND gid=? AND op='del' "
        "AND hlc=? AND origin_node=?)",
        (table, gid, hlc, origin, table, gid, hlc, origin),
    )


def _drop_vector(conn, table, key) -> None:
    """Forget the vec0 copy of a row whose text changed or that was deleted."""
    from ..embeddings import _vec_delete_dialog, _vec_delete_note

    if table == "notes":
        _vec_delete_note(conn, key)
    elif table == "dialog_messages":
        _vec_delete_dialog(conn, key)


def _begin_merge(conn: sqlite3.Connection) -> None:
    """Take the writer lock before the first last-writer-wins read.

    The decision "is the incoming row newer than mine" and the write that acts
    on it must see the same state: a local edit committed in between would be
    overwritten by a decision made against the row it replaced. Waiting is
    bounded by the connection's busy timeout.
    """
    from . import index_repair

    if not index_repair.ensure(conn):
        raise SyncBusyError("search indexes are not verified yet")
    if conn.in_transaction:
        return  # the caller already holds a transaction on this connection
    try:
        conn.execute("BEGIN IMMEDIATE")
    except sqlite3.OperationalError as exc:
        raise SyncBusyError("database is busy") from exc


def apply_changes(conn: sqlite3.Connection, changes: list[dict]) -> int:
    """Merge a peer changeset (LWW by hlc). Runs under applying_guard so the
    capture triggers don't re-log these as local writes. Returns count applied.

    The whole changeset is one write transaction, taken before the first read:
    either every change is merged or none is. Before committing, every received
    HLC is absorbed into the local clock so a subsequent local edit is stamped
    from a clock that already dominates the merged rows — otherwise the local
    write lands with a lower HLC and the next reconcile drops it via LWW.

    An existing row is updated in place and a new one inserted, so the FTS and
    retrieval triggers see every change and the row keeps its rowid. The local
    vector survives a merge that leaves the source text unchanged; when the
    text changes, the vector tag is cleared in the same statement, which takes
    the old vector out of search until vector maintenance recomputes it.

    Raises SyncBusyError when the merge cannot start (writer busy, or the
    one-off search index check has not completed), and UnknownColumnError when
    a row names a column its table does not have. Nothing is committed in
    either case."""
    from . import identity as sync_identity

    n = 0
    max_hlc = ""
    columns: dict[str, frozenset[str]] = {}
    with applying_guard(conn):
        _begin_merge(conn)
        try:
            for c in changes:
                t = _TABLE_NAME.get(c["tbl"])
                if t is None:
                    continue
                where, keyfn = _pk_where(t)
                hlc = c["hlc"]
                if hlc and hlc > max_hlc:
                    max_hlc = hlc
                if c["op"] == "del":
                    gid = c["gid"]
                    # resolve pk value(s) from gid (composite is 'a:b')
                    if t in _COMPOSITE:
                        kv = tuple(gid.split(":", 1))
                    else:
                        kv = (gid,)
                    exists, local = _local_row(conn, t, where, kv)
                    if exists and (local is None or hlc > local):
                        conn.execute(f"DELETE FROM {t} WHERE {where}", kv)
                        _drop_vector(conn, t, kv[0])
                    _record_tombstone(conn, t, gid, hlc, c["origin"])
                    n += 1
                    continue
                # put
                row = dict(c["row"])
                if t not in columns:
                    columns[t] = _table_columns(conn, t)
                _require_known_columns(row, t, columns[t])
                keyvals = keyfn(row)
                gid = ":".join(str(v) for v in keyvals)
                if _has_newer_tombstone(conn, t, gid, hlc):
                    continue  # deleted later than this write — stay deleted
                exists, local = _local_row(conn, t, where, keyvals)
                if exists and local is not None and hlc <= local:
                    continue  # local copy is newer-or-equal
                # Column names spliced into SQL are the table's own, in the
                # table's own spelling; the changeset only selects among them.
                cols = [name for name in sorted(columns[t]) if name in row]
                if not exists:
                    # OR REPLACE resolves a clash on a secondary UNIQUE key the
                    # way the merge always has; the primary key is free here.
                    conn.execute(
                        f"INSERT OR REPLACE INTO {t} ({','.join(cols)}) "
                        f"VALUES ({','.join('?' for _ in cols)})",
                        [row[k] for k in cols],
                    )
                    n += 1
                    continue
                key_cols = set(_COMPOSITE[t]) if t in _COMPOSITE else {_PK[t]}
                assignments = [f"{k}=?" for k in cols if k not in key_cols]
                values = [row[k] for k in cols if k not in key_cols]
                # embedding/embed_backend are never shipped. Leave them alone
                # while the source text is unchanged; drop the tag (and the
                # base BLOB) when it changes, so the old vector is not used.
                etext = _EMBED_TEXT_COL.get(t)
                text_changed = False
                if etext is not None and etext in row:
                    current = conn.execute(
                        f"SELECT {etext} FROM {t} WHERE {where}", keyvals
                    ).fetchone()
                    text_changed = current[0] != row[etext]
                if text_changed:
                    assignments += ["embedding=NULL", "embed_backend=NULL"]
                if assignments:
                    conn.execute(
                        f"UPDATE OR REPLACE {t} SET {','.join(assignments)} "
                        f"WHERE {where}",
                        [*values, *keyvals],
                    )
                if text_changed:
                    _drop_vector(conn, t, keyvals[0])
                n += 1
            # Absorb the highest HLC just received so the next local write is
            # stamped from a clock that dominates it (LWW would otherwise drop
            # the local edit). Same transaction → atomic with the rows.
            if max_hlc:
                sync_identity.hlc_absorb(conn, max_hlc)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
    return n


def rebuild_derived(conn: sqlite3.Connection) -> None:
    """One bounded step of local vector maintenance after a merge.

    The merge itself keeps the full-text indexes right (rows are updated in
    place, so their triggers fire); nothing is rebuilt here. What a merge
    leaves behind is rows without a local vector, and those are embedded in
    bounded slices: this call does one, vector maintenance does the rest.

    Under applying_guard, so the derived writes are not captured as local
    edits."""
    from .. import vector_maintenance

    with applying_guard(conn):
        try:
            vector_maintenance.run_tick(conn, embed_budget=_SYNC_EMBED_PUSH_BUDGET)
        except Exception:
            logger.debug("post-merge vector maintenance failed", exc_info=True)
        conn.commit()


def sync_pair(a: sqlite3.Connection, b: sqlite3.Connection) -> tuple[int, int]:
    """Full bidirectional reconcile between two local connections. Returns
    (applied_into_a, applied_into_b). Convergent + idempotent."""
    vv_a, vv_b = version_vector(a), version_vector(b)
    into_a = apply_changes(a, collect_changes(b, vv_a))
    into_b = apply_changes(b, collect_changes(a, vv_b))
    rebuild_derived(a)
    rebuild_derived(b)
    return into_a, into_b


# Wire helpers: changesets are plain dicts, so JSON is enough.
def dumps(obj) -> str:
    return json.dumps(obj, separators=(",", ":"))


def loads(s: str):
    return json.loads(s)
