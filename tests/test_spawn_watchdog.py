"""Wall-clock watchdog for spawned children (#80).

A child that hangs while still alive stalls its loop's single-flight slot and
burns tokens forever. The budget daemon's sweep (`_refresh_all_running`) reaps
any pid>0 row that has outlived `SPAWN_MAX_RUNTIME_S`: it records `ended_at` +
the timeout sentinel `return_code` first (so the loop's single-flight releases
and the wrapper's own exit record cannot replace it), then SIGTERM → grace →
SIGKILL.

The real-kill test launches a genuinely detached sleeper (double-fork +
setsid, re-parented to init) so the watchdog's `os.waitpid`-based `alive()`
check can't reap it out from under the test, then asserts the sweep actually
kills it. The remaining cases mock the kill (using this process's own live
pid) to exercise the single-flight release / idempotency / disable semantics
without process-management flakiness.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time

import pytest


_FAKE_CID = "33334444-5555-6666-7777-888899990000"


@pytest.fixture(autouse=True)
def _disable_timeout_retry_by_default(monkeypatch):
    # Most watchdog tests assert the kill/row-closing path only. Keep them from
    # launching a real child after timeout; retry-specific tests opt back in.
    monkeypatch.setenv("THREADKEEPER_SPAWN_TIMEOUT_RETRY_LIMIT", "0")


def _tool(pkg, name):
    return pkg["mcp"]._tool_manager._tools[name].fn


def _txt(res):
    if isinstance(res, str):
        return res
    return "\n".join(
        c.text for c in res.content if getattr(c, "type", None) == "text"
    )


def _insert_running(pkg, task_id, pid, started_at, prompt="test"):
    """Insert a running (ended_at NULL) task with an explicit pid + age."""
    conn = pkg["db"].get_db()
    conn.execute(
        "INSERT INTO tasks (id, pid, parent_cid, spawned_cid, cwd, prompt, "
        "started_at, ended_at, rss_kb, rss_updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?)",
        (task_id, pid, _FAKE_CID, f"child-{task_id}", "/tmp", prompt,
         started_at, None, None, started_at),
    )
    conn.commit()
    return conn


def _record_test_policy(conn, task_id):
    from threadkeeper.launch_policy import record_launch_policy
    from threadkeeper.curator import _curator_launch_for_continuation
    child_cid = conn.execute('SELECT spawned_cid FROM tasks WHERE id=?', (task_id,)).fetchone()[0]
    conn.execute(
        'INSERT INTO child_memory_grants VALUES (?,?,?,?,?,?,?)',
        (child_cid, task_id, 'a' * 64, 'read_only', '', 'spawned', 1),
    )
    record_launch_policy(
        conn, task_id, child_cid, access='read_only', namespace='', origin='spawned',
        allowed_tools=[], native_tools=None,
        profile={'THREADKEEPER_TOOL_PROFILE': 'full', 'THREADKEEPER_TOOL_PARENT_ALLOWLIST': ''},
        curator_launch=_curator_launch_for_continuation(conn, task_id),
        adapter_digest='a' * 64,
    )
    conn.commit()


def _spawn_detached_sleeper() -> int:
    """Start a long-lived sleeper that is NOT this process's waitable child.

    A launcher forks a setsid'd sleeper, prints its pid, then exits — so the
    sleeper re-parents to init/launchd and `alive()`'s opportunistic
    `os.waitpid` never reaps it. Returns the sleeper's pid."""
    code = (
        "import os,sys,time\n"
        "r=os.fork()\n"
        "if r>0:\n"
        "    sys.stdout.write(str(r)); sys.stdout.flush(); os._exit(0)\n"
        "os.setsid()\n"
        "os.close(0); os.close(1); os.close(2)\n"
        "time.sleep(300)\n"
    )
    out = subprocess.check_output([sys.executable, "-c", code], text=True)
    return int(out.strip())


def _wait_dead(pid: int, timeout: float = 10.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except OSError:
            return True
        time.sleep(0.2)
    return False


# ─────────────────────────────────────────────────────────────────────
# Real kill path — seed an old running row with a live pid, run the sweep.
# ─────────────────────────────────────────────────────────────────────

def test_watchdog_kills_overcap_child(mp_with_cid, monkeypatch):
    monkeypatch.setenv("THREADKEEPER_SPAWN_BUDGET_MB", "3072")
    monkeypatch.setenv("THREADKEEPER_SPAWN_MAX_RUNTIME_S", "60")
    monkeypatch.setenv("THREADKEEPER_SPAWN_KILL_GRACE_S", "5")
    pkg = mp_with_cid(_FAKE_CID)

    import threadkeeper.spawn_budget as sb

    pid = _spawn_detached_sleeper()
    try:
        old = int(time.time()) - 200  # older than the 60s cap
        conn = _insert_running(pkg, "tk_hung", pid, old)

        sb._refresh_all_running(conn)

        row = conn.execute(
            "SELECT ended_at, return_code FROM tasks WHERE id='tk_hung'"
        ).fetchone()
        assert row["ended_at"] is not None
        assert row["return_code"] == sb.SPAWN_TIMEOUT_RETURN_CODE
        # Single-flight releases: an ended row no longer counts as running.
        assert sb._running_tasks_rss(conn) == 0
        event = conn.execute(
            "SELECT 1 FROM events WHERE kind='spawn_timeout' AND target='tk_hung'"
        ).fetchone()
        assert event is not None
        assert _wait_dead(pid), "watchdog did not actually kill the child"
    finally:
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, OSError):
            pass


def test_watchdog_releases_applier_single_flight(mp_with_cid, monkeypatch):
    """A timed-out applier child stops being reported by the applier
    single-flight check, so the loop can spawn again."""
    monkeypatch.setenv("THREADKEEPER_SPAWN_BUDGET_MB", "3072")
    monkeypatch.setenv("THREADKEEPER_SPAWN_MAX_RUNTIME_S", "60")
    pkg = mp_with_cid(_FAKE_CID)

    import threadkeeper.spawn_budget as sb
    from threadkeeper.evolve_applier import (
        _running_applier_children,
        EVOLVE_APPLY_PROMPT_PREFIX,
    )

    # Don't actually signal — pid is THIS test process (guaranteed alive).
    killed: list[int] = []
    monkeypatch.setattr(sb, "_terminate_tree",
                        lambda pid, grace: killed.append(pid))

    old = int(time.time()) - 200
    conn = _insert_running(
        pkg, "tk_appl", os.getpid(), old,
        prompt=EVOLVE_APPLY_PROMPT_PREFIX + " ISSUE #999 ...",
    )

    # Before the sweep the hung child pins the applier single-flight slot.
    assert "tk_appl" in _running_applier_children(conn)

    sb._refresh_all_running(conn)

    # After: killed, closed, and the slot is free.
    assert killed == [os.getpid()]
    row = conn.execute(
        "SELECT ended_at, return_code FROM tasks WHERE id='tk_appl'"
    ).fetchone()
    assert row["ended_at"] is not None
    assert row["return_code"] == sb.SPAWN_TIMEOUT_RETURN_CODE
    assert "tk_appl" not in _running_applier_children(conn)


def test_timeout_verdict_survives_wrapper_recording_first(mp_with_cid, monkeypatch):
    """The wrapper records the signal exit before it exits, and the watchdog
    waits for that exit. The timeout verdict must still win and start the
    continuation."""
    monkeypatch.setenv("THREADKEEPER_SPAWN_BUDGET_MB", "3072")
    monkeypatch.setenv("THREADKEEPER_SPAWN_MAX_RUNTIME_S", "60")
    monkeypatch.setenv("THREADKEEPER_SPAWN_TIMEOUT_RETRY_LIMIT", "1")
    pkg = mp_with_cid(_FAKE_CID)

    import threadkeeper._spawn_wrap as wrap
    import threadkeeper.spawn_budget as sb
    import threadkeeper.tools.spawn as spawn_mod

    db_path = str(pkg["config"].DB_PATH)

    def wrapper_records_signal_exit(pid, grace):
        wrap._record(db_path, "tk_wrapped", -signal.SIGTERM)

    monkeypatch.setattr(sb, "_terminate_tree", wrapper_records_signal_exit)
    calls: list[dict] = []
    monkeypatch.setattr(
        spawn_mod, "_spawn_impl",
        lambda **kw: calls.append(kw) or "ok task=tk_continued pid=1",
    )
    conn = _insert_running(pkg, "tk_wrapped", os.getpid(),
                           int(time.time()) - 200)
    pkg["identity"]._ensure_session(conn)
    conn.commit()
    _record_test_policy(conn, "tk_wrapped")

    sb._refresh_all_running(conn)

    row = conn.execute(
        "SELECT return_code, ended_at, timeout_respawned_as FROM tasks "
        "WHERE id='tk_wrapped'"
    ).fetchone()
    assert row["return_code"] == sb.SPAWN_TIMEOUT_RETURN_CODE
    assert row["ended_at"] is not None
    assert conn.execute(
        "SELECT 1 FROM events WHERE kind='spawn_timeout' AND target='tk_wrapped'"
    ).fetchone() is not None
    assert len(calls) == 1
    assert row["timeout_respawned_as"] == "tk_continued"


def test_watchdog_does_not_kill_when_verdict_cannot_be_recorded(
    mp_with_cid, monkeypatch
):
    monkeypatch.setenv("THREADKEEPER_SPAWN_BUDGET_MB", "3072")
    monkeypatch.setenv("THREADKEEPER_SPAWN_MAX_RUNTIME_S", "60")
    pkg = mp_with_cid(_FAKE_CID)

    import sqlite3
    import threadkeeper.spawn_budget as sb

    killed: list[int] = []
    monkeypatch.setattr(sb, "_terminate_tree",
                        lambda pid, grace: killed.append(pid))

    def locked(*_args):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(sb, "_record_timeout_verdict", locked)
    conn = _insert_running(pkg, "tk_locked", os.getpid(),
                           int(time.time()) - 200)

    sb._refresh_all_running(conn)

    assert killed == []
    row = conn.execute(
        "SELECT ended_at, return_code FROM tasks WHERE id='tk_locked'"
    ).fetchone()
    assert row["ended_at"] is None and row["return_code"] is None


def test_watchdog_immediately_respawns_with_continuation_prompt(
    mp_with_cid, monkeypatch
):
    monkeypatch.setenv("THREADKEEPER_SPAWN_BUDGET_MB", "3072")
    monkeypatch.setenv("THREADKEEPER_SPAWN_MAX_RUNTIME_S", "60")
    monkeypatch.setenv("THREADKEEPER_SPAWN_TIMEOUT_RETRY_LIMIT", "2")
    pkg = mp_with_cid(_FAKE_CID)

    import threadkeeper.spawn_budget as sb
    import threadkeeper.tools.spawn as spawn_mod

    killed: list[int] = []
    calls: list[dict] = []
    monkeypatch.setattr(sb, "_terminate_tree",
                        lambda pid, grace: killed.append(pid))

    def fake_spawn(**kwargs):
        calls.append(kwargs)
        return (
            "ok task=tk_retry pid=123 child_cid=abcd1234 "
            "parent_cid=33334444 perm=auto mode=headless log=/tmp/x"
        )

    monkeypatch.setattr(spawn_mod, "_spawn_impl", fake_spawn)

    old = int(time.time()) - 200
    conn = _insert_running(
        pkg, "tk_hung_retry", os.getpid(), old,
        prompt="Original assignment: repair the branch",
    )
    pkg["identity"]._ensure_session(conn)
    conn.execute(
        "UPDATE tasks SET role=?, write_origin=?, permission_mode=?, "
        "extra_allowed_tools=?, capture_output=?, visible=?, slim=?, "
        "model=?, effort=?, append_system=?, chosen_cli=?, retry_attempt=? "
        "WHERE id=?",
        (
            "evolve_applier", "evolve_apply", "bypassPermissions",
            "Bash(git *)", 1, 0, 1, "sonnet", "high", "extra sys", "codex", 0,
            "tk_hung_retry",
        ),
    )
    conn.commit()
    _record_test_policy(conn, "tk_hung_retry")

    sb._refresh_all_running(conn)

    assert killed == [os.getpid()]
    assert len(calls) == 1
    call = calls[0]
    assert call["retry_of"] == "tk_hung_retry"
    assert call["retry_root"] == "tk_hung_retry"
    assert call["retry_attempt"] == 1
    assert call["parent_cid_override"] == _FAKE_CID
    assert call["role"] == "evolve_applier"
    assert call["write_origin"] == "evolve_apply"
    assert call["permission_mode"] == "bypassPermissions"
    # The continuation of an admitted privileged child keeps its authority;
    # without the private capability the public gate would refuse it.
    assert call["_bypass_capability"] is spawn_mod._EVOLVE_BYPASS_CAPABILITY
    assert call["extra_allowed_tools"] == "Bash(git *)"
    assert call["capture_output"] is True
    assert call["visible"] is False
    assert call["slim"] is True
    assert call["model"] == "sonnet"
    assert call["effort"] == "high"
    assert call["append_system"] == "extra sys"
    assert call["cli"] == "codex"
    assert "Continue the same assignment" in call["prompt"]
    assert "Original assignment: repair the branch" in call["prompt"]

    row = conn.execute(
        "SELECT ended_at, return_code, timeout_respawned_as "
        "FROM tasks WHERE id='tk_hung_retry'"
    ).fetchone()
    assert row["ended_at"] is not None
    assert row["return_code"] == sb.SPAWN_TIMEOUT_RETURN_CODE
    assert row["timeout_respawned_as"] == "tk_retry"
    ev = conn.execute(
        "SELECT summary FROM events WHERE kind='spawn_timeout_retry' "
        "AND target='tk_hung_retry'"
    ).fetchone()
    assert ev is not None
    assert "respawned_as=tk_retry" in ev["summary"]


def test_watchdog_restores_only_recorded_curator_launch_authority(
    mp_with_cid, monkeypatch,
):
    monkeypatch.setenv("THREADKEEPER_SPAWN_BUDGET_MB", "3072")
    monkeypatch.setenv("THREADKEEPER_SPAWN_MAX_RUNTIME_S", "60")
    monkeypatch.setenv("THREADKEEPER_SPAWN_TIMEOUT_RETRY_LIMIT", "1")
    pkg = mp_with_cid(_FAKE_CID)

    import threadkeeper.curator as curator
    import threadkeeper.spawn_budget as sb
    import threadkeeper.tools.spawn as spawn_mod

    reports_dir = pkg["tmp"] / "curator-reports"
    monkeypatch.setattr(curator, "CURATOR_REPORTS_DIR", reports_dir)
    pass_id = "continuation-pass"
    snapshot_dir = reports_dir / "snapshots" / pass_id
    snapshot_dir.mkdir(parents=True)
    launch = curator._new_curator_launch(pass_id, snapshot_dir, 0, 0)
    calls: list[dict] = []
    monkeypatch.setattr(sb, "_terminate_tree", lambda *_args: None)
    monkeypatch.setattr(
        spawn_mod,
        "_spawn_impl",
        lambda **kwargs: calls.append(kwargs) or "ok task=tk_retry",
    )

    old = int(time.time()) - 200
    conn = _insert_running(pkg, "tk_curator_retry", os.getpid(), old)
    conn.execute(
        "UPDATE tasks SET role='curator', write_origin='curator' "
        "WHERE id='tk_curator_retry'"
    )
    curator._record_curator_child_launch(
        conn, launch, "tk_curator_retry", "child-tk_curator_retry",
    )
    conn.commit()
    _record_test_policy(conn, "tk_curator_retry")

    sb._refresh_all_running(conn)

    assert len(calls) == 1
    retried_launch = calls[0]["_curator_launch"]
    assert retried_launch.pass_id == pass_id
    assert retried_launch.snapshot_dir == snapshot_dir


def test_watchdog_retry_limit_stops_infinite_restart(mp_with_cid, monkeypatch):
    monkeypatch.setenv("THREADKEEPER_SPAWN_MAX_RUNTIME_S", "60")
    monkeypatch.setenv("THREADKEEPER_SPAWN_TIMEOUT_RETRY_LIMIT", "1")
    pkg = mp_with_cid(_FAKE_CID)

    import threadkeeper.spawn_budget as sb
    import threadkeeper.tools.spawn as spawn_mod

    killed: list[int] = []
    calls: list[dict] = []
    monkeypatch.setattr(sb, "_terminate_tree",
                        lambda pid, grace: killed.append(pid))
    monkeypatch.setattr(spawn_mod, "_spawn_impl",
                        lambda **kwargs: calls.append(kwargs) or "ok task=tk_x")

    old = int(time.time()) - 200
    conn = _insert_running(pkg, "tk_retry_done", os.getpid(), old)
    pkg["identity"]._ensure_session(conn)
    conn.execute(
        "UPDATE tasks SET retry_root=?, retry_attempt=? WHERE id=?",
        ("tk_root", 1, "tk_retry_done"),
    )
    conn.commit()

    sb._refresh_all_running(conn)

    assert killed == [os.getpid()]
    assert calls == []
    ev = conn.execute(
        "SELECT summary FROM events WHERE kind='spawn_timeout_retry_skipped' "
        "AND target='tk_retry_done'"
    ).fetchone()
    assert ev is not None
    assert "attempts_exhausted" in ev["summary"]


def test_watchdog_is_idempotent(mp_with_cid, monkeypatch):
    """A second sweep over an already-reaped row neither re-kills nor
    rewrites the row."""
    monkeypatch.setenv("THREADKEEPER_SPAWN_MAX_RUNTIME_S", "60")
    pkg = mp_with_cid(_FAKE_CID)

    import threadkeeper.spawn_budget as sb
    killed: list[int] = []
    monkeypatch.setattr(sb, "_terminate_tree",
                        lambda pid, grace: killed.append(pid))

    old = int(time.time()) - 200
    conn = _insert_running(pkg, "tk_once", os.getpid(), old)

    sb._refresh_all_running(conn)
    first = conn.execute(
        "SELECT ended_at, return_code FROM tasks WHERE id='tk_once'"
    ).fetchone()
    assert first["ended_at"] is not None

    sb._refresh_all_running(conn)  # already ended → not re-selected
    second = conn.execute(
        "SELECT ended_at, return_code FROM tasks WHERE id='tk_once'"
    ).fetchone()
    assert second["ended_at"] == first["ended_at"]
    assert len(killed) == 1  # killed exactly once


def test_watchdog_disabled_when_zero(mp_with_cid, monkeypatch):
    """Cap=0 disables the watchdog — an old running child is left untouched
    (no surprise kills on upgrade)."""
    monkeypatch.setenv("THREADKEEPER_SPAWN_BUDGET_MB", "3072")
    monkeypatch.setenv("THREADKEEPER_SPAWN_MAX_RUNTIME_S", "0")
    pkg = mp_with_cid(_FAKE_CID)

    import threadkeeper.spawn_budget as sb
    killed: list[int] = []
    monkeypatch.setattr(sb, "_terminate_tree",
                        lambda pid, grace: killed.append(pid))

    old = int(time.time()) - 100_000  # ancient
    conn = _insert_running(pkg, "tk_keep", os.getpid(), old)

    sb._refresh_all_running(conn)

    row = conn.execute(
        "SELECT ended_at, return_code FROM tasks WHERE id='tk_keep'"
    ).fetchone()
    assert row["ended_at"] is None
    assert killed == []


def test_young_child_not_reaped(mp_with_cid, monkeypatch):
    """A child within the cap is never killed."""
    monkeypatch.setenv("THREADKEEPER_SPAWN_MAX_RUNTIME_S", "3600")
    pkg = mp_with_cid(_FAKE_CID)

    import threadkeeper.spawn_budget as sb
    killed: list[int] = []
    monkeypatch.setattr(sb, "_terminate_tree",
                        lambda pid, grace: killed.append(pid))

    young = int(time.time()) - 30
    conn = _insert_running(pkg, "tk_young", os.getpid(), young)

    sb._refresh_all_running(conn)

    row = conn.execute(
        "SELECT ended_at FROM tasks WHERE id='tk_young'"
    ).fetchone()
    assert row["ended_at"] is None
    assert killed == []


# ─────────────────────────────────────────────────────────────────────
# Observability — timed-out children are surfaced, not silent.
# ─────────────────────────────────────────────────────────────────────

def test_dashboard_reports_timed_out_tasks(mp_with_cid, monkeypatch):
    pkg = mp_with_cid(_FAKE_CID)
    import threadkeeper.spawn_budget as sb
    conn = pkg["db"].get_db()
    now = int(time.time())
    conn.execute(
        "INSERT INTO tasks (id, pid, parent_cid, spawned_cid, cwd, prompt, "
        "started_at, ended_at, return_code) VALUES (?,?,?,?,?,?,?,?,?)",
        ("tk_to", 0, _FAKE_CID, "c", "/tmp", "test",
         now - 5000, now - 100, sb.SPAWN_TIMEOUT_RETURN_CODE),
    )
    conn.commit()

    txt = _txt(_tool(pkg, "mp_dashboard")())
    assert "tasks_timed_out=1" in txt


def test_agent_status_reports_timed_out(mp_with_cid, monkeypatch):
    pkg = mp_with_cid(_FAKE_CID)
    import threadkeeper.spawn_budget as sb
    from threadkeeper.agent_status import (
        agent_status_snapshot,
        format_agent_status,
    )
    conn = pkg["db"].get_db()
    now = int(time.time())
    conn.execute(
        "INSERT INTO tasks (id, pid, parent_cid, spawned_cid, cwd, prompt, "
        "started_at, ended_at, return_code) VALUES (?,?,?,?,?,?,?,?,?)",
        ("tk_to2", 0, _FAKE_CID, "c", "/tmp", "test",
         now - 5000, now - 100, sb.SPAWN_TIMEOUT_RETURN_CODE),
    )
    conn.commit()

    snap = agent_status_snapshot(refresh=False)
    assert snap["timed_out_count"] == 1
    assert "timed_out=1" in format_agent_status(snap)


def test_refresh_all_running_enforce_false_skips_kill_and_respawn(
    mp_with_cid, monkeypatch
):
    monkeypatch.setenv("THREADKEEPER_SPAWN_MAX_RUNTIME_S", "60")
    pkg = mp_with_cid(_FAKE_CID)

    import threadkeeper.spawn_budget as sb

    reap_calls: list = []
    respawn_calls: list = []
    monkeypatch.setattr(
        sb, "_reap_timed_out",
        lambda conn, row, now: reap_calls.append(row["id"]) or True,
    )
    monkeypatch.setattr(
        sb, "_respawn_timed_out",
        lambda conn, row, age: respawn_calls.append(row["id"]),
    )

    old = int(time.time()) - 200
    conn = _insert_running(pkg, "tk_enforce", os.getpid(), old)

    sb._refresh_all_running(conn, enforce=False)

    assert reap_calls == []
    assert respawn_calls == []
    row = conn.execute(
        "SELECT ended_at FROM tasks WHERE id='tk_enforce'"
    ).fetchone()
    assert row["ended_at"] is None

    sb._refresh_all_running(conn)

    assert len(reap_calls) == 1


def test_watchdog_continuation_inherits_curator_pass_identity(
    mp_with_cid, monkeypatch,
):
    monkeypatch.setenv("THREADKEEPER_SPAWN_MAX_RUNTIME_S", "60")
    monkeypatch.setenv("THREADKEEPER_SPAWN_TIMEOUT_RETRY_LIMIT", "2")
    pkg = mp_with_cid(_FAKE_CID)

    import threadkeeper.curator as curator
    import threadkeeper.spawn_budget as sb
    import threadkeeper.tools.spawn as spawn_mod

    monkeypatch.setattr(sb, "_terminate_tree", lambda pid, grace: None)
    seen: list[object] = []

    def fake_spawn(**kwargs):
        seen.append(kwargs["_curator_launch"])
        return "ok task=tk_curator_cont pid=321 child_cid=abcd perm=auto"

    monkeypatch.setattr(spawn_mod, "_spawn_impl", fake_spawn)
    monkeypatch.delenv("THREADKEEPER_CURATOR_PASS_ID", raising=False)
    conn = _insert_running(
        pkg, "tk_curator_batch", os.getpid(), int(time.time()) - 200,
        prompt="You are an autonomous CURATOR for thread-keeper",
    )
    conn.execute(
        "UPDATE tasks SET role='curator', write_origin='curator' "
        "WHERE id='tk_curator_batch'"
    )
    launch = curator._new_curator_launch("20260927T101010", None, 0, 0)
    curator._record_curator_child_launch(
        conn, launch, "tk_curator_batch", "child-tk_curator_batch",
    )
    conn.commit()
    _record_test_policy(conn, "tk_curator_batch")
    pkg["identity"]._ensure_session(conn)

    sb._refresh_all_running(conn)

    assert len(seen) == 1
    assert seen[0].pass_id == "20260927T101010"
    assert "THREADKEEPER_CURATOR_PASS_ID" not in os.environ


def test_watchdog_leaves_model_router_retry_to_its_loop(mp_with_cid, monkeypatch):
    monkeypatch.setenv("THREADKEEPER_SPAWN_BUDGET_MB", "3072")
    monkeypatch.setenv("THREADKEEPER_SPAWN_MAX_RUNTIME_S", "60")
    monkeypatch.setenv("THREADKEEPER_SPAWN_TIMEOUT_RETRY_LIMIT", "2")
    pkg = mp_with_cid(_FAKE_CID)

    import threadkeeper.spawn_budget as sb
    import threadkeeper.tools.spawn as spawn_mod

    killed: list[int] = []
    calls: list[dict] = []
    monkeypatch.setattr(sb, "_terminate_tree", lambda pid, grace: killed.append(pid))
    monkeypatch.setattr(spawn_mod, "_spawn_impl", lambda **kwargs: calls.append(kwargs))

    conn = _insert_running(pkg, "tk_router_hung", os.getpid(), int(time.time()) - 200,
                           prompt="You are a MODEL ROUTER")
    pkg["identity"]._ensure_session(conn)
    conn.execute("UPDATE tasks SET role='model_router' WHERE id='tk_router_hung'")
    conn.commit()

    sb._refresh_all_running(conn)

    assert killed == [os.getpid()]
    assert calls == []
    event = conn.execute(
        "SELECT summary FROM events WHERE kind='spawn_timeout_retry_skipped' "
        "AND target='tk_router_hung'").fetchone()
    assert event is not None
    assert "model_router" in event["summary"]



@pytest.mark.parametrize("case", ["exhausted", "disabled", "refused", "continued", "self_managed", "self_managed_disabled"])
def test_terminal_timeout_reaches_failure_views(mp_with_cid, monkeypatch, case):
    monkeypatch.setenv("THREADKEEPER_SPAWN_MAX_RUNTIME_S", "60")
    monkeypatch.setenv("THREADKEEPER_SPAWN_TIMEOUT_RETRY_LIMIT", "0" if case in {"disabled", "self_managed_disabled"} else "1")
    monkeypatch.setenv("THREADKEEPER_NOTIFY_POLL_S", "30")
    pkg = mp_with_cid(_FAKE_CID)
    from threadkeeper import agent_status, notify, spawn_budget as sb
    import threadkeeper.tools.spawn as spawn_mod

    delivered = []
    monkeypatch.setattr(notify, "_dispatch", lambda *args: delivered.append(args))
    monkeypatch.setattr(sb, "_terminate_tree", lambda *_: None)
    result = "ERR token_budget_exceeded" if case == "refused" else "ok task=tk_continuation"
    monkeypatch.setattr(spawn_mod, "_spawn_impl", lambda **kwargs: result)
    assert notify.run_notify_pass(force=True) == "seed"
    conn = _insert_running(pkg, "tk_case", os.getpid(), int(time.time()) - 200)
    role = "model_router" if case.startswith("self_managed") else "custom_worker"
    conn.execute("UPDATE tasks SET role=?, retry_attempt=? WHERE id='tk_case'",
                 (role, 1 if case == "exhausted" else 0))
    conn.commit()
    _record_test_policy(conn, "tk_case")
    sb._refresh_all_running(conn)
    sb._refresh_all_running(conn)

    failures = agent_status._recent_failures(conn, int(time.time()))
    terminal = case in {"exhausted", "disabled", "refused"}
    assert len(failures) == int(terminal)
    if terminal:
        assert failures[0]["role"] == role
        assert failures[0]["task_id"] == "tk_case"
        assert failures[0]["notify"] is True
        if case == "exhausted":
            assert "exhaust" in failures[0]["summary"]
        if case == "disabled":
            assert "disabled" in failures[0]["summary"]
    assert notify.run_notify_pass(force=True) == f"ok fired={int(terminal)}"
    assert len(delivered) == int(terminal)
    if terminal:
        assert role in delivered[0][0]
    assert notify.run_notify_pass(force=True) == "ok fired=0"


def test_terminal_timeout_polling_restart_and_cooldown(mp_with_cid, monkeypatch):
    import importlib

    monkeypatch.setenv("THREADKEEPER_SPAWN_MAX_RUNTIME_S", "60")
    monkeypatch.setenv("THREADKEEPER_NOTIFY_POLL_S", "30")
    pkg = mp_with_cid(_FAKE_CID)
    from threadkeeper import agent_status, notify, spawn_budget as sb

    delivered = []
    monkeypatch.setattr(sb, "_terminate_tree", lambda *_: None)
    monkeypatch.setattr(notify, "_dispatch", lambda *args: delivered.append(args))
    assert notify.run_notify_pass(force=True) == "seed"
    conn = _insert_running(pkg, "tk_delayed", os.getpid(), int(time.time()) - 200)
    conn.execute("UPDATE tasks SET role='worker' WHERE id='tk_delayed'")
    conn.commit()
    sb._refresh_all_running(conn)
    before = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    first = agent_status._recent_failures(conn, int(time.time()))
    assert agent_status._recent_failures(conn, int(time.time())) == first
    assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == before
    conn.close()

    # A fresh module and database connection consume the durable event after a delay.
    notify = importlib.reload(notify)
    monkeypatch.setattr(notify, "_dispatch", lambda *args: delivered.append(args))
    assert notify.run_notify_pass(force=True) == "ok fired=1"
    assert notify.run_notify_pass(force=True) == "ok fired=0"
    conn = _insert_running(pkg, "tk_again", os.getpid(), int(time.time()) - 200)
    conn.execute("UPDATE tasks SET role='worker' WHERE id='tk_again'")
    conn.commit()
    sb._refresh_all_running(conn)
    assert len(agent_status._recent_failures(conn, int(time.time()))) == 2
    assert notify.run_notify_pass(force=True) == "ok fired=0"
    assert len(delivered) == 1


def test_terminal_timeout_with_failure_notices_disabled(mp_with_cid, monkeypatch):
    monkeypatch.setenv("THREADKEEPER_SPAWN_MAX_RUNTIME_S", "60")
    monkeypatch.setenv("THREADKEEPER_NOTIFY_POLL_S", "30")
    monkeypatch.setenv("THREADKEEPER_NOTIFY_LOOP_FAILURE", "false")
    pkg = mp_with_cid(_FAKE_CID)
    from threadkeeper import agent_status, notify, spawn_budget as sb

    delivered = []
    monkeypatch.setattr(sb, "_terminate_tree", lambda *_: None)
    monkeypatch.setattr(notify, "_dispatch", lambda *args: delivered.append(args))
    assert notify.run_notify_pass(force=True) == "seed"
    conn = _insert_running(pkg, "tk_silent", os.getpid(), int(time.time()) - 200)
    sb._refresh_all_running(conn)
    failures = agent_status._recent_failures(conn, int(time.time()))
    assert len(failures) == 1 and failures[0]["notify"] is False
    assert notify.run_notify_pass(force=True) == "ok fired=0"
    monkeypatch.setattr(notify, "NOTIFY_LOOP_FAILURE", True)
    assert notify.run_notify_pass(force=True) == "ok fired=0"
    assert delivered == []
