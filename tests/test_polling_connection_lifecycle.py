"""Evolve and Curator polling must release the connections they own."""
from __future__ import annotations

import gc
from contextlib import contextmanager

import pytest


@contextmanager
def no_collection():
    gc.collect()
    enabled = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if enabled:
            gc.enable()


@pytest.fixture
def polling(fresh_mp, monkeypatch):
    from threadkeeper import curator, daemon_state, evolve_applier, evolve_daemon

    monkeypatch.setattr(evolve_daemon, "EVOLVE_REVIEW_INTERVAL_S", 60)
    monkeypatch.setattr(evolve_applier, "EVOLVE_APPLY_INTERVAL_S", 60)
    monkeypatch.setattr(evolve_applier, "EVOLVE_AUTOLAND", True)
    monkeypatch.setattr(curator, "CURATOR_INTERVAL_S", 60)
    monkeypatch.setattr(evolve_daemon, "_pending", lambda conn: [])
    monkeypatch.setattr(evolve_daemon, "_pass_due", lambda conn, now: False)
    monkeypatch.setattr(evolve_applier, "_running_applier_children", lambda conn: [])
    monkeypatch.setattr(evolve_applier, "_pass_due", lambda conn, now: False)
    monkeypatch.setattr(evolve_applier, "apply_retry_at", lambda conn: 0)
    monkeypatch.setattr(evolve_applier, "_running_git_writer_children", lambda conn: [1])
    monkeypatch.setattr(curator, "_active_pass", lambda conn, now: None)
    monkeypatch.setattr(curator, "_pass_due", lambda conn, now: False)
    return fresh_mp["db"], evolve_daemon, evolve_applier, curator, daemon_state


def test_repeated_real_polling_entry_points_close_connections(polling):
    db, reviewer, applier, curator, _ = polling
    calls = [
        (reviewer.run_evolve_pass, "not_due"),
        (applier.run_evolve_apply_pass, "not_due"),
        (applier.run_evolve_landing_pass, "git_writer_running n=1"),
        (applier._serve_tick, "git_writer_running n=1"),
        (curator.run_curator_pass, "not_due"),
    ]
    with no_collection():
        before = db.legacy_connection_stats()["open"]
        for call, expected in calls:
            for _ in range(5):
                assert call() == expected
            assert db.legacy_connection_stats()["open"] == before


@pytest.mark.parametrize("entry,dependency", [
    ("reviewer", "_pending"),
    ("applier", "_running_applier_children"),
    ("landing", "_running_git_writer_children"),
    ("tick", "apply_retry_at"),
    ("curator", "_active_pass"),
])
def test_exception_closes_owned_transaction(polling, monkeypatch, entry, dependency):
    db, reviewer, applier, curator, _ = polling
    modules = {"reviewer": reviewer, "applier": applier, "landing": applier,
               "tick": applier, "curator": curator}
    calls = {"reviewer": reviewer.run_evolve_pass, "applier": applier.run_evolve_apply_pass,
             "landing": applier.run_evolve_landing_pass, "tick": applier._serve_tick,
             "curator": curator.run_curator_pass}

    def fail(conn, *args):
        conn.execute("INSERT INTO events (session_id, kind, created_at) VALUES ('test', 'probe', 1)")
        raise RuntimeError("injected")

    monkeypatch.setattr(modules[entry], dependency, fail)
    with no_collection():
        before = db.legacy_connection_stats()["open"]
        with pytest.raises(RuntimeError, match="injected"):
            calls[entry]()
        assert db.legacy_connection_stats()["open"] == before
        with db.get_db() as control:
            control.execute("INSERT INTO events (session_id, kind, created_at) VALUES ('test', 'control', 2)")
        control.close()


def test_caller_owned_daemon_state_connection_remains_usable(polling):
    db, _, _, _, state = polling
    conn = db.get_db()
    try:
        state.claim_pass("curator", 60, conn=conn, now=100)
        state.last_run_at("curator", conn=conn)
        assert conn.execute("SELECT 1").fetchone()[0] == 1
    finally:
        conn.close()


def test_owned_connection_control_detects_missing_close(polling):
    db, _, _, _, _ = polling
    with no_collection():
        before = db.legacy_connection_stats()["open"]
        conn = db.get_db()
        assert db.legacy_connection_stats()["open"] == before + 1
        conn.close()
        assert db.legacy_connection_stats()["open"] == before


def test_nested_landing_and_queue_release_connections(polling, monkeypatch):
    db, _, applier, _, _ = polling
    monkeypatch.setattr(applier, "_running_git_writer_children", lambda conn: [])
    monkeypatch.setattr(applier, "_fetch_open_prs", lambda root: ([{"number": 1}], ""))
    monkeypatch.setattr(applier, "_gh_viewer_login", lambda root: ("owner", ""))
    monkeypatch.setattr(applier, "_pr_landing_action", lambda pr, owner: "wait")
    monkeypatch.setattr(applier, "_pr_ownership_wait_reason", lambda pr: "")
    monkeypatch.setattr(applier, "_pr_handoff_wait_reason", lambda conn, pr: "")
    monkeypatch.setattr(applier, "_land_applier_prs", lambda conn, queue, root: "")
    monkeypatch.setattr(applier, "_apply_pass_needed_now", lambda conn, queue, merged: False)
    with no_collection():
        before = db.legacy_connection_stats()["open"]
        for _ in range(5):
            assert applier._serve_tick() == "no_landing_work"
        assert db.legacy_connection_stats()["open"] == before


def test_dispatch_refusal_and_owned_helpers_close(polling, monkeypatch):
    db, reviewer, applier, curator, state = polling
    from threadkeeper.tools import skills

    monkeypatch.setattr(applier, "_ensure_repo_ready", lambda: (None, "repo_refused"))
    with no_collection():
        before = db.legacy_connection_stats()["open"]
        for call in (applier.apply_conflicted_pr, lambda: applier.apply_failing_pr({}),
                     applier.apply_roadmap_issue, lambda: applier.apply_evolve(1)):
            assert call() == "repo_refused"
        assert reviewer._latest_research(0) == (None, "")
        assert skills.curator_run() == "nothing_to_do"
        assert state.claim_pass("curator", 0, now=100)
        assert state.last_run_at("curator") == 100
        assert db.legacy_connection_stats()["open"] == before, list(db._LEGACY_CONNS.values())


def test_applier_loop_closes_eligibility_connection_before_dispatch_and_sleep(polling, monkeypatch):
    db, _, applier, _, _ = polling
    class StopLoop(Exception):
        pass

    with no_collection():
        before = db.legacy_connection_stats()["open"]
        def dispatch():
            assert db.legacy_connection_stats()["open"] == before
            return "no_landing_work"
        def sleep(delay):
            assert db.legacy_connection_stats()["open"] == before
            raise StopLoop
        monkeypatch.setattr(applier, "run_evolve_landing_pass", dispatch)
        monkeypatch.setattr(applier, "daemon_sleep", sleep)
        with pytest.raises(StopLoop):
            applier._serve_loop()


def test_curator_empty_pass_releases_nested_connections(polling):
    db, _, _, curator, _ = polling
    with no_collection():
        before = db.legacy_connection_stats()["open"]
        assert curator.run_curator_pass(force=True).startswith("below_threshold")
        assert db.legacy_connection_stats()["open"] == before


def test_applier_empty_pass_keeps_remote_reads_outside_write_transaction(polling, monkeypatch):
    db, _, applier, _, _ = polling
    monkeypatch.setattr(applier, "_ensure_repo_ready", lambda: (None, ""))
    monkeypatch.setattr(applier, "_applier_pr_queue", lambda root: ([], ""))
    monkeypatch.setattr(applier, "_land_applier_prs", lambda conn, queue, root: "")
    def candidates(conn, **kwargs):
        assert not conn.in_transaction
        return [], "", []
    monkeypatch.setattr(applier, "_open_roadmap_issue_candidates", candidates)
    monkeypatch.setattr(applier, "_pending_curator_reports", lambda conn: [])
    monkeypatch.setattr(applier, "_return_unlandable_suggestions", lambda conn: None)
    monkeypatch.setattr(applier, "_promoted_unapplied", lambda conn: [])
    with no_collection():
        before = db.legacy_connection_stats()["open"]
        assert applier.run_evolve_apply_pass(force=True).startswith("no_apply_work")
        assert db.legacy_connection_stats()["open"] == before


@pytest.mark.parametrize("spawn_result", ["task_id=child", "ERR refused"])
def test_reviewer_research_dispatch_closes_handoff_connection(
    polling, monkeypatch, tmp_path, spawn_result
):
    db, reviewer, _, _, _ = polling
    from threadkeeper.tools import spawn

    monkeypatch.setattr(reviewer, "_research_dir", lambda: tmp_path / "research")
    def launch(**kwargs):
        assert not db.legacy_connection_stats()["write_holders"]
        return spawn_result
    monkeypatch.setattr(spawn, "_spawn_impl", launch)
    with no_collection():
        before = db.legacy_connection_stats()["open"]
        result = reviewer._spawn_research(tmp_path, 1700000000)
        assert result.startswith("spawned research" if spawn_result.startswith("task")
                                 else "research_handoff_failed")
        assert db.legacy_connection_stats()["open"] == before


def test_curator_loop_closes_connection_when_active_query_fails(polling, monkeypatch):
    db, _, _, curator, _ = polling
    class StopLoop(Exception):
        pass
    class FailingQuery:
        def __init__(self):
            self.conn = db.get_db()
        def execute(self, *args):
            raise RuntimeError("injected query failure")
        def close(self):
            self.conn.close()
    monkeypatch.setattr(curator, "get_db", FailingQuery)
    monkeypatch.setattr(curator, "run_curator_pass", lambda **kwargs: "not_due")
    monkeypatch.setattr(curator, "_idle_wait_s", lambda out: 1)
    with no_collection():
        before = db.legacy_connection_stats()["open"]
        def sleep(delay):
            assert db.legacy_connection_stats()["open"] == before
            raise StopLoop
        monkeypatch.setattr(curator, "daemon_sleep", sleep)
        with pytest.raises(StopLoop):
            curator._serve_loop()
