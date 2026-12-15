"""Bounded vector maintenance: indexed queue, resumable recovery scan, vec0
mirror that steps over rejected BLOBs, and the offline command.

The properties under test are the ones that keep a tick cheap on a large
store and the result correct under concurrency:

- an empty queue is answered from a partial index, not a table scan;
- a tagged row whose vector is gone is requeued by a scan that advances by
  rows examined, and is restored without touching origin/hlc/oplog;
- a vector computed from text that changed meanwhile is never stored;
- a slice made only of BLOBs vec0 rejects does not hide the valid rows after it;
- the offline command works on the named file only and never uses the network.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest


def _stub_encoder(pkg, monkeypatch, seen=None, hook=None):
    import numpy as np
    from threadkeeper import embeddings

    def encode(texts):
        if seen is not None:
            seen.extend(texts)
        if hook is not None:
            hook()
        return np.zeros((len(texts), pkg["config"].EMBED_DIM), dtype="float32")

    monkeypatch.setattr(embeddings, "encode_many", encode)
    monkeypatch.setattr(pkg["config"], "SEMANTIC_AVAILABLE", True)


def _migrated(pkg, monkeypatch, *, contextual=False):
    """The fixture DB after the re-id migration, opened with sqlite-vec."""
    from threadkeeper import embeddings
    from threadkeeper.sync import migrate

    db = pkg["db"]
    db.get_db().close()
    assert migrate.apply(db.DB_PATH, do_apply=True) == 0
    conn = db.get_db()
    if not db.vec_available():
        conn.close()
        pytest.skip("sqlite-vec extension not available in this environment")
    if not contextual:
        conn.execute(
            "UPDATE embedding_generation_state SET active_generation=?, "
            "state='ready' WHERE id=1",
            (embeddings.embedding_fingerprint(contextual=False),),
        )
        conn.commit()
    _stub_encoder(pkg, monkeypatch)
    return conn


def _add_note(conn, note_id, content, *, embedding=None, backend=None):
    conn.execute(
        "INSERT INTO notes(id,content,kind,created_at,embedding,embed_backend) "
        "VALUES(?,?,?,?,?,?)",
        (note_id, content, "move", 1, embedding, backend),
    )
    conn.commit()


def _add_dialog(conn, uuid, content):
    conn.execute(
        "INSERT INTO dialog_messages(uuid,source,role,content,created_at) "
        "VALUES(?,?,?,?,?)", (uuid, "test", "user", content, 1),
    )
    conn.commit()


def _note_in_vec(conn, note_id) -> bool:
    return conn.execute(
        "SELECT 1 FROM notes_vec_map m JOIN notes_vec v ON v.rowid=m.rowid "
        "WHERE m.gid=?", (note_id,),
    ).fetchone() is not None


def _dialog_in_vec(conn, uuid) -> bool:
    return conn.execute(
        "SELECT 1 FROM dialog_vec_map m JOIN dialog_vec v ON v.rowid=m.rowid "
        "WHERE m.uuid=?", (uuid,),
    ).fetchone() is not None


def _drop_note_vector(conn, note_id):
    conn.execute(
        "DELETE FROM notes_vec WHERE rowid="
        "(SELECT rowid FROM notes_vec_map WHERE gid=?)", (note_id,),
    )
    conn.commit()


# ── queue ────────────────────────────────────────────────────────────────────

def test_queue_lookup_uses_the_partial_index(fresh_mp, monkeypatch):
    conn = _migrated(fresh_mp, monkeypatch)
    try:
        for table, text_col, index in (
            ("notes", "content", "idx_notes_embed_pending"),
            ("dialog_messages", "content", "idx_dialog_embed_pending"),
            ("concepts", "description", "idx_concepts_embed_pending"),
        ):
            plan = " ".join(str(r[3]) for r in conn.execute(
                f"EXPLAIN QUERY PLAN SELECT e.rowid FROM {table} e "
                f"WHERE e.embed_backend IS NULL AND e.{text_col} IS NOT NULL "
                "LIMIT 100"
            ).fetchall())
            assert index in plan, (table, plan)
    finally:
        conn.close()


def test_queue_is_drained_and_tick_is_idempotent(fresh_mp, monkeypatch):
    from threadkeeper import vector_maintenance as vm

    conn = _migrated(fresh_mp, monkeypatch)
    try:
        _add_note(conn, "n1", "first note")
        _add_dialog(conn, "d1", "first message")
        first = vm.run_tick(conn)
        assert first.embedded == 2
        assert _note_in_vec(conn, "n1") and _dialog_in_vec(conn, "d1")
        assert vm.pending_embeddings(conn) == 0
        assert vm.run_tick(conn).embedded == 0
    finally:
        conn.close()


def test_concepts_are_embedded_under_a_contextual_generation(fresh_mp, monkeypatch):
    """The contextual pass handles note/dialog documents only; concepts keep
    their vector in the base row and must still be served."""
    from threadkeeper import ingest, vector_maintenance as vm

    conn = _migrated(fresh_mp, monkeypatch, contextual=True)
    try:
        conn.execute(
            "INSERT INTO concepts(id,description,registered_at) VALUES(?,?,?)",
            ("c1", "a concept that arrived from a peer", 1),
        )
        conn.commit()
        assert vm.pending_embeddings(conn) == 1
        assert ingest._backfill_background_embeddings(conn, max_rows=10) == 1
        row = conn.execute(
            "SELECT embedding, embed_backend FROM concepts WHERE id='c1'"
        ).fetchone()
        assert row[0] is not None and row[1] is not None
        assert vm.pending_embeddings(conn) == 0
    finally:
        conn.close()


# ── concurrent text change ───────────────────────────────────────────────────

def test_vector_of_changed_text_is_not_stored(fresh_mp, monkeypatch):
    """A second connection edits the note between the read and the write. The
    vector of the old text must not be stored and the row must stay queued."""
    from threadkeeper import ingest

    conn = _migrated(fresh_mp, monkeypatch)
    try:
        _add_note(conn, "n1", "old text")
        seen: list[str] = []
        fired = []

        def edit_concurrently():
            if fired:
                return
            fired.append(True)
            other = sqlite3.connect(str(fresh_mp["db"].DB_PATH))
            try:
                other.execute("UPDATE notes SET content='new text' WHERE id='n1'")
                other.commit()
            finally:
                other.close()

        _stub_encoder(fresh_mp, monkeypatch, seen=seen, hook=edit_concurrently)
        assert ingest._backfill_background_embeddings(conn, max_rows=10) == 0
        row = conn.execute(
            "SELECT embedding, embed_backend FROM notes WHERE id='n1'"
        ).fetchone()
        assert row[0] is None and row[1] is None, "stale vector was stored"
        assert not _note_in_vec(conn, "n1")

        seen.clear()
        assert ingest._backfill_background_embeddings(conn, max_rows=10) == 1
        assert "new text" in seen and "old text" not in seen
        assert _note_in_vec(conn, "n1")
    finally:
        conn.close()


def test_contextual_vector_of_changed_text_is_not_stored(fresh_mp, monkeypatch):
    from threadkeeper import embeddings, ingest

    conn = _migrated(fresh_mp, monkeypatch, contextual=True)
    try:
        _add_note(conn, "n1", "old text")
        fired = []

        def edit_concurrently():
            if fired:
                return
            fired.append(True)
            other = sqlite3.connect(str(fresh_mp["db"].DB_PATH))
            try:
                other.execute("UPDATE notes SET content='new text' WHERE id='n1'")
                other.commit()
            finally:
                other.close()

        _stub_encoder(fresh_mp, monkeypatch, hook=edit_concurrently)
        generation = embeddings.embedding_fingerprint()
        assert ingest._backfill_background_embeddings(conn, max_rows=10) == 0
        assert conn.execute(
            "SELECT 1 FROM embedding_generation_vectors WHERE generation=? "
            "AND memory_kind='note' AND memory_id='n1'", (generation,),
        ).fetchone() is None, "stale generation vector was stored"
        assert conn.execute(
            "SELECT dirty FROM retrieval_documents WHERE memory_kind='note' "
            "AND memory_id='n1'"
        ).fetchone()[0] == 1

        assert ingest._backfill_background_embeddings(conn, max_rows=10) == 1
        assert conn.execute(
            "SELECT dirty FROM retrieval_documents WHERE memory_kind='note' "
            "AND memory_id='n1'"
        ).fetchone()[0] == 0
    finally:
        conn.close()


# ── recovery scan ────────────────────────────────────────────────────────────

def test_lost_vector_is_requeued_and_restored_without_sync_writes(
    fresh_mp, monkeypatch,
):
    from threadkeeper import vector_maintenance as vm

    conn = _migrated(fresh_mp, monkeypatch)
    try:
        _add_note(conn, "n1", "a note whose vector will be lost")
        now = time.time()
        assert vm.run_tick(conn, now=now).embedded == 1
        stamp = conn.execute(
            "SELECT origin_node, hlc FROM notes WHERE id='n1'"
        ).fetchone()
        oplog = conn.execute("SELECT COUNT(*) FROM sync_oplog").fetchone()[0]

        _drop_note_vector(conn, "n1")
        assert not _note_in_vec(conn, "n1")

        # The first tick finished a full scan, so the scan is resting.
        resting = vm.run_tick(conn, now=now + 1)
        assert resting.scanned == 0 and resting.requeued == 0

        later = now + vm.RECOVERY_REST_S + 1
        found = vm.run_tick(conn, now=later)
        assert found.requeued == 1
        assert vm.run_tick(conn, now=later).embedded == 1
        assert _note_in_vec(conn, "n1")

        assert tuple(conn.execute(
            "SELECT origin_node, hlc FROM notes WHERE id='n1'"
        ).fetchone()) == tuple(stamp)
        assert conn.execute(
            "SELECT COUNT(*) FROM sync_oplog"
        ).fetchone()[0] == oplog
    finally:
        conn.close()


def test_recovery_scan_advances_by_rows_examined(fresh_mp, monkeypatch):
    """Slices with nothing to requeue still move the position forward, so the
    one lost vector at the end of the table is reached."""
    from threadkeeper import vector_maintenance as vm

    conn = _migrated(fresh_mp, monkeypatch)
    try:
        for i in range(7):
            _add_note(conn, f"n{i}", f"note number {i}")
        vm.drain_queue(conn)
        _drop_note_vector(conn, "n6")
        total_rows = sum(
            conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            for t in ("notes", "dialog_messages", "concepts")
        )

        position: dict = {}
        scanned = requeued = slices = 0
        finished = False
        while not finished:
            did, found, position, finished = vm._recover_step(conn, 2, position)
            assert did <= 2
            scanned += did
            requeued += found
            slices += 1
            assert slices < 50, "scan did not terminate"
        assert scanned == total_rows
        assert requeued == 1
        assert slices >= 4  # 7 notes in slices of 2
        assert conn.execute(
            "SELECT embed_backend FROM notes WHERE id='n6'"
        ).fetchone()[0] is None
    finally:
        conn.close()


def test_unreadable_vec_store_is_skipped_not_requeued(fresh_mp, monkeypatch):
    """A connection without sqlite-vec cannot tell whether vec0 holds a
    vector; it must not conclude that every vector is lost."""
    from threadkeeper import vector_maintenance as vm

    conn = _migrated(fresh_mp, monkeypatch)
    try:
        _add_note(conn, "n1", "kept in vec0")
        vm.drain_queue(conn)
        assert _note_in_vec(conn, "n1")
    finally:
        conn.close()
    raw = sqlite3.connect(str(fresh_mp["db"].DB_PATH))
    try:
        _scanned, requeued, _pos, finished = vm._recover_step(raw, 1000, {})
        assert finished and requeued == 0
        assert raw.execute(
            "SELECT embed_backend FROM notes WHERE id='n1'"
        ).fetchone()[0] is not None
    finally:
        raw.close()


# ── vec0 mirror ──────────────────────────────────────────────────────────────

def _seed_rejected_then_valid(pkg, conn):
    dim = pkg["config"].EMBED_DIM
    bad = b"\x00" * 8                 # wrong dimension: vec0 refuses it
    good = b"\x00" * (dim * 4)
    for i in range(3):
        _add_note(conn, f"a{i}", f"rejected {i}", embedding=bad, backend="x")
    for i in range(2):
        _add_note(conn, f"b{i}", f"valid {i}", embedding=good, backend="x")


def test_mirror_steps_over_a_slice_of_rejected_blobs(fresh_mp, monkeypatch):
    from threadkeeper import ingest, vector_maintenance as vm

    conn = _migrated(fresh_mp, monkeypatch)
    try:
        _seed_rejected_then_valid(fresh_mp, conn)
        # The first slice holds only rejected BLOBs: nothing is written ...
        assert ingest._backfill_vec_tables(conn, batch=2) == (0, 0)
        # ... yet the bounded tick keeps its place and reaches the valid rows.
        mirrored = sum(vm._vec_move_tick(conn, 2) for _ in range(3))
        assert mirrored == 2
        assert _note_in_vec(conn, "b0") and _note_in_vec(conn, "b1")
        assert not _note_in_vec(conn, "a0")
        # A full walk reports what vec0 refused instead of looping on it.
        assert ingest._vec_move_all(conn, batch=2) == (0, 3)
    finally:
        conn.close()


def test_full_walk_reaches_valid_rows_behind_rejected_ones(fresh_mp, monkeypatch):
    from threadkeeper import ingest

    conn = _migrated(fresh_mp, monkeypatch)
    try:
        _seed_rejected_then_valid(fresh_mp, conn)
        assert ingest._vec_move_all(conn, batch=2) == (2, 3)
        assert _note_in_vec(conn, "b0") and _note_in_vec(conn, "b1")
    finally:
        conn.close()


def test_idle_mirror_writes_no_state(fresh_mp, monkeypatch):
    from threadkeeper import vector_maintenance as vm

    conn = _migrated(fresh_mp, monkeypatch)
    try:
        assert vm._vec_move_tick(conn, 500) == 0
        assert conn.execute(
            f"SELECT COUNT(*) FROM {vm.STATE_TABLE} WHERE name='vec_move'"
        ).fetchone()[0] == 0
    finally:
        conn.close()


# ── run to the end ───────────────────────────────────────────────────────────

def test_run_to_completion_reports_rows_it_cannot_embed(fresh_mp, monkeypatch):
    from threadkeeper import embeddings, vector_maintenance as vm

    conn = _migrated(fresh_mp, monkeypatch)
    try:
        _add_note(conn, "n1", "cannot be embedded")
        monkeypatch.setattr(embeddings, "encode_many", lambda texts: None)
        result = vm.run_to_completion(conn)
        assert result.embedded == 0 and result.pending == 1
    finally:
        conn.close()


def test_queue_larger_than_one_batch_is_drained_without_the_ingester(
    fresh_mp, monkeypatch,
):
    """No daemon runs in this fixture: draining to the end is what the offline
    command does after a one-off reconcile."""
    from threadkeeper import vector_maintenance as vm

    conn = _migrated(fresh_mp, monkeypatch)
    try:
        for i in range(5):
            _add_dialog(conn, f"d{i}", f"message {i}")
        assert vm.pending_embeddings(conn) == 5
        assert vm.drain_queue(conn, batch=2) == 5
        assert vm.pending_embeddings(conn) == 0
        assert all(_dialog_in_vec(conn, f"d{i}") for i in range(5))
    finally:
        conn.close()


# ── offline command ──────────────────────────────────────────────────────────

_NETWORK_GUARD = '''
import os, socket

def _refuse(*args, **kwargs):
    with open(os.environ["TK_TEST_NETWORK_MARKER"], "a") as fh:
        fh.write("network attempt\\n")
    raise OSError("network is disabled in this test")

socket.socket.connect = _refuse
socket.socket.connect_ex = _refuse
socket.create_connection = _refuse
socket.getaddrinfo = _refuse
'''


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _offline_env(tmp_path: Path) -> tuple[dict, Path]:
    guard_dir = tmp_path / "guard"
    guard_dir.mkdir()
    (guard_dir / "sitecustomize.py").write_text(_NETWORK_GUARD)
    marker = tmp_path / "network-attempts"
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(guard_dir), str(Path(__file__).resolve().parent.parent)]
        + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else [])
    )
    env["TK_TEST_NETWORK_MARKER"] = str(marker)
    empty_cache = tmp_path / "empty-model-cache"
    empty_cache.mkdir()
    env["THREADKEEPER_EMBED_CACHE_DIR"] = str(empty_cache)
    return env, marker


def _run_offline(env: dict, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "threadkeeper.vector_maintenance", *args],
        env=env, capture_output=True, text=True, timeout=300,
    )


def test_offline_command_uses_only_the_named_file_and_no_network(
    fresh_mp, tmp_path,
):
    db = fresh_mp["db"]
    conn = db.get_db()
    conn.execute(
        "INSERT INTO notes(content,kind,created_at) VALUES(?,?,?)",
        ("queued for embedding", "move", 1),
    )
    conn.commit()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()

    chosen = Path(db.DB_PATH)
    other = tmp_path / "other.sqlite"
    src = sqlite3.connect(str(chosen))
    dst = sqlite3.connect(str(other))
    try:
        src.backup(dst)
    finally:
        src.close()
        dst.close()
    other_before = _digest(other)

    env, marker = _offline_env(tmp_path)
    proc = _run_offline(env, "--db", str(chosen), "--json")

    # A row is queued and the model cache is empty: a reported failure, with
    # no attempt to download and no change to the database that was not named.
    assert proc.returncode == 3, (proc.returncode, proc.stdout, proc.stderr)
    assert json.loads(proc.stdout.strip().splitlines()[-1])["ok"] is False
    assert not marker.exists(), marker.read_text()
    assert _digest(other) == other_before
    check = sqlite3.connect(str(chosen))
    try:
        assert check.execute(
            "SELECT COUNT(*) FROM notes WHERE content='queued for embedding'"
        ).fetchone()[0] == 1
    finally:
        check.close()


def test_offline_command_succeeds_when_nothing_is_queued(fresh_mp, tmp_path):
    db = fresh_mp["db"]
    db.get_db().close()
    env, marker = _offline_env(tmp_path)
    proc = _run_offline(env, "--db", str(db.DB_PATH), "--json")
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    report = json.loads(proc.stdout.strip().splitlines()[-1])
    assert report["ok"] is True and report["pending"] == 0
    assert not marker.exists()


def test_offline_command_refuses_a_missing_file(fresh_mp, tmp_path):
    env, _marker = _offline_env(tmp_path)
    missing = tmp_path / "nope.sqlite"
    proc = _run_offline(env, "--db", str(missing))
    assert proc.returncode == 2
    assert not missing.exists(), "the command must not create a database"
