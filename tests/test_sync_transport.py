"""Step 5: HTTP transport — auth, routing, and JSON round-trip of the pull
endpoint against a live localhost server. End-to-end two-machine convergence is
a live-smoke step (docs/sync.md); the merge itself is covered by
test_sync_protocol."""
from __future__ import annotations

import http.client
import json
import socket
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer


def _serve(handler_mod):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler_mod._Handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, httpd.server_address[1]


def _post(port, path, obj, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(obj).encode(), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode())


def test_pull_requires_token_and_returns_changeset(fresh_mp, monkeypatch):
    from threadkeeper.sync import migrate, server as sync_server
    db = fresh_mp["db"]
    db.get_db().close()
    assert migrate.apply(db.DB_PATH, do_apply=True) == 0

    monkeypatch.setattr(sync_server, "SYNC_TOKEN", "s3cret")
    httpd, port = _serve(sync_server)
    try:
        # no token → 401
        try:
            _post(port, "/sync/pull", {})
            assert False, "expected 401"
        except urllib.error.HTTPError as e:
            assert e.code == 401

        # valid token → 200 with a well-formed changeset
        out = _post(port, "/sync/pull", {"vv": {}}, token="s3cret")
        assert "vv" in out and "changes" in out
        assert isinstance(out["changes"], list)

        # push endpoint accepts an (empty) changeset
        out = _post(port, "/sync/push", {"changes": []}, token="s3cret")
        assert out.get("applied") == 0
    finally:
        httpd.shutdown()


def test_push_with_unknown_column_is_refused(fresh_mp, monkeypatch):
    from threadkeeper.sync import migrate, server as sync_server
    db = fresh_mp["db"]
    db.get_db().close()
    assert migrate.apply(db.DB_PATH, do_apply=True) == 0

    monkeypatch.setattr(sync_server, "SYNC_TOKEN", "s3cret")
    httpd, port = _serve(sync_server)
    change = {"tbl": "threads", "op": "put", "hlc": "9", "origin": "peer",
              "row": {"id": "Tinjected", "question) SELECT ?1, ?2 --": "x"}}
    try:
        try:
            _post(port, "/sync/push", {"changes": [change]}, token="s3cret")
            assert False, "expected 400"
        except urllib.error.HTTPError as e:
            assert e.code == 400
            assert json.loads(e.read().decode()) == {"error": "bad_changes"}
    finally:
        httpd.shutdown()


def _raw_post(port, headers, body=b""):
    """POST with headers sent exactly as given; return (status, json body)."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.putrequest("POST", "/sync/push")
        for name, value in headers.items():
            conn.putheader(name, value)
        conn.endheaders(body)
        response = conn.getresponse()
        return response.status, json.loads(response.read().decode() or "{}")
    finally:
        conn.close()


def _migrated_server(fresh_mp, monkeypatch):
    from threadkeeper.sync import migrate, server as sync_server
    db = fresh_mp["db"]
    db.get_db().close()
    assert migrate.apply(db.DB_PATH, do_apply=True) == 0
    monkeypatch.setattr(sync_server, "SYNC_TOKEN", "s3cret")
    return sync_server


def test_malformed_requests_get_an_answer_instead_of_a_crash(fresh_mp, monkeypatch):
    sync_server = _migrated_server(fresh_mp, monkeypatch)
    httpd, port = _serve(sync_server)
    auth = {"Authorization": "Bearer s3cret"}
    try:
        assert _raw_post(port, {**auth, "Content-Length": "-5"})[0] == 400
        assert _raw_post(port, {**auth, "Content-Length": "many"})[0] == 400
        assert _raw_post(port, {**auth, "Content-Length": "2"}, b"[]")[0] == 400
        not_a_change = json.dumps({"changes": ["nonsense"]}).encode()
        status, answer = _raw_post(
            port, {**auth, "Content-Length": str(len(not_a_change))}, not_a_change,
        )
        assert (status, answer) == (400, {"error": "bad_changes"})
        assert _raw_post(port, {"Authorization": "Bearer \xff\xfe", "Content-Length": "0"})[0] == 401
    finally:
        httpd.shutdown()


def test_a_silent_connection_is_dropped(fresh_mp, monkeypatch):
    sync_server = _migrated_server(fresh_mp, monkeypatch)
    assert sync_server._Handler.timeout is not None
    monkeypatch.setattr(sync_server._Handler, "timeout", 0.3)
    httpd, port = _serve(sync_server)
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as idle:
            assert idle.recv(1) == b""
    finally:
        httpd.shutdown()


def test_push_while_the_writer_is_busy_is_deferred_whole_and_retry_succeeds(
    fresh_mp, monkeypatch,
):
    """A push that cannot take the writer lock answers 503 at once instead of
    hanging, applies nothing, and the same push succeeds once the lock is
    free."""
    import sqlite3

    sync_server = _migrated_server(fresh_mp, monkeypatch)
    db = fresh_mp["db"]
    path = str(db.DB_PATH)

    def short_wait_db():
        conn = sqlite3.connect(path, timeout=0.2)
        conn.row_factory = sqlite3.Row
        return conn

    monkeypatch.setattr(sync_server, "get_db", short_wait_db)
    changes = [
        {"tbl": "threads", "op": "put", "hlc": f"9{i}", "origin": "Npeer",
         "row": {"id": f"Tbusy{i}", "question": f"q{i}", "state": "active",
                 "opened_at": 1, "last_touched_at": 1,
                 "hlc": f"9{i}", "origin_node": "Npeer"}}
        for i in range(3)
    ]
    httpd, port = _serve(sync_server)
    holder = sqlite3.connect(path)
    try:
        holder.execute("BEGIN IMMEDIATE")
        try:
            _post(port, "/sync/push", {"changes": changes}, token="s3cret")
            assert False, "expected 503"
        except urllib.error.HTTPError as e:
            assert e.code == 503
            assert e.headers.get("Retry-After")
            assert json.loads(e.read().decode()) == {"error": "busy"}
        holder.rollback()

        probe = sqlite3.connect(path)
        assert probe.execute(
            "SELECT COUNT(*) FROM threads WHERE id LIKE 'Tbusy%'").fetchone()[0] == 0
        probe.close()

        out = _post(port, "/sync/push", {"changes": changes}, token="s3cret")
        assert out == {"applied": 3}
    finally:
        holder.close()
        httpd.shutdown()
