"""Cost and consistency of one reconcile: what is read, what is written, and
what happens when the network does not cooperate."""
from __future__ import annotations

import logging
import sqlite3
import threading
import urllib.error
from http.server import ThreadingHTTPServer

import pytest

from tests.test_sync_protocol import _add_thread, _build_db, _open, _questions


def _pair(fresh_mp, tmp_path):
    from threadkeeper.sync import migrate
    db = fresh_mp["db"]
    a = _build_db(db, migrate, tmp_path / "A.sqlite")
    b = _build_db(db, migrate, tmp_path / "B.sqlite")
    return a, b


def _plan(conn, sql, params=()):
    return " | ".join(r[-1] for r in conn.execute("EXPLAIN QUERY PLAN " + sql, params))


def _content(conn):
    """Replicated content of a store, independent of rowids and local vectors."""
    out = {}
    for table, key in (("threads", "id"), ("notes", "id"), ("dialog_messages", "uuid")):
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")
                if r[1] not in ("embedding", "embed_backend")]
        out[table] = sorted(
            tuple(row) for row in conn.execute(
                f"SELECT {','.join(cols)} FROM {table} ORDER BY {key}"))
    out["deleted"] = sorted(tuple(r) for r in conn.execute(
        "SELECT tbl,gid,hlc,origin_node FROM sync_oplog WHERE op='del'"))
    return out


# ── reading only what the peer lacks ────────────────────────────────────────

def test_changes_and_version_vector_are_read_through_the_origin_indexes(
    fresh_mp, tmp_path,
):
    a, _b = _pair(fresh_mp, tmp_path)
    conn = _open(a)
    try:
        for table in ("dialog_messages", "notes", "threads"):
            index = f"idx_{table}_origin_hlc"
            assert index in _plan(
                conn, f"SELECT * FROM {table} WHERE origin_node=? AND hlc>? "
                      "ORDER BY hlc", ("N", ""))
            assert index in _plan(
                conn, f"SELECT MAX(hlc) FROM {table} WHERE origin_node=?", ("N",))
            assert index in _plan(
                conn, f"SELECT MIN(origin_node) FROM {table} "
                      "WHERE origin_node IS NOT NULL")
            assert index in _plan(
                conn, f"SELECT MIN(origin_node) FROM {table} "
                      "WHERE origin_node > ?", ("N",))
        assert "idx_sync_oplog_origin" in _plan(
            conn, "SELECT tbl,gid,hlc FROM sync_oplog WHERE op='del' "
                  "AND origin_node=? AND hlc>? ORDER BY hlc", ("N", ""))
    finally:
        conn.close()


def test_origin_indexes_stay_empty_on_a_store_that_does_not_replicate(fresh_mp):
    conn = fresh_mp["db"].get_db()
    try:
        conn.execute(
            "INSERT INTO threads(id,question,state,opened_at,last_touched_at) "
            "VALUES('t1','q','active',1,1)")
        conn.commit()
        sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE name='idx_threads_origin_hlc'"
        ).fetchone()[0]
        assert "WHERE origin_node IS NOT NULL" in sql
        assert conn.execute(
            "SELECT COUNT(*) FROM threads WHERE origin_node IS NOT NULL"
        ).fetchone()[0] == 0
    finally:
        conn.close()


def test_peer_gets_exactly_what_it_lacks(fresh_mp, tmp_path):
    """Unknown origin: everything. Known origin: strictly newer only. Rows
    without an HLC: never. Deletes travel too. A malformed vector is ignored."""
    from threadkeeper.helpers import gen_global_id
    from threadkeeper.sync import protocol
    from threadkeeper.sync.capture import applying_guard

    a, _b = _pair(fresh_mp, tmp_path)
    conn = _open(a)
    try:
        first = _add_thread(conn, gen_global_id, "first")
        second = _add_thread(conn, gen_global_id, "second")
        gone = _add_thread(conn, gen_global_id, "gone")
        conn.execute("DELETE FROM threads WHERE id=?", (gone,))
        with applying_guard(conn):  # a row that carries no HLC yet
            conn.execute(
                "INSERT INTO threads(id,question,state,opened_at,last_touched_at,"
                "origin_node) VALUES('nohlc','x','active',1,1,'Nother')")
        conn.commit()
        node, first_hlc = conn.execute(
            "SELECT origin_node, hlc FROM threads WHERE id=?", (first,)).fetchone()

        def _ids(vv):
            return {(c["op"], c.get("gid") or c["row"]["id"])
                    for c in protocol.collect_changes(conn, vv)
                    if c["tbl"] == "threads"}

        everything = {("put", first), ("put", second), ("del", gone)}
        assert _ids({}) == everything
        assert _ids({"Nsomeone-else": "9"}) == everything
        assert _ids({node: first_hlc}) == {("put", second), ("del", gone)}
        assert _ids({node: "9"}) == set()
        for malformed in (None, [], "x", {node: None}, {node: 7}):
            assert _ids(malformed) == everything
        assert protocol.version_vector(conn)[node] == conn.execute(
            "SELECT MAX(hlc) FROM sync_oplog WHERE op='del'").fetchone()[0]
    finally:
        conn.close()


def test_writes_landing_while_a_changeset_is_read_are_not_lost(
    fresh_mp, tmp_path, monkeypatch,
):
    """Two edits of one origin arrive while a changeset is being read: the
    first into a table already read, the second into one not read yet. Both
    must be in this changeset or neither — never the later one alone, because
    the peer would then consider the origin known past the earlier one."""
    from threadkeeper.helpers import gen_global_id
    from threadkeeper.sync import protocol

    a, b = _pair(fresh_mp, tmp_path)
    reader, peer = _open(a), _open(b)
    try:
        tid = _add_thread(reader, gen_global_id, "existing")
        late = {}
        original = protocol._origins

        def origins(conn, table, where=""):
            if table == "notes" and not late:
                writer = sqlite3.connect(str(a))
                try:
                    late["thread"] = _add_thread(writer, gen_global_id, "late thread")
                    late["note"] = gen_global_id("")
                    writer.execute(
                        "INSERT INTO notes(id,thread_id,content,kind,created_at) "
                        "VALUES(?,?,?,?,?)", (late["note"], tid, "late note", "move", 1))
                    writer.commit()
                finally:
                    writer.close()
            return original(conn, table, where)

        monkeypatch.setattr(protocol, "_origins", origins)
        vv, changes = protocol.exchange_snapshot(reader, {})
        assert late, "the concurrent writes did not happen"
        sent = {c["row"].get("id") for c in changes if c["op"] == "put"}
        assert late["note"] not in sent and late["thread"] not in sent
        node = reader.execute(
            "SELECT origin_node, hlc FROM threads WHERE id=?", (late["thread"],)
        ).fetchone()
        assert vv[node[0]] < node[1], "the vector claims rows that were not sent"
        assert not reader.in_transaction

        monkeypatch.setattr(protocol, "_origins", original)
        protocol.apply_changes(peer, changes)
        protocol.apply_changes(
            peer, protocol.collect_changes(reader, protocol.version_vector(peer)))
        assert _content(peer) == _content(reader)
    finally:
        reader.close(); peer.close()


# ── over HTTP ───────────────────────────────────────────────────────────────

@pytest.fixture
def two_nodes(fresh_mp, tmp_path, monkeypatch):
    """Server = the fixture store, client = a second store, joined over a
    loopback HTTP listener. Yields (server_path, client_path, requests)."""
    from threadkeeper.sync import daemon, migrate, server as sync_server

    db = fresh_mp["db"]
    client_path = _build_db(db, migrate, tmp_path / "client.sqlite")
    db.bootstrap_db(force=True)
    db.get_db().close()
    assert migrate.apply(db.DB_PATH, do_apply=True) == 0

    monkeypatch.setattr(sync_server, "SYNC_TOKEN", "s3cret")
    monkeypatch.setattr(daemon, "SYNC_TOKEN", "s3cret")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), sync_server._Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    peer = f"http://127.0.0.1:{httpd.server_address[1]}"

    def client_db():
        conn = sqlite3.connect(str(client_path), timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    requests = []
    real_post = daemon._post

    def counting_post(url, obj, timeout=None):
        requests.append(url.rsplit("/", 1)[-1])
        return real_post(url, obj, timeout)

    monkeypatch.setattr(daemon, "get_db", client_db)
    monkeypatch.setattr(daemon, "_post", counting_post)
    monkeypatch.setattr(daemon, "peers", lambda: [peer])
    monkeypatch.setattr(daemon, "_peer_failures", {})
    try:
        yield db.DB_PATH, client_path, requests
    finally:
        httpd.shutdown()


def _data_version(path):
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute("PRAGMA data_version").fetchone()[0], conn
    except Exception:
        conn.close()
        raise


def test_two_way_reconcile_converges_and_an_idle_one_writes_nothing(two_nodes):
    from threadkeeper.helpers import gen_global_id
    from threadkeeper.sync import daemon

    server_path, client_path, requests = two_nodes
    server, client = _open(server_path), _open(client_path)
    try:
        doomed = _add_thread(server, gen_global_id, "deleted on the server")
        _add_thread(server, gen_global_id, "from the server")
        _add_thread(client, gen_global_id, "from the client")
        assert daemon.sync_with_peer(daemon.peers()[0])[0] >= 2
        server.execute("DELETE FROM threads WHERE id=?", (doomed,))
        server.commit()
        daemon.sync_with_peer(daemon.peers()[0])
        assert _questions(server) == _questions(client) == {
            "from the server", "from the client"}
        assert _content(server) == _content(client)

        # Nothing left to exchange: one request, no push, no write anywhere.
        del requests[:]
        before = [(_data_version(p)) for p in (server_path, client_path)]
        assert daemon.sync_with_peer(daemon.peers()[0]) == (0, 0)
        assert requests == ["pull"]
        for version, watcher in before:
            try:
                assert watcher.execute("PRAGMA data_version").fetchone()[0] == version
            finally:
                watcher.close()
    finally:
        server.close(); client.close()


def _queue_notes(path, count):
    from threadkeeper.sync.capture import applying_guard
    conn = sqlite3.connect(str(path))
    try:
        with applying_guard(conn):
            conn.executemany(
                "INSERT INTO notes(id,content,kind,created_at) VALUES(?,?,?,?)",
                [(f"queued{i:04d}", f"queued text {i}", "move", 1) for i in range(count)])
        conn.commit()
    finally:
        conn.close()


def _queued(path):
    conn = sqlite3.connect(str(path))
    try:
        return conn.execute(
            "SELECT COUNT(*) FROM notes WHERE embed_backend IS NULL").fetchone()[0]
    finally:
        conn.close()


def _client_embeds(fresh_mp, monkeypatch, client_path):
    """Give the client store a stub encoder and a plain (non-contextual)
    generation, so draining its queue needs no model."""
    import numpy as np
    from threadkeeper import embeddings

    monkeypatch.setattr(fresh_mp["config"], "SEMANTIC_AVAILABLE", True)
    monkeypatch.setattr(
        embeddings, "encode_many",
        lambda texts: np.zeros((len(texts), fresh_mp["config"].EMBED_DIM), dtype="float32"))
    conn = sqlite3.connect(str(client_path))
    try:
        conn.execute(
            "UPDATE embedding_generation_state SET active_generation=?, state='ready' "
            "WHERE id=1", (embeddings.embedding_fingerprint(contextual=False),))
        conn.commit()
    finally:
        conn.close()


def test_queue_is_worked_down_while_the_peer_is_unreachable(
    fresh_mp, two_nodes, monkeypatch,
):
    """No ingester, the peer is down: the reconcile tick alone must still
    empty a queue larger than one tick's budget."""
    from threadkeeper.sync import daemon

    _server_path, client_path, _requests = two_nodes
    _client_embeds(fresh_mp, monkeypatch, client_path)
    monkeypatch.setattr(daemon, "peers", lambda: ["http://127.0.0.1:1"])
    _queue_notes(client_path, 450)  # the tick embeds at most 200 rows

    remaining = [_queued(client_path)]
    for _ in range(6):
        result = daemon.sync_all()
        assert result == {"http://127.0.0.1:1": "err:URLError"}
        remaining.append(_queued(client_path))
        if remaining[-1] == 0:
            break
    assert remaining[0] == 450
    assert remaining[1] == 250, remaining
    assert remaining[-1] == 0, remaining


def test_queue_is_worked_down_when_the_peer_refuses_the_push(
    fresh_mp, two_nodes, monkeypatch,
):
    from threadkeeper.helpers import gen_global_id
    from threadkeeper.sync import daemon

    _server_path, client_path, requests = two_nodes
    _client_embeds(fresh_mp, monkeypatch, client_path)
    client = _open(client_path)
    _add_thread(client, gen_global_id, "needs a push")
    client.close()
    _queue_notes(client_path, 50)
    counting_post = daemon._post

    def refusing_post(url, obj, timeout=None):
        if url.endswith("/sync/push"):
            requests.append("push")
            raise urllib.error.HTTPError(url, 503, "busy", {}, None)
        return counting_post(url, obj, timeout)

    monkeypatch.setattr(daemon, "_post", refusing_post)
    result = daemon.sync_all()
    assert list(result.values()) == ["err:HTTPError"]
    assert requests == ["pull", "push"]
    assert _queued(client_path) == 0


def test_a_stalled_sync_is_reported_once_and_its_recovery_once(
    two_nodes, monkeypatch, caplog,
):
    from threadkeeper.sync import daemon

    working = daemon.peers()
    monkeypatch.setattr(daemon, "peers", lambda: ["http://127.0.0.1:1"])
    with caplog.at_level(logging.WARNING, logger="threadkeeper.sync.daemon"):
        for _ in range(4):
            daemon.sync_all()
        failures = [r for r in caplog.records if "failed" in r.getMessage()]
        assert len(failures) == 1
        assert "127.0.0.1:1" in failures[0].getMessage()

        # the same failure is repeated once the quiet period is over
        kind, _when = daemon._peer_failures["http://127.0.0.1:1"]
        daemon._peer_failures["http://127.0.0.1:1"] = (kind, -10_000.0)
        daemon.sync_all()
        assert len([r for r in caplog.records if "failed" in r.getMessage()]) == 2

        # recovery of that peer is said once
        daemon._peer_failures[working[0]] = ("URLError: down", 0.0)
        monkeypatch.setattr(daemon, "peers", lambda: working)
        daemon.sync_all()
        daemon.sync_all()
        assert len([r for r in caplog.records if "works again" in r.getMessage()]) == 1


def test_client_timeout_comes_from_settings(fresh_mp, monkeypatch):
    import importlib
    import sys

    from threadkeeper.sync import daemon

    assert daemon.SYNC_TIMEOUT_S == 30.0
    seen = {}

    class _Reply:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return b"{}"

    def fake_urlopen(request, timeout=None):
        seen["timeout"] = timeout
        return _Reply()

    monkeypatch.setattr(daemon.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(daemon, "SYNC_TIMEOUT_S", 240.0)
    daemon._post("http://127.0.0.1:9/sync/pull", {})
    assert seen["timeout"] == 240.0

    monkeypatch.setenv("THREADKEEPER_SYNC_TIMEOUT_S", "900")
    for name in [m for m in list(sys.modules) if m.startswith("threadkeeper")]:
        del sys.modules[name]
    assert importlib.import_module("threadkeeper.config").SYNC_TIMEOUT_S == 900.0
