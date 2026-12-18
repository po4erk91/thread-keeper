"""Learning loops work only on dialog this node ingested.

Dialog rows replicate between nodes; the "already reviewed" marks do not. The
node-local ingest journal (`threadkeeper/local_ingest.py`) records which rows
this node ingested itself, and the shadow reviewer, the extract daemon, the
dialectic miner and the dialectic validator read through it. These tests pin
the journal install, the per-loop positions and the validator's ownership
rules. No model is ever spawned.
"""
from __future__ import annotations

import re
import sqlite3
import time
from contextlib import contextmanager

import pytest


WANT = "You must always check the {} before every release, never skip or delay it."


def _insert(conn, uid, role, content, ts, session="real-sess"):
    conn.execute(
        "INSERT INTO dialog_messages (uuid, source, project, session_id, role, "
        "content, model, created_at) VALUES (?, 'claude-code', 'p1', ?, ?, ?, "
        "'test-model', ?)",
        (uid, session, role, content, ts),
    )
    conn.commit()


def _replica(conn, uid, role, content, ts, session="peer-sess"):
    """Insert a dialog row the way applying a peer's changeset does."""
    from threadkeeper.sync import capture
    with capture.applying_guard(conn):
        conn.execute(
            "INSERT INTO dialog_messages (uuid, source, project, session_id, "
            "role, content, model, created_at) VALUES (?, 'claude-code', 'p1', "
            "?, ?, ?, 'test-model', ?)",
            (uid, session, role, content, ts),
        )
    conn.commit()


def _journal(conn):
    return [r[0] for r in conn.execute(
        "SELECT uuid FROM dialog_local_ingest ORDER BY seq")]


def _seq(conn, uid):
    return conn.execute(
        "SELECT seq FROM dialog_local_ingest WHERE uuid=?", (uid,)).fetchone()[0]


def _positions(conn):
    return {r[0]: r[1] for r in conn.execute(
        "SELECT role, seq FROM learning_positions")}


def _uninstall(conn):
    """Put a database back to its pre-journal state."""
    from threadkeeper import local_ingest
    conn.execute(f"DROP TRIGGER IF EXISTS {local_ingest.TRIGGER}")
    conn.execute(f"DELETE FROM {local_ingest.JOURNAL}")
    conn.execute(f"DELETE FROM {local_ingest.POSITIONS}")
    conn.execute(
        "DELETE FROM vector_maintenance_state WHERE name='local_ingest_install'")
    conn.commit()


def _legacy_cursor(conn, kind, rowid):
    conn.execute(
        "INSERT INTO events (session_id, kind, target, summary, created_at) "
        "VALUES ('', ?, ?, 'legacy', ?)", (kind, str(rowid), int(time.time())))
    conn.commit()


@contextmanager
def _node(db, path):
    """Run the code under test against the database at `path`."""
    old = db.DB_PATH
    db.DB_PATH = path
    try:
        yield
    finally:
        db.DB_PATH = old


def _build_migrated(db, path):
    from threadkeeper.sync import migrate
    path.parent.mkdir(parents=True, exist_ok=True)
    old = db.DB_PATH
    db.DB_PATH = path
    db.bootstrap_db(force=True)
    try:
        db.get_db().close()
        assert migrate.apply(path, do_apply=True) == 0
    finally:
        db.DB_PATH = old
    return path


def _migrate_in_place(db):
    from threadkeeper.sync import migrate
    db.get_db().close()  # materialize the database file
    assert migrate.apply(db.DB_PATH, do_apply=True) == 0


def _modules():
    from threadkeeper import (
        dialectic_miner, dialectic_validator, extract_daemon, local_ingest,
        shadow_review,
    )
    return {
        "li": local_ingest, "shadow": shadow_review, "extract": extract_daemon,
        "miner": dialectic_miner, "validator": dialectic_validator,
    }


# ── install ────────────────────────────────────────────────────────────


def test_fresh_database_journals_local_inserts_in_order(fresh_mp):
    m = _modules()
    conn = fresh_mp["db"].get_db()
    assert m["li"].ready(conn)
    now = int(time.time())
    _insert(conn, "u1", "user", "first", now)
    _insert(conn, "u2", "user", "second", now - 5000)
    assert _journal(conn) == ["u1", "u2"]
    assert _positions(conn) == {
        "shadow_review": 0, "extract": 0, "dialectic_mine": 0}


def test_replicated_insert_is_not_journaled(fresh_mp):
    db = fresh_mp["db"]
    _migrate_in_place(db)
    conn = db.get_db()
    now = int(time.time())
    _replica(conn, "peer-1", "user", "from the other machine", now)
    _insert(conn, "own-1", "user", "typed here", now)
    assert _journal(conn) == ["own-1"]


def test_install_on_single_database_keeps_the_unprocessed_tail(fresh_mp):
    """Every existing row is local; each loop continues after its old cursor."""
    m = _modules()
    conn = fresh_mp["db"].get_db()
    now = int(time.time())
    _insert(conn, "u1", "user", WANT.format("migration"), now - 30)
    _insert(conn, "u2", "user", WANT.format("backup"), now - 20)
    first = conn.execute(
        "SELECT rowid FROM dialog_messages WHERE uuid='u1'").fetchone()[0]
    _uninstall(conn)
    for kind in ("shadow_review_pass", "extract_pass", "dialectic_mine_pass"):
        _legacy_cursor(conn, kind, first)

    assert m["li"].ensure(conn)

    assert _journal(conn) == ["u1", "u2"]
    at_u1 = _seq(conn, "u1")
    assert _positions(conn) == {
        "shadow_review": at_u1, "extract": at_u1, "dialectic_mine": at_u1}
    out = m["extract"].run_extract_pass(force=True)
    assert "scanned=1" in out
    assert [r[0] for r in conn.execute(
        "SELECT source_uuid FROM extract_candidates")] == ["u2"]
    assert "captured=1" in m["miner"].run_mine_pass(force=True)
    assert [r[0] for r in conn.execute(
        "SELECT dialog_uuid FROM dialectic_observations")] == ["u2"]
    dump, high_water, _, _ = m["shadow"]._collect_window(conn, at_u1)
    assert "backup" in dump and "migration" not in dump
    assert high_water == _seq(conn, "u2")


def test_install_uses_nearest_survivor_when_the_cursor_row_is_gone(fresh_mp):
    m = _modules()
    conn = fresh_mp["db"].get_db()
    now = int(time.time())
    for i in range(1, 5):
        _insert(conn, f"u{i}", "user", f"turn {i}", now - 100 + i)
    cursor = conn.execute(
        "SELECT rowid FROM dialog_messages WHERE uuid='u3'").fetchone()[0]
    _uninstall(conn)
    _legacy_cursor(conn, "dialectic_mine_pass", cursor)
    conn.execute("DELETE FROM dialog_messages WHERE uuid='u3'")
    conn.commit()

    assert m["li"].ensure(conn)

    seq_u2 = conn.execute(
        "SELECT seq FROM dialog_local_ingest WHERE uuid='u2'").fetchone()[0]
    assert _positions(conn)["dialectic_mine"] == seq_u2


def test_install_without_cursors_does_not_replay_history(fresh_mp):
    """Shadow review and extract start from their lookback window, as before;
    the miner starts from the beginning, as before."""
    m = _modules()
    conn = fresh_mp["db"].get_db()
    now = int(time.time())
    _insert(conn, "ancient", "user", WANT.format("ancient"), now - 90 * 86400)
    _insert(conn, "recent", "user", WANT.format("recent"), now - 10)
    _uninstall(conn)
    conn.execute("DELETE FROM events")
    conn.commit()

    assert m["li"].ensure(conn)

    at_ancient = _seq(conn, "ancient")
    assert _positions(conn) == {
        "shadow_review": at_ancient, "extract": at_ancient, "dialectic_mine": 0}


def test_install_on_synced_database_claims_no_history(fresh_mp):
    m = _modules()
    db = fresh_mp["db"]
    conn = db.get_db()
    now = int(time.time())
    _insert(conn, "old-1", "user", WANT.format("old"), now - 50)
    conn.close()
    _migrate_in_place(db)
    conn = db.get_db()
    _uninstall(conn)
    _legacy_cursor(conn, "extract_pass", 1)

    assert m["li"].ensure(conn)

    assert _journal(conn) == []
    assert _positions(conn) == {
        "shadow_review": 0, "extract": 0, "dialectic_mine": 0}
    assert "no_dialog" in m["extract"].run_extract_pass(force=True)
    # An old transcript imported after the install is processed: position 0
    # is an ordinary position, not an age cutoff.
    _insert(conn, "late-old", "user", WANT.format("late import"),
            now - 400 * 86400)
    assert "scanned=1" in m["extract"].run_extract_pass(force=True)


def test_install_is_postponed_while_the_database_is_busy(fresh_mp):
    m = _modules()
    db = fresh_mp["db"]
    conn = db.get_db()
    now = int(time.time())
    _insert(conn, "u1", "user", "one", now)
    _uninstall(conn)
    conn.execute("PRAGMA busy_timeout=0")
    blocker = sqlite3.connect(str(db.DB_PATH))
    blocker.execute("BEGIN IMMEDIATE")
    try:
        assert m["li"].ensure(conn) is False
        assert not m["li"].ready(conn)
        with pytest.raises(m["li"].LocalIngestNotReady):
            m["li"].require(conn)
    finally:
        blocker.rollback()
        blocker.close()
    assert m["li"].ensure(conn) is True
    assert _journal(conn) == ["u1"]


def test_install_runs_once_across_connections(fresh_mp):
    m = _modules()
    db = fresh_mp["db"]
    first, second = db.get_db(), db.get_db()
    now = int(time.time())
    _insert(first, "u1", "user", "one", now)
    _uninstall(first)
    assert m["li"].ensure(first)
    m["li"].set_position(first, "extract", 1)
    first.commit()
    _insert(first, "u2", "user", "two", now)
    assert m["li"].ensure(second)
    assert _journal(second) == ["u1", "u2"]
    assert _positions(second)["extract"] == 1


def test_ensure_does_nothing_inside_a_caller_transaction(fresh_mp):
    m = _modules()
    conn = fresh_mp["db"].get_db()
    _uninstall(conn)
    conn.execute("BEGIN IMMEDIATE")
    assert m["li"].ensure(conn) is False
    conn.rollback()
    assert not m["li"].ready(conn)


@pytest.mark.parametrize("loop", ["shadow", "extract", "miner", "validator"])
def test_loops_stand_down_until_the_journal_is_installed(
    fresh_mp, monkeypatch, loop,
):
    m = _modules()
    conn = fresh_mp["db"].get_db()
    now = int(time.time())
    _insert(conn, "u1", "user", WANT.format("journal"), now - 5)
    conn.execute(
        "INSERT INTO dialectic_observations (dialog_uuid, user_quote, status, "
        "created_at) VALUES ('u1', 'always check the journal first', "
        "'pending', ?)", (now - 40 * 86400,))
    conn.commit()
    before = (_positions(conn), conn.execute(
        "SELECT status FROM dialectic_observations").fetchall()[0][0])
    monkeypatch.setattr(m["li"], "ensure", lambda *a, **k: False)
    run = {
        "shadow": m["shadow"].run_shadow_pass,
        "extract": m["extract"].run_extract_pass,
        "miner": m["miner"].run_mine_pass,
        "validator": m["validator"].run_validate_pass,
    }[loop]
    assert run(force=True) == "journal_not_ready"
    assert before == (_positions(conn), conn.execute(
        "SELECT status FROM dialectic_observations").fetchall()[0][0])
    assert conn.execute(
        "SELECT COUNT(*) FROM extract_candidates").fetchone()[0] == 0


# ── positions ──────────────────────────────────────────────────────────


def test_positions_survive_event_pruning(fresh_mp):
    m = _modules()
    conn = fresh_mp["db"].get_db()
    now = int(time.time())
    _insert(conn, "u1", "user", WANT.format("pruning"), now - 5)
    assert "scanned=1" in m["extract"].run_extract_pass(force=True)
    assert "captured=1" in m["miner"].run_mine_pass(force=True)
    m["shadow"]._record_shadow_pass(conn, 1, "no_window")
    conn.execute("DELETE FROM events")
    conn.commit()
    assert _positions(conn) == {
        "shadow_review": 1, "extract": 1, "dialectic_mine": 1}
    assert "no_dialog" in m["extract"].run_extract_pass(force=True)
    assert m["miner"].run_mine_pass(force=True) == "no_user_dialog"


def test_pass_event_target_is_the_dialog_rowid_not_the_position(fresh_mp):
    m = _modules()
    conn = fresh_mp["db"].get_db()
    now = int(time.time())
    _insert(conn, "gone", "user", "to be deleted", now)
    conn.execute("DELETE FROM dialog_messages WHERE uuid='gone'")
    conn.commit()
    _insert(conn, "u2", "user", WANT.format("target"), now)
    rowid = conn.execute(
        "SELECT rowid FROM dialog_messages WHERE uuid='u2'").fetchone()[0]
    m["extract"].run_extract_pass(force=True)
    target = conn.execute(
        "SELECT target FROM events WHERE kind='extract_pass' "
        "ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert _positions(conn)["extract"] == 2
    assert target == str(rowid)


def test_vacuum_and_compaction_leave_positions_alone(fresh_mp):
    from threadkeeper import retention
    m = _modules()
    conn = fresh_mp["db"].get_db()
    now = int(time.time())
    for i in range(1, 6):
        _insert(conn, f"u{i}", "user", WANT.format(f"item {i}"), now - 60 + i)
    m["li"].set_position(conn, "extract", 3)
    m["li"].set_position(conn, "dialectic_mine", 3)
    m["li"].set_position(conn, "shadow_review", 3)
    conn.execute("DELETE FROM dialog_messages WHERE uuid IN ('u1','u2')")
    conn.commit()
    events_before = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]

    assert retention._rebase_dialog_cursors_to_created_at(conn) == 0
    conn.commit()
    conn.execute("VACUUM")

    assert conn.execute(
        "SELECT COUNT(*) FROM events").fetchone()[0] == events_before
    assert set(_positions(conn).values()) == {3}
    assert "scanned=2" in m["extract"].run_extract_pass(force=True)
    assert "captured=2" in m["miner"].run_mine_pass(force=True)
    dump, _, _, _ = m["shadow"]._collect_window(conn, 3)
    assert "item 4" in dump and "item 5" in dump and "item 3" not in dump


def test_shadow_status_reports_position_without_age_when_row_is_gone(fresh_mp):
    from threadkeeper.tools import shadow_review as tool
    m = _modules()
    conn = fresh_mp["db"].get_db()
    now = int(time.time())
    _insert(conn, "u1", "user", "something to review", now - 30)
    m["shadow"]._record_shadow_pass(conn, 1, "no_window")
    assert "cursor_seq=1 (watermark age=" in tool.shadow_review_status()
    conn.execute("DELETE FROM dialog_messages WHERE uuid='u1'")
    conn.commit()
    status = tool.shadow_review_status()
    assert "cursor_seq=1" in status and "watermark age" not in status


# ── the three dialog loops on a synced node ────────────────────────────


def test_each_loop_reads_only_locally_ingested_dialog(fresh_mp):
    m = _modules()
    db = fresh_mp["db"]
    _migrate_in_place(db)
    conn = db.get_db()
    now = int(time.time())
    _replica(conn, "peer-1", "user", WANT.format("peer deploy"), now - 30)
    _replica(conn, "peer-a", "assistant", "peer assistant context", now - 25,
             session="real-sess")
    _insert(conn, "own-1", "user", WANT.format("own deploy"), now - 20)
    _replica(conn, "peer-2", "user", WANT.format("peer rollback"), now - 10)

    dump, high_water, _, _ = m["shadow"]._collect_window(conn, 0)
    assert "own deploy" in dump and "peer" not in dump
    assert high_water == 1

    assert "scanned=1" in m["extract"].run_extract_pass(force=True)
    assert [r[0] for r in conn.execute(
        "SELECT source_uuid FROM extract_candidates")] == ["own-1"]

    assert "captured=1" in m["miner"].run_mine_pass(force=True)
    row = conn.execute(
        "SELECT dialog_uuid, context FROM dialectic_observations").fetchone()
    # A peer's assistant turn in the same session is not local context.
    assert (row["dialog_uuid"], row["context"]) == ("own-1", "")


def test_local_update_of_a_replica_does_not_make_it_local(fresh_mp):
    """origin_node follows the last writer; the journal does not."""
    m = _modules()
    db = fresh_mp["db"]
    _migrate_in_place(db)
    conn = db.get_db()
    now = int(time.time())
    _replica(conn, "peer-1", "user", WANT.format("peer deploy"), now - 30)
    conn.execute(
        "UPDATE dialog_messages SET model='touched' WHERE uuid='peer-1'")
    conn.commit()
    assert _journal(conn) == []
    assert "no_dialog" in m["extract"].run_extract_pass(force=True)
    assert m["miner"].run_mine_pass(force=True) == "no_user_dialog"


def test_real_sync_pair_keeps_each_dialog_with_its_ingesting_node(
    fresh_mp, tmp_path,
):
    from threadkeeper.sync import protocol
    m = _modules()
    db = fresh_mp["db"]
    pa = _build_migrated(db, tmp_path / "a" / "db.sqlite")
    pb = _build_migrated(db, tmp_path / "b" / "db.sqlite")
    now = int(time.time())
    with _node(db, pa):
        a = db.get_db()
        _insert(a, "from-a", "user", WANT.format("node A"), now - 20)
    with _node(db, pb):
        b = db.get_db()
        _insert(b, "from-b", "user", WANT.format("node B"), now - 10)
    for _ in range(2):
        protocol.sync_pair(a, b)

    for path, conn, own in ((pa, a, "from-a"), (pb, b, "from-b")):
        assert {r[0] for r in conn.execute(
            "SELECT uuid FROM dialog_messages")} == {"from-a", "from-b"}
        assert _journal(conn) == [own]
        with _node(db, path):
            assert "scanned=1" in m["extract"].run_extract_pass(force=True)
            assert "captured=1" in m["miner"].run_mine_pass(force=True)
        assert [r[0] for r in conn.execute(
            "SELECT source_uuid FROM extract_candidates")] == [own]
    protocol.sync_pair(a, b)
    # Observations replicate, but each was captured once, by its own node.
    for conn in (a, b):
        assert sorted(r[0] for r in conn.execute(
            "SELECT dialog_uuid FROM dialectic_observations")) == [
                "from-a", "from-b"]
    a.close()
    b.close()


def test_peer_tail_deleted_then_local_insert_is_still_processed(fresh_mp):
    """Applying a peer's delete frees rowids; the next local row may reuse
    one at or below the old rowid cursor. The journal position is immune."""
    m = _modules()
    db = fresh_mp["db"]
    _migrate_in_place(db)
    conn = db.get_db()
    from threadkeeper.sync import capture
    now = int(time.time())
    _insert(conn, "own-1", "user", WANT.format("first own"), now - 50)
    for i in range(3):
        _replica(conn, f"peer-{i}", "user", WANT.format(f"peer {i}"), now - 40)
    assert "scanned=1" in m["extract"].run_extract_pass(force=True)
    assert "captured=1" in m["miner"].run_mine_pass(force=True)
    with capture.applying_guard(conn):
        conn.execute("DELETE FROM dialog_messages WHERE uuid LIKE 'peer-%'")
    conn.commit()
    _insert(conn, "own-2", "user", WANT.format("second own"), now - 5)

    assert "scanned=1" in m["extract"].run_extract_pass(force=True)
    assert "captured=1" in m["miner"].run_mine_pass(force=True)
    dump, _, _, _ = m["shadow"]._collect_window(conn, 1)
    assert "second own" in dump


def test_peer_tail_longer_than_the_row_cap_does_not_hide_own_turns(
    fresh_mp, monkeypatch,
):
    m = _modules()
    db = fresh_mp["db"]
    _migrate_in_place(db)
    conn = db.get_db()
    monkeypatch.setattr(m["shadow"], "_COLLECT_ROW_CAP", 3)
    now = int(time.time())
    _insert(conn, "own-1", "user", "own turn before the peer burst", now - 90)
    for i in range(10):
        _replica(conn, f"peer-{i}", "user", f"peer burst {i}", now - 80 + i)
    _insert(conn, "own-2", "user", "own turn after the peer burst", now - 5)

    dump, high_water, _, _ = m["shadow"]._collect_window(conn, 0)
    assert "before the peer burst" in dump and "after the peer burst" in dump
    assert "peer burst" not in dump.replace("the peer burst", "")
    assert high_water == 2


def test_loop_queries_do_not_scan_replicated_history(fresh_mp):
    m = _modules()
    db = fresh_mp["db"]
    _migrate_in_place(db)
    conn = db.get_db()
    seen: list[str] = []

    class Spy:
        def __init__(self, inner):
            self.inner = inner

        def execute(self, sql, params=()):
            if "dialog_local_ingest" in sql and sql.lstrip().startswith("WITH"):
                seen.append(sql)
                plan = self.inner.execute(
                    "EXPLAIN QUERY PLAN " + sql, params).fetchall()
                details = [str(r[3]) for r in plan]
                scans = [d for d in details if re.match(
                    r"SCAN (dialog_messages|d)\b", d)]
                assert scans == [], details
            return self.inner.execute(sql, params)

    spy = Spy(conn)
    m["shadow"]._collect_window(spy, 0)
    from threadkeeper.tools import extract as extract_tool
    extract_tool._fetch_extract_rows(
        spy, "li.seq > ?", (0,), "li.seq ASC", 10, local_only=True)
    m["miner"]._mine(spy, 0, int(time.time()))
    assert len(seen) == 3


# ── transactions ───────────────────────────────────────────────────────


def test_extract_pass_stores_results_and_position_together(
    fresh_mp, monkeypatch,
):
    m = _modules()
    conn = fresh_mp["db"].get_db()
    now = int(time.time())
    _insert(conn, "u1", "user", WANT.format("atomic extract"), now - 5)
    real = m["extract"]._write_extract_pass
    calls = {"n": 0}

    def failing(c, position, outcome):
        calls["n"] += 1
        if calls["n"] == 1:
            raise sqlite3.OperationalError("disk I/O error")
        return real(c, position, outcome)

    monkeypatch.setattr(m["extract"], "_write_extract_pass", failing)
    assert m["extract"].run_extract_pass(force=True).startswith("error:")
    assert conn.execute(
        "SELECT COUNT(*) FROM extract_candidates").fetchone()[0] == 0
    assert _positions(conn)["extract"] == 0

    assert "scanned=1" in m["extract"].run_extract_pass(force=True)
    assert conn.execute(
        "SELECT COUNT(*) FROM extract_candidates").fetchone()[0] == 1
    assert _positions(conn)["extract"] == 1


def test_miner_pass_stores_results_and_position_together(
    fresh_mp, monkeypatch,
):
    m = _modules()
    conn = fresh_mp["db"].get_db()
    now = int(time.time())
    _insert(conn, "u1", "user", WANT.format("atomic miner"), now - 5)

    def boom(*a, **k):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(m["miner"], "_write_pass", boom)
    with pytest.raises(sqlite3.OperationalError):
        m["miner"].run_mine_pass(force=True)
    assert conn.execute(
        "SELECT COUNT(*) FROM dialectic_observations").fetchone()[0] == 0
    assert _positions(conn)["dialectic_mine"] == 0
    monkeypatch.undo()
    assert "captured=1" in _modules()["miner"].run_mine_pass(force=True)


def test_row_inserted_during_a_pass_is_taken_by_the_next_one(
    fresh_mp, monkeypatch,
):
    """A concurrent ingest between a pass's read and its position write gets
    a higher seq and is never skipped."""
    m = _modules()
    db = fresh_mp["db"]
    conn = db.get_db()
    now = int(time.time())
    _insert(conn, "u1", "user", "first turn for the shadow window", now - 5)
    other = db.get_db()
    dump, high_water, _, _ = m["shadow"]._collect_window(conn, 0)
    _insert(other, "u2", "user", "second turn arriving mid-pass", now - 1)
    m["shadow"]._record_shadow_pass(conn, high_water, "spawned")
    dump2, high_water2, _, _ = m["shadow"]._collect_window(
        conn, m["shadow"]._last_shadow_position(conn))
    assert "second turn arriving mid-pass" in dump2 and high_water2 == 2


def test_shadow_dry_run_matches_the_real_pass_and_keeps_the_position(
    fresh_mp, monkeypatch,
):
    from threadkeeper.tools import shadow_review as tool
    m = _modules()
    db = fresh_mp["db"]
    _migrate_in_place(db)
    conn = db.get_db()
    monkeypatch.setattr(m["shadow"], "SHADOW_REVIEW_MIN_CHARS", 10)
    now = int(time.time())
    _replica(conn, "peer-1", "user", "peer text that must stay out", now - 9)
    _insert(conn, "own-1", "user", "own text that goes to the reviewer", now - 5)

    preview = tool.shadow_review_run(dry_run=True)
    assert "would_spawn=yes" in preview and "high_water_seq=1" in preview
    assert "own text that goes" in preview and "peer text" not in preview
    assert _positions(conn)["shadow_review"] == 0

    prompts: list[str] = []

    def fake_spawn(**kwargs):
        prompts.append(kwargs["prompt"])
        return "ok task=tk_fake pid=1"

    import threadkeeper.tools.spawn as spawn_tool
    monkeypatch.setattr(spawn_tool, "spawn", fake_spawn)
    out = m["shadow"].run_shadow_pass(force=True)
    assert out.startswith("ok"), out
    assert "own text that goes" in prompts[0] and "peer text" not in prompts[0]
    assert _positions(conn)["shadow_review"] == 1


def test_shadow_skips_a_window_without_user_input_and_advances(
    fresh_mp, monkeypatch,
):
    from threadkeeper.tools import shadow_review as tool
    m = _modules()
    conn = fresh_mp["db"].get_db()
    now = int(time.time())
    _insert(conn, "a1", "assistant", "assistant talking to itself " * 40, now - 5)

    def no_spawn(**kwargs):
        raise AssertionError("no model may be spawned for a skipped window")

    import threadkeeper.tools.spawn as spawn_tool
    monkeypatch.setattr(spawn_tool, "spawn", no_spawn)
    assert "would_spawn=no" in tool.shadow_review_run(dry_run=True)
    assert _positions(conn)["shadow_review"] == 0
    out = m["shadow"].run_shadow_pass(force=True)
    assert not out.startswith("ok")
    assert _positions(conn)["shadow_review"] == 1


# ── ingest, reset, migration ───────────────────────────────────────────


def test_ingest_writes_nothing_until_the_journal_is_ready(
    fresh_mp, monkeypatch,
):
    from threadkeeper import ingest
    m = _modules()
    conn = fresh_mp["db"].get_db()
    calls = {"n": 0}
    monkeypatch.setattr(
        ingest, "_ingest_file",
        lambda *a, **k: calls.__setitem__("n", calls["n"] + 1) or 0)
    monkeypatch.setattr(m["li"], "ensure", lambda *a, **k: False)
    assert ingest._ingest_all(conn) == (0, 0)
    assert ingest._ingest_recent_only(conn) == (0, 0)
    assert ingest._run_full_ingest(conn) is False
    assert calls["n"] == 0
    assert conn.execute("SELECT COUNT(*) FROM ingest_state").fetchone()[0] == 0


def test_deferred_startup_ingest_is_repeated_by_the_live_loop(
    fresh_mp, monkeypatch,
):
    from threadkeeper import ingest
    m = _modules()
    conn = fresh_mp["db"].get_db()
    ran: list[str] = []
    monkeypatch.setattr(
        ingest, "_ingest_all", lambda c, max_msgs=0: ran.append("all") or (0, 0))
    assert ingest._retry_deferred_full_ingest(conn) is False  # nothing deferred

    ingest._full_ingest_deferred = True
    ingest._full_ingest_deferred_since = time.time()
    real_ensure = m["li"].ensure
    monkeypatch.setattr(m["li"], "ensure", lambda *a, **k: False)
    assert ingest._retry_deferred_full_ingest(conn) is False
    assert ingest._full_ingest_deferred is True and ran == []

    monkeypatch.setattr(m["li"], "ensure", real_ensure)
    assert ingest._retry_deferred_full_ingest(conn) is True
    assert ingest._full_ingest_deferred is False and ran == ["all"]
    assert ingest._retry_deferred_full_ingest(conn) is False
    assert ran == ["all"]


def test_bundle_import_refuses_before_writing_when_journal_is_not_ready(
    fresh_mp, monkeypatch, tmp_path,
):
    from threadkeeper import semantic_bundle
    m = _modules()
    db = fresh_mp["db"]
    conn = db.get_db()
    now = int(time.time())
    conn.execute(
        "INSERT INTO threads(id,question,state,opened_at,last_touched_at) "
        "VALUES('T-bundle','bundle question','active',?,?)", (now, now))
    conn.commit()
    bundle = tmp_path / "bundle.json"
    semantic_bundle.export_semantic_bundle(bundle)
    conn.execute("DELETE FROM threads")
    conn.commit()
    monkeypatch.setattr(m["li"], "ensure", lambda *a, **k: False)
    with pytest.raises(semantic_bundle.SemanticBundleNotReadyError):
        semantic_bundle.import_semantic_bundle(bundle, dry_run=False)
    assert conn.execute("SELECT COUNT(*) FROM threads").fetchone()[0] == 0


def test_migration_installs_the_journal_first_and_keeps_the_tail(fresh_mp):
    """tk-sync-migrate as the first call of the new version on a single
    database: the whole history is journaled before the gate flips."""
    from threadkeeper.sync import capture
    m = _modules()
    db = fresh_mp["db"]
    conn = db.get_db()
    now = int(time.time())
    _insert(conn, "u1", "user", WANT.format("before migration"), now - 30)
    _insert(conn, "u2", "user", WANT.format("tail before migration"), now - 20)
    first = conn.execute(
        "SELECT rowid FROM dialog_messages WHERE uuid='u1'").fetchone()[0]
    _uninstall(conn)
    for kind in ("shadow_review_pass", "extract_pass", "dialectic_mine_pass"):
        _legacy_cursor(conn, kind, first)
    conn.close()

    _migrate_in_place(db)

    conn = db.get_db()
    assert capture.is_migrated(conn)
    assert _journal(conn) == ["u1", "u2"]
    assert set(_positions(conn).values()) == {_seq(conn, "u1")}
    assert conn.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE type='trigger' AND name=?",
        (m["li"].TRIGGER,)).fetchone()[0] == 1
    assert "scanned=1" in m["extract"].run_extract_pass(force=True)
    assert "captured=1" in m["miner"].run_mine_pass(force=True)
    _insert(conn, "u3", "user", "after migration", now)
    assert _journal(conn)[-1] == "u3"


def test_migration_failing_before_its_commit_leaves_a_journaled_single_db(
    fresh_mp, monkeypatch,
):
    from threadkeeper.sync import capture, migrate
    m = _modules()
    db = fresh_mp["db"]
    conn = db.get_db()
    now = int(time.time())
    _insert(conn, "u1", "user", WANT.format("history"), now - 30)
    _uninstall(conn)
    conn.close()

    def boom(*args, **kwargs):
        raise RuntimeError("migration interrupted")

    # Inside the migration transaction, before its commit.
    monkeypatch.setattr(migrate, "_rebuild_int_table", boom)
    with pytest.raises(RuntimeError):
        migrate.apply(db.DB_PATH, do_apply=True)

    conn = db.get_db()
    assert not capture.is_migrated(conn)
    assert m["li"].ready(conn) and _journal(conn) == ["u1"]
    _insert(conn, "u2", "user", WANT.format("later"), now)
    assert _journal(conn) == ["u1", "u2"]
    # Both rows are inside extract's lookback window and still unprocessed.
    assert "scanned=2" in m["extract"].run_extract_pass(force=True)


def test_migration_refuses_a_database_other_than_the_configured_one(
    fresh_mp, tmp_path, capsys,
):
    import shutil
    from threadkeeper.sync import capture, migrate
    db = fresh_mp["db"]
    conn = db.get_db()
    _insert(conn, "u1", "user", "one", int(time.time()))
    _uninstall(conn)
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    copy = tmp_path / "copy" / "db.sqlite"
    copy.parent.mkdir()
    shutil.copy(db.DB_PATH, copy)

    assert migrate.apply(copy, do_apply=True) == 2

    assert "not the configured database" in capsys.readouterr().err
    assert list(copy.parent.glob("*.bak-*")) == []
    for path in (copy, db.DB_PATH):
        c = sqlite3.connect(str(path))
        assert not capture.is_migrated(c)
        assert c.execute(
            "SELECT COUNT(*) FROM dialog_local_ingest").fetchone()[0] == 0
        c.close()


def test_reset_node_disowns_the_copied_history(fresh_mp, tmp_path):
    import shutil
    from threadkeeper.sync import reset_node
    m = _modules()
    db = fresh_mp["db"]
    source = _build_migrated(db, tmp_path / "src" / "db.sqlite")
    now = int(time.time())
    with _node(db, source):
        conn = db.get_db()
        _insert(conn, "src-1", "user", WANT.format("source machine"), now - 30)
        m["li"].set_position(conn, "extract", 1)
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        conn.close()
    clone = tmp_path / "clone" / "db.sqlite"
    clone.parent.mkdir()
    shutil.copy(source, clone)

    assert reset_node.reset_node(clone, do_apply=False) == 0
    raw = sqlite3.connect(str(clone))
    assert raw.execute(
        "SELECT COUNT(*) FROM dialog_local_ingest").fetchone()[0] == 1
    raw.close()

    assert reset_node.reset_node(clone, do_apply=True) == 0

    with _node(db, clone):
        conn = db.get_db()
        assert m["li"].ready(conn)
        assert _journal(conn) == []
        assert set(_positions(conn).values()) == {0}
        assert "no_dialog" in m["extract"].run_extract_pass(force=True)
        _insert(conn, "clone-1", "user", WANT.format("clone machine"), now)
        assert _journal(conn) == ["clone-1"]
        assert "scanned=1" in m["extract"].run_extract_pass(force=True)
        conn.close()


def test_reset_node_works_on_a_clone_made_before_the_journal_existed(
    fresh_mp, tmp_path,
):
    import shutil
    from threadkeeper import local_ingest
    from threadkeeper.sync import reset_node
    db = fresh_mp["db"]
    source = _build_migrated(db, tmp_path / "src" / "db.sqlite")
    raw = sqlite3.connect(str(source))
    raw.execute(f"DROP TRIGGER IF EXISTS {local_ingest.TRIGGER}")
    for table in (local_ingest.JOURNAL, local_ingest.POSITIONS,
                  local_ingest.BATCH_ITEMS):
        raw.execute(f"DROP TABLE IF EXISTS {table}")
    raw.execute(
        "DELETE FROM vector_maintenance_state WHERE name='local_ingest_install'")
    raw.execute(
        "INSERT INTO dialog_messages (uuid, source, project, session_id, role, "
        "content, model, created_at) VALUES ('copied', 'claude-code', 'p1', "
        "'s', 'user', 'copied history', 'm', 1)")
    raw.commit()
    raw.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    raw.close()
    clone = tmp_path / "clone" / "db.sqlite"
    clone.parent.mkdir()
    shutil.copy(source, clone)

    assert reset_node.reset_node(clone, do_apply=True) == 0

    with _node(db, clone):
        db.bootstrap_db(force=True)  # must not claim the copied row
        conn = db.get_db()
        assert _journal(conn) == []
        _insert(conn, "new-1", "user", "first own row", 2)
        assert _journal(conn) == ["new-1"]
        conn.close()
    db._BOOTSTRAPPED = False


# ── dialectic validator ────────────────────────────────────────────────


def _validator(fresh_mp, monkeypatch, *, migrated=True, batch=50, min_n=1):
    m = _modules()
    db = fresh_mp["db"]
    if migrated:
        _migrate_in_place(db)
    v = m["validator"]
    monkeypatch.setattr(v, "DIALECTIC_VALIDATE_MIN", min_n)
    monkeypatch.setattr(v, "DIALECTIC_VALIDATE_BATCH_SIZE", batch)
    monkeypatch.setattr(v, "_current_model_dump", lambda conn: "(model is empty)")
    return m, db, db.get_db()


def _obs(conn, dialog_uuid, quote, age_s=60, *, replica=False):
    from threadkeeper.sync import capture
    sql = (
        "INSERT INTO dialectic_observations (dialog_uuid, user_quote, context, "
        "source_cid, status, created_at) VALUES (?,?,?,?,'pending',?)")
    args = (dialog_uuid, quote, "ctx", "real-sess", int(time.time()) - age_s)
    if replica:
        with capture.applying_guard(conn):
            conn.execute(
                sql.replace("(dialog_uuid,", "(id, dialog_uuid,").replace(
                    "VALUES (", "VALUES (?,"),
                (f"OPEER{dialog_uuid}", *args))
    else:
        conn.execute(sql, args)
    conn.commit()
    return conn.execute(
        "SELECT id FROM dialectic_observations WHERE dialog_uuid=?",
        (dialog_uuid,)).fetchone()[0]


def _own_obs(conn, uid, quote, age_s=60):
    _insert(conn, uid, "user", quote, int(time.time()) - age_s)
    return _obs(conn, uid, quote, age_s)


def _state(conn, dialog_uuid):
    r = conn.execute(
        "SELECT status, claimed_at, claimed_by_task, requeue_count "
        "FROM dialectic_observations WHERE dialog_uuid=?",
        (dialog_uuid,)).fetchone()
    return (r["status"], r["claimed_at"] is not None, r["claimed_by_task"],
            r["requeue_count"])


def _spawn_recorder(m, monkeypatch, result=None):
    calls: list[dict] = []

    def fake(prompt, task_id):
        calls.append({"prompt": prompt, "task_id": task_id})
        return result if result is not None else f"ok task={task_id} pid=1"

    monkeypatch.setattr(m["validator"], "_spawn_validator_child", fake)
    return calls


def _end_task(conn, task_id, return_code):
    now = int(time.time())
    conn.execute(
        "INSERT INTO tasks (id, pid, parent_cid, spawned_cid, cwd, prompt, "
        "started_at, ended_at, return_code) VALUES (?, 1, 'p', 'c', '/x', ?, "
        "?, ?, ?)",
        (task_id, "You are a DIALECTIC VALIDATOR for thread-keeper's user "
         "model.", now - 100, now - 10, return_code))
    conn.commit()


def _batch_items(conn, task_id=None):
    if task_id is None:
        return conn.execute(
            "SELECT COUNT(*) FROM dialectic_batch_items").fetchone()[0]
    return sorted(r[0] for r in conn.execute(
        "SELECT dialog_uuid FROM dialectic_batch_items WHERE task_id=?",
        (task_id,)))


PREF = "I always want {} done before merging, never after, that is my rule."


def test_validator_works_with_string_ids_on_a_synced_database(
    fresh_mp, monkeypatch,
):
    m, db, conn = _validator(fresh_mp, monkeypatch)
    oid = _own_obs(conn, "own-1", PREF.format("review"))
    assert isinstance(oid, str)
    calls = _spawn_recorder(m, monkeypatch)

    out = m["validator"].run_validate_pass(force=True)

    task_id = calls[0]["task_id"]
    assert task_id in out and f"#{oid}" in calls[0]["prompt"]
    assert _state(conn, "own-1") == ("pending", True, task_id, 0)
    assert _batch_items(conn, task_id) == ["own-1"]

    _end_task(conn, task_id, 0)
    monkeypatch.setattr(m["validator"], "DIALECTIC_VALIDATE_MIN", 99)
    m["validator"].run_validate_pass(force=True)
    assert _state(conn, "own-1") == ("processed", False, None, 0)
    assert _batch_items(conn) == 0


def test_validator_requeues_the_batch_of_a_failed_child(fresh_mp, monkeypatch):
    m, db, conn = _validator(fresh_mp, monkeypatch)
    _own_obs(conn, "own-1", PREF.format("linting"))
    calls = _spawn_recorder(m, monkeypatch)
    m["validator"].run_validate_pass(force=True)
    task_id = calls[0]["task_id"]
    _end_task(conn, task_id, 1)

    assert m["validator"]._release_finished_claims(conn, int(time.time())) == 1
    assert _state(conn, "own-1") == ("pending", False, None, 1)
    assert _batch_items(conn) == 0


def test_validator_releases_the_lease_when_the_child_does_not_start(
    fresh_mp, monkeypatch,
):
    m, db, conn = _validator(fresh_mp, monkeypatch)
    _own_obs(conn, "own-1", PREF.format("typing"))
    _spawn_recorder(m, monkeypatch, result="ERR budget exhausted")
    assert m["validator"].run_validate_pass(force=True).startswith("ERR")
    assert _state(conn, "own-1") == ("pending", False, None, 0)
    assert _batch_items(conn) == 0


def test_validator_never_touches_a_peers_observations(fresh_mp, monkeypatch):
    """Not counted, not leased, not requeued, not aged out — even with an
    expired lease, a finished local task of the same id, or no dialog row."""
    m, db, conn = _validator(fresh_mp, monkeypatch)
    now = int(time.time())
    _replica(conn, "peer-1", "user", PREF.format("peer one"), now - 60)
    _obs(conn, "peer-1", PREF.format("peer one"), replica=True)
    _obs(conn, "peer-gone", PREF.format("peer without dialog"), replica=True)
    _obs(conn, "peer-old", PREF.format("peer ancient"),
         age_s=90 * 86400, replica=True)
    _obs(conn, "peer-noise", "ok", replica=True)
    _obs(conn, "peer-leased", PREF.format("peer leased"), replica=True)
    _obs(conn, "peer-done", PREF.format("peer finished"), replica=True)
    from threadkeeper.sync import capture
    with capture.applying_guard(conn):
        conn.execute(
            "UPDATE dialectic_observations SET claimed_at=?, "
            "claimed_by_task='tk_peer' WHERE dialog_uuid='peer-leased'",
            (now - 30 * 3600,))
        conn.execute(
            "UPDATE dialectic_observations SET claimed_at=?, "
            "claimed_by_task='tk_same', requeue_count=9 "
            "WHERE dialog_uuid='peer-done'", (now - 60,))
    conn.commit()
    _end_task(conn, "tk_same", 0)
    before = conn.execute(
        "SELECT id, status, claimed_at, claimed_by_task, requeue_count, hlc "
        "FROM dialectic_observations ORDER BY id").fetchall()
    calls = _spawn_recorder(m, monkeypatch)

    out = m["validator"].run_validate_pass(force=True)

    assert out == "below_threshold n=0" and calls == []
    after = conn.execute(
        "SELECT id, status, claimed_at, claimed_by_task, requeue_count, hlc "
        "FROM dialectic_observations ORDER BY id").fetchall()
    assert [tuple(r) for r in after] == [tuple(r) for r in before]


def test_peer_duplicates_do_not_push_own_observations_out(
    fresh_mp, monkeypatch,
):
    m, db, conn = _validator(fresh_mp, monkeypatch)
    quote = PREF.format("the same repeated thing")
    for i in range(6):
        _obs(conn, f"peer-{i}", quote, age_s=500 + i, replica=True)
    _own_obs(conn, "own-1", quote, age_s=60)

    assert m["validator"]._resolve_duplicate_pending(conn) == 0
    _, batch_n, total, ids = m["validator"]._collect_pending(conn)
    assert (batch_n, total) == (1, 1)
    assert _state(conn, "own-1")[0] == "pending"


def test_own_observation_without_its_dialog_waits_for_the_age_rule(
    fresh_mp, monkeypatch,
):
    m, db, conn = _validator(fresh_mp, monkeypatch)
    _own_obs(conn, "own-young", PREF.format("young"), age_s=3600)
    _own_obs(conn, "own-old", PREF.format("old"), age_s=31 * 86400)
    conn.execute("DELETE FROM dialog_messages")
    conn.commit()
    calls = _spawn_recorder(m, monkeypatch)

    assert m["validator"].run_validate_pass(force=True) == "below_threshold n=0"

    assert calls == []
    assert _state(conn, "own-young") == ("pending", False, None, 0)
    assert _state(conn, "own-old")[0] == "processed"


def test_row_whose_dialog_vanished_before_the_prompt_is_not_shown(
    fresh_mp, monkeypatch,
):
    m, db, conn = _validator(fresh_mp, monkeypatch)
    v = m["validator"]
    a = _own_obs(conn, "own-a", PREF.format("alpha"))
    b = _own_obs(conn, "own-b", PREF.format("beta"))
    now = int(time.time())
    assert v._claim_batch(conn, [a, b], "tk_x", now) == [a, b]
    conn.execute("DELETE FROM dialog_messages WHERE uuid='own-b'")
    conn.commit()

    inventory, n = v._claimed_inventory(conn, [a, b], "tk_x", 2)
    assert n == 1 and "alpha" in inventory and "beta" not in inventory

    # A stale lease id never matches: the exact assignment is re-checked.
    assert v._claimed_inventory(conn, [a, b], "tk_other", 2) == ("", 0)


def test_only_rows_shown_to_the_model_are_settled(fresh_mp, monkeypatch):
    """Two rows leased to one task; one was shown. The dialog of the other is
    deleted and imported again while the child runs; the parent restarts and
    settles by the recorded composition."""
    m, db, conn = _validator(fresh_mp, monkeypatch)
    v = m["validator"]
    a = _own_obs(conn, "own-a", PREF.format("alpha"))
    b = _own_obs(conn, "own-b", PREF.format("beta"))
    now = int(time.time())
    conn.execute(
        "UPDATE dialectic_observations SET claimed_at=?, claimed_by_task='tk_x'",
        (now - 60,))
    conn.execute(
        "INSERT INTO dialectic_batch_items(task_id, dialog_uuid) "
        "VALUES ('tk_x', 'own-a')")
    conn.execute("DELETE FROM dialog_messages WHERE uuid='own-b'")
    conn.commit()
    _insert(conn, "own-b", "user", PREF.format("beta"), now)
    _end_task(conn, "tk_x", 0)

    assert v._release_finished_claims(conn, now) == 2

    assert _state(conn, "own-a") == ("processed", False, None, 0)
    assert _state(conn, "own-b") == ("pending", False, None, 0)
    assert _batch_items(conn) == 0
    _, batch_n, _, ids = v._collect_pending(conn)
    assert ids == [b]


def test_lease_left_by_an_older_version_is_requeued_not_processed(
    fresh_mp, monkeypatch,
):
    m, db, conn = _validator(fresh_mp, monkeypatch, migrated=False)
    _own_obs(conn, "own-a", PREF.format("alpha"))
    now = int(time.time())
    conn.execute(
        "UPDATE dialectic_observations SET claimed_at=?, claimed_by_task='tk_old'",
        (now - 60,))
    conn.commit()
    _end_task(conn, "tk_old", 0)
    assert m["validator"]._release_finished_claims(conn, now) == 1
    assert _state(conn, "own-a") == ("pending", False, None, 0)


@pytest.mark.parametrize("return_code,expected", [
    (0, ("processed", False, None, 0)),
    (1, ("pending", False, None, 0)),
])
def test_shown_row_whose_dialog_was_deleted_while_the_child_ran(
    fresh_mp, monkeypatch, return_code, expected,
):
    """The task's outcome wins over the missing dialog. After a failure the
    row is pending again and leaves only through the 30-day rule."""
    m, db, conn = _validator(fresh_mp, monkeypatch)
    v = m["validator"]
    _own_obs(conn, "own-a", PREF.format("alpha"))
    calls = _spawn_recorder(m, monkeypatch)
    v.run_validate_pass(force=True)
    task_id = calls[0]["task_id"]
    conn.execute("DELETE FROM dialog_messages WHERE uuid='own-a'")
    conn.commit()
    _end_task(conn, task_id, return_code)

    monkeypatch.setattr(v, "DIALECTIC_OBS_MAX_REQUEUES", 1)
    assert v.run_validate_pass(force=True) == "below_threshold n=0"

    assert _state(conn, "own-a") == expected
    assert _batch_items(conn) == 0
    assert len(calls) == 1


def test_expired_lease_without_a_task_row_is_released_with_its_composition(
    fresh_mp, monkeypatch,
):
    """The parent crashed after recording the batch, before the child ran."""
    m, db, conn = _validator(fresh_mp, monkeypatch)
    v = m["validator"]
    a = _own_obs(conn, "own-a", PREF.format("alpha"))
    now = int(time.time())
    inventory, n = v._lease_batch(conn, [a], "tk_crashed", now - 7 * 3600, 1)
    assert n == 1 and _batch_items(conn, "tk_crashed") == ["own-a"]

    assert v._release_stale_claims(conn, now) == 1

    assert _state(conn, "own-a") == ("pending", False, None, 1)
    assert _batch_items(conn) == 0


def test_stale_write_does_not_change_a_row_leased_meanwhile(
    fresh_mp, monkeypatch,
):
    m, db, conn = _validator(fresh_mp, monkeypatch)
    v = m["validator"]
    a = _own_obs(conn, "own-a", "ok")
    other = db.get_db()
    other.execute(
        "UPDATE dialectic_observations SET claimed_at=?, claimed_by_task='tk_new'",
        (int(time.time()),))
    other.commit()
    # A resolver that read the row as unclaimed must not resolve it now.
    assert v._resolve_unclaimed(conn, [a]) == 0
    conn.commit()
    assert _state(conn, "own-a") == ("pending", True, "tk_new", 0)
    # Nor may an outdated lease id release or settle it.
    assert v._release_batch_claims(conn, [a], "tk_old") == 0
    assert _state(conn, "own-a") == ("pending", True, "tk_new", 0)


def test_batch_in_flight_survives_the_sync_migration(fresh_mp, monkeypatch):
    """The composition is keyed by dialog uuid; the migration rewrites
    observation ids but not that."""
    m, db, conn = _validator(fresh_mp, monkeypatch, migrated=False)
    v = m["validator"]
    old_id = _own_obs(conn, "own-a", PREF.format("alpha"))
    assert isinstance(old_id, int)
    calls = _spawn_recorder(m, monkeypatch)
    v.run_validate_pass(force=True)
    task_id = calls[0]["task_id"]
    conn.close()

    _migrate_in_place(db)

    conn = db.get_db()
    new_id = conn.execute(
        "SELECT id FROM dialectic_observations").fetchone()[0]
    assert isinstance(new_id, str)
    assert _state(conn, "own-a") == ("pending", True, task_id, 0)
    _end_task(conn, task_id, 0)
    assert v._release_finished_claims(conn, int(time.time())) == 1
    assert _state(conn, "own-a") == ("processed", False, None, 0)


def test_single_database_treats_every_observation_as_its_own(
    fresh_mp, monkeypatch,
):
    """No peers: an observation whose dialog was deleted before the journal
    existed is still validated, as before."""
    m, db, conn = _validator(fresh_mp, monkeypatch, migrated=False)
    _obs(conn, "no-dialog-row", PREF.format("orphan"))
    calls = _spawn_recorder(m, monkeypatch)
    out = m["validator"].run_validate_pass(force=True)
    assert calls and calls[0]["task_id"] in out
    assert _batch_items(conn, calls[0]["task_id"]) == ["no-dialog-row"]


def test_watchdog_leaves_validator_retries_to_the_validator(fresh_mp):
    from threadkeeper import spawn_budget
    assert "dialectic_validator" in spawn_budget._SELF_RETRYING_ROLES


@pytest.mark.parametrize("migrated", [False, True])
def test_observation_resolve_tool_accepts_numeric_and_string_ids(
    fresh_mp, monkeypatch, migrated,
):
    from threadkeeper.tools.dialectic import dialectic_observation_resolve
    m, db, conn = _validator(fresh_mp, monkeypatch, migrated=migrated)
    oid = _own_obs(conn, "own-a", PREF.format("alpha"))
    assert dialectic_observation_resolve(oid) == f"ok resolved #{oid}"
    assert _state(conn, "own-a")[0] == "processed"
    assert dialectic_observation_resolve(str(oid)).startswith(
        "ok already_processed")
    assert dialectic_observation_resolve("missing").startswith(
        "ERR observation_not_found")
    assert dialectic_observation_resolve(987654).startswith(
        "ERR observation_not_found")


def test_requeue_column_gap_rejects_then_accepts_the_whole_batch(
    fresh_mp, tmp_path,
):
    """A node without the replicated column refuses a batch carrying an
    observation; once bootstrap adds it, the same batch applies in full. The
    validator runs on neither node."""
    from threadkeeper.sync import protocol
    db = fresh_mp["db"]
    pa = _build_migrated(db, tmp_path / "a" / "db.sqlite")
    pb = _build_migrated(db, tmp_path / "b" / "db.sqlite")
    with _node(db, pa):
        a = db.get_db()
        _own_obs(a, "from-a", PREF.format("node A"))
    raw = sqlite3.connect(str(pb))
    raw.execute("ALTER TABLE dialectic_observations DROP COLUMN requeue_count")
    raw.commit()
    raw.close()
    b = sqlite3.connect(str(pb))
    b.row_factory = sqlite3.Row

    with pytest.raises(Exception):
        protocol.sync_pair(a, b)
    b.rollback()
    assert b.execute("SELECT COUNT(*) FROM dialog_messages").fetchone()[0] == 0
    b.close()

    with _node(db, pb):
        db.bootstrap_db(force=True)
        b = db.get_db()
    protocol.sync_pair(a, b)
    assert b.execute(
        "SELECT dialog_uuid FROM dialectic_observations").fetchone()[0] == "from-a"
    assert b.execute("SELECT COUNT(*) FROM dialog_messages").fetchone()[0] == 1
    a.close()
    b.close()
    db._BOOTSTRAPPED = False
