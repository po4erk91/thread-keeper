"""The daemon-host (Phase 1): one headless process per machine that owns the
background loops + the warm ONNX model + the embed socket. Elected via a flock;
always-on (the loops must run with no active CLI session)."""
from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

from dotenv import dotenv_values

from . import config
from . import host_embed
from .helpers import single_flight_lock

logger = logging.getLogger(__name__)

HOST_CLIENT_LABEL = "daemon-host"

# SIGTERM → wait this long for a wedged host to release the election flock
# before escalating to SIGKILL (issue #223). Module-level so tests can shrink.
_WEDGE_TERM_GRACE_S = 10.0
_WEDGE_KILL_GRACE_S = 2.0

_DAEMON_STARTERS = [
    ("retention", "start_retention_daemon"),
    ("search_proxy", "start_search_proxy"),
    ("spawn_budget", "start_budget_daemon"),
    ("memory_guard", "start_memory_guard_daemon"),
    ("auto_update", "start_auto_update_daemon"),
    ("skill_watcher", "start_skill_watcher"),
    ("skill_updater", "start_skill_update_daemon"),
    ("config_watcher", "start_config_watcher"),
    ("shadow_review", "start_shadow_daemon"),
    ("curator", "start_curator_daemon"),
    ("extract_daemon", "start_extract_daemon"),
    ("candidate_reviewer", "start_candidate_reviewer_daemon"),
    ("proposal_reviewer", "start_proposal_reviewer_daemon"),
    ("probe_daemon", "start_probe_daemon"),
    ("evolve_daemon", "start_evolve_daemon"),
    ("evolve_applier", "start_evolve_applier_daemon"),
    ("thread_janitor", "start_thread_janitor"),
    ("dialectic_miner", "start_dialectic_miner_daemon"),
    ("dialectic_validator", "start_dialectic_validator_daemon"),
    ("model_router", "start_model_router_daemon"),
    # Must start after the monitored loops so its first observation is a
    # health snapshot, not a burst of startup retries.
    ("daemon_supervisor", "start_daemon_supervisor"),
    # Notifier: surfaces silent loop/spawn failures + materialization (issue #257).
    ("notify", "start_notify_daemon"),
    # Cross-machine sync: HTTP server (peers pull/push) + client reconcile loop.
    # Both no-op unless the DB is migrated and peers/token/listen are configured.
    # Centralized here so that with DAEMON_HOST_ENABLED only the host runs them —
    # otherwise every thin MCP server races to bind the listen port.
    ("sync.server", "start_server"),
    ("sync.daemon", "start_sync_daemon"),
]


# These starters have lifecycles outside the evented/safety-thread supervisor.
_SUPERVISION_EXCLUSIONS = {
    ("search_proxy", "start_search_proxy"): "Per-process peer request service.",
    ("skill_watcher", "start_skill_watcher"): "Filesystem observer lifecycle.",
    ("config_watcher", "start_config_watcher"): "Configuration observer lifecycle.",
    ("daemon_supervisor", "start_daemon_supervisor"): "Cannot supervise itself.",
    ("notify", "start_notify_daemon"): "Notification polling service.",
    ("sync.server", "start_server"): "HTTP listener lifecycle.",
    ("sync.daemon", "start_sync_daemon"): "Peer reconciliation lifecycle.",
}


def start_daemons() -> list[str]:
    """Start every background loop once, in THIS process. Mirrors the block
    that used to live in identity._ensure_session; each starter is idempotent
    and single-flight-guarded, so a double call is safe."""
    # Child permissions must use the assembled registry, not whichever tool
    # modules a daemon happened to import before its first spawn.
    from . import server  # noqa: F401

    started: list[str] = []
    # periodic background ingester (moved from _ensure_session)
    try:
        from . import ingest
        ingest._start_initial_ingest()
        ingest._start_background_ingester()
        started.append("ingest")
    except Exception:
        logger.debug("host: ingest start failed", exc_info=True)
    for modname, fn in _DAEMON_STARTERS:
        try:
            mod = __import__(f"threadkeeper.{modname}", fromlist=[fn])
            getattr(mod, fn)()
            started.append(modname)
        except Exception:
            logger.debug("host: start %s failed", modname, exc_info=True)
    return started


def start_embed_server():
    """Bind the embed socket, wiring the LOCAL encoder (host role)."""
    from . import embeddings

    def _encode_texts(texts):
        arr = embeddings._encode(list(texts))
        return None if arr is None else [list(map(float, row)) for row in arr]

    return host_embed.serve_embed_socket(config.HOST_SOCK_PATH, _encode_texts)


def main() -> int:
    """Elected headless host. Exits 0 immediately if another host holds the
    lock (idempotent spawn)."""
    os.environ["THREADKEEPER_ROLE"] = "host"
    config.reload_settings()  # re-derive PROCESS_ROLE == "host"
    from . import identity
    identity.set_session_client_label(HOST_CLIENT_LABEL)
    # Lock exactly `config.HOST_LOCK_PATH` (Task 1's shared host-election
    # path) rather than a separately-named lock, so a future liveness check
    # (Task 5's ensure_host_running()) that inspects HOST_LOCK_PATH observes
    # the same file this process holds.
    with single_flight_lock(config.HOST_LOCK_PATH.stem,
                            lock_dir=config.HOST_LOCK_PATH.parent) as locked:
        if not locked:
            return 0
        # Record pid + boot time next to the election lock so a supervisor
        # can later verify and SIGTERM a wedged-but-alive holder (#223).
        _write_host_pidfile()
        try:
            start_daemons()
            start_embed_server()
            # threading.Event (not a plain flag) so SIGTERM wakes the loop
            # immediately: Event.set() inside the handler releases the same
            # condition Event.wait() is blocked on, so the PEP-475 EINTR-retry
            # resumes against an already-satisfied wait instead of sleeping out
            # the rest of the interval (a bare time.sleep() + flag would not
            # return until the full sleep duration elapsed — up to ~30s here,
            # confirmed empirically while building this).
            stop = threading.Event()
            signal.signal(signal.SIGTERM, lambda *_: stop.set())
            # Self-heal: a leaked write transaction elsewhere in this process
            # (a legacy get_db() connection left mid-write) holds SQLite's
            # single-writer lock, starving every run_write — including this
            # heartbeat — indefinitely. The cross-host recovery in
            # _recover_wedged_host only fires when ANOTHER host boots, so a
            # solo host with no new sessions would stay wedged forever. When
            # heartbeats have been starved for HOST_WEDGE_KILL_AFTER_S, exit so
            # the supervisor respawns a clean host (process teardown drops the
            # leaked connection and releases the lock).
            starved_since: float | None = None
            wedge_s = float(getattr(config, "HOST_WEDGE_KILL_AFTER_S", 0.0) or 0.0)
            # The menu can pause an already elected host through the shared file.
            while not stop.is_set() and not config.DISABLE_BG_DAEMONS:
                _check_leaked_writes()
                if _heartbeat():
                    starved_since = None
                else:
                    if starved_since is None:
                        starved_since = time.monotonic()
                    if _wedge_deadline_passed(starved_since, time.monotonic(),
                                              wedge_s):
                        logger.error(
                            "host: heartbeat starved >= %.0fs (DB writer wedged); "
                            "self-terminating for a clean supervisor respawn",
                            wedge_s,
                        )
                        break
                stop.wait(min(30.0, config.HOST_HEARTBEAT_TTL_S / 2))
        finally:
            _clear_host_pidfile(only_pid=os.getpid())
    return 0


# A legacy connection seen inside one write transaction for this long is
# treated as leaked: every run_write in every process is waiting on it.
_LEAKED_WRITE_WARN_S = 60.0


def _check_leaked_writes(now: float | None = None) -> list[dict]:
    """Log this process's get_db() connections that keep a write transaction
    open across heartbeats, naming the call site that opened each (#293).

    The heartbeat can only report the wedge; this names who holds it. Returns
    the holders it logged. Never raises: the heartbeat loop must keep going.
    """
    try:
        from .db import legacy_connection_stats
        stats = legacy_connection_stats(now)
    except Exception:
        logger.debug("host: leaked-write check failed", exc_info=True)
        return []
    stale = [
        h for h in stats["write_holders"] if h["held_s"] >= _LEAKED_WRITE_WARN_S
    ]
    for holder in stale:
        logger.error(
            "host: %s has held a SQLite write transaction for %.0fs; every "
            "other writer waits on it (leaked get_db() transaction)",
            holder["site"], holder["held_s"],
        )
    return stale


def _wedge_deadline_passed(starved_since: float | None, now: float,
                           wedge_s: float) -> bool:
    """True when the host has gone without a successful heartbeat for at least
    ``wedge_s`` seconds — i.e. the DB writer is wedged and this solo host should
    self-terminate so the supervisor respawns a clean one. Disabled when
    ``wedge_s`` <= 0 or no starvation streak is in progress."""
    return (
        wedge_s > 0
        and starved_since is not None
        and (now - starved_since) >= wedge_s
    )


def _heartbeat() -> bool:
    """Write one host heartbeat. Returns True on success, False on any failure
    (the sustained-failure case is a wedged DB writer — see the self-heal in
    :func:`main`)."""
    from .db import run_write
    from . import identity
    try:
        identity.ensure_session_started(client=HOST_CLIENT_LABEL)
        # Session initialization and recurring heartbeat are intentionally
        # separate: ordinary read tools no longer turn into writers.
        run_write("host-heartbeat", identity._heartbeat, deadline_s=2.0)
        return True
    except Exception:
        logger.debug("host: heartbeat failed", exc_info=True)
        return False


def ensure_host_running() -> bool:
    """Called by a thin server at session start. If no live host, spawn one
    detached and return True; else False. Idempotent under the host lock."""
    if config.PROCESS_ROLE == "host":
        return False
    if config.DISABLE_BG_DAEMONS:
        # Explicit operator pause (menu-bar power button, tests). With the
        # loops disabled there is nothing for a host to do, so don't spawn a
        # loop-less one. This gate must live HERE, before the spawn: the
        # sanitized env below deliberately clears the flag for the spawned
        # host (so a child-initiated spawn still gets a full host), which
        # would otherwise turn the pause into a no-op under host mode.
        return False
    if _db_is_disposable():
        # A test or eval run. The spawned host drops the daemon gates and
        # reads ~/.threadkeeper/.env, so it would run every loop against the
        # throwaway DB and outlive the run that created it.
        return False
    if _host_alive():
        return False
    with single_flight_lock("daemon-host-spawn") as locked:
        if not locked or _host_alive():
            return False
        if not _recover_wedged_host():
            # A live holder remains (booting, or a verified-wedged one that
            # survived SIGKILL): a spawn could not win the election anyway.
            return False
        log = open(config.HOST_LOCK_PATH.parent / "host.log", "ab", buffering=0)
        subprocess.Popen(
            [sys.executable, "-m", "threadkeeper.host"],
            stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            start_new_session=True, close_fds=True,
            env=_host_env(),
        )
        return True


# If a spawned review child (THREADKEEPER_SPAWNED_CHILD=1, non-foreground
# THREADKEEPER_WRITE_ORIGIN) is the first process to call ensure_host_running(),
# a bare env inheritance would carry those markers into the host. Since
# config.BACKGROUND_DAEMONS_ALLOWED = not SPAWNED_CHILD and
# WRITE_ORIGIN=="foreground" and not DISABLE_BG_DAEMONS, ~13 of the 18 daemon
# starters would self-gate off in the host — it would still bind the embed
# socket and heartbeat (looks alive, holds the election lock) while running
# almost none of its loops.
_DAEMON_GATE_ENV = (
    "THREADKEEPER_SPAWNED_CHILD",
    "THREADKEEPER_DISABLE_BG_DAEMONS",
    "THREADKEEPER_NO_EMBEDDINGS",
)
# Per-child identity of whichever child's MCP server spawned the host. Inherited,
# a stale pass id would become the host's default for every later child (the
# curator restores its pass env var to the inherited value after each launch).
_CHILD_IDENTITY_ENV = (
    "THREADKEEPER_CURATOR_PASS_ID",
    "THREADKEEPER_CURATOR_SNAPSHOT_DIR",
    "THREADKEEPER_MODEL_ROUTER_PASS_ID",
    "THREADKEEPER_EGRESS_CONSUMER",
)


# The host must open the store of the session that elected it: host liveness
# and the election lock live next to that database.
_SESSION_STORE_ENV = ("THREADKEEPER_DB",)


def _env_file_knobs() -> set[str]:
    """Upper-cased THREADKEEPER_* names the shared env-file gives a value.

    An empty value is skipped because Settings ignores it too."""
    try:
        file_values = dotenv_values(config._ENV_FILE)
    except OSError:
        return set()
    return {
        name.upper() for name, value in file_values.items()
        if value and name.upper().startswith("THREADKEEPER_")
    }


def _knobs_owned_by_env_file(env: dict[str, str]) -> list[str]:
    """Inherited env names whose value the shared env-file should decide.

    A process env var normally beats the env-file. The host serves every
    client, so inheriting one client's env block would let whichever client
    started the host first set the cadence for all of them."""
    file_knobs = _env_file_knobs() - set(_SESSION_STORE_ENV)
    return [name for name in env if name.upper() in file_knobs]


def _host_env() -> dict[str, str]:
    """Clean foreground-equivalent env for the detached host, regardless of
    which process spawns it."""
    env = os.environ.copy()
    for key in _DAEMON_GATE_ENV + _CHILD_IDENTITY_ENV:
        env.pop(key, None)
    for key in _knobs_owned_by_env_file(env):
        env.pop(key, None)
    env["THREADKEEPER_WRITE_ORIGIN"] = "foreground"
    env["THREADKEEPER_ROLE"] = "host"  # belt-and-suspenders; main() also sets this
    # The host is nobody's conversation: its own cid keeps it from borrowing
    # the spawning child's cid (or, without one, a ppid/mtime guess) as the
    # parent identity of every child it launches.
    env["THREADKEEPER_FORCE_CID"] = str(uuid.uuid4())
    return env


def _db_is_disposable() -> bool:
    """True when the configured DB lives under the system temp dir or /tmp:
    a test or eval run, never someone's memory."""
    db_path = Path(config.DB_PATH).expanduser().resolve()
    temp_roots = {Path(tempfile.gettempdir()).resolve(), Path("/tmp").resolve()}
    return any(db_path.is_relative_to(root) for root in temp_roots)


def _host_alive() -> bool:
    """A live host heartbeat within the TTL."""
    age = _host_heartbeat_age()
    return age is not None and age < config.HOST_HEARTBEAT_TTL_S


def _host_heartbeat_age() -> float | None:
    """Seconds since the newest heartbeat of the host recorded in the pidfile,
    else of any daemon-host session; None when there is no heartbeat row
    (fresh install, wiped DB) or the DB is unreadable.

    The recorded pid is checked first because its session may carry another
    client label, and a healthy host must never be read as wedged."""
    from .db import read_db
    info = _read_host_pidfile()
    try:
        with read_db() as conn:
            heartbeat_at = _process_heartbeat_at(conn, info["pid"]) if info else None
            if heartbeat_at is None:
                heartbeat_at = _daemon_host_heartbeat_at(conn)
    except Exception:
        return None
    if heartbeat_at is None:
        return None
    return max(0.0, time.time() - int(heartbeat_at))


def _process_heartbeat_at(conn, pid: int) -> int | None:
    """Newest heartbeat of the sessions opened by `pid` (`s_<pid>_<hex>`).

    Compares the exact prefix: in LIKE, `_` matches any character, so
    `s_2929_%` would also match a session of pid 29293."""
    prefix = f"s_{pid}_"
    row = conn.execute(
        "SELECT MAX(heartbeat_at) AS heartbeat_at FROM presence "
        "WHERE substr(session_id, 1, ?) = ?",
        (len(prefix), prefix),
    ).fetchone()
    return row["heartbeat_at"] if row else None


def _daemon_host_heartbeat_at(conn) -> int | None:
    row = conn.execute(
        "SELECT MAX(heartbeat_at) AS heartbeat_at FROM presence WHERE client=?",
        (HOST_CLIENT_LABEL,),
    ).fetchone()
    return row["heartbeat_at"] if row else None


# ── Wedged-host recovery (#223) ──────────────────────────────────────────────
# A host can wedge with its heartbeat loop stuck while the process stays up
# and keeps the election flock; a plain replacement spawn then exits 0
# forever. The pidfile written by main() lets ensure_host_running() verify
# the holder and SIGTERM/SIGKILL it before spawning.


def _host_pid_path() -> Path:
    return config.HOST_LOCK_PATH.parent / "host.pid"


def _write_host_pidfile() -> None:
    path = _host_pid_path()
    payload = {"pid": os.getpid(), "started_at": int(time.time())}
    try:
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".host.pid.")
    except OSError:
        return
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(payload, fh)
        os.replace(tmp, path)
    except OSError:
        logger.debug("host: pidfile write failed", exc_info=True)
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _read_host_pidfile() -> dict | None:
    try:
        data = json.loads(_host_pid_path().read_text())
        pid = int(data.get("pid") or 0)
        started_at = int(data.get("started_at") or 0)
    except (OSError, ValueError, AttributeError):
        return None
    if pid <= 0:
        return None
    return {"pid": pid, "started_at": started_at}


def _clear_host_pidfile(only_pid: int | None = None) -> None:
    """Remove the pidfile; with only_pid, only when it still records that pid
    (a replacement host may have already overwritten it)."""
    try:
        if only_pid is not None:
            info = _read_host_pidfile()
            if info and info["pid"] != only_pid:
                return
        _host_pid_path().unlink(missing_ok=True)
    except OSError:
        pass


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _pid_is_host(pid: int) -> bool:
    """Guard against pid recycling: only ever signal a process whose command
    line is recognizably `python -m threadkeeper.host`. On any doubt (ps
    missing, timeout, empty output) say no — never kill unverified."""
    try:
        out = subprocess.run(["ps", "-p", str(pid), "-o", "command="],
                             capture_output=True, text=True, timeout=5.0)
    except (OSError, subprocess.SubprocessError):
        return False
    if out.returncode != 0:
        return False
    return "threadkeeper.host" in (out.stdout or "")


def _wait_pid_death(pid: int, timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.1)
    return not _pid_alive(pid)


def _emit_host_event(kind: str, target: int | str, summary: str) -> None:
    try:
        from .db import get_db
        from . import identity
        conn = get_db()
        conn.execute(
            "INSERT INTO events (session_id, kind, target, summary, created_at) "
            "VALUES (?,?,?,?,?)",
            (identity._session_id or "", kind, str(target), summary[:200],
             int(time.time())),
        )
        conn.commit()
    except Exception:
        logger.debug("host: failed to emit %s", kind, exc_info=True)


def _recover_wedged_host() -> bool:
    """Clear the way for a fresh host spawn when the recorded holder is
    wedged-but-alive (#223). Returns True when a spawn attempt is worthwhile
    (nothing verified-wedged remains); False when a live holder should keep
    the election (still booting) or survived even SIGKILL.

    The kill path is deliberately narrow: heartbeat stale (or absent) beyond
    HOST_WEDGE_KILL_AFTER_S, pidfile older than that same threshold (a fresh
    boot must get time to write its first heartbeat), the process alive, and
    its command line verified as a threadkeeper host. Every other shape falls
    through to the legacy behavior — an idempotent spawn attempt that exits 0
    while a healthy holder keeps the flock. Frequency is naturally bounded:
    each replacement host resets the pidfile age, so another kill needs a
    further HOST_WEDGE_KILL_AFTER_S of proven silence."""
    wedge_s = float(getattr(config, "HOST_WEDGE_KILL_AFTER_S", 0.0) or 0.0)
    if wedge_s <= 0:
        return True
    info = _read_host_pidfile()
    if not info:
        return True
    pid = info["pid"]
    if pid == os.getpid():
        return False  # never self-kill (host role does not reach here)
    if not _pid_alive(pid):
        _clear_host_pidfile()  # crashed host left a stale pidfile behind
        return True
    age = _host_heartbeat_age()
    if age is not None and age < wedge_s:
        return True  # stale-ish, not wedge-old: let the normal spawn race
    if time.time() - info["started_at"] < wedge_s:
        return False  # holder still booting; give it time to heartbeat
    if not _pid_is_host(pid):
        return True  # pid recycled by an unrelated process: hands off it
    hb = "never" if age is None else f"{int(age)}s ago"
    _emit_host_event("host_wedged_sigterm", pid,
                     f"daemon-host pid {pid} alive with heartbeat {hb}; SIGTERM")
    logger.warning("host: SIGTERM wedged daemon-host pid %s (heartbeat %s)",
                   pid, hb)
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return not _pid_alive(pid)
    if not _wait_pid_death(pid, _WEDGE_TERM_GRACE_S):
        _emit_host_event("host_wedged_sigkill", pid,
                         f"daemon-host pid {pid} survived SIGTERM; SIGKILL")
        logger.warning("host: SIGKILL wedged daemon-host pid %s", pid)
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
        if not _wait_pid_death(pid, _WEDGE_KILL_GRACE_S):
            return False
    _clear_host_pidfile(only_pid=pid)
    return True


if __name__ == "__main__":
    raise SystemExit(main())
