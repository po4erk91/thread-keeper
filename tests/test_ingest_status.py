from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest


_FAKE_CID = "77778888-9999-aaaa-bbbb-ccccdddd0000"


def test_ingest_pass_event_recorded_for_status_ui(mp_with_cid):
    pkg = mp_with_cid(_FAKE_CID)
    conn = pkg["db"].get_db()
    pkg["identity"]._ensure_session(conn)

    from threadkeeper import ingest

    ingest._last_ingest_event_at = 0
    ingest._record_ingest_pass(
        conn,
        mode="recent",
        new_msgs=2,
        files_seen=5,
    )

    row = conn.execute(
        "SELECT kind, target, summary FROM events "
        "WHERE kind='ingest_pass' ORDER BY id DESC LIMIT 1"
    ).fetchone()

    assert row["kind"] == "ingest_pass"
    assert row["target"]
    assert row["summary"] == "ok mode=recent new=2 files=5 skipped=0"


def test_start_background_ingester_respects_disable_bg_daemons(mp_with_cid, monkeypatch):
    """BACKGROUND_DAEMONS_ALLOWED=False must block the daemon thread even
    when the ingest interval is positive."""
    mp_with_cid(_FAKE_CID)
    from threadkeeper import ingest
    monkeypatch.setattr(ingest, "INGEST_INTERVAL_S", 3.0)

    before = {t.name for t in threading.enumerate()}
    ingest._start_background_ingester()
    after = {t.name for t in threading.enumerate()}
    assert "thread-keeper-live-ingest" not in (after - before)


def test_pausing_ingest_during_sleep_skips_the_next_import(mp_with_cid, monkeypatch):
    mp_with_cid(_FAKE_CID)
    from threadkeeper import daemon_liveness, ingest

    loops = []
    waits = []

    def pause(seconds):
        if waits:
            pytest.fail("ingest kept polling while disabled")
        waits.append(seconds)
        monkeypatch.setattr(ingest, "INGEST_INTERVAL_S", 0)

    monkeypatch.setattr(ingest, "BACKGROUND_DAEMONS_ALLOWED", True)
    monkeypatch.setattr(ingest, "INGEST_INTERVAL_S", 600)
    monkeypatch.setattr(ingest, "time", SimpleNamespace(sleep=pause))
    monkeypatch.setattr(ingest, "get_db", lambda: pytest.fail("unexpected import"))
    monkeypatch.setattr(daemon_liveness, "start_daemon_thread", lambda name, fn: loops.append(fn))
    ingest._start_background_ingester()
    loops[0]()
    ingest._start_background_ingester()
    assert len(loops) == 1
    assert waits == [600]
