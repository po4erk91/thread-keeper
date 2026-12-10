"""Daemon-thread liveness, stale-pass, and restart coverage (#114)."""
from __future__ import annotations

import threading
import time


def _loop(snapshot, loop_id: str):
    return {row["id"]: row for row in snapshot["loops"]}[loop_id]


def test_daemon_health_is_recreated_during_schema_migration(mp_with_cid):
    pkg = mp_with_cid("33334444-5555-6666-7777-888899990000")
    db = pkg["db"]
    conn = db.get_db()
    conn.execute("DROP TABLE daemon_health")
    conn.execute(f"PRAGMA user_version = {db.CURRENT_SCHEMA_VERSION}")
    conn.commit()
    conn.close()

    db._BOOTSTRAPPED = False
    db.bootstrap_db()

    conn = db.get_db()
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == (
            db.CURRENT_SCHEMA_VERSION
        )
        assert conn.execute(
            "SELECT 1 FROM sqlite_master "
            "WHERE type='table' AND name='daemon_health'"
        ).fetchone()
    finally:
        conn.close()


def test_enabled_missing_thread_reports_dead(mp_with_cid):
    pkg = mp_with_cid("33334444-5555-6666-7777-888899990000")
    pkg["config"].EXTRACT_INTERVAL_S = 10

    from threadkeeper.agent_status import agent_status_snapshot

    loop = _loop(agent_status_snapshot(refresh=False), "extract")
    assert loop["enabled"] is True
    assert loop["thread_alive"] is False
    assert loop["verdict"] == "dead"


def test_disabled_daemon_is_disabled_not_dead(mp_with_cid):
    pkg = mp_with_cid("33334444-5555-6666-7777-888899990000")
    pkg["config"].EXTRACT_INTERVAL_S = 0

    from threadkeeper.agent_status import agent_status_snapshot

    loop = _loop(agent_status_snapshot(refresh=False), "extract")
    assert loop["thread_alive"] is False
    assert loop["verdict"] == "disabled"


def test_running_single_flight_past_grace_reports_stale(mp_with_cid, monkeypatch):
    pkg = mp_with_cid("33334444-5555-6666-7777-888899990000")
    pkg["config"].EXTRACT_INTERVAL_S = 10
    now = int(time.time())
    conn = pkg["db"].get_db()
    conn.execute(
        "INSERT INTO events (session_id, kind, target, summary, created_at) "
        "VALUES ('s', 'extract_pass', '', 'extract_running n=1', ?)",
        (now - 1,),
    )
    conn.commit()

    import threadkeeper.agent_status as status

    monkeypatch.setattr(
        status,
        "daemon_thread_status",
        lambda name: {"thread_alive": True, "thread_started_at": now - 31},
    )
    loop = _loop(status.agent_status_snapshot(refresh=False), "extract")
    assert loop["thread_alive"] is True
    assert loop["last_success_age_s"] >= 31
    assert loop["verdict"] == "stale"


def test_supervisor_restarts_dead_thread_and_clears_stale(mp_with_cid, monkeypatch):
    pkg = mp_with_cid("33334444-5555-6666-7777-888899990000")
    cfg = pkg["config"]
    cfg.EXTRACT_INTERVAL_S = 10
    cfg.BACKGROUND_DAEMONS_ALLOWED = True
    cfg.SEMANTIC_AVAILABLE = True
    now = int(time.time())
    conn = pkg["db"].get_db()
    conn.execute(
        "INSERT INTO events (session_id, kind, target, summary, created_at) "
        "VALUES ('s', 'extract_pass', '', 'completed', ?)",
        (now - 100,),
    )
    conn.commit()

    import threadkeeper.agent_status as status
    import threadkeeper.daemon_liveness as liveness
    import threadkeeper.daemon_supervisor as supervisor
    import threadkeeper.extract_daemon as extract

    extract._started = True  # reproduces the old permanent-latch failure mode
    monkeypatch.setattr(
        status,
        "daemon_thread_status",
        lambda name: {"thread_alive": True, "thread_started_at": now - 100},
    )
    assert _loop(status.agent_status_snapshot(refresh=False), "extract")["verdict"] == "stale"

    stop = threading.Event()
    monkeypatch.setattr(extract, "_serve_loop", stop.wait)
    monkeypatch.setattr(status, "daemon_thread_status", liveness.daemon_thread_status)
    result = supervisor.supervise_once(now=now)
    try:
        loop = _loop(status.agent_status_snapshot(refresh=False), "extract")
        assert result["restarted"] >= 1
        assert loop["thread_alive"] is True
        assert loop["verdict"] == "ok"
        assert extract._started is True
    finally:
        stop.set()
        thread = liveness.daemon_thread("extract_daemon")
        if thread is not None:
            thread.join(timeout=1)
        extract._started = False


def test_host_starters_are_supervised_or_explicitly_excluded():
    from threadkeeper.agent_status import _DAEMON_BINDINGS, _LOOP_DEFS
    from threadkeeper.host import _DAEMON_STARTERS, _SUPERVISION_EXCLUSIONS

    assert {loop["id"] for loop in _LOOP_DEFS} == set(_DAEMON_BINDINGS)
    assert ("ingest", "_start_background_ingester") in {
        (module, starter) for _, module, starter in _DAEMON_BINDINGS.values()
    }
    supervised = {(module, starter) for _, module, starter in _DAEMON_BINDINGS.values()}
    starters = set(_DAEMON_STARTERS)
    assert starters == (supervised & starters) | set(_SUPERVISION_EXCLUSIONS)
    assert not (supervised & set(_SUPERVISION_EXCLUSIONS))
    assert all(_SUPERVISION_EXCLUSIONS.values())


def test_safety_enable_conditions(mp_with_cid, monkeypatch):
    pkg = mp_with_cid("33334444-5555-6666-7777-888899990000")
    from threadkeeper.agent_status import _LOOP_DEFS, daemon_enabled

    cfg = pkg["config"]
    monkeypatch.setattr(cfg, "BACKGROUND_DAEMONS_ALLOWED", True)
    for loop in (item for item in _LOOP_DEFS if item.get("enable_any")):
        monkeypatch.setattr(cfg, loop["interval"], 10)
        for name in loop["enable_any"]:
            monkeypatch.setattr(cfg, name, 0)
        assert not daemon_enabled(loop, cfg)
        for name in loop["enable_any"]:
            monkeypatch.setattr(cfg, name, 1)
            assert daemon_enabled(loop, cfg)
            monkeypatch.setattr(cfg, name, 0)
        monkeypatch.setattr(cfg, loop["enable_any"][0], 1)
        monkeypatch.setattr(cfg, loop["interval"], 0)
        assert not daemon_enabled(loop, cfg)
        monkeypatch.setattr(cfg, loop["interval"], 10)
        monkeypatch.setattr(cfg, "BACKGROUND_DAEMONS_ALLOWED", False)
        assert not daemon_enabled(loop, cfg)
        monkeypatch.setattr(cfg, "BACKGROUND_DAEMONS_ALLOWED", True)


def test_safety_supervisor_recovers_stale_flags_and_status_is_passive(mp_with_cid, monkeypatch):
    import importlib

    pkg = mp_with_cid("33334444-5555-6666-7777-888899990000")
    from threadkeeper import agent_status, daemon_supervisor

    cfg = pkg["config"]
    monkeypatch.setattr(cfg, "BACKGROUND_DAEMONS_ALLOWED", True)
    monkeypatch.setattr(cfg, "DAEMON_HOST_ENABLED", True)
    monkeypatch.setattr(cfg, "PROCESS_ROLE", "server")
    safety = [loop for loop in agent_status._LOOP_DEFS if loop.get("enable_any")]
    monkeypatch.setattr(agent_status, "_LOOP_DEFS", tuple(safety))
    alive = {loop["id"]: False for loop in safety}
    calls = []
    now = int(time.time())
    for loop in safety:
        module = importlib.import_module("threadkeeper." + loop["starter_module"])
        monkeypatch.setattr(cfg, loop["interval"], 10)
        monkeypatch.setattr(module, loop["interval"], 10)
        monkeypatch.setattr(module, "BACKGROUND_DAEMONS_ALLOWED", True)
        monkeypatch.setattr(module, "_started", True)
        for key in loop["enable_any"]:
            monkeypatch.setattr(cfg, key, 0)
            monkeypatch.setattr(module, key, 0)
        key = loop["enable_any"][-1]
        monkeypatch.setattr(cfg, key, 1)
        monkeypatch.setattr(module, key, 1)
        monkeypatch.setattr(module, "daemon_thread_alive", lambda name: alive[name])
        def start(name, target):
            calls.append(name)
            alive[name] = True
        monkeypatch.setattr(module, "start_daemon_thread", start)

    monkeypatch.setattr(daemon_supervisor, "daemon_thread_status", lambda name: {
        "thread_alive": alive[name], "thread_started_at": now if alive[name] else None,
    })
    monkeypatch.setattr(agent_status, "daemon_thread_status", lambda name: {
        "thread_alive": False, "thread_started_at": None,
    })
    before = agent_status.agent_status_snapshot(refresh=False)
    assert all(_loop(before, loop["id"])["verdict"] == "dead" for loop in safety)
    assert calls == []
    assert daemon_supervisor.supervise_once(now=now)["restarted"] == 2
    after = agent_status.agent_status_snapshot(refresh=False)
    assert all(_loop(after, loop["id"])["verdict"] == "ok" for loop in safety)
    assert daemon_supervisor.supervise_once(now=now)["restarted"] == 0
    for loop in safety:
        module = importlib.import_module("threadkeeper." + loop["starter_module"])
        getattr(module, loop["starter_name"])()
    conn = pkg["db"].get_db()
    try:
        events = conn.execute(
            "SELECT target FROM events WHERE kind='daemon_restarted' ORDER BY target"
        ).fetchall()
        assert [row["target"] for row in events] == ["memory_guard", "spawn_budget"]
    finally:
        conn.close()
    assert sorted(calls) == ["memory_guard", "spawn_budget"]
    for loop in safety:
        alive[loop["id"]] = False
        monkeypatch.setattr(cfg, loop["enable_any"][-1], 0)
        module = importlib.import_module("threadkeeper." + loop["starter_module"])
        monkeypatch.setattr(module, loop["enable_any"][-1], 0)
        getattr(module, loop["starter_name"])()
    assert daemon_supervisor.supervise_once(now=now)["restarted"] == 0
    disabled = agent_status.agent_status_snapshot(refresh=False)
    assert all(_loop(disabled, loop["id"])["verdict"] == "disabled" for loop in safety)
    assert len(calls) == 2
